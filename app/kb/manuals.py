"""Реестр руководств: какой документ к какому двигателю относится.

Новое руководство подключается записью в kb/manuals.json и пересборкой базы знаний (scripts/kb_*.py).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.config import settings


@dataclass(frozen=True)
class Manual:
    id: str
    code: str          # обозначение/название документа из раздела 3 ТЗ — уходит в заявку (references.manual)
    title: str
    short: str         # короткая подпись для интерфейса
    kind: str
    year: int
    file: str
    engines: tuple[str, ...]
    pages: int
    note: str = ""
    sha256: str = ""   # контрольная сумма PDF, по которому собрана база: scripts/fetch_materials.py сверяет издание

    @property
    def path(self) -> Path:
        return settings.manuals_dir / self.file


@lru_cache(maxsize=1)
def load_manuals() -> dict[str, Manual]:
    raw = json.loads((settings.kb_dir / "manuals.json").read_text(encoding="utf-8"))
    out = {}
    for m in raw:
        m = dict(m)
        m["engines"] = tuple(m["engines"])
        out[m["id"]] = Manual(**m)
    return out


def manuals_for_engine(engine_model: str) -> list[Manual]:
    """Только руководства на двигатель машины. Чужой двигатель — ошибка, поэтому фильтр жёсткий."""
    return [m for m in load_manuals().values() if engine_model in m.engines]


def known_engines() -> set[str]:
    return {e for m in load_manuals().values() for e in m.engines}
