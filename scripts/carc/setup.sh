#!/usr/bin/env bash
# One-time setup on a USC CARC compute node (not a login node). Safe to run again.
#   salloc --partition=debug --cpus-per-task=4 --mem=8G --time=1:00:00
#   ./scripts/carc/setup.sh
cd "$(dirname "$0")/../.." || exit 1
source scripts/carc/env.sh
set -euo pipefail

python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10+ is required. Set CARC_MODULES to modules that provide it."; exit 1; }
command -v apptainer >/dev/null || { echo "apptainer is not on PATH. Set CARC_MODULES to modules that provide it."; exit 1; }
mkdir -p "$CARC_DATA"
# Keep container layers out of the home directory quota, and remove them afterwards.
APPTAINER_CACHEDIR=$(mktemp -d "$CARC_DATA/cache.XXXXXX")
export APPTAINER_CACHEDIR
trap 'rm -rf "$APPTAINER_CACHEDIR"' EXIT

fetch_model() {
  if [[ ! -f "$MODEL_FILE" ]]; then
    curl -fsSL --retry 3 -C - -o "$MODEL_FILE.part" "$MODEL_URL"
    echo "$MODEL_SHA256  $MODEL_FILE.part" | sha256sum -c --quiet || { rm -f "$MODEL_FILE.part"; return 1; }
    mv "$MODEL_FILE.part" "$MODEL_FILE"
  fi
  echo "ready: AI model"
}

fetch_llama() {
  if [[ ! -f "$LLAMA_SIF" ]]; then
    apptainer --silent pull "$LLAMA_SIF.part" "$LLAMA_IMAGE"
    mv "$LLAMA_SIF.part" "$LLAMA_SIF"
  fi
  echo "ready: AI model server"
}

install_backend() {
  [[ -x .venv/bin/python ]] || python3 -m venv .venv
  .venv/bin/python -m pip install -q -e ./backend
  .venv/bin/python -m ingestion.build_index
  echo "ready: backend"
}

build_ui() {
  apptainer --silent exec --bind "$PWD" --pwd "$PWD/frontend" "$NODE_IMAGE" \
    sh -c 'npm ci --no-audit --no-fund --silent && npm run build --silent'
  echo "ready: web page"
}

echo "Installing. This downloads about 1.5 GB."
# The four steps are independent, so run them together and fail if any of them fails.
pids=()
for step in fetch_model fetch_llama install_backend build_ui; do (set -e; "$step") & pids+=($!); done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
[[ $failed == 0 ]] || { echo "Setup failed. See the error above, then run it again."; exit 1; }
echo "Done. Start it with: sbatch scripts/carc/inferops.job"
