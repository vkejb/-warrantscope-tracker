"""Read-only holiday correction. Never call publish or touch the upload receipt."""
import json
from datetime import date, datetime
from .report import ROOT, TZ, build, sha
from yuanta_intraday_shadow_v01.auto_runner import _readiness, verify_scan


def correction():
    original = ROOT/'daily_reports/2027-01-01.json'
    old = json.loads(original.read_text())
    audit = ROOT/'shadow_daily_runner/runtime/audit'
    before = json.loads((audit/'historical_preflight_scheduled_20270101.json').read_text())
    report = build(date(2027,1,1),old['git_commit'],old['disk_free_bytes'])
    readiness, previous = _readiness(datetime(2027,1,4,8,50,tzinfo=TZ))
    verify_scan(previous)
    if (old['failure']['step'] != 'CALENDAR' or report['status'] != 'NO_SESSION'
            or readiness != 'READY' or previous != report['previous_session']
            or previous != '20261231' or not report['previous_seal']['valid']):
        raise ValueError('rollover check failed')
    return dict(date=report['date'],status=report['status'], original_sha256=sha(original),
                preflight_utc=before['finished_at_utc'],
                calendar_before=before['calendar']['metadata']['calendar_sha256'],
                calendar_after=sha(audit.parent/'trading_calendar.csv'),
                previous_session=previous,previous_seal=report['previous_seal']['sha256'],
                simulated_20270104_0850='TRADING_READY', actual_session='NOT_OBSERVED',
                reader_sha256=sha(ROOT/'shadow_daily_runner/session_dates.py'))


if __name__ == '__main__':
    print(json.dumps(correction(), indent=2, sort_keys=True))
