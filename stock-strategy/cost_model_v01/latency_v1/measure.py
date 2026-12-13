"""G4: offline timestamp inventory. Keep unmatched and simulated segments separate."""
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, time


from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.run import RUNS, TZ, archived, records
from yuanta_intraday_shadow_v01.collector import canonical_bytes

EVENTS = 'realtime_expanded_shadow_events.jsonl'
COUNTERS = ('actual_orders', 'actual_fills', 'broker_order_calls')
MISSING = ('book_exchange_to_receive','receive_to_signal','signal_to_decision_complete',
           'decision_to_planned_send','decision_to_api_send','send_to_ack','send_to_first_fill',
           'send_to_cancel_ack')


def stamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError('timezone required')
    return result.astimezone(TZ)


def milliseconds(start, end):
    return round((end-start).total_seconds()*1000, 3)


def stats(hist):
    n = sum(hist.values())
    result = dict(n=n, over_250=sum(c for ms,c in hist.items() if ms > 250))
    for p in (50,90,99):
        key = f'p{p}'
        result[key] = None
        seen = 0
        for value, count in sorted(hist.items()):
            seen += count
            if seen*100 >= n*p:
                result[key] = value
                break
    return result


def tick_lag(row, day):
    if str(row['tick_type']) != '0' or int(row['deal_volume']) <= 0:
        return None
    clock = time.fromisoformat(row['quote_time'])
    if not time(9) <= clock < time(13,30,1):
        return None
    received = stamp(row['received_at'])
    if received.date() != day:
        raise ValueError('callback day mismatch')
    return milliseconds(datetime.combine(day, clock, TZ), received)


def shadow(folder, source, hist, samples):
    seen = {}
    regressions = 0
    selected = set()
    final = None
    day = folder.name[:8]
    def add(name, start, end, symbol):
        lag = milliseconds(stamp(start), stamp(end))
        if lag < 0 or stamp(start).strftime('%Y%m%d') != day or stamp(end).strftime('%Y%m%d') != day:
            raise ValueError('timestamp order/date')
        hist[name][lag] += 1
        samples.append(dict(day=day, symbol=symbol, segment=name, start=start, end=end, ms=lag))

    with (folder/EVENTS).open() as stream:
        for event in map(json.loads,stream):
            if event['run_id'] != source['run_id'] or any(event[k] != 0 for k in COUNTERS):
                raise ValueError('unsafe shadow event')
            kind = event['event']
            if kind == 'CALLBACK_RECEIVE_TIME_REGRESSION':
                regressions += 1
            if kind in ('CANDIDATE_SEEN','SHADOW_SIGNAL_SELECTED'):
                key = event['stock_id'], stamp(event['decision_time'])
                if kind == 'CANDIDATE_SEEN':
                    if key in seen:
                        raise ValueError('duplicate candidate')
                    seen[key] = event['at']
                    add('grid_to_candidate',event['decision_time'],event['at'],key[0])
                else:
                    if key in selected:
                        raise ValueError('duplicate selection')
                    selected.add(key)
                    add('grid_to_selected',event['decision_time'],event['at'],key[0])
                    if key in seen:
                        add('candidate_to_selected',seen[key],event['at'],key[0])
            final = event
    if (not final or final['event'] != 'OBSERVER_FINAL' or final['status'] != 'VALID_SHADOW_EVIDENCE'
            or final['dropped'] or final['errors']):
        raise ValueError('invalid observer')
    return add, regressions


def paper(day, source, paths, add):
    matches = list((ROOT/'paper_shadow_v01/runtime/days'/day).glob('*/manifest.json'))
    if not matches:
        return False
    manifest, = matches
    m = json.loads(manifest.read_text())
    trades = manifest.with_name('paper_trades.jsonl')
    unsigned = {k:v for k,v in m.items() if k!='manifest_hash'}
    if (hashlib.sha256(canonical_bytes(unsigned)).hexdigest()!=m['manifest_hash']
            or m['status']!='PAPER_VARIANTS_EVALUATED' or m['session_date']!=day
            or m['source_manifest_hash']!=source['manifest_hash'] or m['source_run_id']!=source['run_id']
            or any(m[k]!=0 for k in ('actual_orders','actual_fills','broker_connections'))
            or digest(trades)!=m['artifacts'][trades.name]):
        raise ValueError(f'invalid paper evidence {day}')
    paths.extend([manifest,trades])
    for trade in map(json.loads,trades.read_text().splitlines()):
        if trade['strategy_variant']=='PRODUCTION_ANTI_CHASE':
            add('paper_signal_to_entry',trade['signal_time'],trade['entry_time'],trade['stock_id'])
            add('paper_trigger_to_exit',trade['exit_trigger_time'],trade['simulated_fill_time'],trade['stock_id'])
    return True


def collect():
    paths, samples, sessions = [], [], []
    hist = defaultdict(Counter)
    for file in sorted(RUNS.glob('2026*T*/'+EVENTS)):
        folder = file.parent
        day = folder.name[:8]
        if not '20261111' <= day <= '20261211':
            continue
        manifest = folder/'run_manifest.json'
        status = json.loads(manifest.read_text())['status']
        session = dict(run=folder.name,status=status)
        sessions.append(session)
        if status != 'COMPLETE':
            paths.append(manifest)
            continue
        source = archived(folder,[EVENTS,'ticks.jsonl.gz','decision_evidence.jsonl'],paths)
        if source['run_id'] != folder.name or (folder/'decision_evidence.jsonl').stat().st_size:
            raise ValueError('source or decision schema changed')
        add, session['regressions'] = shadow(folder,source,hist,samples)
        session['paper'] = paper(day,source,paths,add)
        session['negative'] = 0
        daily = Counter()
        date = datetime.strptime(day,'%Y%m%d').date()
        for row in records(folder/'ticks.jsonl.gz'):
            lag = tick_lag(row,date)
            if lag is None:
                continue
            hist['signed_tick_clock_difference'][lag] += 1
            if lag < 0:
                session['negative'] += 1
            else:
                daily[lag] += 1
        hist['tick_exchange_to_receive'].update(daily)
        session['ticks'] = stats(daily)
    result = {key:stats(values) for key,values in hist.items()}
    result.update({key:stats({}) for key in MISSING})
    return paths, samples, sessions, result
