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


@lru_cache(maxsize=1)
def _figures() -> dict:
    p = settings.kb_dir / "figures.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def figure_text(doc: str, page: int) -> str:
    """Схемы порядка затяжки с рисунков страницы текстом (scripts/kb_07_figures.py, номера 1…N проверены кодом)."""
    out = []
    for f in _figures().get(f"{doc}:{page}", []):
        rows, n = f["rows"], sum(len(r) for r in f["rows"])
        head = f"[Схема с рисунка, номера переписаны по изображению страницы] {f.get('caption') or 'Порядок затяжки'}"
        if f.get("subject"):
            head += f" — {f['subject']}"
        lines = [head + ". Расположение номеров на рисунке, ряды сверху вниз, слева направо:"]
        for i, r in enumerate(rows, 1):
            pos = " (верхний)" if i == 1 and len(rows) > 1 else " (нижний)" if i == len(rows) and len(rows) > 1 else ""
            lines.append(f"ряд {i}{pos}: " + "  ".join(map(str, r)))
        lines.append(f"Затягивать по возрастанию номеров: 1 → 2 → … → {n}. Где перед двигателя — смотрите рисунок.")
        out.append("\n".join(lines))
    return "\n\n".join(out)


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
                if rec.get("rotated"):  # повёрнутая таблица: текстовый слой рассыпан — только распознанный текст
                    text = o
                elif rec.get("need_ocr"):
                    text = (text + "\n" + o).strip() if len(text) >= 30 else o
                else:  # таблица с текстовым слоем, где потеряны символы: добавляем распознанную копию
                    text = text + "\n\n[Та же страница, распознанная по изображению]\n" + o
                ocr = True
            fig = figure_text(m.id, rec["page"])
            if fig:
                text = text + "\n\n" + fig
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
