# 證據來源

- 官方SDK文件的本機擷取：`short_side_study_v01/unit_eligibility_audit_v01/sdk_evidence.json`
  - `SubscribeStockTick`：COM Function ID `D20A280A`。
  - `SubscribeFiveTickA`：COM Function ID `D20A3C0A`。
- 實際collector呼叫：`yuanta_intraday_shadow_v01/collector_main.py`的
  `_vendor_subscription_lists`、`SubscribeStockTick`與`SubscribeFiveTickA`。
- 11/18不可覆寫封存：
  `yuanta_intraday_shadow_v01/runtime/runs/20261118T005013.075437Z_7640abb2/`，
  `run_manifest.json`記錄371檔、callback error 0及各行情artifact SHA-256。
- 外部10檔來源：
  `external_watchlist_forward_shadow_v01/runtime/20261118/20261119T103452+0800_c77c3866/watchlist_input.csv`。

單帳號3000、單連線跨功能2000、同功能單次200是本次使用者確認的官方限制；正式UAT仍須
從帳號端取得當下所有連線合計使用量，不能只用本collector的371檔推論帳號餘額。
