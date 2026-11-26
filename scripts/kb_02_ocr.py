"""Шаг 2: распознавание страниц без текстового слоя (сканы, таблицы-картинки) vision-моделью.

Каждая страница сохраняется отдельным файлом kb/ocr/<manual_id>/<page>.json — после обрыва
готовые страницы пропускаются. Модель: OCR_MODEL (по умолчанию ds/deepseek-v4-flash-vision).
Запуск: .venv\\Scripts\\python scripts\\kb_02_ocr.py [--workers 8]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

from app import llm  # noqa: E402
from app.config import settings  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402

OCR_MODEL = os.getenv("OCR_MODEL", "ds/deepseek-v4-flash-vision")
PROMPT = (
    "Это скан страницы заводского руководства по двигателю. Перепиши весь текст страницы дословно, на русском, "
    "сохраняя порядок и нумерацию пунктов. Таблицы оформи в Markdown. Ничего не добавляй, не исправляй и не "
    "сокращай, числа и обозначения переписывай точно. Если на странице только чертёж или схема — перечисли надписи "
    "и подписи на ней. Ответ — только текст страницы."
)


def ocr_page(manual, page_no: int, out_dir: Path) -> tuple[str, int, int, float]:
    dst = out_dir / f"{page_no}.json"
    if dst.exists():
        return manual.id, page_no, -1, 0.0
    doc = pymupdf.open(manual.path)
    png = doc[page_no - 1].get_pixmap(dpi=150).tobytes("png")
    t0 = time.time()
    r = llm.complete([{"role": "user", "content": [{"type": "text", "text": PROMPT}, llm.image_part(png)]}],
                     model=OCR_MODEL, temperature=0, retries=3)
    text = r["content"].strip()
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(json.dumps({"doc": manual.id, "page": page_no, "model": OCR_MODEL, "text": text},
                              ensure_ascii=False), encoding="utf-8")
    tmp.replace(dst)
    return manual.id, page_no, len(text), time.time() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--pages", default="", help="распознать и страницы с текстовым слоем: doc:page,doc:page "
                                                "(таблицы, где в текстовом слое потеряны символы, например ±)")
    args = ap.parse_args()
    jobs = []
    manuals = load_manuals()
    for spec in filter(None, args.pages.split(",")):
        doc, page = spec.split(":")
        out_dir = settings.kb_dir / "ocr" / doc
        out_dir.mkdir(parents=True, exist_ok=True)
        if not (out_dir / f"{page}.json").exists():
            jobs.append((manuals[doc], int(page), out_dir))
    for m in ([] if args.pages else load_manuals().values()):
        pages_file = settings.kb_dir / "pages" / f"{m.id}.jsonl"
        out_dir = settings.kb_dir / "ocr" / m.id
        out_dir.mkdir(parents=True, exist_ok=True)
        for line in pages_file.open(encoding="utf-8"):
            rec = json.loads(line)
            if rec["need_ocr"] and not (out_dir / f"{rec['page']}.json").exists():
                jobs.append((m, rec["page"], out_dir))
    print(f"страниц к распознаванию: {len(jobs)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(ocr_page, *j) for j in jobs]
        for f in as_completed(futs):
            try:
                mid, p, n, dt = f.result()
                done += 1
                print(f"[{done}/{len(jobs)}] {mid} p.{p}: {n} симв., {dt:.0f} с", flush=True)
            except Exception as e:
                print(f"[error] {e}", flush=True)


if __name__ == "__main__":
    main()
