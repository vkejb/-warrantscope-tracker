# 2027-01-04 隔離原生量 probe

在 stock-strategy 用已裝 Python.NET 的 SDK 環境執行 `python -B -m yuanta_intraday_shadow_v01.probe_20270104.run NEW_DIRECTORY`。只建請求物件、樣本與 manifest，沒有連線。trades.csv 是候選清單，使用 12/30 已封存擴大池與 12/31 官方同市場 EOD 交集，按成交股數及代號排序，各市場非零成交前後各 5 檔。高低為池內相對排名。1/4 必須再核對全數在主錄製中，缺檔不換樣。

元大跨平台手冊 PDF 第 59 頁（頁尾 58）及 FunctionList.xlsx，雜湊見 results/summary.json。不同功能合計 2,000，指定欄位按檔數乘欄位數，單次 200、同功能每秒 10 次。SubscribeWatchlist 3523888651 與 SubscribeWatchlistAll 1644840458 功能不同，同帳戶同連線並用仍 UNKNOWN。GetWatchListAll 500016 每次 600 檔，同功能每秒 3 次。重複登入禁止。帳戶 3,000 為本專案既有 UAT 限額，非當日用量證據。

## 啟用條件與停止

本模組沒有接入主錄製。需要既有隔離報價介面提供已綁定的 SubscribeWatchlist、UnSubscribeWatchlist、GetWatchListAll 及專用回報路由，不開新連線。當日帳戶與連線剩餘均須至少 60、共存已驗證、頻率已保留、主錄製正常且 12/31 seal 有效。缺任何證據停在 BLOCKED_LIVE。1/4 09:05 後觀察 300 秒，單批 60 單位，快照每 5 秒一批 20 檔。每次只允許一筆未完成查詢。使用端須序列化呼叫 Probe，各健康變化立即呼叫 pulse，正常每秒呼叫。gap、重連、覆蓋異常或健康訊號中斷即停並只解除 probe。無隔離路由或無健康監視時不得啟動。

receive 收指定欄位，book 接同代號整張五檔，snapshot 收專用查詢回報，時間均用同一接收時鐘。只配對快照前 1 秒內最新值，列各檔各旗標有效次數及 Hz、invalid、配對及相等數。比較總量與可見量的原值、乘千與除千情境，不由深度推導總量。絕對單位需獨立證據，未證實維持 UNKNOWN。save 僅寫一次彙總，上限 64 KiB；不存帳號、行情或原始回報。

17/19 有到達且單位成立才送 Muse 審接入方案，按全池 N 核對現有用量加 3N、維持 asof ≤ 列時間、三欄各 >99%。未到達或容量不足須另提替代證據，未發送不得記為零到達。正式 LONG、SHORT、Tier 0 與 EXP-201–207 均不變。

## 1/1 本機盤點

日報 12/31 至 1/1 可用空間 19,291,213,824 → 17,855,860,736 bytes。兩次 14:00 間 repo 中 mtime 落在區間的 stock-strategy 檔案占 9,764,864 bytes，無法還原全機淨變化，來源 UNKNOWN。21:42 約 17.63 GB（WARNING），高於近期單場兩倍約 1.29 GB 加 probe 64 KiB，未刪檔。1/4 盤前須重查。
