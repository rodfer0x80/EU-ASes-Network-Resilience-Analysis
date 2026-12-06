#!/usr/bin/env bash
# results/results.json + scripts/report_template.tex -> report/report.tex -> report/report.pdf
source "$(dirname "$0")/_env.sh"
"$PY" scripts/make_report.py
cd report
latexmk -pdf -interaction=nonstopmode -halt-on-error report.tex >/dev/null || {
  echo "LaTeX failed; see report/report.log"; exit 1; }
echo "report/report.pdf"
