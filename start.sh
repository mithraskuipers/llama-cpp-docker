#!/usr/bin/env sh
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT" || exit 1
if command -v python3 >/dev/null 2>&1; then
    # app/run.py owns the shared update check used by both platform launchers.
    python3 "$ROOT/app/run.py" "$@"
    result=$?
    if [ "$result" -ne 0 ] && [ -t 0 ]; then
        printf '\nThe llama.cpp manager exited with status %s.\n' "$result" >&2
        printf 'Copy the error details above before closing this terminal.\nPress Enter to close this launcher. ' >&2
        IFS= read -r _
    fi
    exit "$result"
fi
printf '%s\n' 'Python 3.10 or later is required. Install Python 3 and try again.' >&2
exit 1
