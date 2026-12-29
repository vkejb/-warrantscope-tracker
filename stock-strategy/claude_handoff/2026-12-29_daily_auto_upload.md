# 交接：每日收集後自動上傳（2026-12-29，使用者要求）

先讀 repo 根目錄 `AGENTS.md`。不要探索整個 repo，只讀本檔與下方列出的檔案。

## 背景

- 修復交接 `stock-strategy/claude_handoff/2026-12-16_audit_review_fix.md`（commit `908d820`）自 2026-12-16 起無回傳 commit，G1 合格日維持 0/5。
- 使用者 2026-12-29 要求：每天收集完資料後自動上傳，不要再靠人工記得推。
- 本任務分兩段，順序不可交換：先完成 Tier 0 修復，再建每日自動上傳。自動上傳不能取代修復——原生量覆蓋率未修好之前，每天上傳的只會是「不合格」報告。

## 任務 1：Tier 0 修復（照舊，不擴大）

依 `2026-12-16_audit_review_fix.md` 只做三項：原生總買量／總賣量／累計量填入（覆蓋率 >99%）、Stage A 封存鏈＋啟動前缺 seal 告警、串流 watchdog（靜默偵測、自動重連、失敗告警、靜默事件入 session summary）；並登記 G5／R-031／R-032。完成後推上 `origin/main`，回報 commit 與驗收狀態。

## 任務 2：每日自動收集＋上傳

在使用者本機（macOS）建立排程，交易日盤後自動執行，不需人工啟動 Codex：

1. **排程**：用 launchd（`~/Library/LaunchAgents/`），平日 Asia/Taipei 約 14:00 觸發一次；若當日 audit 尚未產出，14:30、15:00 各重試一次，之後放棄並記錄失敗。休市日也要跑，產出 `NO_SESSION` 紀錄。
2. **收集內容**（只上傳摘要，不上傳原始逐筆／五檔）：
   - session audit summary：FULL_SESSION／PARTIAL_SESSION／FAILED／NO_SESSION、雙流狀態與靜默事件、板別與處置欄位覆蓋率、原生量三欄覆蓋率、零下單檢查結果。
   - 當日 seal 是否產生、seal 的前一交易日、seal 檔案 sha256。
   - G4 延遲樣本筆數與分位數（附 n；n 不足門檻寫 `NOT_ESTIMABLE`，不外推）。
   - 程式版本（git commit）、設定檔 hash、磁碟剩餘空間原始數值。
   - 失敗時也要上傳失敗報告：哪一步失敗、錯誤訊息摘要、最後成功步驟。沉默不回傳視為故障。
3. **上傳方式**：寫入 repo `stock-strategy/daily_reports/YYYY-MM-DD.md`（人類可讀）與同名 `.json`（機器可讀），commit 後 push `origin/main`。push 前先 `git pull --rebase`；衝突或 push 失敗要記錄在本機 log 並於下次執行重試，不得覆寫遠端。
4. **禁止事項**：不上傳原始逐筆／五檔資料（體積與授權問題，原始資料留在本機並另行備份）；不上傳任何帳號、密碼、API 金鑰、憑證或帳務資料；不下單、不連下單通道；不改正式 LONG 規則；EXP-201–207 維持凍結。
5. **冪等**：同一天重跑不得產生重複或互相矛盾的報告；已上傳當日報告時，重跑只在內容有變時更新並在 commit message 註明修訂。

## 驗收

- 手動觸發一次排程腳本，repo 出現當日 `daily_reports/` 報告（或失敗報告），內容含上述欄位。
- 回報：launchd plist 路徑、觸發時間、腳本路徑、首次手動觸發的 commit、已知限制（例如電腦休眠時 launchd 行為）。
- 之後每個交易日 Muse 在 18:00 整理時直接讀 `daily_reports/`，不再需要使用者轉貼或提醒。

## 安全邊界

不實際下單、不操作券商帳戶、不接觸或傳輸 API 金鑰／密碼、不購買付費資料。憑證只讀本機既有環境，不寫入任何產出或 log。
