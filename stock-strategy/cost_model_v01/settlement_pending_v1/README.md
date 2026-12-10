# EXP-103 待結算期間的同成交比較

從 stock-strategy 執行 `python3 -m cost_model_v01.settlement_pending_v1.run NEW_DIRECTORY`。規格、輸入與輸出 SHA-256 見 run_manifest.json。固定沿用原 EXP-103 封存選樣與 11 月成交價、數量；逐筆檔標記日期。等候匿名結算時主軌直接呼叫正式歷史代理的佣金、最低費與稅額進位函數，壓力軌使用已凍結的 STRESS。兩軌均為研究假設，實際費率待驗。

輸出每筆新舊淨額、各組損益分布、去最佳筆敏感度與同成交差額的日分群區間；樣本少於兩日不估 CI。資料只涵蓋可配對成交，不將缺失訊號數視為零。成本／資料期間不同的舊數字保留原出處，不直接混合比較。

若取得匿名同事件回報，可用 `python3 -m cost_model_v01.settlement_pending_v1.callbacks < TIMES.csv` 彙總決策至送單、送單至 ACK／首次成交／撤單回報。每列同一筆模擬或觀察事件，欄位限 decision,submit,ack,first_fill,cancel_ack，均使用帶時區時間，缺值留白。情境及實測輸入須分開執行。現階段無可配對回報樣本。
