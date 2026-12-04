#!/usr/bin/env bash
# CoreNova Idle Auto-Stop Guard
# Stops the EC2 instance if GPU utilization and active service connections
# remain idle for IDLE_STOP_MINUTES (0 = disabled).
set -euo pipefail

ENV_FILE="${CORENOVA_ENV_FILE:-/etc/corenova/service.env}"
STATE_FILE="/run/corenova-idle-since"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

IDLE_STOP_MINUTES="${IDLE_STOP_MINUTES:-0}"
SERVICE_PORT="${SERVICE_PORT:-8000}"

if ! [[ "$IDLE_STOP_MINUTES" =~ ^[0-9]+$ ]] || (( IDLE_STOP_MINUTES <= 0 )); then
  rm -f "$STATE_FILE"
  exit 0
fi

is_busy=0

# 1. Check GPU utilization if nvidia-smi is available
if command -v nvidia-smi >/dev/null 2>&1; then
  max_util=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null \
    | awk 'BEGIN{m=0} {if($1+0 > m) m=$1+0} END{print m}')
  if (( max_util > 5 )); then
    is_busy=1
  fi
fi

# 2. Check active TCP connections to the inference/API port
if (( is_busy == 0 )); then
  active_conns=$(ss -Htn state established "( sport = :${SERVICE_PORT} )" 2>/dev/null | wc -l | tr -d ' ')
  if (( active_conns > 0 )); then
    is_busy=1
  fi
fi

now=$(date +%s)
if (( is_busy == 1 )); then
  rm -f "$STATE_FILE"
  exit 0
fi

if [[ ! -f "$STATE_FILE" ]]; then
  echo "$now" > "$STATE_FILE"
  exit 0
fi

idle_since=$(cat "$STATE_FILE" 2>/dev/null || echo "$now")
idle_seconds=$(( now - idle_since ))
threshold_seconds=$(( IDLE_STOP_MINUTES * 60 ))

if (( idle_seconds >= threshold_seconds )); then
  logger -t corenova-idle-stop "Instance idle for ${idle_seconds}s (threshold ${threshold_seconds}s); initiating clean shutdown."
  rm -f "$STATE_FILE"
  /sbin/shutdown -h now "CoreNova idle auto-stop triggered after ${IDLE_STOP_MINUTES} minutes of inactivity"
fi
