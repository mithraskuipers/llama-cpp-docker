#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")/.."

env_value() {
  local key="$1" fallback="$2" value
  value="$(sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" .env 2>/dev/null | tail -n 1 | tr -d '\r')"
  value="${value#\"}"; value="${value%\"}"; value="${value#\'}"; value="${value%\'}"
  printf '%s' "${value:-$fallback}"
}
save_env_value() {
  local key="$1" value="$2" tmp=".env.opencode-$$.tmp"
  awk -v key="$key" -v value="$value" '
    BEGIN { written=0; pattern="^[[:space:]]*" key "[[:space:]]*=" }
    $0 ~ pattern { if (!written) { print key "=" value; written=1 } next }
    { print }
    END { if (!written) print key "=" value }
  ' .env > "$tmp" && mv -- "$tmp" .env
}

[[ -f .env ]] || cp .env.example .env
port="$(env_value LLAMA_PORT 8080)"
context="$(env_value LLAMA_CTX 8192)"
router_mode="$(env_value LLAMA_ROUTER_MODE false)"
router_mode="${router_mode,,}"
opencode_bin="$(command -v opencode 2>/dev/null || true)"
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
printf '\nOPENCODE CONNECTION SETUP\n'
printf '----------------------------------------------\n'
if [[ -n "$opencode_bin" ]]; then printf 'OpenCode: available (%s)\n' "$(opencode --version 2>/dev/null | head -n 1 || echo version unknown)"
elif [[ -d "$config_root" ]]; then printf 'OpenCode: command not found, existing configuration detected at %s\n' "$config_root"
else printf 'OpenCode: not detected in this Linux profile\n'; fi
if curl -fsS --max-time 3 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
  inventory="$(curl -fsS --max-time 4 "http://127.0.0.1:$port/models" 2>/dev/null || curl -fsS --max-time 4 "http://127.0.0.1:$port/v1/models" 2>/dev/null || true)"
  model_count="$(printf '%s' "$inventory" | grep -o '"id"[[:space:]]*:' | wc -l | tr -d '[:space:]')"
  printf 'llama.cpp: running on port %s; API currently lists %s model(s)\n' "$port" "${model_count:-0}"
else
  printf 'llama.cpp: not reachable on port %s. The plugin will keep checking after the service starts.\n' "$port"
fi
printf '\nMODEL DISCOVERY\n'
printf '  1. Discover the model currently served by llama.cpp\n'
printf '  2. Discover all cached models using llama.cpp multi-model router mode\n'
printf '     Router mode loads at most one model at a time to limit memory use.\n'
while true; do
  read -r -p 'Choose [1/2], or Q to cancel: ' choice
  case "${choice,,}" in q) printf 'No changes made.\n'; exit 0 ;; 1|2) break ;; *) printf 'Choose 1, 2, or Q.\n' ;; esac
done
if [[ -z "$opencode_bin" && ! -d "$config_root" ]]; then
  read -r -p 'OpenCode was not found. Prepare the user profile anyway so it is ready after installation? [y/N] ' prepare
  [[ "${prepare,,}" == y || "${prepare,,}" == yes ]] || { printf 'No changes made.\n'; exit 0; }
fi
target_router=false
[[ "$choice" == 2 ]] && target_router=true
if [[ "$target_router" != "$router_mode" ]]; then
  save_env_value LLAMA_ROUTER_MODE "$target_router"
  if [[ "$target_router" == true ]]; then save_env_value LLAMA_MODELS_MAX 1; fi
  printf 'Saved llama.cpp discovery mode in .env.\n'
fi

plugin_dir="$config_root/plugins"
mkdir -p "$plugin_dir"
cp docker/opencode-plugin/index.ts "$plugin_dir/llama-cpp-discovery.ts"
printf '{"baseURL":"http://127.0.0.1:%s","context":%s,"routerMode":%s}\n' "$port" "$context" "$target_router" > "$plugin_dir/llama-cpp-discovery.settings.json"
chmod 600 "$plugin_dir/llama-cpp-discovery.settings.json"
printf '\n%s\n' "Installed dynamic model discovery in $plugin_dir"
printf '\nNEXT STEPS\n'
printf '  1. Restart llama.cpp with main menu option 3 if router mode changed.\n'
printf '  2. Restart OpenCode so it loads the plugin.\n'
printf '  3. In OpenCode, run /models and select a llama-cpp model.\n'
if [[ "$target_router" == true ]]; then printf 'The plugin refreshes the llama.cpp model inventory every 30 seconds.\n'; fi
