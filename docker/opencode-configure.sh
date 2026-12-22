#!/usr/bin/env bash
set -Eeuo pipefail
script_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$script_dir/.."

# Prefer a native WSL OpenCode binary over a Windows shim under /mnt/..., which
# would report the Windows install and its config rather than this profile.
if [[ -x "$HOME/.opencode/bin/opencode" ]]; then
  PATH="$HOME/.opencode/bin:$PATH"
  export PATH
fi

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
  ' .env > "$tmp" && mv "$tmp" .env
}
remove_env_value() {
  local key="$1" tmp=".env.opencode-$$.tmp"
  awk -v key="$key" '$0 !~ "^[[:space:]]*" key "[[:space:]]*=" { print }' .env > "$tmp" && mv "$tmp" .env
}
state_value() { sed -n "s/^$1=//p" .llama-cpp-docker-opencode.state 2>/dev/null | tail -n 1 | tr -d '\r' || true; }
state_set() {
  local key="$1" value="$2" tmp=".llama-cpp-docker-opencode.state.$$"
  awk -F= -v key="$key" -v value="$value" 'BEGIN{done=0} {sub(/\r$/, "")} $1==key {if(!done){print key "=" value; done=1}; next} {print} END{if(!done) print key "=" value}' \
    .llama-cpp-docker-opencode.state 2>/dev/null > "$tmp" || true
  mv "$tmp" .llama-cpp-docker-opencode.state
}
env_has_key() { grep -Eq "^[[:space:]]*$1[[:space:]]*=" .env; }
env_raw_value() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env | tail -n 1 | tr -d '\r'; }
file_hash() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}
lowercase() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
target_profile=linux
grep -qi microsoft /proc/version 2>/dev/null && target_profile=wsl || true
if [[ "${1:-}" == --list-targets-json ]]; then
  label='This computer'
  [[ "$target_profile" == wsl ]] && label="WSL: ${WSL_DISTRO_NAME:-Linux}"
  configured=false
  config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
  [[ -f "$config_root/plugins/llama-cpp-docker.manifest" || -f "$config_root/plugins/llama-cpp-discovery.ts" ]] && configured=true
  opencode_status='Not detected'
  desktop_available=false
  if [[ "$(uname -s 2>/dev/null || true)" == Darwin ]]; then
    [[ -d /Applications/OpenCode.app || -d "$HOME/Applications/OpenCode.app" ]] && desktop_available=true
  else
    if command -v opencode-desktop >/dev/null 2>&1 || [[ -f /usr/share/applications/opencode.desktop || -f /usr/share/applications/opencode-desktop.desktop || -f "$HOME/.local/share/applications/opencode.desktop" || -f "$HOME/.local/share/applications/opencode-desktop.desktop" ]]; then desktop_available=true; fi
  fi
  if command -v opencode >/dev/null 2>&1; then opencode_status='CLI available'
  elif [[ "$desktop_available" == true ]]; then opencode_status='Desktop available'
  elif [[ -d "$config_root" ]]; then opencode_status='Config found'; fi
  python3 - "$label" "$target_profile" "$configured" "$opencode_status" "$config_root" <<'PY'
import json, sys
label, target_id, configured, opencode, config_root = sys.argv[1:]
print(json.dumps({"Profiles": [{"Label": label, "Id": target_id, "Distro": "", "ConfigRoot": config_root, "Configured": configured == "true", "OpenCode": opencode}]}))
PY
  exit $?
fi
requested_action=''
requested_mode=''
requested_target=''
confirm_reset=false
if [[ "${1:-}" == --action ]]; then
  requested_action="${2:-}"
  [[ "${3:-}" == --mode ]] && requested_mode="${4:-}"
  [[ "${3:-}" == --target ]] && requested_target="${4:-}"
  [[ "${5:-}" == --confirm-reset ]] && confirm_reset=true
fi
state_add_target() {
  local target="$1" current="$(state_value TARGETS)" item found=0 result=''
  local -a items=()
  IFS=',' read -r -a items <<< "$current"
  for item in "${items[@]}"; do
    [[ -n "$item" ]] || continue
    [[ "$item" == "$target" ]] && found=1
    result+="${result:+,}$item"
  done
  [[ "$found" == 1 ]] || result+="${result:+,}$target"
  state_set TARGETS "$result"
}
state_remove_target() {
  local target="$1" current="$(state_value TARGETS)" item result=''
  local -a items=()
  IFS=',' read -r -a items <<< "$current"
  for item in "${items[@]}"; do [[ -n "$item" && "$item" != "$target" ]] && result+="${result:+,}$item"; done
  state_set TARGETS "$result"
}
undo_linux_setup() {
  local plugin_dir="$config_root/plugins" plugin="$config_root/plugins/llama-cpp-discovery.ts" settings="$config_root/plugins/llama-cpp-discovery.settings.json" manifest="$config_root/plugins/llama-cpp-docker.manifest" app_id expected_plugin expected_settings current_targets new_targets target previous_mode previous_max applied_mode applied_max target_id="$target_profile"
  if [[ ! -f "$manifest" ]]; then
    if [[ -f "$plugin" ]] && cmp -s "$plugin" docker/opencode-plugin/index.ts; then
      rm "$plugin"
      if [[ -f "$settings" ]] && grep -Eq '^\{"baseURL":"http[^"]+","context":[0-9]+,"routerMode":(true|false)\}$' "$settings"; then rm "$settings"; fi
      printf 'Removed the legacy llama-cpp-docker OpenCode plugin.\n'
      printf 'This older setup did not save the previous router setting, so .env was left unchanged.\n'
      return 0
    fi
    printf 'No managed OpenCode setup was found for this Linux profile. No files were changed.\n'
    return 0
  fi
  app_id="$(sed -n 's/^APP_ID=//p' "$manifest" | tail -n 1)"
  [[ "$app_id" == llama-cpp-docker ]] || { printf 'The OpenCode marker does not belong to this app. No files were changed.\n'; return 1; }
  expected_plugin="$(sed -n 's/^PLUGIN_SHA256=//p' "$manifest" | tail -n 1)"
  expected_settings="$(sed -n 's/^SETTINGS_SHA256=//p' "$manifest" | tail -n 1)"
  if [[ -f "$plugin" ]]; then
    if [[ "$(file_hash "$plugin")" == "$expected_plugin" ]]; then rm "$plugin"; else printf 'Kept modified plugin file: %s\n' "$plugin"; fi
  fi
  if [[ -f "$settings" ]]; then
    if [[ "$(file_hash "$settings")" == "$expected_settings" ]]; then rm "$settings"; else printf 'Kept modified settings file: %s\n' "$settings"; fi
  fi
  if [[ ! -e "$plugin" && ! -e "$settings" ]]; then rm "$manifest"; else printf 'Kept the ownership marker so undo can be retried after reviewing those files.\n'; return 1; fi
  if [[ -f .llama-cpp-docker-opencode.state ]]; then
    state_remove_target "$target_id"
    new_targets="$(state_value TARGETS)"
    if [[ -z "$new_targets" ]]; then
      previous_mode="$(state_value ROUTER_MODE_BEFORE)"; applied_mode="$(state_value ROUTER_MODE_APPLIED)"
      previous_max="$(state_value MODELS_MAX_BEFORE)"; applied_max="$(state_value MODELS_MAX_APPLIED)"
      if [[ "$(env_raw_value LLAMA_ROUTER_MODE | tr '[:upper:]' '[:lower:]')" == "$applied_mode" ]]; then
        if [[ "$(state_value ROUTER_MODE_BEFORE_PRESENT)" == true ]]; then save_env_value LLAMA_ROUTER_MODE "$previous_mode"; else remove_env_value LLAMA_ROUTER_MODE; fi
      else printf 'LLAMA_ROUTER_MODE changed after setup; keeping its current value.\n'; fi
      if [[ "$(state_value MODELS_MAX_TOUCHED)" == true ]]; then
        if [[ "$(env_raw_value LLAMA_MODELS_MAX)" == "$applied_max" ]]; then
          if [[ "$(state_value MODELS_MAX_BEFORE_PRESENT)" == true ]]; then save_env_value LLAMA_MODELS_MAX "$previous_max"; else remove_env_value LLAMA_MODELS_MAX; fi
        else printf 'LLAMA_MODELS_MAX changed after setup; keeping its current value.\n'; fi
      fi
      rm -f .llama-cpp-docker-opencode.state
    fi
  fi
  rmdir "$plugin_dir" 2>/dev/null || true
  printf 'OpenCode setup was undone for this Linux profile. Restart OpenCode to apply the change.\n'
  printf 'If the router setting was restored, use Overview > Restart service in the manager to apply it.\n'
}

if [[ "$requested_action" == reset-profile ]]; then
  [[ "$confirm_reset" == true ]] || { printf 'Full OpenCode profile reset requires the explicit confirmation shown in the manager.\n' >&2; exit 2; }
  [[ -z "$requested_target" || "$requested_target" == "$target_profile" ]] || { printf 'This helper can reset only the current Linux/WSL profile. No files were removed.\n' >&2; exit 2; }
  [[ -f .env ]] || cp .env.example .env
  config_base="${XDG_CONFIG_HOME:-$HOME/.config}"
  case "$config_base" in /*) ;; *) printf 'OpenCode config base must be an absolute path. No files were removed.\n' >&2; exit 2 ;; esac
  config_base="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$config_base")"
  [[ "$config_base" != / && "$config_base" != "$HOME" ]] || { printf 'Refusing to erase an unsafe OpenCode config path.\n' >&2; exit 2; }
  config_root="$config_base/opencode"
  rm -rf "$config_root"
  mkdir -p "$config_root"
  if [[ -f .llama-cpp-docker-opencode.state && "$(state_value APP_ID)" == llama-cpp-docker ]]; then
    state_remove_target "$target_profile"
    remaining_targets="$(state_value TARGETS)"
    if [[ -z "$remaining_targets" ]]; then
      applied_mode="$(state_value ROUTER_MODE_APPLIED)"; previous_mode="$(state_value ROUTER_MODE_BEFORE)"
      applied_max="$(state_value MODELS_MAX_APPLIED)"; previous_max="$(state_value MODELS_MAX_BEFORE)"
      if [[ "$(env_raw_value LLAMA_ROUTER_MODE | tr '[:upper:]' '[:lower:]')" == "$applied_mode" ]]; then
        if [[ "$(state_value ROUTER_MODE_BEFORE_PRESENT)" == true ]]; then save_env_value LLAMA_ROUTER_MODE "$previous_mode"; else remove_env_value LLAMA_ROUTER_MODE; fi
      fi
      if [[ "$(state_value MODELS_MAX_TOUCHED)" == true && "$(env_raw_value LLAMA_MODELS_MAX)" == "$applied_max" ]]; then
        if [[ "$(state_value MODELS_MAX_BEFORE_PRESENT)" == true ]]; then save_env_value LLAMA_MODELS_MAX "$previous_max"; else remove_env_value LLAMA_MODELS_MAX; fi
      fi
      rm -f .llama-cpp-docker-opencode.state
    fi
  fi
  printf 'Erased all OpenCode settings in %s and recreated an empty profile folder.\n' "$config_root"
  printf 'Chat history and sign-in data stored outside this config folder were kept. Restart OpenCode to finish the reset.\n'
  exit 0
fi

[[ -f .env ]] || cp .env.example .env
if [[ "${1:-}" == --undo ]]; then
  undo_linux_setup
  exit $?
fi
if [[ "$requested_action" == undo ]]; then undo_linux_setup; exit $?; fi
port="${LLAMA_PORT:-$(env_value LLAMA_PORT 8080)}"
printf 'Using llama.cpp host port %s from the manager environment or project .env.\n' "$port"
if command -v docker >/dev/null 2>&1; then
  # Ignore stale HostConfig bindings from stopped containers. Prefer Docker's
  # actual published port only while the app container is running.
  inspect_result="$(docker inspect --format '{{.State.Running}}|{{range (index .NetworkSettings.Ports "8080/tcp")}}{{.HostPort}}{{end}}' llama-cpp 2>/dev/null || true)"
  published_port=''
  if [[ "$inspect_result" =~ ^true\|([0-9]+)$ ]]; then published_port="${BASH_REMATCH[1]}"; fi
  if [[ "$published_port" =~ ^[0-9]+$ ]]; then
    if [[ "$published_port" != "$port" ]]; then printf 'Using Docker published port %s (project setting was %s).\n' "$published_port" "$port"; fi
    port="$published_port"
  fi
fi
context="$(env_value LLAMA_CTX 8192)"
router_mode="$(env_value LLAMA_ROUTER_MODE false)"
router_mode="$(lowercase "$router_mode")"
wsl_host=false
network_mode=nat
if [[ "$target_profile" == wsl ]]; then
  wsl_host=true
  detected_network_mode="$(wslinfo --networking-mode 2>/dev/null || true)"
  [[ "$detected_network_mode" == mirrored ]] && network_mode=mirrored
fi
opencode_bin="$(command -v opencode 2>/dev/null || true)"
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
printf '\nOPENCODE CONNECTION SETUP\n'
printf '----------------------------------------------\n'
if [[ -n "$opencode_bin" ]]; then printf 'OpenCode: available (%s)\n' "$(opencode --version 2>/dev/null | head -n 1 || echo version unknown)"
elif [[ -d "$config_root" ]]; then printf 'OpenCode: command not found, existing configuration detected at %s\n' "$config_root"
else printf 'OpenCode: not detected in this Linux profile\n'; fi
declare -a endpoint_candidates=("http://127.0.0.1:$port")
if [[ "$target_profile" == wsl && "$network_mode" != mirrored ]]; then
  while IFS= read -r address; do
    [[ "$address" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || continue
    endpoint_candidates+=("http://$address:$port")
  done < <(printf '%s\n' "$(ip route show 2>/dev/null | awk '/default/ {print $3}')" "$(awk '$1 == "nameserver" {print $2}' /etc/resolv.conf 2>/dev/null)")
fi
endpoint_url=''
model_count=0
for candidate in "${endpoint_candidates[@]}"; do
  printf 'Testing model endpoint %s\n' "$candidate"
  curl -fsS --max-time 3 "$candidate/health" >/dev/null 2>&1 || continue
  for model_endpoint in /models /v1/models; do
    inventory="$(curl -fsS --max-time 4 "$candidate$model_endpoint" 2>/dev/null || true)"
    count="$(printf '%s' "$inventory" | grep -o '"id"[[:space:]]*:' | wc -l | tr -d '[:space:]')"
    if [[ "${count:-0}" =~ ^[0-9]+$ ]] && (( count > 0 )); then
      endpoint_url="$candidate"
      model_count="$count"
      break 2
    fi
  done
done
if [[ -n "$endpoint_url" ]]; then
  printf 'llama.cpp: verified at %s; API currently lists %s model(s)\n' "$endpoint_url" "$model_count"
  props="$(curl -fsS --max-time 4 "$endpoint_url/props" 2>/dev/null || true)"
  tool_template="$(printf '%s' "$props" | python3 -c 'import json,sys; v=json.load(sys.stdin).get("chat_template_tool_use"); print("yes" if v is True or isinstance(v,str) and v.strip() else "no")' 2>/dev/null || printf unknown)"
  if [[ "$tool_template" == yes ]]; then
    printf 'llama.cpp reports an OpenCode tool-use chat template for the active model.\n'
  elif [[ "$tool_template" == no ]]; then
    printf 'OpenCode tools will be disabled for this model because no tool-use chat template was detected. Plain chat can still work.\n'
  else
    printf 'The active model chat-template capability could not be checked; OpenCode will retry this check when it loads.\n'
  fi
else
  printf 'llama.cpp is stopped, unreachable, or has no model loaded on host port %s.\n' "$port"
fi
if [[ "$requested_action" != configure ]]; then
  printf '\nOPENCODE SETUP\n'
  printf '  1. Configure or update the llama.cpp connection\n'
  printf '%s\n' "  2. Undo this app's OpenCode changes"
  while true; do
    read -r -p 'Choose [1/2], or Q to cancel: ' action
    action_lower="$(lowercase "$action")"
    case "$action_lower" in 1) break ;; 2) undo_linux_setup; exit $? ;; q) printf 'No changes made.\n'; exit 0 ;; *) printf 'Choose 1, 2, or Q.\n' ;; esac
  done
fi
printf '\nMODEL DISCOVERY\n'
printf 'OpenCode tool use depends on the model following instructions and its llama.cpp chat template. Very small models may print fake tool commands instead of calling tools.\n'
printf 'The suggested 1.5B DeepSeek is for basic chat; use Qwen2.5 Coder 7B Instruct (~4.7 GB) for a better OpenCode fit.\n'
printf '  1. Discover the model currently served by llama.cpp\n'
printf '  2. Discover all cached models using llama.cpp multi-model router mode\n'
printf '     Router mode loads at most one model at a time to limit memory use.\n'
if [[ "$requested_action" == configure ]]; then
  case "$requested_mode" in current) choice=1 ;; router) choice=2 ;; *) printf 'OpenCode setup mode is missing or invalid.\n' >&2; exit 2 ;; esac
else
  while true; do
    read -r -p 'Choose [1/2], or Q to cancel: ' choice
    choice_lower="$(lowercase "$choice")"
    case "$choice_lower" in q) printf 'No changes made.\n'; exit 0 ;; 1|2) break ;; *) printf 'Choose 1, 2, or Q.\n' ;; esac
  done
fi
if [[ -z "$opencode_bin" && ! -d "$config_root" ]]; then
  printf 'No existing OpenCode config was found. Preparing the global profile so OpenCode Desktop or CLI can load it on first launch.\n'
fi
target_router=false
[[ "$choice" == 2 ]] && target_router=true
if [[ -z "$endpoint_url" ]]; then
  if [[ "$network_mode" == mirrored ]]; then endpoint_url="http://127.0.0.1:$port"
  else
    endpoint_url="$(printf '%s\n' "${endpoint_candidates[@]}" | awk '!/127\.0\.0\.1|localhost/ { print; exit }')"
    [[ -n "$endpoint_url" ]] || endpoint_url="${endpoint_candidates[0]}"
  fi
  printf 'CONNECTION_STATUS=WAITING_FOR_LLAMA_CPP\n'
  printf 'Saving %s as the initial route. Start the service and load a model afterward; OpenCode will retry discovery automatically.\n' "$endpoint_url"
fi
if [[ "$(state_value APP_ID)" != llama-cpp-docker ]]; then
  state_set APP_ID llama-cpp-docker
  if env_has_key LLAMA_ROUTER_MODE; then state_set ROUTER_MODE_BEFORE_PRESENT true; state_set ROUTER_MODE_BEFORE "$(env_raw_value LLAMA_ROUTER_MODE)"
  else state_set ROUTER_MODE_BEFORE_PRESENT false; state_set ROUTER_MODE_BEFORE ''; fi
  if env_has_key LLAMA_MODELS_MAX; then state_set MODELS_MAX_BEFORE_PRESENT true; state_set MODELS_MAX_BEFORE "$(env_raw_value LLAMA_MODELS_MAX)"
  else state_set MODELS_MAX_BEFORE_PRESENT false; state_set MODELS_MAX_BEFORE ''; fi
fi
plugin_dir="$config_root/plugins"
mkdir -p "$plugin_dir"
manifest="$plugin_dir/llama-cpp-docker.manifest"
if [[ -f "$manifest" ]]; then
  [[ "$(sed -n 's/^APP_ID=//p' "$manifest" | tail -n 1)" == llama-cpp-docker ]] || { printf 'Plugin marker belongs to another app; refusing to overwrite it.\n'; exit 1; }
  [[ "$(file_hash "$plugin_dir/llama-cpp-discovery.ts")" == "$(sed -n 's/^PLUGIN_SHA256=//p' "$manifest" | tail -n 1)" ]] || { printf 'Plugin file was customized after setup; review it before updating.\n'; exit 1; }
  [[ "$(file_hash "$plugin_dir/llama-cpp-discovery.settings.json")" == "$(sed -n 's/^SETTINGS_SHA256=//p' "$manifest" | tail -n 1)" ]] || { printf 'Plugin settings were customized after setup; review them before updating.\n'; exit 1; }
elif [[ -e "$plugin_dir/llama-cpp-discovery.ts" || -e "$plugin_dir/llama-cpp-discovery.settings.json" ]]; then
  cmp -s "$plugin_dir/llama-cpp-discovery.ts" docker/opencode-plugin/index.ts || { printf 'An unmarked OpenCode plugin file already exists. It was left untouched.\n'; exit 1; }
  if [[ -f "$plugin_dir/llama-cpp-discovery.settings.json" ]] && { ! grep -Eq '^\{"baseURL":"http[^"]+","context":[0-9]+,"routerMode":(true|false)\}$' "$plugin_dir/llama-cpp-discovery.settings.json"; }; then
    printf 'An unmarked OpenCode settings file was customized. It was left untouched.\n'; exit 1
  fi
fi
cp docker/opencode-plugin/index.ts "$plugin_dir/llama-cpp-discovery.ts"
printf '{"baseURL":"%s","context":%s,"routerMode":%s,"wslHost":%s,"networkMode":"%s","managedBy":"llama-cpp-docker"}\n' "$endpoint_url" "$context" "$target_router" "$wsl_host" "$network_mode" > "$plugin_dir/llama-cpp-discovery.settings.json"
chmod 600 "$plugin_dir/llama-cpp-discovery.settings.json"
printf 'APP_ID=llama-cpp-docker\nPLUGIN_SHA256=%s\nSETTINGS_SHA256=%s\n' "$(file_hash "$plugin_dir/llama-cpp-discovery.ts")" "$(file_hash "$plugin_dir/llama-cpp-discovery.settings.json")" > "$manifest"
chmod 600 "$manifest"
state_set ROUTER_MODE_APPLIED "$target_router"
if [[ "$target_router" == true ]]; then state_set MODELS_MAX_TOUCHED true; state_set MODELS_MAX_APPLIED 1; fi
state_add_target "$target_profile"
if [[ "$target_router" != "$router_mode" ]]; then
  save_env_value LLAMA_ROUTER_MODE "$target_router"
  printf 'Saved llama.cpp discovery mode in .env.\n'
fi
if [[ "$target_router" == true && "$(env_value LLAMA_MODELS_MAX '')" != 1 ]]; then save_env_value LLAMA_MODELS_MAX 1; fi
if [[ "$wsl_host" == true ]]; then
  printf '\nInstalled model discovery in %s; WSL host address will be refreshed whenever OpenCode starts.\n' "$plugin_dir"
else
  printf '\nInstalled model discovery in %s.\n' "$plugin_dir"
fi
printf '\nNEXT STEPS\n'
if [[ "$target_router" != "$router_mode" ]]; then printf 'If you changed the model discovery mode, return to the dashboard Overview and choose Restart service to apply it.\n'; fi
if [[ "$model_count" -lt 1 ]]; then printf 'Next: Overview > Start service, then choose or download a model and wait until it is ready.\n'; fi
printf 'Then restart OpenCode and run /models to choose a llama-cpp model. The plugin refreshes discovery automatically.\n'
printf 'The plugin refreshes the llama.cpp model inventory every 5 seconds.\n'
