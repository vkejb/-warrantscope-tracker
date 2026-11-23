# 2026-11-23 外部10檔盤前匯入與訂閱預檢

## 輸入

- CSV：`input/watchlist_20261123.csv`
- SHA-256：`a8c0e9b380c70f1df1b3ac977038483865350dea89eb27af70e8346b6b4babfb`
- 可驗證收到時間：`2026-11-23T08:01:09+08:00`
- 檔案建立時間：`2026-11-23T08:01:58.523138+08:00`
- 10檔、10個唯一代號、日期、來源時間與市場別：PASS
- 交易日曆：PASS，11/23為交易日。

| 代號 | 名稱 | 市場 |
|---|---|---|
| 8299 | 群聯 | TPEX |
| 2468 | 華經 | TWSE |
| 2603 | 長榮 | TWSE |
| 3260 | 威剛 | TPEX |
| 6148 | 驊宏資 | TPEX |
| 7765 | 中華資安 | TWSE |
| 5289 | 宜鼎 | TPEX |
| 2451 | 創見 | TWSE |
| 4904 | 遠傳 | TWSE |
| 9933 | 中鼎 | TWSE |

## Collector狀態

- 已安裝LaunchAgent固定平日08:50啟動；08:05檢查時狀態為not running，屬排程前正常狀態。
- 今日run尚未建立，所以正式`run_daily_import`與Forward input preflight均為`NOT_READY`，
  原因是`CURRENT_SESSION_COLLECTOR_RUN_NOT_FOUND`／`COLLECTOR_RUN_NOT_FOUND`。
- 所有檢查均保持訂閱變更0、SPARK新連線0、委託0。

## 訂閱交集

最新完成run `20261120T005013.951594Z_40f30ea3`共有395檔，逐筆與五檔合計790 units。
以該seal及實際gzip回查：

- 兩種行情都有：2468、6148、4904、9933。
- 兩種行情都沒有：8299、2603、3260、7765、5289、2451。
- 六檔增量需要12 units，該連線投影802/2000；逐筆與五檔各1次呼叫，均低於單次200。
- 帳號跨所有連線的使用量仍無法由封存驗證，因此單帳號3000 gate為
  `ACCOUNT_TOTAL_USAGE_UNVERIFIED`。

11/23 collector將使用11/20 Stage A seal；其中今日10檔只有2468、6148已確定在Top30。
11/20 expanded universe尚未在08:05前建立seal，故4904、9933今天是否仍存在不能引用舊run
保證。今日正式run建立後，實際需新增範圍可能是6至8檔，必須重查當日watchlist seal。

## READY判斷

- 名單輸入：READY。
- 今日collector：08:05時尚未啟動。
- 10檔完整行情：NOT_READY。
- 完整Forward Shadow樣本：NOT_READY。
- 在未批准正式動態訂閱下，可於09:04啟動部分Shadow，但未覆蓋股票必須保持
  `MISSING_DATA`，不得宣稱完成10檔全池排名。

## 今日操作

08:50後先重新執行：

```bash
cd /Users/linyunyan/Downloads/WarrantScope_tracker_web_v1_2026-09-01_COMPLETE/stock-strategy
PYTHONPATH=. python3 -m external_watchlist_dynamic_subscription_uat_v01.daily_import \
  --date 20261123 \
  --watchlist external_watchlist_dynamic_subscription_uat_v01/input/watchlist_20261123.csv \
  --repo-root .. --archive-root yuanta_intraday_shadow_v01/runtime
```

09:01至09:03執行行情preflight：

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.preflight \
  --date 20261123 --phase market-data \
  --watchlist external_watchlist_dynamic_subscription_uat_v01/input/watchlist_20261123.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/preflight_runtime --repo-root ..
```

只有接受缺漏被明確標為`MISSING_DATA`時，才可於最晚09:04啟動部分Shadow：

```bash
PYTHONPATH=. python3 -m external_watchlist_forward_shadow_v01.runner \
  --date 20261123 \
  --watchlist external_watchlist_dynamic_subscription_uat_v01/input/watchlist_20261123.csv \
  --archive-root yuanta_intraday_shadow_v01/runtime \
  --output-root external_watchlist_forward_shadow_v01/runtime --repo-root ..
```

09:15查看新run目錄的`ranking_0915.md`與`priority_0915.csv`；10:30後查看
`daily_report.md`、`coverage.csv`、`baseline_trades.csv`與`wait_results.csv`。

## 尚需批准

要讓10檔在正式開盤前完整READY，仍需批准：帳號全連線容量查詢、正式collector接入既有
session控制port、精確增量的逐筆／五檔訂閱、獨立外部行情封存，以及3→5→8檔同連線UAT。
不得用新連線或重啟既有服務繞過失敗。今天在目前授權下不能安全補齊全池。
