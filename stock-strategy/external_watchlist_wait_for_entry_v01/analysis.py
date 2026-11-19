from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from external_watchlist_decision_v02.backtest import CostModel
from external_watchlist_decision_v02.decision_engine import DecisionConfig, _noise_ratio
from external_watchlist_decision_v02.extended_analysis import _load_events
from external_watchlist_decision_v02.rejection_analysis import _book
from external_watchlist_decision_v02.research import (
    CHECKPOINTS,
    TRADING_DATES,
    _checkpoint,
    _full_session_run,
    _received_local,
    load_watchlist,
)


@dataclass(frozen=True)
class WaitForEntryConfig:
    version: str = "WAIT_FOR_ENTRY_V0_1_FROZEN_20261119"
    evaluation_interval_seconds: int = 30
    last_entry_time: str = "10:15:00"
    max_tick_age_seconds: float = 45.0
    max_book_age_seconds: float = 45.0
    max_spread_bps: float = 45.0
    max_stop_pct: float = 0.018
    max_noise_ratio: float = 0.72
    min_direction_score: float = 2.5
    min_relative_strength: float = 0.0015
    support_touch_band_pct: float = 0.0025
    reclaim_pct: float = 0.001
    invalidation_pct: float = 0.006
    min_momentum_60s: float = 0.001
    min_recent_tick_count: int = 8
    recent_window_seconds: int = 180
    noise_window_seconds: int = 300
    reward_r_multiple: float = 1.5
    minimum_remaining_space_pct: float = 0.01
    fixed_path_take_profit_net: float = 0.01
    fixed_path_stop_loss_net: float = -0.01
    entry_book_window_seconds: int = 120
    exit_freshness_seconds: int = 120


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash_json(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def _write_csv(path: Path, rows: list[dict], fallback: list[str]) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row)) or fallback
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _price(row: dict) -> float | None:
    try:
        value = float(row.get("deal_price", 0) or 0)
    except (TypeError, ValueError):
        return None
    return value if 0 < value < 100000 else None


class EventSeries:
    def __init__(self, rows: Iterable[dict], *, books: bool = False):
        valid = []
        for row in rows:
            try:
                stamp = _received_local(row)
            except (KeyError, ValueError):
                continue
            if books:
                parsed = _book(row)
                if parsed is None:
                    continue
                valid.append((stamp, row, parsed))
            else:
                parsed = _price(row)
                if parsed is None:
                    continue
                valid.append((stamp, row, parsed))
        valid.sort(key=lambda item: item[0])
        self.rows = valid
        self.times = [item[0] for item in valid]

    def through(self, at: datetime) -> list[tuple]:
        return self.rows[: bisect.bisect_right(self.times, at)]

    def between(self, start: datetime, end: datetime) -> list[tuple]:
        return self.rows[bisect.bisect_left(self.times, start): bisect.bisect_right(self.times, end)]

    def first_after(self, at: datetime, seconds: int) -> tuple | None:
        index = bisect.bisect_left(self.times, at)
        if index >= len(self.rows) or self.rows[index][0] > at + timedelta(seconds=seconds):
            return None
        return self.rows[index]


def _minute_closes(rows: list[tuple]) -> list[float]:
    closes = {}
    for stamp, _row, price in rows:
        closes[stamp.replace(second=0, microsecond=0)] = price
    return [closes[key] for key in sorted(closes)]


def _latest_at(rows: list[tuple], at: datetime) -> tuple | None:
    times = [row[0] for row in rows]
    index = bisect.bisect_right(times, at) - 1
    return rows[index] if index >= 0 else None


def _market_snapshot(
    *,
    side: str,
    signal_time: datetime,
    at: datetime,
    ticks: EventSeries,
    books: EventSeries,
    benchmark: EventSeries,
    config: WaitForEntryConfig,
) -> dict:
    stock_rows = ticks.through(at)
    book_rows = books.through(at)
    benchmark_rows = benchmark.through(at)
    if not stock_rows or not book_rows or not benchmark_rows:
        return {"data_ready": False, "reason": "NO_CAUSAL_TICK_BOOK_OR_BENCHMARK"}
    last_tick = stock_rows[-1]
    last_book = book_rows[-1]
    if (at - last_tick[0]).total_seconds() > config.max_tick_age_seconds:
        return {"data_ready": False, "reason": "STALE_TICK"}
    if (at - last_book[0]).total_seconds() > config.max_book_age_seconds:
        return {"data_ready": False, "reason": "STALE_BOOK"}
    recent = ticks.between(at - timedelta(seconds=config.recent_window_seconds), at)
    if len(recent) < config.min_recent_tick_count:
        return {"data_ready": False, "reason": "INSUFFICIENT_RECENT_TICKS"}
    post_signal = ticks.between(signal_time, at)
    if not post_signal:
        return {"data_ready": False, "reason": "NO_POST_SIGNAL_TICKS"}
    last = last_tick[2]
    bid, ask = last_book[2]
    mid = (bid + ask) / 2
    spread_bps = (ask - bid) / mid * 10000
    volume = sum(float(row[1].get("deal_volume", 0) or 0) for row in stock_rows)
    vwap = sum(row[2] * float(row[1].get("deal_volume", 0) or 0) for row in stock_rows) / volume if volume else last
    one_minute = _latest_at(stock_rows, at - timedelta(seconds=60))
    momentum = last / (one_minute[2] if one_minute else stock_rows[0][2]) - 1
    stock_return = last / stock_rows[0][2] - 1
    benchmark_last = benchmark_rows[-1][2]
    benchmark_return = benchmark_last / benchmark_rows[0][2] - 1
    relative_strength = stock_return - benchmark_return
    noise_rows = ticks.between(at - timedelta(seconds=config.noise_window_seconds), at)
    noise = _noise_ratio(_minute_closes(noise_rows))
    post_prices = [row[2] for row in post_signal]
    session_prices = [row[2] for row in stock_rows]
    if side == "LONG":
        touched = min(post_prices) <= vwap * (1 + config.support_touch_band_pct)
        confirmed = last >= vwap * (1 + config.reclaim_pct) and momentum >= config.min_momentum_60s
        invalidated = min(post_prices) < vwap * (1 - config.invalidation_pct)
        stop_price = min(vwap, min(post_prices))
        stop_pct = max(0.0, (ask - stop_price) / ask)
        remaining_space_pct = max(0.0, (max(session_prices) - ask) / ask)
        relative_pass = relative_strength >= config.min_relative_strength
    else:
        touched = max(post_prices) >= vwap * (1 - config.support_touch_band_pct)
        confirmed = last <= vwap * (1 - config.reclaim_pct) and momentum <= -config.min_momentum_60s
        invalidated = max(post_prices) > vwap * (1 + config.invalidation_pct)
        stop_price = max(vwap, max(post_prices))
        stop_pct = max(0.0, (stop_price - bid) / bid)
        remaining_space_pct = max(0.0, (bid - min(session_prices)) / bid)
        relative_pass = relative_strength <= -config.min_relative_strength
    required_space = max(config.minimum_remaining_space_pct, stop_pct * config.reward_r_multiple)
    gate_flags = {
        "TOUCH_NOT_OBSERVED": not touched,
        "CONFIRMATION_NOT_OBSERVED": not confirmed,
        "RELATIVE_STRENGTH_NOT_RECONFIRMED": not relative_pass,
        "SPREAD_TOO_WIDE": spread_bps > config.max_spread_bps,
        "STOP_DISTANCE_TOO_LARGE": stop_pct > config.max_stop_pct,
        "EXCESSIVE_CHOP": noise > config.max_noise_ratio,
        "INSUFFICIENT_REMAINING_SPACE": remaining_space_pct < required_space,
    }
    return {
        "data_ready": True,
        "invalidated": invalidated,
        "last_price": last,
        "bid": bid,
        "ask": ask,
        "vwap": vwap,
        "momentum_60s": momentum,
        "relative_strength": relative_strength,
        "noise_ratio": noise,
        "spread_bps": spread_bps,
        "stop_price": stop_price,
        "stop_pct": stop_pct,
        "remaining_space_pct": remaining_space_pct,
        "required_space_pct": required_space,
        "recent_tick_count": len(recent),
        "tick_age_seconds": (at - last_tick[0]).total_seconds(),
        "book_age_seconds": (at - last_book[0]).total_seconds(),
        "gate_flags": gate_flags,
        "gates_pass": not any(gate_flags.values()),
    }


def _net(side: str, entry_price: float, bid: float, ask: float, costs: CostModel) -> tuple[float, float]:
    slip = costs.slippage_bps_each_side / 10000
    if side == "LONG":
        exit_price = bid * (1 - slip)
        gross = exit_price / entry_price - 1
    else:
        exit_price = ask * (1 + slip)
        gross = entry_price / exit_price - 1
    return gross - costs.commission_rate_each_side * 2 - costs.day_trade_sell_tax_rate, exit_price


def _simulate_trade(
    *,
    side: str,
    trigger_time: datetime,
    stop_price: float,
    books: EventSeries,
    costs: CostModel,
    config: WaitForEntryConfig,
) -> dict:
    entry_after = trigger_time + timedelta(seconds=costs.decision_latency_seconds)
    entry = books.first_after(entry_after, config.entry_book_window_seconds)
    if entry is None:
        return {"trade_status": "MISSING_ENTRY_BOOK"}
    entry_time, _row, (entry_bid, entry_ask) = entry
    slip = costs.slippage_bps_each_side / 10000
    entry_price = entry_ask * (1 + slip) if side == "LONG" else entry_bid * (1 - slip)
    entry_mid = (entry_bid + entry_ask) / 2
    structural_risk = entry_mid - stop_price if side == "LONG" else stop_price - entry_mid
    if structural_risk <= 0:
        return {"trade_status": "INVALID_STRUCTURAL_STOP"}
    target_price = entry_mid + config.reward_r_multiple * structural_risk if side == "LONG" else entry_mid - config.reward_r_multiple * structural_risk
    cutoff = trigger_time.replace(hour=10, minute=30, second=0, microsecond=0)
    path = []
    for stamp, _book_row, (bid, ask) in books.between(entry_time, cutoff):
        net_return, exit_price = _net(side, entry_price, bid, ask, costs)
        path.append((stamp, bid, ask, net_return, exit_price))
    fresh = [row for row in path if row[0] >= cutoff - timedelta(seconds=config.exit_freshness_seconds)]
    if not path or not fresh:
        return {"trade_status": "MISSING_FRESH_EXIT_BOOK"}
    exit_row = None
    exit_reason = "FORCE_1030"
    for row in path:
        _stamp, bid, ask, _net_return, _exit_price = row
        if side == "LONG" and bid <= stop_price:
            exit_row, exit_reason = row, "STRUCTURAL_STOP"
            break
        if side == "LONG" and bid >= target_price:
            exit_row, exit_reason = row, "TARGET_1_5R"
            break
        if side == "SHORT" and ask >= stop_price:
            exit_row, exit_reason = row, "STRUCTURAL_STOP"
            break
        if side == "SHORT" and ask <= target_price:
            exit_row, exit_reason = row, "TARGET_1_5R"
            break
    if exit_row is None:
        exit_row = fresh[-1]
    active_path = [row for row in path if row[0] <= exit_row[0]]
    fixed_tp = next((row for row in active_path if row[3] >= config.fixed_path_take_profit_net), None)
    fixed_sl = next((row for row in active_path if row[3] <= config.fixed_path_stop_loss_net), None)
    fixed_tp_time = fixed_tp[0].isoformat() if fixed_tp else ""
    fixed_sl_time = fixed_sl[0].isoformat() if fixed_sl else ""
    first_fixed = "NEITHER"
    if fixed_tp_time and (not fixed_sl_time or fixed_tp_time < fixed_sl_time):
        first_fixed = "PLUS_1_FIRST"
    elif fixed_sl_time:
        first_fixed = "MINUS_1_FIRST"
    return {
        "trade_status": "SIMULATED",
        "entry_time": entry_time.isoformat(),
        "entry_price": entry_price,
        "entry_bid": entry_bid,
        "entry_ask": entry_ask,
        "stop_price": stop_price,
        "target_price": target_price,
        "exit_time": exit_row[0].isoformat(),
        "exit_price": exit_row[4],
        "exit_reason": exit_reason,
        "net_return": exit_row[3],
        "win": exit_row[3] > 0,
        "mfe_net_return": max(row[3] for row in active_path),
        "mae_net_return": min(row[3] for row in active_path),
        "fixed_plus_1_time": fixed_tp_time,
        "fixed_minus_1_time": fixed_sl_time,
        "fixed_barrier_first": first_fixed,
    }


def _track_signal(
    signal: dict,
    *,
    ticks: EventSeries,
    books: EventSeries,
    benchmark: EventSeries,
    costs: CostModel,
    config: WaitForEntryConfig,
) -> dict:
    side = signal["candidate_direction"]
    signal_time = datetime.fromisoformat(signal["checkpoint"])
    cutoff = _checkpoint(signal["date"], config.last_entry_time)
    at = signal_time + timedelta(seconds=config.evaluation_interval_seconds)
    rejection_counts = Counter()
    data_failures = Counter()
    last_snapshot = {}
    evaluation_count = 0
    while at <= cutoff:
        evaluation_count += 1
        snapshot = _market_snapshot(
            side=side, signal_time=signal_time, at=at,
            ticks=ticks, books=books, benchmark=benchmark, config=config,
        )
        last_snapshot = snapshot
        if not snapshot.get("data_ready"):
            data_failures[snapshot.get("reason", "UNKNOWN_DATA_FAILURE")] += 1
            at += timedelta(seconds=config.evaluation_interval_seconds)
            continue
        if snapshot["invalidated"]:
            return {
                **signal,
                "wait_status": "SIGNAL_INVALIDATED",
                "wait_reason": "VWAP_SUPPORT_OR_REBOUND_FAILURE_INVALIDATED",
                "trigger_time": "",
                "evaluation_count": evaluation_count,
                "gate_rejection_counts": json.dumps(rejection_counts, sort_keys=True),
                "data_failure_counts": json.dumps(data_failures, sort_keys=True),
                **{f"trigger_{key}": value for key, value in snapshot.items() if key not in {"gate_flags"}},
            }
        for reason, failed in snapshot["gate_flags"].items():
            if failed:
                rejection_counts[reason] += 1
        if snapshot["gates_pass"]:
            if side == "SHORT" and signal["short_eligibility"] != "ELIGIBLE":
                return {
                    **signal,
                    "wait_status": "BLOCKED_SHORT_ELIGIBILITY",
                    "wait_reason": f"SHORT_ELIGIBILITY_{signal['short_eligibility']}",
                    "trigger_time": at.isoformat(),
                    "evaluation_count": evaluation_count,
                    "gate_rejection_counts": json.dumps(rejection_counts, sort_keys=True),
                    "data_failure_counts": json.dumps(data_failures, sort_keys=True),
                    **{f"trigger_{key}": value for key, value in snapshot.items() if key not in {"gate_flags"}},
                }
            trade = _simulate_trade(
                side=side, trigger_time=at, stop_price=snapshot["stop_price"],
                books=books, costs=costs, config=config,
            )
            return {
                **signal,
                "wait_status": "ENTRY_TRIGGERED" if trade.get("trade_status") == "SIMULATED" else "DATA_INSUFFICIENT",
                "wait_reason": trade.get("trade_status", "UNKNOWN"),
                "trigger_time": at.isoformat(),
                "evaluation_count": evaluation_count,
                "gate_rejection_counts": json.dumps(rejection_counts, sort_keys=True),
                "data_failure_counts": json.dumps(data_failures, sort_keys=True),
                **{f"trigger_{key}": value for key, value in snapshot.items() if key not in {"gate_flags"}},
                **trade,
            }
        at += timedelta(seconds=config.evaluation_interval_seconds)
    final_status = "DATA_INSUFFICIENT" if data_failures and not rejection_counts else "NO_ENTRY"
    return {
        **signal,
        "wait_status": final_status,
        "wait_reason": "NO_FIXED_ENTRY_PATTERN_BY_1015",
        "trigger_time": "",
        "evaluation_count": evaluation_count,
        "gate_rejection_counts": json.dumps(rejection_counts, sort_keys=True),
        "data_failure_counts": json.dumps(data_failures, sort_keys=True),
        **{f"final_{key}": value for key, value in last_snapshot.items() if key not in {"gate_flags"}},
    }


def _metrics(trades: list[dict]) -> dict:
    simulated = [row for row in trades if row.get("trade_status") == "SIMULATED"]
    returns = [float(row["net_return"]) for row in simulated]
    gross_profit = sum(value for value in returns if value > 0)
    gross_loss = -sum(value for value in returns if value < 0)
    equity = peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)
    return {
        "valid_trade_count": len(simulated),
        "win_count": sum(value > 0 for value in returns),
        "win_rate": sum(value > 0 for value in returns) / len(returns) if returns else None,
        "mean_net_return": sum(returns) / len(returns) if returns else None,
        "profit_factor": gross_profit / gross_loss if gross_loss else (None if not gross_profit else "INF"),
        "max_drawdown": max_drawdown if returns else None,
        "mean_mfe": sum(float(row["mfe_net_return"]) for row in simulated) / len(simulated) if simulated else None,
        "mean_mae": sum(float(row["mae_net_return"]) for row in simulated) / len(simulated) if simulated else None,
        "cumulative_compounded_return": equity - 1 if returns else None,
    }


def run(*, baseline_output: Path, watchlist_path: Path, archive_root: Path, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    config = WaitForEntryConfig()
    costs = CostModel()
    baseline_config = DecisionConfig()
    baseline_decisions = [json.loads(line) for line in (baseline_output / "decisions.jsonl").read_text().splitlines() if line]
    diagnostics = list(csv.DictReader((baseline_output.parent / "rejection_diagnostics_20261118" / "threshold_diagnostics.csv").open()))
    diagnostic_by_key = {(row["date"], row["stock_id"], row["checkpoint"]): row for row in diagnostics}
    directional_signals = []
    for row in baseline_decisions:
        checkpoint_label = datetime.fromisoformat(row["checkpoint"]).strftime("%H:%M:%S")
        key = (row["date"], row["stock_id"], checkpoint_label)
        diagnostic = diagnostic_by_key.get(key)
        if not diagnostic or row["executable"] or row["candidate_direction"] not in {"LONG", "SHORT"}:
            continue
        if float(diagnostic["direction_score"]) < config.min_direction_score:
            continue
        directional_signals.append({
            "date": row["date"], "stock_id": row["stock_id"], "stock_name": row.get("stock_name", ""),
            "checkpoint": row["checkpoint"], "baseline_decision": row["decision"],
            "baseline_reasons": "|".join(row["reasons"]), "candidate_direction": row["candidate_direction"],
            "direction_score": float(diagnostic["direction_score"]), "short_eligibility": row["short_eligibility"],
        })
    by_day = defaultdict(list)
    for row in directional_signals:
        by_day[row["date"]].append(row)
    signal_rows = []
    coverage_rows = []
    for day in TRADING_DATES:
        run_dir = _full_session_run(archive_root / "runs", day)
        day_signals = by_day.get(day, [])
        if run_dir is None:
            coverage_rows.append({"date": day, "status": "NO_FULL_SESSION", "directional_signal_count": len(day_signals), "source_run_id": ""})
            continue
        wanted = {row["stock_id"] for row in day_signals}
        ticks_by, books_by, benchmark_rows = _load_events(run_dir, wanted)
        benchmark = EventSeries(benchmark_rows)
        coverage_rows.append({"date": day, "status": "FULL_SESSION", "directional_signal_count": len(day_signals), "source_run_id": run_dir.name})
        for signal in day_signals:
            signal_rows.append(_track_signal(
                signal,
                ticks=EventSeries(ticks_by.get(signal["stock_id"], [])),
                books=EventSeries(books_by.get(signal["stock_id"], []), books=True),
                benchmark=benchmark,
                costs=costs,
                config=config,
            ))
    candidate_rows = []
    for (day, symbol), rows in sorted(defaultdict(list, {
        key: [row for row in signal_rows if (row["date"], row["stock_id"]) == key]
        for key in {(row["date"], row["stock_id"]) for row in signal_rows}
    }).items()):
        rows.sort(key=lambda row: row["checkpoint"])
        trades = [row for row in rows if row.get("trade_status") == "SIMULATED"]
        chosen = min(trades, key=lambda row: row["entry_time"]) if trades else None
        statuses = Counter(row["wait_status"] for row in rows)
        candidate_rows.append({
            "date": day, "stock_id": symbol, "stock_name": rows[0]["stock_name"],
            "signal_count": len(rows), "candidate_status": "TRADED" if chosen else statuses.most_common(1)[0][0],
            "chosen_checkpoint": datetime.fromisoformat(chosen["checkpoint"]).strftime("%H:%M:%S") if chosen else "",
            "chosen_direction": chosen["candidate_direction"] if chosen else "",
            "entry_time": chosen.get("entry_time", "") if chosen else "", "exit_time": chosen.get("exit_time", "") if chosen else "",
            "exit_reason": chosen.get("exit_reason", "") if chosen else "", "net_return": chosen.get("net_return", "") if chosen else "",
            "win": chosen.get("win", "") if chosen else "", "mfe_net_return": chosen.get("mfe_net_return", "") if chosen else "",
            "mae_net_return": chosen.get("mae_net_return", "") if chosen else "",
            "trade_status": "SIMULATED" if chosen else "",
            "suppressed_duplicate_trade_signals": max(0, len(trades) - 1),
            "signal_status_counts": json.dumps(statuses, sort_keys=True),
        })
    candidate_trades = [row for row in candidate_rows if row["candidate_status"] == "TRADED"]
    signal_trades = [row for row in signal_rows if row.get("trade_status") == "SIMULATED"]
    comparison = [
        {"model": "BASELINE_V0_2", "candidate_pool_count": 26, "selected_candidate_count": 0, "signal_count": 78, "valid_trade_count": 0,
         "win_rate": None, "mean_net_return": None, "profit_factor": None, "max_drawdown": None, "mean_mfe": None, "mean_mae": None,
         "interpretation": "09:15 baseline released no trades"},
        {"model": "WAIT_FOR_ENTRY_SIGNAL_LEVEL", "candidate_pool_count": len(candidate_rows), "selected_candidate_count": len({(r['date'], r['stock_id']) for r in signal_trades}),
         "signal_count": len(signal_rows), **_metrics(signal_trades), "interpretation": "overlapping checkpoints; not portfolio performance"},
        {"model": "WAIT_FOR_ENTRY_CANDIDATE_LEVEL", "candidate_pool_count": len(candidate_rows), "selected_candidate_count": len(candidate_trades),
         "signal_count": len(signal_rows), **_metrics(candidate_trades), "interpretation": "at most one earliest fill per stock/day"},
        {"model": "DIRECTION_OBSERVATION", "candidate_pool_count": 26, "selected_candidate_count": 26, "signal_count": 78, "valid_trade_count": 0,
         "win_rate": None, "mean_net_return": None, "profit_factor": None, "max_drawdown": None, "mean_mfe": None, "mean_mae": None,
         "interpretation": "observation only; never releases trades"},
    ]
    terminal_status_counts = Counter()
    gate_evaluation_counts = Counter()
    gate_signal_counts = Counter()
    for row in signal_rows:
        terminal_status_counts[row["wait_status"]] += 1
        for key, count in json.loads(row.get("gate_rejection_counts") or "{}").items():
            gate_evaluation_counts[key] += count
            if count:
                gate_signal_counts[key] += 1
    consistency = {
        "baseline_max_stop_distance": baseline_config.max_stop_pct,
        "meaning_baseline_stop_distance": "maximum structural distance for entry qualification",
        "fixed_path_barriers": [config.fixed_path_stop_loss_net, config.fixed_path_take_profit_net],
        "meaning_fixed_path_barriers": "standardized cost-after outcome diagnostics, not the baseline structural stop",
        "wait_for_entry_exit": "first actual executable book reaching structural stop or 1.5R target; otherwise fresh 10:30 book",
        "definitions_consistent": True,
        "warning": "1.8% and fixed +/-1% answer different questions and must not be compared as the same stop rule",
    }
    summary = {
        "status": "COMPLETE_EXPLORATORY_SMALL_SAMPLE",
        "frozen_config": asdict(config), "frozen_config_sha256": _hash_json(asdict(config)),
        "baseline_decision_config_sha256": _hash_json(asdict(baseline_config)),
        "directional_signal_count": len(directional_signals), "signal_result_count": len(signal_rows),
        "candidate_count": len(candidate_rows), "signal_level_metrics": _metrics(signal_trades),
        "candidate_level_metrics": _metrics(candidate_trades),
        "terminal_status_counts": dict(terminal_status_counts),
        "gate_signal_counts": dict(gate_signal_counts),
        "gate_evaluation_counts": dict(gate_evaluation_counts),
        "consistency": consistency,
        "actual_orders": 0, "actual_fills": 0, "broker_connections_opened": 0, "subscriptions_changed": 0,
    }
    _write_csv(output_dir / "signal_results.csv", signal_rows, ["date", "stock_id", "checkpoint", "wait_status"])
    _write_csv(output_dir / "candidate_results.csv", candidate_rows, ["date", "stock_id", "candidate_status"])
    _write_csv(output_dir / "model_comparison.csv", comparison, ["model"])
    _write_csv(output_dir / "coverage.csv", coverage_rows, ["date", "status"])
    (output_dir / "specification.json").write_text(json.dumps({"config": asdict(config), "hash": _hash_json(asdict(config)), "consistency": consistency}, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    manifest = {
        "status": summary["status"], "source_baseline_output": str(baseline_output),
        "source_hashes": {"decisions.jsonl": _sha(baseline_output / "decisions.jsonl"),
                          "decision_engine.py": _sha(Path(__file__).parents[1] / "external_watchlist_decision_v02" / "decision_engine.py")},
        "artifacts": {path.name: _sha(path) for path in sorted(output_dir.iterdir()) if path.is_file() and path.name != "run_manifest.json" and path.suffix != ".xlsx"},
        "safety": {"actual_orders": 0, "actual_fills": 0, "broker_connections_opened": 0,
                   "subscriptions_changed": 0, "formal_long_files_modified": 0},
    }
    (output_dir / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-output", type=Path, required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(baseline_output=args.baseline_output, watchlist_path=args.watchlist,
                         archive_root=args.archive_root, output_dir=args.output), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
