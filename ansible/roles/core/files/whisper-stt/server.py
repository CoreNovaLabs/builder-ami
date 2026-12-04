#!/usr/bin/env python3
"""CoreNova Private Whisper Speech-to-Text API Server (MIT, OpenAI-compatible).

Runs 100% inside the buyer's AWS VPC using faster-whisper (CTranslate2).
Auto-detects NVIDIA CUDA GPUs (float16) with seamless CPU fallback (int8).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from typing import Any

import ctranslate2
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from faster_whisper import WhisperModel

API_KEY = os.environ.get("WHISPER_API_KEY", "").strip()
DEFAULT_MODEL = os.environ.get("WHISPER_DEFAULT_MODEL", "large-v3-turbo").strip()
MODEL_DIR = os.environ.get("WHISPER_MODEL_DIR", "/var/lib/whisper/models")
ALLOWED_MODELS = {
    "tiny",
    "tiny.en",
    "base",
    "base.en",
    "small",
    "small.en",
    "medium",
    "medium.en",
    "large-v2",
    "large-v3",
    "large-v3-turbo",
}

app = FastAPI(title="CoreNova Private Whisper Speech-to-Text API", version="1.0.0")
_model_cache: dict[str, WhisperModel] = {}
_model_lock = threading.Lock()
_start_time = time.time()


def detect_runtime() -> tuple[str, str]:
    req_dev = os.environ.get("WHISPER_DEVICE", "auto").lower()
    req_ct = os.environ.get("WHISPER_COMPUTE_TYPE", "auto").lower()
    has_cuda = False
    try:
        has_cuda = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        has_cuda = False
    device = ("cuda" if has_cuda else "cpu") if req_dev == "auto" else req_dev
    if req_ct == "auto":
        compute_type = "float16" if device == "cuda" else "int8"
    else:
        compute_type = req_ct
    return device, compute_type


DEVICE, COMPUTE_TYPE = detect_runtime()


def verify_auth(authorization: str | None = Header(default=None)) -> None:
    if not API_KEY:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer API key")
    token = authorization.removeprefix("Bearer ").strip()
    if token != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")


def resolve_model_name(requested: str | None) -> str:
    if not requested or requested in ("whisper-1", "default"):
        return DEFAULT_MODEL
    if requested not in ALLOWED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported model '{requested}'. Allowed: {sorted(ALLOWED_MODELS)}",
        )
    return requested


def get_model(model_name: str) -> WhisperModel:
    with _model_lock:
        if model_name not in _model_cache:
            _model_cache[model_name] = WhisperModel(
                model_name,
                device=DEVICE,
                compute_type=COMPUTE_TYPE,
                download_root=MODEL_DIR,
            )
        return _model_cache[model_name]


def format_timestamp(seconds: float, *, vtt: bool = False) -> str:
    ms = int(round(seconds * 1000))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{hrs:02d}:{mins:02d}:{secs:02d}{sep}{millis:03d}"


def render_subtitles(segments: list[dict[str, Any]], *, vtt: bool = False) -> str:
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    for idx, seg in enumerate(segments, start=1):
        start = format_timestamp(seg["start"], vtt=vtt)
        end = format_timestamp(seg["end"], vtt=vtt)
        if not vtt:
            lines.append(str(idx))
        lines.append(f"{start} --> {end}")
        lines.append(seg["text"].strip())
        lines.append("")
    return "\n".join(lines)


def gpu_name() -> str | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            text=True,
            timeout=2,
        ).strip()
        return out.splitlines()[0] if out else None
    except Exception:
        return None


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "service": "corenova-whisper-stt",
        "status": "ready",
        "device": DEVICE,
        "compute_type": COMPUTE_TYPE,
        "gpu_name": gpu_name(),
        "default_model": DEFAULT_MODEL,
        "loaded_models": sorted(_model_cache.keys()),
        "idle_stop_minutes": int(os.environ.get("IDLE_STOP_MINUTES", "0") or 0),
        "uptime_seconds": int(time.time() - _start_time),
    }


@app.get("/v1/models", dependencies=[Depends(verify_auth)])
def list_models() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {"id": m, "object": "model", "owned_by": "faster-whisper"}
            for m in ["whisper-1", *sorted(ALLOWED_MODELS)]
        ],
    }


async def run_whisper_task(
    *,
    task: str,
    file: UploadFile,
    model: str | None,
    language: str | None,
    prompt: str | None,
    response_format: str,
    temperature: float,
    vad_filter: bool,
) -> Any:
    model_name = resolve_model_name(model)
    suffix = os.path.splitext(file.filename or "audio.wav")[1] or ".wav"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp_path = tmp.name
        while chunk := await file.read(1024 * 1024):
            tmp.write(chunk)

    try:
        wm = get_model(model_name)
        seg_iter, info = wm.transcribe(
            tmp_path,
            task=task,
            language=language or None,
            initial_prompt=prompt or None,
            temperature=temperature,
            vad_filter=vad_filter,
        )
        segments: list[dict[str, Any]] = []
        texts: list[str] = []
        for idx, s in enumerate(seg_iter):
            segments.append(
                {
                    "id": idx,
                    "start": round(float(s.start), 3),
                    "end": round(float(s.end), 3),
                    "text": s.text,
                }
            )
            texts.append(s.text.strip())
        full_text = " ".join(t for t in texts if t).strip()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    fmt = (response_format or "json").lower()
    if fmt == "text":
        return PlainTextResponse(full_text)
    if fmt == "srt":
        return PlainTextResponse(render_subtitles(segments, vtt=False))
    if fmt == "vtt":
        return PlainTextResponse(render_subtitles(segments, vtt=True))
    if fmt == "verbose_json":
        return JSONResponse(
            {
                "task": task,
                "language": info.language,
                "language_probability": round(float(info.language_probability), 4),
                "duration": round(float(info.duration), 3),
                "model": model_name,
                "device": DEVICE,
                "text": full_text,
                "segments": segments,
            }
        )
    return JSONResponse({"text": full_text})


@app.post("/v1/audio/transcriptions", dependencies=[Depends(verify_auth)])
async def transcriptions(
    file: UploadFile = File(...),
    model: str | None = Form(default="whisper-1"),
    language: str | None = Form(default=None),
    prompt: str | None = Form(default=None),
    response_format: str = Form(default="json"),
    temperature: float = Form(default=0.0),
    vad_filter: bool = Form(default=True),
) -> Any:
    return await run_whisper_task(
        task="transcribe",
        file=file,
        model=model,
        language=language,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        vad_filter=vad_filter,
    )


@app.post("/v1/audio/translations", dependencies=[Depends(verify_auth)])
async def translations(
    file: UploadFile = File(...),
    model: str | None = Form(default="whisper-1"),
    prompt: str | None = Form(default=None),
    response_format: str = Form(default="json"),
    temperature: float = Form(default=0.0),
    vad_filter: bool = Form(default=True),
) -> Any:
    return await run_whisper_task(
        task="translate",
        file=file,
        model=model,
        language=None,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        vad_filter=vad_filter,
    )
