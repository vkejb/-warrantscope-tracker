# 12/31 原生量來源審查

使用本機 SDK 的 Python 環境，從 stock-strategy 執行 `python -B -m yuanta_intraday_shadow_v01.flag_review_20261231.run NEW_DIRECTORY`。驗封存和日報，離線讀取列舉及建立測試物件，不建立連線。trades.csv 依既有格式存旗標計數，每種一列。summary.json 附 SDK 與規格文件雜湊。舊檔僅能重算覆蓋率，無逐筆 WatchlistAll payload 可重播。

## 原生替代方案，待 Muse 審查

優先在隔離 shadow 小樣本驗證 SubscribeWatchlist 指定 17/19，按市場、股票及來源分開計數。先查訂閱容量與兩介面能否共存，僅在實際收到 WatchListResult.Value 且數值及單位可核對後才評估接入。另可用 GetWatchListAll 的 QueryWatchList.OrderBuyQty／OrderSellQty 做同時點核對。兩欄在 IO 規格為委託買進／賣出總口數，尚未證實台股個股支援與更新頻率。快照不可回填歷史。保留 asof ≤ 列時間及三欄各 >99%，不改錄製或 Tier 0 規則。

依據為本機 IO_Doc 下 SubscribeWatchlistAll、SubscribeWatchlist、GetWatchListAll 三份 IO_Spec。22 的 BuyVol／SellVol 和 42／43 均為第一檔量，28 為買賣價，29 的 TotalInVol／TotalOutVol 為內外盤成交量。只有 29 的 TotalVol 可在本場提供累計量。
