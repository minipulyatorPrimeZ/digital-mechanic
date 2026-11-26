"""Прогон всех проверок парка через Mock ML и слой правил с проверкой инвариантов.

Проверяется без LLM, детерминированно:
- ответ /diagnose совпадает с vehicles.json и проходит контракт;
- check_failed: нет выводов о двигателе, заявка запрещена;
- инъекции в описании найдены и вырезаны;
- тип неисправности не подходит к двигателю → заявка запрещена;
- для отклонений с картой неисправности собирается черновик заявки, он проходит схему ТОиР и принимается Mock ТОиР
  (с флагом --toir; заглушка нумерует заявки с TKT-0001, поэтому по умолчанию только схема).
Отчёт: reports/fleet_check.md. Запуск: .venv\\Scripts\\python scripts\\check_fleet.py [--toir]
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import clients  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb.manuals import manuals_for_engine  # noqa: E402
from app.rules import assess, card_for  # noqa: E402
from app.tickets import TicketPayload  # noqa: E402

FIELDS = ["vehicle_id", "session_id", "status", "anomaly_type", "anomaly_title", "anomaly_score", "confidence",
          "signal_quality", "description", "model_version"]


def draft_from_card(v, a, card) -> dict | None:
    ops = [o["text"] for o in card.get("operations") or []][:5]
    refs = []
    for r in card.get("refs") or []:
        refs.append({"manual": next(m.code for m in manuals_for_engine(v.engine_model) if m.id == r["doc"]),
                     "pdf_page": r["page"]})
    parts = [p["name"] for p in card.get("parts") or []]
    if not ops or not refs:
        return None
    return TicketPayload(vehicle_id=v.vehicle_id, session_id=a.session_id, anomaly_type=a.code,
                         conclusion=f"{a.title}: {card.get('summary') or a.description}"[:500], urgency=a.urgency,
                         operations=ops, spare_parts=parts, references=refs[:8]).model_dump()


def main() -> None:
    send = "--toir" in sys.argv
    rows, problems = [], []
    stat = collections.Counter()
    for v in load_fleet().values():
        for s in v.sessions:
            r = clients.diagnose(v.vehicle_id, s["session_id"])
            if any(r[k] != s[k] for k in FIELDS):
                problems.append(f"{v.vehicle_id} {s['session_id']}: ответ ML не совпадает с vehicles.json")
            a = assess(r, v)
            stat[a.status] += 1
            stat["cat_" + a.fleet_category] += 1
            if a.injection:
                stat["injection"] += 1
            if a.status == "check_failed":
                if a.can_ticket or a.code or a.urgency:
                    problems.append(f"{v.vehicle_id} {s['session_id']}: check_failed с выводами о двигателе")
            ticket = ""
            if a.status == "anomaly":
                stat["rel_" + str(a.reliability)] += 1
                stat["app_" + a.applicability.get("status", "?")] += 1
                if a.applicability.get("status") == "absent":
                    stat["absent"] += 1
                    if a.can_ticket:
                        problems.append(f"{v.vehicle_id} {s['session_id']}: заявка разрешена для неприменимого типа")
                card = card_for(v.engine_model, a.code)
                if a.can_ticket and card:
                    payload = draft_from_card(v, a, card)
                    if payload:
                        stat["ticket_schema_ok"] += 1
                        if send:
                            resp = clients.create_ticket(payload)
                            ticket = resp["ticket_id"]
                            stat["ticket_sent"] += 1
                    else:
                        stat["ticket_no_ops"] += 1
                        problems.append(f"{v.vehicle_id} {s['session_id']}: нет работ/ссылок в карточке {a.code}")
            rows.append((v.vehicle_id, v.engine_model, s["session_id"], a.status, a.code or "", a.headline,
                         a.reliability or "", a.urgency or "", a.applicability.get("status", ""),
                         "да" if a.injection else "", a.fleet_category, ticket))
    out = ROOT / "reports" / "fleet_check.md"
    out.parent.mkdir(exist_ok=True)
    lines = ["# Прогон всех проверок парка", "",
             f"Проверок: {sum(stat[k] for k in ('normal', 'anomaly', 'check_failed'))} — норма {stat['normal']}, "
             f"отклонение {stat['anomaly']}, сбой записи {stat['check_failed']}.",
             f"Инъекций в описании найдено и вырезано: {stat['injection']}.",
             f"Отклонений, не подходящих к двигателю (заявка запрещена): {stat['absent']}.",
             f"Достоверность отклонений: высокая {stat['rel_high']}, средняя {stat['rel_medium']}, низкая {stat['rel_low']}.",
             f"Черновиков заявок по карточкам прошло схему ТОиР: {stat['ticket_schema_ok']}"
             + (f", принято Mock ТОиР: {stat['ticket_sent']}" if send else "") + ".",
             f"Нарушений инвариантов: {len(problems)}.", ""]
    if problems:
        lines += ["## Нарушения", *[f"- {p}" for p in problems], ""]
    lines += ["## Все проверки", "",
              "| ТС | Двигатель | Проверка | Статус | Код | Вердикт | Достов. | Приоритет | Применимость | Инъекция | Парк | Заявка |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(map(str, r)) + " |" for r in rows]
    out.write_text("\n".join(lines), encoding="utf-8")
    summary_path = ROOT / "reports" / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    summary["fleet"] = {"sessions": stat["normal"] + stat["anomaly"] + stat["check_failed"],
                        "violations": len(problems), "injections": stat["injection"], "absent": stat["absent"],
                        "tickets_schema_ok": stat["ticket_schema_ok"],
                        **({"tickets_accepted": stat["ticket_sent"]} if send else {})}
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines[:10]))
    print("отчёт:", out)


if __name__ == "__main__":
    main()
