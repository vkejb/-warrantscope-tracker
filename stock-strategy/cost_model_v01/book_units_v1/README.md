# EXP-103 G1 · discovery

在 stock-strategy 執行 python3.11 -B -m cost_model_v01.book_units_v1.run NEW_DIR。固定 Top30，pre 20261123–27，post 20261207–11，剔除 PARTIAL_SESSION。輸出不可覆寫，manifest 記錄輸入及程式 SHA-256。

本版只評估已封存 schema 的證據缺口。StockTick / FiveTickA 的 market 只有交易所，tick_type、index_flag 缺乏整股限定證明。無逐日處置排除證據、五檔交易所時間、逐筆撤單識別、漲跌停價。全樣本隔離。每欄每期必須有兩條獨立證據、合格股票日倍率一致率 ≥99% 且例外可解釋。此 schema 無法滿足，停止於 UNKNOWN。二至五檔不能借用最佳檔結果。

stock_days.csv 每列為隔離股票日。raw 為 09:00–13:30:00.999 Type 0 按股票及 serial 去重加總，ratio 為官方股數/raw。非 1000 是反例。TWSE MI_INDEX 見 manifest 原始 notes。[TPEx 不含定價](https://www.tpex.org.tw/zh-tw/mainboard/trading/info/mi-pricing.html) 未確認排除零股。

延用開盤 15 分鐘接收順序，前後最佳價同價且區間唯一正成交同價計 price，正減量計 paired。equal、greater、1000x 對照成交量，倍率為減量/成交量。全列反例，撤補單混雜。summary 的 excess_quantiles 是大於 1 的倍率 p05/50/95。五檔價按一般股票跳動單位抽查，零值略過，±99999.9999 單列。無策略變體。
