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
service_state="$(docker inspect --format='{{.State.Status}}' llama-cpp-searxng 2>/dev/null || echo not installed)"
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
open_code_status='not detected'
command -v opencode >/dev/null 2>&1 && open_code_status='available'
[[ -d "$config_root" && "$open_code_status" == not\ detected ]] && open_code_status='config found'
printf '\nWEB SEARCH MANAGER\n'
printf 'OpenCode in this profile: %s\nSearXNG service: %s\nSearch page: http://localhost:%s\n' "$open_code_status" "$service_state" "$(service_port)"
printf '\n  1. Configure or update web search in this OpenCode profile\n'
printf '  2. Undo web search setup in this OpenCode profile\n'
printf '  3. Start or repair the SearXNG service\n'
printf '  4. Stop the SearXNG service\n'
printf '  5. Remove the SearXNG container (keeps settings and data)\n\n'
while true; do
  read -r -p 'Choose [1-5], or Q to return: ' choice || exit 0
  case "${choice,,}" in
    1) start_service && docker pull "$mcp_image" && bash docker/web-search-target.sh configure; break ;;
    2) bash docker/web-search-target.sh undo; break ;;
    3) start_service; break ;;
    4) compose stop searxng; break ;;
    5) uninstall_service; break ;;
    q) echo 'Returning to the main menu.'; break ;;
    *) echo 'Choose 1 to 5, or Q.' ;;
  esac
done
