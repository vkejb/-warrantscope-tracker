# EXP-103 成本遷移 · discovery

在 stock-strategy 執行 python3.11 -B -m cost_model_v01.migration_v2.run NEW_DIR。只重算已封存的 20261102–27 同成交，外部清單沿用 confirmed_v1 一張、已含滑價的成交價。每筆比對凍結主軌及壓力軌。最低 20 元仍為假設。正式 LONG 與跨日救援沿用原取整及稅別。日線與零股套用主軌僅供成本敏感度比較，不能作為實收當沖稅資格證據。

before.json 為 b0ddb0a 上從 stock-strategy 執行本版 probe.py 的原始輸出（PYTHONPATH=. python3.11 -B /path/to/probe.py）。固定單元案例與歷史交易分列。模型雜湊見 confirmed_v1/freeze.json。舊 config、凍結研究與原對帳證據保留原版本，重現舊研究需使用舊 checkout；不得重寫舊 hash 或沿用舊 seal 發布新結果。

在 stock-strategy 執行 python3.11 -B -m cost_model_v01.migration --strict 及 python3.11 -B -m cost_model_v01.code_audit_v1.check。前者掃描 Git 追蹤的 Python、JS、MJS 費稅常數，後者補查新增的多行設定與科學記號。migration_inventory.json 保留原 17 檔基線。新增檔須先 stage。歷史 JSON、未追蹤專案與敏感檔不在統計內。
