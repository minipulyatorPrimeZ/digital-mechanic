"""Сигнал администратору: в руководствах нет ответа на вопрос механика.

Встреча с заказчиком 27.11: на нестандартный вопрос агент не фантазирует, а честно говорит, что данных нет, даёт
путь решения (ближайший раздел руководства, дефектовка узла) и сразу подсвечивает проблему администратору системы —
автоматически, чтобы служба поддержки отреагировала и механик не остался с зависшим вопросом. Администратор потом
уточняет у производителя или авторов руководства и дополняет базу знаний.

Куда уходит сигнал:
- журнал (событие escalation) → очередь «Для администратора» на экране «Журнал»;
- ADMIN_WEBHOOK_URL — POST JSON {"text": …, …} (входящий вебхук корпоративного мессенджера или службы поддержки);
- ADMIN_TELEGRAM_BOT_TOKEN + ADMIN_TELEGRAM_CHAT_ID — сообщение в Telegram.
"""
from __future__ import annotations

import logging
import os
import re
import threading

from app import audit

log = logging.getLogger("escalation")

# первая фраза ответа по правилу «нет в руководстве» (app/prompts.py, правило 3)
_GAP = re.compile(r"в руководствах на [^.\n]{0,60}?\bэтого нет|этого нет в руководств|нет в руководствах|"
                  r"в руководствах[^.\n]{0,60}\bнет\b", re.I)
_SKIP = ("[", "Получить результат диагностики", "Создать заявку")


def is_kb_gap(question: str, answer: str) -> bool:
    """Ответ механику — «в руководствах этого нет»: вопрос, который база знаний не закрывает."""
    q = (question or "").strip()
    if len(q) < 8 or q.startswith(_SKIP):
        return False
    return bool(_GAP.search((answer or "")[:300]))


def _brief(text: str, n: int = 300) -> str:
    s = re.sub(r"\[\[[^\]]*\]\]|\*\*", "", text or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n] + ("…" if len(s) > n else "")


def _send(payload: dict) -> None:
    import httpx

    text = (f"📨 Цифровой механик: нет ответа в руководствах\nМашина {payload['vehicle_id']} ({payload['engine']}), "
            f"проверка {payload.get('session_id') or '—'}\nВопрос механика: {payload['question']}\n"
            f"Ответ агента: {payload['answer']}")
    url = os.getenv("ADMIN_WEBHOOK_URL", "").strip()
    if url:
        try:
            httpx.post(url, json={"text": text, **payload}, timeout=10)
        except Exception as e:  # уведомление не должно мешать механику
            log.warning("вебхук администратора недоступен: %s", e)
    token, chat = os.getenv("ADMIN_TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("ADMIN_TELEGRAM_CHAT_ID", "").strip()
    if token and chat:
        try:
            httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat, "text": text},
                       timeout=10)
        except Exception as e:
            log.warning("Telegram администратора недоступен: %s", e)


def escalate(vehicle_id: str, engine: str, session_id: str | None, question: str, answer: str, refs: list,
             chat_id: str | None = None) -> dict:
    payload = {"vehicle_id": vehicle_id, "engine": engine, "session_id": session_id, "question": question[:500],
               "answer": _brief(answer), "nearest": [f"{d}:{p}" for d, p in refs][:5]}
    audit.event("escalation", vehicle_id, session_id, payload, chat_id)
    if os.getenv("ADMIN_WEBHOOK_URL") or os.getenv("ADMIN_TELEGRAM_BOT_TOKEN"):
        threading.Thread(target=_send, args=(payload,), daemon=True).start()
    return payload
