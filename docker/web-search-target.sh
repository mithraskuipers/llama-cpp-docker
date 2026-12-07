#!/usr/bin/env bash
set -Eeuo pipefail

app_id='llama-cpp-docker-websearch'
server_name='llama-cpp-web-search'
mcp_image='isokoliuk/mcp-searxng:2.11.0'
network_name='llama-cpp-docker-websearch'
marker='<!-- managed-by: llama-cpp-docker -->'
protocol_patcher_b64="${2:-}"

# Prefer a native WSL OpenCode binary. A Windows shim under /mnt/... would read
# and write the Windows config, while this script manages the WSL profile.
if [[ -x "$HOME/.opencode/bin/opencode" ]]; then
  PATH="$HOME/.opencode/bin:$PATH"
  export PATH
fi

opencode_bin="$(command -v opencode 2>/dev/null || true)"
resolved_opencode_bin="$(readlink -f "$opencode_bin" 2>/dev/null || printf '%s' "$opencode_bin")"
if [[ -z "$opencode_bin" ]]; then
  echo 'OpenCode CLI is unavailable in this WSL profile.' >&2
  exit 1
fi
case "$resolved_opencode_bin" in
  /mnt/*|*.exe)
    echo "The OpenCode command resolves to a Windows executable ($resolved_opencode_bin). Install the Linux OpenCode CLI in this WSL distro, then run setup again; otherwise it writes the Windows profile instead of the WSL profile." >&2
    exit 1
    ;;
esac

# OpenCode can relocate its profile through XDG or release-channel settings.
# Ask the installed CLI for the canonical config directory so registration and
# later /mcps lookups operate on the same profile.
config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
cli_config="$(opencode debug paths config 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
# Keep compatibility with older OpenCode builds that exposed the shorter
# selector before `debug paths` was documented.
if [[ -z "$cli_config" ]]; then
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
echo "OpenCode CLI: $opencode_bin"
echo "OpenCode global config: $config_root"

file_hash() { sha256sum -- "$1" | awk '{print $1}'; }
set_legacy_protocol() {
  [[ -n "$protocol_patcher_b64" ]] || { echo 'OpenCode protocol updater was not provided by the manager.' >&2; return 1; }
  command -v python3 >/dev/null 2>&1 || { echo 'Python 3 is required in this WSL distro to safely update OpenCode JSONC config.' >&2; return 1; }
  local helper status
  helper="$(mktemp)"
  if ! printf '%s' "$protocol_patcher_b64" | base64 -d > "$helper"; then rm -f -- "$helper"; return 1; fi
  if python3 "$helper" "$config_root" "$server_name"; then status=0; else status=$?; fi
  rm -f -- "$helper"
  return "$status"
}
state_value() { grep -F "${1}=" "$state_file" 2>/dev/null | tail -n 1 | cut -d= -f2- || true; }
state_set() {
  local key="$1" value="$2" tmp="${state_file}.tmp"
  awk -F= -v key="$key" '$1 != key { print }' "$state_file" 2>/dev/null > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  mv -- "$tmp" "$state_file"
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

  mcp__llama-cpp-web-search__searxng_web_search

To answer the user's question, call that tool with the required "query"
parameter. After getting results, call mcp__llama-cpp-web-search__web_url_read
on the most relevant URLs to read their full content, then answer concisely
and include the source URLs.

Search for: \$ARGUMENTS
EOF
}
verify_mcp_registration() {
  local config_file found=0 list_output
  for config_file in "$config_root/opencode.json" "$config_root/opencode.jsonc"; do
    if [[ -f "$config_file" ]] && grep -q "\"$server_name\"" "$config_file"; then
      found=1
      echo "Verified MCP server '$server_name' in $config_file."
    fi
  done
  if (( found == 0 )); then
    echo "OpenCode did not write MCP server '$server_name' to $config_root/opencode.json(c)." >&2
    return 1
  fi
  list_output="$(opencode mcp list 2>&1 || true)"
  if [[ -n "$list_output" ]]; then
    echo 'OpenCode MCP status:'
    printf '%s\n' "$list_output"
  fi
  if ! printf '%s\n' "$list_output" | grep -q "$server_name"; then
    echo "The MCP entry exists in the WSL config, but OpenCode did not list '$server_name'. Restart OpenCode from this WSL profile and run /mcps again." >&2
    return 1
  fi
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
  local current_list f before after changed=0
  if [[ -f "$state_file" ]]; then
    if check_managed_config; then
      if ! set_legacy_protocol; then
        echo 'Could not apply the MCP compatibility protocol. No success was reported; review the OpenCode config and retry setup.' >&2
        return 1
      fi
      for f in opencode.json opencode.jsonc; do
        if [[ -n "$(state_value "AFTER_${f}")" && -f "$config_root/$f" ]]; then state_set "AFTER_${f}" "$(file_hash "$config_root/$f")"; fi
      done
      # Ensure the /llama-search command exists and is fresh.
      write_search_command
      state_set COMMAND_SHA256 "$(file_hash "$command_file")"
      verify_mcp_registration
      echo 'Web search is configured for this OpenCode profile using the compatible legacy MCP handshake.'
      return 0
    else
      # The config may differ only because the command file was never created.
      # If the MCP server entry is present, finish the setup instead of refusing.
      if grep -q "\"$server_name\"" "$config_root/opencode.json" "$config_root/opencode.jsonc" 2>/dev/null; then
        for f in opencode.json opencode.jsonc; do
          if [[ -f "$config_root/$f" ]]; then state_set "AFTER_$f" "$(file_hash "$config_root/$f")"; fi
        done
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
  current_list="$(opencode mcp list 2>/dev/null || true)"
  if [[ "$current_list" == *"$server_name"* ]]; then echo "An MCP server named $server_name already exists but is not managed by this app. It was left untouched." >&2; return 1; fi
  mkdir -p "$config_root"
  : > "$state_file"
  state_set APP_ID "$app_id"
  for f in opencode.json opencode.jsonc; do
    if [[ -f "$config_root/$f" ]]; then
      cp -p -- "$config_root/$f" "$config_root/.llama-cpp-docker-websearch-backup.$f"
      state_set "BEFORE_EXISTS_$f" true
      state_set "BEFORE_HASH_$f" "$(file_hash "$config_root/$f")"
    else state_set "BEFORE_EXISTS_$f" false; fi
  done
  echo 'Registering SearXNG as a global OpenCode MCP server...'
  if ! opencode mcp add "$server_name" --global --env SEARXNG_URL=http://searxng:8080 -- docker run --rm -i --network "$network_name" -e SEARXNG_URL "$mcp_image"; then
    echo 'OpenCode could not add the MCP server. Restoring config files changed during setup.' >&2
    for f in opencode.json opencode.jsonc; do
      if [[ "$(state_value "BEFORE_EXISTS_$f")" == true ]]; then cp -p -- "$config_root/.llama-cpp-docker-websearch-backup.$f" "$config_root/$f"; else rm -f -- "$config_root/$f"; fi
      rm -f -- "$config_root/.llama-cpp-docker-websearch-backup.$f"
    done
    rm -f -- "$state_file"
    return 1
  fi
  if ! set_legacy_protocol; then
    echo 'Could not set the MCP compatibility protocol. Restoring OpenCode config files changed during setup.' >&2
    for f in opencode.json opencode.jsonc; do
      if [[ "$(state_value "BEFORE_EXISTS_$f")" == true ]]; then cp -p -- "$config_root/.llama-cpp-docker-websearch-backup.$f" "$config_root/$f"; else rm -f -- "$config_root/$f"; fi
      rm -f -- "$config_root/.llama-cpp-docker-websearch-backup.$f"
    done
    rm -f -- "$state_file"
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
  printf 'Configured web search in this OpenCode profile.\n'
  printf 'Restart OpenCode and use /llama-search <question> to search explicitly.\n'
}
undo_search() {
  local f expected actual complete=1
  [[ -f "$state_file" ]] || { echo 'No app-managed SearXNG setup was found in this OpenCode profile.'; return 0; }
  [[ "$(state_value APP_ID)" == "$app_id" ]] || { echo 'The web-search ownership marker is invalid; no files were changed.' >&2; return 1; }
  if [[ -f "$command_file" ]]; then
    if grep -Fq "$marker" "$command_file" && [[ "$(file_hash "$command_file")" == "$(state_value COMMAND_SHA256)" ]]; then rm -- "$command_file"; echo 'Removed /llama-search.'
    else echo 'The search command changed after setup, so it was kept.'; complete=0; fi
  fi
  for f in opencode.json opencode.jsonc; do
    expected="$(state_value "AFTER_$f")"; [[ -n "$expected" ]] || continue
    if [[ -f "$config_root/$f" ]]; then actual="$(file_hash "$config_root/$f")"; else actual=missing; fi
    if [[ "$actual" != "$expected" ]]; then echo "OpenCode config $f changed after setup, so it was kept."; complete=0; continue; fi
    if [[ "$(state_value "BEFORE_EXISTS_$f")" == true ]]; then cp -p -- "$config_root/.llama-cpp-docker-websearch-backup.$f" "$config_root/$f"
    else rm -f -- "$config_root/$f"; fi
    rm -f -- "$config_root/.llama-cpp-docker-websearch-backup.$f"
  done
  if (( complete )); then rm -f -- "$state_file"; echo 'OpenCode web search setup was undone. SearXNG and its data were kept.'
  else echo 'Changed files were kept. Run Undo again after reviewing them.'; fi
}

case "${1:-}" in
  configure) configure_search ;;
  undo) undo_search ;;
  *) echo 'Usage: web-search-target.sh configure|undo' >&2; exit 2 ;;
esac
