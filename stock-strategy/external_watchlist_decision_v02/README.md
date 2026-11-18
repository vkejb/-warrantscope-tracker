# External Watchlist Decision V0.2 — local shadow bridge

This directory is an independent, offline research module. It reads the existing
append-only Yuanta SPARK archives and never imports broker adapters, order code,
LIVE switches, LaunchAgent configuration, or credentials.

## Safety and time semantics

- Input is an external ten-name-per-day candidate pool; `source_bias` is metadata,
  not a forced direction.
- Features at 09:05, 09:10, and 09:15 only use rows whose `received_at` is at or
  before the checkpoint. Exchange `quote_time` is retained only for latency audit.
- Output states are `LONG`, `SHORT`, `WAIT`, `NO_TRADE`, and `MISSING_DATA`.
- `SHORT` can only be executable when `short_eligibility=ELIGIBLE`. `UNKNOWN`
  fails closed to `WAIT` with an explicit reason.
- At most three executable candidates are selected; an empty selection is valid.
- Missing intraday data is never replaced with daily bars and never counted as a
  failed strategy observation.

## Required input

CSV columns:

```text
date,stock_id,stock_name,source_bias,short_eligibility
20261109,1234,範例,SHORT,UNKNOWN
```

The supplied full-80 input uses the equivalent compact schema
`date,symbol,name,source_label`; both schemas are accepted. `source_label` is
provenance only and never forces trade direction.

The requested attachment was not present in either repository or the local
Downloads tree during integration. `watchlist_template.csv` is schema-only; its
example row is not research data and must not be used as an 80-row substitute.

## Reproducible offline run

From `stock-strategy`:

```bash
python3 -m external_watchlist_decision_v02.research \
  --watchlist /absolute/path/to/watchlist.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-dir external_watchlist_decision_v02/runtime/YYYYMMDDTHHMMSS
```

After the base run, produce the matched pool comparison and final summaries:

```bash
python3 -m external_watchlist_decision_v02.extended_analysis \
  --watchlist external_watchlist_decision_v02/watchlist.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --base-output external_watchlist_decision_v02/runtime/full_80_20261118

python3 -m external_watchlist_decision_v02.summarize_results \
  --output external_watchlist_decision_v02/runtime/full_80_20261118
```

Archive inventory for the eight requested sessions:

```bash
python3 -m external_watchlist_decision_v02.inventory \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output external_watchlist_decision_v02/runtime/archive_inventory.json
```

For forward Shadow use, save the ten-name CSV locally before 09:00, let the
existing collector run unchanged, then start the tail reader before 09:05:

```bash
python3 -m external_watchlist_decision_v02.forward_shadow \
  --date YYYYMMDD \
  --watchlist /absolute/path/to/watchlist.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-dir external_watchlist_decision_v02/runtime/forward/YYYYMMDD
```

It waits for 09:05/09:10/09:15, reads only the already-open archive, and writes a
hashed snapshot at each checkpoint. It refuses to label a late invocation as
forward unless `--allow-replay` is explicitly supplied for local testing. This
module intentionally does not start SPARK or install a schedule.

The output includes `coverage.csv`, append-style `decisions.jsonl`, `summary.json`,
`simulated_trades.csv`, and a hash-bearing `run_manifest.json`. The 09:15
simulation uses the first five-level book after a two-second latency and the last
book no later than 10:30; it charges observed spread, five bps slippage each side,
0.1425% commission each side, and 0.15% day-trade sell tax. A missing watchlist creates
`blocked_input.json` and exits non-zero without inventing results.

## Frozen provisional decision rules

The implementation compares each stock with 0050 using return, VWAP edge,
three-minute momentum, opening-range position, and benchmark direction. It then
fails closed on stale data, invalid books, wide spread, excessive opening range,
large stop distance, or choppy price paths. Thresholds are serialized into every
run summary. They are explicitly provisional because the named V0.2 attachment
was unavailable; they were not adjusted to the known 2026-11-18 close.

## Tests

```bash
python3 -m unittest discover -s external_watchlist_decision_v02/tests -v
```

## Rejection diagnostics

The frozen V0.2 baseline can be diagnosed without changing its decisions:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=stock-strategy \
python3 -m external_watchlist_decision_v02.rejection_analysis \
  --base-output stock-strategy/external_watchlist_decision_v02/runtime/full_80_20261118 \
  --watchlist stock-strategy/external_watchlist_decision_v02/watchlist.csv \
  --archive-root stock-strategy/yuanta_intraday_shadow_v01/runtime \
  --output stock-strategy/external_watchlist_decision_v02/runtime/rejection_diagnostics_20261118
```

This read-only replay writes threshold diagnostics, sequential rejected-signal
MFE/MAE and first-barrier evidence, a direction-only observation control, and
an offline SPARK subscription-capacity audit. It never connects to SPARK or
releases an order. See `REJECTION_ANALYSIS_REPORT.md`.
