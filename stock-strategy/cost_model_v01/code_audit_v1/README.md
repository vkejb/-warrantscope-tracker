# 增量費率稽核

在 stock-strategy 執行 `python3 -m cost_model_v01.code_audit_v1.check`。相對 e6edbe0 掃描已追蹤 Python、JS、MJS 的新增或修改；新增檔須先 stage。完整掃描另用 `python3 -m cost_model_v01.migration --strict`。遷移前的 migration_inventory.json 僅供歷史對照，嚴格掃描要求 0 命中。此檢查涵蓋常見欄位與數字寫法；動態計算、設定檔與不同命名仍需人工核對。
