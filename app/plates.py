"""Шаг 1 бизнес-процесса: механик фотографирует госномер, система распознаёт его и предлагает машину из парка.

Распознаёт vision-модель (VISION_MODEL, по умолчанию ds/deepseek-v4-flash-vision); механик подтверждает выбор.
"""
from __future__ import annotations

import base64
import difflib
import os

import pymupdf

from app import llm
from app.fleet import load_fleet, normalize_plate

VISION_MODEL = os.getenv("VISION_MODEL", "ds/deepseek-v4-flash-vision")
PROMPT = ("На фото российский автомобильный регистрационный знак (госномер). Прочитай его. "
          'Верни строго JSON: {"plate": "буквы и цифры номера вместе с регионом, без пробелов", '
          '"confidence": число 0..1}. Если номера на фото нет — {"plate": null, "confidence": 0}.')


def _shrink(data: bytes, max_side: int = 1280) -> bytes:
    """Уменьшает фото с телефона перед отправкой (PyMuPDF открывает JPEG/PNG как документ)."""
    try:
        doc = pymupdf.open(stream=data, filetype="jpg")
    except Exception:
        doc = pymupdf.open(stream=data)
    page = doc[0]
    scale = min(1.0, max_side / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("jpeg")


def recognize(data: bytes) -> dict:
    img = _shrink(data)
    part = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}}
    r = llm.complete([{"role": "user", "content": [{"type": "text", "text": PROMPT}, part]}], model=VISION_MODEL,
                     temperature=0, cache=False, retries=1)
    try:
        res = llm.parse_json(r["content"])
    except Exception:
        res = {"plate": None}
    raw = res.get("plate") or ""
    norm = normalize_plate(raw)
    fleet = load_fleet()
    if norm in fleet:
        return {"plate": raw, "normalized": norm, "vehicle_id": norm, "exact": True, "candidates": [norm]}
    scored = sorted(((difflib.SequenceMatcher(None, norm, vid).ratio(), vid) for vid in fleet), reverse=True)
    cands = [vid for score, vid in scored[:3] if score >= 0.6]
    return {"plate": raw, "normalized": norm, "vehicle_id": cands[0] if cands and scored[0][0] >= 0.8 else None,
            "exact": False, "candidates": cands}
