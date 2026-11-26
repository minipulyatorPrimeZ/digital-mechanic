"""Аудит документации заказчика: что агент узнал о руководствах и данных, пока строил базу знаний.

- противоречия между руководствами одного двигателя (реестр kb/conflicts.json);
- матрица покрытия «двигатель × тип неисправности F01–F14»: где есть процедуры, где только общие сведения, где узла нет;
- проверки, в которых тип отклонения от ML не соответствует конструкции двигателя машины;
- страницы-сканы, распознанные по изображению, и схемы затяжки, переписанные с рисунков.
"""
from __future__ import annotations

import json
from functools import lru_cache

from app.config import settings
from app.fleet import fault_types, load_fleet
from app.kb.conflicts import load_conflicts
from app.kb.manuals import load_manuals
from app.kb.store import _figures, load_pages

STATUS_RU = {"covered": "есть процедуры", "general": "только общие сведения", "absent": "узла нет у двигателя"}


@lru_cache(maxsize=1)
def build() -> dict:
    from app.rules import assess, fault_cards

    ms = load_manuals()
    pages = load_pages()
    docs = []
    for m in ms.values():
        own = [p for (d, _), p in pages.items() if d == m.id]
        docs.append({"id": m.id, "code": m.code, "short": m.short, "engines": list(m.engines), "pages": len(own),
                     "ocr_pages": sum(p.ocr for p in own),
                     "figures": sum(len(v) for k, v in _figures().items() if k.split(":")[0] == m.id)})
    cards = fault_cards()
    groups = sorted({k.split("|")[0] for k in cards})
    codes = sorted(fault_types())
    matrix = []
    for g in groups:
        row = {"engine": g, "cells": []}
        for c in codes:
            card = cards.get(f"{g}|{c}") or {}
            row["cells"].append({"code": c, "status": card.get("status", "unknown"), "why": card.get("why", ""),
                                 "refs": [f"{r['doc']}:{r['page']}" for r in card.get("refs", [])][:6]})
        matrix.append(row)
    mismatches = []
    for v in load_fleet().values():
        for s in v.sessions:
            if s["status"] != "anomaly":
                continue
            a = assess(s, v)
            if a.applicability.get("status") == "absent":
                mismatches.append({"vehicle_id": v.vehicle_id, "session_id": s["session_id"], "engine": v.engine_model,
                                   "code": s["anomaly_type"], "title": s["anomaly_title"],
                                   "why": a.applicability.get("why", "")})
    conflicts = [c.to_dict() | {"summary": c.summary} for c in load_conflicts()]
    counts = {
        "manuals": len(ms), "pages": len(pages), "ocr_pages": sum(p.ocr for p in pages.values()),
        "figures": sum(len(v) for v in _figures().values()), "conflicts": len(conflicts),
        "conflicts_confirmed": sum(c["status"] == "confirmed" for c in conflicts),
        "mismatches": len(mismatches),
        "covered": sum(c["status"] == "covered" for r in matrix for c in r["cells"]),
        "general": sum(c["status"] == "general" for r in matrix for c in r["cells"]),
        "absent": sum(c["status"] == "absent" for r in matrix for c in r["cells"]),
    }
    return {"counts": counts, "docs": docs, "codes": [{"code": c, "title": fault_types()[c]} for c in codes],
            "matrix": matrix, "conflicts": conflicts, "mismatches": mismatches, "status_ru": STATUS_RU}


def to_markdown(a: dict | None = None) -> str:
    """Отчёт для заказчика (reports/doc_audit.md)."""
    a = a or build()
    c = a["counts"]
    ms = load_manuals()
    out = ["# Аудит документации и данных заказчика", "",
           "Собрано автоматически, пока агент строил базу знаний; цитаты сверены со страницами PDF кодом.", "",
           f"- Руководств: {c['manuals']}, страниц: {c['pages']}; распознано по изображению (сканы и таблицы с потерянными "
           f"знаками): {c['ocr_pages']}; схем затяжки переписано с рисунков: {c['figures']}.",
           f"- Противоречий между руководствами: **{c['conflicts']}** (подтверждено заказчиком: {c['conflicts_confirmed']}).",
           f"- Матрица «двигатель × тип неисправности»: процедуры есть — {c['covered']}, только общие сведения — "
           f"{c['general']}, узла нет у двигателя — {c['absent']}.",
           f"- Проверок, где тип отклонения от ML не соответствует конструкции двигателя: **{c['mismatches']}**.", "",
           "## Противоречия в руководствах", ""]
    for k in a["conflicts"]:
        out.append(f"### {k['id']} · {k['topic']}" + (" · подтверждено заказчиком" if k["status"] == "confirmed" else ""))
        out.append("")
        out.append(k["summary"])
        for s in k["statements"]:
            out.append(f"- «{ms[s['doc']].code}», стр. {s['page']}: «{s['quote']}»")
        if k.get("safe_rule"):
            out.append(f"- До уточнения: {k['safe_rule']}.")
        out.append("")
    out += ["## Покрытие типов неисправностей руководствами", "",
            "| Двигатель | " + " | ".join(x["code"] for x in a["codes"]) + " |",
            "|---|" + "---|" * len(a["codes"])]
    mark = {"covered": "✅", "general": "🟡", "absent": "⛔"}
    for r in a["matrix"]:
        out.append(f"| {r['engine']} | " + " | ".join(mark.get(x["status"], "?") for x in r["cells"]) + " |")
    out += ["", "✅ есть процедуры проверки и ремонта · 🟡 только общие сведения и общий осмотр · ⛔ узла нет у двигателя.",
            "", "## Данные ML, противоречащие конструкции двигателя", "",
            "| Машина | Проверка | Двигатель | Тип от ML | Почему не подходит |", "|---|---|---|---|---|"]
    for m in a["mismatches"]:
        out.append(f"| {m['vehicle_id']} | {m['session_id']} | {m['engine']} | {m['code']} {m['title']} | "
                   f"{m['why'][:160]} |")
    out += ["", "## Руководства", "", "| Документ | Двигатели | Страниц | Распознано по изображению | Схем затяжки |",
            "|---|---|---|---|---|"]
    for d in a["docs"]:
        out.append(f"| {d['code']} | {', '.join(d['engines'])} | {d['pages']} | {d['ocr_pages']} | {d['figures']} |")
    return "\n".join(out)


if __name__ == "__main__":  # .venv\Scripts\python -m app.kb.docaudit → reports/doc_audit.md
    (settings.kb_dir.parent / "reports" / "doc_audit.md").write_text(to_markdown(), encoding="utf-8")
    print(json.dumps(build()["counts"], ensure_ascii=False))
