# Repository workflow

- Before starting work, inspect the working tree and synchronize `main` with `origin/main` using a safe fast-forward-only pull. Preserve any existing uncommitted user changes; never reset or overwrite them to synchronize.
- After completing and verifying requested changes, commit the task's changes and push `main` to `origin/main` automatically.
- Never use force push, including `--force` or `--force-with-lease`.
- If synchronization, authentication, commit, or push fails, stop and report the complete error instead of rewriting history or discarding changes.

# 省額度規則（2026-12-11，Muse 寫入）

## 開工先讀這裡，不要探索整個 repo
- 現行狀態與交接：`stock-strategy/claude_handoff/` 最新一份。
- 量化研究在 `stock-strategy/`（61+ 模組）；根目錄是 WarrantScope 網站，`research/` 是 MSTR/BTC 研究，除非任務明說，否則不要讀。
- 不要讀大型產物：各模組 `discovery/results.json`、封存 CSV、舊報告全文。需要數字時讀 summary/report 的結論段，或用 grep 找特定欄位，不要整檔載入。
- 任務指令會給明確檔案路徑；只讀指令列出的檔案與直接相依的程式，不要自行擴大閱讀範圍。

## 產出瘦身
- 不要把數萬行 results.json 寫進 repo；交付摘要 JSON、逐筆 CSV、簡短 report MD 即可，大型中間產物留本機。
- 交付報告只寫結論、關鍵數字、驗收狀態，不寫長篇敘述；表格優於段落。
- 測試只跑與本次修改相關的，不要每次全 repo 重跑。

## 分工
- Muse 負責研究、規格、數據再分析、交付審查，成果寫入 `stock-strategy/claude_handoff/`。
- Codex 負責程式開發、回測執行、測試。收到 Muse 規格後直接實作，不要重新研究同一問題。

## 量化研究鐵律
- 不改正式 LONG paper、不啟用 SHORT 實盤、不連下單、不碰 API 金鑰/密碼、不以真實資金實驗。
- 已看過的封存日期是 discovery，不是樣本外；確認結論只能用未見新日期。
- 每個變體登記試驗總帳（下限 780，Bonferroni 約需 |t|≈4.0）；主要終點是扣成本每筆期望值，勝率只作描述。
- 主軌成本已證實：手續費 0.0855% 雙邊、證交稅 0.15%、小數捨去、最低手續費 NT$20 假設。壓力模型（牌告費率＋稅 0.3%）只作情境。
- 階段一 P0 仍 NOT_READY；EXP-201–207 維持凍結，待 P0 證據齊備（五檔單位、空方資格、延遲實測、成本遷移、前瞻樣本）。
- 已淘汰不要重測：籌碼增量、路徑品質、衍生品閘門、MACD/KD、擴大池、回檔進場、固定停利、28 筆交易出口搜尋、零售指標進場家族。
