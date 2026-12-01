#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || fail 'Docker CLI is missing.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable. Start Docker Engine/Desktop, then retry.'
docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is missing.'
[[ -f .env ]] || { echo 'Project is not configured (.env missing); nothing to stop.'; exit 0; }
backend=cpu-source
[[ -f .backend ]] && read -r backend < .backend
profile=cpu
image_mode=source
case "$backend" in
  cuda|cuda-source) profile=cuda ;;
  cpu-prebuilt) image_mode=prebuilt ;;
  cuda-prebuilt) profile=cuda; image_mode=prebuilt ;;
esac
[[ "${1:-}" == --cuda ]] && profile=cuda
compose=(docker compose -f docker/docker-compose.yml)
[[ "$profile" == cuda ]] && compose+=( -f docker/docker-compose.cuda.yml )
if [[ "$image_mode" == prebuilt ]]; then
  if [[ "$profile" == cuda ]]; then compose+=( -f docker/docker-compose.prebuilt.cuda.yml ); else compose+=( -f docker/docker-compose.prebuilt.yml ); fi
fi
"${compose[@]}" down || fail 'Could not stop the Compose project. Check Docker output.'
rm -f .backend
echo 'llama.cpp stopped. Models and cache were preserved.'
