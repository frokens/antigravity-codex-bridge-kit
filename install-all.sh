#!/usr/bin/env sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

find_python() {
  if [ -n "${BRIDGE_PYTHON:-}" ]; then
    if command -v "$BRIDGE_PYTHON" >/dev/null 2>&1; then
      command -v "$BRIDGE_PYTHON"
      return 0
    fi
    echo "Error: BRIDGE_PYTHON='$BRIDGE_PYTHON' not found." >&2
    return 1
  fi

  for candidate in \
    python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /Library/Developer/CommandLineTools/usr/bin/python3 \
    /usr/bin/python3
  do
    if command -v "$candidate" >/dev/null 2>&1; then
      resolved=$(command -v "$candidate")
      if "$resolved" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        printf '%s\n' "$resolved"
        return 0
      fi
    fi
  done

  echo "Error: Python 3.9+ not found. Please install Python 3.9+ or set BRIDGE_PYTHON." >&2
  return 1
}

PYTHON_BIN=$(find_python)

if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Error: Python 3.9+ is required ($PYTHON_BIN)." >&2
  "$PYTHON_BIN" --version >&2 || true
  exit 1
fi

exec "$PYTHON_BIN" "$SCRIPT_DIR/install_bundle.py" "$@"
