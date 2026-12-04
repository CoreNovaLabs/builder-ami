#!/usr/bin/env bash
# First-boot bootstrap for CoreNova vLLM Private Inference Server
set -euo pipefail

mkdir -p /etc/corenova /var/lib/vllm/models
ENV_FILE="/etc/corenova/vllm.env"
KEY_FILE="/etc/corenova/vllm-api-key"

# 1. Generate a secure random API key on first boot if not already set
if [[ ! -f "$KEY_FILE" ]]; then
  umask 077
  printf 'cnv-%s\n' "$(openssl rand -hex 24)" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
fi
DEFAULT_KEY="$(cat "$KEY_FILE")"

# 2. Mount optional secondary EBS volume for persistent model cache
for dev in /dev/nvme1n1 /dev/xvdf; do
  if [[ -b "$dev" ]] && ! mountpoint -q /var/lib/vllm/models; then
    if ! blkid "$dev" >/dev/null 2>&1; then
      mkfs.ext4 -F "$dev"
    fi
    mount "$dev" /var/lib/vllm/models
    if ! grep -q '/var/lib/vllm/models' /etc/fstab; then
      UUID="$(blkid -s UUID -o value "$dev")"
      echo "UUID=${UUID} /var/lib/vllm/models ext4 defaults,nofail 0 2" >> /etc/fstab
    fi
    break
  fi
done

# 3. Ensure /etc/corenova/vllm.env exists with sane Apache-2.0 defaults
if [[ ! -f "$ENV_FILE" ]]; then
  cat >"$ENV_FILE" <<EOF
VLLM_IMAGE=vllm/vllm-openai:latest
VLLM_MODEL=Qwen/Qwen2.5-7B-Instruct
VLLM_API_KEY=${DEFAULT_KEY}
VLLM_PORT=8000
VLLM_GPU_MEMORY_UTILIZATION=0.90
VLLM_MAX_MODEL_LEN=8192
VLLM_EXTRA_ARGS=
HF_TOKEN=
IDLE_STOP_MINUTES=0
SERVICE_PORT=8000
EOF
  chmod 600 "$ENV_FILE"
else
  if ! grep -q '^VLLM_API_KEY=' "$ENV_FILE"; then
    echo "VLLM_API_KEY=${DEFAULT_KEY}" >> "$ENV_FILE"
  fi
fi

ln -sf "$ENV_FILE" /etc/corenova/service.env
