#!/usr/bin/env bash
set -Eeuo pipefail
model="${LLAMA_MODEL:-}"
router_mode="${LLAMA_ROUTER_MODE:-false}"
port="${LLAMA_PORT:-8080}"
ctx="${LLAMA_CTX:-8192}"
context_shift="${LLAMA_CONTEXT_SHIFT:-false}"
ngl="${LLAMA_NGL:-0}"
host="${LLAMA_HOST:-0.0.0.0}"
server_bin="${LLAMA_SERVER_BIN:-llama-server}"
if [[ -z "$model" && "${router_mode,,}" != true && -t 0 ]]; then
  echo "\nModels in /models:"
  mapfile -t files < <(find /models/manual -type f -iname '*.gguf' ! -iname 'mmproj*' 2>/dev/null | sort; find /models -maxdepth 1 -type f -iname '*.gguf' ! -iname 'mmproj*' | sort)
  if ((${#files[@]})); then
    for i in "${!files[@]}"; do printf '  %d) %s\n' "$((i+1))" "${files[$i]#/models/}"; done
  else echo '  (no local GGUF models yet)'; fi
  echo '  d) Download from Hugging Face'
  read -r -p 'Choose a listed number or d [d]: ' choice || choice=d
  choice="${choice:-d}"
  if [[ "$choice" =~ ^[0-9]+$ ]] && ((choice >= 1 && choice <= ${#files[@]})); then
    model="${files[$((choice-1))]}"
  elif [[ "$choice" == d || "$choice" == D ]]; then
    echo '  1) Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M (recommended for OpenCode, about 4.7 GB)'
    echo '  2) mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF:Q4_K_M (basic chat only; weak for OpenCode, about 1.2 GB)'
    echo '  3) ggml-org/gemma-3-1b-it-GGUF (small)'
    echo '  4) ggml-org/gemma-3-4b-it-GGUF'
    echo '  5) bartowski/Llama-3.2-3B-Instruct-GGUF:Q4_K_M'
    echo '  6) ggml-org/gemma-3-12b-it-GGUF (large)'
    echo '  7) Enter repository (user/repo or user/repo:quant)'
    read -r -p 'Model [1]: ' choice || choice=1
    case "${choice:-1}" in
      1) model=Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M ;;
      2) model=mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF:Q4_K_M ;;
      3) model=ggml-org/gemma-3-1b-it-GGUF ;;
      4) model=ggml-org/gemma-3-4b-it-GGUF ;;
      5) model=bartowski/Llama-3.2-3B-Instruct-GGUF:Q4_K_M ;;
      6) model=ggml-org/gemma-3-12b-it-GGUF ;;
      7) read -r -p 'Hugging Face repo: ' model ;;
      *) echo 'Invalid model choice.' >&2; exit 2 ;;
    esac
  else echo 'Invalid selection.' >&2; exit 2; fi
  read -r -p "Context size [$ctx]: " answer || true; ctx="${answer:-$ctx}"
fi
if [[ "${router_mode,,}" == true || "${router_mode,,}" == yes || "$router_mode" == 1 || "${router_mode,,}" == on ]]; then
  models_dir="${LLAMA_MODELS_DIR:-/models/manual}"
  models_max="${LLAMA_MODELS_MAX:-1}"
  set -- --models-dir "$models_dir" --models-max "$models_max"
elif [[ -z "$model" ]]; then echo 'No model configured. Set LLAMA_MODEL in .env or enable LLAMA_ROUTER_MODE.' >&2; exit 2
elif [[ "${model,,}" == *.gguf ]]; then
  if [[ "$model" != /* ]]; then
    model="${model#models/}"
    model="/models/$model"
  fi
  [[ -f "$model" ]] || { echo "GGUF file not found: $model (put it in ./models/manual)" >&2; exit 2; }
  set -- -m "$model"
elif [[ "$model" == */* ]]; then set -- -hf "$model"
else echo "Model must be a GGUF path or Hugging Face repo: $model" >&2; exit 2; fi
if [[ "${context_shift,,}" == true || "${context_shift,,}" == yes || "$context_shift" == 1 || "${context_shift,,}" == on ]]; then
  set -- "$@" --context-shift
fi
if [[ "${router_mode,,}" == true || "${router_mode,,}" == yes || "$router_mode" == 1 || "${router_mode,,}" == on ]]; then
  echo "Starting llama-server multi-model router at http://localhost:${port} (maximum loaded models: ${models_max})"
else
  echo "Starting llama-server at http://localhost:${port} (context ${ctx}; context shifting ${context_shift})"
fi
# Use the GGUF's Jinja chat template when present. This keeps the server's
# prompt formatting aligned with the model metadata and enables compatible
# tool-use templates for OpenCode.
exec "$server_bin" "$@" --jinja --host "$host" --port "$port" --ctx-size "$ctx" --n-gpu-layers "$ngl"
