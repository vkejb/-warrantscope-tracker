from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Mapping

from .backtest import CostModel
from .decision_engine import DecisionConfig
from .extended_analysis import _load_events
from .research import CHECKPOINTS, _checkpoint, _full_session_run, _quote_delay_ms, _received_local, load_watchlist


FIXED_TAKE_PROFIT_NET = 0.01
FIXED_STOP_LOSS_NET = -0.01
ENTRY_WINDOW_SECONDS = 120
EXIT_FRESHNESS_SECONDS = 120


def _write_csv(path: Path, rows: list[dict], fallback: list[str]) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row)) or fallback
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _sha256_json(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def _tick_size(price: float) -> float:
    if price < 10:
        return 0.01
    if price < 50:
        return 0.05
    if price < 100:
        return 0.10
    if price < 500:
        return 0.50
    if price < 1000:
        return 1.00
    return 5.00


def _legal_stock_price(value: object) -> bool:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    if price <= 0 or price >= Decimal("100000"):
        return False
    step = Decimal(str(_tick_size(float(price))))
    return price % step == 0


def _book(row: Mapping[str, object]) -> tuple[float, float] | None:
    try:
        bids = [float(value) for value in row.get("buy_prices", []) if 0 < float(value) < 100000]
        asks = [float(value) for value in row.get("sell_prices", []) if 0 < float(value) < 100000]
    except (TypeError, ValueError):
        return None
    if not bids or not asks or max(bids) >= min(asks):
        return None
    return max(bids), min(asks)


def _last_causal(rows: Iterable[dict], checkpoint: datetime, *, require_book: bool = False) -> dict | None:
    valid = []
    for row in rows:
        try:
            received = _received_local(row)
        except (KeyError, ValueError):
            continue
        if received <= checkpoint and (not require_book or _book(row) is not None):
            valid.append((received, row))
    return max(valid, key=lambda item: item[0], default=(None, None))[1]


def _gate_flags(decision: dict, config: DecisionConfig) -> dict[str, bool]:
    features = decision["features"]
    direction = decision["candidate_direction"]
    stop = features["long_stop_pct"] if direction == "LONG" else features["short_stop_pct"]
    return {
        "SPREAD_TOO_WIDE": features["spread_bps"] > config.max_spread_bps,
        "OPENING_RANGE_TOO_LARGE": features["range_pct"] > config.max_range_pct,
        "EXCESSIVE_CHOP": features["noise_ratio"] > config.max_noise_ratio,
        "STOP_DISTANCE_TOO_LARGE": stop > config.max_stop_pct,
        "DIRECTION_SCORE_BELOW_GATE": float(decision["quality_components"]["direction_score"]) < config.min_direction_score,
        "SHORT_ELIGIBILITY_NOT_ELIGIBLE": direction == "SHORT" and decision["short_eligibility"] != "ELIGIBLE",
    }


def _direction_components(decision: dict, config: DecisionConfig) -> dict:
    f = decision["features"]
    direction = decision["candidate_direction"]
    if direction == "LONG":
        components = {
            "relative_strength_pass": f["relative_strength"] >= config.min_relative_strength,
            "vwap_edge_pass": f["vwap_edge"] >= config.min_vwap_edge,
            "momentum_pass": f["momentum_3m"] >= config.min_momentum,
            "opening_position_pass": f["opening_range_position"] >= config.min_opening_position_long,
            "benchmark_direction_pass": f["benchmark_return"] >= 0,
        }
    else:
        components = {
            "relative_strength_pass": f["relative_strength"] <= -config.min_relative_strength,
            "vwap_edge_pass": f["vwap_edge"] <= -config.min_vwap_edge,
            "momentum_pass": f["momentum_3m"] <= -config.min_momentum,
            "opening_position_pass": f["opening_range_position"] <= config.max_opening_position_short,
            "benchmark_direction_pass": f["benchmark_return"] <= 0,
        }
    components["direction_score"] = sum(components.values())
    return components


def _diagnostic_row(
    decision: dict,
    *,
    ticks: list[dict],
    books: list[dict],
    config: DecisionConfig,
) -> dict:
    checkpoint = datetime.fromisoformat(decision["checkpoint"])
    last_tick = _last_causal(ticks, checkpoint)
    last_book = _last_causal(books, checkpoint, require_book=True)
    f = decision["features"]
    components = _direction_components(decision, config)
    enriched = {**decision, "quality_components": components}
    flags = _gate_flags(enriched, config)
    violations = [name for name, failed in flags.items() if failed]
    bid, ask = _book(last_book) if last_book else (None, None)
    bid_values = list(last_book.get("buy_prices", [])) if last_book else []
    ask_values = list(last_book.get("sell_prices", [])) if last_book else []
    try:
        bid_numbers = [float(value) for value in bid_values if float(value) > 0]
        ask_numbers = [float(value) for value in ask_values if float(value) > 0]
        conversion_ok = bool(bid_numbers and ask_numbers)
    except (TypeError, ValueError):
        bid_numbers, ask_numbers, conversion_ok = [], [], False
    ordering_ok = (
        conversion_ok
        and bid_numbers == sorted(bid_numbers, reverse=True)
        and ask_numbers == sorted(ask_numbers)
        and max(bid_numbers) < min(ask_numbers)
    )
    tick_size = _tick_size((bid + ask) / 2) if bid is not None and ask is not None else None
    spread_ticks = (ask - bid) / tick_size if tick_size and bid is not None and ask is not None else None
    stop_pct = f["long_stop_pct"] if decision["candidate_direction"] == "LONG" else f["short_stop_pct"]
    primary = decision["reasons"][0] if decision.get("reasons") else ""
    return {
        "date": decision["date"],
        "stock_id": decision["stock_id"],
        "stock_name": decision.get("stock_name", ""),
        "checkpoint": checkpoint.strftime("%H:%M:%S"),
        "baseline_decision": decision["decision"],
        "candidate_direction": decision["candidate_direction"],
        "direction_only_observation": decision["candidate_direction"],
        "executable": decision["executable"],
        "primary_rejection_reason": primary,
        "all_violations": "|".join(violations),
        "violation_count": len(violations),
        "spread_bps": f["spread_bps"],
        "spread_limit_bps": config.max_spread_bps,
        "spread_pass": not flags["SPREAD_TOO_WIDE"],
        "spread_ticks": spread_ticks,
        "best_bid": bid,
        "best_ask": ask,
        "ordinary_stock_tick_size": tick_size,
        "bid_legal_tick": _legal_stock_price(bid) if bid is not None else False,
        "ask_legal_tick": _legal_stock_price(ask) if ask is not None else False,
        "book_conversion_ok": conversion_ok,
        "book_level_ordering_ok": ordering_ok,
        "selected_stop_pct": stop_pct,
        "stop_limit_pct": config.max_stop_pct,
        "stop_pass": not flags["STOP_DISTANCE_TOO_LARGE"],
        "long_stop_pct": f["long_stop_pct"],
        "short_stop_pct": f["short_stop_pct"],
        "last_price": f["last_price"],
        "vwap": f["vwap"],
        "vwap_edge": f["vwap_edge"],
        "relative_strength": f["relative_strength"],
        "stock_return": f["stock_return"],
        "benchmark_return": f["benchmark_return"],
        "momentum_3m": f["momentum_3m"],
        "opening_range_position": f["opening_range_position"],
        "opening_range_pct": f["range_pct"],
        "opening_range_limit_pct": config.max_range_pct,
        "opening_range_pass": not flags["OPENING_RANGE_TOO_LARGE"],
        "noise_ratio": f["noise_ratio"],
        "noise_limit": config.max_noise_ratio,
        "noise_pass": not flags["EXCESSIVE_CHOP"],
        "direction_score": components["direction_score"],
        "direction_score_min": config.min_direction_score,
        "direction_score_pass": not flags["DIRECTION_SCORE_BELOW_GATE"],
        **{key: value for key, value in components.items() if key != "direction_score"},
        "quality_score": decision["quality_score"],
        "last_tick_received_at": last_tick.get("received_at", "") if last_tick else "",
        "last_book_received_at": last_book.get("received_at", "") if last_book else "",
        "last_tick_age_seconds": (checkpoint - _received_local(last_tick)).total_seconds() if last_tick else "",
        "last_book_age_seconds": (checkpoint - _received_local(last_book)).total_seconds() if last_book else "",
        "last_tick_quote_time": last_tick.get("quote_time", "") if last_tick else "",
        "last_tick_exchange_to_receive_delay_ms": _quote_delay_ms(last_tick) if last_tick else "",
        "freshness_limit_seconds": config.max_last_tick_age_seconds,
        "short_eligibility": decision["short_eligibility"],
        "short_eligibility_pass": not flags["SHORT_ELIGIBILITY_NOT_ELIGIBLE"],
    }


def _net_path(
    *,
    direction: str,
    checkpoint: datetime,
    books: list[dict],
    costs: CostModel,
) -> dict:
    valid = sorted(
        (_received_local(row), *_book(row))
        for row in books
        if _book(row) is not None and _received_local(row) <= checkpoint.replace(hour=10, minute=30, second=0, microsecond=0)
    )
    entry_after = checkpoint + timedelta(seconds=costs.decision_latency_seconds)
    entry_candidates = [row for row in valid if entry_after <= row[0] <= entry_after + timedelta(seconds=ENTRY_WINDOW_SECONDS)]
    if not entry_candidates:
        return {"market_executable": False, "execution_reason": "NO_VALID_BOOK_WITHIN_ENTRY_WINDOW"}
    entry_time, entry_bid, entry_ask = entry_candidates[0]
    slip = costs.slippage_bps_each_side / 10000.0
    entry_price = entry_ask * (1 + slip) if direction == "LONG" else entry_bid * (1 - slip)
    fee_rate = costs.commission_rate_each_side * 2 + costs.day_trade_sell_tax_rate
    path = []
    for received, bid, ask in valid:
        if received < entry_time:
            continue
        if direction == "LONG":
            exit_price = bid * (1 - slip)
            gross = exit_price / entry_price - 1
            mid_move = ((bid + ask) / 2) / ((entry_bid + entry_ask) / 2) - 1
        else:
            exit_price = ask * (1 + slip)
            gross = entry_price / exit_price - 1
            mid_move = 1 - ((bid + ask) / 2) / ((entry_bid + entry_ask) / 2)
        path.append((received, gross - fee_rate, gross, mid_move, bid, ask, exit_price))
    cutoff = checkpoint.replace(hour=10, minute=30, second=0, microsecond=0)
    final_rows = [row for row in path if cutoff - timedelta(seconds=EXIT_FRESHNESS_SECONDS) <= row[0] <= cutoff]
    if not path or not final_rows:
        return {"market_executable": False, "execution_reason": "NO_FRESH_EXECUTABLE_EXIT_NEAR_1030"}
    first_take_profit = next((row for row in path if row[1] >= FIXED_TAKE_PROFIT_NET), None)
    first_stop_loss = next((row for row in path if row[1] <= FIXED_STOP_LOSS_NET), None)
    first_hit = next((row for row in path if row[1] >= FIXED_TAKE_PROFIT_NET or row[1] <= FIXED_STOP_LOSS_NET), None)
    if first_hit is None:
        barrier = "NEITHER"
        barrier_time = ""
    elif first_hit[1] >= FIXED_TAKE_PROFIT_NET:
        barrier = "TAKE_PROFIT_FIRST"
        barrier_time = first_hit[0].isoformat()
    else:
        barrier = "STOP_LOSS_FIRST"
        barrier_time = first_hit[0].isoformat()
    segments: list[tuple[datetime, datetime]] = []
    segment_start = None
    previous_time = None
    for row in path:
        if row[1] > 0 and segment_start is None:
            segment_start = row[0]
        elif row[1] <= 0 and segment_start is not None:
            segments.append((segment_start, previous_time or row[0]))
            segment_start = None
        previous_time = row[0]
    if segment_start is not None:
        segments.append((segment_start, previous_time or segment_start))
    final = final_rows[-1]
    mfe = max(path, key=lambda row: row[1])
    mae = min(path, key=lambda row: row[1])
    return {
        "market_executable": True,
        "execution_reason": "VALID_ENTRY_AND_EXIT_BOOKS",
        "entry_time": entry_time.isoformat(),
        "entry_bid": entry_bid,
        "entry_ask": entry_ask,
        "entry_price_after_slippage": entry_price,
        "exit_time_1030": final[0].isoformat(),
        "exit_bid_1030": final[4],
        "exit_ask_1030": final[5],
        "exit_price_after_slippage_1030": final[6],
        "final_gross_return": final[2],
        "final_net_return": final[1],
        "direction_correct_to_1030": final[3] > 0,
        "mfe_net_return": mfe[1],
        "mfe_time": mfe[0].isoformat(),
        "mae_net_return": mae[1],
        "mae_time": mae[0].isoformat(),
        "max_favorable_mid_move": max(row[3] for row in path),
        "max_adverse_mid_move": min(row[3] for row in path),
        "fixed_take_profit_net": FIXED_TAKE_PROFIT_NET,
        "fixed_stop_loss_net": FIXED_STOP_LOSS_NET,
        "first_fixed_barrier": barrier,
        "first_fixed_barrier_time": barrier_time,
        "first_take_profit_time": first_take_profit[0].isoformat() if first_take_profit else "",
        "first_stop_loss_time": first_stop_loss[0].isoformat() if first_stop_loss else "",
        "seconds_to_first_take_profit": (first_take_profit[0] - entry_time).total_seconds() if first_take_profit else "",
        "seconds_to_first_stop_loss": (first_stop_loss[0] - entry_time).total_seconds() if first_stop_loss else "",
        "positive_net_opportunity": mfe[1] > 0,
        "fixed_target_before_stop": barrier == "TAKE_PROFIT_FIRST",
        "mfe_to_abs_mae_ratio": mfe[1] / abs(mae[1]) if mae[1] < 0 else "",
        "observed_path_seconds": (path[-1][0] - entry_time).total_seconds(),
        "positive_net_segment_count": len(segments),
        "longest_positive_net_segment_seconds": max(((end - start).total_seconds() for start, end in segments), default=0.0),
        "book_observation_count": len(path),
        "avoided_loss_at_1030": max(0.0, -final[1]),
        "max_observed_missed_net_opportunity": max(0.0, mfe[1]),
    }


def _opportunity_row(decision: dict, diagnostic: dict, books: list[dict], costs: CostModel) -> dict:
    path = _net_path(
        direction=decision["candidate_direction"],
        checkpoint=datetime.fromisoformat(decision["checkpoint"]),
        books=books,
        costs=costs,
    )
    short_qualified = decision["candidate_direction"] != "SHORT" or decision["short_eligibility"] == "ELIGIBLE"
    assessment = "NOT_MARKET_EXECUTABLE"
    if path.get("market_executable"):
        if path["first_fixed_barrier"] == "STOP_LOSS_FIRST":
            assessment = "RISK_BLOCK_AVOIDED_FIXED_STOP_FIRST"
        elif path["first_fixed_barrier"] == "TAKE_PROFIT_FIRST":
            assessment = "POSSIBLE_OVERCONSERVATIVE_FIXED_TARGET_FIRST"
        elif path["final_net_return"] < 0 and not path["positive_net_opportunity"]:
            assessment = "RISK_BLOCK_NO_POSITIVE_NET_WINDOW"
        elif path["positive_net_opportunity"]:
            assessment = "MIXED_SMALL_OR_TRANSIENT_OPPORTUNITY"
        else:
            assessment = "RISK_BLOCK_NEGATIVE_BY_1030"
    return {
        "date": decision["date"],
        "stock_id": decision["stock_id"],
        "stock_name": decision.get("stock_name", ""),
        "checkpoint": datetime.fromisoformat(decision["checkpoint"]).strftime("%H:%M:%S"),
        "baseline_decision": decision["decision"],
        "original_direction": decision["candidate_direction"],
        "original_reasons": "|".join(decision["reasons"]),
        "all_gate_violations": diagnostic["all_violations"],
        "signal_correct_definition": "positive signed midpoint move from entry book to fresh 10:30 book",
        "opportunity_definition": "positive cost-after net path; fixed quality target requires +1% net before -1% net",
        "actual_trade_qualification": False,
        "short_eligibility_qualified": short_qualified,
        "rejection_assessment": assessment,
        **path,
    }


def _subscription_audit(*, watchlist: list[dict], archive_root: Path) -> dict:
    by_date: dict[str, list[str]] = defaultdict(list)
    for row in watchlist:
        by_date[row["date"]].append(row["stock_id"])
    daily = []
    clean_counts = []
    for day, symbols in sorted(by_date.items()):
        run = _full_session_run(archive_root / "runs", day)
        if run is None:
            daily.append({"date": day, "status": "NO_FULL_SESSION", "candidate_count": len(symbols)})
            continue
        manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
        watch = json.loads((run / "watchlist.json").read_text(encoding="utf-8"))
        subscribed = {
            str(row["stock_id"])
            for row in (
                list(watch.get("stocks", []))
                + list(watch.get("market_context", []))
                + list(watch.get("expanded_shadow_universe", {}).get("stocks", []))
            )
        }
        overlap = [symbol for symbol in symbols if symbol in subscribed]
        absent = [symbol for symbol in symbols if symbol not in subscribed]
        count = int(manifest.get("subscription_count", len(subscribed)))
        clean_counts.append(count)
        daily.append({
            "date": day,
            "status": "FULL_SESSION",
            "source_run_id": run.name,
            "existing_subscription_count": count,
            "external_already_subscribed_count": len(overlap),
            "external_absent_count": len(absent),
            "external_already_subscribed": overlap,
            "external_absent": absent,
            "projected_count_if_union_added": count + len(absent),
            "callback_error_count": int(manifest.get("event_counts", {}).get("callback_errors", 0)),
        })
    return {
        "documented_per_call_limit": 200,
        "documented_account_total_limit": None,
        "historical_clean_full_session_max_subscription_count_in_scope": max(clean_counts, default=None),
        "daily": daily,
        "conclusion": "ISOLATED_PLAN_ONLY_ACCOUNT_TOTAL_LIMIT_UNVERIFIED",
        "safe_design": {
            "connection_policy": "reuse existing collector union only after offline/UAT proof; never open a second SPARK connection",
            "input_deadline": "08:55 Asia/Taipei",
            "fail_closed_conditions": [
                "candidate file missing or not exactly 10 unique symbols",
                "candidate file timestamp after 08:55",
                "symbol market identity unresolved",
                "subscription call rejected or evidence missing",
                "any candidate lacks fresh tick and valid five-level book at checkpoint",
                "callback errors, stream gap, or archive write failure",
            ],
            "formal_long_isolation": "research decisions read append-only archive only and cannot alter formal LONG selection or orders",
        },
        "actual_connections_opened": 0,
        "actual_subscriptions_changed": 0,
        "actual_orders": 0,
    }


def run(*, base_output: Path, watchlist_path: Path, archive_root: Path, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    config = DecisionConfig()
    costs = CostModel()
    decisions = [json.loads(line) for line in (base_output / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if line]
    coverage = list(csv.DictReader((base_output / "coverage.csv").open(encoding="utf-8")))
    complete_keys = {(row["date"], row["stock_id"]) for row in coverage if row["coverage"] == "COMPLETE"}
    ready = [row for row in decisions if (row["date"], row["stock_id"]) in complete_keys]
    if len(complete_keys) != 26 or len(ready) != 26 * len(CHECKPOINTS):
        raise RuntimeError(f"expected 26 complete candidates x 3 checkpoints, got {len(complete_keys)} and {len(ready)}")

    diagnostics = []
    opportunities = []
    direction_observations = []
    data_audit = []
    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in ready:
        by_day[row["date"]].append(row)
    for day, day_decisions in sorted(by_day.items()):
        run_dir = _full_session_run(archive_root / "runs", day)
        if run_dir is None:
            raise RuntimeError(f"full session disappeared for {day}")
        wanted = {row["stock_id"] for row in day_decisions}
        ticks_by, books_by, _ = _load_events(run_dir, wanted)
        for row in day_decisions:
            components = _direction_components(row, config)
            decision = {**row, "quality_components": components}
            diagnostic = _diagnostic_row(
                decision,
                ticks=ticks_by.get(row["stock_id"], []),
                books=books_by.get(row["stock_id"], []),
                config=config,
            )
            diagnostics.append(diagnostic)
            direction_observations.append({
                "date": row["date"],
                "stock_id": row["stock_id"],
                "stock_name": row.get("stock_name", ""),
                "checkpoint": datetime.fromisoformat(row["checkpoint"]).strftime("%H:%M:%S"),
                "baseline_decision": row["decision"],
                "observation_direction": row["candidate_direction"],
                "trade_release_allowed": False,
                "short_eligibility": row["short_eligibility"],
                **_net_path(
                    direction=row["candidate_direction"],
                    checkpoint=datetime.fromisoformat(row["checkpoint"]),
                    books=books_by.get(row["stock_id"], []),
                    costs=costs,
                ),
            })
            if row["decision"] == "NO_TRADE":
                opportunities.append(_opportunity_row(row, diagnostic, books_by.get(row["stock_id"], []), costs))
        for symbol in sorted(wanted):
            symbol_rows = [row for row in diagnostics if row["date"] == day and row["stock_id"] == symbol]
            stream_books = [row for row in books_by.get(symbol, []) if _received_local(row) <= _checkpoint(day, "10:30:00")]
            stream_ticks = [row for row in ticks_by.get(symbol, []) if _received_local(row) <= _checkpoint(day, "10:30:00")]
            valid_book_count = invalid_book_count = illegal_book_price_count = 0
            for stream_book in stream_books:
                parsed = _book(stream_book)
                if parsed is None:
                    invalid_book_count += 1
                    continue
                valid_book_count += 1
                raw_prices = list(stream_book.get("buy_prices", [])) + list(stream_book.get("sell_prices", []))
                if any(not _legal_stock_price(value) for value in raw_prices if str(value) not in {"", "0", "0.0"}):
                    illegal_book_price_count += 1
            tick_prices = []
            delays = []
            for stream_tick in stream_ticks:
                try:
                    price = float(stream_tick.get("deal_price", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if price > 0:
                    tick_prices.append(price)
                delay = _quote_delay_ms(stream_tick)
                if delay is not None:
                    delays.append(delay)
            data_audit.append({
                "date": day,
                "stock_id": symbol,
                "checkpoint_count": len(symbol_rows),
                "all_checkpoint_books_convert": all(row["book_conversion_ok"] for row in symbol_rows),
                "all_checkpoint_book_levels_ordered": all(row["book_level_ordering_ok"] for row in symbol_rows),
                "all_checkpoint_bid_ticks_legal": all(row["bid_legal_tick"] for row in symbol_rows),
                "all_checkpoint_ask_ticks_legal": all(row["ask_legal_tick"] for row in symbol_rows),
                "max_tick_age_seconds": max(float(row["last_tick_age_seconds"]) for row in symbol_rows),
                "max_book_age_seconds": max(float(row["last_book_age_seconds"]) for row in symbol_rows),
                "max_abs_tick_quote_delay_ms": max(
                    (
                        abs(float(row["last_tick_exchange_to_receive_delay_ms"]))
                        for row in symbol_rows
                        if row["last_tick_exchange_to_receive_delay_ms"] not in {"", None}
                    ),
                    default="",
                ),
                "stream_book_row_count_to_1030": len(stream_books),
                "stream_valid_two_sided_book_count_to_1030": valid_book_count,
                "stream_invalid_or_locked_book_count_to_1030": invalid_book_count,
                "stream_book_rows_with_illegal_tick_price": illegal_book_price_count,
                "stream_positive_trade_tick_count_to_1030": len(tick_prices),
                "stream_trade_ticks_on_legal_grid": all(_legal_stock_price(price) for price in tick_prices),
                "min_exchange_to_receive_delay_ms": min(delays, default=""),
                "max_exchange_to_receive_delay_ms": max(delays, default=""),
                "negative_delay_observation_count": sum(delay < 0 for delay in delays),
            })

    gate_names = list(_gate_flags({**ready[0], "quality_components": _direction_components(ready[0], config)}, config))
    baseline_rejected = [row for row in diagnostics if not row["executable"]]
    no_trade = [row for row in diagnostics if row["baseline_decision"] == "NO_TRADE"]
    intercept_rows = []
    for gate in gate_names:
        affected = [row for row in baseline_rejected if gate in row["all_violations"].split("|")]
        sole = [row for row in baseline_rejected if row["all_violations"] == gate]
        no_trade_affected = [row for row in no_trade if gate in row["all_violations"].split("|")]
        becomes_executable = []
        for row in baseline_rejected:
            violations = [name for name in row["all_violations"].split("|") if name]
            if violations == [gate]:
                becomes_executable.append(row)
        intercept_rows.append({
            "gate": gate,
            "threshold": {
                "SPREAD_TOO_WIDE": config.max_spread_bps,
                "OPENING_RANGE_TOO_LARGE": config.max_range_pct,
                "EXCESSIVE_CHOP": config.max_noise_ratio,
                "STOP_DISTANCE_TOO_LARGE": config.max_stop_pct,
                "DIRECTION_SCORE_BELOW_GATE": config.min_direction_score,
                "SHORT_ELIGIBILITY_NOT_ELIGIBLE": "ELIGIBLE",
            }[gate],
            "affected_rejected_checkpoint_count": len(affected),
            "affected_rejected_checkpoint_rate": len(affected) / len(baseline_rejected),
            "affected_no_trade_count": len(no_trade_affected),
            "affected_no_trade_rate": len(no_trade_affected) / len(no_trade),
            "sole_violation_count": len(sole),
            "sole_violation_rate": len(sole) / len(baseline_rejected),
            "would_pass_if_only_this_gate_removed": len(becomes_executable),
        })
    overlaps = Counter(row["all_violations"] or "NONE" for row in baseline_rejected)
    overlap_rows = [
        {"violation_combination": key, "checkpoint_count": count, "rejected_checkpoint_rate": count / len(baseline_rejected)}
        for key, count in overlaps.most_common()
    ]
    checkpoint_intercepts = []
    for checkpoint_value in CHECKPOINTS:
        label = checkpoint_value
        checkpoint_rejected = [row for row in baseline_rejected if row["checkpoint"] == label]
        for gate in gate_names:
            affected = [row for row in checkpoint_rejected if gate in row["all_violations"].split("|")]
            sole = [row for row in checkpoint_rejected if row["all_violations"] == gate]
            checkpoint_intercepts.append({
                "checkpoint": label,
                "gate": gate,
                "rejected_count": len(checkpoint_rejected),
                "affected_count": len(affected),
                "affected_rate": len(affected) / len(checkpoint_rejected),
                "sole_violation_count": len(sole),
                "sole_violation_rate": len(sole) / len(checkpoint_rejected),
                "would_pass_if_only_this_gate_removed": len(sole),
            })

    fixed_target = [row for row in opportunities if row.get("first_fixed_barrier") == "TAKE_PROFIT_FIRST"]
    fixed_stop = [row for row in opportunities if row.get("first_fixed_barrier") == "STOP_LOSS_FIRST"]
    neither = [row for row in opportunities if row.get("first_fixed_barrier") == "NEITHER"]
    executable = [row for row in opportunities if row.get("market_executable")]
    positive = [row for row in executable if row.get("positive_net_opportunity")]
    correct = [row for row in executable if row.get("direction_correct_to_1030")]
    opportunity_summary = {
        "analysis_unit": "73 baseline NO_TRADE checkpoint signals among 26 complete candidates",
        "no_trade_signal_count": len(opportunities),
        "market_executable_count": len(executable),
        "direction_correct_to_1030_count": len(correct),
        "direction_correct_to_1030_rate": len(correct) / len(executable) if executable else None,
        "positive_net_window_count": len(positive),
        "positive_net_window_rate": len(positive) / len(executable) if executable else None,
        "fixed_target_first_count": len(fixed_target),
        "fixed_stop_first_count": len(fixed_stop),
        "neither_fixed_barrier_count": len(neither),
        "fixed_target_first_rate": len(fixed_target) / len(executable) if executable else None,
        "fixed_stop_first_rate": len(fixed_stop) / len(executable) if executable else None,
        "mean_final_net_return": sum(row["final_net_return"] for row in executable) / len(executable) if executable else None,
        "mean_mfe_net_return": sum(row["mfe_net_return"] for row in executable) / len(executable) if executable else None,
        "mean_mae_net_return": sum(row["mae_net_return"] for row in executable) / len(executable) if executable else None,
        "sum_avoided_loss_at_1030": sum(row["avoided_loss_at_1030"] for row in executable),
        "sum_max_observed_missed_net_opportunity": sum(row["max_observed_missed_net_opportunity"] for row in executable),
        "warning": "checkpoint signals from the same stock/day overlap and are not independent trades; maxima are descriptive, not achievable perfect exits",
    }
    direction_market = [row for row in direction_observations if row.get("market_executable")]
    direction_only_summary = {
        "observation_count": len(direction_observations),
        "trade_release_count": 0,
        "market_executable_count": len(direction_market),
        "direction_correct_to_1030_count": sum(row.get("direction_correct_to_1030") is True for row in direction_market),
        "positive_net_window_count": sum(row.get("positive_net_opportunity") is True for row in direction_market),
        "fixed_target_first_count": sum(row.get("first_fixed_barrier") == "TAKE_PROFIT_FIRST" for row in direction_market),
        "fixed_stop_first_count": sum(row.get("first_fixed_barrier") == "STOP_LOSS_FIRST" for row in direction_market),
        "interpretation": "observation only; no trade qualification and no parameter selection",
    }
    checkpoint_opportunity_rows = []
    for checkpoint_value in CHECKPOINTS:
        rows = [row for row in opportunities if row["checkpoint"] == checkpoint_value]
        market = [row for row in rows if row.get("market_executable")]
        checkpoint_opportunity_rows.append({
            "checkpoint": checkpoint_value,
            "no_trade_count": len(rows),
            "market_executable_count": len(market),
            "not_market_executable_count": len(rows) - len(market),
            "direction_correct_to_1030_count": sum(row.get("direction_correct_to_1030") is True for row in market),
            "positive_net_window_count": sum(row.get("positive_net_opportunity") is True for row in market),
            "fixed_take_profit_first_count": sum(row.get("first_fixed_barrier") == "TAKE_PROFIT_FIRST" for row in market),
            "fixed_stop_loss_first_count": sum(row.get("first_fixed_barrier") == "STOP_LOSS_FIRST" for row in market),
            "mean_final_net_return": sum(row["final_net_return"] for row in market) / len(market) if market else "",
            "mean_mfe_net_return": sum(row["mfe_net_return"] for row in market) / len(market) if market else "",
            "mean_mae_net_return": sum(row["mae_net_return"] for row in market) / len(market) if market else "",
        })

    baseline = {
        "decision_config": asdict(config),
        "decision_config_sha256": _sha256_json(asdict(config)),
        "cost_model": asdict(costs),
        "cost_model_sha256": _sha256_json(asdict(costs)),
        "source_decision_engine_sha256": hashlib.sha256((Path(__file__).parent / "decision_engine.py").read_bytes()).hexdigest(),
        "baseline_modified": False,
        "research_fixed_barriers": {"take_profit_net": FIXED_TAKE_PROFIT_NET, "stop_loss_net": FIXED_STOP_LOSS_NET},
    }
    subscription = _subscription_audit(watchlist=load_watchlist(watchlist_path), archive_root=archive_root)
    summary = {
        "status": "COMPLETE_DESCRIPTIVE_SMALL_SAMPLE",
        "complete_candidate_count": len(complete_keys),
        "checkpoint_diagnostic_count": len(diagnostics),
        "baseline_rejected_checkpoint_count": len(baseline_rejected),
        "baseline_no_trade_checkpoint_count": len(no_trade),
        "baseline_wait_checkpoint_count": sum(row["baseline_decision"] == "WAIT" for row in diagnostics),
        "baseline_executable_checkpoint_count": sum(row["executable"] for row in diagnostics),
        "data_audit_all_pass": all(
            row["all_checkpoint_books_convert"]
            and row["all_checkpoint_book_levels_ordered"]
            and row["all_checkpoint_bid_ticks_legal"]
            and row["all_checkpoint_ask_ticks_legal"]
            and row["stream_book_rows_with_illegal_tick_price"] == 0
            and row["stream_trade_ticks_on_legal_grid"]
            for row in data_audit
        ),
        "gate_intercepts": intercept_rows,
        "opportunity": opportunity_summary,
        "actual_orders": 0,
        "actual_fills": 0,
        "broker_connections_opened": 0,
        "subscriptions_changed": 0,
    }

    _write_csv(output_dir / "threshold_diagnostics.csv", diagnostics, ["date", "stock_id", "checkpoint"])
    _write_csv(output_dir / "gate_intercepts.csv", intercept_rows, ["gate"])
    _write_csv(output_dir / "checkpoint_gate_intercepts.csv", checkpoint_intercepts, ["checkpoint", "gate"])
    _write_csv(output_dir / "gate_overlaps.csv", overlap_rows, ["violation_combination"])
    _write_csv(output_dir / "opportunity_analysis.csv", opportunities, ["date", "stock_id", "checkpoint"])
    _write_csv(output_dir / "direction_only_observations.csv", direction_observations, ["date", "stock_id", "checkpoint"])
    _write_csv(output_dir / "checkpoint_opportunity_summary.csv", checkpoint_opportunity_rows, ["checkpoint"])
    _write_csv(output_dir / "market_data_audit.csv", data_audit, ["date", "stock_id"])
    case_rows = [row for row in diagnostics if row["date"] == "20261118" and row["stock_id"] == "4916"]
    _write_csv(output_dir / "case_20261118_4916_detailed.csv", case_rows, ["date", "stock_id", "checkpoint"])
    (output_dir / "baseline_freeze.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "opportunity_summary.json").write_text(json.dumps(opportunity_summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "direction_only_summary.json").write_text(json.dumps(direction_only_summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "subscription_capacity_audit.json").write_text(json.dumps(subscription, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = {
        "status": summary["status"],
        "source_base_output": str(base_output),
        "source_decisions_sha256": hashlib.sha256((base_output / "decisions.jsonl").read_bytes()).hexdigest(),
        "baseline": baseline,
        "artifacts": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(output_dir.iterdir())
            if path.is_file()
            and path.name != "run_manifest.json"
            and path.suffix != ".xlsx"
            and not path.name.endswith(".inspect.ndjson")
        },
        "safety": {
            "actual_orders": 0,
            "actual_fills": 0,
            "broker_connections_opened": 0,
            "subscriptions_changed": 0,
            "formal_long_files_modified": 0,
        },
    }
    (output_dir / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-output", type=Path, required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(
        base_output=args.base_output,
        watchlist_path=args.watchlist,
        archive_root=args.archive_root,
        output_dir=args.output,
    ), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
