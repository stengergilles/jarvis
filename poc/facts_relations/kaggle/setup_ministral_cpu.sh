#!/usr/bin/env bash
set -euo pipefail

# Kaggle CPU cell: run Ministral with the official CPU prebuilt.
# No GPU, no CUDA, no compilation.
# Usage: bash setup_ministral_cpu.sh [working-dir]
# Optional: PORT=8080 CTX=8192
ROOT="${1:-/kaggle/working}"
PORT="${PORT:-8080}"
CTX="${CTX:-8192}"
MODEL_DIR="$ROOT/models"
MODEL="$MODEL_DIR/Ministral-3-8B-Instruct-2512-Q5_K_M.gguf"
LLAMA_RELEASE="${LLAMA_RELEASE:-b12110}"
PREBUILT="$ROOT/llama-cpu"

mkdir -p "$ROOT" "$MODEL_DIR" "$PREBUILT"

if [ ! -x "$PREBUILT/llama-server" ]; then
  ASSET="llama-${LLAMA_RELEASE}-bin-ubuntu-x64.tar.gz"
  curl -fL --retry 3 -o "$PREBUILT/$ASSET" \
    "https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_RELEASE}/${ASSET}"
  tar -xzf "$PREBUILT/$ASSET" -C "$PREBUILT"
fi

SERVER_BIN="$(find "$PREBUILT" -type f -name llama-server -perm -111 | head -n 1)"
if [ -z "$SERVER_BIN" ]; then
  SERVER_BIN="$(find "$PREBUILT" -type f -name llama-server | head -n 1)"
  chmod +x "$SERVER_BIN"
fi
[ -n "$SERVER_BIN" ] || { echo "CPU llama-server not found" >&2; exit 1; }

LIB_DIRS="$(find "$PREBUILT" -type f \( -name '*.so' -o -name '*.so.*' \) -printf '%h\n' | sort -u | paste -sd: -)"
export LD_LIBRARY_PATH="${LIB_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

python -m pip install -q -U huggingface_hub
if [ ! -f "$MODEL" ]; then
  hf download mistralai/Ministral-3-8B-Instruct-2512-GGUF \
    Ministral-3-8B-Instruct-2512-Q5_K_M.gguf --local-dir "$MODEL_DIR"
fi

pkill -f 'llama-server.*Ministral-3-8B' 2>/dev/null || true
nohup "$SERVER_BIN" \
  -m "$MODEL" -ngl 0 -t "$(nproc)" -c "$CTX" -np 1 --jinja \
  --host 127.0.0.1 --port "$PORT" \
  > "$ROOT/ministral-cpu-server.log" 2>&1 &
echo $! > "$ROOT/ministral-cpu-server.pid"

for _ in $(seq 1 300); do
  if curl -fsS "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
    echo "Ministral CPU ready on http://127.0.0.1:$PORT/v1"
    exit 0
  fi
  sleep 2
done
echo "Ministral CPU server did not become healthy; see $ROOT/ministral-cpu-server.log" >&2
exit 1
