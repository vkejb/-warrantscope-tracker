"""Summarize already matched, anonymized callback timestamps. All four clocks must carry zones."""
import csv
import json
import sys
from datetime import datetime
from .run import quantiles

FIELDS=('exchange_time','received_at','decision_at','submitted_at')


def delays(rows):
    segments={k:[] for k in ('exchange_to_receive','receive_to_decision','decision_to_submit')}
    for row in rows:
        if set(row)!=set(FIELDS):
            raise ValueError('timestamp columns only')
        stamps=[datetime.fromisoformat(row[k].replace('Z','+00:00')) if row[k] else None for k in FIELDS]
        if any(s is not None and s.utcoffset() is None for s in stamps):
            raise ValueError('timezone required')
        for name,a,b in zip(segments,stamps,stamps[1:]):
            if a is not None and b is not None:
                delta=(b-a).total_seconds()*1000
                if delta<0:
                    raise ValueError('negative latency in matched observations')
                segments[name].append(delta)
    return {name:dict(n=len(values),p50_p95_p99_ms=quantiles(values)) for name,values in segments.items()}


if __name__=='__main__':
    print(json.dumps(delays(csv.DictReader(sys.stdin))))
