# 2026-11-23 歷史探索性重播

> 狀態：`REPLAY_NOT_FORWARD`。本報告不得納入20日正式前瞻累積，所有損益均不得
> 補登為11/23前瞻績效。

## 證據邊界

- 完整輸出：`replay_runtime/20261123/20261123T164439+0800_a8c0e9b3/`
- 模式：`REPLAY_VALIDATION_NOT_FORWARD`
- Collector seal：`20261123T005010.737857Z_cb9ada46`
- Run manifest SHA-256：`e8ab404aee70da2aa23433e68f2a32970fb1c4c8e231e6546e3b3b2e1ff64a4c`
- Baseline規格hash：`651cad5579c51b59691be54d4fa89c8ce0d2f311871f7de3825949ce8beb6044`
- WAIT規格hash：`4624d7544279a9514b7843b277027d10a5e23a07a6bb26948ca05fe0ae1d06eb`
- 成本模型hash：`8211184ad50b921bc9c943fa2ea5d90efbc7ef71ddd8858778369694c45cc6ae`
- 前瞻資格：`NOT_ELIGIBLE`；原因為replay、覆蓋僅4/10及18個checkpoint缺值。
- `20261123T164356+0800_a8c0e9b3`是工具等待逾時留下的未完成replay嘗試，沒有
  `daily_report.json`或`run_manifest.json`，不是可用結果，也未被累積器讀取。

## 三時點方向與拒絕

| 股票 | 09:05 | 09:10 | 09:15 | 09:15主要拒絕原因 |
|---|---|---|---|---|
| 2468 華經 | SHORT / NO_TRADE | SHORT / NO_TRADE | SHORT / NO_TRADE | OPENING_RANGE_TOO_LARGE；STOP_DISTANCE_TOO_LARGE；放空資格UNKNOWN |
| 6148 驊宏資 | SHORT / NO_TRADE | SHORT / NO_TRADE | SHORT / NO_TRADE | OPENING_RANGE_TOO_LARGE；STOP_DISTANCE_TOO_LARGE；放空資格UNKNOWN |
| 4904 遠傳 | LONG / NO_TRADE | SHORT / NO_TRADE | SHORT / NO_TRADE | SPREAD_TOO_WIDE；EXCESSIVE_CHOP；STOP_DISTANCE_TOO_LARGE；放空資格UNKNOWN |
| 9933 中鼎 | LONG / NO_TRADE | LONG / NO_TRADE | LONG / NO_TRADE | OPENING_RANGE_TOO_LARGE；STOP_DISTANCE_TOO_LARGE |
| 8299、2603、3260、7765、5289、2451 | MISSING_DATA | MISSING_DATA | MISSING_DATA | STOCK_TICKS_LT_8；NO_VALID_FIVE_LEVEL_BOOK |

09:15排名範圍為`INCOMPLETE_4_OF_10`，唯一優先觀察為9933中鼎：LONG、
`WAIT_FOR_ENTRY`，不是立即合格交易。不能宣稱完成10檔全池排名。

## Baseline與WAIT結果

- Baseline：09:15沒有任何候選通過完整交易門檻；有效模擬成交0筆，扣成本損益、
  MFE與MAE均為`NA`，不是0。
- WAIT：4個獨立候選訊號，實際模擬成交0筆；扣成本損益、MFE與MAE均為`NA`。
- 2468與6148後續觸發形態門檻，但因放空資格為UNKNOWN，分別於09:23:00及
  09:22:30被`BLOCKED_SHORT_ELIGIBILITY`攔截。
- 4904與9933均為`SIGNAL_INVALIDATED`，未進場；因此不存在可驗證的進出場價格或
  成本後交易損益。

## 覆蓋率

4/10具完整09:00–10:30逐筆及五檔證據：2468（24,376/28,970筆）、6148
（10,810/15,394筆）、4904（550/2,056筆）、9933（3,311/5,605筆）。其餘6檔
均為0/0，保持`MISSING_DATA`。

安全計數：actual orders=0、fills=0、broker connections=0、subscriptions changed=0、
formal LONG files modified=0。
