"""Export a keyed supplement to the frozen discovery ledger, never allocating a new trial ID."""
import json
import sys
from pathlib import Path
from cost_model_v01.evidence import ROOT, digest, write

HERE=Path(__file__).resolve().parent
SRC='stitched_session_backtest_v01/results/path_failure_stop_validation_per_trade.csv'


def main(out):
    baseline=HERE.parent/'discovery/results.json'
    panel=HERE/'discovery/summary.json'
    trials=json.loads(baseline.read_text())['rows']
    results=json.loads(panel.read_text())
    identities={r['variant']:r['trial_id'] for r in trials if r['source']==SRC}
    rows=[]
    for variant,summary in results['variants'].items():
        rows.append(dict(trial_id=identities['variant='+variant],variant=variant,
                         source=SRC,source_sha256=results['source_sha256'],muse_family=None,
                         seen_dates=results['seen_dates'],n=summary['n'],ev_net_twd=summary['ev'],
                         cost_model=results['cost'],execution_proxy=results['execution_proxy'],
                         decision=summary['decision'],muse_decision_code=None))
    if len(set(r['trial_id'] for r in rows))!=len(rows) or len(rows)!=len(identities):
        raise ValueError('incomplete ledger match')
    write(out,dict(inputs={str(p.relative_to(ROOT)):digest(p) for p in (baseline,panel,Path(__file__))},rows=rows))


if __name__=='__main__':
    main(sys.argv[1])
