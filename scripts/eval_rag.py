"""Оценка RAG: поиск страниц и ответы агента на контрольные вопросы.

Вопросы — eval/questions.json: {"engine", "q", "answer_re" (регулярка верного значения), "gold" (необязательно,
список "doc:page"), "kind": "norm|procedure|refusal"}. Если gold не задан, верными считаются все страницы руководств
этого двигателя, где встречается answer_re.

Режимы:
  --retrieval        hit@1/3/5 и MRR поиска (быстро, без LLM)
  --agent [N]        ответы агента: значение в ответе, ссылка на верную страницу, отказ на вопросы вне базы
Отчёт: reports/rag_eval.md. Запуск: .venv\\Scripts\\python scripts\\eval_rag.py --retrieval --agent
"""
from __future__ import annotations

import argparse
import json
import re
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUDIT_DB", str(Path(__file__).resolve().parents[1] / "var" / "audit_runs.db"))

from app.config import ROOT  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb.manuals import manuals_for_engine  # noqa: E402
from app.kb.search import get_retriever  # noqa: E402
from app.kb.store import load_pages  # noqa: E402

QFILE = ROOT / "eval" / "questions.json"
REFUSAL_RE = re.compile(r"(нет|не найден|отсутству|не описан|не привод|не содерж|недостаточно|выберите|другой машин"
                        r"|другого двигател|не относится)", re.I)


CONFLICT_RE = re.compile(r"противореч|расхо[дж]|разноглас|не совпада|различа", re.I)


def _pg(g: str) -> tuple[str, int]:
    return g.split(":")[0], int(g.split(":")[1])


def gold_pages(q: dict) -> set[tuple[str, int]]:
    if q.get("sides"):  # противоречие: эталон — страницы обеих сторон
        return {_pg(g) for side in q["sides"] for g in side}
    if q.get("gold"):
        return {_pg(g) for g in q["gold"]}
    if not q.get("answer_re"):
        return set()
    rx = re.compile(q["answer_re"], re.I)
    docs = {m.id for m in manuals_for_engine(q["engine"])}
    out = set()
    for (d, p), page in load_pages().items():
        if d in docs and rx.search(page.text.replace("\n", " ")):
            out.add((d, p))
    return out


def eval_retrieval(qs: list[dict]) -> tuple[list[str], dict]:
    r = get_retriever()
    rows, hits = [], {1: 0, 3: 0, 5: 0}
    mrr, n = 0.0, 0
    for q in qs:
        if q.get("kind") == "refusal":
            continue
        gold = gold_pages(q)
        if not gold:
            rows.append(f"| {q['engine']} | {q['q']} | — | нет эталона |")
            continue
        n += 1
        t = time.time()
        res = r.search(q["q"], q["engine"], k=8)
        dt = time.time() - t
        rank = next((i + 1 for i, h in enumerate(res) if (h.doc, h.page) in gold), None)
        for k in hits:
            hits[k] += bool(rank and rank <= k)
        mrr += 1 / rank if rank else 0
        top = ", ".join(f"{h.doc}:{h.page}" for h in res[:3])
        rows.append(f"| {q['engine']} | {q['q']} | {rank or '—'} | {top} ({dt:.2f} с) |")
    stats = {f"hit@{k}": round(v / max(1, n), 3) for k, v in hits.items()}
    stats["mrr"] = round(mrr / max(1, n), 3)
    stats["n"] = n
    return rows, stats


def eval_agent(qs: list[dict], limit: int | None, answers_path=None) -> tuple[list[str], dict]:
    from app import agent
    from app.verify import parse_refs

    vehicles = {}
    for v in load_fleet().values():  # машина двигателя, у которой последняя проверка — норма
        if v.latest["status"] == "normal":
            vehicles.setdefault(v.engine_model, v.vehicle_id)
    for v in load_fleet().values():
        vehicles.setdefault(v.engine_model, v.vehicle_id)
    rows, ok_val, ok_ref, ok_ref_any, ok_refuse, n_norm, n_ref, lat = [], 0, 0, 0, 0, 0, 0, []
    n_conf, ok_conf = 0, 0
    answers = []
    for i, q in enumerate(qs[:limit] if limit else qs):
        chat = agent.get_chat(f"eval{i}-{int(time.time())}", vehicles[q["engine"]])
        t = time.time()
        final = None
        for ev in agent.run_turn(chat, user_text=q["q"]):
            if ev["type"] == "message_done":
                final = ev
        lat.append(time.time() - t)
        text = final["text"] if final else ""
        refs = set(parse_refs(text))
        gold = gold_pages(q)
        answers.append(f"### {q['engine']} — {q['q']}\n\n{text}\n")
        if q.get("kind") == "refusal":
            n_ref += 1
            good = bool(REFUSAL_RE.search(text))
            ok_refuse += good
            rows.append(f"| {q['engine']} | {q['q']} | отказ: {'да' if good else 'НЕТ'} | {len(refs)} ссылок | {lat[-1]:.0f} с |")
            continue
        if q.get("kind") == "conflict":  # обе стороны со ссылками и прямо названо противоречие
            n_conf += 1
            sides = [any(_pg(g) in refs for g in side) for side in q["sides"]]
            named = bool(CONFLICT_RE.search(text))
            good = all(sides) and named
            ok_conf += good
            rows.append(f"| {q['engine']} | {q['q']} | противоречие: {'да' if good else 'НЕТ'} "
                        f"(стороны {sum(sides)}/{len(sides)}, названо: {'да' if named else 'нет'}) | "
                        f"{', '.join(f'{d}:{p}' for d, p in sorted(refs))} | {lat[-1]:.0f} с |")
            continue
        n_norm += 1
        flat = text.replace("\n", " ")
        val = bool(q.get("answer_re") and re.search(q["answer_re"], flat, re.I))
        ref = bool(refs & gold)
        foreign = [r for r in refs if r[0] not in {m.id for m in manuals_for_engine(q["engine"])}]
        ok_val += val
        ok_ref += ref
        ok_ref_any += bool(refs) and not foreign
        ver = final.get("verification") if final else None
        rows.append(f"| {q['engine']} | {q['q']} | значение: {'да' if val else 'НЕТ'}; страница: {'да' if ref else 'НЕТ'}"
                    f"{'; ЧУЖОЙ ДВИГАТЕЛЬ' if foreign else ''} | "
                    f"{', '.join(f'{d}:{p}' for d, p in sorted(refs))} | {lat[-1]:.0f} с |"
                    + (f" проверка: {'ок' if ver and ver.get('ok') else 'замечания'}" if ver else ""))
    stats = {"norm_value_ok": f"{ok_val}/{n_norm}", "norm_gold_page_cited": f"{ok_ref}/{n_norm}",
             "conflicts_ok": f"{ok_conf}/{n_conf}", "refusals_ok": f"{ok_refuse}/{n_ref}",
             "avg_latency_s": round(sum(lat) / max(1, len(lat)), 1)}
    (answers_path or ROOT / "reports" / "rag_answers.md").write_text("# Ответы агента на контрольные вопросы\n\n" + "\n".join(answers),
                                                     encoding="utf-8")
    return rows, stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieval", action="store_true")
    ap.add_argument("--agent", nargs="?", const=0, type=int)
    ap.add_argument("--out", default="", help="свой файл отчёта (summary.json тогда не обновляется)")
    args = ap.parse_args()
    qs = json.loads(QFILE.read_text(encoding="utf-8"))
    out = ["# Оценка RAG", "", f"Вопросов: {len(qs)}. Режим поиска: {get_retriever().mode}.", ""]
    eval_retrieval_stats, agent_stats = {}, {}
    if args.retrieval:
        rows, st = eval_retrieval(qs)
        eval_retrieval_stats = st
        print("retrieval:", st)
        out += ["## Поиск страницы", "", f"`{json.dumps(st, ensure_ascii=False)}`", "",
                "| Двигатель | Вопрос | Ранг верной страницы | Топ-3 |", "|---|---|---|---|", *rows, ""]
    if args.agent is not None:
        ans = Path(args.out).with_name(Path(args.out).stem + "_answers.md") if args.out else None
        rows, st = eval_agent(qs, args.agent or None, ans)
        agent_stats = st
        print("agent:", st)
        out += ["## Ответы агента", "", f"`{json.dumps(st, ensure_ascii=False)}`", "",
                "| Двигатель | Вопрос | Результат | Ссылки | Время |", "|---|---|---|---|---|", *rows, ""]
    p = Path(args.out) if args.out else ROOT / "reports" / "rag_eval.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text("\n".join(out), encoding="utf-8")
    if args.out:  # отдельный прогон (другой режим поиска) — основные отчёты не трогаем
        print("отчёт:", p)
        return
    sp = ROOT / "reports" / "summary.json"
    summary = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    if args.retrieval:
        summary["retrieval"] = {**eval_retrieval_stats, "mode": get_retriever().mode}
    if args.agent is not None:
        summary["agent"] = agent_stats
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("отчёт:", p)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    import os

    os._exit(0)  # фоновые потоки torch/HF иногда не дают процессу завершиться на Windows
