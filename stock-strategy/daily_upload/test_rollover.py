import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from shadow_daily_runner.session_dates import _derive, session_dates
from .report import build, sha


class Rollover(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        base = self.root/'shadow_daily_runner/runtime'
        raw = base/'raw/twse_calendar'
        raw.mkdir(parents=True)
        (base/'audit').mkdir()
        self.path = base/'trading_calendar.csv'
        self.meta = self.path.with_suffix('.metadata.json')
        for year, rows in [(2026,[('1150101','元旦')]),
                           (2027,[('1160101','元旦'),('1160104','開始交易'),
                                  ('1160202','市場無交易，僅辦理結算交割作業')])]:
            temp = raw/'temp'
            temp.write_text(json.dumps([dict(Date=d, Name=n, Description='') for d,n in rows]))
            digest = sha(temp)
            path = temp.rename(raw/(digest+'.json'))
            path.with_suffix('.metadata.json').write_text(json.dumps(dict(
                source='twse_calendar',sha256=digest,request_url='test',retrieved_at_utc='test')))
            payload, meta = _derive(path, year)
            if year == 2026:
                self.old = (payload,meta)
                (base/'audit/readiness_20261231.json').write_text(json.dumps(
                    dict(trading_calendar=dict(meta,target_date='2026-12-31'))))
            self.path.write_bytes(payload)
            self.meta.write_text(json.dumps(meta))

    def audit(self, day):
        return build(date.fromisoformat(day),'a',1,self.root)

    def test_holiday_before_and_after_refresh(self):
        self.assertEqual(self.audit('2027-01-01')['status'],'NO_SESSION')
        self.path.write_bytes(self.old[0])
        self.meta.write_text(json.dumps(self.old[1]))
        self.assertEqual(self.audit('2027-01-01')['status'],'NO_SESSION')
        self.assertEqual(self.audit('2027-01-05')['failure']['step'],'CALENDAR')

    def test_weekend(self):
        self.assertEqual(self.audit('2027-01-03')['status'],'NO_SESSION')

    def test_settlement_only(self):
        self.assertEqual(self.audit('2027-02-02')['status'],'NO_SESSION')

    def test_year_boundary(self):
        days = session_dates(self.path,date(2027,1,4))
        self.assertEqual(days[:2],['20261231','20270104'])
        self.assertEqual(self.audit('2027-01-04')['previous_session'],'20261231')
        self.path.write_bytes(b'date\n')
        self.assertEqual(self.audit('2027-01-04')['failure']['step'],'CALENDAR')
