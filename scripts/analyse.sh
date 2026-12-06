#!/usr/bin/env bash
# Run the whole analysis: results/results.json, figures/, node metrics for Gephi (~7-10 min).
# Deterministic (fixed seeds): a re-run gives exactly the same numbers.
# Pass --quick for a fast smoke test with fewer repetitions (its numbers will not match the report).
source "$(dirname "$0")/_env.sh"
"$PY" scripts/analysis.py "$@"
