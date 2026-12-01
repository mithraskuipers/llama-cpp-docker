#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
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
profile=cpu; compose=(docker compose -f docker/docker-compose.yml)
if [[ "$mode" == --cuda || "$mode" == --auto ]]; then
  gpu_reason=''
  gpu_names=''
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    gpu_reason='NVIDIA driver tools were not found.'
  elif ! gpu_names="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null)" || [[ -z "$gpu_names" ]]; then
    gpu_reason='The NVIDIA driver is installed but no working GPU was detected.'
  elif ! nvidia-smi >/dev/null 2>&1; then
    gpu_reason='The NVIDIA driver is installed but is not responding.'
  elif ! docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >/dev/null 2>&1; then
    gpu_reason='Docker Compose does not support the CUDA GPU setting.'
  else
    printf 'Checking Docker GPU access. The first check may download an NVIDIA test image.\n'
    if ! docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L; then
      gpu_reason='The NVIDIA GPU is visible to Linux, but Docker cannot access it. Check NVIDIA Container Toolkit.'
    fi
  fi
  printf '\n============================================================\n NVIDIA GPU setup\n============================================================\n'
  if [[ -n "$gpu_names" ]]; then
    printf ' Detected GPU(s):\n'
    while IFS= read -r gpu; do printf '   %s\n' "$gpu"; done <<< "$gpu_names"
  else
    printf ' Detected GPU(s): none reported\n'
  fi
  if [[ -n "$gpu_reason" ]]; then
    printf '\n CUDA unavailable: %s\n' "$gpu_reason"
    printf ' NVIDIA driver downloads: https://www.nvidia.com/en-us/drivers/\n'
    printf ' Linux container toolkit: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html\n'
    printf ' After setup, restart Docker and run ./start.sh again.\n'
    if [[ "$mode" == --cuda ]]; then fail 'Install/configure NVIDIA GPU support, then retry.'; fi
    if [[ ! -t 0 ]]; then fail 'Cannot ask about CPU fallback without an interactive terminal. Rerun with --cpu or --cuda.'; fi
    read -r -p 'Start the CPU version instead? [Y/n] ' answer
    case "${answer:-Y}" in [Yy]|[Yy][Ee][Ss]) ;; *) echo 'No changes made. For CPU mode later, run ./start.sh --cpu.'; exit 0;; esac
  else
    profile=cuda
    compose=(docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml)
  fi
fi
printf '\n============================================================\n Startup status\n============================================================\n'
printf ' Docker Engine: running\n'
printf ' Docker Compose v2: available\n'
if [[ "$profile" == cuda ]]; then
  printf ' Backend: CUDA (GPU visible to Docker)\n'
  for tag in local/llama-cpp:cuda local/llama-cpp:cuda-prebuilt; do
    if docker image inspect "$tag" >/dev/null 2>&1; then printf ' %s: already installed\n' "$tag"; else printf ' %s: not installed\n' "$tag"; fi
  done
else
  printf ' Backend: CPU\n'
  for tag in local/llama-cpp:cpu local/llama-cpp:cpu-prebuilt; do
    if docker image inspect "$tag" >/dev/null 2>&1; then printf ' %s: already installed\n' "$tag"; else printf ' %s: not installed\n' "$tag"; fi
  done
fi
if [[ "$image_mode_selected" == 0 && -f .image-mode ]]; then
  read -r saved_image_mode < .image-mode || saved_image_mode=source
  case "$saved_image_mode" in prebuilt|source) image_mode="$saved_image_mode" ;; *) saved_image_mode=source; image_mode=source ;; esac
fi
if [[ "$image_mode_selected" == 0 && -t 0 ]]; then
  printf '\nHow would you like to install llama.cpp?\n'
  printf '  1. Use the official prebuilt image (recommended, avoids compiling llama.cpp)\n'
  printf '  2. Build llama.cpp from source (slower, supports LLAMA_CPP_REF)\n'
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
"${compose[@]}" config -q || fail 'Compose configuration is invalid. Check the Compose files and .env.'
[[ -f .env ]] || cp .env.example .env || fail 'Could not create .env from .env.example.'
mkdir -p models cache/huggingface || fail 'Unable to create models/ and cache/huggingface directories.'
printf '%s\n' "$image_mode" > .image-mode
echo "Starting llama.cpp ($profile, $image_mode image). The first source build may take several minutes; prebuilt mode downloads the upstream image instead."
"${compose[@]}" up -d --build || fail 'Startup failed. Review Docker output above; check network access and free disk space.'
printf '%s\n' "$profile-$image_mode" > .backend
echo 'Ready at http://localhost:8080. View logs with docker compose -f docker/docker-compose.yml logs -f llama; stop with ./stop.sh.'
