"""Сводка для главного механика: утренний брифинг одной фразой (на экране и голосом) и неисправности,
которые повторяются в парке (одна модель двигателя — один тип отклонения у нескольких машин)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date


def _num(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    word = one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
    return f"{n} {word}"


def briefing(rows: list[dict], sent_tickets: int) -> str:
    """Брифинг по последним проверкам: сколько машин на дефектовку до рейса, что требует внимания, кого брать первым."""
    q = [r for r in rows if r["category"] == "quarantine"]
    att = [r for r in rows if r["category"] == "attention"]
    ok = [r for r in rows if r["category"] == "ok"]
    crit = [r for r in q if "критичный узел" in (r.get("reason") or "")]
    rerec = [r for r in att if r["status"] == "check_failed" or r.get("needs_rerecord")]
    insp = [r for r in att if r.get("needs_inspection") and not r.get("needs_rerecord")]
    absent = [r for r in att if r.get("applicability") == "absent"]
    rest = len(att) - len(rerec) - len(insp) - len(absent)
    parts = [f"Сводка на {date.today():%d.%m.%Y}: в парке {_num(len(rows), 'машина', 'машины', 'машин')}."]
    if q:
        parts.append(f"Дефектовка до выпуска в рейс — {len(q)}"
                     + (f", из них с критичным узлом — {len(crit)}" if crit else "") + ".")
    if att:
        what = [f"повторить запись — {len(rerec)}" if rerec else "",
                f"проверить осмотром — {len(insp)}" if insp else "",
                f"тип отклонения не подходит к двигателю — {len(absent)}" if absent else "",
                f"дефектовка на ближайшем ТО — {rest}" if rest > 0 else ""]
        parts.append(f"Требуют внимания — {len(att)}: " + ", ".join(w for w in what if w) + ".")
    parts.append(f"В норме — {len(ok)}.")
    # первыми — критичные узлы (смазка, перегрев, тормоза, цепь ГРМ), затем по выраженности отклонения
    first = sorted(q or att, key=lambda r: (0 if "критичный узел" in (r.get("reason") or "") else 1,
                                            -(r.get("score") or 0)))[:3]
    if first:
        parts.append("Первыми в работу: " + "; ".join(f"{r['vehicle_id']} — {(r.get('fault') or r.get('reason') or '').lower()}"
                                                     for r in first) + ".")
    parts.append(f"Заявок отправлено в ТОиР: {sent_tickets}.")
    return " ".join(parts)


def recurring(fleet: dict) -> list[dict]:
    """Один и тот же тип отклонения у нескольких машин с одной моделью двигателя — повод проверить партию запчастей,
    масло, режим эксплуатации, а не только чинить каждую машину по отдельности."""
    agg: dict[tuple, dict] = defaultdict(lambda: {"vehicles": set(), "checks": 0})
    for v in fleet.values():
        for s in v.sessions:
            if s["status"] == "anomaly":
                k = (v.engine_model, s["anomaly_type"], s["anomaly_title"])
                agg[k]["vehicles"].add(v.vehicle_id)
                agg[k]["checks"] += 1
    out = [{"engine": e, "code": c, "title": t, "vehicles": len(x["vehicles"]), "checks": x["checks"],
            "ids": sorted(x["vehicles"])} for (e, c, t), x in agg.items() if len(x["vehicles"]) >= 2]
    out.sort(key=lambda r: (-r["vehicles"], -r["checks"], r["engine"], r["code"]))
    return out[:6]
