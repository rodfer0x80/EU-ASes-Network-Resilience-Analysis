#!/usr/bin/env bash
# Raw CAIDA + RIPE files -> graph in data/processed/, then an independent re-count.
source "$(dirname "$0")/_env.sh"
"$PY" scripts/build_dataset.py "$@"
"$PY" scripts/check_dataset.py
