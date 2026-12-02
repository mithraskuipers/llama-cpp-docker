#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")/.."

mcp_image='isokoliuk/mcp-searxng:2.11.0'
env_value() {
  local key="$1" fallback="$2" value
  value="$(sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" .env 2>/dev/null | tail -n 1)"
  value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
  printf '%s' "${value:-$fallback}"
}
save_env_value() {
  local key="$1" value="$2" tmp=".env.websearch-$$.tmp"
  awk -v key="$key" -v value="$value" 'BEGIN { pattern="^[[:space:]]*" key "[[:space:]]*="; written=0 } $0 ~ pattern { if (!written) { print key "=" value; written=1 } next } { print } END { if (!written) print key "=" value }' .env > "$tmp" && mv -- "$tmp" .env
}
service_port() { env_value SEARXNG_PORT 8888; }
service_running() { [[ "$(docker inspect --format='{{.State.Status}}' llama-cpp-searxng 2>/dev/null || true)" == running ]]; }
port_in_use() {
  local port="$1"
  if docker ps --filter "publish=$port" --format '{{.Names}}' 2>/dev/null | grep -qv '^llama-cpp-searxng$'; then return 0; fi
  if command -v ss >/dev/null 2>&1; then ss -H -ltn "sport = :$port" 2>/dev/null | grep -q . && return 0; fi
  return 1
}
ensure_service_config() {
  local port hex secret
  mkdir -p .data/searxng/config .data/searxng/data
  if [[ ! -f .data/searxng/config/settings.yml ]]; then
    hex="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
    cat > .data/searxng/config/settings.yml <<EOF
use_default_settings: true

server:
  secret_key: '$hex'

search:
  formats:
    - html
    - json
EOF
    chmod 600 .data/searxng/config/settings.yml
  fi
  port="$(service_port)"
  [[ "$port" =~ ^[0-9]+$ ]] || port=8888
  if ! service_running; then
    while port_in_use "$port"; do (( port < 65535 )) || { echo 'No free SearXNG port was found.' >&2; return 1; }; ((port+=1)); done
  fi
  [[ "$port" == "$(service_port)" ]] || save_env_value SEARXNG_PORT "$port"
}
compose() { docker compose --project-name llama-cpp-websearch --env-file .env -f docker/docker-compose.searxng.yml "$@"; }
start_service() {
  [[ -f .env ]] || cp .env.example .env
  ensure_service_config || return 1
  docker network inspect llama-cpp-docker-websearch >/dev/null 2>&1 || docker network create llama-cpp-docker-websearch >/dev/null || return 1
  echo 'Starting the private SearXNG container...'
  compose up -d || return 1
  local port attempt payload
  port="$(service_port)"
  for ((attempt=1; attempt<=45; attempt++)); do
    payload="$(curl -fsS --max-time 3 "http://127.0.0.1:$port/search?q=llama.cpp&format=json" 2>/dev/null || true)"
    if [[ "$payload" == *'"results"'* ]]; then
      printf '\nSearXNG is ready at http://localhost:%s\n' "$port"
      printf 'OpenCode MCP connects through a private Docker network.\n'
      return 0
    fi
    (( attempt % 5 == 0 )) && printf 'Waiting for SearXNG to become ready (%s seconds)...\n' "$((attempt * 2))"
    sleep 2
  done
  echo 'SearXNG did not return JSON search results within 90 seconds. Recent container logs:' >&2
  docker logs --tail 60 llama-cpp-searxng >&2 || true
  return 1
}
uninstall_service() {
  local answer
  read -r -p 'Remove the SearXNG container? Its config, data, and image will be kept. [y/N] ' answer
  [[ "${answer,,}" == y || "${answer,,}" == yes ]] || { echo 'Cancelled.'; return 0; }
  docker rm -f llama-cpp-searxng >/dev/null 2>&1 || true
  echo 'SearXNG container removed. Configuration and data remain under .data/searxng.'
}

[[ -f .env ]] || cp .env.example .env
if command -v docker >/dev/null 2>&1; then
  service_state="$(docker inspect --format='{{.State.Status}}' llama-cpp-searxng 2>/dev/null || echo not installed)"
else
  service_state='unavailable'
fi
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
open_code_status='not detected'
command -v opencode >/dev/null 2>&1 && open_code_status='available'
[[ -d "$config_root" && "$open_code_status" == not\ detected ]] && open_code_status='config found'
configured='not configured'
[[ -f "$config_root/.llama-cpp-docker-websearch.state" ]] && configured='configured'
if [[ "${1:-}" == --status-json ]]; then
  python3 - "$service_state" "$(service_port)" "$open_code_status" "$configured" "$(command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && echo Available || echo Unavailable)" <<'PY'
import json, sys
service, port, opencode, configured, docker = sys.argv[1:]
print(json.dumps({"Service": service, "Port": port, "Profiles": [{"Label": "This Linux profile", "Distro": "", "OpenCode": "CLI available" if opencode == "available" else opencode, "Docker": docker, "Configured": configured == "configured"}]}))
PY
  exit 0
fi
if [[ "${1:-}" == --action ]]; then
  action="${2:-}"
  case "$action" in
    configure) start_service && docker pull "$mcp_image" && bash docker/web-search-target.sh configure ;;
    undo) bash docker/web-search-target.sh undo ;;
    start) start_service ;;
    stop) compose stop searxng && printf 'SearXNG stopped. Settings and data are preserved.\n' ;;
    remove) docker rm -f llama-cpp-searxng >/dev/null 2>&1 || true; printf 'SearXNG container removed. Configuration and data remain under .data/searxng.\n' ;;
    *) printf 'Unknown web search action.\n' >&2; exit 2 ;;
  esac
  exit $?
fi
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  cyan=$'\033[36m'; green=$'\033[32m'; yellow=$'\033[33m'; gray=$'\033[90m'; reset=$'\033[0m'
else
  cyan=''; green=''; yellow=''; gray=''; reset=''
fi
case "$service_state" in
  running) service_label="${green}Running${reset}" ;;
  'not installed') service_label="${gray}Not installed${reset}" ;;
  exited) service_label="${gray}Stopped${reset}" ;;
  *) service_label="${yellow}Unavailable${reset}" ;;
esac
printf '\n%sWEB SEARCH%s\n' "$cyan" "$reset"
printf '%s------------------------------------------------------------%s\n' "$gray" "$reset"
printf 'OpenCode profile  %s\n' "$open_code_status"
printf 'Web search        %s%s%s\n' "$([[ "$configured" == configured ]] && printf '%s' "$green" || printf '%s' "$gray")" "$configured" "$reset"
printf 'SearXNG service   %b\n' "$service_label"
printf 'Search page       http://localhost:%s\n' "$(service_port)"
printf '\n%sOPENCODE%s\n' "$cyan" "$reset"
printf '  1. Configure or repair this profile\n'
printf '  2. Remove web search from this profile\n'
printf '\n%sSEARXNG SERVICE%s\n' "$cyan" "$reset"
printf '  3. Start or repair SearXNG\n'
printf '  4. Stop SearXNG\n'
printf '  5. Remove the container (keeps settings and data)\n'
printf '\n  Q. Back to the main menu\n\n'
while true; do
  read -r -p 'Select an option [1-5, Q]: ' choice || exit 0
  case "${choice,,}" in
    1) start_service && docker pull "$mcp_image" && bash docker/web-search-target.sh configure; break ;;
    2) bash docker/web-search-target.sh undo; break ;;
    3) start_service; break ;;
    4) compose stop searxng; printf 'SearXNG stopped. Settings and data are preserved.\n'; break ;;
    5) uninstall_service; break ;;
    q) echo 'Returning to the main menu.'; break ;;
    *) echo 'Enter a number from 1 to 5, or Q to go back.' ;;
  esac
done
