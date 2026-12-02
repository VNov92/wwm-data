"""Fetch bounded article images and validate ordered text from the OCR helper."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

import requests

from crawler.models import RawPatch
from crawler.patch_constants import (
    HTTP_TIMEOUT, IMAGE_CHUNK_BYTES, MAX_IMAGE_BYTES, MAX_IMAGE_DOWNLOAD_SECONDS,
    MAX_IMAGES, MAX_PATCH_TRANSLATION_CHARS, MIN_OCR_CONFIDENCE, MIN_OCR_LINES,
    MIN_OCR_WORDS, OCR_BINARY_ENV, OCR_TIMEOUT, VERSION_LABEL,
)
from crawler.patch_identity import effective_date
from crawler.sources.patch_parsers import image_url


def extract_text(payload: object, raw: RawPatch) -> str:
    if not isinstance(payload, list):
        raise ValueError("OCR returned invalid JSON line data")
    lines = []
    recent = []
    reliably_read = 0
    for row in payload:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("OCR returned an invalid line")
        confidence = row.get("confidence")
        if type(confidence) not in (float, int) or not 0 <= confidence <= 1:
            raise ValueError("OCR returned an invalid confidence score")
        line = " ".join(row["text"].split())
        if not line or line.casefold() in recent:
            continue
        recent = [*recent[-11:], line.casefold()]
        lines.append(line)
        reliably_read += confidence >= MIN_OCR_CONFIDENCE
    text = "\n".join(lines)
    if len(text) > MAX_PATCH_TRANSLATION_CHARS:
        raise ValueError("OCR text exceeds the translation limit")
    if reliably_read < MIN_OCR_LINES or reliably_read < len(lines) * 0.85 or len(text.split()) < MIN_OCR_WORDS:
        raise ValueError("OCR text is incomplete or has low confidence")
    heading = " ".join(lines[:3])
    expected = VERSION_LABEL.search(raw.title)
    if expected and any(label != expected[1] for label in VERSION_LABEL.findall(heading)):
        raise ValueError("OCR version conflicts with the article headline")
    schedule = effective_date("", raw.published_at, " ".join(lines))
    if schedule and raw.effective_at and schedule != raw.effective_at:
        raise ValueError("OCR effective date conflicts with the article headline")
    return text


def _download(url: str, output: Path) -> None:
    if not image_url(url, ""):
        raise ValueError("image URL is outside the supported CDNs")
    started = monotonic()
    with requests.get(url, stream=True, timeout=HTTP_TIMEOUT, allow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200 or not response.headers.get("Content-Type", "").lower().startswith("image/"):
            raise ValueError("image request returned an unexpected response")
        size = 0
        with output.open("wb") as stream:
            for chunk in response.iter_content(IMAGE_CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_IMAGE_BYTES or monotonic() - started > MAX_IMAGE_DOWNLOAD_SECONDS:
                    raise ValueError("image download exceeded the resource limits")
                stream.write(chunk)


def recognize_patch(raw: RawPatch) -> str:
    binary = os.environ.get(OCR_BINARY_ENV)
    if not binary:
        raise ValueError("OCR binary unavailable")
    if not 0 < len(raw.images) <= MAX_IMAGES:
        raise ValueError("unsupported number of patch images")
    with TemporaryDirectory(prefix="wwm-ocr-") as directory:
        images = [Path(directory) / f"page-{index}" for index in range(len(raw.images))]
        for url, output in zip(raw.images, images, strict=True):
            _download(url, output)
        try:
            completed = subprocess.run(
                [binary, *images], check=True, capture_output=True, timeout=OCR_TIMEOUT,
                encoding="utf-8",
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("OCR exceeded its time limit") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip().splitlines()
            raise ValueError(f"OCR helper failed: {detail[-1][:240] if detail else exc.returncode}") from exc
    return extract_text(json.loads(completed.stdout), raw)
