"""Фото дефекта от механика: vision-модель описывает, что видно на снимке (узел, видимые признаки), фото сохраняется
в журнал машины. Описание по фото — гипотеза: агент находит по руководству, как это проверить, подтверждает осмотр.

Заказчик на брифинге: на входе у механика текст, голос и картинки; состояние машины стоит фиксировать фотографией.
"""
from __future__ import annotations

import base64
import time
import uuid

from app import llm
from app.config import settings
from app.plates import VISION_MODEL, _shrink

PROMPT = """На фото — узел или деталь двигателя грузовика или автобуса на посту ТО (двигатель {engine}).
Опиши только то, что действительно видно: какой это узел или деталь (если можно определить) и видимые признаки
неисправности — течь масла, охлаждающей жидкости или топлива, трещины, износ, коррозия, нагар, разрыв или износ ремня,
ослабленное крепление, повреждённый шланг и т.п. Не ставь диагноз и не придумывай того, чего не видно.
Верни строго JSON: {{"unit": "узел или деталь, или null", "signs": ["видимый признак", ...],
"summary": "одно предложение: что видно на фото", "search": "запрос для поиска по руководству: узел + признак",
"quality": "good или poor (размыто, темно, узел не виден)"}}"""


def photo_dir(vehicle_id: str):
    d = settings.var_dir / "photos" / vehicle_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(data: bytes, vehicle_id: str) -> tuple[str, bytes]:
    """Фото уменьшается (до 1280 px) и хранится на сервере предприятия: var/photos/<машина>/<имя>.jpg."""
    img = _shrink(data)
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    (photo_dir(vehicle_id) / f"{name}.jpg").write_bytes(img)
    return name, img


def describe(img: bytes, engine: str) -> dict:
    part = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}}
    r = llm.complete([{"role": "user", "content": [{"type": "text", "text": PROMPT.format(engine=engine)}, part]}],
                     model=VISION_MODEL, temperature=0, cache=False, retries=1)
    try:
        res = llm.parse_json(r["content"])
    except Exception:
        res = {}
    signs = [str(s).strip() for s in (res.get("signs") or []) if str(s).strip()][:6]
    return {"unit": res.get("unit") or None, "signs": signs, "summary": str(res.get("summary") or "").strip(),
            "search": str(res.get("search") or "").strip(), "quality": res.get("quality") or "good"}
