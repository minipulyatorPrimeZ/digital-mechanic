"""Стресс-тест RAG: сотни новых вопросов «языком механика» по нормативам всех руководств.

Контрольные вопросы жюри частично не раскрываются, поэтому проверяем не только свои 48 вопросов.
1. Из карточек страниц берутся нормативы с диапазоном или дробью (моменты, зазоры, давления, прогибы, объёмы).
2. Модель (flash) переписывает каждый в вопрос механика: своими словами, с жаргоном, без значения в вопросе.
3. Эталон — все страницы руководств этого двигателя, где есть это значение.
4. Поиск: ранг первой эталонной страницы (hit@1/3/5/8); агент (--agent N): значение в ответе и ссылка на эталон.
Вопросы сохраняются в eval/stress_questions.json (повторный запуск их не меняет), отчёт — reports/rag_stress.md.

Запуск: .venv\\Scripts\\python scripts\\stress_rag.py [--per-engine 60] [--agent 40] [--out reports/rag_stress.md]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUDIT_DB", str(Path(__file__).resolve().parents[1] / "var" / "audit_runs.db"))

from app import llm  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb.manuals import load_manuals, manuals_for_engine  # noqa: E402
from app.kb.search import get_retriever  # noqa: E402
from app.kb.store import load_pages  # noqa: E402

QFILE = ROOT / "eval" / "stress_questions.json"
ENGINES = ["ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-40905.10", "ЗМЗ-5234.10"]
USEFUL = re.compile(r"момент|затяж|зазор|давлен|натяж|прогиб|температур|объ[её]м|ёмкост|емкост|частот|оборот|"
                    r"уровень|люфт|осев|компресси|выступан|биени|овальн|износ|диаметр|ход\b|угол|расход", re.I)
JUNK = re.compile(r"табличн|таблиц|фрагмент|масса автопоезда|полная масса|размер \(|комплект|группа", re.I)
PRACTICAL = re.compile(r"момент|затяж|зазор|давлен|натяж|прогиб|температур|уровень|частот|оборот|объ[её]м|ёмкост|"
                       r"емкост|люфт|компресси", re.I)
NUM = re.compile(r"\d+(?:[.,]\d+)?")

PROMPT = """Ты — опытный механик автопарка. Для каждого норматива из заводского руководства задай вопрос, который
механик задал бы помощнику на посту ТО, чтобы узнать это значение. Пиши своими словами, коротко, как в разговоре:
можно жаргон (ГБЦ, коленвал, распредвал, шатунные, коренные, помпа, движок, тосол), но без самого значения и без
номера страницы. Не копируй название параметра дословно. Модель двигателя в вопрос не вставляй.
Верни строго JSON: {"questions": [{"id": "...", "q": "..."}]}"""


def value_regex(value: str) -> str | None:
    """Регулярка значения: диапазон «0,25-0,30» → 0[.,]25…0[.,]30; одно дробное число — само число."""
    nums = NUM.findall(value)
    if not nums:
        return None
    def rx(n):
        return re.escape(n).replace(r"\.", "[.,]").replace(",", "[.,]")
    if len(nums) >= 2:
        return rf"(?<![\d.,]){rx(nums[0])}\D{{1,12}}{rx(nums[1])}(?![\d])"
    if "," in nums[0] or "." in nums[0]:
        return rf"(?<![\d.,]){rx(nums[0])}(?![\d])"
    return None  # одно целое число встречается на десятках страниц — эталон был бы размытым


def gold_pages(engine: str, rx: str) -> list[str]:
    docs = {m.id for m in manuals_for_engine(engine)}
    r = re.compile(rx)
    return [f"{d}:{p}" for (d, p), pg in load_pages().items() if d in docs and r.search(pg.text.replace("\n", " "))]


def sample_norms(engine: str, n: int, seed: int = 7) -> list[dict]:
    docs = {m.id for m in manuals_for_engine(engine)}
    seen, out = set(), []
    for (d, p), pg in sorted(load_pages().items()):
        if d not in docs:
            continue
        for nm in pg.norms:
            param, value, unit = str(nm.get("param") or ""), str(nm.get("value") or ""), str(nm.get("unit") or "")
            eng = str(nm.get("engine") or "")
            if eng and engine.split("-")[-1][:3] not in eng:
                continue  # норматив другой модификации из общего документа
            if len(param) < 12 or not USEFUL.search(param) or JUNK.search(param) or not unit:
                continue
            rx = value_regex(value)
            if not rx or (param.lower(), value) in seen:
                continue
            seen.add((param.lower(), value))
            out.append({"engine": engine, "doc": d, "page": p, "param": param, "value": value, "unit": unit, "rx": rx})
    random.Random(seed).shuffle(out)
    practical = [x for x in out if PRACTICAL.search(x["param"])]  # то, что механик спрашивает на посту, — 80%
    other = [x for x in out if not PRACTICAL.search(x["param"])]
    k = min(len(practical), int(n * 0.8))
    return practical[:k] + other[:n - k]


def make_questions(per_engine: int) -> list[dict]:
    if QFILE.exists():
        return json.loads(QFILE.read_text(encoding="utf-8"))
    qs = []
    for eng in ENGINES:
        norms = sample_norms(eng, per_engine)
        for i in range(0, len(norms), 20):
            batch = norms[i:i + 20]
            items = "\n".join(f"- id {eng}-{i + j}: {n['param']} = {n['value']} {n['unit']}" for j, n in enumerate(batch))
            r = llm.complete([{"role": "system", "content": PROMPT}, {"role": "user", "content": items}],
                             temperature=0.7, response_format={"type": "json_object"})
            try:
                got = {x["id"]: x["q"] for x in llm.parse_json(r["content"]).get("questions", [])}
            except Exception:
                got = {}
            for j, n in enumerate(batch):
                q = got.get(f"{eng}-{i + j}")
                if not q:
                    continue
                gold = gold_pages(eng, n["rx"])
                if f"{n['doc']}:{n['page']}" not in gold or len(gold) > 12:
                    continue  # значение не находится текстом или встречается слишком часто — эталон ненадёжен
                qs.append({"engine": eng, "q": q, "answer_re": n["rx"], "gold": gold, "source": f"{n['doc']}:{n['page']}",
                           "param": n["param"], "value": n["value"], "unit": n["unit"]})
        print(f"{eng}: {sum(q['engine'] == eng for q in qs)} вопросов", flush=True)
    QFILE.write_text(json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
    return qs


def eval_retrieval(qs: list[dict]) -> tuple[dict, list[dict]]:
    r = get_retriever()
    per, misses = {}, []
    for q in qs:
        res = r.search(q["q"], q["engine"], k=8)
        gold = set(q["gold"])
        rank = next((i + 1 for i, h in enumerate(res) if f"{h.doc}:{h.page}" in gold), None)
        st = per.setdefault(q["engine"], {"n": 0, "hit1": 0, "hit3": 0, "hit5": 0, "hit8": 0})
        st["n"] += 1
        for k in (1, 3, 5, 8):
            st[f"hit{k}"] += bool(rank and rank <= k)
        if not rank or rank > 5:
            misses.append({**q, "rank": rank, "top": [f"{h.doc}:{h.page}" for h in res[:5]]})
    tot = {k: sum(s[k] for s in per.values()) for k in ("n", "hit1", "hit3", "hit5", "hit8")}
    per["всего"] = tot
    return per, misses


def eval_agent(qs: list[dict], n: int) -> tuple[dict, list[dict]]:
    from app import agent
    from app.verify import parse_refs

    vehicles = {}
    for v in load_fleet().values():
        vehicles.setdefault(v.engine_model, v.vehicle_id)
    sample = [q for i, q in enumerate(qs) if i % max(1, len(qs) // n) == 0][:n]
    ok_val = ok_page = 0
    lat, fails = [], []
    for i, q in enumerate(sample):
        chat = agent.get_chat(f"stress{i}-{int(time.time())}", vehicles[q["engine"]])
        t0, final = time.time(), None
        for ev in agent.run_turn(chat, user_text=q["q"]):
            if ev["type"] == "message_done":
                final = ev
        lat.append(time.time() - t0)
        text = (final or {}).get("text", "")
        val = bool(re.search(q["answer_re"], text.replace("\n", " ")))
        refs = {f"{d}:{p}" for d, p in parse_refs(text)}
        page = bool(refs & set(q["gold"]))
        ok_val += val
        ok_page += page
        if not (val and page):
            fails.append({**q, "answer": text[:600], "refs": sorted(refs), "val": val, "page": page})
        print(f"[{i + 1}/{len(sample)}] {q['engine']} знач {'да' if val else 'НЕТ'} стр {'да' if page else 'НЕТ'} "
              f"{lat[-1]:.0f}с | {q['q'][:70]}", flush=True)
    return {"n": len(sample), "value_ok": ok_val, "page_ok": ok_page,
            "avg_latency_s": round(sum(lat) / max(1, len(lat)), 1)}, fails


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-engine", type=int, default=70)
    ap.add_argument("--agent", type=int, default=0, help="сколько вопросов прогнать через агента")
    ap.add_argument("--out", default=str(ROOT / "reports" / "rag_stress.md"))
    args = ap.parse_args()
    qs = make_questions(args.per_engine)
    per, misses = eval_retrieval(qs)
    mode = get_retriever().mode
    md = ["# Стресс-тест RAG: вопросы «языком механика»", "",
          f"Вопросов: {len(qs)} — по нормативам всех шести руководств, сформулированы моделью своими словами "
          f"(eval/stress_questions.json). Эталон — все страницы руководств двигателя, где есть значение. "
          f"Режим поиска: {mode}.", "", "## Поиск страницы", "",
          "| Двигатель | Вопросов | Первой | В тройке | В пятёрке | В восьмёрке (уходит агенту) |", "|---|---|---|---|---|---|"]
    for eng, s in per.items():
        n = max(1, s["n"])
        md.append(f"| {eng} | {s['n']} | {s['hit1'] / n:.0%} | {s['hit3'] / n:.0%} | {s['hit5'] / n:.0%} | "
                  f"{s['hit8'] / n:.0%} |")
    print(json.dumps(per["всего"], ensure_ascii=False), flush=True)
    summary = {"questions": len(qs), "mode": mode, "retrieval": per["всего"]}
    if args.agent:
        ast, fails = eval_agent(qs, args.agent)
        summary["agent"] = ast
        md += ["", "## Ответы агента", "",
               f"Вопросов: {ast['n']}. Значение из руководства в ответе: {ast['value_ok']}/{ast['n']}; ссылка на эталонную "
               f"страницу: {ast['page_ok']}/{ast['n']}; в среднем {ast['avg_latency_s']} с.", ""]
        for f in fails:
            md += [f"### {f['engine']} — {f['q']}", f"Эталон: {f['param']} = {f['value']} {f['unit']} ({f['source']}); "
                   f"значение {'есть' if f['val'] else 'НЕТ'}, страница {'да' if f['page'] else 'НЕТ'}; ссылки ответа: "
                   f"{', '.join(f['refs']) or '—'}", "", f"> {f['answer'][:500]}", ""]
    md += ["", f"## Промахи поиска (эталон не в пятёрке): {len(misses)}", ""]
    for m in misses[:60]:
        md.append(f"- {m['engine']} | {m['q']} | эталон {m['source']} ({m['param']} = {m['value']}) | ранг {m['rank'] or '—'} | "
                  f"топ: {', '.join(m['top'])}")
    Path(args.out).write_text("\n".join(md), encoding="utf-8")
    sp = ROOT / "reports" / "summary.json"
    if Path(args.out).resolve() == (ROOT / "reports" / "rag_stress.md").resolve():
        s_all = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        s_all["stress"] = summary
        sp.write_text(json.dumps(s_all, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
