#!/usr/bin/env python3
"""Lightweight /health endpoint and read-only status/connect page for CoreNova Strata AMI."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


def read_env() -> dict[str, str]:
    env: dict[str, str] = {}
    try:
        with open("/etc/corenova/strata.env", encoding="utf-8") as fh:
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


def host_ram_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024 / 1024, 1)
    except Exception:
        pass
    return 0.0


def strata_ready(port: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


STATUS_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Strata Inference Engine packaged by CoreNova</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:#0b1120; color:#e2e8f0; margin:0; padding:32px 16px; }
    .wrap { max-width:860px; margin:0 auto; }
    .card { background:#111827; border:1px solid #1f2937; border-radius:12px; padding:24px; margin-bottom:20px; }
    h1 { margin:0 0 8px; font-size:24px; color:#f8fafc; }
    .badge { display:inline-block; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; }
    .ready { background:#065f46; color:#6ee7b7; }
    .starting { background:#78350f; color:#fcd34d; }
    pre { background:#020617; border:1px solid #1e293b; border-radius:8px; padding:14px; overflow-x:auto; font-size:13px; color:#93c5fd; }
    .meta { color:#94a3b8; font-size:14px; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <h1>Strata Inference Engine <span class="meta">packaged by CoreNova</span></h1>
      <p><span class="badge __BADGE_CLASS__">__STATUS_TEXT__</span> &nbsp; <span class="meta">Family: <b>__FAMILY__</b> &middot; Model: <b>__MODEL__</b> &middot; Host RAM: <b>__RAM_GB__ GiB</b></span></p>
      <p class="meta">OpenAI-compatible (<code>/v1/chat/completions</code>) and Anthropic-compatible (<code>/v1/messages</code>) private inference endpoint. Retrieve your auto-generated API key via SSH or AWS Systems Manager: <code>sudo corenova-strata-ctl show-key</code>.</p>
    </div>
    <div class="card">
      <h3>Quick API Test (OpenAI Compatible)</h3>
      <pre>curl http://YOUR_INSTANCE_IP/v1/chat/completions \\
  -H "Authorization: Bearer YOUR_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model":"strata","messages":[{"role":"user","content":"Hello from AWS VPC!"}]}'</pre>
      <h3>Coding Agents (Anthropic Compatible)</h3>
      <pre>export ANTHROPIC_BASE_URL="http://YOUR_INSTANCE_IP"
export ANTHROPIC_AUTH_TOKEN="YOUR_API_KEY"</pre>
      <p class="meta">Run <code>sudo corenova-strata-ctl connect</code> inside the instance for pre-filled client snippets, or <code>sudo corenova-strata-ctl enable-tls your.domain.com</code> to enable automatic HTTPS.</p>
    </div>
  </div>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        env = read_env()
        port = env.get("STRATA_PORT", "8080")
        ready = strata_ready(port)

        if self.path in ("/health", "/healthz"):
            payload = {
                "service": "corenova-strata-inference",
                "status": "ready" if ready else "starting",
                "family": env.get("STRATA_FAMILY", "unknown"),
                "model": env.get("STRATA_MODEL", "unknown"),
                "parallel": int(env.get("STRATA_PARALLEL", "1") or 1),
                "idle_stop_minutes": int(env.get("IDLE_STOP_MINUTES", "0") or 0),
                "host_ram_gb": host_ram_gb(),
                "gpu": gpu_info(),
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200 if ready else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/":
            html = (
                STATUS_HTML.replace("__BADGE_CLASS__", "ready" if ready else "starting")
                .replace("__STATUS_TEXT__", "READY" if ready else "DOWNLOADING / LOADING MODEL")
                .replace("__FAMILY__", env.get("STRATA_FAMILY", "unknown"))
                .replace("__MODEL__", env.get("STRATA_MODEL", "unknown"))
                .replace("__RAM_GB__", str(host_ram_gb()))
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ.get("HEALTH_PORT", "8081"))), Handler).serve_forever()
