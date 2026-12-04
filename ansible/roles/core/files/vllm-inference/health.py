#!/usr/bin/env python3
"""Lightweight /health endpoint for CoreNova vLLM Private Inference Server."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


def read_env() -> dict[str, str]:
    env: dict[str, str] = {}
    try:
        with open("/etc/corenova/vllm.env", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    except OSError:
        pass
    return env


def gpu_info() -> dict[str, object]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
        ).strip()
        gpus = []
        for row in out.splitlines():
            parts = [p.strip() for p in row.split(",")]
            if len(parts) == 4:
                gpus.append(
                    {
                        "name": parts[0],
                        "memory_used_mb": int(parts[1]),
                        "memory_total_mb": int(parts[2]),
                        "utilization_pct": int(parts[3]),
                    }
                )
        return {"available": bool(gpus), "devices": gpus}
    except Exception:
        return {"available": False, "devices": []}


def vllm_ready(port: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path not in ("/health", "/"):
            self.send_response(404)
            self.end_headers()
            return
        env = read_env()
        port = env.get("VLLM_PORT", "8000")
        ready = vllm_ready(port)
        payload = {
            "service": "corenova-vllm-inference",
            "status": "ready" if ready else "starting",
            "model": env.get("VLLM_MODEL", "unknown"),
            "idle_stop_minutes": int(env.get("IDLE_STOP_MINUTES", "0") or 0),
            "gpu": gpu_info(),
        }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200 if ready else 503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ.get("HEALTH_PORT", "8081"))), Handler).serve_forever()
