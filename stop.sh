#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || fail 'Docker CLI is missing.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable. Start Docker Engine/Desktop, then retry.'
docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is missing.'
state="$(docker inspect --format='{{.State.Status}}' llama-cpp 2>/dev/null || true)"
if [[ -z "$state" ]]; then echo 'llama.cpp is not installed; nothing to stop.'; exit 0; fi
if [[ "$state" != running ]]; then echo 'llama.cpp is already stopped. Its container and image are preserved.'; exit 0; fi
docker stop llama-cpp || fail 'Could not stop llama.cpp. Check Docker output.'
echo 'llama.cpp stopped. Run ./start.sh and choose 1 to start it again. Downloaded and local models were preserved.'
