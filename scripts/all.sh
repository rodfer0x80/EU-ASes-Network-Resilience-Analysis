#!/usr/bin/env bash
# Everything, from the raw data to the PDF: build the graph, analyse it, refresh and compile the report.
source "$(dirname "$0")/_env.sh"
bash scripts/build.sh
bash scripts/analyse.sh "$@"
bash scripts/make_report.sh
