# 盤前動態補訂閱安全實作與Offline UAT報告

## 結論

獨立UAT模組已完成，狀態為`OFFLINE_UAT_PASS_PRODUCTION_NOT_AUTHORIZED`。正式collector、
正式LONG、broker adapter、Baseline V0.2及WAIT_FOR_ENTRY V0.1均未修改；本輪SPARK登入、
訂閱呼叫、collector重啟、委託與部署全部為0。

正式啟用仍為`NOT_READY`，主要阻擋是無法從現有封存驗證單帳號跨所有連線的即時總用量。
離線計算只證明本collector連線本身的下限，不可當作3000上限的帳號級餘額證據。

## 實際FunctionID容量

- 逐筆：`D20A280A`，`SubscribeStockTick`。
- 五檔：`D20A3C0A`，`SubscribeFiveTickA`。
- 每檔占2個跨功能訂閱單位。
- 11/18基準371檔，因此本連線至少使用742 units。
- 外部10檔缺少3661、3491、2404；追加3檔是6 units，本連線投影748/2000。
- 3／5／8檔階梯分別投影748／752／758；兩個FunctionID各只需1次追加呼叫，低於單次200。
- 上述帳號投影是假設沒有其他連線用量的下限情境；正式容量必須另取得帳號級證據。

## 控制介面

控制器只能由現有collector注入已登入session的受限port。它不含登入程式，先送出兩個
FunctionID的增量請求，再逐檔要求：成功回應、有效行情到達、封存確認、callback error為0、
最大資料缺口不超過120秒。全部成立才`READY`。

回應拒絕、部分成功、行情未到、封存失敗、三種逾時、callback error及資料缺口超標均為
`NOT_READY`，而且只反向解除本次增量tick/book清單，不解除原訂閱、不重啟collector。
相同要求第二次送入時由完整READY registry去重，vendor request維持2次，不增加到4次。
當日未提供名單時實測輸出`NO_SOURCE_POST`，且`previous_day_fallback_used=false`。

## 負載與延遲

3／5／8檔離線序列化代理分別處理6,000／10,000／16,000事件。本機效能數字只量測JSON序列化
與digest，不是SPARK、網路、callback排程或gzip延遲，不能用來宣告正式負載通過。

依11/18的371檔、3,616,523個行情事件及153,850,649 bytes gzip作均勻每檔估計，新增
3／5／8檔可能增加約0.81%／1.35%／2.16% callback量及約1.24／2.07／3.32MB壓縮資料。
熱門股事件量高度不均，此數字只能用於規劃，不能視為延遲上限。

正式p95/p99、CPU、記憶體、gzip flush、實際資料缺口及09:05／09:10／09:15延遲仍需在
使用者批准後，以既有同一連線依3→5→8檔執行階梯UAT。

## 測試

- 動態補訂閱：20/20通過。
- Forward Shadow：12/12通過。
- Baseline V0.2：11/11通過。
- WAIT_FOR_ENTRY V0.1：3/3通過。
- 最新UAT artifact SHA-256：全部通過。

最新完整輸出以`uat_results/`中本輪最後一個不可覆寫目錄為準。

## 需要另行批准

1. 讀取或查詢正式帳號所有連線的訂閱總用量。
2. 讓現有collector session進行3、5、8檔真實增量訂閱UAT。
3. 修改`collector_main.py`以接入受限命令佇列及獨立外部行情封存。
4. 執行任何collector重啟、LaunchAgent變更、部署或push。

未取得上述批准前，不得把本模組的mock `READY`視為正式行情READY。
