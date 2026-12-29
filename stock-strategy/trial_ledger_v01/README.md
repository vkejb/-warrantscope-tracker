# EXP-101 研究試驗總帳

從 stock-strategy 執行。results.json 的 rows 可依來源、模組、變體或參數查詢，family_counts 對應稽核群組。完整協議見 [PROSPECTIVE_PROTOCOL.md](PROSPECTIVE_PROTOCOL.md)，每日收據見 [SEALS.md](SEALS.md)。

    python3 -m trial_ledger_v01.run NEW_DIRECTORY
    python3 -m trial_ledger_v01.protocol query trial_ledger_v01/discovery/results.json LINEAR_RIDGE
    python3 -m trial_ledger_v01.protocol register LOCAL_REGISTRY candidate.json candidate_name 1
    python3 -m trial_ledger_v01.protocol record LOCAL_REGISTRY/candidate_name day.json LOCAL_SEAL.json
    python3 -m trial_ledger_v01.protocol status LOCAL_REGISTRY/candidate_name
    python3 -m unittest trial_ledger_v01.test_protocol

登記檔的 primary_endpoint 固定 mean_paired_net_R。signal_hash、cost_hash、execution_hash 為小寫 SHA-256。day.json 包含 day、spec_hash、seal_hash、coverage 與 paired_R。上游證據摘要包含同日、同 coverage、同 spec_hash、三個身分 hash、零委託計數與 outcomes_sha256。後者是 evidence.encode(paired_R) 的 SHA-256。

回填固定讀 Git 版本 027836b 與 local_sources.json 所列本機研究文件。Git 版本可重現已追蹤資料，僅本機來源需要保留 manifest 指定版本。CSV 解出已知參數欄組合；Markdown 取帶數字的比較列；signal_lab 加入有紀錄的 mode/side、arms 與 RULES。source_metadata 保存可辨認的 seal／模型版本。來源缺少獨立變體或成本身分時，保留未知；同報告重複記載與未落盤的歷史挑選會使工作列數與真實試驗數出入。模組索引也涵蓋治理與基礎設施，family_count 是稽核群組數。ledger.schema.json 說明格式。基線查詢可定位正結果；跨全部歷史試驗的最佳結果校正目前為 NOT_READY。

[2026-12-16 治理登記](governance_20261216.csv) 為總帳附表，記錄 G5、R-031、R-032。無新增策略試驗，歷史總帳及 alpha 分配不變。
