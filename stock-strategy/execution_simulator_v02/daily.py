"""Summarize pre-paired normalized shadow observations against immutable registration."""
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from .run import summary
from .simulator import SCENARIOS
from cost_model_v01.evidence import digest, write


def aggregate(spec_file, day_files, out):
    spec=json.loads(Path(spec_file).read_text())
    sessions={}
    by_scenario={key:[] for key in SCENARIOS}
    inputs={}
    for path in day_files:
        data=json.loads(Path(path).read_text())
        day=date.fromisoformat(data['session'])
        if day>datetime.now(timezone(timedelta(hours=8))).date() or day<=datetime.fromisoformat(spec['registered_at']).date() or day in sessions:
            raise ValueError('discovery date or duplicate')
        if data['spec_sha256']!=digest(spec_file) or data['evidence']!='PROSPECTIVE_SHADOW':
            raise ValueError('identity drift')
        if data['coverage'] not in ('FULL_SESSION','PARTIAL_SESSION','MISSING_DATA'):
            raise ValueError('bad coverage')
        if not re.fullmatch('[0-9a-f]{64}',data.get('source_sha256','')):
            raise ValueError('missing source seal')
        if any(data.get(k)!=0 for k in ('actual_orders','actual_fills','broker_order_calls')):
            raise ValueError('shadow source required')
        source=Path(path).with_name(day.isoformat()+'.seal.json')
        if digest(source)!=data['source_sha256']:
            raise ValueError('observation seal mismatch')
        seal=json.loads(source.read_text())
        from cost_model_v01.evidence import encode
        from hashlib import sha256
        for key in ('spec_sha256','session','coverage','actual_orders','actual_fills','broker_order_calls'):
            if seal.get(key)!=data[key]:
                raise ValueError('source metadata mismatch')
        if seal.get('pairs_sha256')!=sha256(encode(data['rows'])).hexdigest() or seal.get('expected_signal_ids')!=data['expected_signal_ids']:
            raise ValueError('sealed pairs mismatch')
        sessions[day]=data['coverage']
        inputs[str(day)]=digest(path)
        if data['coverage']!='FULL_SESSION':
            continue
        seen=set()
        signals=set(data['expected_signal_ids'])
        if len(signals)!=len(data['expected_signal_ids']):
            raise ValueError('duplicate signal')
        for row in data['rows']:
            key=tuple(row['scenario'])
            identity=(row['signal'],key)
            if (row['session']!=str(day) or key not in by_scenario or identity in seen or
                    not 0<=row['filled']<=row['requested'] or row['requested']<=0):
                raise ValueError('invalid paired observation')
            seen.add(identity)
            by_scenario[key].append(row)
        if seen!={(sig,key) for sig in signals for key in SCENARIOS}:
            raise ValueError('scenario pairs incomplete')
    complete=sum(v=='FULL_SESSION' for v in sessions.values())
    write(out,dict(inputs=inputs,registration=digest(spec_file),full_sessions=complete,
                   status='ELIGIBLE_FOR_CALIBRATION_REVIEW' if complete>=20 else 'ACCUMULATING',
                   scenarios=[dict(scenario=k,**summary(v)) for k,v in by_scenario.items()] if complete>=20 else None))


if __name__=='__main__':
    aggregate(sys.argv[1],sys.argv[3:],sys.argv[2])
