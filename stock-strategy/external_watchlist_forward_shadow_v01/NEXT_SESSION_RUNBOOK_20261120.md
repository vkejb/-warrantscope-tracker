# 2026-11-20 手動前瞻流程

11/20是本機封存交易日曆中的下一個可用交易日。以下流程不安裝排程、不登入SPARK，
只讀既有collector封存。工作目錄固定為：

```bash
cd /Users/linyunyan/Downloads/WarrantScope_tracker_web_v1_2026-09-01_COMPLETE/stock-strategy
```

## 08:50前

建立`/absolute/path/watchlist_20261120.csv`，恰好10檔；每列的
`source_received_at`需為含時區的真實收到時間，最晚08:55。不得回填較早時間。

## 08:50～08:55 名單檢查

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.preflight \
  --date 20261120 --phase input \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/preflight_runtime \
  --repo-root ..
```

交易日、名單或匯入時間失敗時停止；保留`NOT_READY`報告，不啟動runner。

## 09:01～09:03 行情檢查

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.preflight \
  --date 20261120 --phase market-data \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/preflight_runtime \
  --repo-root ..
```

若有`NOT_SUBSCRIBED`、`NO_MARKET_DATA`或`INCOMPLETE_*`，可繼續純Shadow以留下
`MISSING_DATA`，但該日不算完整前瞻樣本，且不得事後補值。

## 最晚09:04 啟動

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.runner \
  --date 20261120 \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/runtime \
  --repo-root ..
```

09:15後查看新run目錄內的`ranking_0915.md`及`priority_0915.csv`。10:30後查看
`daily_report.md`、`quality_checks.json`、`coverage.csv`、`baseline_trades.csv`及
`wait_results.csv`。

## 10:30後累積

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.accumulate \
  --runtime-root external_watchlist_forward_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/cumulative_runtime
```

只有`ELIGIBLE_COMPLETE_FORWARD_SAMPLE`且同日唯一的run會累積；20個完整日以前，
或有效獨立交易仍少時，狀態保持收集中。
