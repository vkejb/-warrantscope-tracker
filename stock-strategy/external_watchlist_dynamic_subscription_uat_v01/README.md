# 外部10檔盤前動態補訂閱 Offline UAT V0.1

這是獨立、安全、預設fail-closed的研究模組。本版不含SPARK登入實作，不會直接呼叫
正式collector，也不含下單、部署、重啟或LaunchAgent操作。

## 容量定義

正式collector對每個股票同時使用：

- `SubscribeStockTick`，FunctionID `D20A280A`，逐筆。
- `SubscribeFiveTickA`，FunctionID `D20A3C0A`，五檔。

所以每新增1檔等於2個跨功能訂閱單位。規劃器同時檢查單帳號3000、單連線跨功能
2000、同功能單次200；不能用「股票檔數」直接與上限比較。

## READY條件

每個增量股票的兩個FunctionID都必須同時具備：成功回應、第一筆有效行情到達、該事件
已寫入獨立封存並得到durable confirmation。任一缺少即`NOT_READY`，並只解除本次增量
清單，不重啟collector、不動既有正式LONG訂閱。

`cli.py`只產生離線計畫；`run_uat.py`只使用mock port。未來正式接軌必須由collector持有的
既有session注入受限控制port，禁止這個套件自行登入。

## 離線UAT

```bash
cd stock-strategy
PYTHONPATH=. python3 -m external_watchlist_dynamic_subscription_uat_v01.run_uat \
  --repo-root .. \
  --watchlist external_watchlist_forward_shadow_v01/runtime/20261118/20261119T103452+0800_c77c3866/watchlist_input.csv \
  --collector-run-dir yuanta_intraday_shadow_v01/runtime/runs/20261118T005013.075437Z_7640abb2 \
  --output-root external_watchlist_dynamic_subscription_uat_v01/uat_results
```

離線通過不等於正式核准。正式階梯UAT仍需使用者另行批准、確認帳號所有連線的總用量，
並在既有同一連線依3→5→8檔檢查回應、行情、封存、p95/p99、缺口與回滾。
