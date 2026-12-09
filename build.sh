#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build
mkdir build
cp -r reporting build/
"${PYTHON:-python3}" -m pip install --quiet --no-compile --target build XlsxWriter
rm -rf build/bin
find build -name __pycache__ -prune -exec rm -rf {} +
