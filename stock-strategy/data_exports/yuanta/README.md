# Muse 行情匯出

在 stock-strategy 執行，使用已安裝的 SDK 與既有 macOS 鑰匙圈。程式不要求輸入秘密。只在本機保存資料。API 登入、權限、限流、鎖定等錯誤均停止，勿自動重跑。

```sh
PY="$HOME/Downloads/YuantaSparkAPI_osx-arm64_Python/.venv/bin/python"
"$PY" -B -m data_exports.yuanta.export A
"$PY" -B -m data_exports.yuanta.verify data_exports/yuanta/manifest_20261229.json
"$PY" -B -m data_exports.yuanta.export B
"$PY" -B -m data_exports.yuanta.export C
```

每次單獨執行一個任務。Ctrl-C 停止，退出 1 也可能代表有缺漏，先查當天 manifest 的任務 status 和 missing。版本以 git_commit 與 source_sha256 為準。verify 在原輸出目錄比對雜湊、帳號格式及 A 的時序、重複、OHLC、數量與缺漏。

- A 先查 4916 最新收盤日與同日日 K，OHLC 絕對容差 0.000001，總量容差 0。再查固定清單與 symbol_list.txt 的新增代碼。用最近 20 個收盤交易日當分母，僅送出近 20 個日曆日內的逐日查詢。TWOTC 由本機當日上櫃收盤檔辨識，其餘走 TWSE。保留原始 DealVol。時間為 SDK 分鐘標籤，不推斷同根內觸發先後。同日續跑會檢查既有檔案與日 K 驗證，跳過已查項目。跨日執行前將 kline_1m 連同舊 manifest 複製至獨立封存目錄後移走舊 kline_1m，避免覆蓋。
- B 交易日 08:55 至 13:35。可當天提前執行。僅網路中斷碼 2、3 在已登入錄製中觸發重新連線，最多三次。gaps.json 記錄中斷至重新送出訂閱，未恢復時 end 為 null。資料中斷但 SDK 未發斷線事件時無法自動判定。每分鐘 flush，關閉時結算。flag 20、21、50 更新買、賣、雙側，0–19 更新單一欄位，其他旗標不更新前五檔。未收到的側留空，bid_ts、ask_ts 標出各側來源。SDK 五檔物件沒有交易所時間。以 032137 的 bid_ts 更新點切段，五個買價全為零才視為無委買價，到下一次更新為止，排除缺口、首筆之前及未確認尾段。無價未必等於無量，須另查委買量。不得將整段視為已證明持續在線。
- C 為選配，查當日 09:00 至 13:30 區間，保留 InOutFlag，未驗證實機完整性。

單次等待程序 record_once 接受 YYYYMMDD，08:53 轉入 B，當日過窗即退出。登出、關機、休眠、網路與鑰匙圈狀態都可能影響錄製。手動取消本次 launchd 作業可執行 `launchctl remove local.muse.yuanta.book.20261230`。
