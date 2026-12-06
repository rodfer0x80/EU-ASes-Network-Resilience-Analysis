#!/usr/bin/env bash
# Remove everything the scripts generate (raw data and as_names.csv are kept).
#   scripts/clean.sh          results, figures and LaTeX build files (report/report.tex is kept)
#   scripts/clean.sh --all    also the processed graph (re-run scripts/build.sh afterwards)
source "$(dirname "$0")/_env.sh"
rm -f results/*.json results/*.csv figures/*.png
(cd report && latexmk -C report.tex >/dev/null 2>&1 || true)
rm -f report/report.pdf
rm -f data/processed/nodes_metrics.csv data/processed/graph_metrics.gexf.gz
if [ "${1:-}" = "--all" ]; then
  rm -f data/processed/nodes.csv data/processed/edges.csv data/processed/graph.graphml data/processed/build_stats.json
fi
echo "clean"
