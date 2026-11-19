# 盤前動態補訂閱 Offline UAT V0.1

- 狀態：`OFFLINE_UAT_PASS_PRODUCTION_NOT_AUTHORIZED`
- 基準run：`20261118T005013.075437Z_7640abb2`
- 基準：371檔 × 2 FunctionID = 742 units。
- 11/18增量：3661, 3491, 2404；3檔 × 2 = 6 units；投影748/2000。
- 帳號3000上限：只知道本連線下限742，其他連線用量未驗證，因此production gate維持NOT_READY。

## FunctionID

- 逐筆：`D20A280A` / `SubscribeStockTick`。
- 五檔：`D20A3C0A` / `SubscribeFiveTickA`。
- 3／5／8檔分別增加6／10／16個跨功能訂閱單位；每個FunctionID各1次追加呼叫，均低於單次200。

## UAT結果

- 成功回應、行情到達、封存確認三項全部成立才READY：mock成功情境通過。
- 回應失敗、行情未到、封存未確認：全部NOT_READY並只回滾增量清單。
- 部分成功、回應逾時、行情逾時、封存逾時、callback error、資料缺口超標：全部fail closed。
- 相同增量要求第二次送入時由READY registry去重，vendor request數不增加。
- 當日名單未提供時輸出NO_SOURCE_POST，previous_day_fallback_used=false。
- callback負載僅完成離線序列化代理；未使用SPARK，不能代替正式p95/p99與gzip測試。
- 均勻估計新增3／5／8檔的callback量約增加0.81%／1.35%／2.16%；高活躍股可能顯著偏離。

## 正式變更

- 本輪正式collector、正式LONG、broker adapter、Baseline、WAIT實際變更數：0。
- 未登入SPARK、未新增訂閱、未重啟、未下單、未部署。
- 取得明確批准後仍須執行同一連線3→5→8檔階梯UAT，並取得帳號全連線即時使用量。
