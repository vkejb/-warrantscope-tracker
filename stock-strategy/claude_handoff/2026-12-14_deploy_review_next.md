# Muse 審查部署與下一步（2026-12-14）

審查對象：commit 308eeff（scheduled shadow quote metadata、local G4 timing、sealed session audit）。

## 審查結論：接受部署

- 錄製欄位齊備：board、disposition（公告快照附 URL/hash/區間，UNKNOWN 不補造）、total_buy/sell_volume、cumulative_volume，缺值 null，正確。
- 延遲埋點誠實：只到本機模擬邊界，校時偏移/API/ACK/成交未實測，250 ms 樂觀風險保留，未冒充端到端。
- 每日 audit 嚴格：FULL_SESSION、封存核對、零委託/成交/下單呼叫、summary 不覆寫、缺檔 NOT_READY、不自動觸發 G1 或改 EXP-102，正確。

## 計日規則（凍結，驗收依此判定）

1. G1 合格日與 G4 延遲樣本分開計：合格日 = recording PASS + FULL_SESSION + 零券商呼叫；延遲另以 manual_review_ready trace 數 n 計，n=0 明寫 NA，該日仍可計 G1 合格日。
2. recording setup 失敗退回舊 shadow 的日子不計合格日；報告須明寫 recording 是否存在，缺 summary 記 0 並寫原因。
3. board 全 REGULAR 只證明標籤存在，不等於單位證實；G1 重跑仍須雙證據、99% 不降。
4. disposition UNKNOWN 的股票日排除於 G1 分母，不得當 NO。
5. 掉包率只量 observer 拒收，引用附限制；逆序率三口徑分報。

## 下一步任務（只做這一件，盤後驗收）

今日（2026-12-14）session 封存後，產出首場驗收報告，只寫結論與數字：
recording 是否存在、欄位覆蓋率、零呼叫核對、掉包/逆序率、trace n 與本機延遲分位數（n=0 寫 NA）、G1 合格日計數（1/5 或 0/5 + 原因）。
不觸發 G1、不改 EXP-102、EXP-201–207 凍結、正式 LONG 不改、不連下單。
之後每日同格式累計至 5 個合格交易日再重跑 G1；延遲分布累積至可估 p90 後更新 EXP-102 情境。
若需使用者手動步驟（如確認 shadow 今日持續運行至收盤），明列清單。
