#!/bin/bash
# Runs the native GnuCash gate against a local uninstalled GnuCash build.
# Usage: scripts/run-native-gate.sh /path/to/gnucash-build-dir [python-with-system-deps]
set -euo pipefail
BUILD="$(cd "${1:?build dir}" && pwd)"
PY="${2:-/usr/bin/python3}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/src"
mkdir -p "$ROOT/.runtime"
export AERA_RUN_NATIVE=1
export AERA_GNUCASH_PYTHON="$PY"
export AERA_GNUCASH_BUILD_DIR="$BUILD"
PYVER="$("$PY" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
export AERA_GNUCASH_MODULE_PATH="$BUILD/lib/python$PYVER/site-packages:$BUILD/lib/gnucash:$BUILD/common/test-core"
cd "$ROOT"
python3 -m pytest -q
