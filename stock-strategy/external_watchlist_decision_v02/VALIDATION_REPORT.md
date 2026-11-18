# External Watchlist Decision V0.2 full-80 validation — 2026-11-18

## Status

`COMPLETE_WITH_DATA_LIMITATIONS`. The supplied 80 candidates were validated and replayed from existing gzip archives. No SPARK connection, subscription, broker adapter, order path, formal LONG strategy, or LaunchAgent was changed.

## Input validation

- 80 rows, 8 requested trading dates, exactly 10 candidates per date.
- 80 unique `(date, symbol)` keys; no same-day duplicate.
- Every symbol is a four-digit numeric identifier.
- All 45 unique symbols were mapped to names using repository-local stock data.
- The source label is `EXTERNAL_10`; it does not imply LONG or SHORT.

## External-pool coverage

Coverage requires usable 09:05, 09:10 and 09:15 observations plus a valid tick and five-level book within 120 seconds of 10:30. Features use only `received_at <= checkpoint`; exchange `quote_time` is latency-audit only.

| Session | Complete | Missing | Coverage |
| --- | ---: | ---: | ---: |
| 2026-11-09 | 5 | 5 | 50% |
| 2026-11-10 | 1 | 9 | 10% |
| 2026-11-11 | 1 | 9 | 10% |
| 2026-11-12 | 4 | 6 | 40% |
| 2026-11-13 | 3 | 7 | 30% |
| 2026-11-16 | 5 | 5 | 50% |
| 2026-11-17 | 0 | 10 | 0% |
| 2026-11-18 | 7 | 3 | 70% |
| Total | 26 | 54 | 32.5% |

Missing reasons: 42 candidates were not present in the relevant archived quote streams, 2 had archived events but failed a checkpoint freshness/count gate, and all 10 candidates on 2026-11-17 are `MISSING_DATA` because no run passed the existing full-session gate. No daily bars or later quotes were substituted.

## Checkpoint decisions

| Checkpoint | LONG | SHORT | WAIT | NO_TRADE | MISSING_DATA |
| --- | ---: | ---: | ---: | ---: | ---: |
| 09:05 | 1 | 0 | 2 | 23 | 54 |
| 09:10 | 0 | 0 | 1 | 25 | 54 |
| 09:15 | 0 | 0 | 1 | 25 | 54 |

The underlying candidate direction at 09:15 was LONG for 15 and SHORT for 11 of the 26 analysis-ready candidates. Final decisions differ because spread, choppiness, stop distance, directional score, and short eligibility are separate execution gates. Every short eligibility value is `UNKNOWN`, so no short can be treated as executable.

## 2026-11-18 事欣科 (4916)

- 09:05: candidate direction `SHORT`; `NO_TRADE` because spread was 48.66 bps.
- 09:10: direction flipped to `LONG`; relative strength vs 0050 was +3.55%, VWAP edge +1.63%, and three-minute momentum +0.95%. It remained `NO_TRADE` because spread was 46.84 bps and the long stop distance was 3.76%.
- 09:15: direction remained `LONG`; relative strength +4.84%, VWAP edge +1.99%, and momentum +0.93%. It remained `NO_TRADE` because spread was 46.40 bps and stop distance was 5.09%.

This preserves the requested early reversal evidence without converting a strong move into a retrospective trade.

## Research metrics

- Direction changes between adjacent checkpoints: 15 across 13 candidates.
- 09:15 direction outcomes evaluable to 10:30: 26.
- Wrong directions by the frozen signed-return definition: 10.
- Wrong directions blocked from entry: 10/10 (100%). This is descriptive on a small covered subset, not evidence of a general 100% filter accuracy.
- External-pool executable opportunities at 09:15: 0.
- Analysis-ready rows rejected from entry: 26/26 (100%).
- Selected simulated trades: 0; selected-unfilled rate and net return are `NA` because there was no selected-trade denominator.

## Pool comparison

| Pool | Input | Analysis-ready | Coverage | Simulated | Mean net return |
| --- | ---: | ---: | ---: | ---: | ---: |
| External 10 | 80 | 26 | 32.5% | 0 | NA |
| Stage A Top30 | 240 | 170 | 70.8% | 0 | NA |
| Prior-session active turnover Top30 | 240 | 201 | 83.8% | 3 | -1.83% |

The formal comparison status is `NOT_COMPARABLE_COVERAGE_MISMATCH`: no external day and no Stage A day had complete member coverage, while the active pool had three fully covered days. The active-pool trades (3702 on 11/09, 5340 on 11/13, 2412 on 11/16) are descriptive only; all three were negative after spread, five-bps slippage each side, two 0.1425% commissions, 0.15% sell tax, and two-second latency. They do not establish that the other pools are better.

## Verification and safety

- Eight unit tests pass, including anti-lookahead, missing/stale fail-closed, unknown short eligibility, spread rejection, execution costs, incomplete gzip tail reading, and exact 80-row watchlist validation.
- `actual_orders=0`, `actual_fills=0`, `broker_order_calls=0`.
- The formal `-warrantscope-tracker` checkout was not edited.
- All new changes and results remain under `external_watchlist_decision_v02`.
- No deployment or push was performed.

## Improvements

1. Feed the external ten names into the existing read-only archive subscription before 09:00. The current 32.5% coverage is the main blocker.
2. Add dated official and broker-backed short eligibility. `UNKNOWN` must remain non-executable.
3. Collect more full sessions before changing thresholds. The covered sample is too small and the current gates produced no external 09:15 trades.
4. Re-run pool comparison only on dates where all three pools have matched member coverage, or compare a common intersection universe with the limitation stated.
