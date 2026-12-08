#!/usr/bin/env bash
# Launch Strata Single-GPU MoE Inference Server container
set -euo pipefail

# shellcheck disable=SC1091
source /etc/corenova/strata.env

# Optional: sync private model weights from customer S3 bucket inside VPC
LOCAL_MODEL_DIR="${STRATA_MODEL_PATH:-}"
if [[ -n "${STRATA_MODEL_S3_URI:-}" ]]; then
  LOCAL_MODEL_DIR="/var/lib/strata/custom-models"
  mkdir -p "$LOCAL_MODEL_DIR"
  echo "[corenova-strata] Syncing model files from ${STRATA_MODEL_S3_URI} ..."
  aws s3 sync "${STRATA_MODEL_S3_URI}" "$LOCAL_MODEL_DIR" --only-show-errors
fi

DOCKER_ARGS=(
  --rm
  --name corenova-strata
  --gpus all
  --ulimit memlock=-1:-1
  --shm-size 2g
  --stop-timeout 120
  -p "127.0.0.1:${STRATA_PORT:-8080}:8080"
  -v /var/lib/strata:/data
  -e "FAMILY=${STRATA_FAMILY:-inkling-2-mini}"
  -e "MODEL=${STRATA_MODEL:-SQ-10}"
  -e "API_KEY=${STRATA_API_KEY}"
)

if [[ -n "${HF_TOKEN:-}" ]]; then
  DOCKER_ARGS+=(-e "HF_TOKEN=${HF_TOKEN}")
fi

if [[ -n "${LOCAL_MODEL_DIR}" && -d "${LOCAL_MODEL_DIR}" ]]; then
  DOCKER_ARGS+=(-v "${LOCAL_MODEL_DIR}:/models:ro" -e "MODEL_PATH=/models")
fi

EXTRA_FLAGS=()
if [[ -n "${STRATA_PARALLEL:-}" && "${STRATA_PARALLEL}" != "1" ]]; then
  EXTRA_FLAGS+=(--parallel "${STRATA_PARALLEL}")
fi
if [[ -n "${STRATA_EXTRA_ARGS:-}" ]]; then
  # shellcheck disable=SC2206
  EXTRA_ARR=(${STRATA_EXTRA_ARGS})
  EXTRA_FLAGS+=("${EXTRA_ARR[@]}")
fi

if [[ ${#EXTRA_FLAGS[@]} -gt 0 ]]; then
  DOCKER_ARGS+=(-e "EXTRA_ARGS=${EXTRA_FLAGS[*]}")
fi

exec /usr/bin/docker run "${DOCKER_ARGS[@]}" "${STRATA_IMAGE:-ghcr.io/niko1221/strata:0.2.29-cuda13}"
