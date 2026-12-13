"""Publish a discovery inventory without connecting to any runtime."""
import sys
from collections import Counter

from cost_model_v01.evidence import ROOT
from cost_model_v01.migration import inventory
from cost_model_v01.settlement_pending_v1.artifacts import publish
from execution_simulator_v02.simulator import SCENARIOS
from .measure import collect

SOURCES = (
    'cost_model_v01/run.py', 'cost_model_v01/migration.py',
    'cost_model_v01/migration_v2/test_migration.py',
    'cost_model_v01/code_audit_v1/check.py', 'cost_model_v01/code_audit_v1/test_check.py',
    'yuanta_intraday_shadow_v01/collector.py', 'yuanta_intraday_shadow_v01/collector_main.py',
    'dynamic_market_scanner_shadow_v01/realtime_expanded_shadow.py',
    'paper_shadow_v01/runner.py', 'execution_simulator_v02/simulator.py',
    'claude_handoff/2026-12-13_migration_review_next.md',
)


def main(out):
    if inventory() or 250 not in {s[1] for s in SCENARIOS}:
        raise ValueError('migration or EXP-102 baseline changed')
    paths, samples, sessions, segments = collect()
    counts = Counter(s['status'] for s in sessions)
    paper = sum(s.get('paper', False) for s in sessions)
    negative = sum(s.get('negative', 0) for s in sessions)
    regressions = sum(s.get('regressions', 0) for s in sessions)
    selected = segments['grid_to_selected']
    delta = [selected[k]-250 for k in ('p50','p90','p99')]
    summary = dict(evidence='DISCOVERY_ONLY', units='ms', sessions=sessions,
                   statuses=counts, paper_days=paper, excluded_negative=negative,
                   callback_regressions=regressions, segments=segments,
                   grid_to_selected_minus_250_ms=delta, decision_to_send_verdict='NA',
                   g4='BLOCKED', legacy_files=0)
    total = segments['signed_tick_clock_difference']['n']
    report = f"""# G4 盤點與設計完成 · 端到端 BLOCKED

2026-11-11 至 12-11，discovery。完整 {counts['COMPLETE']}/{len(sessions)} 場，配對 paper {paper} 場。
負時差 {negative} 筆（{negative/total:.1%}），跨鐘時差不可用於估算網路延遲，callback 時序倒置警示 {regressions} 次。

區段（ms）|n|p50|p90|p99|>250
---|---:|---:|---:|---:|---:
"""
    for name, label in [('signed_tick_clock_difference','逐筆接收減行情時間（全體）'),
                        ('tick_exchange_to_receive','逐筆時差（僅非負）'),
                        ('grid_to_candidate','排定時點→候選紀錄'),
                        ('grid_to_selected','排定時點→選中紀錄'),
                        ('candidate_to_selected','候選→選中紀錄'),
                        ('paper_signal_to_entry','paper 訊號→模擬進場'),
                        ('paper_trigger_to_exit','paper 觸發→模擬出場')]:
        report += (label+'|{n}|{p50:g}|{p90:g}|{p99:g}|{over_250}\n').format(**segments[name])
    report += f"""
排定至選中若只留 250 ms，預算{'偏樂觀' if delta[0]>0 else '未低於中位數'}，各分位相對預算差 {delta[0]:+g}/{delta[1]:+g}/{delta[2]:+g} ms。小樣本尾端為最大值。
五檔發送→接收、接收→觸發、觸發→決策完成、決策→預定送單或 API、送出→回報均 NA。
EXP-102 決策→送單的 250 ms 樂觀與否無法判定，維持假設。paper 零時差只反映模擬。

成本嚴格掃描 0 檔命中。Lint 測試為 MigrationTests.test_tracked_sources、LintTests.test_multiline_decimal_and_reuse。
"""
    publish(out, 'cost_model_v01.latency_v1', paths+[ROOT/p for p in SOURCES],
            samples, summary, report)


if __name__ == '__main__':
    _, directory = sys.argv
    main(directory)
