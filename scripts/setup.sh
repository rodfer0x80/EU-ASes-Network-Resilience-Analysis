#!/usr/bin/env bash
# Create a virtualenv in .venv and install the Python dependencies.
source "$(dirname "$0")/_env.sh"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
echo "Done. The other scripts will use .venv automatically."
