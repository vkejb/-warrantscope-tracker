"""Wait locally for a single specified session, without holding the export lock."""
import os
import sys
import time
from datetime import datetime
from .export import ROOT, TZ, dates, now


def wait_for_session(day):
    target = datetime.strptime(day, '%Y%m%d').replace(tzinfo=TZ,hour=8,minute=53)
    dates(target,'B')
    while (delay := (target-now()).total_seconds())>0:
        time.sleep(min(delay,30))
    if now().date()!=target.date() or now()>=target.replace(hour=13,minute=35):
        return 1
    # A launch service restart must never repeat login after a failure.
    with (ROOT/('.once_'+day)).open('x'):
        pass
    os.chdir(ROOT.parents[1])
    os.execv(sys.executable, [sys.executable,'-B','-m','data_exports.yuanta.export','B'])


if __name__=='__main__':
    sys.exit(wait_for_session(sys.argv[1]))
