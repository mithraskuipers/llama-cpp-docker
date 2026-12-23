#!/usr/bin/env bash
set -Eeuo pipefail

app_id='llama-cpp-docker-websearch'
server_name='llama-cpp-web-search'
mcp_image='isokoliuk/mcp-searxng:2.14.0'
network_name='llama-cpp-docker-websearch'
marker='<!-- managed-by: llama-cpp-docker -->'
protocol_patcher_b64="${WEB_SEARCH_PROTOCOL_PATCHER_B64:-${2:-}}"
windows_docker_b64="${WEB_SEARCH_WINDOWS_DOCKER_B64:-${3:-}}"
target_action="${WEB_SEARCH_TARGET_ACTION:-${1:-}}"
target_script_source="${BASH_SOURCE[0]:-}"
if [[ -n "${WEB_SEARCH_TARGET_DIR:-}" ]]; then
  target_script_dir="$WEB_SEARCH_TARGET_DIR"
elif [[ -n "$target_script_source" ]]; then
  target_script_dir="$(cd -- "$(dirname -- "$target_script_source")" && pwd -P)"
else
  target_script_dir="$PWD"
fi

decode_base64_text() {
  local encoded="$1" decoded
  if decoded="$(printf '%s' "$encoded" | base64 -d 2>/dev/null)"; then printf '%s' "$decoded"; return 0; fi
  if decoded="$(printf '%s' "$encoded" | base64 -D 2>/dev/null)"; then printf '%s' "$decoded"; return 0; fi
  return 1
}
windows_docker_bin="$(decode_base64_text "$windows_docker_b64" 2>/dev/null || true)"

# Prefer a native WSL OpenCode binary. A Windows shim under /mnt/... would read
# and write the Windows config, while this script manages the WSL profile.
for dir in \
  "$HOME/.opencode/bin" "$HOME/.local/bin" "$HOME/bin" "$HOME/.bun/bin" \
  "$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/.asdf/shims" "$HOME/.cargo/bin" "$HOME/go/bin" \
  "$HOME/.nix-profile/bin" "/nix/var/nix/profiles/default/bin" \
  "$HOME/.local/share/pnpm" "$HOME/.local/share/mise/shims" \
  "$HOME/.config/yarn/global/node_modules/.bin" "$HOME/.nvm/versions/node/"*/bin \
  "$HOME/.local/share/fnm/node-versions/"*/installation/bin \
  "$HOME/.fnm/node-versions/"*/installation/bin \
  "$HOME/.local/share/mise/installs/node/"*/bin; do
  [[ -d "$dir" ]] && PATH="$dir:$PATH"
done
export PATH

opencode_bin="$(command -v opencode 2>/dev/null || true)"
if [[ -n "$opencode_bin" ]]; then
  resolved_opencode_bin="$(readlink -f "$opencode_bin" 2>/dev/null || printf '%s' "$opencode_bin")"
  case "$resolved_opencode_bin" in
    /mnt/*|*.exe)
      echo "The OpenCode command resolves to a Windows executable ($resolved_opencode_bin). This target is the WSL profile, so install the Linux OpenCode CLI in this distro or choose the Windows profile instead." >&2
      exit 1
      ;;
  esac
fi

# OpenCode can relocate its profile through XDG or release-channel settings.
# Ask the installed CLI for the canonical config directory so registration and
# later /mcps lookups operate on the same profile.
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
cli_config="$(opencode debug paths config 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
# Keep compatibility with older OpenCode builds that exposed the shorter
# selector before `debug paths` was documented.
if [[ -z "$cli_config" && -n "$opencode_bin" ]]; then
  cli_config="$(opencode path config 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
fi
case "$cli_config" in
  /*)
    if [[ -d "$cli_config" ]]; then
      config_root="$cli_config"
    elif [[ -f "$cli_config" ]]; then
      config_root="$(dirname "$cli_config")"
    fi
    ;;
esac
config_json="$config_root/opencode.json"
config_jsonc="$config_root/opencode.jsonc"
command_file="$config_root/commands/llama-search.md"
state_file="$config_root/.llama-cpp-docker-websearch.state"
if [[ -n "$opencode_bin" ]]; then echo "OpenCode CLI: $opencode_bin"; else echo 'OpenCode CLI not found; using the Desktop global profile path.'; fi
echo "OpenCode global config: $config_root"

file_hash() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}
get_config_helper() {
  if [[ -n "$protocol_patcher_b64" ]]; then
    local helper
    helper="$(mktemp)"
    if printf '%s' "$protocol_patcher_b64" | base64 -d > "$helper" 2>/dev/null; then :
    elif printf '%s' "$protocol_patcher_b64" | base64 -D > "$helper" 2>/dev/null; then :
    else rm -f "$helper"; return 1; fi
    printf '%s' "$helper"
  else
    printf '%s' "$target_script_dir/set-opencode-mcp-protocol.py"
  fi
}
run_config_helper() {
  local helper status
  helper="$(get_config_helper)" || return 1
  if python3 "$helper" "$@"; then status=0; else status=$?; fi
  if [[ -n "$protocol_patcher_b64" ]]; then rm -f "$helper"; fi
  return "$status"
}
state_value() { grep -F "${1}=" "$state_file" 2>/dev/null | tail -n 1 | cut -d= -f2- || true; }
state_set() {
  local key="$1" value="$2" tmp="${state_file}.tmp"
  awk -F= -v key="$key" '$1 != key { print }' "$state_file" 2>/dev/null > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  mv "$tmp" "$state_file"
}
write_search_command() {
  mkdir -p "$config_root/commands"
  cat > "$command_file" <<EOF
---
description: Search the web with the local SearXNG service
---
$marker
The connected MCP server "llama-cpp-web-search" provides a web search tool. In
this OpenCode session its fully qualified tool name is:

  llama-cpp-web-search_searxng_web_search

To answer the user's question, call that tool with the required "query"
parameter. After getting results, call llama-cpp-web-search_web_url_read
on the most relevant URLs to read their full content, then answer concisely
and include the source URLs.

Search for: \$ARGUMENTS
EOF
}
install_search_guidance() {
  local result previous
  if ! result="$(run_config_helper --install-search-instructions "$config_root")"; then
    echo 'Could not safely add the default SearXNG search guidance to the global OpenCode instructions.' >&2
    return 1
  fi
  previous="$(state_value SEARCH_INSTRUCTIONS_FILE_CREATED)"
  if [[ "$result" == created || "$previous" == true ]]; then
    state_set SEARCH_INSTRUCTIONS_FILE_CREATED true
  else
    state_set SEARCH_INSTRUCTIONS_FILE_CREATED false
  fi
  echo 'Enabled the optional SearXNG default-search preference in global OpenCode instructions.'
}
set_default_search() {
  local enabled="$1" status result
  [[ -f "$state_file" && "$(state_value APP_ID)" == "$app_id" ]] || { echo 'Install the Web Search MCP for this profile before changing its default-search preference.' >&2; return 1; }
  if run_config_helper --check "$config_root" "$server_name" >/dev/null 2>&1; then
    echo "The managed MCP server '$server_name' is missing from this profile. Repair Web Search before changing its default preference." >&2
    return 1
  else status=$?; fi
  (( status == 3 )) || { echo 'Could not verify the Web Search MCP entry safely.' >&2; return 1; }
  if [[ "$enabled" == true ]]; then
    install_search_guidance || return 1
    state_set DEFAULT_SEARCH true
    echo 'Default search preference enabled. Start a new OpenCode session to apply it.'
  else
    if result="$(run_config_helper --remove-search-instructions "$config_root" "$(state_value SEARCH_INSTRUCTIONS_FILE_CREATED)")"; then
      state_set DEFAULT_SEARCH false
      echo 'Default search preference cleared. Start a new OpenCode session to apply it.'
    else
      echo 'Could not safely clear the default-search preference.' >&2
      return 1
    fi
  fi
}
verify_mcp_registration() {
  local status listed='' server_line='' list_status=0 attempt
  if run_config_helper --check "$config_root" "$server_name"; then
    echo "OpenCode did not write MCP server '$server_name' to its global config." >&2
    return 1
  else status=$?; fi
  if (( status != 3 )); then echo 'OpenCode MCP registration could not be verified safely.' >&2; return 1; fi
  echo "Verified MCP server '$server_name' in the global OpenCode config."
  if [[ -z "$opencode_bin" ]]; then
    echo 'OpenCode CLI is unavailable in this profile. Restart OpenCode Desktop, open /mcps, and confirm llama-cpp-web-search is connected.'
    return 0
  fi
  for ((attempt=1; attempt<=15; attempt++)); do
    if listed="$(cd "$HOME" && "$opencode_bin" mcp list 2>&1)"; then list_status=0; else list_status=$?; fi
    server_line="$(printf '%s\n' "$listed" | grep -F "$server_name" | head -n 1 || true)"
    if (( list_status == 0 )) && printf '%s\n' "$server_line" | grep -iqw connected &&
       ! printf '%s\n' "$server_line" | grep -Eiq 'not connected|failed|disconnected|disabled|error|timeout'; then
      printf '%s\n' "$listed"
      echo "OpenCode mcp list verified '$server_name'. Restart the app, then confirm it in /mcps."
      return 0
    fi
    if (( attempt == 1 )); then
      echo 'Waiting for OpenCode to finish loading the global MCP profile...'
    fi
    if (( attempt < 15 )); then sleep 2; fi
  done
  [[ -z "$listed" ]] || printf '%s\n' "$listed" >&2
  if [[ -z "$server_line" ]]; then
    echo "The global config contains '$server_name', but OpenCode mcp list still reports no server after 30 seconds. Restart OpenCode, then check /mcps. Profile: $config_root" >&2
  else
    echo "OpenCode lists '$server_name' but did not connect after 30 seconds: $server_line. Check Docker access in this WSL profile and review /mcps." >&2
  fi
  return 1
}
check_managed_config() {
  local f expected actual
  [[ -f "$state_file" ]] || return 1
  for f in opencode.json opencode.jsonc; do
    expected="$(state_value "AFTER_${f}")"
    [[ -n "$expected" ]] || continue
    if [[ -f "$config_root/$f" ]]; then actual="$(file_hash "$config_root/$f")"; else actual=missing; fi
    [[ "$actual" == "$expected" ]] || return 2
  done
  if [[ -f "$command_file" && "$(file_hash "$command_file")" != "$(state_value COMMAND_SHA256)" ]]; then return 2; fi
  return 0
}
configure_search() {
  local status f before after changed=0 docker_bin version=''
  if [[ -n "$opencode_bin" ]]; then version="$("$opencode_bin" --version 2>/dev/null || true)"; fi
  printf 'OpenCode version for Web Search configuration: %s\n' "${version:-unavailable}"
  docker_bin="$windows_docker_bin"
  if [[ -z "$docker_bin" ]]; then
    docker_bin="$(command -v docker 2>/dev/null || true)"
  fi
  if [[ -z "$docker_bin" ]]; then
    echo 'Docker CLI could not be located for this OpenCode profile.' >&2
    return 1
  fi
  if ! "$docker_bin" info --format='{{.ServerVersion}}' >/dev/null 2>&1; then
    echo 'Docker CLI could not connect to its engine from this OpenCode profile. Check Docker Desktop and WSL interop, or start the local Docker Engine.' >&2
    return 1
  fi
  if [[ -f "$state_file" ]]; then
    if check_managed_config; then
      if ! run_config_helper --replace-managed "$config_root" "$server_name" "$docker_bin" "$network_name" "$mcp_image" "$version"; then
        echo 'Could not safely refresh the app-managed SearXNG connector command. No unrelated OpenCode entries were changed.' >&2
        return 1
      fi
      for f in opencode.json opencode.jsonc; do
        if [[ -n "$(state_value "AFTER_${f}")" && -f "$config_root/$f" ]]; then state_set "AFTER_${f}" "$(file_hash "$config_root/$f")"; fi
      done
      # Ensure the /llama-search command exists and is fresh.
      write_search_command
      state_set COMMAND_SHA256 "$(file_hash "$command_file")"
      verify_mcp_registration
      echo 'Web Search MCP is installed for this OpenCode profile. Default-search preference is managed separately.'
      return 0
    else
      if [[ -f "$command_file" && "$(file_hash "$command_file")" != "$(state_value COMMAND_SHA256)" ]]; then
        echo 'The /llama-search command changed since setup; it was left untouched.' >&2
        return 1
      fi
      # Repair only a recognized managed entry even if other settings changed.
      # Inspect the actual MCP path instead of matching a name in comments.
      if run_config_helper --check "$config_root" "$server_name" >/dev/null 2>&1; then
        echo 'OpenCode config changed since setup. The managed entry is missing; review it before updating or undoing.' >&2
        return 1
      else
        status=$?
        if (( status != 3 )); then echo 'OpenCode config could not be inspected safely.' >&2; return 1; fi
        if ! run_config_helper --replace-managed "$config_root" "$server_name" "$docker_bin" "$network_name" "$mcp_image" "$version"; then
          echo 'Could not safely refresh the app-managed SearXNG connector command. No unrelated OpenCode entries were changed.' >&2
          return 1
        fi
        write_search_command
        state_set COMMAND_SHA256 "$(file_hash "$command_file")"
        verify_mcp_registration
        echo 'Web search registration was found; the /llama-search command was (re)created.'
        return 0
      fi
      echo 'OpenCode config changed since setup. It was left untouched; review it before updating or undoing.' >&2
      return 1
    fi
  fi
  if [[ -e "$command_file" ]]; then echo "The global command $command_file already exists and was left untouched." >&2; return 1; fi
  command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to safely update OpenCode JSONC config.' >&2; return 1; }
  if run_config_helper --check "$config_root" "$server_name"; then :
  else
    status=$?
    if (( status == 3 )); then echo "An MCP server named $server_name already exists outside this manager. It was left untouched." >&2; return 1; fi
    echo 'OpenCode config could not be inspected safely; no files were changed.' >&2
    return 1
  fi
  mkdir -p "$config_root"
  : > "$state_file"
  state_set APP_ID "$app_id"
  for f in opencode.json opencode.jsonc; do
    if [[ -f "$config_root/$f" ]]; then
      cp -p "$config_root/$f" "$config_root/.llama-cpp-docker-websearch-backup.$f"
      state_set "BEFORE_EXISTS_$f" true
      state_set "BEFORE_HASH_$f" "$(file_hash "$config_root/$f")"
    else state_set "BEFORE_EXISTS_$f" false; fi
  done
  echo 'Adding SearXNG to the global OpenCode profile (CLI or Desktop)...'
  if ! run_config_helper --add "$config_root" "$server_name" "$docker_bin" "$network_name" "$mcp_image" "$version"; then
    echo 'OpenCode could not add the MCP server. Restoring config files changed during setup.' >&2
    for f in opencode.json opencode.jsonc; do
      if [[ "$(state_value "BEFORE_EXISTS_$f")" == true ]]; then cp -p "$config_root/.llama-cpp-docker-websearch-backup.$f" "$config_root/$f"; else rm -f "$config_root/$f"; fi
      rm -f "$config_root/.llama-cpp-docker-websearch-backup.$f"
    done
    rm -f "$state_file"
    return 1
  fi
  for f in opencode.json opencode.jsonc; do
    if [[ -f "$config_root/$f" ]]; then
      before="$(state_value "BEFORE_HASH_$f")"; after="$(file_hash "$config_root/$f")"
      if [[ "$before" != "$after" ]]; then state_set "AFTER_$f" "$after"; changed=1; fi
    fi
  done
  if (( changed == 0 )); then echo 'OpenCode reported success but no global config file changed.' >&2; return 1; fi
  write_search_command
  state_set COMMAND_SHA256 "$(file_hash "$command_file")"
  verify_mcp_registration
  printf 'Installed Web Search MCP in this OpenCode profile. Default-search preference is optional and separate.\n'
  printf 'Restart OpenCode and confirm llama-cpp-web-search in /mcps. Use /llama-search <question> for explicit search.\n'
}
undo_search() {
  local f expected actual complete=1 check_status
  [[ -f "$state_file" ]] || { echo 'No app-managed SearXNG setup was found in this OpenCode profile.'; return 0; }
  [[ "$(state_value APP_ID)" == "$app_id" ]] || { echo 'The web-search ownership marker is invalid; no files were changed.' >&2; return 1; }
  if [[ -f "$command_file" ]]; then
    if grep -Fq "$marker" "$command_file"; then rm "$command_file"; echo 'Removed /llama-search.'
    else echo 'The search command changed after setup, so it was kept.'; complete=0; fi
  fi
  local instruction_result
  if instruction_result="$(run_config_helper --remove-search-instructions "$config_root" "$(state_value SEARCH_INSTRUCTIONS_FILE_CREATED)")"; then
    [[ "$instruction_result" == removed ]] && echo 'Removed the app-managed global search instructions.'
  else
    echo 'The global search instructions could not be safely removed and were kept.' >&2
    complete=0
  fi
  for f in opencode.json opencode.jsonc; do
    expected="$(state_value "AFTER_$f")"; [[ -n "$expected" ]] || continue
    if [[ -f "$config_root/$f" ]]; then actual="$(file_hash "$config_root/$f")"; else actual=missing; fi
    if [[ "$actual" != "$expected" ]]; then
      echo "OpenCode config $f changed after setup; keeping its edits while removing the manager's SearXNG entry."
      run_config_helper --remove "$config_root" "$server_name" 'isokoliuk/mcp-searxng|llama-cpp-docker-websearch' || { complete=0; continue; }
      if run_config_helper --check "$config_root" "$server_name" >/dev/null 2>&1; then :
      else
        check_status=$?
        if (( check_status == 3 )); then echo "The SearXNG entry in $f no longer matches the managed connector and was kept."; complete=0; continue
        elif (( check_status != 0 )); then echo "OpenCode config $f could not be verified and was kept."; complete=0; continue; fi
      fi
      rm -f "$config_root/.llama-cpp-docker-websearch-backup.$f"
      continue
    fi
    if [[ "$(state_value "BEFORE_EXISTS_$f")" == true ]]; then cp -p "$config_root/.llama-cpp-docker-websearch-backup.$f" "$config_root/$f"
    else rm -f "$config_root/$f"; fi
    rm -f "$config_root/.llama-cpp-docker-websearch-backup.$f"
  done
  if (( complete )); then rm -f "$state_file"; echo 'OpenCode web search setup was undone. SearXNG and its data were kept.'
  else echo 'Undo could not finish. Changed files were kept. Review the activity output before retrying.' >&2; return 1; fi
}

case "$target_action" in
  check)
    command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required to inspect OpenCode JSONC config.' >&2; exit 1; }
    if run_config_helper --check "$config_root" "$server_name"; then
      echo 'OpenCode MCP name is available.'
    else
      helper_status=$?
      if (( helper_status == 3 )) && [[ "$(state_value APP_ID)" == "$app_id" ]]; then
        echo 'Existing managed registration found; setup will check it before repair.'
        exit 0
      fi
      if (( helper_status == 3 )); then echo "An unmanaged OpenCode MCP entry already uses '$server_name'." >&2; exit 1; fi
      echo 'OpenCode config could not be inspected safely.' >&2
      exit 1
    fi
    ;;
  mcp-status)
    [[ -n "$opencode_bin" ]] || { echo "OpenCode CLI is unavailable in this profile." >&2; exit 127; }
    exec "$opencode_bin" mcp list ;;
  configure) configure_search ;;
  default-on) set_default_search true ;;
  default-off) set_default_search false ;;
  undo) undo_search ;;
  *) echo 'Usage: web-search-target.sh check|configure|default-on|default-off|undo' >&2; exit 2 ;;
esac
