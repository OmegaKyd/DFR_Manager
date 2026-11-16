#!/bin/sh
cd "$(dirname "$0")"
mkdir -p data
echo "---- $(date) start.sh ----" >> data/start.log
# Checks the Python packages, installs any that are missing, and logs to data/start.log.
if ! python3 check_requirements.py; then
  echo "DFR Manager cannot start until its Python packages are installed (see data/start.log)."
  echo "Install them with:  python3 -m pip install -r requirements.txt"
  exit 1
fi
python3 server.py "$@"
