#!/usr/bin/env bash
# Remove everything the scripts generate. Raw data, as_names.csv and report/report.tex are kept.
#   scripts/clean.sh          results, figures, LaTeX build files and the PDF
#   scripts/clean.sh --all    also the processed graph and .venv (run scripts/all.sh afterwards)
set -euo pipefail
cd "$(dirname "$0")/.."
rm -f results/*.json results/*.csv results/*.md figures/*.png
rm -f report/report.{aux,log,out,fls,fdb_latexmk,synctex.gz,pdf}
rm -f data/processed/nodes_metrics.csv data/processed/graph_metrics.gexf.gz
if [ "${1:-}" = "--all" ]; then
  rm -f data/processed/nodes.csv data/processed/edges.csv data/processed/graph.graphml data/processed/build_stats.json
  rm -rf .venv
fi
echo "clean"
