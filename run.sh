#!/usr/bin/env bash
# Launch the compat3d web app.
#
#   ./run.sh                          # defaults: bundled zip, 127.0.0.1:5000
#   ./run.sh --port 8000              # extra flags are passed through to web_app.py
#   ZIP=/path/to/other.zip ./run.sh   # use a different 3DCoMPaT++ zip
set -euo pipefail

cd "$(dirname "$0")"

ZIP="${ZIP:-./3DCoMPaT_3D/3DCoMPaT_ZIP.zip}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5000}"

if [ ! -f "$ZIP" ]; then
  echo "error: dataset zip not found at '$ZIP' (set ZIP=... to override)" >&2
  exit 1
fi

if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY="$(command -v python3)"
fi

exec "$PY" web_app.py --zip "$ZIP" --host "$HOST" --port "$PORT" "$@"
