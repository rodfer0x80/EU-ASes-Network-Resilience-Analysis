# Sourced by the other scripts. Moves to the project root and makes sure the
# virtualenv in ./.venv exists and is up to date with requirements.txt.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
STAMP="$ROOT/.venv/.requirements-installed"
if [ ! -x "$PY" ] || [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]; then
  echo "== setting up .venv (first run, or requirements.txt changed)"
  bash "$ROOT/scripts/setup.sh"
fi
