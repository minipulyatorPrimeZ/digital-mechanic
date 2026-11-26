"""Журнал работы агента (аудит): что спросили, что ответил агент, какие инструменты вызвал, на какие страницы
сослался, что проверил код, сколько времени и токенов ушло.

SQLite var/audit.db. Личных данных механика не пишем: только госномер машины, тексты вопросов и ответов.
Стоимость считается по цене за 1 млн токенов из .env (LLM_PRICE_IN_PER_1M, LLM_PRICE_OUT_PER_1M).
"""
from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import threading
from datetime import datetime

from app.config import settings

_lock = threading.Lock()
COLS = ["id", "ts", "chat_id", "vehicle_id", "session_id", "engine", "kind", "question", "answer", "tools", "sources",
        "verification", "conflicts", "verdict", "detail", "latency", "llm_calls", "prompt_tokens",
        "completion_tokens", "model", "channel", "status"]


def db_path():
    """Прогоны скриптов (оценка качества, расчёт стоимости) пишут в свой журнал: AUDIT_DB=var/audit_runs.db."""
    from pathlib import Path

    return Path(os.getenv("AUDIT_DB") or settings.var_dir / "audit.db")


def _db() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS turns (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, chat_id TEXT, vehicle_id TEXT, session_id TEXT, engine TEXT,
        kind TEXT, question TEXT, answer TEXT, tools TEXT, sources TEXT, verification TEXT, conflicts TEXT,
        verdict TEXT, detail TEXT, latency REAL, llm_calls INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER,
        model TEXT, channel TEXT, status TEXT)""")
    return con


def cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    return (prompt_tokens * settings.price_in + completion_tokens * settings.price_out) / 1_000_000


def log(rec: dict) -> None:
    """Запись хода диалога или события (заявка отправлена, отметка осмотра, распознан номер)."""
    row = {c: rec.get(c) for c in COLS if c != "id"}
    row["ts"] = row["ts"] or datetime.now().isoformat(timespec="seconds")
    for k in ("tools", "sources", "verification", "conflicts", "verdict", "detail"):
        if row[k] is not None and not isinstance(row[k], str):
            row[k] = json.dumps(row[k], ensure_ascii=False, default=str)
    try:
        with _lock:
            con = _db()
            con.execute(f"INSERT INTO turns ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            con.commit()
            con.close()
    except Exception:  # журнал не должен ронять работу механика
        pass


def event(kind: str, vehicle_id: str, session_id: str | None = None, detail: dict | None = None,
          chat_id: str | None = None) -> None:
    log({"kind": kind, "vehicle_id": vehicle_id, "session_id": session_id, "detail": detail or {}, "chat_id": chat_id,
         "status": "ok"})


def _rows(where: str = "", args: tuple = (), limit: int = 200) -> list[dict]:
    con = _db()
    rows = con.execute(f"SELECT {', '.join(COLS)} FROM turns {where} ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
    con.close()
    out = []
    for r in rows:
        d = dict(zip(COLS, r))
        for k in ("tools", "sources", "verification", "conflicts", "verdict", "detail"):
            try:
                d[k] = json.loads(d[k]) if d[k] else None
            except (TypeError, ValueError):
                pass
        d["cost_usd"] = round(cost_usd(d["prompt_tokens"] or 0, d["completion_tokens"] or 0), 6)
        out.append(d)
    return out


def recent(limit: int = 100, vehicle_id: str | None = None) -> list[dict]:
    if vehicle_id:
        return _rows("WHERE vehicle_id=?", (vehicle_id,), limit)
    return _rows(limit=limit)


def summary() -> dict:
    """Средние по журналу: время ответа, токены и стоимость хода и полного цикла по машине."""
    all_rows = _rows(limit=100000)
    fb = [t for t in all_rows if t["kind"] == "feedback" and isinstance(t["detail"], dict)]
    turns = [t for t in all_rows if t["kind"] in ("diagnose", "question")]
    llm_turns = [t for t in turns if t["llm_calls"]]
    n = max(1, len(llm_turns))
    avg = lambda key: sum((t[key] or 0) for t in llm_turns) / n  # noqa: E731
    chats = {}
    for t in turns:
        chats.setdefault(t["chat_id"], []).append(t)
    cycles = [c for c in chats.values() if any(t["kind"] == "diagnose" for t in c)]
    cyc_cost = [sum(t["cost_usd"] for t in c) for c in cycles]
    return {
        "turns": len(turns), "turns_with_llm": len(llm_turns),
        "avg_latency_s": round(sum(t["latency"] or 0 for t in turns) / max(1, len(turns)), 1),
        "avg_llm_calls": round(avg("llm_calls"), 2), "avg_prompt_tokens": round(avg("prompt_tokens")),
        "avg_completion_tokens": round(avg("completion_tokens")), "avg_cost_usd": round(avg("cost_usd"), 5),
        "cycles": len(cycles), "avg_cycle_cost_usd": round(sum(cyc_cost) / max(1, len(cyc_cost)), 5),
        "price_in_per_1m": settings.price_in, "price_out_per_1m": settings.price_out,
        "feedback_up": sum(t["detail"].get("rating") == "up" for t in fb),
        "feedback_down": sum(t["detail"].get("rating") == "down" for t in fb),
    }


def to_csv(limit: int = 5000) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    keys = ["id", "ts", "kind", "vehicle_id", "session_id", "engine", "question", "answer", "sources", "verification",
            "conflicts", "latency", "llm_calls", "prompt_tokens", "completion_tokens", "cost_usd", "model", "status"]
    w.writerow(keys)
    for r in _rows(limit=limit):
        src = " ".join(f"{s['doc']}:{s['page']}" for s in (r["sources"] or []) if isinstance(s, dict))
        ver = r["verification"] or {}
        ver_s = (f"ссылки {ver.get('refs_ok')}/{ver.get('refs_total')}, числа "
                 f"{(ver.get('numbers_checked') or 0) - len(ver.get('numbers_unverified') or [])}/{ver.get('numbers_checked')}"
                 if isinstance(ver, dict) and ver else "")
        w.writerow([r["id"], r["ts"], r["kind"], r["vehicle_id"], r["session_id"], r["engine"], r["question"],
                    r["answer"] or json.dumps(r["detail"], ensure_ascii=False), src, ver_s,
                    " ".join(r["conflicts"] or []) if isinstance(r["conflicts"], list) else "",
                    r["latency"], r["llm_calls"], r["prompt_tokens"], r["completion_tokens"], r["cost_usd"],
                    r["model"], r["status"]])
    return "﻿" + buf.getvalue()  # BOM — Excel откроет кириллицу
