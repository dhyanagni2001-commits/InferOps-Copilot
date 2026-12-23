# Shared by setup.sh and inferops.job. Override any value by exporting it first.
# Off CARC there is no `module` command; python3 and apptainer must then already be on PATH.
if type module >/dev/null 2>&1; then
  module purge
  # shellcheck disable=SC2086
  module load ${CARC_MODULES:-gcc/13.3.0 python/3.11.9 apptainer}
fi

CARC_DATA=${CARC_DATA:-$PWD/data/carc}
MODEL_FILE=$CARC_DATA/qwen2.5-1.5b-instruct-q4_k_m.gguf
MODEL_URL=https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf
MODEL_SHA256=6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e
# llama.cpp b13642, CPU build. It selects the fastest code path for the node's processor at startup.
LLAMA_IMAGE=docker://ghcr.io/ggml-org/llama.cpp@sha256:f023d5250214d4f28efa3edba6d095d8fe60cd8717d18f195135bf51827c4170
LLAMA_SIF=$CARC_DATA/llama-server.sif
NODE_IMAGE=docker://node:22-alpine
