#!/usr/bin/env bash
# Run the whole analysis: results/, figures/, node metrics for Gephi (~7 min).
# Pass --quick for a faster test run with fewer repetitions.
source "$(dirname "$0")/_env.sh"
"$PY" scripts/analysis.py "$@"
