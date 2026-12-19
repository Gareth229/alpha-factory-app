#!/usr/bin/env bash
# macOS / Linux launcher
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
[ -x .venv/bin/python ] || "$PY" -m venv .venv
if [ ! -f .venv/installed.ok ] || ! .venv/bin/python -c "import streamlit, requests, pandas, keyring" 2>/dev/null; then
  echo "Installing the app's packages (first run takes 1-3 minutes)..."
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt && touch .venv/installed.ok
fi
exec .venv/bin/python -m streamlit run app.py
