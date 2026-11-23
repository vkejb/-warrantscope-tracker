# 動態補訂閱正式接軌最小變更與階梯UAT（未套用）

本文件只凍結未來正式變更範圍；本輪正式collector diff為0，沒有新增訂閱或SPARK連線。

## 現況容量基準

11/23完成的collector seal記錄413檔。逐檔使用兩個FunctionID：

- `D20A280A` / `SubscribeStockTick`：逐筆。
- `D20A3C0A` / `SubscribeFiveTickA`：五檔。

所以此連線可驗證下限為413 × 2 = 826 units。階梯追加3／5／8檔後分別為
832／836／842 units，低於單連線跨功能2000；每階段逐筆與五檔各一批3／5／8檔，
低於同功能單次200。這不能證明單帳號總量低於3000；正式UAT前仍須由SPARK帳戶
查詢或官方回應取得所有連線合計用量，否則容量gate維持`NOT_READY`。

## 唯一允許的最小正式差異

取得另行批准後，預計只修改下列collector接點：

1. `yuanta_intraday_shadow_v01/collector_main.py`：在既有初始逐筆／五檔訂閱完成後，
   建立容量1的本機命令佇列；只接受含交易日、輸入SHA-256、到期時間、market及兩個
   FunctionID的已驗證增量計畫。由既有collector session執行，不登入、不重啟。
2. 同檔既有callback路由：正式Stage A／expanded／0050處理順序不變；增量股票只
   旁路寫入external專用封存，並記錄request、OnResponse、第一筆有效tick/book及
   durable flush四段證據。
3. `yuanta_intraday_shadow_v01/collector.py`：只新增external tick/book append-only gzip、
   健康計數與manifest hash；不得改變現有正式LONG讀取的檔名、資料結構或內容。
4. 接入已通過離線UAT的`IncrementalSubscriptionController`受限port；禁止控制器
   自行持有帳密、建立session或呼叫下單API。

不在範圍內：Baseline、WAIT、正式LONG、broker adapter、LaunchAgent及登入流程。

## 3→5→8檔真實行情UAT

每階段使用同一既有collector連線、全新預先核准測試日，依序執行且逐階段人工放行：

1. 追加前封存帳號總units、連線units、正式LONG輸入hash、callback與gzip基準。
2. 送出兩個FunctionID的精確增量批次；每檔必須取得成功回應、第一筆有效行情、
   external gzip可讀及durable confirmation，才可標記READY。
3. 以相同時段、相同股票共同範圍比較追加前後：callback receive lag p50/p95/p99、
   最大received-at缺口、每分鐘callback量、callback errors、gzip flush延遲、CPU及記憶體。
4. 固定fail-closed門檻：callback errors=0；任何檔tick或book缺證據即該檔NOT_READY；
   最大資料缺口不得超過120秒；09:05／09:10／09:15決策讀取不得超過既有60秒限制；
   正式LONG輸入hash與行為必須一致。延遲相對門檻須在正式UAT前由使用者批准並封存，
   不得看完結果再調整。
5. 3檔階段全部通過後才可進5檔；5檔全部通過後才可進8檔。任一階段失敗即停止，
   不得以重啟collector或新SPARK連線補救。

## 回滾

- 只對本次成功追加的股票，以相反順序解除五檔及逐筆增量；不得解除原有訂閱。
- external registry標記`ROLLED_BACK/NOT_READY`並保留全部request、回應、行情及錯誤證據。
- Forward Shadow缺值維持`MISSING_DATA`；正式LONG繼續使用原封存與訂閱，不重啟。
- 回滾後再次核對原始訂閱registry、callback error、正式LONG輸入hash及collector存活狀態。

## 啟用前需要的明確批准

1. 讀取正式帳號所有連線訂閱用量及保存去敏容量證據。
2. 修改上述兩個collector檔案並建立external專用封存。
3. 在既有正式session依3→5→8檔執行真實行情UAT與必要的增量解除訂閱。
4. 凍結延遲／資源接受門檻與UAT日期、股票、觀察時段。
5. UAT通過後另行批准正式啟用；LaunchAgent、部署與push仍需各自明確批准。
