#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  color_green=$'\033[32m'; color_yellow=$'\033[33m'; color_red=$'\033[31m'; color_cyan=$'\033[36m'; color_reset=$'\033[0m'
else
  color_green=''; color_yellow=''; color_red=''; color_cyan=''; color_reset=''
fi
startup_cancelled=0
status_row() {
  local label="$1" status="$2" details="$3" color="$color_yellow"
  case "$status" in RUNNING|AVAILABLE|DETECTED|INSTALLED|HEALTHY|COMPATIBLE|CUDA|cpu|cuda|installed) color="$color_green" ;; ERROR|UNAVAILABLE|MISSING|missing|INCOMPATIBLE|UNHEALTHY|STOPPED|NOT\ READY|NOT\ DETECTED) color="$color_red" ;; STARTING|NOT\ RUNNING) color="$color_yellow" ;; esac
  printf '| %-22s | %s%-16s%s | %-70.70s |\n' "$label" "$color" "$status" "$color_reset" "$details"
}
print_dashboard() {
  local driver_status gpu_details
  if [[ "$profile" == cuda ]]; then
    source_image_status=missing; prebuilt_image_status=missing
    docker image inspect local/llama-cpp:cuda >/dev/null 2>&1 && source_image_status=installed
    docker image inspect local/llama-cpp:cuda-prebuilt >/dev/null 2>&1 && prebuilt_image_status=installed
  else
    source_image_status=missing; prebuilt_image_status=missing
    docker image inspect local/llama-cpp:cpu >/dev/null 2>&1 && source_image_status=installed
    docker image inspect local/llama-cpp:cpu-prebuilt >/dev/null 2>&1 && prebuilt_image_status=installed
  fi
  if [[ "$profile" == cuda ]]; then
    [[ -n "$gpu_driver" ]] && driver_status=detected || driver_status=unknown
  else
    prebuilt_cuda_compat='NOT APPLICABLE'
    prebuilt_cuda_details='CPU backend does not need an NVIDIA driver'
  fi
  gpu_details="$gpu_names"
  [[ -n "$gpu_driver" ]] && gpu_details="$gpu_details; driver $gpu_driver"
  printf '\n%s+------------------------+------------------+------------------------------------------------------------------------+%s\n' "$color_cyan" "$color_reset"
  printf '%s| Startup check          | Status           | Details                                                                |%s\n' "$color_cyan" "$color_reset"
  printf '+------------------------+------------------+------------------------------------------------------------------------+\n'
  status_row 'Docker Engine' 'RUNNING' 'Docker daemon responds'
  status_row 'Docker Compose v2' 'AVAILABLE' 'Compose plugin is available'
  status_row 'NVIDIA GPU' "$gpu_status" "$gpu_details"
  status_row 'Docker GPU access' "$cuda_status" "$cuda_details"
  status_row 'llama.cpp service' "$service_status" "$service_details"
  status_row 'Backend selected' "$profile" "$backend_details"
  status_row 'Source image' "$source_image_status" 'local/llama-cpp for this backend'
  status_row 'Prebuilt image' "$prebuilt_image_status" 'local/llama-cpp prebuilt variant for this backend'
  if [[ "$profile" != cuda ]]; then status_row 'Prebuilt CUDA driver' "$prebuilt_cuda_compat" "$prebuilt_cuda_details"
  elif [[ -n "$gpu_driver" ]]; then status_row 'Prebuilt CUDA driver' "$prebuilt_cuda_compat" "$prebuilt_cuda_details"
  else status_row 'Prebuilt CUDA driver' 'UNKNOWN' 'NVIDIA driver version unavailable'; fi
  printf '+------------------------+------------------+------------------------------------------------------------------------+\n\n'
}
wait_for_ready() {
  local attempt=0 container_id state health recent_logs container_logs elapsed target_container="${1:-}" cancel_key progress_sse progress_event done_bytes total_bytes percent bar fill current_stage stage_value
  cancel_startup() {
    trap - INT
    printf '\n\n%s[ CANCELLED ]%s Stopping llama.cpp startup and the active model download.\n' "$color_yellow" "$color_reset"
    printf 'Downloaded files stay in ./models/downloaded; llama.cpp can resume incomplete downloads on the next start.\n'
    if [[ -n "$target_container" ]]; then docker stop --time 10 "$target_container" >/dev/null 2>&1 || true
    else "${compose[@]}" stop --timeout 10 llama >/dev/null 2>&1 || true; fi
    startup_cancelled=1
  }
  trap cancel_startup INT
  printf '\n%s[ STARTING ]%s llama.cpp will reuse cached model files and download only files that are missing.\n' "$color_yellow" "$color_reset"
  printf 'Press X at any time to cancel startup and stop the download. Ctrl+C also stops the container cleanly.\n'
  while (( attempt < 300 )); do
    if (( startup_cancelled )); then trap - INT; return 0; fi
    state=waiting
    health=starting
    if [[ -n "$target_container" ]]; then container_id="$(docker inspect --format='{{.Id}}' "$target_container" 2>/dev/null || true)"
    else container_id="$("${compose[@]}" ps -aq llama 2>/dev/null | head -n 1)"; fi
    if [[ -n "$container_id" ]]; then
      state="$(docker inspect --format='{{.State.Status}}' "$container_id" 2>/dev/null || true)"
      if [[ "$state" == exited || "$state" == dead || "$state" == restarting ]]; then
        printf '\nERROR: The llama container stopped during startup. Recent logs:\n' >&2
        container_logs="$("${compose[@]}" logs --tail=100 llama 2>&1 || true)"
        printf '%s\n' "$container_logs" >&2
        if printf '%s' "$container_logs" | grep -Eiq '403|401|restricted|authorized list|gated|access to model'; then
          printf '\n%sHUGGING FACE ACCESS REQUIRED%s\n' "$color_red" "$color_reset" >&2
          printf 'This model is restricted or requires an authorized Hugging Face account.\n' >&2
          printf 'Open the model URL shown in the logs, sign in, and request or accept access.\n' >&2
          printf 'After access is granted, choose option 10 to save an authorized Hugging Face token, then choose option 7 to select the model again.\n' >&2
          printf 'If you do not want to request access, choose another model in option 7.\n' >&2
        elif printf '%s' "$container_logs" | grep -Eiq '/Maya/'; then
          printf '\n%sMODEL SELECTION NEEDS ATTENTION%s\n' "$color_red" "$color_reset" >&2
          printf 'Hugging Face selected a Maya patch file. Maya files are not standalone GGUF models.\n' >&2
          printf 'Run option 7 and choose a standalone GGUF variant from the model file list.\n' >&2
          printf 'If that repository contains only Maya patch files, choose another repository or install its patch using the repository instructions.\n' >&2
        elif printf '%s' "$container_logs" | grep -Eiq 'invalid split file name'; then
          printf '\nThe selected GGUF split is not a valid model entry point. Choose the first shard (usually *00001-of-*) or another complete GGUF.\n' >&2
        fi
        return 1
      fi
      if [[ "$state" == running ]]; then
        health="$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null || true)"
        if [[ "$health" == healthy ]]; then ready_elapsed=$((attempt * 2)); trap - INT; return 0; fi
      fi
    fi
    if [[ -t 0 ]]; then
      cancel_key=''
      if IFS= read -r -s -n 1 -t 2 cancel_key && [[ "${cancel_key,,}" == x ]]; then cancel_startup; return 0; fi
    else sleep 2; fi
    ((attempt+=1))
    if (( attempt % 15 == 0 )); then
      elapsed=$((attempt * 2))
      printf '\n  Still starting after %d seconds. Container: %s. Server: %s.\n' "$elapsed" "${state:-waiting}" "${health:-initializing}"
    fi
    if (( attempt % 5 == 0 )) && [[ -n "$container_id" ]]; then
      recent_logs="$(docker logs --since 10s --tail 40 "$container_id" 2>&1 || true)"
      if [[ -n "$recent_logs" ]]; then
        printf '\n  %sSERVER ACTIVITY%s\n' "$color_cyan" "$color_reset"
        while IFS= read -r line; do
          if [[ "$line" == *'model loaded'* || "$line" == *'listening on'* ]]; then printf '  %s%s%s\n' "$color_green" "$line" "$color_reset"
          else printf '    %s\n' "$line"; fi
        done <<< "$recent_logs"
      fi
      progress_sse="$(docker exec "$container_id" curl -fsS --no-buffer --max-time 1 http://127.0.0.1:8080/models/sse 2>/dev/null || true)"
      progress_event="$(printf '%s\n' "$progress_sse" | grep -E '"event"[[:space:]]*:[[:space:]]*"download_progress"' | tail -n 1 || true)"
      if [[ -n "$progress_event" ]]; then
        done_bytes="$(printf '%s\n' "$progress_event" | grep -oE '"done"[[:space:]]*:[[:space:]]*[0-9]+' | awk -F: '{sum += $2} END {print sum+0}')"
        total_bytes="$(printf '%s\n' "$progress_event" | grep -oE '"total"[[:space:]]*:[[:space:]]*[0-9]+' | awk -F: '{sum += $2} END {print sum+0}')"
        if (( total_bytes > 0 )); then
          percent=$(( done_bytes * 100 / total_bytes )); (( percent > 100 )) && percent=100
          fill=$(( percent * 24 / 100 )); bar="$(printf '%*s' "$fill" '' | tr ' ' '#')$(printf '%*s' "$((24-fill))" '' | tr ' ' '.')"
          printf '  MODEL DOWNLOAD  [%s] %d%%  (%s / %s)\n' "$bar" "$percent" "$(awk -v n="$done_bytes" 'BEGIN {printf "%.1f GiB", n/1073741824}')" "$(awk -v n="$total_bytes" 'BEGIN {printf "%.1f GiB", n/1073741824}')"
        fi
      else
        progress_event="$(printf '%s\n' "$progress_sse" | grep -E '"status"[[:space:]]*:[[:space:]]*"loading"' | tail -n 1 || true)"
        if [[ -n "$progress_event" ]]; then
          current_stage="$(printf '%s\n' "$progress_event" | sed -nE 's/.*"current"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p')"
          stage_value="$(printf '%s\n' "$progress_event" | sed -nE 's/.*"value"[[:space:]]*:[[:space:]]*([0-9.]+).*/\1/p')"
          if [[ -n "$stage_value" ]]; then printf '  MODEL LOAD      %s%% %s\n' "$(awk -v n="$stage_value" 'BEGIN {printf "%.0f", n*100}')" "${current_stage:-model weights}"
          else printf '  MODEL LOAD      Download complete; loading model into memory.\n'; fi
        else printf '  MODEL STATUS    No download progress reported. llama.cpp may be loading cached files; missing files will show download progress here.\n'; fi
      fi
    fi
  done
  trap - INT
  printf '\nERROR: The container did not become healthy within 10 minutes. It may still be downloading/loading the model. Recent logs:\n' >&2
  "${compose[@]}" ps -a >&2 || true
  "${compose[@]}" logs --tail=100 llama >&2 || true
  return 1
}
print_ready() {
  local elapsed="$1" log_command="$2" elapsed_label binding port
  if (( elapsed >= 60 )); then elapsed_label="$((elapsed / 60))m $((elapsed % 60))s"; else elapsed_label="${elapsed}s"; fi
  port="$(docker inspect --format='{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>/dev/null || true)"
  [[ "$port" =~ ^[0-9]+$ ]] || port='not published'
  local width=78 title='LLAMA.CPP IS READY' left_padding right_padding
  local border="+$(printf '%*s' "$width" '' | tr ' ' '-')+"
  print_ready_row() {
    local remaining="$1" color="$2" piece cut
    while (( ${#remaining} > 76 )); do
      piece="${remaining:0:76}"
      cut="${piece% *}"
      [[ "$cut" == "$piece" || -z "$cut" ]] && cut="$piece"
      printf '%s| %-76s |%s\n' "$color" "$cut" "$color_reset"
      remaining="${remaining:${#cut}}"
      remaining="${remaining# }"
    done
    printf '%s| %-76s |%s\n' "$color" "$remaining" "$color_reset"
  }
  left_padding=$(( (width - ${#title}) / 2 ))
  right_padding=$(( width - ${#title} - left_padding ))
  printf '\n%s%s%s\n' "$color_green" "$border" "$color_reset"
  printf '%s|%*s%s%*s|%s\n' "$color_green" "$left_padding" '' "$title" "$right_padding" '' "$color_reset"
  printf '%s%s%s\n' "$color_green" "$border" "$color_reset"
  print_ready_row 'Service: running and healthy' "$color_green"
  if [[ "$port" == 'not published' ]]; then
    print_ready_row 'No host port is published for container port 8080.' "$color_yellow"
    print_ready_row 'Choose Restart service to recreate the container with its saved port mapping.' "$color_cyan"
  else
    print_ready_row "Port: host $port -> container 8080/tcp" "$color_reset"
    print_ready_row "Windows apps and browsers: http://localhost:$port" "$color_cyan"
    print_ready_row "WSL mirrored networking: http://localhost:$port" "$color_cyan"
    print_ready_row 'WSL2 default NAT: use the Windows host IP for the port.' "$color_reset"
    print_ready_row "HOST_IP=\$(ip route show | awk '/default/ {print \$3; exit}')" "$color_reset"
    print_ready_row "Then test: curl http://\$HOST_IP:$port/health" "$color_reset"
    print_ready_row "API base URL on Windows: http://localhost:$port/v1" "$color_cyan"
    print_ready_row "API base URL in WSL NAT: http://<Windows-host-IP>:$port/v1" "$color_cyan"
  fi
  print_ready_row 'OpenAI-compatible chat: POST /v1/chat/completions' "$color_reset"
  print_ready_row 'Health check: /health    Model list: /v1/models' "$color_reset"
  print_ready_row "Backend: $profile ($image_mode image)" "$color_reset"
  print_ready_row "Started: $elapsed_label" "$color_reset"
  print_ready_row "Logs: $log_command" "$color_reset"
  print_ready_row 'Stop: ./stop.sh' "$color_reset"
  printf '%s%s%s\n\n' "$color_green" "$border" "$color_reset"
}
print_existing_service() {
  local state="$1" health="$2" port="$3" image="$4" title status_color width=78
  local border title_left title_right
  if [[ "$state" != running ]]; then title='LLAMA.CPP IS STOPPED'; status_color="$color_yellow"
  elif [[ "$health" == healthy ]]; then title='LLAMA.CPP IS ALREADY RUNNING'; status_color="$color_green"
  elif [[ "$health" == starting ]]; then title='LLAMA.CPP IS STARTING'; status_color="$color_yellow"
  elif [[ "$health" == unhealthy ]]; then title='LLAMA.CPP NEEDS ATTENTION'; status_color="$color_red"
  else title='LLAMA.CPP IS RUNNING'; status_color="$color_green"; fi
  border="+$(printf '%*s' "$width" '' | tr ' ' '-')+"
  title_left=$(( (width - ${#title}) / 2 )); title_right=$(( width - ${#title} - title_left ))
  printf '\n%s%s%s\n' "$status_color" "$border" "$color_reset"
  printf '%s|%*s%s%*s|%s\n' "$status_color" "$title_left" '' "$title" "$title_right" '' "$color_reset"
  printf '%s%s%s\n' "$status_color" "$border" "$color_reset"
  if [[ "$state" != running ]]; then
    box_row 'Service: stopped. The installed container is ready to start.' "$color_yellow"
    box_row "Container image: $image" "$color_reset"
    box_row "Configured port: host $port -> container 8080/tcp" "$color_reset"
    box_row 'Next step: return to the main menu and choose 1. Start service.' "$color_cyan"
    box_row 'Downloaded and local models under ./models are preserved.' "$color_reset"
    printf '%s%s%s\n\n' "$status_color" "$border" "$color_reset"
    return 0
  fi
  if [[ "$health" == healthy ]]; then box_row 'Status: running and healthy' "$color_green"
  elif [[ "$health" == starting ]]; then box_row 'Status: running; model is still loading' "$color_yellow"
  elif [[ "$health" == unhealthy ]]; then box_row "Status: container is $state; health is $health" "$color_red"
  else box_row "Status: container is $state; health check is unavailable" "$color_yellow"; fi
  box_row "Container image: $image" "$color_reset"
  if [[ "$port" == 'not published' ]]; then
    box_row 'No host port is published for container port 8080.' "$color_yellow"
    box_row 'Choose Restart service to recreate the container with its saved port mapping.' "$color_cyan"
  else
    box_row "Port: host $port -> container 8080/tcp" "$color_reset"
    box_row "Windows apps: http://localhost:$port" "$color_cyan"
    box_row "WSL mirrored mode: http://localhost:$port" "$color_cyan"
    box_row 'WSL2 default NAT: run this in WSL to find the Windows host IP:' "$color_reset"
    box_row "HOST_IP=\$(ip route show | awk '/default/ {print \$3; exit}')" "$color_reset"
    box_row "Then test: curl http://\$HOST_IP:$port/health" "$color_reset"
    box_row "API base URL (Windows): http://localhost:$port/v1" "$color_reset"
    box_row "API base URL (WSL NAT): http://<Windows-host-IP>:$port/v1" "$color_reset"
  fi
  box_row 'OpenAI-compatible chat: POST /v1/chat/completions' "$color_reset"
  box_row 'Health check: /health    Model list: /v1/models' "$color_reset"
  box_row 'Live logs: docker logs -f llama-cpp' "$color_reset"
  box_row 'Stop: stop.bat on Windows, ./stop.sh on Linux or WSL' "$color_reset"
  printf '%s%s%s\n\n' "$status_color" "$border" "$color_reset"
  if [[ "$health" == unhealthy ]]; then
    printf 'Recent container logs:\n'
    docker logs --tail 40 llama-cpp 2>&1 || true
    printf '\n'
  fi
}
box_row() {
  local remaining="$1" color="$2" piece cut width=78
  while (( ${#remaining} > 76 )); do
    piece="${remaining:0:76}"
    cut="${piece% *}"
    [[ "$cut" == "$piece" || -z "$cut" ]] && cut="$piece"
    printf '%s| %-76s |%s\n' "$color" "$cut" "$color_reset"
    remaining="${remaining:${#cut}}"; remaining="${remaining# }"
  done
  printf '%s| %-76s |%s\n' "$color" "$remaining" "$color_reset"
}
port_in_use() {
  local candidate="$1"
  if docker ps --filter "publish=$candidate" --format '{{.Names}}' 2>/dev/null | grep -qv '^llama-cpp$'; then return 0; fi
  if [[ "$existing_container_state" == running && "$existing_container_port" == "$candidate" ]]; then return 1; fi
  if command -v ss >/dev/null 2>&1; then
    ss -H -ltn "sport = :$candidate" 2>/dev/null | grep -q . && return 0
  elif command -v netstat >/dev/null 2>&1; then
    netstat -lnt 2>/dev/null | awk -v port=":$candidate" '$4 ~ (port "$" ) { found=1 } END { exit !found }' && return 0
  fi
  return 1
}
save_port_to_env() {
  local port="$1" tmp=".env.llama-$$.tmp"
  awk -v port="$port" '
    BEGIN { written=0 }
    /^[[:space:]]*LLAMA_PORT[[:space:]]*=/ {
      if (!written) { print "LLAMA_PORT=" port; written=1 }
      next
    }
    { print }
    END { if (!written) print "LLAMA_PORT=" port }
  ' .env > "$tmp" && mv -- "$tmp" .env || fail 'Could not save the selected port in .env.'
}
save_setting_to_env() {
  local key="$1" value="$2" tmp=".env.setting-$$.tmp"
  awk -v key="$key" -v value="$value" '
    BEGIN { written=0; pattern="^[[:space:]]*" key "[[:space:]]*=" }
    $0 ~ pattern {
      if (!written) { print key "=" value; written=1 }
      next
    }
    { print }
    END { if (!written) print key "=" value }
  ' .env > "$tmp" && mv -- "$tmp" .env || fail "Could not save $key in .env."
}
save_model_to_env() {
  local model="$1" escaped_model tmp=".env.model-$$.tmp"
  escaped_model="$(printf '%s' "$model" | sed 's/\\/\\\\/g; s/"/\\"/g')"
  awk -v model="$escaped_model" '
    BEGIN { written=0 }
    /^[[:space:]]*LLAMA_MODEL[[:space:]]*=/ {
      if (!written) { print "LLAMA_MODEL=\"" model "\""; written=1 }
      next
    }
    { print }
    END { if (!written) print "LLAMA_MODEL=\"" model "\"" }
  ' .env > "$tmp" && mv -- "$tmp" .env || fail 'Could not save the selected model in .env.'
}
model_is_cached() {
  local model_id="$1" repo cache_dir cache_prefix root
  repo="${model_id%%:*}"
  cache_dir="models--${repo//\//--}"
  cache_prefix="${repo//\//_}_"
  for root in models/downloaded/llama.cpp cache/llama.cpp; do
    if find "$root" -maxdepth 1 -type f -iname "${cache_prefix}*.gguf" -print -quit 2>/dev/null | grep -q .; then return 0; fi
  done
  for root in models/downloaded/huggingface/hub cache/huggingface/hub; do
    if [[ -d "$root/$cache_dir/snapshots" ]] && find "$root/$cache_dir/snapshots" -iname '*.gguf' -print -quit 2>/dev/null | grep -q .; then return 0; fi
  done
  return 1
}
select_model() {
  local configured_model model cache_repo cache_dir model_cached=0 choice default_choice local_model selected_hf_file router_mode
  local_models=()
  selected_hf_file=''
  while IFS= read -r local_model; do local_models+=("$local_model"); done < <({ find models/manual -type f -iname '*.gguf' ! -iname 'mmproj*' 2>/dev/null; find models -maxdepth 1 -type f -iname '*.gguf' ! -iname 'mmproj*' 2>/dev/null; } | sort)
  configured_model="${LLAMA_MODEL:-}"
  router_mode="$(sed -n 's/^[[:space:]]*LLAMA_ROUTER_MODE[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  if [[ -z "$configured_model" ]]; then
    configured_model="$(grep -E '^[[:space:]]*LLAMA_MODEL[[:space:]]*=' .env | tail -n 1 | sed -E 's/^[^=]*=//; s/^[[:space:]]*//; s/[[:space:]]*$//')"
    if [[ "$configured_model" == \"*\" ]]; then configured_model="${configured_model:1:${#configured_model}-2}"
    elif [[ "$configured_model" == \'*\' ]]; then configured_model="${configured_model:1:${#configured_model}-2}"; fi
  fi
  model="$configured_model"
  [[ -n "$model" ]] || model='mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF'
  local suggested_deepseek='mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF:Q4_K_M'
  local suggested_vision='noctrex/Huihui-Qwen3-VL-8B-Instruct-abliterated-GGUF:Q4_K_M'
  local suggested_deepseek_status suggested_vision_status
  if model_is_cached "$suggested_deepseek"; then suggested_deepseek_status='cached locally'
  else suggested_deepseek_status='download required, about 1.2 GB'; fi
  if model_is_cached "$suggested_vision"; then suggested_vision_status='cached locally'
  else suggested_vision_status='download required, about 5.8 GB with vision projector'; fi
  if [[ "${model,,}" == *.gguf ]]; then
    model_path="${model#/models/}"
    model_path="${model_path#models/}"
    [[ -f "models/$model_path" ]] && model_cached=1
  elif model_is_cached "$model"; then model_cached=1; fi
  if [[ ! -t 0 ]]; then
    if [[ -z "$configured_model" ]]; then
      fail 'No model is configured. Run start.sh in a terminal to choose one, or set LLAMA_MODEL in .env.'
    fi
    export LLAMA_MODEL="$configured_model"
    printf 'Using configured model %s in non-interactive mode.\n' "$LLAMA_MODEL"
    return 0
  fi
  printf '\n%sModel setup%s\n' "$color_cyan" "$color_reset"
  printf '%sModel files can take significant time and disk space to download.%s\n' "$color_yellow" "$color_reset"
  printf 'Downloaded models go in ./models/downloaded. Add your own GGUF files to ./models/manual.\n'
  if [[ "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]]; then printf '%sRouter mode will stay enabled. The selected model will download into the router cache and become available automatically.%s\n' "$color_cyan" "$color_reset"; fi
  printf '%sSuggested models:%s\n' "$color_cyan" "$color_reset"
  printf '  1. DeepSeek R1 Distill Qwen 1.5B Abliterated, text, Q4_K_M [%s]\n     %s\n' "$suggested_deepseek_status" "$suggested_deepseek"
  printf '  2. Huihui Qwen3 VL 8B Abliterated, image + text, Q4_K_M [%s]\n     %s\n' "$suggested_vision_status" "$suggested_vision"
  configured_choice=''; custom_choice=3; local_choice=4; defer_choice=5
  if [[ -n "$configured_model" ]]; then
    if (( model_cached )); then printf '%sConfigured model: %s [cached locally]\n' "$color_green" "$configured_model"
    else printf '%sConfigured model: %s [not cached; selecting it downloads model files]\n' "$color_yellow" "$configured_model"; fi
    configured_choice=3; custom_choice=4; local_choice=5; defer_choice=6
    printf '  %s. Use the currently configured model\n' "$configured_choice"
    default_choice="$defer_choice"
    (( model_cached )) && default_choice="$configured_choice"
  else
    default_choice="$defer_choice"
    if (( model_cached )); then default_choice=1; fi
  fi
  printf '  %s. Enter a different Hugging Face model\n' "$custom_choice"
  if ((${#local_models[@]})); then printf '  %s. Use a local GGUF file [available]\n' "$local_choice"
  else printf '  %s. Use a local GGUF file [none found in ./models/manual]\n' "$local_choice"; fi
  printf '  %s. Defer model setup and exit without starting\n' "$defer_choice"
  read -r -p "Choose [1-$defer_choice] (default $default_choice): " choice
  choice="${choice:-$default_choice}"
  case "$choice" in
    1) model="$suggested_deepseek" ;;
    2) model="$suggested_vision" ;;
    "$configured_choice") [[ -n "$configured_choice" ]] && model="$configured_model" ;;
    "$custom_choice")
      read -r -p 'Hugging Face model repo (user/model or user/model:quantization): ' model
      [[ "$model" =~ ^[^/[:space:]]+/[^/[:space:]]+(:[^/[:space:]]+)?$ ]] || fail 'Enter a model repo in the form user/model or user/model:quantization.'
      if [[ "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ && "$model" != *:* ]]; then
        read -r -p 'Router download quantization tag [Q4_K_M]: ' quant_tag
        model="$model:${quant_tag:-Q4_K_M}"
      elif [[ "${model,,}" != huihui-ai/huihui-deepseek-v4.1-flash-1017-abliterated-gguf* && "$model" != *:* ]]; then
        select_hf_variant "$model" || fail 'Model selection cancelled. No model was changed or started.'
      fi
      ;;
    "$local_choice")
      ((${#local_models[@]})) || fail 'No local GGUF files found. Add one to ./models/manual, then run start.sh again.'
      for i in "${!local_models[@]}"; do printf '  %d. %s\n' "$((i+1))" "${local_models[$i]#models/}"; done
      read -r -p 'Select a local model number: ' choice
      [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#local_models[@]} )) || fail 'Choose a number from the listed local models.'
      model="${local_models[$((choice-1))]}"
      ;;
    "$defer_choice") printf 'Model setup deferred. No model will be downloaded and no server was started.\nRun ./start.sh again when you are ready to choose a model.\n'; exit 0 ;;
    *) fail "Choose a number from 1 to $defer_choice." ;;
  esac
  if [[ ! "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ && "${model,,}" == huihui-ai/huihui-deepseek-v4.1-flash-1017-abliterated-gguf* ]]; then
    printf '\n%sThis repository contains Maya patch files that llama.cpp cannot load by themselves.%s\n' "$color_yellow" "$color_reset"
    printf 'Select a standalone GGUF variant from the repository file list.\n'
    local model_base="${model%%:*}"; select_hf_variant "$model_base" || fail 'Model selection cancelled. No model was changed or started.'
    if [[ -n "$selected_hf_file" ]]; then model="$model_base"
    fi
  fi
  save_model_to_env "$model"
  if [[ "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]]; then selected_hf_file=''; fi
  save_setting_to_env LLAMA_ARG_HF_FILE "$selected_hf_file"
  export LLAMA_ARG_HF_FILE="$selected_hf_file"
  export LLAMA_MODEL="$model"
  if [[ "${model,,}" == *.gguf ]]; then printf '%sUsing local model: %s%s\n' "$color_green" "$model" "$color_reset"
  elif model_is_cached "$model"; then printf '%sUsing downloaded model: %s%s\n' "$color_green" "$model" "$color_reset"
  elif [[ "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]]; then printf '%sSelected model: %s%s\nIt will download into ./models/downloaded now, then appear in the router model list.\n' "$color_cyan" "$model" "$color_reset"
  else printf '%sSelected model: %s%s\nModel files will download during the first server start.\n' "$color_cyan" "$model" "$color_reset"; fi
}
select_hf_variant() {
  local repo="$1" api_file json_file rows_file curl_config selected token line_number selected_variant selected_size selected_parts selected_size_label
  command -v curl >/dev/null 2>&1 || { printf 'curl is required to list Hugging Face model files.\n'; return 1; }
  command -v python3 >/dev/null 2>&1 || { printf 'Python 3 is required to read the Hugging Face model list.\n'; return 1; }
  api_file="https://huggingface.co/api/models/${repo}/tree/main?recursive=true&expand=true"
  json_file="$(mktemp)" || fail 'Unable to create a temporary model list file.'
  rows_file="$(mktemp)" || fail 'Unable to create a temporary variant list file.'
  curl_config="$(mktemp)" || fail 'Unable to create a temporary Hugging Face request config.'
  chmod 600 "$curl_config"
  token="$(sed -n 's/^[[:space:]]*HF_TOKEN[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1 | tr -d '\r\"' | sed "s/^'//;s/'$//")"
  if [[ -n "$token" ]]; then printf 'header = "Authorization: Bearer %s"\n' "$token" > "$curl_config"; fi
  printf '\n%sAvailable standalone GGUF variants for %s%s\n' "$color_cyan" "$repo" "$color_reset"
  if ! curl -fsSL --max-time 30 --config "$curl_config" "$api_file" -o "$json_file"; then
    rm -f -- "$json_file" "$rows_file" "$curl_config"
    printf 'Could not retrieve the Hugging Face file list.\n'
    read -r -p 'Enter a quantization tag (for example Q4_K_M), or press Enter to cancel: ' selected
    [[ -n "$selected" ]] || return 1
    model="$repo:$selected"; return 0
  fi
  rm -f -- "$curl_config"; unset token
  if ! python3 - "$repo" "$json_file" "$rows_file" <<'PY'
import json, sys, re
try:
    repo=sys.argv[1]
    data=json.load(open(sys.argv[2], encoding='utf-8'))
    if isinstance(data,dict):
        raw_paths=data.get('path',[]); raw_sizes=data.get('size',[])
        raw_paths=raw_paths if isinstance(raw_paths,list) else [raw_paths]
        raw_sizes=raw_sizes if isinstance(raw_sizes,list) else [raw_sizes]
        records=[{'path':path,'size':raw_sizes[i] if i<len(raw_sizes) else 0} for i,path in enumerate(raw_paths)]
    else: records=data
    entries={}
    for item in records:
        if not isinstance(item,dict): continue
        paths=item.get('path',''); sizes=item.get('size',0)
        paths=paths if isinstance(paths,list) else [paths]
        sizes=sizes if isinstance(sizes,list) else [sizes]
        for i,path in enumerate(paths):
            try: size=int(sizes[i] if i<len(sizes) else 0)
            except (TypeError,ValueError): size=0
            entries[path]=size
    known=repo.lower()=='huihui-ai/huihui-deepseek-v4.1-flash-1017-abliterated-gguf'
    grouped={}
    for path,size in entries.items():
        low=path.lower()
        parts=path.split('/')
        if not low.endswith('.gguf') or 'mmproj' in low: continue
        if any(part.lower() in ('maya','strata','unsloth') or part.lower().startswith('patch') for part in parts[:-1]): continue
        if known and (len(parts)<2 or parts[0] not in ('UD-IQ1_M','UD-IQ1_S')): continue
        shard=re.search(r'-(\d{5})-of-(\d{5})\.gguf$',path,re.I)
        if shard and shard.group(1)!='00001': continue
        total=1
        if shard:
            total=int(shard.group(2))
            stem=path[:-len(shard.group(0))]
            pattern=re.compile(re.escape(stem)+r'-\d{5}-of-'+str(total)+r'\.gguf$',re.I)
            matches=[(name,value) for name,value in entries.items() if pattern.fullmatch(name)]
            if len(matches)!=total: continue
            size=sum(value for _,value in matches)
            name=parts[0] if known else stem.split('/')[-1]
        else:
            name=path.rsplit('/',1)[-1][:-5]
        grouped[name]=(path,size,total)
    rows=sorted(grouped.items(), key=lambda item: (0 if item[0]=='UD-IQ1_S' else 1 if item[0]=='UD-IQ1_M' else 2,item[0].lower()))
    if not rows:
        print('No complete standalone GGUF model files were found. Patch folders, projector files, and incomplete split models cannot be started directly.')
        sys.exit(4)
    with open(sys.argv[3], 'w', encoding='utf-8') as out:
        for name,(path,size,parts) in rows[:80]: out.write(f'{name}\t{path}\t{size}\t{parts}\n')
    print('MODEL VARIANTS')
    print('  Repository: '+repo)
    print('  Complete models only. Patch files and auxiliary projectors are excluded.')
    print('')
    print(f"  {'No.':>3}  {'MODEL VARIANT':<34} {'DOWNLOAD SIZE':>13} {'FILES':>8}")
    print(f"  {'---':>3}  {'-'*34} {'-'*13} {'-'*8}")
    for i,(variant,(path,size,parts)) in enumerate(rows[:80],1):
        name=variant if known else path.rsplit('/',1)[-1][:-5]
        amount=f'{size/1024**3:.1f} GB' if size >= 1024**3 else (f'{size/1024**2:.0f} MB' if size else 'unknown')
        count=f'{parts} parts' if parts>1 else '1 file'
        print(f'  {i:3}. {name:<34.34} {amount:>13} {count:>8}')
    if known:
        print('')
        print('  This repository has one model family with quantization choices, not different parameter counts.')
        print('  UD-IQ1_S is smaller; UD-IQ1_M is larger. Both require hundreds of GB of disk space.')
        print('  Choose a different repository in the previous menu for a different model size. Patch variants need manual steps.')
    print('')
except Exception as e:
    print(f'Could not read the Hugging Face file list: {e}')
    sys.exit(5)
PY
  then rm -f -- "$json_file" "$rows_file"; return 1; fi
  rm -f -- "$json_file"
  printf 'Split models are listed once with their combined size.\n'
  printf '  0. Cancel and return to model setup\n'
  read -r -p 'Choose a model number, enter another quantization tag, or enter 0 to cancel: ' selected
  if [[ -z "$selected" || "$selected" == 0 ]]; then rm -f -- "$rows_file"; return 1; fi
  if [[ "$selected" =~ ^[0-9]+$ ]]; then
    line_number="$selected"
    IFS=$'\t' read -r selected_variant selected_hf_file selected_size selected_parts < <(sed -n "${line_number}p" "$rows_file")
    rm -f -- "$rows_file"
    [[ -n "$selected_hf_file" ]] || { printf 'That file selection was invalid; no model was selected.\n'; return 1; }
    model="$repo"
    if (( selected_size >= 1073741824 )); then selected_size_label="$(awk -v b="$selected_size" 'BEGIN {printf "%.1f GB", b/1073741824}')"
    else selected_size_label="$(awk -v b="$selected_size" 'BEGIN {printf "%.0f MB", b/1048576}')"; fi
    printf 'Selected model: %s; %s total across %s file(s).\n' "$selected_variant" "$selected_size_label" "$selected_parts"
  else
    rm -f -- "$rows_file"
    model="$repo:$selected"
  fi
}
merge_model_tree() {
  local source="$1" destination="$2" child target
  while IFS= read -r -d '' child; do
    target="$destination/${child##*/}"
    if [[ ! -e "$target" && ! -L "$target" ]]; then mv -- "$child" "$target" || return 1
    elif [[ -d "$child" && -d "$target" ]]; then merge_model_tree "$child" "$target" || return 1
    elif [[ -L "$child" && -L "$target" && "$(readlink -- "$child")" == "$(readlink -- "$target")" ]]; then rm -- "$child"
    elif [[ -f "$child" && -f "$target" ]] && cmp -s -- "$child" "$target"; then rm -- "$child"
    else printf 'Kept conflicting legacy model-cache item in %s; it was not overwritten.\n' "$child"; fi
  done < <(find "$source" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
  rmdir -- "$source" 2>/dev/null || true
}
prepare_model_folders() {
  local legacy target
  mkdir -p models/manual models/downloaded/llama.cpp models/downloaded/huggingface || fail 'Unable to create the model folders.'
  if { [[ -d cache/llama.cpp ]] || [[ -d cache/huggingface ]]; } && [[ "$(docker inspect --format='{{.State.Running}}' llama-cpp 2>/dev/null || true)" == true ]]; then
    printf 'Stopping llama.cpp briefly to organize existing downloads under ./models...\n'
    docker stop --time 10 llama-cpp >/dev/null || fail 'Could not stop llama.cpp before moving its model cache.'
  fi
  for legacy in cache/llama.cpp cache/huggingface; do
    [[ -d "$legacy" ]] || continue
    if [[ "$legacy" == cache/llama.cpp ]]; then target=models/downloaded/llama.cpp; else target=models/downloaded/huggingface; fi
    if [[ ! -e "$target" || -z "$(find "$target" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]]; then
      rmdir "$target" 2>/dev/null || true
      mv -- "$legacy" "$target" || fail "Could not move existing model downloads from $legacy into $target."
      mkdir -p "$(dirname "$legacy")"
      printf 'Moved existing model downloads from %s to %s.\n' "$legacy" "$target"
    else
      merge_model_tree "$legacy" "$target" || fail "Could not merge model downloads from $legacy into $target."
      [[ -d "$legacy" ]] && printf 'Some conflicting files remain under %s and were kept as a safety copy.\n' "$legacy"
      printf 'Moved available model downloads from %s into %s.\n' "$legacy" "$target"
    fi
  done
  rmdir cache 2>/dev/null || true
}
start_compose_with_port() {
  local operation="${1:-install}" port_from_environment=0 port_line starting_port candidate attempt attempt_log compose_status failure_text next_port
  local configured_ctx configured_context_shift saved_hf_token configured_router_mode configured_models_max
  prepare_model_folders
  configured_ctx="$(sed -n 's/^[[:space:]]*LLAMA_CTX[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  configured_context_shift="$(sed -n 's/^[[:space:]]*LLAMA_CONTEXT_SHIFT[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  saved_hf_token="$(sed -n 's/^[[:space:]]*HF_TOKEN[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1 | tr -d '\r' | sed -E 's/^"(.*)"$/\1/; s/^\x27(.*)\x27$/\1/')"
  configured_router_mode="$(sed -n 's/^[[:space:]]*LLAMA_ROUTER_MODE[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  configured_models_max="$(sed -n 's/^[[:space:]]*LLAMA_MODELS_MAX[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  [[ "$configured_ctx" =~ ^[0-9]+$ ]] || configured_ctx=8192
  [[ -n "$configured_context_shift" ]] || configured_context_shift=false
  export LLAMA_CTX="$configured_ctx" LLAMA_CONTEXT_SHIFT="$configured_context_shift"
  if [[ -n "$saved_hf_token" ]]; then export HF_TOKEN="$saved_hf_token"; else export HF_TOKEN="${HF_TOKEN:-}"; fi
  export LLAMA_ROUTER_MODE="${configured_router_mode:-false}" LLAMA_MODELS_MAX="${configured_models_max:-1}"
  if [[ -n "${LLAMA_PORT:-}" ]]; then
    starting_port="$LLAMA_PORT"
    port_from_environment=1
  else
    port_line="$(grep -E '^[[:space:]]*LLAMA_PORT[[:space:]]*=' .env | tail -n 1 || true)"
    starting_port="$(printf '%s' "$port_line" | sed -E 's/^[^=]*=//' | sed 's/#.*//' | tr -d '[:space:]\"' | tr -d "'")"
    [[ -n "$starting_port" ]] || starting_port=8080
  fi
  [[ "$starting_port" =~ ^[0-9]+$ ]] || fail "LLAMA_PORT must be a number from 1 to 65535. Current value: $starting_port"
  starting_port=$((10#$starting_port))
  (( starting_port >= 1 && starting_port <= 65535 )) || fail "LLAMA_PORT must be between 1 and 65535. Current value: $starting_port"
  attempt_log="$(mktemp)" || fail 'Unable to create a temporary Docker log file.'
  for (( attempt=0; attempt<25; attempt++ )); do
    candidate=$(( (starting_port - 1 + attempt) % 65535 + 1 ))
    next_port=$(( candidate % 65535 + 1 ))
    if port_in_use "$candidate"; then
      printf '%sPort %s is already in use. Trying port %s...%s\n' "$color_yellow" "$candidate" "$next_port" "$color_reset"
      continue
    fi
    export LLAMA_PORT="$candidate"
    if (( candidate == starting_port )); then printf 'Starting llama.cpp on host port %s...\n' "$candidate"
    else printf '%sTrying host port %s...%s\n' "$color_cyan" "$candidate" "$color_reset"; fi
    : > "$attempt_log"
    if [[ "$operation" == installed ]]; then
      if "${compose[@]}" up -d --no-build --force-recreate 2>&1 | tee "$attempt_log"; then compose_status=0; else compose_status="${PIPESTATUS[0]}"; fi
    elif "${compose[@]}" up -d --build --force-recreate 2>&1 | tee "$attempt_log"; then
      compose_status=0
    else
      compose_status="${PIPESTATUS[0]}"
    fi
    if (( compose_status == 0 )); then
      if (( candidate != starting_port )); then
        if (( port_from_environment )); then
          printf 'Using host port %s for this start. The LLAMA_PORT environment variable overrides .env.\n' "$candidate"
        else
          save_port_to_env "$candidate"
          printf '%sPort %s is now saved in .env for future starts.%s\n' "$color_green" "$candidate" "$color_reset"
        fi
      fi
      rm -f -- "$attempt_log"
      return 0
    fi
    failure_text="$(cat -- "$attempt_log")"
    if printf '%s' "$failure_text" | grep -Eiq 'port is already allocated|address already in use|ports are not available|failed to bind host port|only one usage of each socket address|forbidden by its access permissions'; then
      printf '%sDocker could not bind host port %s. Trying port %s...%s\n' "$color_yellow" "$candidate" "$next_port" "$color_reset"
      continue
    fi
    rm -f -- "$attempt_log"
    fail "Docker could not start llama.cpp on host port $candidate (exit code $compose_status). See the Docker output above."
  done
  rm -f -- "$attempt_log"
  fail "Could not find an available host port after 25 attempts starting at $starting_port. Set LLAMA_PORT in .env to a free port."
}
print_main_menu() {
  local service_summary configured_model configured_ctx configured_shift token_status
  configured_model="$(sed -n 's/^[[:space:]]*LLAMA_MODEL[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1 | sed -E 's/^"(.*)"$/\1/; s/^\x27(.*)\x27$/\1/')"
  configured_ctx="$(sed -n 's/^[[:space:]]*LLAMA_CTX[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1)"
  configured_shift="$(sed -n 's/^[[:space:]]*LLAMA_CONTEXT_SHIFT[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1)"
  [[ "$configured_ctx" =~ ^[0-9]+$ ]] || configured_ctx=8192
  [[ "$configured_shift" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]] && configured_shift=ON || configured_shift=OFF
  case "$existing_container_state" in
    running)
      if [[ "$existing_container_health" == healthy ]]; then service_summary="RUNNING and healthy on port $existing_container_port"
      else service_summary="RUNNING; health is $existing_container_health on port $existing_container_port"; fi ;;
    exited|created) service_summary="STOPPED; choose 1 to start the installed container (port $existing_container_port)" ;;
    *)
      if [[ -f .backend || -f .image-mode ]]; then service_summary='NOT RUNNING; choose 1 to start the saved installation'
      else service_summary='NOT INSTALLED; choose 4 to install llama.cpp'; fi ;;
  esac
  printf '\n%s============================================================%s\n' "$color_cyan" "$color_reset"
  printf '%s                    LLAMA.CPP MANAGER%s\n' "$color_cyan" "$color_reset"
  printf '%s============================================================%s\n' "$color_cyan" "$color_reset"
  printf 'Service: %s\n' "$service_summary"
  if [[ -n "$configured_model" ]]; then printf '%sConfigured model: %s%s\n' "$color_cyan" "$configured_model" "$color_reset"
  else printf '%sConfigured model: none (use option 7 to choose one)%s\n' "$color_yellow" "$color_reset"; fi
  printf 'Context window: %s tokens | Context shifting: %s\n' "$configured_ctx" "$configured_shift"
  printf '\n%sSERVICE AND ACCESS%s\n' "$color_cyan" "$color_reset"
  printf '  1. Start service / show its address\n'
  printf '  2. Stop service\n'
  printf '  3. Restart service\n'
  printf '  4. Show status and connection instructions\n'
  printf '\n%sINSTALLATION%s\n' "$color_cyan" "$color_reset"
  printf '  5. Install or reinstall llama.cpp\n'
  printf '  6. Uninstall llama.cpp images and container (keeps all files under models/)\n'
  printf '\n%sMODELS%s\n' "$color_cyan" "$color_reset"
  printf '  7. Add or switch model (downloads if needed and starts the service)\n'
  printf '\n%sCONFIGURATION%s\n' "$color_cyan" "$color_reset"
  printf '  8. Configure context window and context shifting\n'
  printf '\n%sMODEL CACHE%s\n' "$color_cyan" "$color_reset"
  printf '  9. List or delete downloaded models\n'
  printf '\n%sHUGGING FACE%s\n' "$color_cyan" "$color_reset"
  token_status="$(sed -n 's/^[[:space:]]*HF_TOKEN[[:space:]]*=[[:space:]]*//p' .env 2>/dev/null | tail -n 1)"
  if [[ -n "$token_status" ]]; then printf '%sToken: saved (hidden)%s\n' "$color_green" "$color_reset"; else printf '%sToken: not set%s\n' "$color_yellow" "$color_reset"; fi
  printf '  10. Set or remove Hugging Face token\n'
  printf '\n%sOPENCODE%s\n' "$color_cyan" "$color_reset"
  printf '  11. Configure or undo OpenCode connection\n'
  printf '\n%sWEB SEARCH%s\n' "$color_cyan" "$color_reset"
  printf '  12. Configure OpenCode web search (SearXNG)\n'
  printf '\n%sQ. Quit%s\n' "$color_cyan" "$color_reset"
}
menu_hf_token() {
  local token confirm
  [[ -f .env ]] || cp .env.example .env || fail 'Could not create .env.'
  printf '\n%sHUGGING FACE ACCESS TOKEN%s\n' "$color_cyan" "$color_reset"
  printf 'The token is saved in .env, excluded from Git, and never displayed.\n'
  if [[ -n "$(sed -n 's/^[[:space:]]*HF_TOKEN[[:space:]]*=[[:space:]]*//p' .env | tail -n 1)" ]]; then
    read -r -p 'A token is already saved. Replace it, remove it, or cancel? [R/D/C] ' confirm
    case "${confirm,,}" in d) save_setting_to_env HF_TOKEN ''; printf 'Token removed from .env.\n'; return ;; r) ;; *) printf 'No changes made.\n'; return ;; esac
  fi
  read -r -s -p 'Paste Hugging Face token (input hidden): ' token; printf '\n'
  [[ -n "$token" ]] || { printf 'No token entered; no changes made.\n'; return; }
  [[ "$token" =~ ^[A-Za-z0-9._-]+$ ]] || fail 'Token contains characters that cannot be safely stored in the Compose .env file.'
  save_setting_to_env HF_TOKEN "$token"
  unset token
  printf '%sToken saved in .env. It will be passed to llama.cpp for gated model downloads.%s\n' "$color_green" "$color_reset"
}
menu_model_cache() {
  local -a cache_paths=() cache_names=() cache_sizes=()
  local path name bytes total choice item rootpath
  if [[ "$(docker inspect --format='{{.State.Running}}' llama-cpp 2>/dev/null || true)" == true ]]; then
    printf '%sStop llama.cpp before deleting cached model files.%s\n' "$color_yellow" "$color_reset"; return
  fi
  while IFS= read -r path; do
    [[ -d "$path" && ! -L "$path" ]] || continue
    name="${path##*/}"; name="${name#models--}"; name="${name//--//}"
    bytes="$(du -sb -- "$path" 2>/dev/null | awk '{print $1}')"; bytes="${bytes:-0}"
    cache_paths+=("$path"); cache_names+=("$name"); cache_sizes+=("$bytes")
  done < <({ find models/downloaded/huggingface/hub cache/huggingface/hub -mindepth 1 -maxdepth 1 -type d -name 'models--*' -print 2>/dev/null; } | sort)
  while IFS= read -r path; do
    [[ -f "$path" && ! -L "$path" ]] || continue
    name="${path##*/}"; bytes="$(stat -c '%s' -- "$path" 2>/dev/null || stat -f '%z' -- "$path" 2>/dev/null || echo 0)"
    cache_paths+=("$path"); cache_names+=("$name"); cache_sizes+=("$bytes")
  done < <({ find models/downloaded/llama.cpp cache/llama.cpp -mindepth 1 -maxdepth 1 -type f -iname '*.gguf' -print 2>/dev/null; } | sort)
  printf '\n%sDOWNLOADED MODEL CACHE%s\n' "$color_cyan" "$color_reset"
  printf 'Tool downloads: ./models/downloaded. Manually added GGUF files belong in ./models/manual.\n'
  local_manual_count="$(find models/manual -type f -iname '*.gguf' ! -iname 'mmproj*' 2>/dev/null | wc -l | tr -d '[:space:]')"
  legacy_manual_count="$(find models -maxdepth 1 -type f -iname '*.gguf' ! -iname 'mmproj*' 2>/dev/null | wc -l | tr -d '[:space:]')"
  printf 'Manually added model files found: %s. This list only removes tool-downloaded files.\n' "$((local_manual_count + legacy_manual_count))"
  if ((${#cache_paths[@]} == 0)); then printf '%sNo downloaded models found.%s\n' "$color_yellow" "$color_reset"; return; fi
  for i in "${!cache_paths[@]}"; do
    bytes="${cache_sizes[$i]}"
    if (( bytes >= 1073741824 )); then total="$(awk -v b="$bytes" 'BEGIN {printf "%.1f GB", b/1073741824}')"
    elif (( bytes >= 1048576 )); then total="$(awk -v b="$bytes" 'BEGIN {printf "%.0f MB", b/1048576}')"
    else total="$((bytes/1024)) KB"; fi
    printf '  %d. %-55.55s %s\n' "$((i+1))" "${cache_names[$i]}" "$total"
  done
  printf '  0. Return to main menu\n'
  read -r -p 'Enter a number to delete a cached model: ' choice
  [[ "$choice" == 0 || -z "$choice" ]] && return
  [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#cache_paths[@]} )) || { printf 'Choose a number from the list.\n'; return; }
  item="${cache_paths[$((choice-1))]}"
  case "$item" in models/downloaded/huggingface/hub/models--*|models/downloaded/llama.cpp/*.gguf|cache/huggingface/hub/models--*|cache/llama.cpp/*.gguf) ;; *) fail 'Refusing to delete an item outside the model cache.' ;; esac
  printf 'Selected: %s (%s bytes)\n' "${cache_names[$((choice-1))]}" "${cache_sizes[$((choice-1))]}"
  read -r -p 'Delete this cached model data? [y/N] ' confirm
  [[ "${confirm,,}" == y || "${confirm,,}" == yes ]] || { printf 'No changes made.\n'; return; }
  rm -rf -- "$item"
  printf '%sCached model data deleted.%s\n' "$color_green" "$color_reset"
}
load_saved_configuration() {
  local backend='' saved_mode='' candidate expected_image
  if [[ -n "$existing_container_image" ]]; then
    case "$existing_container_image" in
      local/llama-cpp:cuda-prebuilt) backend=cuda-prebuilt ;;
      local/llama-cpp:cpu-prebuilt) backend=cpu-prebuilt ;;
      local/llama-cpp:cuda) backend=cuda-source ;;
      local/llama-cpp:cpu) backend=cpu-source ;;
    esac
  fi
  if [[ -z "$backend" && -f .backend ]]; then read -r backend < .backend || true; fi
  case "$backend" in
    cuda) backend=cuda-source ;;
    cpu) backend=cpu-source ;;
    cuda-prebuilt|cpu-prebuilt|cuda-source|cpu-source|'') ;;
    *) backend='' ;;
  esac
  image_mode=prebuilt
  if [[ -f .image-mode ]]; then read -r saved_mode < .image-mode || true; fi
  [[ "$saved_mode" == source ]] && image_mode=source
  if [[ -n "$backend" ]]; then
    case "$backend" in
      cuda-prebuilt) expected_image=local/llama-cpp:cuda-prebuilt ;;
      cpu-prebuilt) expected_image=local/llama-cpp:cpu-prebuilt ;;
      cuda-source) expected_image=local/llama-cpp:cuda ;;
      cpu-source) expected_image=local/llama-cpp:cpu ;;
    esac
    if ! docker image inspect "$expected_image" >/dev/null 2>&1; then backend=''; fi
  fi
  if [[ -z "$backend" ]]; then
    local candidates=()
    if [[ "$image_mode" == prebuilt ]]; then candidates=(cuda-prebuilt cpu-prebuilt cuda-source cpu-source)
    else candidates=(cuda-source cpu-source cuda-prebuilt cpu-prebuilt); fi
    for candidate in "${candidates[@]}"; do
      case "$candidate" in
        cuda-prebuilt) expected_image=local/llama-cpp:cuda-prebuilt ;;
        cpu-prebuilt) expected_image=local/llama-cpp:cpu-prebuilt ;;
        cuda-source) expected_image=local/llama-cpp:cuda ;;
        cpu-source) expected_image=local/llama-cpp:cpu ;;
      esac
      if docker image inspect "$expected_image" >/dev/null 2>&1; then backend="$candidate"; break; fi
    done
  fi
  [[ -n "$backend" ]] || fail 'No installed llama.cpp image was found. Choose Install or reinstall from the main menu.'
  case "$backend" in
    cuda-prebuilt) profile=cuda; image_mode=prebuilt ;;
    cpu-prebuilt) profile=cpu; image_mode=prebuilt ;;
    cuda|cuda-source) profile=cuda; image_mode=source ;;
    cpu-source) profile=cpu; image_mode=source ;;
    *) fail "Cannot read saved installation type '$backend'. Choose Install or reinstall." ;;
  esac
  printf '%s\n' "$backend" > .backend
  printf '%s\n' "$image_mode" > .image-mode
  compose=(docker compose -f docker/docker-compose.yml)
  [[ "$profile" == cuda ]] && compose+=( -f docker/docker-compose.cuda.yml )
  if [[ "$image_mode" == prebuilt ]]; then
    if [[ "$profile" == cuda ]]; then compose+=( -f docker/docker-compose.prebuilt.cuda.yml ); else compose+=( -f docker/docker-compose.prebuilt.yml ); fi
  fi
}
menu_start_service() {
  local state="$existing_container_state" router_mode
  if [[ "$state" == running && "$existing_container_health" != unhealthy ]]; then
    print_existing_service "$state" "$existing_container_health" "$existing_container_port" "$existing_container_image"
    return 0
  fi
  if [[ -z "$state" && ! -f .backend && ! -f .image-mode ]]; then
    echo 'No saved installation configuration was found. Choose 5 to install or reinstall llama.cpp.'
    return 0
  fi
  [[ -f .env ]] || cp .env.example .env || fail 'Could not create .env.'
  router_mode="$(sed -n 's/^[[:space:]]*LLAMA_ROUTER_MODE[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  if [[ ! "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]] && ! grep -Eq '^[[:space:]]*LLAMA_MODEL[[:space:]]*=[[:space:]]*[^[:space:]]' .env; then
    echo 'No model is configured. Choose one before starting the service.'
    select_model
  fi
  load_saved_configuration
  if [[ -n "$state" ]]; then
    echo 'Starting the service from its installed image with the current configuration.'
    start_compose_with_port installed
    if ! wait_for_ready; then return 0; fi
    if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
    print_ready "$ready_elapsed" "${compose[*]} logs -f llama"
    return 0
  else
    if [[ ! -f .backend && ! -f .image-mode ]]; then echo 'No installed image or saved installation. Choose 5 to install llama.cpp.'; return 0; fi
    local expected_image='local/llama-cpp:cpu'
    if [[ "$profile" == cuda && "$image_mode" == prebuilt ]]; then expected_image=local/llama-cpp:cuda-prebuilt
    elif [[ "$profile" == cuda ]]; then expected_image=local/llama-cpp:cuda
    elif [[ "$image_mode" == prebuilt ]]; then expected_image=local/llama-cpp:cpu-prebuilt; fi
    if ! docker image inspect "$expected_image" >/dev/null 2>&1; then echo "The saved image $expected_image is not installed. Choose 5 to install or reinstall llama.cpp."; return 0; fi
    [[ -f .env ]] || cp .env.example .env || fail 'Could not create .env.'
    mkdir -p models/manual models/downloaded/llama.cpp models/downloaded/huggingface
    select_model
    printf '%s\n' "$profile-$image_mode" > .backend
    start_compose_with_port installed
  fi
  if ! wait_for_ready llama-cpp; then return 0; fi
  if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
  print_ready "$ready_elapsed" 'docker logs -f llama-cpp'
  return 0
}
menu_stop_service() {
  if [[ "$existing_container_state" != running ]]; then
    [[ -n "$existing_container_state" ]] && echo 'llama.cpp is already stopped. Its container and image are preserved.' || echo 'llama.cpp is not installed yet. Choose 5 to install it.'
    return 0
  fi
  docker stop llama-cpp || fail 'Could not stop llama.cpp. Check Docker output.'
  echo 'llama.cpp is stopped. Choose 1 to start it again. Downloaded and local models were preserved.'
  return 0
}
menu_restart_service() {
  local restart_output
  if [[ -z "$existing_container_state" && ! -f .backend && ! -f .image-mode ]]; then
    echo 'llama.cpp is not installed yet. Choose 5 to install it.'
    return 0
  fi
  if [[ -z "$existing_container_state" ]]; then
    echo 'No service container exists yet. Creating it from the installed image.'
    menu_start_service
    return 0
  fi
  load_saved_configuration
  if [[ ! "$existing_container_port" =~ ^[0-9]+$ ]]; then
    printf 'The container has no published host port. Recreating it from the saved Compose settings...\n'
    start_compose_with_port installed
    if ! wait_for_ready llama-cpp; then return 0; fi
    if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
    print_ready "$ready_elapsed" 'docker logs -f llama-cpp'
    return 0
  fi
  printf 'Restarting the existing llama.cpp container. Downloaded model files remain in ./models/downloaded.\n'
  if restart_output="$(docker restart --time 10 llama-cpp 2>&1)"; then
    printf '%s\n' "$restart_output"
  elif printf '%s' "$restart_output" | grep -Eiq 'port is already allocated|address already in use|ports are not available|failed to bind host port|only one usage of each socket address|forbidden by its access permissions'; then
    printf '%s\n' "$restart_output"
    printf 'The saved host port is occupied. Recreating the service on the next available port; model files remain in ./models/downloaded.\n'
    start_compose_with_port installed
  else
    printf '%s\n' "$restart_output" >&2
    fail 'Could not restart the existing container. The container and downloaded model files were kept.'
  fi
  if ! wait_for_ready llama-cpp; then return 0; fi
  if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
  print_ready "$ready_elapsed" 'docker logs -f llama-cpp'
}
menu_opencode() {
  bash docker/opencode-configure.sh || printf '%sOpenCode setup did not complete. Review the message above.%s\n' "$color_yellow" "$color_reset"
}
menu_websearch() {
  bash docker/web-search.sh || printf '%sWeb search setup did not complete. Review the message above.%s\n' "$color_yellow" "$color_reset"
}
menu_uninstall() {
  local answer
  printf 'This removes the llama.cpp container and project images.\nYour .env settings and all files under models/ will be kept.\n'
  read -r -p 'Uninstall llama.cpp? [y/N] ' answer
  case "${answer:-N}" in [Yy]|[Yy][Ee][Ss]) ;; *) echo 'Uninstall cancelled.'; return 0 ;; esac
  docker rm -f llama-cpp >/dev/null 2>&1 || true
  docker image rm -f local/llama-cpp:cpu local/llama-cpp:cuda local/llama-cpp:cpu-prebuilt local/llama-cpp:cuda-prebuilt >/dev/null 2>&1 || true
  rm -f -- .backend .image-mode
  echo 'llama.cpp container and project images removed. Downloaded and local models were kept under ./models.'
  return 0
}
menu_manage_models() {
  local router_mode container_router_mode container_port
  if [[ ! -f .backend && ! -f .image-mode && -z "$existing_container_state" ]]; then
    echo 'Install llama.cpp first, then use this option to add or switch models.'
    return 0
  fi
  [[ -f .env ]] || cp .env.example .env || fail 'Could not create .env.'
  router_mode="$(sed -n 's/^[[:space:]]*LLAMA_ROUTER_MODE[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  mkdir -p models/manual models/downloaded/llama.cpp models/downloaded/huggingface || fail 'Unable to create the model folders.'
  select_model
  load_saved_configuration
  if [[ "$router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]]; then
    container_router_mode="$(docker inspect --format='{{range .Config.Env}}{{println .}}{{end}}' llama-cpp 2>/dev/null | sed -n 's/^LLAMA_ROUTER_MODE=//p' | tail -n 1)"
    container_port="$(docker inspect --format='{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>/dev/null || true)"
    if [[ "$existing_container_state" != running || ! "$container_router_mode" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ || ! "$container_port" =~ ^[0-9]+$ ]]; then
      printf '\nStarting the multi-model service so it can download the selected model...\n'
      start_compose_with_port installed
      if ! wait_for_ready llama-cpp; then return 0; fi
      if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
    fi
    bash docker/model-router-download.sh "${LLAMA_MODEL:-}" || printf '%sThe router could not add this model. Review the error above and retry.%s\n' "$color_yellow" "$color_reset"
    return 0
  fi
  echo 'Applying the selected model. The service will restart; downloads are stored in ./models/downloaded.'
  start_compose_with_port installed
  if ! wait_for_ready; then return 0; fi
  if (( startup_cancelled )); then startup_cancelled=0; return 0; fi
  print_ready "$ready_elapsed" "${compose[*]} logs -f llama"
}
menu_configure() {
  [[ -f .env ]] || cp .env.example .env || fail 'Could not create .env.'
  local current_ctx current_shift new_ctx answer ram_gib gpu_lines gpu_free_mib backend recommendation=4096 resource_basis preset_choice gpu_line
  current_ctx="$(sed -n 's/^[[:space:]]*LLAMA_CTX[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  current_shift="$(sed -n 's/^[[:space:]]*LLAMA_CONTEXT_SHIFT[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '[:space:]')"
  [[ "$current_ctx" =~ ^[0-9]+$ ]] || current_ctx=8192
  [[ "$current_shift" =~ ^([Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|1|[Oo][Nn])$ ]] && current_shift=true || current_shift=false
  printf '\n%sLLAMA.CPP CONFIGURATION%s\n' "$color_cyan" "$color_reset"
  ram_gib="$(awk '/MemTotal:/ {printf "%d", ($2 / 1024 / 1024 + 0.5)}' /proc/meminfo 2>/dev/null || true)"
  [[ "$ram_gib" =~ ^[0-9]+$ ]] || ram_gib=0
  gpu_lines=''; gpu_free_mib=0
  if command -v nvidia-smi >/dev/null 2>&1; then
    gpu_lines="$(nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader,nounits 2>/dev/null || true)"
    gpu_free_mib="$(printf '%s\n' "$gpu_lines" | awk -F, 'NF >= 3 {gsub(/[[:space:]]/,"",$3); if ($3+0 > max) max=$3+0} END {print max+0}')"
  fi
  backend="$(cat .backend 2>/dev/null || true)"
  if [[ "$backend" == cuda* && -n "$gpu_lines" && "$gpu_free_mib" =~ ^[0-9]+$ ]]; then
    resource_basis="free NVIDIA GPU memory ($(awk -v n="$gpu_free_mib" 'BEGIN {printf "%.1f", n/1024}') GiB)"
    if (( gpu_free_mib >= 24576 )); then recommendation=32768
    elif (( gpu_free_mib >= 12288 )); then recommendation=16384
    elif (( gpu_free_mib >= 8192 )); then recommendation=8192; fi
  else
    resource_basis="system RAM (${ram_gib} GiB)"
    if (( ram_gib >= 96 )); then recommendation=32768
    elif (( ram_gib >= 48 )); then recommendation=16384
    elif (( ram_gib >= 24 )); then recommendation=8192; fi
  fi
  printf 'Current context: %s tokens | System memory: %s GiB\n' "$current_ctx" "$ram_gib"
  if [[ -n "$gpu_lines" ]]; then while IFS= read -r gpu_line; do [[ -n "$gpu_line" ]] && printf 'NVIDIA GPU: %s\n' "$gpu_line"; done <<< "$gpu_lines"
  else printf 'NVIDIA GPU memory: not detected; recommendation uses system RAM.\n'; fi
  printf '%sSuggested for this setup: %s tokens, based on %s.%s\n' "$color_green" "$recommendation" "$resource_basis" "$color_reset"
  printf '%sThis is a conservative estimate. The selected model, GPU offload, and other running apps affect the real limit.%s\n' "$color_yellow" "$color_reset"
  local preset_values=(4096 8192 16384 32768 65536) preset_labels=('Low memory / short prompts' 'Balanced' 'Longer prompts (more memory)' 'Long context (high memory use)' 'Very long context (may exceed machine or model)') i marker
  printf '\nChoose a context preset:\n'
  for i in "${!preset_values[@]}"; do
    marker=''
    [[ "${preset_values[$i]}" == "$recommendation" ]] && marker=' [suggested]'
    [[ "${preset_values[$i]}" == "$current_ctx" ]] && marker+=' [current]'
    printf '  %d. %6s tokens  %s%s\n' "$((i+1))" "${preset_values[$i]}" "${preset_labels[$i]}" "$marker"
  done
  printf '  6. Enter a custom value\n\n'
  while true; do
    read -r -p 'Choose [1-6]: ' preset_choice
    if [[ "$preset_choice" =~ ^[1-5]$ ]]; then new_ctx="${preset_values[$((preset_choice-1))]}"; break
    elif [[ "$preset_choice" == 6 ]]; then
      while true; do
        read -r -p 'Custom context size (512 to 1048576 tokens): ' new_ctx
        [[ "$new_ctx" =~ ^[0-9]+$ ]] && (( new_ctx >= 512 && new_ctx <= 1048576 )) && break
        printf '%sEnter a whole number between 512 and 1048576.%s\n' "$color_yellow" "$color_reset"
      done
      break
    fi
    printf '%sChoose a number from 1 to 6.%s\n' "$color_yellow" "$color_reset"
  done
  printf '\nContext shifting can discard older tokens during generation to make room for more output.\n'
  printf '%sIt does not enlarge the context or preserve discarded text. Oversized OpenCode chat history may still be rejected; use OpenCode compaction for long conversations.%s\n' "$color_yellow" "$color_reset"
  while true; do
    read -r -p "Enable context shifting? [y/N] (current: $current_shift): " answer
    answer="${answer:-$current_shift}"
    case "${answer,,}" in
      y|yes|true|1|on) current_shift=true; break ;;
      n|no|false|0|off) current_shift=false; break ;;
      *) printf '%sEnter Y or N.%s\n' "$color_yellow" "$color_reset" ;;
    esac
  done
  save_setting_to_env LLAMA_CTX "$new_ctx"
  save_setting_to_env LLAMA_CONTEXT_SHIFT "$current_shift"
  printf '%sSaved: context %s tokens, context shifting %s.%s\n' "$color_green" "$new_ctx" "$current_shift" "$color_reset"
  if [[ "$existing_container_state" == running ]]; then
    read -r -p 'Restart llama.cpp now to apply the settings? [Y/n] ' answer
    if [[ -z "$answer" || "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      load_saved_configuration
      start_compose_with_port installed
      if ! wait_for_ready; then return 0; fi
      if (( startup_cancelled )); then startup_cancelled=0; echo 'Settings were saved. The service is stopped; start it again from the menu when ready.'; return 0; fi
      print_ready "$ready_elapsed" "${compose[*]} logs -f llama"
    else
      echo 'Settings saved. Stop, then start the service to apply them.'
    fi
  else
    echo 'Settings saved. They will apply the next time you start the service.'
  fi
}
run_main_menu() {
  local choice
  while true; do
    existing_container_state="$(docker inspect --format='{{.State.Status}}' llama-cpp 2>/dev/null || true)"
    existing_container_health='not available'
    existing_container_image='unknown'
    existing_container_port='not published'
    if [[ -n "$existing_container_state" ]]; then
      existing_container_health="$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' llama-cpp 2>/dev/null || true)"
      existing_container_image="$(docker inspect --format='{{.Config.Image}}' llama-cpp 2>/dev/null || true)"
      existing_container_port="$(docker inspect --format='{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>/dev/null || true)"
      [[ "$existing_container_port" =~ ^[0-9]+$ ]] || existing_container_port='not published'
    fi
    print_main_menu
    printf '\n'
    if ! read -r -p 'Choose [1-12, Q to quit]: ' choice; then echo 'No changes made.'; exit 0; fi
    case "$choice" in
      q|Q) echo 'Goodbye.'; exit 0 ;;
      1) menu_start_service ;;
      2) menu_stop_service ;;
      3) menu_restart_service ;;
      4)
        if [[ -n "$existing_container_state" ]]; then print_existing_service "$existing_container_state" "$existing_container_health" "$existing_container_port" "$existing_container_image"
        else echo 'llama.cpp is not installed yet. Choose 5 to install it.'; fi ;;
      5) main_menu_action=install; return 0 ;;
      6) menu_uninstall ;;
      7) menu_manage_models ;;
      8) menu_configure ;;
      9) menu_model_cache ;;
      10) menu_hf_token ;;
      11) menu_opencode ;;
      12) menu_websearch ;;
      *) echo 'Choose a number from 1 to 12, or Q to quit.' >&2 ;;
    esac
    printf '\n'
  done
}
mode=--auto
image_mode=source
image_mode_selected=0
main_menu_action=''
has_cli_args=0
(( $# == 0 )) || has_cli_args=1
for arg in "$@"; do
  case "$arg" in
    --help|-h) echo 'Usage: ./start.sh [--cpu | --cuda] [--prebuilt | --source]'; echo 'Interactive starts scan status and offer a numbered image choice.'; echo 'Use --prebuilt or --source to skip the choice.'; exit 0 ;;
    --cpu|--cuda|--auto) mode="$arg" ;;
    --prebuilt) image_mode=prebuilt; image_mode_selected=1 ;;
    --source) image_mode=source; image_mode_selected=1 ;;
    *) fail "Unknown option: $arg (use --cpu, --cuda, --prebuilt, --source, or --help)" ;;
  esac
done
check_project_updates() {
  local branch upstream behind latest dirty answer
  if ! command -v git >/dev/null 2>&1 || [[ "$(git rev-parse --is-inside-work-tree 2>/dev/null || true)" != true ]]; then
    printf 'Automatic update check is unavailable for this folder because it is not a Git checkout.\nLatest project files: https://github.com/mithraskuipers/llama-cpp-docker\n'
    return 0
  fi
  if ! git remote get-url origin >/dev/null 2>&1; then
    printf '%sUpdate check skipped: this Git checkout has no origin remote.%s\n' "$color_yellow" "$color_reset"
    return 0
  fi
  printf 'Checking for project updates...\n'
  if ! GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=8' git -c credential.interactive=never -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 fetch --quiet origin; then
    printf '%sCould not reach the project remote. Continuing with the current version.%s\n' "$color_yellow" "$color_reset"
    return 0
  fi
  upstream="$(git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null || true)"
  if [[ -z "$upstream" ]]; then
    branch="$(git branch --show-current 2>/dev/null || true)"
    if [[ -n "$branch" ]] && git show-ref --verify --quiet "refs/remotes/origin/$branch"; then upstream="origin/$branch"; fi
  fi
  if [[ -z "$upstream" ]]; then
    printf '%sUpdate check unavailable: this branch has no matching upstream branch.%s\n' "$color_yellow" "$color_reset"
    return 0
  fi
  behind="$(git rev-list --count "HEAD..$upstream" 2>/dev/null || echo 0)"
  if [[ ! "$behind" =~ ^[0-9]+$ ]] || (( behind == 0 )); then
    printf '%sProject files are up to date.%s\n' "$color_green" "$color_reset"
    return 0
  fi
  latest="$(git log -1 --format='%h  %s' "$upstream" 2>/dev/null || echo 'Update details unavailable')"
  printf '\n%s+------------------------------------------------------------+%s\n' "$color_cyan" "$color_reset"
  printf '%s|                 PROJECT UPDATE AVAILABLE                 |%s\n' "$color_cyan" "$color_reset"
  printf '%s+------------------------------------------------------------+%s\n' "$color_cyan" "$color_reset"
  printf '  Updates available: %s commit(s)\n  Latest: %s\n' "$behind" "$latest"
  dirty="$(git status --porcelain 2>/dev/null || true)"
  if [[ -n "$dirty" ]]; then
    printf '%sLocal changes were found. Automatic update is paused to protect your files.%s\n' "$color_yellow" "$color_reset"
    printf 'Save or commit those changes, then start again to update safely.\n\n'
    return 0
  fi
  if [[ ! -t 0 ]]; then
    printf 'No interactive terminal is available. Continuing with the installed version.\n\n'
    return 0
  fi
  read -r -p 'Update the project now? [y/N] ' answer
  case "${answer:-N}" in [Yy]|[Yy][Ee][Ss])
    if git -c merge.ff=only merge --quiet "$upstream"; then
      printf '%sUpdate installed. Restarting with the updated project files...%s\n' "$color_green" "$color_reset"
      return 10
    fi
    printf '%sThe update could not be applied as a fast-forward. Continuing with the current version.%s\n' "$color_yellow" "$color_reset"
    ;;
    *) printf 'Continuing with the current version.\n' ;;
  esac
  return 0
}
if [[ "$(uname -s)" != Linux ]]; then fail 'This script supports Linux. On Windows, use start.bat.'; fi
if check_project_updates "$@"; then update_check_result=0; else update_check_result=$?; fi
if (( update_check_result == 10 )); then exec "$0" "$@"; fi
command -v docker >/dev/null 2>&1 || fail 'Docker CLI is missing. Install Docker Engine or Docker Desktop, then rerun.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable. Start Docker Engine/Desktop and verify this user can access it.'
docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is missing. Install or enable the Compose plugin.'
service_status='NOT RUNNING'
service_details='No existing llama.cpp container; an installed image can be started'
existing_container_state="$(docker inspect --format='{{.State.Status}}' llama-cpp 2>/dev/null || true)"
existing_container_health=""
existing_container_image=""
existing_container_port=""
if [[ -n "$existing_container_state" ]]; then
  existing_container_health="$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' llama-cpp 2>/dev/null || true)"
  existing_container_image="$(docker inspect --format='{{.Config.Image}}' llama-cpp 2>/dev/null || true)"
  existing_container_port="$(docker inspect --format='{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>/dev/null || true)"
  [[ "$existing_container_port" =~ ^[0-9]+$ ]] || existing_container_port='not published'
  case "$existing_container_state:$existing_container_health" in
    running:healthy) service_status='RUNNING'; if [[ "$existing_container_port" == 'not published' ]]; then service_details='Healthy, but no host port is published'; else service_details="Healthy on host port $existing_container_port"; fi ;;
    running:starting) service_status='STARTING'; if [[ "$existing_container_port" == 'not published' ]]; then service_details='Model is loading, but no host port is published'; else service_details="Model is loading on host port $existing_container_port"; fi ;;
    running:unhealthy) service_status='UNHEALTHY'; service_details='Container is running but failed its health check' ;;
    running:*) service_status='RUNNING'; service_details="Container is running; health is $existing_container_health" ;;
    *) service_status='STOPPED'; service_details='Installed container is stopped; start script can launch it' ;;
  esac
fi
if (( has_cli_args == 0 )) && [[ -t 0 ]]; then run_main_menu; fi
gpu_names='No NVIDIA GPU detected'
gpu_driver=''
if command -v nvidia-smi >/dev/null 2>&1; then
  gpu_names="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | paste -sd ';' - || true)"
  gpu_driver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n 1 || true)"
  [[ -n "$gpu_names" ]] || gpu_names='NVIDIA tools found, but no GPU was reported'
fi
gpu_status='NOT DETECTED'
cuda_status='NOT CHECKED'
cuda_details='GPU container check was skipped'
backend_details='Automatic selection'
prebuilt_cuda_compat=unknown
prebuilt_cuda_details='Upstream CUDA 12.8.1 needs a recent NVIDIA driver'
profile=cpu; compose=(docker compose -f docker/docker-compose.yml)
if [[ "$mode" == --cuda || "$mode" == --auto ]]; then
  gpu_reason=''
  if [[ -z "$gpu_driver" || "$gpu_names" == 'No NVIDIA GPU detected' || "$gpu_names" == 'NVIDIA tools found, but no GPU was reported' ]]; then
    gpu_reason='NVIDIA driver tools were not found.'
    gpu_status='NOT DETECTED'
  else
    gpu_status='DETECTED'
  fi
  if [[ -z "$gpu_reason" ]] && ! nvidia-smi >/dev/null 2>&1; then
    gpu_reason='The NVIDIA driver is installed but is not responding.'
    gpu_status='ERROR'
  fi
  if [[ -z "$gpu_reason" ]] && ! docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >/dev/null 2>&1; then
    gpu_reason='Docker Compose does not support the CUDA GPU setting.'
    cuda_status='UNAVAILABLE'
    cuda_details='Update Docker Compose v2 to support GPU reservations'
  fi
  if [[ -z "$gpu_reason" ]]; then
    printf 'Checking Docker GPU access. The first check may download an NVIDIA test image.\n'
    if ! docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L >/dev/null; then
      gpu_reason='The NVIDIA GPU is visible to Linux, but Docker cannot access it. Check NVIDIA Container Toolkit.'
      cuda_status='UNAVAILABLE'
      cuda_details='Install/configure NVIDIA Container Toolkit; see guidance below'
    else
      gpu_status='DETECTED'
      cuda_status='AVAILABLE'
      cuda_details='CUDA test container detected the GPU'
    fi
  fi
  [[ -n "$gpu_reason" && "$cuda_status" == 'NOT CHECKED' ]] && cuda_details="$gpu_reason"
  if [[ -n "$gpu_reason" ]]; then
    if [[ "$mode" == --cuda ]]; then profile=cuda; backend_details='CUDA required by --cuda'; print_dashboard; printf 'CUDA unavailable: %s\nInstall NVIDIA driver: https://www.nvidia.com/en-us/drivers/\nLinux Container Toolkit: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html\n' "$gpu_reason"; fail 'Install/configure NVIDIA GPU support, then retry.'; fi
    profile=cpu
    backend_details='CPU fallback because CUDA is unavailable'
  else
    profile=cuda
    backend_details='NVIDIA GPU detected and passed through to Docker'
    compose=(docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml)
  fi
elif [[ "$mode" == --cpu ]]; then
  if [[ -n "$gpu_driver" && "$gpu_names" != 'NVIDIA tools found, but no GPU was reported' ]]; then gpu_status='DETECTED'; else gpu_status='NOT DETECTED'; fi
  cuda_status='SKIPPED'
  cuda_details='Skipped because --cpu was selected'
  backend_details='CPU forced by --cpu'
fi
if [[ "$profile" == cuda && -n "$gpu_driver" ]]; then
  if [[ "$(printf '%s\n' 570.124.06 "$gpu_driver" | sort -V | head -n 1)" == 570.124.06 ]]; then prebuilt_cuda_compat=COMPATIBLE; prebuilt_cuda_details="Driver $gpu_driver meets CUDA 12.8.1 Linux minimum 570.124.06"; else prebuilt_cuda_compat=INCOMPATIBLE; prebuilt_cuda_details="Driver $gpu_driver is below CUDA 12.8.1 Linux minimum 570.124.06"; fi
fi
print_dashboard
if [[ -n "${gpu_reason:-}" && "$mode" == --auto ]]; then
  printf 'CUDA unavailable: %s\nInstall NVIDIA driver: https://www.nvidia.com/en-us/drivers/\nLinux Container Toolkit: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html\n' "$gpu_reason"
  if [[ ! -t 0 ]]; then fail 'Cannot ask about CPU fallback without an interactive terminal. Rerun with --cpu or --cuda.'; fi
  read -r -p 'Start the CPU version instead? [Y/n] ' answer
  case "${answer:-Y}" in [Yy]|[Yy][Ee][Ss]) ;; *) echo 'No changes made. For CPU mode later, run ./start.sh --cpu.'; exit 0;; esac
fi
if [[ "$image_mode_selected" == 0 && -f .image-mode ]]; then
  read -r saved_image_mode < .image-mode || saved_image_mode=source
  case "$saved_image_mode" in prebuilt|source) image_mode="$saved_image_mode" ;; *) saved_image_mode=source; image_mode=source ;; esac
fi
if [[ "$image_mode_selected" == 0 && -t 0 ]]; then
  printf '\nHow would you like to install llama.cpp?\n'
  if [[ "$prebuilt_image_status" == installed ]]; then
    printf '  %s1. Use the official prebuilt image (recommended) [already installed]\n' "$color_green"
  else
    printf '  %s1. Use the official prebuilt image (recommended) [will download]\n' "$color_yellow"
  fi
  if [[ "$source_image_status" == installed ]]; then
    printf '  %s2. Build llama.cpp from source [already installed; rebuilds from source]\n' "$color_green"
  else
    printf '  %s2. Build llama.cpp from source [will build locally; supports LLAMA_CPP_REF]\n' "$color_yellow"
  fi
  printf '%s' "$color_reset"
  printf '  3. Exit without starting\n'
  if [[ "$image_mode" == prebuilt ]]; then default_choice=1; printf '  Saved choice: 1 (prebuilt)\n'
  else default_choice=2; if [[ -f .image-mode ]]; then printf '  Saved choice: 2 (source build)\n'; else printf '  Recommended first choice: 1 (prebuilt)\n'; default_choice=1; fi; fi
  read -r -p 'Choose an option [1/2/3]: ' image_choice
  case "${image_choice:-$default_choice}" in
    1) image_mode=prebuilt ;;
    2) image_mode=source ;;
    3) echo 'No changes made. Run ./start.sh again when ready.'; exit 0 ;;
    *) fail 'Invalid choice. Rerun ./start.sh and select 1, 2, or 3.' ;;
  esac
elif [[ "$image_mode_selected" == 0 ]]; then
  printf ' No interactive terminal; defaulting to source build. Pass --prebuilt to skip local compilation.\n'
fi
if [[ "$image_mode" == prebuilt ]]; then
  if [[ "$profile" == cuda ]]; then
    compose+=( -f docker/docker-compose.prebuilt.cuda.yml )
  else
    compose+=( -f docker/docker-compose.prebuilt.yml )
  fi
fi
printf ' Install method selected: %s\n' "$image_mode"
if [[ "$profile" == cuda && "$image_mode" == prebuilt && "$prebuilt_cuda_compat" == INCOMPATIBLE ]]; then
  fail "Prebuilt CUDA image requires NVIDIA driver 570.124.06 or newer on Linux; your driver is $gpu_driver. Update the driver or choose source mode with ./start.sh --cuda --source. See https://docs.nvidia.com/cuda/archive/12.8.1/cuda-toolkit-release-notes/index.html"
fi
"${compose[@]}" config -q || fail 'Compose configuration is invalid. Check the Compose files and .env.'
[[ -f .env ]] || cp .env.example .env || fail 'Could not create .env from .env.example.'
mkdir -p models/manual models/downloaded/llama.cpp models/downloaded/huggingface || fail 'Unable to create the model folders.'
select_model
printf '%s\n' "$image_mode" > .image-mode
echo "Starting llama.cpp ($profile, $image_mode image). The first source build may take several minutes; prebuilt mode downloads the upstream image instead."
if [[ "$service_status" == STOPPED ]]; then echo 'The installed llama.cpp container is stopped. Starting it now.'; fi
if [[ "$service_status" == 'NOT RUNNING' && ( "$source_image_status" == installed || "$prebuilt_image_status" == installed ) ]]; then echo 'An installed llama.cpp image is available. Starting the selected image now.'; fi
start_compose_with_port
printf '%s\n' "$profile-$image_mode" > .backend
if ! wait_for_ready; then exit 1; fi
if (( startup_cancelled )); then
  startup_cancelled=0
  if (( has_cli_args == 0 )) && [[ -t 0 ]]; then run_main_menu; fi
  exit 0
fi
print_ready "$ready_elapsed" "${compose[*]} logs -f llama"
