# EXP-103 盤中研究主軌 2026-12-11

依 Muse 交接凍結買賣佣金與賣出稅，沿用共用 CostModel。來源、規格與實作 SHA-256 在 freeze.json。最低費 NT$20 屬未驗證區間。每筆委託分邊捨去到整元。壓力軌沿用 STRESS。11 月三組封存成交的 discovery 比較可從 stock-strategy 執行 `python3 -m cost_model_v01.confirmed_v1.run NEW_DIRECTORY`。舊正式引擎使用進位，歷史結果以各自版本保存。
