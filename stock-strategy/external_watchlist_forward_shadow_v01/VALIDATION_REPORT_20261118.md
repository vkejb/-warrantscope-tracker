# FORWARD SHADOW V0.1 啟動驗證

驗證模式為 `REPLAY_VALIDATION_NOT_FORWARD`，來源是既有封存
`20261118T005013.075437Z_7640abb2`。本次結果不列入20日前瞻樣本。

## 結果

- 人工名單格式：10檔、10個唯一代號、日期及來源接收時間均通過。
- 09:00–10:30逐筆及五檔完整：7/10。
- 未在11/18既有訂閱封存：2404漢唐（TWSE）、3491昇達科（TPEX）、
  3661世芯-KY（TWSE）。
- 三個checkpoint合計30筆判斷，9筆為`MISSING_DATA`；缺值未計輸贏。
- 09:15 Baseline可交易0筆；WAIT候選層級訊號7筆，有效成交0筆。
- Direction Observation共21個有方向的checkpoint觀察，不放行交易。
- 事欣科4916：09:05 `SHORT / NO_TRADE`（價差過寬）；09:10及09:15
  翻為`LONG / NO_TRADE`（價差過寬且停損距離過大）；WAIT後續為
  `SIGNAL_INVALIDATED`，沒有模擬成交。
- Stage A Top30與熱門成交Top30只封存成員及交集描述；因每日關帳路徑未做
  60檔逐檔共同時間窗稽核，明確標記不可公平比較，不輸出績效勝負。

## 凍結與安全

- Baseline V0.2 hash：`651cad5579c51b59691be54d4fa89c8ce0d2f311871f7de3825949ce8beb6044`
- WAIT_FOR_ENTRY V0.1 hash：`4624d7544279a9514b7843b277027d10a5e23a07a6bb26948ca05fe0ae1d06eb`
- 成本模型 hash：`8211184ad50b921bc9c943fa2ea5d90efbc7ef71ddd8858778369694c45cc6ae`
- 真實委託、真實成交、broker連線、新SPARK連線、訂閱變更、正式LONG修改：全部0。

## 測試

- FORWARD SHADOW：8/8通過。
- Baseline V0.2：11/11通過。
- WAIT_FOR_ENTRY V0.1：3/3通過。
- 工作簿公式錯誤掃描：0；五個工作表均完成PNG視覺檢查。

完整機器結果位於：
`runtime/20261118/20261119T091210+0800_c77c3866/`。
