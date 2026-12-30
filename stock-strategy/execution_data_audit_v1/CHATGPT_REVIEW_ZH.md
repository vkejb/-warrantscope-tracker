# 獨立審查 A
先看 REPORT_ZH.md，對 results/volume.csv 的 early_shares > 0 比較 exchange_window_qty × 1000，應為 1186/1229。核對 native.csv 的 12/30 ticks_last，30/30 對上。檢查 depth.csv 在 after_close、price_ok、positive 同時為真時是否 1753/1753 等量，特別注意選擇偏差與上市量欄無明示單位。不能推及二至五檔。用 cases.csv 與 replay.csv 核對未知及部分量處理，原始延遲未校時。P0 NOT_READY。重跑見 README.md。
