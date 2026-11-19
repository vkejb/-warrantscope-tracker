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

`--allow-replay` 僅供離線啟動驗證，輸出明確標記
`REPLAY_VALIDATION_NOT_FORWARD`，不可混入20日前瞻樣本。

## 尚未獲准的事項

正式 collector 的候選聯集、任何新增訂閱、broker 帳戶容量 UAT、LaunchAgent、
部署、push 與正式放空資格來源，均需另行明確批准。細節隨每日輸出寫入
`approval_and_uat_plan.json`。
