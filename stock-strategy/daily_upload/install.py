"""Install into the logged-in user's macOS launchd domain."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from .run import ROOT, STATE, SLOTS, TZ

LABEL = "com.linyunyan.warrantscope.daily-upload"
PLIST = Path.home()/"Library/LaunchAgents"/(LABEL+".plist")


def install():
    os.umask(0o077)
    STATE.mkdir(exist_ok=True,parents=True)
    PLIST.parent.mkdir(exist_ok=True,parents=True)
    conf = dict(Label=LABEL,WorkingDirectory=str(ROOT),
                ProgramArguments=[sys.executable,"-B","-m","daily_upload.run"],
                EnvironmentVariables=dict(TZ=str(TZ),GIT_TERMINAL_PROMPT="0",WS_SCHEDULED="1"),
                StartCalendarInterval=[dict(Hour=h,Minute=m) for h,m in SLOTS],
                StandardOutPath=str(STATE/"stdout.log"),StandardErrorPath=str(STATE/"stderr.log"))
    payload = plistlib.dumps(conf)
    domain = f"gui/{os.getuid()}"
    if PLIST.exists() and PLIST.read_bytes() != payload:
        raise RuntimeError("different LaunchAgent already exists")
    if not PLIST.exists():
        with PLIST.open("xb") as f:
            f.write(payload)
    subprocess.run(["plutil","-lint",PLIST],check=True)
    if subprocess.run(["launchctl","print",domain+"/"+LABEL],capture_output=True).returncode:
        subprocess.run(["launchctl","bootstrap",domain,PLIST],check=True)
    print(PLIST)


if __name__ == "__main__":
    install()
