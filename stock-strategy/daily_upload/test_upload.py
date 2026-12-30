import json
from datetime import date,datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .report import build,latency,disk_alert,NA,sha,TZ
from . import run
from .run import git,publish,UploadError


class UploadTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root/"state"
        self.state.mkdir()
        self.repo = self.root/"local"
        self.repo.mkdir()
        self.remote = self.root/"origin.git"
        git(self.root,"init","--bare","--initial-branch=main",str(self.remote))
        git(self.repo,"init","--initial-branch=main")
        git(self.repo,"config","user.name","test")
        git(self.repo,"config","user.email","test@example.org")
        git(self.repo,"remote","add","origin",str(self.remote))
        git(self.repo,"commit","--allow-empty","-m","initial")
        git(self.repo,"push","origin","main")
        (self.repo/"unrelated").write_text("keep")
        git(self.repo,"add","unrelated")
        self.report = build(date(2026,12,25),"0"*40,1,self.root)
        self.report["status"]="NO_SESSION"

    def test_publish_revise_conflict(self):
        self.assertEqual(publish(self.report,self.repo,self.state)[0],"Publish")
        self.assertEqual(publish(self.report,self.repo,self.state)[0],"unchanged")
        self.report["status"]="FAILED"
        self.assertEqual(publish(self.report,self.repo,self.state)[0],"Revise")
        self.assertEqual(git(self.repo,"diff","--cached","--name-only"),"unrelated")
        self.assertNotIn("unrelated",git(self.remote,"ls-tree","-r","--name-only","main"))
        (self.state/"2026-12-25.receipt").unlink()
        self.report["status"]="NO_SESSION"
        with self.assertRaisesRegex(UploadError,"remote_report_conflict"):
            publish(self.report,self.repo,self.state)

    def test_retry(self):
        with patch.object(run,"STATE",self.state), patch.object(run,"REPO",self.repo), \
                patch.object(run,"build",return_value=self.report), patch.object(run,"log"):
            self.report["failure"] = dict(step="AUDIT",reason="AUDIT_PENDING")
            for minute in (0,30):
                self.assertEqual(run.run(datetime(2026,12,25,14,minute,tzinfo=TZ)),0)
                self.assertTrue((self.state/"2026-12-25.pending").exists())
            with patch.object(run,"publish",side_effect=UploadError("push_failed")):
                self.assertEqual(run.run(datetime(2026,12,25,15,tzinfo=TZ)),1)
            self.assertTrue((self.state/"2026-12-25.pending").exists())
            self.assertEqual(run.run(datetime(2026,12,25,15,tzinfo=TZ)),0)
            self.assertFalse((self.state/"2026-12-25.pending").exists())

    def test_calendar_and_thresholds(self):
        p=self.root/"shadow_daily_runner/runtime/trading_calendar.csv"
        p.parent.mkdir(parents=True)
        p.write_text("date\\n2026-12-24\\n2026-12-28\\n".replace("\\n","\n"))
        p.with_suffix(".metadata.json").write_text(json.dumps(dict(calendar_sha256=sha(p),year=2026)))
        self.assertEqual(build(date(2026,12,25),"a",0,self.root)["status"],"NO_SESSION")
        self.assertEqual(build(date(2027,1,1),"a",0,self.root)["status"],"FAILED")
        for key,n in zip(("p50","p90","p95","p99"),(30,100,200,1000)):
            self.assertEqual(latency(n-1,{key:2})[key],NA)
            self.assertEqual(latency(n,{key:2})[key],2)
        self.assertEqual(latency(200,{"p90":2})["p95"],NA)
        self.assertEqual([disk_alert(n) for n in (9999999999,10000000000,12421320704,20000000000)],
                         ["CRITICAL","WARNING","WARNING","OK"])
