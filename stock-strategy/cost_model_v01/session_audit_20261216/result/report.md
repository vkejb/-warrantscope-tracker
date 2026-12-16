# G1 合格日 0/5 · 2026-12-14 至 16

日期|recording 檔／summary|場次／錄製驗收|板別／處置 %|總買／總賣／累計 %|委託／成交／下單呼叫|拒收 %|逆序 %¹|全部 trace／ready n|本機 p50／90／99 ms|計日
---|---|---|---|---|---|---|---|---|---|---:
1214|有/有|FULL_SESSION/NOT_READY|100/100|0/0/0|0/0/0|0|0/0/0|0/0|NA/NA/NA|0
1215|無/無|FAILED/NA|NA/NA|NA/NA/NA|NA/NA/NA|NA|NA/NA/NA|NA/NA|NA/NA/NA|0
1216|有/無|PARTIAL_SESSION/NA|100/100|0/0/0|0/0/0|0|0/0/0|4/0|NA/NA/NA|0

- 12/14 FULL_SESSION，三項原生量覆蓋均為 0%，recording NOT_READY。板別齊全不證明單位。
- 12/15 08:50 Stage A 需 12/14，僅有 12/11。啟動失敗，缺封存及 summary。
- 12/16 12:24:01 BOTH_STREAMS_SILENT，未恢復，部分場僅作診斷，排除計日。
- ¹ callback 單調鐘／各流序號／observer 接收時間。拒收僅計 observer，無法量上游掉包。處置 UNKNOWN 不納入 G1。
- 有效本機延遲樣本 0，實際送單 NA。G1 未觸發，EXP-102 未改，EXP-201–207 凍結。
