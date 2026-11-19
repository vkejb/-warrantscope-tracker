# 未套用的正式接軌差異規格

本文件是未來變更規格，不代表已授權或已修改正式collector。

## 預計唯一接點

1. `yuanta_intraday_shadow_v01/collector_main.py`在完成原始訂閱後，建立容量為1的本機命令佇列。
2. 佇列只接受已經由本套件驗證、附SHA-256與到期時間的增量計畫；collector仍是唯一
   SPARK session擁有者，不增加登入或連線。
3. 既有callback先處理正式Stage A／expanded／0050，再把已核准外部股票寫入獨立
   `external_ticks.jsonl.gz`與`external_books.jsonl.gz`；不得改變正式LONG輸入。
4. 每個FunctionID分開保存request、OnResponse、第一筆有效行情與gzip flush證據。
5. 任一失敗只呼叫對應增量的`UnSubscribeStockTick`／`UnSubscribeFiveTickA`；不得重啟、
   重登或解除原有訂閱。
6. runtime registry只在回應、行情、落盤與健康檢查全部通過後標記READY；重複要求以
   READY registry去重。只有request或ack而證據未完成時不得去重。
7. 當日來源不存在時封存`NO_SOURCE_POST`，禁止搜尋前一日名單。

## 必須先通過

- 帳號所有連線合計使用量可驗證，追加後不超過3000。
- 同一collector連線跨FunctionID追加後不超過2000；每次同FunctionID不超過200。
- 3、5、8檔階梯均取得成功回應、行情到達、封存確認，callback error為0。
- 相同時段p95/p99延遲、最大資料缺口、CPU、記憶體、gzip flush及09:05／09:10／09:15
  決策延遲均通過既定UAT門檻。
- 正式LONG、Baseline、WAIT、broker adapter與既有seal雜湊不變。

本輪上述正式檔案實際diff為0。
