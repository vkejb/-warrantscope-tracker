"""Read-only challenger list. Run with a dated readiness audit and Stage A seal."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path

from prospective_shadow_v01.market_data_provider import ExistingDailyDataProvider
from .watchlist import _canonical, _digest, build_watchlist


def load_sealed_snapshot(audit_path, seal_path, calendar=None):
    audit = json.loads(audit_path.read_bytes())
    seal = json.loads(seal_path.read_bytes())
    day = seal["signal_date"]
    if not audit["ready"] or audit["target_date"] != day:
        raise ValueError("Daily inputs and seal must refer to the same ready session")
    inputs = audit["active_inputs"]
    provider = ExistingDailyDataProvider(
        [Path(p) for p in inputs["archives"]],
        trading_calendar_path=calendar or Path(inputs["trading_calendar"]),
    )
    # A later refresh can replace the audit pointer while both immutable
    # editions of the same weekly archive remain on disk.
    if inputs["prospective_input_manifest_hash"] != seal["input_hash"]:
        files = list(provider._manifest())
        paths = list(provider.archive_paths)
        for index, path in enumerate(paths):
            marker = f"_official_through_{day}_"
            if marker not in path.name:
                continue
            for candidate in path.parent.glob(path.name.split(marker)[0] + marker + "*.zip"):
                meta = json.loads(Path(str(candidate) + ".metadata.json").read_bytes())
                variant = files.copy()
                variant[index] = replace(files[index], name=candidate.name, bytes=meta["bytes"],
                                         sha256=meta["sha256"])
                if _digest(_canonical([asdict(item) for item in variant])) == seal["input_hash"]:
                    paths[index] = candidate
                    break
        provider = ExistingDailyDataProvider(paths, trading_calendar_path=provider.trading_calendar_path)
    snapshot = provider.load_through(day)
    if snapshot.input_manifest_hash != seal["input_hash"]:
        raise ValueError("Archived input manifest differs from the original selection")
    baseline = build_watchlist(snapshot, day)
    sealed = {key: seal[key] for key in baseline}
    if _digest(_canonical(sealed)) != seal["seal_hash"]:
        raise ValueError("Original list seal mismatch")
    if [s["stock_id"] for s in baseline["stocks"]] != [s["stock_id"] for s in sealed["stocks"]]:
        raise ValueError("Original Top30 ranking did not reproduce")
    if baseline["model_hash"] != seal["model_hash"] or baseline["config_hash"] != seal["config_hash"]:
        raise ValueError("Original ranking identity differs")
    return snapshot, seal


def compare(audit_path, seal_path, calendar=None):
    snapshot, seal = load_sealed_snapshot(audit_path, seal_path, calendar)
    day = seal["signal_date"]
    result = build_watchlist(snapshot, day, price_first=True)
    result["baseline_seal_hash"] = seal["seal_hash"]
    closes = {stock.code: stock.bars[-1].close for stock in snapshot.prepared_stocks
              if stock.bars[-1].date == day}
    for item in result["stocks"]:
        item["prior_close"] = closes[item["stock_id"]]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("seal", type=Path)
    parser.add_argument("--calendar", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.audit, args.seal, args.calendar), ensure_ascii=False, indent=2))
