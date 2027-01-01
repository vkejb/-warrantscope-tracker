"""Read-only calendar bridge for the daily report and morning shadow collector."""
from datetime import date
import json
from .calendar import build_trading_calendar, read_sessions
from .io_utils import sha256_bytes
from .sources import SourceSnapshot


def _check(ok):
    if not ok:
        raise ValueError("inconsistent calendar evidence")


def _derive(path, year, closures=()):
    raw = path.read_bytes()
    info = json.loads(path.with_suffix(".metadata.json").read_text())
    _check(info["source"] == "twse_calendar" and sha256_bytes(raw) == info["sha256"] == path.stem)
    snapshot = SourceSnapshot(info["source"], info["request_url"], info["retrieved_at_utc"],
                              path.stem, path, raw)
    return build_trading_calendar(snapshot, year, ad_hoc_closures=closures)


def session_dates(path, target):
    meta = json.loads(path.with_suffix(".metadata.json").read_text())
    data = path.read_bytes()
    _check(sha256_bytes(data) == meta["calendar_sha256"])
    dates = read_sessions(data)
    year = meta["year"]
    _check(dates and all(date.fromisoformat(d).year == year for d in dates))
    raw = path.parent/"raw/twse_calendar"
    if target.year == year+1:
        # Before the first annual refresh, only use an unambiguous cached TWSE
        # schedule up to its first open. Never extrapolate prior weekdays.
        candidates = []
        for source in raw.glob("*.json"):
            if len(source.stem) != 64:
                continue
            rows = json.loads(source.read_bytes())
            if any(str(row["Date"]).startswith(str(target.year-1911)) for row in rows):
                candidates.append(source)
        _check(len(candidates) == 1)
        next_data, _ = _derive(candidates[0], target.year)
        following = read_sessions(next_data)
        _check(target.isoformat() <= following[0])
        dates += following
    else:
        _check(target.year == year)
        if target.isoformat() <= dates[0]:
            audit = path.parent/"audit"/f"readiness_{year-1}1231.json"
            prior = json.loads(audit.read_text())["trading_calendar"]
            _check(prior["year"] == year-1 and prior["target_date"] == f"{year-1}-12-31")
            digest = prior["source"]["sha256"]
            _check(len(digest) == 64 and all(c in '0123456789abcdef' for c in digest))
            payload, _ = _derive(raw/(digest+".json"), year-1, prior["official_ad_hoc_closure_rows"])
            _check(sha256_bytes(payload) == prior["calendar_sha256"])
            dates.insert(0, read_sessions(payload)[-1])
    return [d.replace("-", "") for d in dates]
