# 12/30 原生量診斷
從 stock-strategy 執行 `python3 -m yuanta_intraday_shadow_v01.native_review.run NEW_DIRECTORY`。只讀指定封存，trades.csv 為批次彙總，不含行情。依原訂閱順序分批，callback_seq 去重。股票日有值指至少一列有值，不作 >99% 驗收。歷史缺值不修補。

次場查 g4_recording.json 的 native.index_flag_counts、batches、missing_rows。SUBMITTED_VOID 只表示呼叫返回，symbols_observed 表示至少一種目標量回報，三欄仍各自按列驗收。實收 17/19 若持續缺席，可另行驗證 SubscribeWatchlist 指定這兩個 enum 或 QueryWatchList.OrderBuyQty/OrderSellQty 快照的市場適用性、單位及時序，未驗證不接入。42/43、深度及內外盤量不替代。

## 本機容量快照（GB，非封存統計）
12/29 22:25 後兩套研究快取增量約 9.80，shadow 約 0.282，獨立五檔約 0.003。541 檔 SHA-256 核對通過，節省 6.075，可用 13.14 → 19.23（WARNING）。12/14–30 單次錄製最大約 0.644，兩倍預留 1.29，目前可容納。其他程序仍可能占用空間。
