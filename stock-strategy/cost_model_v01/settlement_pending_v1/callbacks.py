"""Offline matched order-event latency, anonymous time columns only; no broker code."""
import csv
import json
import re
import sys
from datetime import datetime
from math import ceil

FIELDS=('decision','submit','ack','first_fill','cancel_ack')


def stamp(value):
    if not value:
        return None
    # Python 3.10 accepts only 3 or 6 fractional digits in fromisoformat.
    value=re.sub(r'(?<=:[0-9]{2})\.([0-9]{1,6})(?=Z|[+-]|$)',
                 lambda m: '.'+m.group(1).ljust(6,'0'),value)
    return datetime.fromisoformat(value.replace('Z','+00:00'))


def summarize(reader):
    samples={name:[] for name in ('decision_to_submit','submit_to_ack','submit_to_first_fill','submit_to_cancel_ack')}
    if tuple(reader.fieldnames or ())!=FIELDS:
        raise ValueError('expected anonymized timestamps: '+','.join(FIELDS))
    for row in reader:
        if set(row)!=set(FIELDS):
            raise ValueError('unexpected columns')
        stamps={k:stamp(v) for k,v in row.items()}
        if any(t is not None and t.utcoffset() is None for t in stamps.values()):
            raise ValueError('timezone missing')
        for name,values in samples.items():
            a,b=(stamps[k] for k in name.split('_to_'))
            if a is None or b is None:
                continue
            ms=(b-a).total_seconds()*1000
            if ms<0:
                raise ValueError('negative interval')
            values.append(ms)
    result={}
    for name,values in samples.items():
        ordered=sorted(values)
        result[name]=dict(n=len(values),p50_p95_p99_ms=[
            ordered[ceil(p*len(values))-1] if values else None for p in (.5,.95,.99)])
    return result


if __name__=='__main__':
    print(json.dumps(summarize(csv.DictReader(sys.stdin))))
