"""Шаг 3: карточка каждой страницы для поиска — раздел, краткое содержание, вопросы механика, нормативы.

LLM читает одну страницу и пишет, на какие вопросы она отвечает. Вопросы и термины индексируются вместе
с текстом страницы (приём doc2query): механик спрашивает «вкладыши провернуло?», а в руководстве «задиры
коренных подшипников». Ответы агента всё равно строятся только по тексту страницы, карточка нужна для поиска.

Кэш по страницам: .cache/pagemeta/<manual>/<page>.json (продолжение после обрыва).
Итог: kb/pagemeta/<manual>.jsonl. Запуск: .venv\\Scripts\\python scripts\\kb_03_pagemeta.py [--workers 10]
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

from app import llm  # noqa: E402
from app.config import ROOT, settings  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402

MODEL = os.getenv("PAGEMETA_MODEL") or None  # по умолчанию основная модель из .env
CACHE = ROOT / ".cache" / "pagemeta"
OUT = settings.kb_dir / "pagemeta"

FAULTS = json.loads(settings.fault_types_path.read_text(encoding="utf-8"))
FAULT_LIST = "; ".join(f"{f['code']} {f['title']}" for f in FAULTS)

SYSTEM = f"""Ты помогаешь построить поисковый индекс по заводскому руководству на двигатель.
Тебе дают текст ОДНОЙ страницы PDF. Верни строго JSON-объект с полями:
"section": заголовок раздела или подраздела, к которому относится страница (как в тексте; если заголовка не видно — короткое название темы);
"kind": одно из "procedure" (порядок работ, разборка, сборка, регулировка, проверка), "specs" (таблицы и нормативы), "troubleshooting" (неисправности, причины, способы устранения), "maintenance" (ТО, периодичность, смазка), "description" (устройство и работа), "safety", "drawing" (чертёж/рисунок без текста), "toc" (содержание), "other";
"summary": 1–2 предложения, о чём страница, с названиями узлов и деталей;
"questions": 3–8 конкретных вопросов механика, на которые отвечает эта страница (разговорные формулировки, с названиями деталей; если страница пустая или это чертёж без текста — пустой список);
"keywords": 5–12 ключевых терминов и их разговорных синонимов (например: вкладыши, ГРМ, турбина, помпа, ТНВД, ГБЦ);
"norms": нормативы, явно написанные на странице: список объектов {{"param": что именно, "value": значение как в тексте, "unit": единица, "engine": модель двигателя или модификация, если значение относится только к ней, иначе ""}} — моменты затяжки, зазоры, давления, температуры, размеры, объёмы, интервалы ТО. Не придумывай значений, которых нет в тексте;
"faults": коды типов неисправностей, к которым относится страница (проверка, причины, ремонт узла), из списка: {FAULT_LIST}. Пустой список, если ни к одному.
Только JSON, без пояснений."""


def page_text(rec: dict, ocr_dir: Path) -> str:
    body = rec["body"]
    ocr_file = ocr_dir / f"{rec['page']}.json"
    if rec["need_ocr"] and ocr_file.exists():
        ocr = json.loads(ocr_file.read_text(encoding="utf-8"))["text"]
        if rec.get("rotated") or rec.get("scrambled"):  # текстовый слой перемешан — только распознанный текст
            return ocr
        body = (body + "\n" + ocr).strip() if len(body) >= 30 else ocr
    return body


def process(manual, rec: dict, text: str) -> tuple[str, int, str]:
    dst = CACHE / manual.id / f"{rec['page']}.json"
    if dst.exists():
        return manual.id, rec["page"], "skip"
    user = (f"Документ: {manual.code} — {manual.title}. Двигатели: {', '.join(manual.engines)}.\n"
            f"Страница PDF {rec['page']}.\n---\n{text[:6000]}\n---")
    r = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                     model=MODEL, temperature=0, retries=3, response_format={"type": "json_object"})
    try:
        meta = llm.parse_json(r["content"])
    except Exception:
        meta = {"error": "bad_json", "raw": r["content"][:2000]}
    meta.update({"doc": manual.id, "page": rec["page"]})
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dst)
    return manual.id, rec["page"], "ok" if "error" not in meta else "bad_json"


def merge() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for m in load_manuals().values():
        rows = []
        for p in range(1, m.pages + 1):
            f = CACHE / m.id / f"{p}.json"
            rows.append(json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"doc": m.id, "page": p, "missing": True})
        with (OUT / f"{m.id}.jsonl").open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        miss = sum(1 for r in rows if r.get("missing") or r.get("error"))
        print(f"[merge] {m.id}: {len(rows)} стр., без карточки {miss}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--merge-only", action="store_true")
    args = ap.parse_args()
    if not args.merge_only:
        jobs = []
        for m in load_manuals().values():
            ocr_dir = settings.kb_dir / "ocr" / m.id
            for line in (settings.kb_dir / "pages" / f"{m.id}.jsonl").open(encoding="utf-8"):
                rec = json.loads(line)
                if (CACHE / m.id / f"{rec['page']}.json").exists():
                    continue
                if rec["need_ocr"] and not (ocr_dir / f"{rec['page']}.json").exists():
                    continue  # ждём OCR этой страницы
                jobs.append((m, rec, page_text(rec, ocr_dir)))
        print(f"страниц к обработке: {len(jobs)}", flush=True)
        t0, done = time.time(), 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(process, *j) for j in jobs]
            for f in as_completed(futs):
                done += 1
                try:
                    mid, p, st = f.result()
                    if done % 25 == 0 or st != "ok":
                        print(f"[{done}/{len(jobs)}] {mid} p.{p} {st} ({time.time() - t0:.0f} с)", flush=True)
                except Exception as e:
                    print(f"[error] {e}", flush=True)
    merge()


if __name__ == "__main__":
    main()
