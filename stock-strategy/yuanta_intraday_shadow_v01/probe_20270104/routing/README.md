# 原生量 probe 隔離路由（離線）

從 stock-strategy 使用本機 SDK Python 執行 `python -B -m yuanta_intraday_shadow_v01.probe_20270104.routing.run NEW_DIRECTORY`。trades.csv 只列凍結樣本的合成比對數。未建立 Trader，三個呼叫均為 mock；此測試不提供共存、實收或容量證據。

## 現有連線介面

主程式尚未掛接。介面只接受 QuoteHost 綁定的 SubscribeWatchlist、UnSubscribeWatchlist、GetWatchListAll 三個單參數 callable。呼叫端保有連線與權限，不交付登入資料。每個連線世代一個 Route，serve 在獨立工作執行緒中執行，三個 callable 須可在該執行緒安全呼叫。主回報先走原路，再鏡射 on_response(generation, mark, index, name, handle, value)，不得依路由回傳值跳過主處理。book 傳整張五檔數量，pulse 每秒且每次主健康變化送入。離線介面不讀主錄製檔、不註冊 SDK handler。

依 OnResponse 與 FunctionList 的 mark、功能 ID、名稱分流。僅收當代、凍結名單的 17/19/10，查詢只允許一筆待回且整批市場與代碼吻合。SDK 無可用的逐查詢識別證據，同一回報管道必須確保專用，否則不可啟動。只在有界記憶體暫存純量，容量 512，主回呼不等待 worker。心跳超過兩秒、gap、重連、覆蓋異常、佇列溢位或回報衝突時停止 probe，僅解除它自己的指定欄位。

## 判定

沿用 2027-01-04 凍結規格。08:50 前須有當日同連線共存、帳戶和連線各剩至少 60、專用路由、完整名單及健康證據。未齊則 DEFER_NEXT_SESSION，列 missing，主錄製照常。失敗或未送不代表 17/19 未到達。通過前不啟動 60 單位，1×1 共存及容量量測另行實測，不自動改日期、不改 Tier 0。
