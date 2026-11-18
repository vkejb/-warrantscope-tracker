# External Watchlist Decision V0.2 local validation — 2026-11-18

## Outcome

The independent offline bridge, checkpoint decision engine, archive inventory,
execution-cost simulator, and fail-closed tests are implemented. No SPARK
connection was opened, no subscription was added, and no broker/order module was
imported or modified.

The requested `CODEX_HANDOFF.md`, `decision_engine.py`, `research.py`, and
`watchlist.csv` attachments were not present in either repository or elsewhere
in the searchable local Downloads/user files. The repository `README.md` files
and the existing collector/session-analysis implementation were inspected. The
missing V0.2 rules and 80-row watchlist are treated as `BLOCKED_INPUT`; no names,
rules, or results were invented.

## Runtime and archive inventory

- The formal trading service process runs from
  `/Users/linyunyan/Downloads/-warrantscope-tracker/stock-strategy/yuanta_live_runtime_v01/runtime`.
- The installed read-only quote LaunchAgent points to this checkout's
  `stock-strategy/yuanta_intraday_shadow_v01.auto_runner`, weekday 08:50.
- The new module reads existing gzip JSONL files only. It does not start SPARK.
- Tick rows contain both exchange `quote_time` and archive `received_at`. All
  checkpoint features use `received_at <= checkpoint`; `quote_time` is latency
  audit only.
- Requested dates with an existing collector-level full-session pass: 7/8.
  2026-11-17 is excluded: the 08:50 run is `PARTIAL_SESSION` with
  `stream_coverage_pass=false`; the second run is `STOPPED_CLEAN`, ends at 13:20,
  and has no session analysis.

See `runtime/archive_inventory.json` for run IDs, hashes, counts, event gaps, and
zero-order evidence for each usable date.

## 80-row coverage and checkpoint results

Status: `NOT_CALCULATED — BLOCKED_INPUT`, not 0% and not a strategy failure.

Without the actual date/stock pairs it is impossible to determine whether each
candidate was in that day's expanded subscription universe. The full input run
therefore exits with code 2 and writes `runtime/20261118_local_validation/blocked_input.json`.
Once the CSV is supplied, `coverage.csv` lists every candidate separately and
requires usable 09:05/09:10/09:15 observations plus a tick and valid five-level
book within 120 seconds of 10:30. Missing rows remain `MISSING_DATA` and are not
sent to performance calculation.

## 2026-11-18 事欣科 (4916) case study

This single named case is a diagnostic only and is not substituted for the
missing 80-row input. It has 4,350 valid ticks from 09:00–10:30 and 15,422 book
updates in the archive; observed exchange-to-receive delay reached 5.749 seconds.

- 09:05: candidate direction `SHORT`, final `NO_TRADE` because spread was
  48.66 bps, above the frozen 45 bps gate.
- 09:10: candidate direction had flipped to `LONG`; return relative to 0050 was
  +3.55%, VWAP edge +1.63%, and 3-minute momentum +0.95%. Final result remained
  `NO_TRADE` because spread was 46.84 bps and the long stop distance was 3.76%.
- 09:15: candidate direction remained `LONG`; relative strength was +4.84%, VWAP
  edge +1.99%, and momentum +0.93%. It remained `NO_TRADE` because spread was
  46.40 bps and stop distance was 5.09%.

Thus the direction layer detected the reversal by 09:10 without changing rules
using the known close, while the execution-quality layer correctly refused to
claim it as a tradable selection. The external short label was metadata only.

## Performance and comparators

No 09:15 candidate passed all gates in the one-name case, so simulated trade
count is zero and net performance is `NOT_CALCULATED`, not zero P&L. The simulator
is tested and charges observed spread, five bps slippage each side, two 0.1425%
commissions, 0.15% sell tax, and two-second decision latency.

External-10 vs Stage A Top30 vs hot-turnover comparison is not run because the
external 80-row membership is missing and 2026-11-17 lacks a valid full session.
Running the comparator now would create a selection-biased denominator.

## Verification

- Six unit tests pass: received-time anti-lookahead, stale/missing fail-closed,
  unknown short eligibility, spread rejection, cost calculation, and no invented
  exit fill.
- Case-study manifest reports `actual_orders=0`, `actual_fills=0`,
  `broker_order_calls=0`, and `live_behavior_changed=false`.
- All implementation and generated research evidence are contained under
  `stock-strategy/external_watchlist_decision_v02/`.
- Existing formal LONG, broker adapter, LIVE runtime, collector, and LaunchAgent
  files were not edited by this task.

## Next safe step

Place the actual attachment at a local path with columns `date,stock_id` plus
optional `stock_name,source_bias,short_eligibility`, then run the command in
`README.md`. To operate prospectively without a new SPARK connection, start
`forward_shadow.py` before 09:05; it tail-reads the existing archive and preserves
one hashed decision record at each checkpoint. Short eligibility must come from a dated
official/broker-backed source; unknown remains non-executable.
