# External Watchlist WAIT_FOR_ENTRY V0.1

Independent, offline Shadow research. It consumes the frozen V0.2 decisions and
existing append-only quote archives. It never changes V0.2 states, connects to
SPARK, changes subscriptions, imports broker adapters, or releases orders.

The specification is frozen in `WaitForEntryConfig`. A LONG waits for a causal
VWAP support test and reclaim; a SHORT waits for a causal rebound and failure.
Entry quality rechecks spread, structural stop distance, remaining space,
freshness, choppiness, recent ticks, relative strength, and short eligibility.
Actual exits use the first executable structural stop or 1.5R target, with a
fresh 10:30 force exit. Fixed cost-after +/-1% barriers remain diagnostic only.

Run from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=stock-strategy \
python3 -m external_watchlist_wait_for_entry_v01.analysis \
  --baseline-output stock-strategy/external_watchlist_decision_v02/runtime/full_80_20261118 \
  --watchlist stock-strategy/external_watchlist_decision_v02/watchlist.csv \
  --archive-root stock-strategy/yuanta_intraday_shadow_v01/runtime \
  --output stock-strategy/external_watchlist_wait_for_entry_v01/runtime/replay_20261109_20261118
```
