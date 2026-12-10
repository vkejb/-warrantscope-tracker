# EXP-101 封存結果回填

從 stock-strategy 執行 `python3 -m trial_ledger_v01.archived_endpoints_v1.run NEW_DIRECTORY`。假設與參數沿用 path_failure_stop_validation 的既有試驗，規格程式與資料雜湊見 run_manifest.json。資料期間以逐筆 session 欄為準。研究等級 DISCOVERY，這次只讀既有結果；不得再次搜尋出口或重用這五日作確認。

主要終點為每筆已完成交易的淨額。按平倉順序算累積回撤與連虧。移除最佳一筆、三筆及最佳三分之一後均列剩餘樣本平均。以相同進場身分配對原基準；CI 為整日分群抽樣 2,000 次的百分位區間，僅五個 session，精確度有限。

73 個非基準版本共用日別相同的 32 組符號翻轉。以各日配對淨額差總和除以日總和平方和平方根作為自正規化分數，在聯合對稱虛無假設下作單尾 Romano–Wolf stepdown max 統計與 Benjamini–Hochberg 校正。校正範圍限此 panel，BH 解讀另需適當依賴假設。完整 Muse 試驗家族校正仍為 NA。[Romano 與 Wolf 的方法](https://www.econ.uzh.ch/dam/jcr%3Affffffff-935a-b0d6-ffff-ffffd823d949/jasa.pdf)

Sharpe 以未年化逐筆淨報酬、零無風險報酬計算。描述性 DSR 以 74 作試驗數，用跨版本 Sharpe 變異估計極值門檻，並用偏態、峰態調整；版本和交易高度相依。CSCV 將五個交易日按時序切四個不跨日區塊，窮舉六種互補配置，以 OOS Sharpe 排名、平均同分勝者處理 ties。區塊長度不等，PBO 是此分割下的診斷。未見日期數為零，兩者均不證成有效或無效。

Muse B/C、六類決策的原始鍵值尚未提供，保留空值。不可把此子集額外加到使用者報告的 780 變體下限。原始逐筆表保留退出原因與細節，以 run_manifest 的來源路徑與 hash 核對。

以 `python3 -m trial_ledger_v01.archived_endpoints_v1.link_ledger NEW_FILE.json` 重建 ledger_supplement.json。它將 74 列結果逐列綁定既有 trial_id。
