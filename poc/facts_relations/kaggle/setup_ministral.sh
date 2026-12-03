#!/usr/bin/env bash
set -euo pipefail

# Kaggle GPU cell: build upstream llama.cpp and start Ministral 3 8B instruct.
# Usage: bash setup_ministral.sh [working-dir]
# Optional: CUDA_VISIBLE_DEVICES=0 PORT=8080 CTX=8192
ROOT="${1:-/kaggle/working}"
PORT="${PORT:-8080}"
CTX="${CTX:-8192}"
REPO="$ROOT/llama.cpp"
MODEL_DIR="$ROOT/models"
LLAMA_COMMIT="${LLAMA_COMMIT:-32da68d07783210475f622c2a9ac0dc004b3d570}"
MODEL="$MODEL_DIR/Ministral-3-8B-Instruct-2512-Q5_K_M.gguf"

mkdir -p "$ROOT" "$MODEL_DIR"

# Kaggle's CUDA 13 image exposes the driver only as libcuda.so.1. CMake's
# CUDAToolkit package looks for an unversioned libcuda.so to create
# CUDA::cuda_driver, so provide the standard stub name without replacing the
# real driver.
if [ ! -e /usr/local/cuda/lib64/libcuda.so ]; then
  DRIVER_LIB="$(ldconfig -p 2>/dev/null | awk '$1 == "libcuda.so.1" {print $NF; exit}')"
  if [ -n "$DRIVER_LIB" ]; then
    mkdir -p /usr/local/cuda/lib64/stubs
    ln -sf "$DRIVER_LIB" /usr/local/cuda/lib64/stubs/libcuda.so
    ln -sf "$DRIVER_LIB" /usr/local/cuda/lib64/libcuda.so
  fi
fi
export CMAKE_LIBRARY_PATH="/usr/local/cuda/lib64/stubs:/usr/local/cuda/lib64:${CMAKE_LIBRARY_PATH:-}"

if [ ! -d "$REPO/.git" ]; then
  git clone https://github.com/ggml-org/llama.cpp.git "$REPO"
fi
git -C "$REPO" checkout "$LLAMA_COMMIT"
cd "$REPO"
cmake -B build-cuda -DGGML_CUDA=ON -DGGML_CUDA_NO_VMM=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-cuda --target llama-server -j "$(nproc)"

python -m pip install -q -U huggingface_hub
if [ ! -f "$MODEL" ]; then
  hf download mistralai/Ministral-3-8B-Instruct-2512-GGUF \
    --include '*Q5_K_M.gguf' --local-dir "$MODEL_DIR"
fi

pkill -f 'llama-server.*Ministral-3-8B' 2>/dev/null || true
CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}" \
  nohup "$REPO/build-cuda/bin/llama-server" \
    -m "$MODEL" -ngl 99 -fa 1 -c "$CTX" -np 1 --jinja \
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
