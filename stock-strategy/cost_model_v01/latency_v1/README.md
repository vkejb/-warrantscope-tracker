# G4 延遲盤點與量測設計

只讀 2026-11-11 至 12-11 含 realtime expanded observer 的本機封存。檢查 COMPLETE、來源雜湊、零下單、observer 終態與同來源 paper manifest。非完整場只列狀態。以 run、股票、排定時點配對，缺配對不補。逐筆行情取台北時間 09:00:00 至 13:30:00 整秒結束、tick_type 0、正成交量。quote_time 與本機 received_at 跨鐘，含時鐘偏移及排隊，負值另計。五檔只有接收時間。

decision_time 是排程格點，at 是寫事件前取時，包含等行情推動的時間。decision_evidence 空白，無法連到唯一觸發行情。paper 只取 PRODUCTION_ANTI_CHASE，simulated_fill_time 為出場。各段按事件等權、最近秩，缺值 NA。trades.csv 收錄非行情配對，逐筆行情保留本機。禁止以其他區段替代 EXP-102 的決策至送單。

## 後續 shadow 埋點（本次未部署）

同機每點記 UTC、monotonic_ns、run、股票、事件序號、trace_id、程式雜湊。以單調鐘算同程序差值，牆鐘只作對時，另記校時偏移。從 callback 入口保留交易所時間及接收時間，傳遞原始事件序號，逐段記錄以下時點。

1. callback 入口 → 入列 → 出列 → 訊號觸發 → 判定完成，另記排定時間及拒絕原因。
2. 判定完成 → 委託組裝開始及結束 → 預定送單時間 → 到達模擬 API 邊界。獨立 shadow 使用無網路的記錄器，禁止載入下單介面，至此終止。判定完成到邊界為本機代理，與 250 ms 比較分位差及超時率。
3. 真實 API 呼叫、送出、ACK、逐筆成交及撤單回報入口需另行授權實單環境，僅設計。以匿名委託關聯碼配對，分開記首次與末次成交，未回報另計，不填零。

逐日核對完整場、零券商呼叫、掉包、重複、逆序及缺配率，異常隔離，按日及合併列 n、p50/p90/p99。未具備實際送出證據前維持 BLOCKED。

## 重現

在 stock-strategy 使用 Python 3.11 及 manifest 所列封存，執行
`python3.11 -B -m cost_model_v01.latency_v1.run NEW_DIRECTORY`。輸出目錄須不存在。規格與輸入 SHA-256 見 discovery/run_manifest.json。
