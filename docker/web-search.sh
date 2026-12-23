#!/usr/bin/env bash
set -Eeuo pipefail
script_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$script_dir/.."

mcp_image='isokoliuk/mcp-searxng:2.14.0'
mcp_server='llama-cpp-web-search'
env_value() {
  local key="$1" fallback="$2" value
  value="$(sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" .env 2>/dev/null | tail -n 1)"
  value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
  printf '%s' "${value:-$fallback}"
}
save_env_value() {
  local key="$1" value="$2" tmp=".env.websearch-$$.tmp"
  awk -v key="$key" -v value="$value" 'BEGIN { pattern="^[[:space:]]*" key "[[:space:]]*="; written=0 } $0 ~ pattern { if (!written) { print key "=" value; written=1 } next } { print } END { if (!written) print key "=" value }' .env > "$tmp" && mv "$tmp" .env
}
service_running() { [[ "$(docker inspect --format='{{.State.Status}}' llama-cpp-searxng 2>/dev/null || true)" == running ]]; }
service_port() {
  local actual
  if service_running; then
    actual="$(docker inspect --format='{{(index (index .NetworkSettings.Ports "8080/tcp") 0).HostPort}}' llama-cpp-searxng 2>/dev/null || true)"
    [[ "$actual" =~ ^[0-9]+$ ]] && { printf '%s' "$actual"; return; }
  fi
  env_value SEARXNG_PORT 8888
}
port_in_use() {
  local port="$1"
  [[ "$port" == "$(env_value LLAMA_PORT 8080)" ]] && return 0
  if docker ps --filter "publish=$port" --format '{{.Names}}' 2>/dev/null | grep -qv '^llama-cpp-searxng$'; then return 0; fi
  if command -v ss >/dev/null 2>&1; then
    ss -H -ltn "sport = :$port" 2>/dev/null | grep -q . && return 0
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import socket,sys; s=socket.socket(); s.bind(("0.0.0.0",int(sys.argv[1]))); s.close()' "$port" >/dev/null 2>&1 || return 0
  fi
  return 1
}
json_has_results() {
  python3 -c 'import json,sys; value=json.load(sys.stdin).get("results"); sys.exit(0 if isinstance(value,list) and value else 1)' <<< "$1" >/dev/null 2>&1
}
select_available_port() {
  local port="$1" checked=0
  [[ "$port" =~ ^[0-9]+$ ]] || port=8888
  while (( checked < 65535 )); do
    port=$(( (port - 1) % 65535 + 1 ))
    if ! port_in_use "$port"; then printf '%s' "$port"; return 0; fi
    ((checked+=1)); ((port+=1))
  done
  echo 'No free SearXNG port was found in the TCP port range.' >&2
  return 1
}
ensure_service_config() {
  local port requested_port hex secret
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
  port="$(env_value SEARXNG_PORT 8888)"
  if [[ "$port" =~ ^[0-9]+$ ]]; then
    port=$((10#$port))
    (( port >= 1 && port <= 65535 )) || port=8888
  else
    port=8888
  fi
  requested_port="$port"
  if service_running; then
    port="$(service_port)"
  else
    port="$(select_available_port "$port")" || return 1
  fi
  if ! grep -Eq '^[[:space:]]*SEARXNG_PORT[[:space:]]*=' .env || [[ "$port" != "$(env_value SEARXNG_PORT 8888)" ]]; then
    save_env_value SEARXNG_PORT "$port"
  fi
  [[ "$port" == "$requested_port" ]] || printf 'Port %s is unavailable. SearXNG will use port %s; the selection is saved in .env.\n' "$requested_port" "$port"
}
compose() { docker compose --project-name llama-cpp-websearch --env-file .env -f docker/docker-compose.searxng.yml "$@"; }
start_service() {
  [[ -f .env ]] || cp .env.example .env
  command -v docker >/dev/null 2>&1 || { echo 'Docker CLI is required to start SearXNG.' >&2; return 1; }
  command -v curl >/dev/null 2>&1 || { echo 'curl is required to verify SearXNG search readiness.' >&2; return 1; }
  command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to verify SearXNG search results.' >&2; return 1; }
  ensure_service_config || return 1
  docker network inspect llama-cpp-docker-websearch >/dev/null 2>&1 || docker network create llama-cpp-docker-websearch >/dev/null || return 1
  echo 'Starting the private SearXNG container...'
  local output status attempt port payload
  port="$(env_value SEARXNG_PORT 8888)"
  for ((attempt=0; attempt<65535; attempt++)); do
    if output="$(compose up -d 2>&1)"; then
      [[ -z "$output" ]] || printf '%s\n' "$output"
      break
    else
      status=$?
      [[ -z "$output" ]] || printf '%s\n' "$output" >&2
      if [[ "$output" =~ [Pp]ort.*(already\ allocated|in\ use)|address\ already\ in\ use|failed\ to\ bind|[Pp]orts\ are\ not\ available|cannot\ assign\ requested\ address ]]; then
        port="$((port + 1))"
        (( port <= 65535 )) || port=1
        port="$(select_available_port "$port")" || return 1
        save_env_value SEARXNG_PORT "$port"
        echo "SearXNG port was claimed during startup. Trying and saving port $port instead."
        continue
      fi
      return "$status"
    fi
  done
  (( attempt < 65535 )) || { echo 'Could not find an available SearXNG port.' >&2; return 1; }
  port="$(service_port)"
  for ((attempt=1; attempt<=45; attempt++)); do
    payload="$(curl -fsS --max-time 3 "http://127.0.0.1:$port/search?q=llama.cpp&format=json" 2>/dev/null || true)"
    if json_has_results "$payload"; then
      printf '\nSearXNG is ready at http://localhost:%s\n' "$port"
      printf 'OpenCode MCP connects through a private Docker network.\n'
      return 0
    fi
    (( attempt % 5 == 0 )) && printf 'Waiting for SearXNG to become ready (%s seconds)...\n' "$((attempt * 2))"
    sleep 2
  done
  echo 'SearXNG did not return any JSON search results within 90 seconds. Recent container logs:' >&2
  echo 'If JSON format is disabled, update .data/searxng/config/settings.yml so search.formats includes json, then restart SearXNG.' >&2
  docker logs --tail 60 llama-cpp-searxng >&2 || true
  return 1
}
uninstall_service() {
  local answer
  read -r -p 'Remove the SearXNG container? Its config, data, and image will be kept. [y/N] ' answer
  answer="$(printf '%s' "$answer" | tr '[:upper:]' '[:lower:]')"
  [[ "$answer" == y || "$answer" == yes ]] || { echo 'Cancelled.'; return 0; }
  docker rm -f llama-cpp-searxng >/dev/null 2>&1 || true
  echo 'SearXNG container removed. Configuration and data remain under .data/searxng.'
}
wait_for_service() {
  local port attempt payload
  command -v curl >/dev/null 2>&1 || { echo 'curl is required to verify SearXNG search readiness.' >&2; return 1; }
  command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to verify SearXNG search results.' >&2; return 1; }
  port="$(service_port)"
  for ((attempt=1; attempt<=45; attempt++)); do
    payload="$(curl -fsS --max-time 3 "http://127.0.0.1:$port/search?q=llama.cpp&format=json" 2>/dev/null || true)"
    if json_has_results "$payload"; then
      printf '\nSearXNG is ready at http://localhost:%s\n' "$port"
      return 0
    fi
    (( attempt % 5 == 0 )) && printf 'Waiting for SearXNG to become ready (%s seconds)...\n' "$((attempt * 2))"
    sleep 2
  done
  echo 'SearXNG did not return any JSON search results within 90 seconds. Recent container logs:' >&2
  echo 'If JSON format is disabled, update .data/searxng/config/settings.yml so search.formats includes json, then restart SearXNG.' >&2
  docker logs --tail 60 llama-cpp-searxng >&2 || true
  return 1
}
restart_service() {
  compose restart searxng || return $?
  wait_for_service
}
connect_search() {
  if ! docker info >/dev/null 2>&1; then
    echo 'Docker is unavailable on this computer. Start Docker Desktop or the Docker service, then verify with docker info before setup.' >&2
    return 1
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    echo 'Python 3 is required to safely update OpenCode JSONC config. Install Python 3, then retry.' >&2
    return 1
  fi
  if ! service_running; then
    echo 'SearXNG is not running. Step 1: install and start SearXNG. Then return here for Step 2: connect the OpenCode profile.' >&2
    return 1
  fi
  wait_for_service || { echo 'SearXNG is running but its JSON search API is not ready. Check the SearXNG service before connecting OpenCode.' >&2; return 1; }
  if [[ ! -f "$config_root/.llama-cpp-docker-websearch.state" ]]; then
    local check_status
    if python3 docker/set-opencode-mcp-protocol.py --check "$config_root" "$mcp_server"; then :
    else
      check_status=$?
      if (( check_status == 3 )); then
        echo "An MCP server named $mcp_server already exists outside this manager. Rename or remove that entry before setup; its config was left untouched." >&2
        return 1
      fi
      echo 'OpenCode config could not be inspected safely; no images or containers were changed.' >&2
      return 1
    fi
  fi
  echo "Downloading the OpenCode search connector image ($mcp_image)..."
  docker pull "$mcp_image" || { echo 'Docker could not download the OpenCode search connector image.' >&2; return 1; }
  local patcher_b64
  patcher_b64="$(base64 < docker/set-opencode-mcp-protocol.py | tr -d '\r\n')"
  bash docker/web-search-target.sh configure "$patcher_b64"
}
configure_search() {
  start_service || return $?
  connect_search
}

case "${1:-}:${2:-}" in
  --status-json:*|--action:undo|--action:connect|--action:default-on|--action:default-off) ;;
  *) [[ -f .env ]] || cp .env.example .env ;;
esac
if command -v docker >/dev/null 2>&1; then
  service_state="$(docker inspect --format='{{.State.Status}}' llama-cpp-searxng 2>/dev/null || echo not installed)"
else
  service_state='unavailable'
fi
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
open_code_status='not detected'
if command -v opencode >/dev/null 2>&1; then
  open_code_status='available'
  cli_config="$(opencode debug paths config 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
  if [[ -z "$cli_config" ]]; then cli_config="$(opencode path config 2>/dev/null | tail -n 1 | tr -d '\r' || true)"; fi
  case "$cli_config" in
    /*) if [[ -d "$cli_config" ]]; then config_root="$cli_config"; elif [[ -f "$cli_config" ]]; then config_root="$(dirname -- "$cli_config")"; fi ;;
  esac
elif [[ -d "$config_root" ]]; then
  open_code_status='desktop profile found'
elif [[ "$(uname -s 2>/dev/null || true)" == Darwin && ( -d /Applications/OpenCode.app || -d "$HOME/Applications/OpenCode.app" ) ]]; then
  open_code_status='desktop profile found'
fi
configured='not configured'
[[ -f "$config_root/.llama-cpp-docker-websearch.state" ]] && configured='configured'
mcp_conflict='false'
if [[ "$configured" != configured ]] && command -v python3 >/dev/null 2>&1; then
  python3 docker/set-opencode-mcp-protocol.py --check "$config_root" "$mcp_server" >/dev/null 2>&1 || { check_status=$?; [[ "$check_status" == 3 ]] && mcp_conflict='true'; }
fi
if [[ "${1:-}" == --status-json ]]; then
  default_search="$(python3 docker/set-opencode-mcp-protocol.py --search-instructions-status "$config_root" 2>/dev/null || echo disabled)"
  python3 - "$service_state" "$(service_port)" "$open_code_status" "$configured" "$(command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && echo Available || echo Unavailable)" "$(command -v python3 >/dev/null 2>&1 && echo Available || echo Unavailable)" "$mcp_conflict" "$config_root" "$default_search" <<'PY'
import json, sys
service, port, opencode, configured, docker, python, conflict, config_root, default_search = sys.argv[1:]
print(json.dumps({"Service": service, "Port": port, "Profiles": [{"Label": "This Linux profile", "Distro": "", "ConfigRoot": config_root, "OpenCode": "CLI available" if opencode == "available" else opencode, "Docker": docker, "Python": python, "Configured": configured == "configured", "DefaultSearch": default_search == "enabled", "Conflict": conflict == "true"}]}))
PY
  exit 0
fi
if [[ "${1:-}" == --action ]]; then
  action="${2:-}"
  case "$action" in
    configure) configure_search ;;
    connect) connect_search ;;
    undo) bash docker/web-search-target.sh undo ;;
    default-on|default-off) bash docker/web-search-target.sh "$action" ;;
    start) start_service ;;
    restart) restart_service ;;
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
  printf '  1. Connect or repair this profile\n'
  [[ "$service_state" == running ]] || printf '     Start SearXNG in Step 1 below before connecting.\n'
printf '  2. Remove web search from this profile\n'
printf '\n%sSEARXNG SERVICE%s\n' "$cyan" "$reset"
if [[ "$service_state" == running ]]; then
  printf '  3. Stop SearXNG\n'
  printf '  4. Restart SearXNG\n'
  printf '  5. Remove the container (keeps settings and data)\n'
  choice_prompt='Select an option [1-5, Q]: '
else
  printf '  3. Start or repair SearXNG\n'
  printf '  4. Remove the container (keeps settings and data)\n'
  choice_prompt='Select an option [1-4, Q]: '
fi
printf '\n  Q. Back to the main menu\n\n'
while true; do
  read -r -p "$choice_prompt" choice || exit 0
  choice_lower="$(printf '%s' "$choice" | tr '[:upper:]' '[:lower:]')"
  case "$choice_lower" in
    1) connect_search; break ;;
    2) bash docker/web-search-target.sh undo; break ;;
    3) if [[ "$service_state" == running ]]; then compose stop searxng && printf 'SearXNG stopped. Settings and data are preserved.\n'; else start_service; fi; break ;;
    4) if [[ "$service_state" == running ]]; then restart_service; else uninstall_service; fi; break ;;
    5) [[ "$service_state" == running ]] || { echo 'Choose one of the listed options, or Q to go back.'; continue; }; uninstall_service; break ;;
    q) echo 'Returning to the main menu.'; break ;;
    *) echo 'Choose one of the listed options, or Q to go back.' ;;
  esac
done
