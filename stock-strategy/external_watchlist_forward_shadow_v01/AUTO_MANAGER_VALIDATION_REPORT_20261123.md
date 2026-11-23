# Forward Shadow自動啟動管理器本機驗證（2026-11-23）

## 實作邊界

- 新增 `auto_manager.py`；既有 `runner.py`、Baseline V0.2、WAIT_FOR_ENTRY V0.1、
  成本模型、正式LONG、broker adapter及collector均未修改。
- 只接受精確檔名 `watchlist_YYYYMMDD.csv`。可在08:55前等待當日檔案發布；截止仍
  不存在即`NO_SOURCE_POST`，不搜尋昨日名單。
- 必須在09:00前啟動管理器。09:00後只等待既有collector的當日run、可讀gzip、
  callback error為0及新鮮0050行情；最晚09:04未就緒即
  `COLLECTOR_NOT_READY_TIMEOUT`。
- 候選池行情不完整不阻止Shadow留下證據；runner逐檔輸出`MISSING_DATA`，且該日
  不具完整前瞻樣本資格。
- collector就緒後，以`O_EXCL`原子建立當日`activation_claim.json`。即使runner失敗，
  claim也永久保留，後續啟動一律`DUPLICATE_START_BLOCKED`，避免挑選較佳結果。
- runner成功後才呼叫既有累積器。replay、不完整樣本及同日重複合格run仍由既有
  累積器排除。

## 狀態與不可覆寫證據

每次呼叫建立新的`manager_runtime/YYYYMMDD/attempts/<timestamp_uuid>/`，包含
`events.json`與`manager_result.json`；取得啟動權的日子另有
`activation_claim.json`及`activation_terminal.json`。上述JSON皆以exclusive create
寫入，不覆寫既有結果。

已驗證狀態：

1. 當日無名單但昨日有檔：`NO_SOURCE_POST`，fallback=false，不建立claim。
2. 非10檔或格式錯誤：`INVALID_SOURCE`。
3. collector先未就緒後就緒：runner與累積器各呼叫一次。
4. 同日第二次啟動：`DUPLICATE_START_BLOCKED`，runner不再呼叫。
5. runner例外：`FORWARD_RUNNER_FAILED`並保留claim，重試被阻擋。
6. collector逾時：`COLLECTOR_NOT_READY_TIMEOUT`，不偽造run。
7. 09:00後才首次啟動：`MANAGER_STARTED_AFTER_0900`。
8. 程式碼不含broker adapter、SPARK登入或訂閱呼叫。
9. 管理器等待期間發布當日名單：接續collector檢查並只啟動一次。

## 測試結果

```text
PYTHONPATH=. python3 -m unittest discover -s external_watchlist_forward_shadow_v01/tests -v
Ran 21 tests in 0.047s
OK
```

本輪沒有安裝LaunchAgent、沒有啟動管理器於正式時段、沒有建立SPARK連線、沒有
修改訂閱、沒有下單、沒有部署或push。
