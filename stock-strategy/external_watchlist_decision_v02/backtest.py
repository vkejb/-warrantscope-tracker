from __future__ import annotations

from cost_model_v01.confirmed_v1.profile import MAIN
from cost_model_v01.orders import configured, round_trip

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")


@dataclass(frozen=True)
class CostModel:
    commission_rate_each_side: float = float(MAIN.buy_rate)
    day_trade_sell_tax_rate: float = float(MAIN.sell_tax)
    slippage_bps_each_side: float = 5.0
    decision_latency_seconds: float = 2.0
    shares: int = 1000
    minimum_commission: float = float(MAIN.minimum)

    def cost_return(self, side, entry, exit_price):
        model = configured(self.commission_rate_each_side, self.minimum_commission, self.day_trade_sell_tax_rate)
        _, commission, tax, _ = round_trip(side, entry, exit_price, self.shares, model)
        basis = entry if side == "LONG" else exit_price
        return (commission + tax) / (basis * self.shares)


def _stamp(value: object) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(TAIPEI)


def _best_book(row: Mapping[str, object]) -> tuple[float, float] | None:
    try:
        bids = [float(value) for value in row.get("buy_prices", []) if 0 < float(value) < 100000]
        asks = [float(value) for value in row.get("sell_prices", []) if 0 < float(value) < 100000]
    except (TypeError, ValueError):
        return None
    if not bids or not asks or max(bids) >= min(asks):
        return None
    return max(bids), min(asks)


def simulate_0915_to_1030(
    *,
    side: str,
    checkpoint: datetime,
    books: Iterable[Mapping[str, object]],
    costs: CostModel = CostModel(),
) -> dict:
    """Conservative one-board-lot default execution using archived received time.

    Entry uses the first valid book received after the decision latency. Exit uses
    the last valid book received no later than 10:30. Spread and configured
    slippage are both charged, followed by two commissions and one sell tax.
    """
    if side not in {"LONG", "SHORT"}:
        return {"status": "NO_TRADE", "reason": "DECISION_NOT_EXECUTABLE"}
    checkpoint = checkpoint.astimezone(TAIPEI)
    entry_after = checkpoint + timedelta(seconds=costs.decision_latency_seconds)
    exit_cutoff = checkpoint.replace(hour=10, minute=30, second=0, microsecond=0)
    valid = []
    for row in books:
        received = _stamp(row.get("received_at"))
        book = _best_book(row)
        if book:
            valid.append((received, *book))
    valid.sort()
    entry_rows = [row for row in valid if entry_after <= row[0] <= entry_after + timedelta(seconds=120)]
    exit_rows = [row for row in valid if exit_cutoff - timedelta(seconds=120) <= row[0] <= exit_cutoff]
    if not entry_rows or not exit_rows:
        return {"status": "MISSING_DATA", "reason": "NO_EXECUTABLE_BOOK_NEAR_ENTRY_OR_EXIT"}
    entry_time, entry_bid, entry_ask = entry_rows[0]
    exit_time, exit_bid, exit_ask = exit_rows[-1]
    slip = costs.slippage_bps_each_side / 10000.0
    if side == "LONG":
        entry_price = entry_ask * (1 + slip)
        exit_price = exit_bid * (1 - slip)
        gross_return = exit_price / entry_price - 1
    else:
        entry_price = entry_bid * (1 - slip)
        exit_price = exit_ask * (1 + slip)
        gross_return = entry_price / exit_price - 1
    commission = costs.commission_rate_each_side * 2
    net_return = gross_return - costs.cost_return(side, entry_price, exit_price)
    return {
        "status": "SIMULATED",
        "side": side,
        "entry_time": entry_time.isoformat(),
        "exit_time": exit_time.isoformat(),
        "entry_price": entry_price,
        "exit_price": exit_price,
        "gross_return": gross_return,
        "commission_rate_total": commission,
        "sell_tax_rate": costs.day_trade_sell_tax_rate,
        "slippage_bps_each_side": costs.slippage_bps_each_side,
        "net_return": net_return,
    }
