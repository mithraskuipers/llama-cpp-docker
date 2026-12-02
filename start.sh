#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  color_green=$'\033[32m'; color_yellow=$'\033[33m'; color_red=$'\033[31m'; color_cyan=$'\033[36m'; color_reset=$'\033[0m'
else
  color_green=''; color_yellow=''; color_red=''; color_cyan=''; color_reset=''
fi
status_row() {
  local label="$1" status="$2" details="$3" color="$color_yellow"
  case "$status" in RUNNING|AVAILABLE|DETECTED|INSTALLED|HEALTHY|COMPATIBLE|CUDA|cpu|cuda|installed) color="$color_green" ;; ERROR|UNAVAILABLE|MISSING|missing|INCOMPATIBLE|NOT\ READY|NOT\ DETECTED) color="$color_red" ;; esac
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
  status_row 'Backend selected' "$profile" "$backend_details"
  status_row 'Source image' "$source_image_status" 'local/llama-cpp for this backend'
  status_row 'Prebuilt image' "$prebuilt_image_status" 'local/llama-cpp prebuilt variant for this backend'
  if [[ "$profile" != cuda ]]; then status_row 'Prebuilt CUDA driver' "$prebuilt_cuda_compat" "$prebuilt_cuda_details"
  elif [[ -n "$gpu_driver" ]]; then status_row 'Prebuilt CUDA driver' "$prebuilt_cuda_compat" "$prebuilt_cuda_details"
  else status_row 'Prebuilt CUDA driver' 'UNKNOWN' 'NVIDIA driver version unavailable'; fi
  printf '+------------------------+------------------+------------------------------------------------------------------------+\n\n'
}
wait_for_ready() {
  local attempt=0 container_id state health recent_logs elapsed
  printf '\n%s[ STARTING ]%s Docker is ready. Waiting for the model to download and load.\n' "$color_yellow" "$color_reset"
  printf 'The first model download can take a few minutes. Updates appear when there is useful activity.\n'
  while (( attempt < 300 )); do
    state=waiting
    health=starting
    container_id="$("${compose[@]}" ps -aq llama 2>/dev/null | head -n 1)"
    if [[ -n "$container_id" ]]; then
      state="$(docker inspect --format='{{.State.Status}}' "$container_id" 2>/dev/null || true)"
      if [[ "$state" == exited || "$state" == dead ]]; then
        printf '\nERROR: The llama container stopped during startup. Recent logs:\n' >&2
        "${compose[@]}" logs --tail=100 llama >&2 || true
        fail 'Container stopped before the server became ready.'
      fi
      if [[ "$state" == running ]]; then
        health="$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null || true)"
        if [[ "$health" == healthy ]]; then ready_elapsed=$((attempt * 2)); return 0; fi
      fi
    fi
    sleep 2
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
    fi
  done
  printf '\nERROR: The container did not become healthy within 10 minutes. It may still be downloading/loading the model. Recent logs:\n' >&2
  "${compose[@]}" ps -a >&2 || true
  "${compose[@]}" logs --tail=100 llama >&2 || true
  fail 'Server is not ready yet. Check the logs above before closing this window.'
}
print_ready() {
  local elapsed="$1" log_command="$2" elapsed_label
  if (( elapsed >= 60 )); then elapsed_label="$((elapsed / 60))m $((elapsed % 60))s"; else elapsed_label="${elapsed}s"; fi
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
  print_ready_row 'Address: http://localhost:8080' "$color_cyan"
  print_ready_row "Backend: $profile ($image_mode image)" "$color_reset"
  print_ready_row "Started: $elapsed_label" "$color_reset"
  print_ready_row "Logs: $log_command" "$color_reset"
  print_ready_row 'Stop: ./stop.sh' "$color_reset"
  printf '%s%s%s\n\n' "$color_green" "$border" "$color_reset"
}
command -v docker >/dev/null 2>&1 || fail 'Docker CLI is missing. Install Docker Engine or Docker Desktop, then rerun.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable. Start Docker Engine/Desktop and verify this user can access it.'
docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is missing. Install or enable the Compose plugin.'
[[ "$(uname -s)" == Linux ]] || fail 'This script supports Linux. On Windows, use start.bat.'
mode=--auto
image_mode=source
image_mode_selected=0
for arg in "$@"; do
  case "$arg" in
    --help|-h) echo 'Usage: ./start.sh [--cpu | --cuda] [--prebuilt | --source]'; echo 'Interactive starts scan status and offer a numbered image choice.'; echo 'Use --prebuilt or --source to skip the choice.'; exit 0 ;;
    --cpu|--cuda|--auto) mode="$arg" ;;
    --prebuilt) image_mode=prebuilt; image_mode_selected=1 ;;
    --source) image_mode=source; image_mode_selected=1 ;;
    *) fail "Unknown option: $arg (use --cpu, --cuda, --prebuilt, --source, or --help)" ;;
  esac
done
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
mkdir -p models cache/huggingface || fail 'Unable to create models/ and cache/huggingface directories.'
printf '%s\n' "$image_mode" > .image-mode
echo "Starting llama.cpp ($profile, $image_mode image). The first source build may take several minutes; prebuilt mode downloads the upstream image instead."
"${compose[@]}" up -d --build || fail 'Startup failed. Review Docker output above; check network access and free disk space.'
printf '%s\n' "$profile-$image_mode" > .backend
wait_for_ready
print_ready "$ready_elapsed" "${compose[*]} logs -f llama"
