#!/usr/bin/env bash
set -Eeuo pipefail

model="${1:-}"
[[ -n "$model" ]] || { echo 'No model was selected.' >&2; exit 2; }
if [[ "${model,,}" == *.gguf ]]; then
  printf 'This GGUF is already stored under ./models and is visible to the router. No download is needed.\n'
  exit 0
fi
if [[ ! "$model" =~ ^[^/[:space:]]+/[^/[:space:]]+(:[^/[:space:]]+)?$ ]]; then
  echo 'Router downloads need a Hugging Face model in user/repository:quantization format.' >&2
  echo 'Choose a repository and quantization in option 7.' >&2
  exit 2
fi
command -v curl >/dev/null 2>&1 || { echo 'curl is required to download a model.' >&2; exit 2; }

port="$(docker inspect --format='{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>/dev/null || true)"
if [[ ! "$port" =~ ^[0-9]+$ ]]; then
  echo 'The router is running, but Docker has not published container port 8080 to the host.' >&2
  echo 'Restart the service from the main menu so Docker can recreate it with the saved port mapping.' >&2
  exit 1
fi
base_url="http://127.0.0.1:$port"
if ! curl -fsS --max-time 3 "$base_url/health" >/dev/null; then
  echo "The llama.cpp router did not respond at $base_url. Check the service status and retry." >&2
  exit 1
fi

printf '\n%sMODEL DOWNLOAD%s\n' "${color_cyan:-}" "${color_reset:-}"
printf 'Model: %s\n' "$model"
printf 'Destination: ./models/downloaded\n'
printf 'Press X at any time to pause the download. Partial files will be kept for resume.\n\n'

sse_log="$(mktemp)" || { echo 'Could not create a temporary progress file.' >&2; exit 1; }
cleanup() { [[ -n "${sse_pid:-}" ]] && kill "$sse_pid" >/dev/null 2>&1 || true; rm -f -- "$sse_log"; }
cancel_download() {
  curl -fsS --max-time 10 -X POST "$base_url/models/unload" -H 'Content-Type: application/json' --data "{\"model\":\"$model\"}" >/dev/null 2>&1 || true
  printf '\n\nDownload paused. Partial files remain under ./models/downloaded and can resume next time.\n'
  exit 0
}
trap cleanup EXIT
trap cancel_download INT
curl -fsSN "$base_url/models/sse" >"$sse_log" 2>/dev/null &
sse_pid=$!
sleep 1
payload="$(printf '{"model":"%s","sidecars":["mmproj"]}' "$model")"
response="$(curl -fsS --max-time 30 -X POST "$base_url/models" -H 'Content-Type: application/json' --data "$payload" 2>&1)" || {
  printf 'The router rejected the download request:\n%s\n' "$response" >&2
  if printf '%s' "$response" | grep -Eiq '403|401|restricted|authorized|gated'; then
    printf 'Hugging Face access is required. Open the model page, request or accept access, save an authorized token with option 10, and retry option 7.\n' >&2
  fi
  echo 'If this image is old, choose Install or reinstall to update llama.cpp.' >&2
  exit 1
}
if [[ "$response" != *'"success":true'* ]]; then
  printf 'The router could not start the download:\n%s\n' "$response" >&2
  exit 1
fi

next_line=1; last_report=0; finished=0; failed=0; event=''
tty_available=0
if [[ -r /dev/tty ]] && exec 3</dev/tty; then tty_available=1; fi
while (( finished == 0 && failed == 0 )); do
  mapfile -t sse_lines < "$sse_log" || true
  while (( next_line <= ${#sse_lines[@]} )); do
    line="${sse_lines[$((next_line-1))]}"; ((next_line+=1))
    if [[ "$line" == event:* ]]; then event="${line#event:}"; event="${event# }"; fi
    if [[ "$line" == data:* ]]; then
      data="${line#data:}"; data="${data# }"
      if [[ "$data" == *"$model"* ]]; then
        data_event="$(printf '%s' "$data" | sed -nE 's/.*"event"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p')"
        [[ -n "$data_event" ]] && event="$data_event"
        if [[ "$event" == download_finished ]]; then finished=1; break; fi
        if [[ "$event" == download_failed ]]; then failed=1; break; fi
        if [[ "$event" == download_progress ]]; then
          pair_sum="$(printf '%s' "$data" | grep -oE '"done"[[:space:]]*:[[:space:]]*[0-9]+[[:space:]]*,[[:space:]]*"total"[[:space:]]*:[[:space:]]*[0-9]+' | awk -F: '{d=$2; t=$3; gsub(/[^0-9]/,"",d); gsub(/[^0-9]/,"",t); done+=d; total+=t} END {printf "%d %d",done,total}')"
          read -r done_bytes total_bytes <<< "$pair_sum"
          if [[ "${total_bytes:-0}" =~ ^[0-9]+$ ]] && (( total_bytes > 0 )); then
            percent=$(( done_bytes * 100 / total_bytes )); (( percent > 100 )) && percent=100
            filled=$(( percent / 5 )); bar="$(printf '%*s' "$filled" '' | tr ' ' '#')$(printf '%*s' "$((20-filled))" '' | tr ' ' '-')"
            printf '\r  [%s] %3d%%  %s / %s' "$bar" "$percent" "$(numfmt --to=iec --suffix=B "$done_bytes" 2>/dev/null || echo "$done_bytes bytes")" "$(numfmt --to=iec --suffix=B "$total_bytes" 2>/dev/null || echo "$total_bytes bytes")"
          fi
        fi
      fi
    fi
  done
  if (( finished || failed )); then break; fi
  if (( tty_available )) && IFS= read -r -t 1 -n 1 key <&3 && [[ "${key,,}" == x ]]; then
    curl -fsS --max-time 10 -X POST "$base_url/models/unload" -H 'Content-Type: application/json' --data "$payload" >/dev/null || true
    printf '\n\nDownload paused. Partial files remain under ./models/downloaded and will resume when you choose this model again.\n'
    exit 0
  fi
  now="$(date +%s)"
  if (( now - last_report >= 30 )); then printf '\nDownloading or preparing model. Waiting for llama.cpp progress...\n'; last_report=$now; fi
done
exec 3<&-
printf '\n'
if (( failed )); then
  echo 'llama.cpp reported that the model download failed. Recent service logs follow:' >&2
  recent_logs="$(docker logs --tail 60 llama-cpp 2>&1 || true)"
  printf '%s\n' "$recent_logs" >&2
  if printf '%s' "$recent_logs" | grep -Eiq '403|401|restricted|authorized list|gated|access to model'; then
    printf '\nHugging Face access is required. Open the model URL in the logs, request or accept access, then save an authorized token with option 10 and retry option 7.\n' >&2
  fi
  exit 1
fi
curl -fsS --max-time 15 "$base_url/models?reload=1" >/dev/null || true
printf '%sModel downloaded and added to the router cache.%s\n' "${color_green:-}" "${color_reset:-}"
printf 'It is now available to select from the llama.cpp model list at http://localhost:%s.\n' "$port"
