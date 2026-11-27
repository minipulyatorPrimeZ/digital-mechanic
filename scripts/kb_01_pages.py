"""Шаг 1 сборки базы знаний: PDF → текст постранично.

Номер страницы = индекс страницы в PyMuPDF + 1 (страница PDF, а не напечатанный номер).
Результат: kb/pages/<manual_id>.jsonl, по строке на страницу. Готовые файлы пропускаются (продолжение после обрыва).
Запуск: .venv\\Scripts\\python scripts\\kb_01_pages.py [--force]
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

from app.config import settings  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402
from app.kb.textutil import clean_page_text  # noqa: E402

OUT = settings.kb_dir / "pages"


def is_scrambled(body: str) -> bool:
    """Текстовый слой таблицы, где слова лежат вперемешку (карты дефектации, таблицы характеристик): много длинных
    пробельных промежутков и мало букв на символ. Проверено на всех 1743 страницах: 141 такая страница."""
    if len(body) < 300:
        return False
    gaps = len(re.findall(r" {25,}", body))
    density = len("".join(re.findall(r"\w+", body))) / max(1, len(body))
    return gaps >= 15 and density < 0.25


def image_coverage(page) -> float:
    area = page.rect.width * page.rect.height
    covered = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if not r.is_empty:
            covered += r.width * r.height
    return min(1.0, covered / area) if area else 0.0


def boilerplate_lines(texts: list[str]) -> set[str]:
    """Колонтитулы: строки, которые повторяются в начале/конце многих страниц."""
    cnt = collections.Counter()
    for t in texts:
        lines = [ln.strip() for ln in t.split("\n") if ln.strip()]
        edge = set(lines[:4] + lines[-3:])
        for ln in edge:
            key = re.sub(r"\d+", "#", ln)
            cnt[key] += 1
    n = max(1, len(texts))
    return {k for k, c in cnt.items() if c >= max(5, 0.2 * n) and len(k) > 3}


def strip_boilerplate(text: str, bp: set[str]) -> str:
    out = []
    for ln in text.split("\n"):
        key = re.sub(r"\d+", "#", ln.strip())
        if key in bp:
            continue
        if re.fullmatch(r"\s*\d{1,3}\s*", ln):  # одинокий номер страницы
            continue
        out.append(ln)
    return clean_page_text("\n".join(out))


def process(manual, force: bool) -> None:
    dst = OUT / f"{manual.id}.jsonl"
    if dst.exists() and not force:
        print(f"[skip] {manual.id}: уже есть {dst.name}")
        return
    doc = pymupdf.open(manual.path)
    assert doc.page_count == manual.pages, f"{manual.id}: {doc.page_count} стр. вместо {manual.pages}"
    texts, covs, rotated = [], [], []
    for page in doc:
        texts.append(clean_page_text(page.get_text("text", sort=True)))
        covs.append(image_coverage(page))
        rotated.append(bool(page.rotation))
    bp = boilerplate_lines(texts)
    tmp = dst.with_suffix(".tmp")
    n_ocr = 0
    with tmp.open("w", encoding="utf-8") as f:
        for i, (t, cov) in enumerate(zip(texts, covs)):
            body = strip_boilerplate(t, bp)
            # повёрнутая страница (таблицы характеристик) или карта дефектации, где слова текстового слоя перемешаны:
            # связь «параметр — значение» потеряна, нужен OCR вместо текстового слоя
            scrambled = is_scrambled(body)
            need_ocr = len(body) < 30 or (len(body) < 200 and cov > 0.25) or rotated[i] or scrambled
            n_ocr += need_ocr
            rec = {"doc": manual.id, "page": i + 1, "text": t, "body": body, "chars": len(body),
                   "img_cov": round(cov, 3), "need_ocr": need_ocr, "rotated": rotated[i], "scrambled": scrambled}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.replace(dst)
    print(f"[ok] {manual.id}: {doc.page_count} стр., колонтитулов {len(bp)}, кандидатов на OCR {n_ocr}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    force = "--force" in sys.argv
    for m in load_manuals().values():
        process(m, force)


if __name__ == "__main__":
    main()
