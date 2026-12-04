#!/usr/bin/env bash
# First-boot bootstrap for CoreNova Whisper Speech-to-Text API Server
set -euo pipefail

mkdir -p /etc/corenova /var/lib/whisper/models
ENV_FILE="/etc/corenova/whisper.env"
KEY_FILE="/etc/corenova/whisper-api-key"

# 1. Generate a secure random API key on first boot if not already set
if [[ ! -f "$KEY_FILE" ]]; then
  umask 077
  printf 'cnw-%s\n' "$(openssl rand -hex 24)" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
fi
DEFAULT_KEY="$(cat "$KEY_FILE")"

# 2. Mount optional secondary EBS volume for persistent model cache
for dev in /dev/nvme1n1 /dev/xvdf; do
  if [[ -b "$dev" ]] && ! mountpoint -q /var/lib/whisper/models; then
    if ! blkid "$dev" >/dev/null 2>&1; then
      mkfs.ext4 -F "$dev"
    fi
    mount "$dev" /var/lib/whisper/models
    if ! grep -q '/var/lib/whisper/models' /etc/fstab; then
      UUID="$(blkid -s UUID -o value "$dev")"
      echo "UUID=${UUID} /var/lib/whisper/models ext4 defaults,nofail 0 2" >> /etc/fstab
    fi
    break
  fi
done

# 3. Auto-detect GPU vs CPU for optimal default model
DEFAULT_MODEL="small"
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  DEFAULT_MODEL="large-v3-turbo"
fi

if [[ ! -f "$ENV_FILE" ]]; then
  cat >"$ENV_FILE" <<EOF
WHISPER_API_KEY=${DEFAULT_KEY}
WHISPER_DEFAULT_MODEL=${DEFAULT_MODEL}
WHISPER_DEVICE=auto
WHISPER_COMPUTE_TYPE=auto
WHISPER_MODEL_DIR=/var/lib/whisper/models
WHISPER_PORT=8000
S3_INPUT_BUCKET=
S3_INPUT_PREFIX=inbox/
S3_OUTPUT_BUCKET=
S3_OUTPUT_PREFIX=transcripts/
IDLE_STOP_MINUTES=0
SERVICE_PORT=8000
EOF
  chmod 600 "$ENV_FILE"
else
  if ! grep -q '^WHISPER_API_KEY=' "$ENV_FILE"; then
    echo "WHISPER_API_KEY=${DEFAULT_KEY}" >> "$ENV_FILE"
  fi
fi

ln -sf "$ENV_FILE" /etc/corenova/service.env
