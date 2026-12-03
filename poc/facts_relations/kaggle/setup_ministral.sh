#!/usr/bin/env bash
set -euo pipefail

# Kaggle GPU cell: use the official upstream CUDA prebuilt for Ministral.
# No CUDA build is needed for this model: the llama.cpp release already
# supports the mistral3 architecture.
# Usage: bash setup_ministral.sh [working-dir]
# Optional: CUDA_VISIBLE_DEVICES=0 PORT=8080 CTX=8192
ROOT="${1:-/kaggle/working}"
PORT="${PORT:-8080}"
CTX="${CTX:-8192}"
MODEL_DIR="$ROOT/models"
MODEL="$MODEL_DIR/Ministral-3-8B-Instruct-2512-Q5_K_M.gguf"
LLAMA_RELEASE="${LLAMA_RELEASE:-b12110}"
PREBUILT="$ROOT/llama-prebuilt"

mkdir -p "$ROOT" "$MODEL_DIR" "$PREBUILT"

# Official Linux CUDA binaries from the upstream llama.cpp release.
# cudart is shipped separately because the Kaggle image may not expose the
# same CUDA runtime version to a non-system build.
if [ ! -x "$PREBUILT/llama-server" ]; then
  for asset in \
    "llama-${LLAMA_RELEASE}-bin-ubuntu-cuda-12.8-x64.tar.gz" \
    "cudart-llama-${LLAMA_RELEASE}-bin-ubuntu-cuda-12.8-x64.tar.gz"
  do
    target="$PREBUILT/$asset"
    if [ ! -f "$target" ]; then
      curl -fL --retry 3 -o "$target" \
        "https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_RELEASE}/${asset}"
    fi
    tar -xzf "$target" -C "$PREBUILT"
  done
fi

SERVER_BIN="$(find "$PREBUILT" -type f -name llama-server -perm -111 | head -n 1)"
if [ -z "$SERVER_BIN" ]; then
  SERVER_BIN="$(find "$PREBUILT" -type f -name llama-server | head -n 1)"
  chmod +x "$SERVER_BIN"
fi
[ -n "$SERVER_BIN" ] || { echo "prebuilt llama-server not found" >&2; exit 1; }

LIB_DIRS="$(find "$PREBUILT" -type f \( -name '*.so' -o -name '*.so.*' \) -printf '%h\n' | sort -u | paste -sd: -)"
export LD_LIBRARY_PATH="${LIB_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

python -m pip install -q -U huggingface_hub
if [ ! -f "$MODEL" ]; then
  hf download mistralai/Ministral-3-8B-Instruct-2512-GGUF \
    Ministral-3-8B-Instruct-2512-Q5_K_M.gguf --local-dir "$MODEL_DIR"
fi

pkill -f 'llama-server.*Ministral-3-8B' 2>/dev/null || true
CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}" \
  nohup "$SERVER_BIN" \
    -m "$MODEL" -ngl 99 -fa on -c "$CTX" -np 1 --jinja \
    --host 127.0.0.1 --port "$PORT" \
    > "$ROOT/ministral-server.log" 2>&1 &
echo $! > "$ROOT/ministral-server.pid"

for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
    echo "Ministral ready on http://127.0.0.1:$PORT/v1"
    exit 0
  fi
  sleep 2
done
echo "Ministral server did not become healthy; see $ROOT/ministral-server.log" >&2
exit 1
