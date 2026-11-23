# External Watchlist FORWARD SHADOW V0.1

獨立、只讀既有 gzip 封存的前瞻研究流程。它不匯入 broker adapter、不登入
SPARK、不改訂閱、不下單，也不修改 Baseline V0.2 或 WAIT_FOR_ENTRY V0.1。

## 盤前輸入

CSV 必須在 08:55 前完成，且恰好十列：

```csv
date,symbol,name,source_label,source_received_at,short_eligibility
2026-11-20,2330,台積電,MANUAL_EXTERNAL_10,2026-11-20T08:50:00+08:00,UNKNOWN
```

`source_received_at` 必須含時區。放空資格沒有當日可靠證據時填 `UNKNOWN`，不會
被視為可放空。

## 每日手動流程

08:50～08:55先檢查交易日、名單與collector seal：

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.preflight \
  --date 20261120 --phase input \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/preflight_runtime \
  --repo-root ..
```

09:01～09:03再檢查逐筆、五檔及0050是否新鮮：

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.preflight \
  --date 20261120 --phase market-data \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/preflight_runtime \
  --repo-root ..
```

交易日或名單驗證失敗、名單遲到時不得啟動runner。若只是既有訂閱／行情缺漏，
可啟動純Shadow留下`MISSING_DATA`證據，但該日固定不具完整前瞻樣本資格；不可事後補值。

## 前瞻啟動

必須在 09:05 前執行；程式會等待三個 checkpoint 與 10:30，然後封存報告：

```bash
cd /Users/linyunyan/Downloads/WarrantScope_tracker_web_v1_2026-09-01_COMPLETE/stock-strategy
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.runner \
  --date 20261120 \
  --watchlist /absolute/path/watchlist_20261120.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/runtime \
  --repo-root ..
```

每次執行建立新的 `runtime/YYYYMMDD/<timestamp>_<input-hash>/`；既有目錄不會被
覆寫。若當日既有 collector 沒有封存某檔，輸出 `MISSING_DATA`，不計勝負。
每個checkpoint預設延後5秒讀取已flush的gzip，但決策仍只接受
`received_at <= checkpoint` 的事件，並保存實際執行延遲。

09:15立即產生`ranking_0915.json/csv/md`和`priority_0915.csv`。排名最多3檔，
分開標示方向候選、立即合格、WAIT與拒絕交易；不足10檔時顯示不完整排名。

10:30後產生完整日報及`forward_sample_eligibility`。跨日累積命令如下；重播、
不完整日及同日重複的合格run都不會計入20日樣本：

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.accumulate \
  --runtime-root external_watchlist_forward_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/cumulative_runtime
```

`--allow-replay` 僅供離線啟動驗證，輸出明確標記
`REPLAY_VALIDATION_NOT_FORWARD`，不可混入20日前瞻樣本。

## 尚未獲准的事項

正式 collector 的候選聯集、任何新增訂閱、broker 帳戶容量 UAT、LaunchAgent、
部署、push 與正式放空資格來源，均需另行明確批准。細節隨每日輸出寫入
`approval_and_uat_plan.json`。

## 獨立自動啟動管理器（尚未安裝排程）

`auto_manager` 必須在交易日09:00前由人工或未來另行核准的排程啟動。它只讀取
精確檔名 `watchlist_YYYYMMDD.csv`，可等待到08:55，但不會搜尋或沿用昨日名單；
截止沒有當日來源時封存`NO_SOURCE_POST`。09:00後等待既有collector的當日封存與0050即時資料可讀，最晚
09:04取得一次且僅一次的啟動權，再呼叫原有runner。候選行情不全仍會啟動並留下
`MISSING_DATA`，但不得計入完整前瞻樣本。

```bash
cd /Users/linyunyan/Downloads/WarrantScope_tracker_web_v1_2026-09-01_COMPLETE/stock-strategy
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.auto_manager \
  --date 20261124 \
  --watchlist-root external_watchlist_dynamic_subscription_uat_v01/input \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --forward-runtime external_watchlist_forward_shadow_v01/runtime \
  --manager-runtime external_watchlist_forward_shadow_v01/manager_runtime \
  --cumulative-runtime external_watchlist_forward_shadow_v01/cumulative_runtime \
  --repo-root ..
```

同日 `activation_claim.json` 以原子方式建立；即使runner失敗也保留，避免重跑後
挑選較佳結果。每次呼叫另存不可覆寫的 `attempts/*/events.json` 與
`manager_result.json`，最終狀態另存 `activation_terminal.json`。本功能沒有
LaunchAgent、SPARK登入、訂閱或下單能力。
