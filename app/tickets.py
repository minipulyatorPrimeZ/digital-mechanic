"""Заявки на дефектовку: черновик → проверка → подтверждение механиком → Mock ТОиР → локальное хранилище.

Заглушка ТОиР хранит заявки в памяти и списка не отдаёт, поэтому историю заявок по машине ведём сами (SQLite).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app import clients
from app.config import settings
from app.kb.manuals import load_manuals, manuals_for_engine
from app.kb.store import get_page

_lock = threading.Lock()


class Reference(BaseModel):
    manual: str = Field(min_length=1)
    pdf_page: int = Field(ge=1)


class TicketPayload(BaseModel):
    """Ровно контракт POST /tickets из раздела 5 ТЗ v6."""
    vehicle_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    anomaly_type: str = Field(pattern=r"^F(0[1-9]|1[0-4])$")
    conclusion: str = Field(min_length=1)
    urgency: Literal["low", "medium", "high"]
    operations: list[str] = Field(min_length=1)
    spare_parts: list[str]
    references: list[Reference] = Field(min_length=1)


def _db() -> sqlite3.Connection:
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.var_dir / "tickets.db", check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS tickets (
        draft_id TEXT PRIMARY KEY, ticket_id TEXT, vehicle_id TEXT, session_id TEXT, status TEXT,
        created_at TEXT, sent_at TEXT, payload TEXT, meta TEXT)""")
    return con


def doc_by_manual_name(name: str) -> str | None:
    """Ссылку модели вида '236.01.01 РК', 'yamz236_rk' или '236 РК' приводим к id документа."""
    n = name.strip().lower()
    for m in load_manuals().values():
        if n in (m.id.lower(), m.code.lower(), m.short.lower(), m.title.lower()):
            return m.id
    for m in load_manuals().values():
        if m.code.lower() in n or n in m.code.lower():
            return m.id
    return None


def build_draft(*, vehicle, assessment, conclusion: str, operations: list[str], spare_parts: list[str],
                refs: list[dict]) -> tuple[dict | None, list[str]]:
    """Собирает черновик и проверяет его. Возвращает (черновик, ошибки). Приоритет ставит слой правил."""
    errors = []
    if assessment is None:
        return None, ["Сначала нужно получить результат диагностики этой проверки."]
    if not assessment.can_ticket:
        return None, [assessment.ticket_block or "Заявка по этой проверке не оформляется."]
    if assessment.needs_inspection:
        return None, ["Уверенность ML низкая: заявка — только после осмотра узла на машине. Механик отмечает "
                      "результат («Подтверждаю» в карточке вердикта или сообщает в чате)."]
    allowed = {m.id for m in manuals_for_engine(vehicle.engine_model)}
    references, seen = [], set()
    for r in refs or []:
        doc = doc_by_manual_name(str(r.get("manual") or r.get("doc") or ""))
        try:
            page = int(r.get("pdf_page") or r.get("page") or 0)
        except (TypeError, ValueError):
            page = 0
        if not doc:
            errors.append(f"Неизвестный документ «{r.get('manual')}».")
            continue
        if doc not in allowed:
            errors.append(f"Документ «{load_manuals()[doc].code}» не относится к двигателю {vehicle.engine_model}.")
            continue
        if not get_page(doc, page):
            errors.append(f"В документе «{load_manuals()[doc].code}» нет страницы {page}.")
            continue
        if (doc, page) not in seen:
            seen.add((doc, page))
            references.append({"manual": load_manuals()[doc].code, "pdf_page": page, "doc": doc})
    ops = [o.strip() for o in operations or [] if o and o.strip()]
    parts = [p.strip() for p in spare_parts or [] if p and p.strip()]
    if not ops:
        errors.append("Нужен хотя бы один вид работ.")
    if not references:
        errors.append("Нужна хотя бы одна ссылка на страницу руководства этого двигателя.")
    if not conclusion or not conclusion.strip():
        errors.append("Нужен диагноз (conclusion).")
    if errors:
        return None, errors
    payload = TicketPayload(
        vehicle_id=vehicle.vehicle_id, session_id=assessment.session_id, anomaly_type=assessment.code,
        conclusion=conclusion.strip(), urgency=assessment.urgency, operations=ops, spare_parts=parts,
        references=[{"manual": r["manual"], "pdf_page": r["pdf_page"]} for r in references],
    ).model_dump()
    draft = {
        "draft_id": "D-" + uuid.uuid4().hex[:8],
        "payload": payload,
        "ref_docs": [{"doc": r["doc"], "page": r["pdf_page"]} for r in references],
        "urgency_reasons": assessment.urgency_reasons,
        "inspection": assessment.inspection or None,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    with _lock:
        con = _db()
        con.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?)",
                    (draft["draft_id"], None, vehicle.vehicle_id, assessment.session_id, "draft",
                     draft["created_at"], None, json.dumps(payload, ensure_ascii=False),
                     json.dumps({k: v for k, v in draft.items() if k != "payload"}, ensure_ascii=False)))
        con.commit()
        con.close()
    return draft, []


def get_draft(draft_id: str) -> dict | None:
    con = _db()
    row = con.execute("SELECT draft_id, ticket_id, vehicle_id, session_id, status, created_at, sent_at, payload, meta "
                      "FROM tickets WHERE draft_id=?", (draft_id,)).fetchone()
    con.close()
    return _row(row) if row else None


def _row(row) -> dict:
    d = dict(zip(["draft_id", "ticket_id", "vehicle_id", "session_id", "status", "created_at", "sent_at"], row[:7]))
    d["payload"] = json.loads(row[7])
    d.update(json.loads(row[8] or "{}"))
    return d


def submit(draft_id: str, urgency: str | None = None) -> dict:
    """Отправка в ТОиР — только по кнопке механика. Повторная отправка того же черновика не создаёт дубль.

    urgency — приоритет, выбранный механиком при подтверждении: система его предлагает, окончательный выбор за
    механиком (разъяснение заказчика 26.11). Предложение системы сохраняется в черновике (urgency_system)."""
    with _lock:
        d = get_draft(draft_id)
        if not d:
            raise ValueError("Черновик заявки не найден")
        if d["status"] == "sent":
            return d
        if urgency and urgency != d["payload"]["urgency"]:
            if urgency not in ("low", "medium", "high"):
                raise ValueError("Приоритет: low, medium или high")
            meta = {k: v for k, v in d.items() if k not in
                    ("draft_id", "ticket_id", "vehicle_id", "session_id", "status", "created_at", "sent_at", "payload")}
            meta.setdefault("urgency_system", d["payload"]["urgency"])
            meta["urgency_by_mechanic"] = True
            d["payload"]["urgency"] = urgency
            con = _db()
            con.execute("UPDATE tickets SET payload=?, meta=? WHERE draft_id=?",
                        (json.dumps(d["payload"], ensure_ascii=False), json.dumps(meta, ensure_ascii=False), draft_id))
            con.commit()
            con.close()
        payload = TicketPayload(**d["payload"]).model_dump()
        resp = clients.create_ticket(payload)
        con = _db()
        con.execute("UPDATE tickets SET ticket_id=?, status='sent', sent_at=? WHERE draft_id=?",
                    (resp["ticket_id"], datetime.now().isoformat(timespec="seconds"), draft_id))
        con.commit()
        con.close()
        return get_draft(draft_id)


def tickets_for(vehicle_id: str, session_id: str | None = None, sent_only: bool = True) -> list[dict]:
    con = _db()
    q = "SELECT draft_id, ticket_id, vehicle_id, session_id, status, created_at, sent_at, payload, meta FROM tickets WHERE vehicle_id=?"
    args = [vehicle_id]
    if session_id:
        q += " AND session_id=?"
        args.append(session_id)
    if sent_only:
        q += " AND status='sent'"
    rows = con.execute(q + " ORDER BY created_at", args).fetchall()
    con.close()
    return [_row(r) for r in rows]


# ------------------------------------------------------------------ осмотр механиком (низкая уверенность ML)


def _inspections(con: sqlite3.Connection) -> sqlite3.Connection:
    con.execute("""CREATE TABLE IF NOT EXISTS inspections (
        vehicle_id TEXT, session_id TEXT, result TEXT, note TEXT, at TEXT, PRIMARY KEY (vehicle_id, session_id))""")
    return con


def record_inspection(vehicle_id: str, session_id: str, result: str, note: str = "") -> dict:
    """Результат осмотра узла механиком: confirmed — неисправность подтвердилась, not_confirmed — нет."""
    if result not in ("confirmed", "not_confirmed"):
        raise ValueError("result: confirmed или not_confirmed")
    rec = {"vehicle_id": vehicle_id, "session_id": session_id, "result": result, "note": (note or "").strip()[:500],
           "at": datetime.now().isoformat(timespec="seconds")}
    with _lock:
        con = _inspections(_db())
        con.execute("INSERT OR REPLACE INTO inspections VALUES (?,?,?,?,?)",
                    (vehicle_id, session_id, result, rec["note"], rec["at"]))
        con.commit()
        con.close()
    return rec


def inspection_for(vehicle_id: str, session_id: str) -> dict | None:
    con = _inspections(_db())
    row = con.execute("SELECT vehicle_id, session_id, result, note, at FROM inspections WHERE vehicle_id=? AND "
                      "session_id=?", (vehicle_id, session_id)).fetchone()
    con.close()
    return dict(zip(["vehicle_id", "session_id", "result", "note", "at"], row)) if row else None


def all_inspections() -> dict[tuple[str, str], dict]:
    con = _inspections(_db())
    rows = con.execute("SELECT vehicle_id, session_id, result, note, at FROM inspections").fetchall()
    con.close()
    return {(r[0], r[1]): dict(zip(["vehicle_id", "session_id", "result", "note", "at"], r)) for r in rows}


def all_sent() -> list[dict]:
    con = _db()
    rows = con.execute("SELECT draft_id, ticket_id, vehicle_id, session_id, status, created_at, sent_at, payload, meta "
                       "FROM tickets WHERE status='sent' ORDER BY sent_at").fetchall()
    con.close()
    return [_row(r) for r in rows]
