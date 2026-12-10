# 每日 seal 收據

以台北交易日命名，先核對來源日期、上游 manifest 的 artifact 雜湊、coverage、規則 hash 與零委託，再於收盤後執行。根目錄是 stock-strategy。

    python3 -m trial_ledger_v01.protocol seal LOCAL_SEAL.json trial_ledger_v01/seals/YYYY-MM-DD.json

工具使用原檔 bytes 的 SHA-256 與當前帶時區時間，已存在路徑會失敗。只 stage 當日收據並依主線流程提交，保留 Git 首次出現的 commit 時間。行情、匿名結算輸入與配對交易原始檔留本機。缺漏日應記錄 MISSING_DATA。若事後補檔，以新身分另行記錄，不能將歷史補件升為前瞻。本次未安裝定時任務。
