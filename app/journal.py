"""Журнал работы по машине: длящийся ремонт продолжается с того места, где остановились.

Встреча с заказчиком 27.11: ремонт двигателя может идти несколько дней. Сегодня машину продиагностировали, вечером
раскидали двигатель, утром продолжает другой механик из второй смены, через полгода машина возвращается после
некачественного ремонта. Поэтому разговор привязан к машине, а не к устройству или сессии браузера: при выборе
машины механик видит, что уже делали и на чём остановились, а агент получает краткую выжимку прошлых разговоров.

Источник — журнал аудита (вопросы и ответы агента, осмотры, фото дефектов, отправленные заявки, вопросы без ответа).
"""
from __future__ import annotations

import re

from app import audit

READY = ("Черновик заявки готов", "Заявка собрана")  # старый и новый текст ответа «заявка готова к отправке»
KINDS = ("diagnose", "question", "inspection", "photo", "ticket_sent", "escalation")
URG_RU = {"high": "высокий", "medium": "средний", "low": "низкий"}


def _brief(text: str, n: int = 170) -> str:
    """Первая содержательная строка ответа без разметки и ссылок — для напоминания, не как источник цифр."""
    for line in (text or "").splitlines():
        s = re.sub(r"\[\[[^\]]*\]\]|\*\*|^#+\s*|^\s*[-*•]\s*|^\s*\d+[.)]\s*", "", line).strip()
        s = re.sub(r"\s+", " ", s)
        if len(s) >= 12 and not s.lower().startswith(("наблюдения", "вероятные причины", "что проверить")):
            return s[:n] + ("…" if len(s) > n else "")
    return ""


def _entry(r: dict) -> dict | None:
    d, kind = r.get("detail") or {}, r["kind"]
    e = {"ts": r["ts"], "kind": kind, "session_id": r.get("session_id"), "chat_id": r.get("chat_id")}
    if kind in ("question", "diagnose"):
        q = (r.get("question") or "").strip()
        if r.get("status") != "ok" or not q:
            return None
        if q.startswith("[Система]"):
            return None
        if q.startswith("Получить результат диагностики"):
            e["text"] = f"Разбор проверки {r.get('session_id') or ''}".strip()
        elif q.startswith("Создать заявку"):
            e["text"] = "Заявка собрана, ждёт отправки"
            e["draft"] = True
        elif q.startswith("[Фото механика]"):
            e["text"] = "Вопрос по фото дефекта"
        else:
            e["text"] = q[:200]
        e["answer"] = _brief(r.get("answer") or "")
    elif kind == "inspection":
        e["text"] = ("Осмотр: неисправность подтверждена" if d.get("result") == "confirmed"
                     else "Осмотр: неисправность не подтвердилась") + (f" — {d['note']}" if d.get("note") else "")
    elif kind == "photo":
        e["text"] = "Фото дефекта" + (f": {d['summary']}" if d.get("summary") else "")
        e["url"] = d.get("url")
    elif kind == "ticket_sent":
        u = (d.get("payload") or {}).get("urgency")
        e["text"] = f"Заявка {d.get('ticket_id')} отправлена в ТОиР" + (
            f", приоритет {URG_RU.get(u, u)}" + (" (выбор механика)" if d.get("urgency_by_mechanic") else "") if u else "")
    elif kind == "escalation":
        e["text"] = f"Вопрос без ответа в руководствах передан администратору: «{(d.get('question') or '')[:120]}»"
    else:
        return None
    return e


def entries(vehicle_id: str, limit: int = 12, before_chat: str | None = None) -> list[dict]:
    """Последние события по машине, от старых к новым. before_chat — без событий текущего разговора."""
    rows = [r for r in audit.recent(limit=150, vehicle_id=vehicle_id) if r["kind"] in KINDS]
    out = []
    for r in rows:  # от новых к старым
        if before_chat and r.get("chat_id") == before_chat:
            continue
        e = _entry(r)
        if e:
            out.append(e)
        if len(out) >= limit:
            break
    return list(reversed(out))


def _when(ts: str) -> str:
    return f"{ts[8:10]}.{ts[5:7]} {ts[11:16]}" if ts and len(ts) >= 16 else (ts or "")


def summary(vehicle_id: str) -> dict | None:
    """Для интерфейса: последние события и «на чём остановились»."""
    es = entries(vehicle_id)
    if not es:
        return None
    last = es[-1]
    # типовой ответ «заявка собрана» — шум, если после него работа продолжилась
    es = [e for e in es[:-1] if not (e.get("draft") and (e.get("answer") or "").startswith(READY))] + [last]
    if last["kind"] in ("question", "diagnose") and not last.get("draft"):
        stop = f"«{last['text']}»" + (f" — {last['answer']}" if last.get("answer") else "")
    elif last.get("draft"):
        ans = last.get("answer") or ""
        stop = ans if ans and not ans.startswith(READY) else "заявка собрана, но не отправлена в ТОиР"
    else:
        stop = last["text"]
    return {"entries": es, "last_ts": last["ts"], "last_when": _when(last["ts"]), "stopped_at": stop}


def memory_note(vehicle_id: str, chat_id: str | None = None) -> str | None:
    """Выжимка прошлых разговоров по машине для агента (их мог вести другой механик)."""
    es = entries(vehicle_id, limit=10, before_chat=chat_id)
    if not es:
        return None
    lines = ["[Журнал работы по этой машине — прошлые разговоры; их мог вести другой механик. Цифры отсюда не "
             "повторяй без ссылки на страницу руководства: если нужны — найди заново.]"]
    for e in es:
        s = f"- {_when(e['ts'])}"
        if e.get("session_id"):
            s += f" · {e['session_id']}"
        s += f" · {e['text']}"
        if e.get("answer"):
            s += f" → {e['answer']}"
        lines.append(s)
    note = "\n".join(lines)
    return note[:2200]
