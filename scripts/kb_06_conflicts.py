"""Шаг 6: поиск противоречий в руководствах одного двигателя (реестр kb/conflicts_auto.json).

1. Нормативы из карточек страниц (kb/pagemeta) группируются по смыслу параметра (эмбеддинги bge-m3).
2. Кандидаты — пары с похожим параметром и разными значениями или условиями («менее 15 мин» / «не ранее 15 мин»).
3. Модель (offline) отделяет настоящие противоречия от разных условий: новая деталь и предел износа, разные
   модификации двигателя, номинал и максимум — не противоречия.
4. Код сверяет цитаты с текстом страниц: запись с несовпавшей цитатой выбрасывается.
5. Кандидаты (kb/conflicts_auto.json) просматривает человек; принятые переносятся в реестр kb/conflicts.json,
   который читает агент (итог просмотра — reports/conflicts.md).

Кэш ответов модели — .cache/llm (повторный запуск бесплатен).
Запуск: .venv\\Scripts\\python scripts\\kb_06_conflicts.py [--sim 0.86] [--dry]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from app import llm  # noqa: E402
from app.config import ROOT, settings  # noqa: E402
from app.kb.conflicts import norm_text, quote_on_page  # noqa: E402
from app.kb.manuals import load_manuals  # noqa: E402
from app.kb.store import get_page, load_pages  # noqa: E402
from app.kb.textutil import numbers_in  # noqa: E402

MODEL = os.getenv("CONFLICT_MODEL", "ds/deepseek-v4-pro")
OUT = settings.kb_dir / "conflicts_auto.json"
QUAL = re.compile(r"не\s+менее|не\s+более|не\s+ранее|не\s+позднее|менее|более|до|от|свыше|ниже|выше|максим\w*|миним\w*")

SYSTEM = """Ты — инженер-моторист, проверяешь заводскую документацию на противоречия.
Тебе дают группы нормативов из руководств на ОДИН двигатель (руководство по эксплуатации и руководство по ремонту
или разные разделы одного руководства): параметр, значение, страница и фрагмент текста страницы вокруг значения.

Противоречие — это когда для ОДНОГО и того же параметра или операции, ОДНОЙ модификации двигателя и ОДНИХ условий
документы дают несовместимые значения или условия, и механик не может выполнить оба указания сразу.
НЕ противоречие: новая деталь и предельный износ; номинал, допуск и максимум; разные модификации (ЯМЗ-236М2 и
ЯМЗ-238М2, ЗМЗ-40904 и ЗМЗ-40905); разные узлы с похожими названиями; разные режимы (холостой ход и номинальные
обороты, прогретый и холодный двигатель); одинаковые значения в разных единицах; округление; опечатка распознавания,
если по фрагменту видно, что значение то же самое.

Верни строго JSON: {"conflicts": [{"items": ["id", "id"], "topic": "кратко, что регламентируется (вопрос механика)",
"summary": "1–2 предложения: в чём расхождение, с названиями документов", "quotes": {"id": "точная цитата из фрагмента
этого id, 1 предложение, слово в слово"}, "keywords": ["2–3 корня слов, которые будут в вопросе механика по теме,
например «зазор», «клапан»"], "confidence": 0.0–1.0}]}
Если противоречий нет — {"conflicts": []}. Лучше пропустить сомнительное, чем выдать ложное противоречие."""


def engine_groups() -> dict[str, list]:
    g = defaultdict(list)
    for m in load_manuals().values():
        g["/".join(m.engines)].append(m)
    return g


def collect_norms(docs: list) -> list[dict]:
    out = []
    for (doc, page), p in load_pages().items():
        if doc not in {m.id for m in docs}:
            continue
        for n in p.norms:
            param, value = str(n.get("param") or "").strip(), str(n.get("value") or "").strip()
            if not param or not value:
                continue
            out.append({"id": f"n{len(out)}", "doc": doc, "page": page, "section": p.section, "param": param,
                        "value": value, "unit": str(n.get("unit") or ""), "engine": str(n.get("engine") or "")})
    return out


def signature(n: dict) -> tuple:
    v = n["value"].lower().replace("ё", "е")
    return (frozenset(numbers_in(v)), frozenset(QUAL.findall(v)))


def other_engine(n: dict, engines: list[str]) -> bool:
    e = n["engine"].strip()
    return bool(e) and not any(x.split("-")[-1].split(".")[0][:3] in e for x in engines)


def context(n: dict, width: int = 320) -> str:
    text = get_page(n["doc"], n["page"]).text
    nt = re.sub(r"\s+", " ", text)
    nums = sorted(numbers_in(n["value"]), key=len, reverse=True)
    pos = -1
    for x in nums:
        for v in (x, x.replace(".", ",")):
            pos = nt.find(v)
            if pos >= 0:
                break
        if pos >= 0:
            break
    if pos < 0:
        pos = 0
    return nt[max(0, pos - width): pos + width]


def candidates(norms: list[dict], engines: list[str], sim: float) -> list[list[dict]]:
    from app.kb.search import get_retriever

    norms = [n for n in norms if not other_engine(n, engines)]
    if len(norms) < 2:
        return []
    texts = [f"{n['param']} ({n['unit']})" for n in norms]
    emb = get_retriever().embedder().encode(texts, normalize_embeddings=True, convert_to_numpy=True,
                                            batch_size=64, show_progress_bar=False).astype(np.float32)
    s = emb @ emb.T
    parent = list(range(len(norms)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    pairs = 0
    for i in range(len(norms)):
        for j in np.flatnonzero(s[i, i + 1:] >= sim) + i + 1:
            a, b = norms[i], norms[j]
            if (a["doc"], a["page"]) == (b["doc"], b["page"]) or signature(a) == signature(b):
                continue
            parent[find(i)] = find(j)
            pairs += 1
    groups = defaultdict(list)
    for i in range(len(norms)):
        groups[find(i)].append(norms[i])
    out = []
    for g in groups.values():
        if len(g) < 2 or len({(n["doc"], n["page"]) for n in g}) < 2:
            continue
        for k in range(0, len(g), 10):  # большие группы — частями, модели проще сравнивать
            part = g[k:k + 10]
            if len(part) >= 2:
                out.append(part)
    print(f"  нормативов {len(norms)}, пар-кандидатов {pairs}, групп {len(out)}", flush=True)
    return out


def judge(group_name: str, batch: list[list[dict]]) -> list[dict]:
    ms = load_manuals()
    blocks = []
    for gi, g in enumerate(batch, 1):
        lines = [f"### Группа {gi}"]
        for n in g:
            lines.append(f"- id {n['id']} | «{ms[n['doc']].code}», стр. {n['page']} | раздел: {n['section'][:80]} | "
                         f"{n['param']} = {n['value']} {n['unit']}" + (f" | двигатель: {n['engine']}" if n["engine"] else "")
                         + f"\n  фрагмент: …{context(n)}…")
        blocks.append("\n".join(lines))
    user = f"Двигатель: {group_name}.\n\n" + "\n\n".join(blocks)
    r = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], model=MODEL,
                     temperature=0, retries=3, response_format={"type": "json_object"}, reasoning_effort=None)
    try:
        return llm.parse_json(r["content"]).get("conflicts", [])
    except Exception:
        return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", type=float, default=0.86)
    ap.add_argument("--dry", action="store_true", help="только кандидаты, без модели")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    ms = load_manuals()
    found, report = [], ["# Противоречия в руководствах (найдены автоматически, цитаты сверены кодом)", ""]
    for gname, docs in engine_groups().items():
        engines = list(docs[0].engines)
        print(f"{gname}: {', '.join(m.id for m in docs)}", flush=True)
        norms = collect_norms(docs)
        by_id = {n["id"]: n for n in norms}
        groups = candidates(norms, engines, args.sim)
        if args.dry:
            for g in groups[:15]:
                print("   ", " | ".join(f"{n['doc']}:{n['page']} {n['param'][:40]}={n['value']}" for n in g[:4]))
            continue
        batches = [groups[i:i + 6] for i in range(0, len(groups), 6)]
        with ThreadPoolExecutor(args.workers) as ex:
            results = list(ex.map(lambda b: judge(gname, b), batches))
        for res in results:
            for c in res:
                items = [by_id[i] for i in c.get("items", []) if i in by_id]
                quotes = c.get("quotes") or {}
                if len(items) < 2 or float(c.get("confidence") or 0) < 0.7:
                    continue
                sts = []
                for n in items:
                    q = str(quotes.get(n["id"]) or "").strip()
                    if q and quote_on_page(n["doc"], n["page"], q) and len(norm_text(q)) >= 15:
                        sts.append({"doc": n["doc"], "page": n["page"], "quote": q})
                sts = list({(s["doc"], s["page"]): s for s in sts}.values())
                if len(sts) < 2:
                    continue
                kws = [re.escape(k.lower().replace("ё", "е")[:8]) for k in c.get("keywords", []) if len(k) >= 3][:3]
                entry = {"id": f"A{len(found) + 1:03d}", "engines": engines, "topic": str(c.get("topic", ""))[:120],
                         "summary": str(c.get("summary", ""))[:400], "statements": sts,
                         "triggers": [kws] if len(kws) >= 2 else [], "safe_rule": "", "resolution": "",
                         "status": "auto", "confidence": c.get("confidence")}
                found.append(entry)
                report.append(f"## {entry['id']} · {gname} · {entry['topic']}\n\n{entry['summary']}\n")
                for s in sts:
                    report.append(f"- «{ms[s['doc']].code}», стр. {s['page']}: «{s['quote']}»")
                report.append("")
    if args.dry:
        return
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    report.insert(2, f"Найдено: {len(found)}. Проверено кодом: каждая цитата есть на указанной странице PDF.\n")
    (ROOT / "reports" / "conflicts.md").write_text("\n".join(report), encoding="utf-8")
    print(f"Готово: {len(found)} противоречий → {OUT}")


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
