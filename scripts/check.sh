#!/usr/bin/env bash
# Double-check without changing anything:
#   1. re-count the processed graph independently from the raw CAIDA + RIPE files,
#   2. check that every number quoted in report/report.tex matches results/results.json.
source "$(dirname "$0")/_env.sh"
echo "== 1. independent re-count of the dataset"
"$PY" scripts/check_dataset.py
echo
echo "== 2. numbers in the report against results/results.json"
"$PY" scripts/make_report.py --check
