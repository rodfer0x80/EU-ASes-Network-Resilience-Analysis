#!/usr/bin/env bash
# Create (or update) the virtualenv in ./.venv and install the Python dependencies.
# The other scripts call this on their own when .venv is missing, so running it by hand is optional.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is needed")'
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
touch .venv/.requirements-installed
echo "== .venv ready ($(.venv/bin/python --version))"
