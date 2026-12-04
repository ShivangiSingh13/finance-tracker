#!/usr/bin/env bash
# Starts the Money tracker app on Mac/Linux.  Usage: ./run_app.sh
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
python -m pip install -q -r requirements.txt
mkdir -p ~/.streamlit
[ -f ~/.streamlit/credentials.toml ] || printf '[general]\nemail = ""\n' > ~/.streamlit/credentials.toml
read -r -p "PostgreSQL port [5432]: " p
export PGPORT="${p:-5432}"
python -m streamlit run app.py
