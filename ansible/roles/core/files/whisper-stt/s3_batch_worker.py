#!/usr/bin/env python3
"""Optional in-VPC S3 batch transcription worker for CoreNova Whisper AMI."""
from __future__ import annotations

import json
import os
import tempfile
import urllib.request
from pathlib import Path

import boto3

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".webm", ".mp4", ".mpeg"}


def main() -> None:
    in_bucket = os.environ.get("S3_INPUT_BUCKET", "").strip()
    out_bucket = os.environ.get("S3_OUTPUT_BUCKET", "").strip() or in_bucket
    if not in_bucket:
        return

    in_prefix = os.environ.get("S3_INPUT_PREFIX", "inbox/").lstrip("/")
    out_prefix = os.environ.get("S3_OUTPUT_PREFIX", "transcripts/").lstrip("/")
    api_key = os.environ.get("WHISPER_API_KEY", "").strip()
    port = os.environ.get("WHISPER_PORT", "8000").strip()

    s3 = boto3.client("s3")
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=in_bucket, Prefix=in_prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            ext = Path(key).suffix.lower()
            if ext not in AUDIO_EXTS:
                continue
            rel = key[len(in_prefix) :].lstrip("/") if key.startswith(in_prefix) else key
            out_key = f"{out_prefix.rstrip('/')}/{rel}.json"
            try:
                s3.head_object(Bucket=out_bucket, Key=out_key)
                continue
            except Exception:
                pass

            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp_path = tmp.name
            try:
                s3.download_file(in_bucket, key, tmp_path)
                boundary = "----CoreNovaWhisperBoundary"
                audio_bytes = Path(tmp_path).read_bytes()
                body = (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="response_format"\r\n\r\n'
                    f"verbose_json\r\n"
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="file"; filename="{Path(key).name}"\r\n'
                    f"Content-Type: application/octet-stream\r\n\r\n"
                ).encode("utf-8") + audio_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/audio/transcriptions",
                    data=body,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": f"multipart/form-data; boundary={boundary}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1800) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                s3.put_object(
                    Bucket=out_bucket,
                    Key=out_key,
                    Body=json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"),
                    ContentType="application/json",
                )
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
