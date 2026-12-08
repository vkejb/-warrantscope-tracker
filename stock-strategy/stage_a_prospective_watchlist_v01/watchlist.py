from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from cross_sectional_alpha_ranking_v01.config import FEATURE_NAMES
from cross_sectional_alpha_ranking_v01.preprocessing import rank_percentile, topk_indices
from intraday_execution_research_v01.config import CFG as FROZEN_CFG
from prospective_shadow_v01.market_data_provider import ExistingDailyDataProvider
from surge_event_study_v01.features import iter_signal_dates
from upside_opportunity_ranking_v01.models import UpsideModel
from winner_coverage_taxonomy_v01.features import build_taxonomy_features
from winner_coverage_taxonomy_v01.config import FEATURE_NAMES as TAXONOMY_FEATURE_NAMES

from .seal_store import latest_seal


MODULE_DIR = Path(__file__).resolve().parent
MODEL_SPEC = MODULE_DIR.parent / "upside_opportunity_ranking_v01" / "stage_a_model_spec.json"
RUNTIME_DIR = MODULE_DIR / "runtime"
ACTIVATION_DATE = "20260916"
TOP_K = 30


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def frozen_model() -> tuple[UpsideModel, str]:
    raw = MODEL_SPEC.read_bytes()
    if _digest(raw) != FROZEN_CFG.expected_stage_a_spec_sha256:
        raise RuntimeError("published Stage A model-spec hash mismatch")
    spec = json.loads(raw)
    model = UpsideModel(**{**spec["stage_a_primary_model"], "feature_names": tuple(spec["stage_a_primary_model"]["feature_names"]), "coefficients": tuple(spec["stage_a_primary_model"]["coefficients"])})
    if model.name != "LINEAR_RIDGE_MFE10" or model.fingerprint() != FROZEN_CFG.expected_stage_a_model_fingerprint:
        raise RuntimeError("published Stage A model fingerprint mismatch")
    if model.feature_names != FEATURE_NAMES or model.regularization_alpha != 0.1:
        raise RuntimeError("published Stage A feature/alpha contract mismatch")
    return model, _digest(raw)


def build_watchlist(snapshot, signal_date: str, *, price_first: bool = False) -> dict:
    if snapshot.data_through_date != signal_date:
        raise RuntimeError("Stage A input is not physically truncated at signal date")
    model, model_spec_hash = frozen_model()
    blocks = list(iter_signal_dates(snapshot.prepared_stocks, snapshot.benchmark, signal_date, signal_date))
    if len(blocks) != 1 or blocks[0][0] != signal_date:
        raise RuntimeError("Stage A signal date absent from frozen universe calendar")
    contexts = blocks[0][2]
    rows = []
    raw_features = []
    eligible_indices = []
    for observation, stock, index in contexts:
        try:
            taxonomy_vector = build_taxonomy_features(stock, index, snapshot.benchmark)
        except ValueError:
            continue
        if not price_first or 0 < observation.signal_close <= 190:
            eligible_indices.append(len(rows))
        rows.append((str(observation.code), observation.name))
        mapping = dict(zip(TAXONOMY_FEATURE_NAMES, taxonomy_vector))
        raw_features.append(tuple(mapping[name] for name in FEATURE_NAMES))
    if len(rows) < TOP_K:
        raise RuntimeError(f"expected at least 30 eligible stocks; actual {len(rows)}")
    raw = np.asarray(raw_features, dtype=np.float64)
    transformed = np.empty(raw.shape, dtype=np.float32)
    for column in range(raw.shape[1]):
        transformed[:, column] = rank_percentile(raw[:, column], missing_value=0.5)
    scores = model.predict(transformed)
    if len(eligible_indices) < TOP_K:
        raise ValueError("Fewer than 30 eligible stocks after price screening")
    eligible = np.asarray(eligible_indices)
    codes = np.asarray([int(code) for code, _ in rows])
    selected = eligible[topk_indices(scores[eligible], codes[eligible], TOP_K, largest=True)]
    stocks = [
        {"stock_id": rows[int(index)][0], "stock_name": rows[int(index)][1], "rank": rank, "score": float(scores[int(index)])}
        for rank, index in enumerate(selected, 1)
    ]
    if len(stocks) != TOP_K or len({row["stock_id"] for row in stocks}) != TOP_K:
        raise RuntimeError("Stage A Top30 count/identity validation failed")
    content = {
        "schema_version": "1", "signal_date": signal_date,
        "setup": "FROZEN_STAGE_A_TOP30", "mode": "SHADOW_ONLY",
        "stocks": stocks, "model_hash": model.fingerprint(),
        "model_spec_hash": model_spec_hash,
        "config_hash": _digest(_canonical({"activation_date": ACTIVATION_DATE, "top_k": TOP_K, "feature_names": FEATURE_NAMES})),
        "input_hash": snapshot.input_manifest_hash,
        "eligible_stock_count": len(rows),
    }
    if price_first:
        content.update(setup="PRICE_FIRST_TOP30_RESEARCH", maximum_signal_close=190,
                       price_eligible_count=len(eligible_indices))
        content["config_hash"] = _digest(_canonical({"baseline": content["config_hash"],
                                                     "maximum_signal_close": 190}))
    return content


def seal_current(
    archives: list[Path],
    calendar: Path,
    *,
    now: datetime | None = None,
    runtime_dir: Path = RUNTIME_DIR,
    expected_input_hash: str | None = None,
    allow_same_day_recovery: bool = False,
    recovery_reason: str | None = None,
) -> dict:
    local = (now or datetime.now(ZoneInfo("Asia/Taipei"))).astimezone(ZoneInfo("Asia/Taipei"))
    date = local.strftime("%Y%m%d")
    scheduled_window = "14:25" <= local.strftime("%H:%M") <= "16:05"
    recovery_mode = (
        allow_same_day_recovery
        and recovery_reason == "SCHEDULED_LAUNCHER_FAILURE_RECOVERY"
        and "16:05" < local.strftime("%H:%M") <= "23:59"
    )
    if date < ACTIVATION_DATE or (not scheduled_window and not recovery_mode):
        raise RuntimeError("Stage A prospective seal refused outside activation/current-day attempt window")
    snapshot = ExistingDailyDataProvider(archives, trading_calendar_path=calendar).load_through(date)
    if expected_input_hash is not None and snapshot.input_manifest_hash != expected_input_hash:
        raise RuntimeError("Stage A input manifest differs from sealed N input")
    content = build_watchlist(snapshot, date)
    seal_hash = _digest(_canonical(content))
    payload = {**content, "created_at": local.isoformat(), "seal_hash": seal_hash, "status": "SEALED", "actual_orders": 0, "actual_fills": 0, "broker_connections": 0}
    if recovery_mode:
        payload["same_day_recovery"] = {
            "reason": recovery_reason,
            "executed_at_local": local.isoformat(),
            "historical_date_override": False,
        }
    seals = runtime_dir / "seals"
    seals.mkdir(parents=True, exist_ok=True)
    path = seals / f"{date}.json"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = json.loads(path.read_text(encoding="utf-8"))
        old = {key: existing[key] for key in content}
        if _digest(_canonical(old)) != existing.get("seal_hash"):
            raise RuntimeError("existing Stage A seal hash mismatch")
        if old != content:
            raise RuntimeError("duplicate Stage A seal conflicts with sealed input/model")
        return {"status": "ALREADY_SEALED", "signal_date": date, "seal_hash": existing["seal_hash"], "input_hash": existing["input_hash"], "count": len(existing["stocks"]), "stocks": existing["stocks"]}
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    result = {"status": "SEALED", "signal_date": date, "seal_hash": seal_hash, "input_hash": content["input_hash"], "count": TOP_K, "stocks": content["stocks"]}
    if recovery_mode:
        result["same_day_recovery"] = payload["same_day_recovery"]
    return result


def seal_preopen_prior(
    archives: list[Path],
    calendar: Path,
    *,
    expected_input_hash: str,
    now: datetime | None = None,
    runtime_dir: Path = RUNTIME_DIR,
) -> dict:
    """Explicit recovery of yesterday's EOD pool before the next open.

    This is never a retrospective strategy performance observation: the
    immutable seal records its actual creation time and recovery provenance.
    Only the immediately preceding calendar session can be recovered.
    """
    local = (now or datetime.now(ZoneInfo("Asia/Taipei"))).astimezone(ZoneInfo("Asia/Taipei"))
    if not "05:00" <= local.strftime("%H:%M") < "08:50":
        raise RuntimeError("prior-session Stage A recovery is pre-open only")
    from shadow_daily_runner.calendar import read_sessions

    sessions = [day for day in read_sessions(calendar.read_bytes())
                if day < local.date().isoformat()]
    if not sessions:
        raise RuntimeError("no prior trading session in verified calendar")
    target = sessions[-1].replace("-", "")
    snapshot = ExistingDailyDataProvider(archives, trading_calendar_path=calendar).load_through(target)
    if snapshot.input_manifest_hash != expected_input_hash:
        raise RuntimeError("recovery input differs from prepared official input")
    content = build_watchlist(snapshot, target)
    seal_hash = _digest(_canonical(content))
    path = runtime_dir / "seals" / f"{target}.json"
    payload = {**content, "created_at": local.isoformat(), "seal_hash": seal_hash,
               "status": "SEALED", "actual_orders": 0, "actual_fills": 0,
               "broker_connections": 0,
               "preopen_prior_recovery": {
                   "reason": "PRIOR_EOD_READY_AFTER_DAILY_CALENDAR_FAILURE",
                   "executed_at_local": local.isoformat(),
                   "historical_date_override": False,
                   "source_session_date": target,
               }}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = json.loads(path.read_text(encoding="utf-8"))
        old = {key: existing[key] for key in content}
        if _digest(_canonical(old)) != existing.get("seal_hash") or old != content:
            raise RuntimeError("existing prior Stage A seal conflicts with recovery input")
        return {"status": "ALREADY_SEALED", "signal_date": target,
                "seal_hash": existing["seal_hash"], "input_hash": existing["input_hash"],
                "count": len(existing["stocks"]), "path": str(path),
                "actual_orders": 0}
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    return {"status": "SEALED_PREOPEN_PRIOR_RECOVERY", "signal_date": target,
            "seal_hash": seal_hash, "input_hash": content["input_hash"],
            "count": TOP_K, "path": str(path), "actual_orders": 0}
