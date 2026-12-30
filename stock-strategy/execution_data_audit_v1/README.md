# Execution Data Audit V1
[報告](REPORT_ZH.md) · [審查摘要](CHATGPT_REVIEW_ZH.md)

在 stock-strategy 使用 Python 3.10、numpy 2.2.6、pandas 2.3.3、orjson 3.13.0、clang++ 與 zlib。需要原機 yuanta_intraday_shadow_v01/runtime/runs、shadow_daily_runner/runtime 及既有 V2 results 與 raw.cpp。只讀 V2 快取，缺檔由壓縮行情解析。Git 不含原始行情。

```sh
export PYTHONPATH="$PWD" OPENBLAS_NUM_THREADS=1
python execution_data_audit_v1/audit.py
python execution_data_audit_v1/depth.py
python execution_data_audit_v1/test_audit.py -v
python execution_data_audit_v1/package_results.py execution_data_audit_v1
```
