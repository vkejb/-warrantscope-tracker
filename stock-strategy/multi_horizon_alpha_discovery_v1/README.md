# Multi-Horizon Alpha Discovery V1
[報告](REPORT_ZH.md) · [規格](SPEC.md) · [審查摘要](CHATGPT_REVIEW_ZH.md)

從 stock-strategy 執行。沿用 [A 的 Python 環境與共用唯讀解析器](../execution_data_audit_v1/README.md)，不依賴 A 的回測輸出。另需本機 Stage A 與 expanded_shadow_universe_v01 的歷史 seals、公司檔及現有 entry_state。研究以 20261230 截止。

```sh
export PYTHONPATH="$PWD" OPENBLAS_NUM_THREADS=1
python multi_horizon_alpha_discovery_v1/study.py
python multi_horizon_alpha_discovery_v1/marks.py
python multi_horizon_alpha_discovery_v1/analysis.py
python multi_horizon_alpha_discovery_v1/secondary.py
python multi_horizon_alpha_discovery_v1/review.py
python multi_horizon_alpha_discovery_v1/test_research.py -v
python execution_data_audit_v1/package_results.py multi_horizon_alpha_discovery_v1
```

results 下 events 為逐事件的成交條件模型，marks 為保留漲跌停的價格診斷，secondary 為未納入主分析的其他場次。三份完整 CSV 留本機，Git 的 csv.gz 省略單點價量與毫秒，保留分組、狀態和損益。summary、daily、ic 對應成交條件，mark_ 前綴對應純價格診斷。clock 請按字串讀取。end_index 為本機交易日曆從 0 起算的索引。空白表示未觀測或無法估計。逐日平均含有效股票，win、payoff 按逐筆，dd 為負值。covered、獲利與可實現性須分開解讀。cash_daily 的 locked 只列到期後仍未知的成本，occupied 另含未到期及等交割的資金。
