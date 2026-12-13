# Repository workflow

- Before starting work, inspect the working tree and synchronize `main` with `origin/main` using a safe fast-forward-only pull. Preserve any existing uncommitted user changes; never reset or overwrite them to synchronize.
- After completing and verifying requested changes, commit the task's changes and push `main` to `origin/main` automatically.
- Never use force push, including `--force` or `--force-with-lease`.
- If synchronization, authentication, commit, or push fails, stop and report the complete error instead of rewriting history or discarding changes.

# 省額度規則（2026-12-11，Muse 寫入）

## 工作範圍
- 延續量化研究或 Muse 任務時，讀取相關交接文件。
- 台股研究位於 stock-strategy/，網站和 MSTR/BTC 研究依任務需要存取。
- 從指定檔案開始，依實作、驗證與根因調查需要追蹤相關相依項目。
- 優先使用摘要、欄位查詢、抽樣或串流處理大型資料。

## 交付
- 交付可重現的摘要 JSON、逐筆 CSV、簡短報告及必要 manifest。
- 大型中間產物留在本機。
- 報告列出結論、關鍵數字及驗收狀態，優先使用表格。
- 測試涵蓋本次變更及可能受影響的既有行為。

## 分工
- Muse 負責研究、規格與審查，交接文件位於 stock-strategy/claude_handoff/。
- Codex 依規格完成實作、回測與驗證，發現規格矛盾或資料問題時提出證據並處理。

## 量化研究鐵律
- 不改正式 LONG paper、不啟用 SHORT 實盤、不連下單、不碰 API 金鑰/密碼、不以真實資金實驗。
- 已看過的封存日期是 discovery，不是樣本外；確認結論只能用未見新日期。
- 每個變體登記試驗總帳（下限 780，Bonferroni 約需 |t|≈4.0）；主要終點是扣成本每筆期望值，勝率只作描述。
- 主軌成本已證實：手續費 0.0855% 雙邊、證交稅 0.15%、小數捨去、最低手續費 NT$20 假設。壓力模型（牌告費率＋稅 0.3%）只作情境。
- 階段一 P0 仍 NOT_READY；EXP-201–207 維持凍結，待 P0 證據齊備（五檔單位、空方資格、延遲實測、成本遷移、前瞻樣本）。
- 已淘汰不要重測：籌碼增量、路徑品質、衍生品閘門、MACD/KD、擴大池、回檔進場、固定停利、28 筆交易出口搜尋、零售指標進場家族。
