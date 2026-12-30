#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="$(cd .. && pwd)"
export OPENBLAS_NUM_THREADS=1
for phase in prepare signals replay analyse; do
  nice -n 15 python -B "$phase.py"
done
python -B -m unittest -v test_edge
