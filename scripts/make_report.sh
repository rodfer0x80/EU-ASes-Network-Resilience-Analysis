#!/usr/bin/env bash
# Refresh the table rows in report/report.tex from results/results.json, check every number
# quoted in the text (list in results/report_numbers.md), then compile report/report.pdf with
# pdflatex, twice so the references resolve. The text of report.tex is never changed.
source "$(dirname "$0")/_env.sh"
status=0
"$PY" scripts/make_report.py || status=$?
if ! command -v pdflatex >/dev/null 2>&1; then
  echo "pdflatex not found. Install TeX Live (it includes the IEEEtran class) or compile report/report.tex elsewhere."
  exit "$status"
fi
cd report
for pass in 1 2; do
  pdflatex -interaction=nonstopmode -halt-on-error report.tex >/dev/null \
    || { echo "LaTeX failed on pass $pass, see report/report.log"; exit 1; }
done
echo "== report/report.pdf ($(grep -c 'Warning' report.log || true) LaTeX warnings, see report/report.log)"
exit "$status"
