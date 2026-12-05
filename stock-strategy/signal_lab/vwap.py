"""Point-in-time individual-stock VWAP and price patterns at 30-second checkpoints."""
from collections import deque
from dataclasses import dataclass
from math import ceil, isfinite

from yuanta_intraday_shadow_v01.exploratory_backtest import _tick_size


@dataclass
class Window:
    end: int
    min_gap: float
    max_gap: float
    low: float
    high: float
    clean: bool
    close: float


class IntradayVWAP:
    def __init__(self):
        self.quantity = self.notional = 0.0
        self.serial = 0
        self.gap_at = None
        self.valid = True
        self.price = self.average = None
        self.stamp = None
        self.windows = deque(maxlen=4)
        self.previous_gap = None
        self.reclaims = {}

    def observe(self, at, stamp, quote):
        if not self.valid or not "09:00" <= quote["quote_time"] < "13:31":
            return
        try:
            price, size = float(quote["deal_price"]), float(quote["deal_volume"])
            serial = int(quote["serial_no"])
        except (KeyError, TypeError, ValueError):
            self.valid = False
            self.gap_at = at.isoformat()
            return
        if serial < 0 or price <= 0 or size <= 0:
            return
        if serial != self.serial + 1 or not isfinite(price) or not isfinite(size):
            self.valid = False
            self.gap_at = at.isoformat()
            self.windows.clear()
            return
        self.serial = serial
        self.quantity += size
        self.notional += price * size
        self.average = self.notional / self.quantity
        self.price, self.stamp = price, stamp
        end = ceil(at.timestamp() / 30)
        gap = round((price - self.average) / _tick_size(price), 8)
        fresh = 0 <= (at - stamp).total_seconds() <= 5
        now = at.timestamp()
        for side, (start, confirmed_end) in list(self.reclaims.items()):
            if now - start > 180 or not fresh:
                del self.reclaims[side]
            elif confirmed_end is not None and (gap <= 0 if side == "LONG" else gap >= 0):
                self.reclaims[side] = (start, None)
        if fresh and self.previous_gap is not None:
            if self.previous_gap > 0 and gap <= 0:
                self.reclaims.setdefault("LONG", (now, None))
            elif self.previous_gap < 0 and gap >= 0:
                self.reclaims.setdefault("SHORT", (now, None))
        self.previous_gap = gap if fresh else None
        if not self.windows or self.windows[-1].end != end:
            self.windows.append(Window(end, gap, gap, price, price, fresh, price))
        else:
            w = self.windows[-1]
            w.min_gap, w.max_gap = min(w.min_gap, gap), max(w.max_gap, gap)
            w.low, w.high = min(w.low, price), max(w.high, price)
            w.clean &= fresh
            w.close = price

    def setup(self, at):
        if not self.valid or len(self.windows) < 3 or not 0 <= (at-self.stamp).total_seconds() <= 5:
            return None
        first, touch, confirm = list(self.windows)[-3:]
        if not (first.end+1 == touch.end == confirm.end-1 and confirm.end*30 == at.timestamp()
                and all(w.clean for w in (first,touch,confirm))):
            return None
        gap = (self.price-self.average) / _tick_size(self.price)
        if (first.min_gap > 1 and 0 <= touch.min_gap <= 1 and confirm.min_gap >= 0
                and gap > 1+1e-8 and self.price > touch.low):
            return "LONG"
        if (first.max_gap < -1 and -1 <= touch.max_gap <= 0 and confirm.max_gap <= 0
                and gap < -1-1e-8 and self.price < touch.high):
            return "SHORT"
        return None

    def reclaim(self, at):
        """Consume a reclaim once, on the second consecutive fresh checkpoint."""
        now = at.timestamp()
        for side, (start, previous) in list(self.reclaims.items()):
            if now - start > 180 or not self.valid:
                del self.reclaims[side]
                continue
            window = self.windows[-1]
            fresh = (window.end * 30 == now and window.clean and
                     0 <= (at-self.stamp).total_seconds() <= 5)
            regained = self.previous_gap is not None and (self.previous_gap > 0 if side == "LONG" else self.previous_gap < 0)
            if fresh and regained and previous == now-30:
                del self.reclaims[side]
                return side
            self.reclaims[side] = (start, now if fresh and regained else None)
        return None

    def pullback(self, at):
        """A trend leg, a countertrend leg and a bounce using four known closes."""
        if not self.valid or len(self.windows) < 4 or not 0 <= (at-self.stamp).total_seconds() <= 5:
            return None
        a, b, c, d = self.windows
        if (d.end*30 != at.timestamp() or d.end-a.end != 3 or
                not all(w.clean for w in self.windows)):
            return None
        if a.close < b.close and a.close < c.close < b.close and d.close > c.close:
            return "LONG"
        if a.close > b.close and a.close > c.close > b.close and d.close < c.close:
            return "SHORT"
        return None
