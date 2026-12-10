# EXP-101 Muse v1

inventory.tsv 保存使用者提供的 61 個模組、家族、變體數代理與六類決策，scope 保留複合判定。780 是 Muse 計數口徑；檔案代理可能重複也可能漏計，並非已辨識的 780 個獨立試驗。已淘汰範圍遵循使用者原文。

從 stock-strategy 執行 `python3 -m trial_ledger_v01.muse_v1.run NEW_DIRECTORY`。sources.json 的已凍結逐筆 CSV 由讀取器按列抽取；不同快照、參數、成交情境、方向各自列出，不合併交易。來源路徑與 SHA 指向原輸出版本；個別來源未證實的費率及成交模型語意仍為 UNKNOWN。trades.csv 以來源列號可查回原始交易。只在進出價、股數、方向均已知且為單段完整交易時套用已凍結研究主軌。權重為每筆交易一票。沒有成交的列不進入每筆成交期望值；有未評分樣本時，只列可評分子集的原始值。Sharpe 用未年化成交淨報酬與零參考報酬計算。歷史 SHORT 全屬 theoretical。端點以原來源單位呈現。

封存 74 出口的原始逐筆對照、區間與分組校正見 ../archived_endpoints_v1/discovery。此版本補上 Muse 家族／決策對照，不重跑策略。全家族共用日期矩陣尚不完整。確認協議與收據流程沿用 ../PROSPECTIVE_PROTOCOL.md 及 ../SEALS.md。原協議為雙側、含多候選 alpha 分配；Muse 單尾功效試算另屬不同設計。既有候選不得事後換用單尾或延長期限。
