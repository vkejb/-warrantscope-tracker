# EXP-103 G1 × EXP-104 · discovery

於 stock-strategy 執行下列命令，輸出必須是新目錄。

    python3.11 -B -m cost_model_v01.book_units_v1.run RAW_CHECK
    cmp RAW_CHECK/stock_days.csv cost_model_v01/book_units_v1/discovery/stock_days.csv
    python3.11 -B -m cost_model_v01.book_units_v2.run NEW_DIR

沿用 v1 固定九日（11/23–27、12/08–11，12/07 部分日排除），按日期、市場、代號與 EXP-104 一對一比對。exclusions.csv 可用相同鍵回查 v1 每筆統計與反例。只在公告處置 NO 的隔離組加總 09:00–09:15 同價單筆成交與最佳檔減量，撤單或補單仍可能混入。交易所日總量只對照逐筆，TWSE 不列，TPEx 僅供診斷。

本版限已稽核的 v1 schema。oddlot_regime 只分期，無法隔離零股成交與試撮。逐筆、五檔均須整股來源證明，逐欄另需兩條獨立證據、≥99% 股票日一致且例外可解釋。空分母維持 UNKNOWN。沿用 EXP-103 至少 5 session、兩市各至少 5 檔，按期獨立驗收。未另設股票日門檻。無新策略變體。
