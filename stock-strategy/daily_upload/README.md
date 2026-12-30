# 每日 shadow 摘要

在 stock-strategy 執行 `python3.11 -B -m daily_upload.install` 安裝個人 LaunchAgent。需登入 macOS、系統時區為台北、允許排程存取目前 repo 及既有 Git 認證。無需啟動 Codex。收集仍由既有 08:50 shadow 排程執行，本程式不載入券商模組。

每天 14:00 讀當日封存，若尚無 audit 或完整場的盤後 seal 尚未出現，14:30、15:00 重查。最後仍未就緒則上傳異常。已確定的部分場直接報告，休市含週末寫 NO_SESSION。超出已驗證日曆年份記 FAILED。睡眠可能使 launchd 合併或延遲執行，關機或未登入可能漏跑。手動重查用 `python3.11 -B -m daily_upload.run`，台北時間 14:00 後有效。

只接受固定欄位與錯誤碼。程式版本及磁碟 bytes 固定於首次檢查，實際錄製程式雜湊另列。設定雜湊為時區、時段、版本、G4 樣本門檻及當日 Stage A 設定的排序 JSON。G4 採本機 decision_to_mock_boundary，依 R-045，p50/p90/p95/p99 分別至少 30/100/200/1,000 筆，僅描述性。不完整或未通過品質驗證的分位數均 NOT_ESTIMABLE。FULL_SESSION 不代表 G1 合格。

在獨立臨時工作樹從 origin/main 開始，pull --rebase 後只提交當日 JSON 與 Markdown，不推送主工作樹未發布提交。若遠端檔案與上次成功收據不符，保留衝突，禁止強推。紀錄及重試佇列位於 ~/Library/Application Support/WarrantScope/daily-upload/，查 upload.log、stderr.log 及 *.pending。下次執行重試未送達日期。主線本機副本下次正常快轉同步。原始行情僅留在本機。

磁碟首次取樣低於 20 GB 標 WARNING，低於 10 GB 標 CRITICAL（十進位），寫入日報及排程 log，門檻納入設定雜湊。
macOS 研究程序停止後可手動執行 `python3.11 -m daily_upload.compress_cache`，僅透明壓縮 intraday_edge_discovery_v1/v2 的 cache/*/*.bin。替換前後驗 SHA-256，清單留在本機 Application Support/WarrantScope，不輪替封存。
