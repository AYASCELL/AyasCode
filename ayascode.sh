#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if command -v python3 >/dev/null 2>&1; then
  exec python3 "$DIR/ayascode.py" "$@"
elif command -v python >/dev/null 2>&1; then
  exec python "$DIR/ayascode.py" "$@"
else
  echo "AyasCode requires Python 3.10 or newer."
  exit 1
fi
