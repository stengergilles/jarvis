#!/usr/bin/env bash
set -euo pipefail

# Kaggle GPU cell: build OVH's llama.cpp fork and start Olala.
# Usage: bash setup_olala.sh [working-dir]
# Optional: CUDA_VISIBLE_DEVICES=0 PORT=8080 CTX=8192
ROOT="${1:-/kaggle/working}"
PORT="${PORT:-8080}"
CTX="${CTX:-8192}"
REPO="$ROOT/llama.cpp-olala"
MODEL_DIR="$ROOT/models"
OLALA_LLAMA_COMMIT="${OLALA_LLAMA_COMMIT:-bd20ca9b471fdcb3f03b75f82d3cf575414bc573}"
MODEL="$MODEL_DIR/Olala-v1.0-mini-7A1B-bf16.gguf"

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
  git clone -b olala-master https://github.com/OVHai-LLM/llama.cpp.git "$REPO"
fi
git -C "$REPO" checkout "$OLALA_LLAMA_COMMIT"
cd "$REPO"
cmake -B build-cuda \
  -DGGML_CUDA=ON \
  -DGGML_CUDA_NO_VMM=ON \
  -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_USE_PREBUILT_UI=OFF
cmake --build build-cuda --target llama-server -j "$(nproc)"

python -m pip install -q -U huggingface_hub
if [ ! -f "$MODEL" ]; then
  hf download OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF \
    Olala-v1.0-mini-7A1B-bf16.gguf --local-dir "$MODEL_DIR"
fi

pkill -f 'llama-server.*Olala-v1.0-mini' 2>/dev/null || true
CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}" \
  nohup "$REPO/build-cuda/bin/llama-server" \
    -m "$MODEL" -ngl 99 -fa 1 -c "$CTX" -np 1 --jinja \
    --host 127.0.0.1 --port "$PORT" \
    > "$ROOT/olala-server.log" 2>&1 &
echo $! > "$ROOT/olala-server.pid"

for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
    echo "Olala ready on http://127.0.0.1:$PORT/v1"
    exit 0
  fi
  sleep 2
done
echo "Olala server did not become healthy; see $ROOT/olala-server.log" >&2
exit 1
