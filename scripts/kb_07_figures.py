"""Шаг 7: схемы порядка затяжки с рисунков → текст (механик читает порядок в чате, а не разглядывает картинку).

Порядок затяжки в руководствах часто дан только цифрами на рисунке. Страницы с такими рисунками находятся по
подписи («Последовательность/Порядок затяжки…») или по ссылке «в порядке, указанном на рисунке». Vision-модель
переписывает номера по рядам, как они расположены на рисунке. Код проверяет схему: номера 1…N, каждый ровно один
раз, — иначе схема не сохраняется. Итог — kb/figures.json; текст схемы добавляется к тексту страницы (app/kb/store.py)
и проверяется вместе с ней. Готовые страницы пропускаются (кэш .cache/llm).

Запуск: .venv\\Scripts\\python scripts\\kb_07_figures.py [--workers 4]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

from app import llm  # noqa: E402
from app.config import settings  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402
from app.kb.store import load_pages  # noqa: E402

MODEL = os.getenv("FIGURE_MODEL", "ds/deepseek-v4-flash-vision")
OUT = settings.kb_dir / "figures.json"
CAPTION = re.compile(r"(рис\.?|рисунок)\s*[\d.]+\s*[.–-]?\s*(схем\w*\s+)?(последовательност\w*|порядок)\s+(затяжк|затягив)",
                     re.I)
REFER = re.compile(r"(в\s+порядке|в\s+последовательности)\s*,?\s*(указанн\w*|показанн\w*)\s+на\s+рис\w*\.?\s*([\d.,\sи]+)",
                   re.I)
JOINED = re.compile(r"(\w)\1")  # «Схеема послеедователььности» — двоение букв в тексте сканов

PROMPT = """На изображении страница заводского руководства по ремонту двигателя. Найди рисунки, где цифрами показан
порядок (последовательность) затяжки болтов или гаек. Для каждого такого рисунка перепиши номера ТОЧНО так, как они
расположены на рисунке: ряды сверху вниз, в каждом ряду номера слева направо. Не добавляй номера, которых не видно.
Верни строго JSON:
{"figures": [{"caption": "подпись рисунка как на странице", "subject": "что затягивают (например, болты крепления
головки цилиндров)", "rows": [[номера верхнего ряда], [номера следующего ряда], ...], "left_side": "что изображено
слева на рисунке, если подписано или очевидно (перед двигателя, маховик), иначе пусто"}]}
Если на странице нет рисунка с номерами порядка затяжки — {"figures": []}."""


def candidates() -> list[tuple[str, int]]:
    pages = load_pages()
    out = set()
    for (doc, page), p in pages.items():
        text = p.text
        squashed = JOINED.sub(r"\1", text)
        if CAPTION.search(text) or CAPTION.search(squashed):
            out.add((doc, page))
        elif REFER.search(text) and re.search(r"затяж|затяг|завернуть|затянуть", text, re.I):
            out.add((doc, page))
            if re.search(r"рисунк\w*\s+\d+\s*,\s*\d+", text, re.I):  # «на рисунках 5,6,7» — продолжение на след. стр.
                out.add((doc, page + 1))
    return sorted(k for k in out if k in pages)


def valid(rows) -> bool:
    nums = [n for r in rows for n in r]
    return (len(nums) >= 4 and all(isinstance(n, int) for n in nums)
            and sorted(nums) == list(range(1, len(nums) + 1)))


def scan(doc: str, page: int) -> list[dict]:
    m = load_manuals()[doc]
    png = pymupdf.open(m.path)[page - 1].get_pixmap(dpi=150).tobytes("png")
    r = llm.complete([{"role": "user", "content": [{"type": "text", "text": PROMPT}, llm.image_part(png)]}],
                     model=MODEL, temperature=0, retries=3)
    try:
        figs = llm.parse_json(r["content"]).get("figures", [])
    except Exception:
        return []
    out = []
    for f in figs:
        rows = [[int(x) for x in row if str(x).strip().isdigit()] for row in f.get("rows") or []]
        rows = [r for r in rows if r]
        out.append({"caption": str(f.get("caption") or "").strip(), "subject": str(f.get("subject") or "").strip(),
                    "rows": rows, "left_side": str(f.get("left_side") or "").strip(), "valid": valid(rows)})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    cands = candidates()
    print(f"страниц-кандидатов: {len(cands)}", flush=True)
    with ThreadPoolExecutor(args.workers) as ex:
        res = list(ex.map(lambda k: (k, scan(*k)), cands))
    out, bad = {}, []
    for (doc, page), figs in res:
        good = [f for f in figs if f["valid"]]
        bad += [(doc, page, f) for f in figs if not f["valid"]]
        if good:
            out[f"{doc}:{page}"] = good
            for f in good:
                print(f"  {doc}:{page} {f['caption'][:60]} | " + " / ".join(" ".join(map(str, r)) for r in f["rows"]))
    for doc, page, f in bad:
        print(f"  ОТБРОШЕНО {doc}:{page} {f['caption'][:50]} | " + " / ".join(" ".join(map(str, r)) for r in f["rows"]))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Готово: {sum(len(v) for v in out.values())} схем на {len(out)} страницах → {OUT}")


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
