#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="$PWD/..:$PWD/../intraday_edge_discovery_v1"
export OPENBLAS_NUM_THREADS=1
shasum -a 256 -c SPEC.sha256
for stage in ingest events match score stats checks; do
  nice -n 15 python -B "$stage.py"
done
python -B -m unittest -v test_v2 > tests.txt 2>&1
cat tests.txt
python -B manifest.py
