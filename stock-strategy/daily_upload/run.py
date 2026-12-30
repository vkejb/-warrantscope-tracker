"""Post-close upload. Only report files in a fresh detached worktree are staged."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from datetime import datetime, date
from .report import ROOT, TZ, build, markdown, MIN_N, DISK_LIMITS, sha

REPO = ROOT.parent
STATE = Path.home()/"Library/Application Support/WarrantScope/daily-upload"
OUTPUT = Path("stock-strategy/daily_reports")
SLOTS = [(14,0),(14,30),(15,0)]


class UploadError(Exception):
    pass


def git(cwd, *args):
    try:
        p = subprocess.run(["/usr/bin/git",*args], cwd=cwd, capture_output=True, text=True,
                           env=dict(os.environ,GIT_TERMINAL_PROMPT="0",GIT_EDITOR="true"),timeout=120)
    except subprocess.TimeoutExpired:
        raise UploadError(args[0]+"_timeout") from None
    if p.returncode:
        raise UploadError(args[0]+"_failed")
    return p.stdout.strip()


def log(event, **values):
    line = json.dumps(dict(at=datetime.now(TZ).isoformat(),event=event,**values))
    with (STATE/"upload.log").open("a") as f:
        print(line,file=f,flush=True)
    print(line,flush=True)


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,sort_keys=True))
    os.replace(tmp,path)


def publish(report, repo, state):
    day = date.fromisoformat(report["date"]).isoformat()
    receipt = state/(day+".receipt")
    git(repo,"fetch","origin","main")
    with tempfile.TemporaryDirectory() as tmp:
        w = Path(tmp)/"reports"
        git(repo,"worktree","add","--quiet","--detach","--no-checkout",str(w),"origin/main")
        try:
            git(w,"sparse-checkout","set","--no-cone","/stock-strategy/daily_reports/")
            git(w,"read-tree","-mu","HEAD")
            git(w,"pull","--rebase","origin","main")
            if git(w,"rev-parse","HEAD") != git(w,"rev-parse","origin/main"):
                raise UploadError("unexpected_history")
            target = w/OUTPUT
            if target.resolve() != w.resolve()/OUTPUT:
                raise UploadError("unsafe_path")
            target.mkdir(parents=True,exist_ok=True)
            paths = [target/(day+ext) for ext in (".json",".md")]
            if any(p.is_symlink() for p in paths):
                raise UploadError("unsafe_report")
            data = [json.dumps(report,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n",
                    markdown(report).rstrip()+"\n"]
            desired = [hashlib.sha256(d.encode()).hexdigest() for d in data]
            actual = [sha(p) if p.exists() else None for p in paths]
            updated = any(actual)
            if desired == actual:
                atomic(receipt, desired)
                return "unchanged", git(w,"rev-parse","HEAD")
            trusted = json.loads(receipt.read_text()) if receipt.exists() else [None,None]
            if trusted != actual:
                raise UploadError("remote_report_conflict")
            for p,d in zip(paths,data):
                p.write_text(d)
            rel = [str(p.relative_to(w)) for p in paths]
            git(w,"add","--",*rel)
            if sorted(git(w,"diff","--cached","--name-only").splitlines()) != sorted(
                    name for name,old,new in zip(rel,actual,desired) if old != new):
                raise UploadError("unexpected_index")
            action = "Revise" if updated else "Publish"
            git(w,"commit","-m",f"{action} shadow audit {day}","--",*rel)
            commit = git(w,"rev-parse","HEAD")
            git(w,"push","origin","HEAD:refs/heads/main")
            atomic(receipt,desired)
            return action,commit
        finally:
            # Only this job's disposable worktree. A failed push is rebuilt from the queue.
            git(repo,"worktree","remove","--force",str(w))


def run(now, scheduled=False):
    today = now.date().isoformat()
    if (now.hour,now.minute) < SLOTS[0]:
        return 0
    pending = STATE/(today+".pending")
    completed = (STATE/(today+".receipt")).exists()
    if not pending.exists() and not (scheduled and completed):
        atomic(pending,{})
    failed = False
    for job in sorted(STATE.glob("*.pending")):
        try:
            day = date.fromisoformat(job.stem)
            # Freeze volatile metadata across repeats, even after a successful push.
            sample = STATE/(job.stem+".sample")
            if not sample.exists():
                atomic(sample,dict(disk=shutil.disk_usage(ROOT).free,commit=git(REPO,"rev-parse","HEAD")))
            facts = json.loads(sample.read_text())
            if not (isinstance(facts["disk"],int) and len(facts["commit"]) == 40
                    and all(ch in "0123456789abcdef" for ch in facts["commit"])):
                raise UploadError("invalid_sample")
            report = build(day, facts["commit"], facts["disk"])
            if report["disk_alert"] != "OK":
                log("disk_alert", day=job.stem, level=report["disk_alert"], free=facts["disk"])
            cfg = dict(slots=SLOTS, zone=str(TZ), minimum=MIN_N, disk_limits=DISK_LIMITS, schema=2,
                       stage_config=report.get("today_seal",{}).get("config_hash")
                       if report.get("today_seal") else None)
            report["config_sha256"] = hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()
            reason = (report["failure"] or {}).get("reason")
            if day == now.date() and (now.hour,now.minute) < SLOTS[-1] and (
                    reason in {"MISSING_RUN","MANIFEST_PENDING","AUDIT_PENDING"}
                    or (report["status"] == "FULL_SESSION" and not report["today_seal"].get("valid"))):
                log("waiting",day=job.stem,reason=reason or "SEAL_PENDING")
                continue
            if report["failure"]:
                log("audit_failure",day=job.stem,reason=reason)
            action,commit = publish(report,REPO,STATE)
            log(action,day=job.stem,commit=commit,status=report["status"])
            job.unlink()
        except Exception as exc:
            log("retry_pending", day=job.stem, error=str(exc) if isinstance(exc,UploadError) else type(exc).__name__)
            failed = True
    return int(failed)


if __name__ == "__main__":
    os.umask(0o077)
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        raise SystemExit(run(datetime.now(TZ),scheduled=os.environ.get("WS_SCHEDULED")=="1"))
