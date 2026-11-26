"""Шаг 5: карточки неисправностей «двигатель × код F01–F14» — матрица покрытия руководствами.

Коды F01–F14 условные, в руководствах их нет. Для каждой пары собираем страницы-кандидаты (по тегам карточек
страниц и поиском), и модель составляет карточку: применим ли тип к двигателю, причины, проверки с нормативами,
ремонт, риски, запчасти — каждое утверждение со ссылкой на страницу. Код затем проверяет: ссылка только на
страницы-кандидаты этого двигателя, числа нормативов есть на странице. Непрошедшее выбрасывается.

Кэш: .cache/faultcards/<группа>|<код>.json. Итог: kb/fault_cards.json.
Запуск: .venv\\Scripts\\python scripts\\kb_05_faultcards.py [--workers 6] [--only F01,F02]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import llm  # noqa: E402
from app.config import ROOT, settings  # noqa: E402
from app.fleet import fault_types, load_fleet  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402
from app.kb.search import get_retriever  # noqa: E402
from app.kb.store import get_page, load_pages  # noqa: E402
from app.kb.textutil import numbers_in  # noqa: E402
from app.rules import knowledge  # noqa: E402

MODEL = os.getenv("FAULTCARD_MODEL", "ds/deepseek-v4-pro")
CACHE = ROOT / ".cache" / "faultcards"
OUT = settings.kb_dir / "fault_cards.json"
MAX_PAGES = 10

SYSTEM = """Ты — инженер-моторист, составляешь справочную карточку для агента «Цифровой механик».
ML-сервис акустической диагностики сообщает условный тип неисправности (коды F01–F14 есть только у сервиса,
в руководствах их нет). Нужно по страницам заводских руководств на конкретный двигатель определить, что этот тип
означает для этого двигателя, и собрать причины, проверки, нормативы, ремонт и риски. Используй ТОЛЬКО текст
приведённых страниц. Каждый пункт — со ссылкой на страницу в формате "doc:page" из заголовков страниц.

Статус применимости:
- "covered" — в руководствах есть процедуры проверки/регулировки/ремонта этого узла;
- "general" — узел у двигателя есть, но под эту неисправность есть только общие сведения (устройство, общий осмотр, ТО);
- "absent" — у этого двигателя такого узла нет (например, система зажигания у дизеля, турбокомпрессор у двигателя
  без наддува, цепь ГРМ у двигателя с шестерёнчатым приводом, рециркуляция ОГ, если её нет в конструкции) или
  руководства его не описывают вовсе. Тогда остальные списки оставь пустыми и в "why" объясни, с опорой на страницы
  (например, страница с технической характеристикой двигателя), если они есть.

Верни строго JSON:
{"status": "...", "why": "1–2 предложения", "summary": "что, вероятно, не так для этого двигателя, 1–2 предложения",
 "causes": [{"text": "...", "refs": ["doc:page"]}],
 "checks": [{"text": "проверка с нормативом, если он есть на странице", "refs": ["doc:page"]}],
 "norms": [{"param": "...", "value": "значение и единицы как на странице", "ref": "doc:page"}],
 "repairs": [{"text": "...", "refs": ["doc:page"]}],
 "risk": {"text": "чем грозит эксплуатация с этой неисправностью — только если сказано на страницах, иначе пусто", "refs": ["doc:page"]},
 "drive": {"text": "можно ли продолжать движение / что запрещено — только если сказано на страницах, иначе пусто", "refs": ["doc:page"]},
 "operations": [{"text": "работа для заявки на дефектовку", "refs": ["doc:page"]}],
 "parts": [{"name": "деталь/материал, который может понадобиться", "ref": "doc:page"}]}
Не больше 6 пунктов в каждом списке. Значения нормативов переписывай точно. Если для двигателя в документе есть
варианты (например ЯМЗ-236М2 и ЯМЗ-238М2), бери только значения для нужного двигателя."""


def groups() -> dict[str, list]:
    g = defaultdict(list)
    for m in load_manuals().values():
        g["/".join(m.engines)].append(m)
    return g


def candidate_pages(group: str, docs: list, code: str, title: str, samples: list[str]) -> list[tuple[str, int]]:
    engine = docs[0].engines[0]
    doc_ids = {m.id for m in docs}
    sys_name = knowledge()["codes"][code]["system"]
    queries = [title, f"{title}: неисправности, причины и способы устранения", f"{sys_name}: проверка и регулировка",
               f"{sys_name}: разборка, ремонт, замена"] + [f"{title}: {s}" for s in samples[:2]]
    score = defaultdict(float)
    r = get_retriever()
    for q in queries:
        for rank, h in enumerate(r.search(q, engine, k=8)):
            score[(h.doc, h.page)] += h.score + 1.0 / (3 + rank)
    for (doc, page), p in load_pages().items():
        if doc in doc_ids and code in (p.faults or []):
            score[(doc, page)] += 0.6
    best = sorted(score, key=score.get, reverse=True)
    return best[:MAX_PAGES]


def build_one(group: str, docs: list, code: str, samples: list[str]) -> dict:
    title = fault_types()[code]
    key = f"{group}|{code}"
    cache = CACHE / (re.sub(r"[^\w.-]+", "_", key) + ".json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    pages = candidate_pages(group, docs, code, title, samples)
    blocks = []
    for doc, page in pages:
        p = get_page(doc, page)
        m = load_manuals()[doc]
        blocks.append(f"=== {doc}:{page} | «{m.code}», стр. {page} | раздел: {p.section}\n{p.text[:2600]}")
    eng_info = "; ".join(f"{e}: {knowledge()['engines'].get(e, {}).get('type', '')}" for e in docs[0].engines)
    user = (f"Двигатель(и): {group} ({eng_info}).\nДокументы: " + "; ".join(f"{m.id} = «{m.code}»" for m in docs)
            + f"\nТип неисправности от ML-сервиса: {code} «{title}». Узел: {knowledge()['codes'][code]['system']}."
            + ("\nПримеры описаний признаков от ML-сервиса: " + " | ".join(samples[:4]) if samples else "")
            + "\n\nСтраницы руководств:\n" + "\n\n".join(blocks))
    r = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], model=MODEL,
                     temperature=0, retries=3, response_format={"type": "json_object"}, reasoning_effort=None)
    card = llm.parse_json(r["content"])
    card = verify_card(card, {(d, p) for d, p in pages})
    card.update({"group": group, "code": code, "title": title, "candidates": [f"{d}:{p}" for d, p in pages]})
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
    return card


def _ref_ok(ref: str, allowed: set) -> tuple[str, int] | None:
    m = re.match(r"\s*([a-z0-9_]+)\s*:\s*(\d+)", str(ref))
    if not m:
        return None
    key = (m.group(1), int(m.group(2)))
    return key if key in allowed else None


def verify_card(card: dict, allowed: set) -> dict:
    """Ссылки — только на страницы-кандидаты; числа нормативов — должны быть на странице."""
    dropped = []

    def fix_items(items, ref_field="refs"):
        out = []
        for it in items or []:
            refs = it.get(ref_field) if ref_field == "refs" else [it.get("ref")]
            ok = [r for r in (_ref_ok(x, allowed) for x in refs or []) if r]
            if not ok:
                dropped.append(it)
                continue
            text = it.get("text") or it.get("value") or it.get("name") or ""
            nums = {n for n in numbers_in(text) if len(n) > 1}
            page_nums = set()
            for d, p in ok:
                page_nums |= numbers_in(get_page(d, p).text)
            if nums - page_nums:
                dropped.append({**it, "_bad_numbers": sorted(nums - page_nums)})
                continue
            it = dict(it)
            if ref_field == "refs":
                it["refs"] = [f"{d}:{p}" for d, p in ok]
            else:
                it["ref"] = f"{ok[0][0]}:{ok[0][1]}"
            out.append(it)
        return out

    for f in ("causes", "checks", "repairs", "operations"):
        card[f] = fix_items(card.get(f))
    card["norms"] = fix_items(card.get("norms"), "ref")
    card["parts"] = fix_items(card.get("parts"), "ref")
    for f in ("risk", "drive"):
        v = card.get(f) or {}
        if v.get("text"):
            got = fix_items([v])
            card[f] = got[0] if got else {}
        else:
            card[f] = {}
    card["dropped"] = dropped
    return card


def card_text(card: dict) -> str:
    """Компактный текст карточки со ссылками [[doc:page]] — уходит модели в результате get_diagnosis."""
    def refs(it):
        rs = it.get("refs") or ([it["ref"]] if it.get("ref") else [])
        return " " + " ".join(f"[[{r}]]" for r in rs) if rs else ""

    lines = [f"Применимость: {card.get('status')}. {card.get('why', '')}", card.get("summary", "")]
    for name, f in (("Причины", "causes"), ("Проверки", "checks"), ("Ремонт", "repairs")):
        if card.get(f):
            lines.append(name + ":")
            lines += [f"- {it['text']}{refs(it)}" for it in card[f]]
    if card.get("norms"):
        lines.append("Нормативы:")
        lines += [f"- {n['param']}: {n['value']}{refs(n)}" for n in card["norms"]]
    for name, f in (("Риск", "risk"), ("Движение", "drive")):
        if card.get(f, {}).get("text"):
            lines.append(f"{name}: {card[f]['text']}{refs(card[f])}")
    if card.get("parts"):
        lines.append("Запчасти: " + "; ".join(f"{p['name']}{refs(p)}" for p in card["parts"]))
    return "\n".join(x for x in lines if x)


def all_refs(card: dict) -> list[dict]:
    seen, out = set(), []
    for f in ("causes", "checks", "repairs", "operations", "norms", "parts", "risk", "drive"):
        items = card.get(f) or []
        items = [items] if isinstance(items, dict) else items
        for it in items:
            for r in (it.get("refs") or ([it["ref"]] if it.get("ref") else [])):
                if r not in seen:
                    seen.add(r)
                    d, p = r.split(":")
                    out.append({"doc": d, "page": int(p), "section": get_page(d, int(p)).section})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = set(filter(None, args.only.split(",")))
    samples = defaultdict(list)
    for v in load_fleet().values():
        for s in v.sessions:
            if s["anomaly_type"]:
                from app.rules import sanitize_description

                clean, _ = sanitize_description(s["description"])
                if clean not in samples[s["anomaly_type"]]:
                    samples[s["anomaly_type"]].append(clean)
    get_retriever()
    jobs = [(g, docs, code) for g, docs in groups().items() for code in fault_types() if not only or code in only]
    print(f"карточек: {len(jobs)}", flush=True)
    result = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(build_one, g, docs, code, samples[code]): (g, code) for g, docs, code in jobs}
        for f in as_completed(futs):
            g, code = futs[f]
            try:
                card = f.result()
                card["text"] = card_text(card)
                card["refs"] = all_refs(card)
                result[f"{g}|{code}"] = card
                print(f"[ok] {g} {code}: {card.get('status')} — refs {len(card['refs'])}, "
                      f"отброшено {len(card.get('dropped', []))}", flush=True)
            except Exception as e:
                print(f"[error] {g} {code}: {e}", flush=True)
    OUT.write_text(json.dumps(dict(sorted(result.items())), ensure_ascii=False, indent=1), encoding="utf-8")
    print("готово:", OUT)


if __name__ == "__main__":
    main()
