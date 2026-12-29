"""Freshness checks for the automatic, read-only collector."""
from datetime import datetime, time, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
STALL_SECONDS = 90
SILENCE_SECONDS = 30
LAG_WARNING_SECONDS = 30
MAX_RECONNECTS = 2


class QuoteHealth:
    def __init__(self, run_dir: Path):
        self.path = run_dir / "quote_health.json"
        self.gaps = []
        self.attempts = []
        self.failure = None
        self.valid_trades = 0
        self.delayed_trades = 0
        self.max_delay_seconds = 0.0
        self.delayed_by_minute = {}
        self.reset()

    def reset(self):
        self.previous_books = None
        self.last_book = None
        self.latest_trade = None
        self.last_trade_receipt = None
        self.was_healthy = False
        self.lag_warning = False
        self.started = None
        self.gap_start = None

    def observe_trade(self, payload, received_at):
        clock = payload["quote_time"]
        if not "09:00" <= clock < "13:31" or payload["serial_no"] < 0:
            return
        try:
            if not float(payload["deal_volume"]) > 0:
                return
            received = datetime.fromisoformat(received_at.replace("Z", "+00:00")).astimezone(TAIPEI)
            trade = datetime.combine(received.date(), time.fromisoformat(clock), TAIPEI)
            if trade > received + timedelta(seconds=1) or not float(payload["deal_price"]) > 0:
                return
            delay = (received - trade).total_seconds()
            self.last_trade_receipt = received
            self.valid_trades += 1
            self.max_delay_seconds = max(self.max_delay_seconds, delay)
            if delay > 5:
                self.delayed_trades += 1
                minute = received.strftime("%H:%M")
                self.delayed_by_minute[minute] = self.delayed_by_minute.get(minute, 0) + 1
            if not self.latest_trade or clock > self.latest_trade:
                self.latest_trade = clock
        except (TypeError, ValueError):
            return

    def latency_summary(self):
        return dict(valid_trade_callbacks=self.valid_trades, over_5_seconds=self.delayed_trades,
                    maximum_seconds=self.max_delay_seconds, delayed_by_receipt_minute=self.delayed_by_minute)

    def inspect(self, now, book_count):
        if not time(9) <= now.time() < time(13,25):
            return None
        if self.started is None:
            self.started = now
            self.previous_books = book_count
        if book_count != self.previous_books:
            self.last_book = now
            self.previous_books = book_count
        trade = None
        if self.latest_trade:
            try:
                trade = datetime.combine(now.date(), time.fromisoformat(self.latest_trade), TAIPEI)
                if trade > now + timedelta(seconds=1):
                    trade = None
            except ValueError:
                pass
        book_age = (now - (self.last_book or self.started)).total_seconds()
        trade_age = (now - (trade or self.started)).total_seconds()
        if self.last_book and trade and trade >= self.started and max(book_age, trade_age) <= 10:
            self.was_healthy = True
        if self.gaps and not self.gaps[-1]["resumed_at"] and min(
                book_age, (now-(self.last_trade_receipt or self.started)).total_seconds()) >= SILENCE_SECONDS:
            self.gap_start = self.started
            return "BOTH_STREAMS_SILENT"
        if self.was_healthy and self.last_trade_receipt:
            receipt_age = (now - self.last_trade_receipt).total_seconds()
            if min(book_age, receipt_age) >= SILENCE_SECONDS:
                self.gap_start = min(self.last_book, trade)
                return "BOTH_STREAMS_SILENT"
            if trade_age >= LAG_WARNING_SECONDS and not self.lag_warning:
                print(f"{now.isoformat()} 成交行情落後 {trade_age:.0f} 秒，"
                      f"最近有效成交收件距今 {receipt_age:.0f} 秒，最近五檔距今 {book_age:.0f} 秒",
                      flush=True)
                self.lag_warning = True
            elif trade_age <= 10:
                self.lag_warning = False
        if (now-self.started).total_seconds() >= STALL_SECONDS and max(book_age,trade_age) >= STALL_SECONDS:
            if trade_age >= book_age:
                self.gap_start = max(self.started, trade or self.started)
                return "STALE_TRADES"
            self.gap_start = self.last_book or self.started
            return "STALE_BOOKS"
        if (self.gaps and self.gaps[-1]["resumed_at"] is None and self.last_book
                and trade and trade >= self.started and max(book_age,trade_age) <= 10):
            self.gaps[-1]["resumed_at"] = now.isoformat()
            if self.attempts:
                self.attempts[-1]["state"] = "BOTH_STREAMS_RESUMED"
            self.write()
        return None

    def gap(self, now, reason):
        if not self.gaps or self.gaps[-1]["resumed_at"] is not None:
            self.gaps.append(dict(start_at=self.gap_start.isoformat(), detected_at=now.isoformat(), reason=reason,
                                  last_exchange_time=self.latest_trade,
                                  last_valid_trade_receipt=self.last_trade_receipt.isoformat() if self.last_trade_receipt else None,
                                  last_book_observed_at=self.last_book.isoformat() if self.last_book else None,
                                  resumed_at=None))
        self.gaps[-1]["last_attempt_at"] = now.isoformat()
        self.write()

    def summary(self):
        return dict(status="PARTIAL_SESSION" if self.gaps else "NO_GAP_DETECTED",
                    gaps=self.gaps, attempts=self.attempts, failure=self.failure)

    def write(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.summary(),sort_keys=True))
        tmp.replace(self.path)
