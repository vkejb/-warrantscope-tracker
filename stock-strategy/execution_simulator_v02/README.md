# EXP-102 正式 LONG 成交配對研究

在 stock-strategy 執行。僅讀本機封存；新模型使用 cost_model_v01/freeze.json 指定的壓力軌。

    python3 -m execution_simulator_v02.run NEW_DIRECTORY
    python3 -m execution_simulator_v02.daily REGISTRATION.json NEW_SUMMARY.json DAY1.json DAY2.json
    python3 -m unittest execution_simulator_v02.test_simulator

cohort.json 固定至 2026-12-10 的 paper trade 檔。只取封存 PRODUCTION_ANTI_CHASE LONG 且有舊代理成交列的訊號。核對來源 manifest hash、Top30 名單、零委託與行情 hash；未進紙上成交檔的訊號不在本次分母。兩組沿用相同訊號、限價與數量；舊組按原進場價格全成交，以同一版正式出場引擎重新估算。archived_old_net 是歷史引擎及舊費率的原始值。若原出場政策已演進，這兩個欄位可能不同。

每情境輸出 {0%,50%,100%} 顯示佇列 × {0,250,1000} ms × {5,15,30} 秒。各另列原始量 ×1 及 ×1000 股。依到達時可見且在三秒內的五檔逐檔撮合限價內數量，再以同價反向主動成交消耗前方量。相同到達時點的逐筆不重複使用，逾時邊界不算。每檔可成交股數及逐筆排隊消耗後的可成交量，向下取整張；不足一張不跨價合併成單。以整筆進場成交或撤餘時的已成交部位進入正式出場引擎；部分成交等待期間的即時風險處理仍有模型誤差。零股餘量路由未證實，損益列 NA。自身市場衝擊未建模。佇列補撤、成交與五檔先後順序、快照間的流動性均無委託級重建證據。

對每筆新成交用現行 HARD_3500_PLUS_MFE_V1_NO_LOSS_RECOVERY 評估，含反轉 checkpoint 與 13:20 hard exit。出場限價套相同成交規則；剩餘部位到 13:23 以市價 IOC 撮合可見買方。無買方或無新鮮行情且欠官方當日跌停價時，實現損益與最不利價格下界保留 NA。撤單後至 IOC 之間的真實改價／重送差距尚未校準。

results.json 包含每筆配對、漏斗、每股數情境滑價、無條件／有成交期望值、未成交反事實。完整無成交的現金為零；已成交未確認平倉的獲利保留 NA。反事實用舊組同一訊號的扣費報酬，依交易日比較未成交與成交樣本；各組至少兩日才輸出雙側置換檢定與分層 bootstrap 95% CI。公開的 27 組均為 discovery。若任一組欠樣本，檢定為 NA。

每日配對輸入見 paired_ledger.schema.json。先登記 spec，固定一種已驗證單位與成本，再由上游以同一訊號 ID 配對。daily 工具檢查完整 session 的每個訊號都有 27 筆情境、不重複且規格身分一致。滿 20 個完整 session 才產生校準統計供審閱；尚未產生前瞻校準或實盤對照。

每日資料檔旁須有 YYYY-MM-DD.seal.json。上游 seal 綁定 session、coverage、spec_sha256、零委託計數、expected_signal_ids 及 pairs_sha256（evidence.encode(rows) 的 SHA-256）。日檔以 source_sha256 鎖定該 seal。請把已稽核的來源 seal 收據依 EXP-101 版控。
