import sys
from collections import defaultdict
from statistics import mean

from cost_model_v01.evidence import ROOT
from cost_model_v01.model import STRESS
from cost_model_v01.settlement_pending_v1.artifacts import publish
from cost_model_v01.settlement_pending_v1.run import archived_rows
from .profile import MAIN, HERE


def main(out):
    records, paths = archived_rows()
    paths += [HERE/'profile.json', HERE/'freeze.json', ROOT/'cost_model_v01/model.py',
              ROOT/'claude_handoff/2026-12-11_status.md', ROOT/'cost_model_v01/settlement_pending_v1/run.py']
    rows = []
    groups = defaultdict(list)
    for pool, key, day, at, entry, exit_price, qty, old in records:
        row = dict(pool=pool, signal=key, session=day, entry_time=at, entry=entry, exit=exit_price,
                   shares=qty, archived_net=old, main_net=float(MAIN.long_net(entry,exit_price,qty)),
                   stress_net=float(STRESS.long_net(entry,exit_price,qty)))
        rows.append(row)
        groups[pool].append(row)
    result = {pool:dict(n=len(sample), **{field:mean(r[field] for r in sample)
              for field in ('archived_net','main_net','stress_net')}) for pool,sample in groups.items()}
    lines=['# 主軌凍結後同成交重算','', '|歷史組別|筆數|舊淨額／筆|主軌／筆|壓力／筆|','|---|---:|---:|---:|---:|']
    for k,v in result.items():
        lines.append(f"|{k}|{v['n']}|{v['archived_net']:.2f}|{v['main_net']:.2f}|{v['stress_net']:.2f}|")
    lines+=['','金額為 NT$，全部為 discovery。最低手續費 NT$20 仍為假設。正式策略沒有更動。']
    publish(out,'cost_model_v01.confirmed_v1',paths,rows,result,'\n'.join(lines)+'\n')


if __name__=='__main__':
    main(sys.argv[1])
