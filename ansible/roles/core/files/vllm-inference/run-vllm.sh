#!/usr/bin/env bash
# Launch vLLM OpenAI-compatible inference server container
set -euo pipefail

# shellcheck disable=SC1091
source /etc/corenova/vllm.env

DOCKER_ARGS=(
  --rm
  --name corenova-vllm
  --gpus all
  --ipc=host
  -p "127.0.0.1:${VLLM_PORT:-8000}:8000"
  -v /var/lib/vllm/models:/root/.cache/huggingface
  -e "HUGGING_FACE_HUB_TOKEN=${HF_TOKEN:-}"
)

VLLM_ARGS=(
  --model "${VLLM_MODEL:-Qwen/Qwen2.5-7B-Instruct}"
  --api-key "${VLLM_API_KEY}"
  --gpu-memory-utilization "${VLLM_GPU_MEMORY_UTILIZATION:-0.90}"
  --max-model-len "${VLLM_MAX_MODEL_LEN:-8192}"
  --host 0.0.0.0
  --port 8000
)

if [[ -n "${VLLM_EXTRA_ARGS:-}" ]]; then
  # shellcheck disable=SC2206
  EXTRA_ARR=(${VLLM_EXTRA_ARGS})
  VLLM_ARGS+=("${EXTRA_ARR[@]}")
fi

exec /usr/bin/docker run "${DOCKER_ARGS[@]}" "${VLLM_IMAGE:-vllm/vllm-openai:latest}" "${VLLM_ARGS[@]}"
