#!/usr/bin/env sh
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 "$ROOT/app/run.py" --stop "$@"
fi
printf '%s\n' 'Python 3.10 or later is required. Install Python 3 and try again.' >&2
exit 1
