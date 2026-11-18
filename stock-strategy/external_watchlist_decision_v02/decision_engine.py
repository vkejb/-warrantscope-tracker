from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from statistics import fmean
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")


def _number(value: object) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _stamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(TAIPEI)


@dataclass(frozen=True)
class DecisionConfig:
    """Frozen provisional thresholds.

    The supplied V0.2 attachment was not present on disk.  These thresholds are
    deliberately explicit and versioned so they cannot be silently fitted to
    the 2026-11-18 outcome.
    """

    min_stock_ticks: int = 8
    min_benchmark_ticks: int = 8
    max_last_tick_age_seconds: float = 45.0
    max_last_book_age_seconds: float = 45.0
    max_spread_bps: float = 45.0
    max_range_pct: float = 0.07
    max_stop_pct: float = 0.018
    max_noise_ratio: float = 0.72
    min_direction_score: float = 2.5
    min_relative_strength: float = 0.0015
    min_vwap_edge: float = 0.001
    min_momentum: float = 0.001
    min_opening_position_long: float = 0.58
    max_opening_position_short: float = 0.42


def _valid_ticks(rows: Iterable[Mapping[str, object]], checkpoint: datetime) -> list[dict]:
    result = []
    for row in rows:
        received = _stamp(str(row.get("received_at", "")))
        price = _number(row.get("deal_price"))
        volume = _number(row.get("deal_volume"))
        if received <= checkpoint and price is not None and volume is not None:
            result.append({**row, "_received": received, "_price": price, "_volume": volume})
    return sorted(result, key=lambda row: row["_received"])


def _valid_books(rows: Iterable[Mapping[str, object]], checkpoint: datetime) -> list[dict]:
    result = []
    for row in rows:
        received = _stamp(str(row.get("received_at", "")))
        if received > checkpoint:
            continue
        bids = [_number(value) for value in row.get("buy_prices", [])]
        asks = [_number(value) for value in row.get("sell_prices", [])]
        bids = [value for value in bids if value is not None and value < 100000]
        asks = [value for value in asks if value is not None and value < 100000]
        if bids and asks and max(bids) < min(asks):
            result.append({**row, "_received": received, "_bid": max(bids), "_ask": min(asks)})
    return sorted(result, key=lambda row: row["_received"])


def _price_at_or_before(ticks: Sequence[dict], target: datetime) -> float:
    eligible = [row["_price"] for row in ticks if row["_received"] <= target]
    return eligible[-1] if eligible else ticks[0]["_price"]


def _noise_ratio(prices: Sequence[float]) -> float:
    if len(prices) < 3:
        return 1.0
    path = sum(abs(right - left) for left, right in zip(prices, prices[1:]))
    return 1.0 - (abs(prices[-1] - prices[0]) / path if path else 0.0)


def _minute_closes(ticks: Sequence[dict]) -> list[float]:
    closes: dict[datetime, float] = {}
    for row in ticks:
        minute = row["_received"].replace(second=0, microsecond=0)
        closes[minute] = row["_price"]
    return [closes[key] for key in sorted(closes)]


def evaluate_checkpoint(
    *,
    stock_id: str,
    checkpoint: datetime,
    stock_ticks: Iterable[Mapping[str, object]],
    stock_books: Iterable[Mapping[str, object]],
    benchmark_ticks: Iterable[Mapping[str, object]],
    short_eligibility: str = "UNKNOWN",
    config: DecisionConfig = DecisionConfig(),
) -> dict:
    """Evaluate one stock using only events actually received by checkpoint."""

    checkpoint = checkpoint.astimezone(TAIPEI)
    ticks = _valid_ticks(stock_ticks, checkpoint)
    books = _valid_books(stock_books, checkpoint)
    benchmark = _valid_ticks(benchmark_ticks, checkpoint)
    reasons: list[str] = []
    missing: list[str] = []
    if len(ticks) < config.min_stock_ticks:
        missing.append(f"STOCK_TICKS_LT_{config.min_stock_ticks}")
    if len(benchmark) < config.min_benchmark_ticks:
        missing.append(f"BENCHMARK_TICKS_LT_{config.min_benchmark_ticks}")
    if not books:
        missing.append("NO_VALID_FIVE_LEVEL_BOOK")
    if missing:
        return {
            "stock_id": stock_id,
            "checkpoint": checkpoint.isoformat(),
            "decision": "MISSING_DATA",
            "candidate_direction": "NONE",
            "executable": False,
            "short_eligibility": short_eligibility,
            "quality_score": None,
            "features": {},
            "reasons": missing,
        }

    tick_age = (checkpoint - ticks[-1]["_received"]).total_seconds()
    book_age = (checkpoint - books[-1]["_received"]).total_seconds()
    if tick_age > config.max_last_tick_age_seconds:
        missing.append("STALE_LAST_TICK")
    if book_age > config.max_last_book_age_seconds:
        missing.append("STALE_LAST_BOOK")
    if missing:
        return {
            "stock_id": stock_id,
            "checkpoint": checkpoint.isoformat(),
            "decision": "MISSING_DATA",
            "candidate_direction": "NONE",
            "executable": False,
            "short_eligibility": short_eligibility,
            "quality_score": None,
            "features": {"last_tick_age_seconds": tick_age, "last_book_age_seconds": book_age},
            "reasons": missing,
        }

    prices = [row["_price"] for row in ticks]
    first, last = prices[0], prices[-1]
    benchmark_first, benchmark_last = benchmark[0]["_price"], benchmark[-1]["_price"]
    stock_return = last / first - 1.0
    benchmark_return = benchmark_last / benchmark_first - 1.0
    relative_strength = stock_return - benchmark_return
    notional = sum(row["_price"] * row["_volume"] for row in ticks)
    volume = sum(row["_volume"] for row in ticks)
    vwap = notional / volume
    vwap_edge = last / vwap - 1.0
    lookback = checkpoint - timedelta(minutes=3)
    momentum = last / _price_at_or_before(ticks, lookback) - 1.0
    high, low = max(prices), min(prices)
    opening_range = high - low
    opening_position = (last - low) / opening_range if opening_range else 0.5
    range_pct = opening_range / first
    # Raw tick paths mechanically look noisy because bid/ask alternation is not
    # economic trend reversal. Choppiness is therefore measured on minute closes.
    noise = _noise_ratio(_minute_closes(ticks))
    bid, ask = books[-1]["_bid"], books[-1]["_ask"]
    mid = (bid + ask) / 2.0
    spread_bps = (ask - bid) / mid * 10000.0
    long_stop = min(vwap, low)
    short_stop = max(vwap, high)
    long_stop_pct = max(0.0, (last - long_stop) / last)
    short_stop_pct = max(0.0, (short_stop - last) / last)

    long_score = sum(
        (
            relative_strength >= config.min_relative_strength,
            vwap_edge >= config.min_vwap_edge,
            momentum >= config.min_momentum,
            opening_position >= config.min_opening_position_long,
            benchmark_return >= 0,
        )
    )
    short_score = sum(
        (
            relative_strength <= -config.min_relative_strength,
            vwap_edge <= -config.min_vwap_edge,
            momentum <= -config.min_momentum,
            opening_position <= config.max_opening_position_short,
            benchmark_return <= 0,
        )
    )
    direction = "LONG" if long_score >= short_score else "SHORT"
    direction_score = float(max(long_score, short_score))
    stop_pct = long_stop_pct if direction == "LONG" else short_stop_pct
    features = {
        "stock_return": stock_return,
        "benchmark_return": benchmark_return,
        "relative_strength": relative_strength,
        "vwap": vwap,
        "last_price": last,
        "vwap_edge": vwap_edge,
        "momentum_3m": momentum,
        "opening_range_position": opening_position,
        "range_pct": range_pct,
        "noise_ratio": noise,
        "spread_bps": spread_bps,
        "long_stop_pct": long_stop_pct,
        "short_stop_pct": short_stop_pct,
        "last_bid": bid,
        "last_ask": ask,
        "tick_count": len(ticks),
        "book_count": len(books),
    }

    hard_no_trade = []
    if spread_bps > config.max_spread_bps:
        hard_no_trade.append("SPREAD_TOO_WIDE")
    if range_pct > config.max_range_pct:
        hard_no_trade.append("OPENING_RANGE_TOO_LARGE")
    if noise > config.max_noise_ratio:
        hard_no_trade.append("EXCESSIVE_CHOP")
    if stop_pct > config.max_stop_pct:
        hard_no_trade.append("STOP_DISTANCE_TOO_LARGE")
    if hard_no_trade:
        decision, executable = "NO_TRADE", False
        reasons.extend(hard_no_trade)
    elif direction_score < config.min_direction_score:
        decision, executable = "WAIT", False
        reasons.append("DIRECTION_SCORE_BELOW_GATE")
    elif direction == "SHORT" and short_eligibility != "ELIGIBLE":
        decision, executable = "WAIT", False
        reasons.append(f"SHORT_ELIGIBILITY_{short_eligibility}")
    else:
        decision, executable = direction, True
        reasons.append("DIRECTION_AND_EXECUTION_GATES_PASS")

    execution_penalty = spread_bps / config.max_spread_bps + noise + stop_pct / config.max_stop_pct
    quality = direction_score - execution_penalty
    return {
        "stock_id": stock_id,
        "checkpoint": checkpoint.isoformat(),
        "decision": decision,
        "candidate_direction": direction,
        "executable": executable,
        "short_eligibility": short_eligibility,
        "quality_score": quality,
        "features": features,
        "reasons": reasons,
    }


def config_dict(config: DecisionConfig = DecisionConfig()) -> dict:
    return asdict(config)
