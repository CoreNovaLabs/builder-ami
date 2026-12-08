#!/usr/bin/env bash
# First-boot bootstrap for CoreNova Strata Single-GPU MoE Inference Server
set -euo pipefail

mkdir -p /etc/corenova /var/lib/strata /var/lib/strata/custom-models
ENV_FILE="/etc/corenova/strata.env"
KEY_FILE="/etc/corenova/strata-api-key"

# 1. Generate a secure random API key on first boot if not already set
if [[ ! -f "$KEY_FILE" ]]; then
  umask 077
  printf 'cns-%s\n' "$(openssl rand -hex 24)" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
fi
DEFAULT_KEY="$(cat "$KEY_FILE")"

# 2. Auto-mount EC2 NVMe instance store or secondary EBS volume at /var/lib/strata
ROOT_SRC="$(findmnt -n -o SOURCE / | sed 's/p\?[0-9]*$//')"
if ! mountpoint -q /var/lib/strata; then
  for dev in /dev/nvme1n1 /dev/nvme2n1 /dev/xvdf; do
    if [[ -b "$dev" && "$dev" != "$ROOT_SRC" ]]; then
      if ! lsblk -n -o MOUNTPOINT "$dev" | grep -q '/'; then
        if ! blkid "$dev" >/dev/null 2>&1; then
          mkfs.ext4 -F "$dev"
        fi
        mount "$dev" /var/lib/strata
        mkdir -p /var/lib/strata/custom-models
        # Only add non-ephemeral EBS volumes to fstab; NVMe instance store is ephemeral on stop/start
        if ! udevadm info --query=property --name="$dev" 2>/dev/null | grep -qi "EC2 NVMe Instance Storage"; then
          if ! grep -q '/var/lib/strata' /etc/fstab; then
            UUID="$(blkid -s UUID -o value "$dev")"
            echo "UUID=${UUID} /var/lib/strata ext4 defaults,nofail 0 2" >> /etc/fstab
          fi
        fi
        break
      fi
    fi
  done
fi

# 3. Auto-detect GPU VRAM and Host RAM to pick a safe default model that will not OOM
RAM_GB="$(awk '/MemTotal:/ {printf "%d", $2/1024/1024}' /proc/meminfo 2>/dev/null || echo 16)"
VRAM_MB="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -n1 | tr -d ' ' || echo 0)"

DEFAULT_FAMILY="inkling-2-mini"
DEFAULT_MODEL="SQ-10"
DEFAULT_PARALLEL="2"

if [[ "${RAM_GB:-0}" -ge 56 && "${VRAM_MB:-0}" -ge 20000 ]]; then
  DEFAULT_FAMILY="inkling-2-mini"
  DEFAULT_MODEL="SQ-20"
elif [[ "${RAM_GB:-0}" -ge 28 && "${VRAM_MB:-0}" -ge 15000 ]]; then
  DEFAULT_FAMILY="inkling-2-mini"
  DEFAULT_MODEL="SQ-15"
fi

# 4. Ensure /etc/corenova/strata.env exists with hardware-matched defaults
if [[ ! -f "$ENV_FILE" ]]; then
  cat >"$ENV_FILE" <<EOF
STRATA_IMAGE=ghcr.io/niko1221/strata:0.2.29-cuda13
STRATA_FAMILY=${DEFAULT_FAMILY}
STRATA_MODEL=${DEFAULT_MODEL}
STRATA_API_KEY=${DEFAULT_KEY}
STRATA_PORT=8080
STRATA_PARALLEL=${DEFAULT_PARALLEL}
STRATA_MODEL_PATH=
STRATA_MODEL_S3_URI=
STRATA_EXTRA_ARGS=
HF_TOKEN=
IDLE_STOP_MINUTES=0
SERVICE_PORT=8080
EOF
  chmod 600 "$ENV_FILE"
else
  if ! grep -q '^STRATA_API_KEY=' "$ENV_FILE"; then
    echo "STRATA_API_KEY=${DEFAULT_KEY}" >> "$ENV_FILE"
  fi
fi

ln -sf "$ENV_FILE" /etc/corenova/service.env

# 5. Friendly SSH MOTD
cat >/etc/motd <<'EOF'
======================================================================
  Strata Inference Engine packaged by CoreNova (Single-GPU MoE)
======================================================================
  Status & GPU info : sudo corenova-strata-ctl status
  Show API key      : sudo corenova-strata-ctl show-key
  Client setup      : sudo corenova-strata-ctl connect
  Switch model      : sudo corenova-strata-ctl set-model <family> <model>
  Idle auto-stop    : sudo corenova-strata-ctl set-idle-stop <minutes>
  Service logs      : sudo corenova-strata-ctl logs
======================================================================
EOF
