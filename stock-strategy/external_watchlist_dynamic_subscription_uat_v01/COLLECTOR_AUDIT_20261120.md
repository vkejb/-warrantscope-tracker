# 既有collector訂閱管理盤點

## 現況

- `collector_main.py`在登入後，把Stage A、0050與expanded universe去重成一個
  `subscribed_items`，再分別呼叫`SubscribeStockTick`及`SubscribeFiveTickA`。
- 同FunctionID以`batches()`分批，每次最多200檔。
- tick與book vendor list只存在collector程序內的區域變數；沒有外部查詢、追加或去重端點。
- `run_manifest.json.subscription_count`記錄股票數，不是FunctionID units，也不是帳號所有連線用量。
- `watchlist.json`能證明預定訂閱集合；行情callback與gzip能證明實際資料到達。

## SPARK回應

本機`YuantaSparkAPI.dll 2.0.0.1`的兩個訂閱方法實際回傳`System.Void`。現有collector只要
呼叫未拋例外就繼續，不等待獨立success acknowledgement；因此不能把函式返回值視為READY。
正式增量功能必須逐FunctionID保存request、OnResponse、第一筆有效行情及durable archive
confirmation。若券商沒有獨立ack，第一個合法OnResponse只能同時作為接受證據，仍必須另外
確認事件已寫入封存。

## 封存與負載

`AppendOnlyRun.append()`在callback路徑同步序列化，所有行情檔共用一把`threading.Lock`；gzip
每100事件flush一次。新增高成交量股票會增加callback工作、鎖持有時間、gzip大小及checkpoint
讀取量。不能只用新增股票數推論延遲。

## 可安全追加的前提

技術上可由既有collector持有的同一API物件追加訂閱，不需要重新登入或重啟；但目前沒有
安全控制端點及runtime registry。本輪獨立介面已定義查詢、增量請求、回應、行情、落盤與
局部回滾契約。正式接軌只應讓collector注入這個port，不得讓研究模組持有帳密或建立連線。

## 尚未授權的正式差異

1. collector新增容量為1的本機命令佇列及FunctionID runtime registry。
2. AppendOnlyRun新增獨立`external_ticks`／`external_books`及訂閱證據封存。
3. callback routing接受當日核准的外部symbol，但不得流入正式LONG候選或交易邏輯。
4. 失敗只解除本次增量vendor list；保留啟動時原始訂閱與服務程序。

上述正式檔案本輪實際diff為0。
