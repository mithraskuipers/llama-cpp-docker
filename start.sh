#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || fail 'Docker CLI is missing. Install Docker Engine or Docker Desktop, then rerun.'
docker info >/dev/null 2>&1 || fail 'Docker daemon is unavailable. Start Docker Engine/Desktop and verify this user can access it.'
docker compose version >/dev/null 2>&1 || fail 'Docker Compose v2 is missing. Install or enable the Compose plugin.'
[[ "$(uname -s)" == Linux ]] || fail 'This script supports Linux. On Windows, use start.bat.'
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then echo 'Usage: ./start.sh [--cpu | --cuda] (default: auto-detect GPU)'; exit 0; fi
mode="${1:---auto}"
case "$mode" in --cpu|--cuda|--auto) ;; *) fail "Unknown option: $mode (use --cpu, --cuda, or --help)";; esac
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
  elif ! docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi >/dev/null 2>&1; then
    gpu_reason='The NVIDIA GPU is visible to Linux, but Docker cannot access it. Check NVIDIA Container Toolkit.'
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
"${compose[@]}" config -q || fail 'Compose configuration is invalid. Check the Compose files and .env.'
[[ -f .env ]] || cp .env.example .env || fail 'Could not create .env from .env.example.'
mkdir -p models cache/huggingface || fail 'Unable to create models/ and cache/huggingface directories.'
echo "Starting llama.cpp ($profile). The first start builds the image and may take several minutes."
"${compose[@]}" up -d --build || fail 'Startup failed. Review Docker output above; check network access and free disk space.'
printf '%s\n' "$profile" > .backend
echo 'Ready at http://localhost:8080. View logs with docker compose -f docker/docker-compose.yml logs -f llama; stop with ./stop.sh.'
