"""Инструменты агента без LLM и без сети: черновик заявки, ссылки из карточек, детерминированные ответы."""
import os

os.environ.setdefault("RETRIEVAL_MODE", "bm25")

from app import agent  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.rules import assess  # noqa: E402


def _chat(vid: str, sid: str):
    chat = agent.ChatSession(chat_id=f"t-{vid}-{sid}", vehicle=load_fleet()[vid], session_id=sid)
    v = chat.vehicle
    chat.assessments[sid] = assess(v.session(sid), v)
    return chat


def test_refs_in_text_only_own_engine():
    text = "см. yamz536_re:48 и zmz409_rk:230, а также «536.3902150 РЭ», стр. 49"
    refs = agent.refs_in_text(text, "ЯМЗ-536")
    assert ("yamz536_re", 48) in refs and ("yamz536_re", 49) in refs
    assert all(d.startswith("yamz536") for d, _ in refs)


def test_create_ticket_rejects_foreign_and_accepts_own(monkeypatch):
    # отдельная база заявок для теста (в ТОиР ничего не уходит)
    import sqlite3
    from pathlib import Path

    db = Path(__file__).resolve().parents[1] / ".tmp" / "test_tickets.db"
    db.parent.mkdir(exist_ok=True)
    db.unlink(missing_ok=True)
    real_db = agent.tickets._db

    def temp_db():
        con = sqlite3.connect(db, check_same_thread=False)
        con.execute(real_db().execute("SELECT sql FROM sqlite_master WHERE name='tickets'").fetchone()[0]
                    .replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        return con

    monkeypatch.setattr(agent.tickets, "_db", temp_db)
    chat = _chat("B418HK98", "S-0009")
    text, events = agent.tool_create_ticket(chat, "Износ привода клапанов", ["Проверить зазоры"], [],
                                            [{"doc": "zmz409_rk", "page": 230}])
    assert "не прошёл проверку" in text and not any(e["type"] == "ticket_draft" for e in events)
    # страница, которую агент не находил и не открывал в диалоге, доказательством для заявки не считается
    text, events = agent.tool_create_ticket(chat, "Износ привода клапанов",
                                            ["Проверить тепловые зазоры [[yamz236_re:33]]"], [], [])
    assert "не найдена и не открыта" in text and not any(e["type"] == "ticket_draft" for e in events)
    agent._mark_seen(chat, "yamz236_re", 33)
    agent._mark_seen(chat, "yamz236_re", 34)
    text, events = agent.tool_create_ticket(chat, "Износ привода клапанов",
                                            ["Проверить тепловые зазоры [[yamz236_re:33]]"],
                                            ["Прокладка крышки головки [[yamz236_re:34]]"], [])
    draft = next(e["draft"] for e in events if e["type"] == "ticket_draft")
    p = draft["payload"]
    assert p["urgency"] == "high"  # приоритет ставит код, а не модель
    assert p["operations"] == ["Проверить тепловые зазоры"] and p["spare_parts"] == ["Прокладка крышки головки"]
    assert {r["pdf_page"] for r in p["references"]} == {33, 34}
    assert all(r["manual"] == "236-3902150-Б РЭ" for r in p["references"])


def test_ticket_blocked_for_absent_and_failed():
    chat = _chat("K354KC98", "S-0087")  # зажигание у дизеля
    text, events = agent.tool_create_ticket(chat, "x", ["y"], [], [{"doc": "yamz536_re", "page": 48}])
    assert "нет процедуры" in text or "не оформляется" in text or "нельзя" in text
    chat2 = _chat("P456AT178", "S-0003")
    text2, _ = agent.tool_create_ticket(chat2, "x", ["y"], [], [{"doc": "yamz236_rk", "page": 286}])
    assert "повторите запись" in text2.lower() or "не оформляется" in text2


def test_deterministic_replies():
    a = _chat("P456AT178", "S-0003").current_assessment()
    t = agent._deterministic_reply(a)
    assert "заключение о двигателе по ней не формируется" in t and "Заявку" in t
    n = _chat("M333YK47", "S-0006").current_assessment()
    t2 = agent._deterministic_reply(n)
    assert "Отклонений не выявлено" in t2 and "F08" in t2


def test_ticket_only_after_inspection_for_low_confidence(monkeypatch):
    import sqlite3
    from pathlib import Path

    db = Path(__file__).resolve().parents[1] / ".tmp" / "test_inspections.db"
    db.parent.mkdir(exist_ok=True)
    db.unlink(missing_ok=True)
    real_db = agent.tickets._db

    def temp_db():
        con = sqlite3.connect(db, check_same_thread=False)
        con.execute(real_db().execute("SELECT sql FROM sqlite_master WHERE name='tickets'").fetchone()[0]
                    .replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        return con

    monkeypatch.setattr(agent.tickets, "_db", temp_db)
    chat = _chat("O263CH47", "S-0028")  # помехи, уверенность 0.58
    chat.raw_results["S-0028"] = chat.vehicle.session("S-0028")
    assert chat.current_assessment().needs_inspection
    text, events = agent.tool_create_ticket(chat, "Неисправность генератора", ["Проверить генератор [[yamz236_re:40]]"],
                                            [], [])
    assert "осмотр" in text and not any(e["type"] == "ticket_draft" for e in events)
    agent._mark_seen(chat, "yamz236_re", 40)
    text, events = agent.tool_record_inspection(chat, "confirmed", "ремень проскальзывает")
    assert any(e["type"] == "inspection" for e in events)
    assert not chat.current_assessment().needs_inspection
    text, events = agent.tool_create_ticket(chat, "Неисправность генератора", ["Проверить генератор [[yamz236_re:40]]"],
                                            [], [])
    draft = next(e["draft"] for e in events if e["type"] == "ticket_draft")
    assert draft["inspection"]["result"] == "confirmed"


def test_part_numbers_only_from_manual_pages():
    parts = ["Масляный насос 236-1307010-А3", "Прокладка 236-9999999-Б (выдуманный номер)"]
    out, check = agent.check_part_numbers(parts, {("yamz236_re", 164)})
    assert out[0] == "Масляный насос 236-1307010-А3"
    assert "236-9999999" not in out[1] and out[1].startswith("Прокладка")
    assert check == {"found": 1, "removed": ["236-9999999-Б"]}


def test_ticket_button_builds_draft_from_card(monkeypatch):
    import sqlite3
    from pathlib import Path

    db = Path(__file__).resolve().parents[1] / ".tmp" / "test_card_ticket.db"
    db.parent.mkdir(exist_ok=True)
    db.unlink(missing_ok=True)
    real_db = agent.tickets._db

    def temp_db():
        con = sqlite3.connect(db, check_same_thread=False)
        con.execute(real_db().execute("SELECT sql FROM sqlite_master WHERE name='tickets'").fetchone()[0]
                    .replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        return con

    monkeypatch.setattr(agent.tickets, "_db", temp_db)
    chat = _chat("B418HK98", "S-0009")
    args = agent.ticket_args_from_card(chat, "зазор 0,5 мм на 3-м цилиндре")
    assert args and args["operations"] and args["references"] and "зазор 0,5" in args["conclusion"]
    text, events = agent.tool_create_ticket(chat, **args)
    draft = next(e["draft"] for e in events if e["type"] == "ticket_draft")
    assert draft["payload"]["urgency"] == "high" and all("[[" not in o for o in draft["payload"]["operations"])
    assert agent.ticket_args_from_card(_chat("K354KC98", "S-0087")) is None  # узла нет — заявки по кнопке нет


def test_defect_photo_in_ticket_and_safe_file_names():
    import pytest
    from fastapi import HTTPException

    from app import main

    chat = _chat("B418HK98", "S-0009")
    chat.photos.append({"url": "/api/photo/B418HK98/x.jpg", "summary": "Течь масла по крышке клапанов.", "session_id": "S-0009"})
    chat.photos.append({"url": "/api/photo/B418HK98/y.jpg", "summary": "Чужая проверка", "session_id": "S-0010"})
    concl = agent.ticket_args_from_card(chat)["conclusion"]
    assert "Фото дефекта: 1 (журнал машины) — Течь масла по крышке клапанов" in concl and "Чужая" not in concl
    for vid, name in (("B418HK98", "..%2F..%2Fapp"), ("B418HK98", "a.b"), ("НЕТ-ТАКОЙ", "20261127-000000-abcdef")):
        with pytest.raises(HTTPException):
            main.photo_file(vid, name)


def test_llm_down_answers_from_manual_pages(monkeypatch):
    # модель недоступна: агент не молчит — дословные выдержки со страниц руководства этого двигателя со ссылками
    def broken(*a, **k):
        raise RuntimeError("LLM недоступна: timeout")
        yield  # noqa — генератор

    monkeypatch.setattr(agent.llm, "stream", broken)
    monkeypatch.setattr(agent.audit, "log", lambda rec: None)
    chat = _chat("B418HK98", "S-0009")
    events = list(agent.run_turn(chat, user_text="Какой момент затяжки болтов крышек коренных подшипников?"))
    done = next(e for e in events if e["type"] == "message_done")
    assert "Модель сейчас недоступна" in done["text"] and "[[yamz236_" in done["text"]
    assert done["verification"]["refs_ok"] == done["verification"]["refs_total"] > 0
    assert any(e["type"] == "llm_failed" for e in events)


def test_general_knowledge_has_no_numbers_or_steps():
    # общие знания — с пометкой «не из руководства», без чисел и порядка работ (разъяснение заказчика 27.11)
    text = ("В руководствах на ЯМЗ-236М2 этого нет. Ближе всего — раздел о выпуске [[yamz236_re:52]].\n\n"
            "**Не из руководства (общие знания):** на ЯМЗ-236М2 сажевого фильтра нет. Обычно его меняют каждые "
            "150 тыс. км. Проверьте противодавление выпуска.\n\n"
            "**Не из руководства:**\n1. Снимите трубу.\n2. Затяните хомут моментом 25 Н·м.")
    out, removed = agent._guard_general_knowledge(text)
    assert removed == 3
    assert "150" not in out and "25 Н·м" not in out and "Снимите трубу" not in out
    assert "ЯМЗ-236М2 сажевого фильтра нет" in out and "[[yamz236_re:52]]" in out
    assert agent._guard_general_knowledge("Момент 240-260 Н·м [[yamz236_re:23]].") == (
        "Момент 240-260 Н·м [[yamz236_re:23]].", 0)


def test_mechanic_overrides_suggested_priority(monkeypatch):
    # приоритет предлагает система, окончательный выбор — за механиком; предложение системы сохраняется
    import sqlite3
    from pathlib import Path

    db = Path(__file__).resolve().parents[1] / ".tmp" / "test_urgency.db"
    db.parent.mkdir(exist_ok=True)
    db.unlink(missing_ok=True)
    real_db = agent.tickets._db

    def temp_db():
        con = sqlite3.connect(db, check_same_thread=False)
        con.execute(real_db().execute("SELECT sql FROM sqlite_master WHERE name='tickets'").fetchone()[0]
                    .replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        return con

    monkeypatch.setattr(agent.tickets, "_db", temp_db)
    sent = []
    monkeypatch.setattr(agent.tickets.clients, "create_ticket", lambda p: sent.append(p) or {"ticket_id": "TKT-T1"})
    chat = _chat("B418HK98", "S-0009")
    text, events = agent.tool_create_ticket(chat, **agent.ticket_args_from_card(chat))
    draft = next(e["draft"] for e in events if e["type"] == "ticket_draft")
    assert draft["payload"]["urgency"] == "high"
    d = agent.tickets.submit(draft["draft_id"], urgency="medium")
    assert sent[0]["urgency"] == "medium" and d["urgency_system"] == "high" and d["urgency_by_mechanic"]


def test_vehicle_journal_continues_long_repair(monkeypatch, tmp_path):
    # встреча 27.11: ремонт идёт несколько дней, продолжает другой механик — агент помнит прошлые разговоры по машине
    from app import audit, journal

    monkeypatch.setenv("AUDIT_DB", str(tmp_path / "audit.db"))
    audit.log({"kind": "diagnose", "vehicle_id": "B418HK98", "session_id": "S-0009", "chat_id": "c1",
               "question": "Получить результат диагностики (проверка S-0009)", "answer": "**Наблюдения**\nСтук клапанов.",
               "status": "ok"})
    audit.log({"kind": "question", "vehicle_id": "B418HK98", "session_id": "S-0009", "chat_id": "c1",
               "question": "Какой зазор выставлять?", "answer": "Зазор 0,25–0,30 мм [[yamz236_re:31]].", "status": "ok"})
    audit.event("ticket_sent", "B418HK98", "S-0009", {"ticket_id": "TKT-0007", "payload": {"urgency": "high"}}, "c1")
    s = journal.summary("B418HK98")
    assert [e["kind"] for e in s["entries"]] == ["diagnose", "question", "ticket_sent"]
    assert "TKT-0007" in s["stopped_at"] and "[[" not in s["entries"][1]["answer"]
    note = journal.memory_note("B418HK98", chat_id="c2")
    assert "Какой зазор выставлять?" in note and "TKT-0007" in note
    assert journal.memory_note("B418HK98", chat_id="c1") is None  # свой же разговор в память не подмешивается
    chat = agent.get_chat("c2", "B418HK98")
    assert any(m["role"] == "system" and "Журнал работы" in m["content"] for m in chat.messages[1:])
