#!/usr/bin/env bash
# Everything, from raw data to PDF.
source "$(dirname "$0")/_env.sh"
bash scripts/build.sh
bash scripts/analyse.sh "$@"
bash scripts/make_report.sh
