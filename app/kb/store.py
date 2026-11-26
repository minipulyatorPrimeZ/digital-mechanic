"""Тексты страниц руководств (текстовый слой + OCR сканов) и карточки страниц."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache

from app.config import settings
from app.kb.manuals import Manual, load_manuals


@dataclass
class Page:
    doc: str
    page: int
    text: str            # текст для чтения и проверки цифр
    ocr: bool = False    # текст получен распознаванием скана
    section: str = ""
    summary: str = ""
    kind: str = ""
    questions: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    norms: list = field(default_factory=list)
    faults: list = field(default_factory=list)


def _read_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@lru_cache(maxsize=1)
def load_pages() -> dict[tuple[str, int], Page]:
    pages: dict[tuple[str, int], Page] = {}
    for m in load_manuals().values():
        metas = {r["page"]: r for r in _read_jsonl(settings.kb_dir / "pagemeta" / f"{m.id}.jsonl")}
        for rec in _read_jsonl(settings.kb_dir / "pages" / f"{m.id}.jsonl"):
            text, ocr = rec["body"], False
            ocr_file = settings.kb_dir / "ocr" / m.id / f"{rec['page']}.json"
            if ocr_file.exists():
                o = json.loads(ocr_file.read_text(encoding="utf-8"))["text"]
                if rec.get("need_ocr"):
                    text = (text + "\n" + o).strip() if len(text) >= 30 else o
                else:  # таблица с текстовым слоем, где потеряны символы: добавляем распознанную копию
                    text = text + "\n\n[Та же страница, распознанная по изображению]\n" + o
                ocr = True
            meta = metas.get(rec["page"], {})
            if meta.get("missing") or meta.get("error"):
                meta = {}
            pages[(m.id, rec["page"])] = Page(
                doc=m.id, page=rec["page"], text=text, ocr=ocr,
                section=str(meta.get("section") or "")[:200], summary=str(meta.get("summary") or ""),
                kind=str(meta.get("kind") or ""), questions=list(meta.get("questions") or []),
                keywords=list(meta.get("keywords") or []), norms=list(meta.get("norms") or []),
                faults=list(meta.get("faults") or []),
            )
    return pages


def get_page(doc: str, page: int) -> Page | None:
    return load_pages().get((doc, page))


def manual(doc: str) -> Manual | None:
    return load_manuals().get(doc)
