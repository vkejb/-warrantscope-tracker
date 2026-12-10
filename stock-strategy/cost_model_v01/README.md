# EXP-103 研究成本模型

從 stock-strategy 執行。model.py 的 CostModel.fee(side, price, shares) 提供手續費、賣出稅與總費用，long_net 以相同股數的買賣價算出淨額。部分成交先依同一委託彙總 VWAP，重送委託另算最低費。價格不含模型額外滑價。金額採 Decimal；本版研究情境假設每筆手續費與稅向下取整、最低手續費 20 元。實際收費的取整與最低費需由結算驗證。

    python3 -m cost_model_v01.run NEW_DIRECTORY
    python3 -m cost_model_v01.settlements < LOCAL_ANONYMOUS_TOTALS.csv
    python3 -m cost_model_v01.migration
    python3 -m cost_model_v01.migration --strict
    python3 -m unittest cost_model_v01.test_model

freeze.json 綁定壓力情境程式 SHA-256。主軌仍待結算。彙總只收 side,turnover,commission,tax，方向 BUY 或 SELL，至少十個不同成交金額，含兩邊最低費區與比例區。每列須為單筆收費單位。工具僅輸出擬合費率、樣本數、最低費及樣本內誤差。整數手續費通常只辨識費率區間，程式採交集的中點；若未涵蓋門檻或稅額對不上則拒絕。不可將擬合自動發布為正式費率。

migration_inventory.json 列出已追蹤 Python/JS/MJS 費率文字掃描命中位置。八個歷史研究設定共用牌告費率與一般賣出稅，仍保留原研究折扣與最低費。正式 LONG、既有前瞻依賴及封存比較模型尚有既有費率。普通模式檢查清單漂移；嚴格模式只要尚有命中就回傳失敗。文字檢查範圍未涵蓋所有設定檔或等價數學式。既有研究原始結果保留在舊版。見 [執行證實報告](EXECUTION_VERIFICATION_REPORT.md)。

已有逐事件對齊的匿名時間戳可執行 python3 -m cost_model_v01.timing，從標準輸入讀取 exchange_time,received_at,decision_at,submitted_at，輸出三段延遲的樣本數與分位數。各欄須帶時區，缺少任一端的區段列為缺測。
