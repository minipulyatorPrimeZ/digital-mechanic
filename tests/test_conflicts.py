"""Противоречия в руководствах: реестр с проверкой цитат и гарантия, что механик увидит обе формулировки."""
import os

os.environ.setdefault("RETRIEVAL_MODE", "bm25")

from app import agent  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb import conflicts as cf  # noqa: E402
from app.verify import verify_answer  # noqa: E402

VID = next(v.vehicle_id for v in load_fleet().values() if v.engine_model == "ЯМЗ-236М2")


def test_registry_quotes_are_on_pages():
    c = next(c for c in cf.load_conflicts() if c.id == "C001")
    assert {"yamz236_re", "yamz236_rk"} <= c.docs()
    assert all(cf.quote_on_page(s.doc, s.page, s.quote) for s in c.statements)


def test_fake_quote_invalidates_entry():
    raw = [{"id": "X", "engines": ["ЯМЗ-236М2"], "topic": "t", "statements": [
        {"doc": "yamz236_re", "page": 31, "quote": "Тепловые зазоры регулировать на горячем двигателе."},
        {"doc": "yamz236_rk", "page": 269, "quote": "не ранее, чем через 15 мин после остановки двигателя"}]}]
    assert cf._load(raw) == []


def test_conflict_found_by_question_and_page_only_for_own_engine():
    assert [c.id for c in cf.conflicts_for("ЯМЗ-236М2", text="Когда регулировать зазоры клапанов?")] == ["C001"]
    assert [c.id for c in cf.conflicts_for("ЯМЗ-236М2", pages=[("yamz236_rk", 276)])] == ["C001"]
    assert cf.conflicts_for("ЯМЗ-536", text="Когда регулировать зазоры клапанов?") == []
    assert cf.conflicts_for("ЯМЗ-236М2", text="Какой зазор в замке поршневых колец?") == []


def _chat_with_question(q):
    chat = agent.ChatSession(chat_id="t-conf", vehicle=load_fleet()[VID])
    chat.turn_question = q
    agent._surface_conflicts(chat, (), q)
    return chat


def test_code_adds_conflict_when_model_skipped_it():
    chat = _chat_with_question("Когда регулировать тепловые зазоры клапанов?")
    text, shown = agent._ensure_conflicts(chat, "Регулируйте на холодном двигателе [[yamz236_re:31]].")
    assert [c.id for c in shown] == ["C001"]
    assert "Противоречие в руководствах" in text and "[[yamz236_rk:269]]" in text


def test_no_duplicate_when_model_showed_both_sides():
    chat = _chat_with_question("Когда регулировать тепловые зазоры клапанов?")
    answer = ("⚠ Противоречие в руководствах: РЭ — менее чем через 15 минут [[yamz236_re:31]], "
              "РК — не ранее чем через 15 минут [[yamz236_rk:269]].")
    text, shown = agent._ensure_conflicts(chat, answer)
    assert text == answer and len(shown) == 1


def test_page_numbers_after_abbreviation_not_checked_as_norms():
    seen = {("yamz236_re", 31)}
    rep = verify_answer("«236-3902150-Б РЭ», стр. 31: зазор 0,25-0,30 мм [[yamz236_re:31]].", "ЯМЗ-236М2", seen)
    assert rep["numbers_unverified"] == []


def test_thousands_and_page_lists_not_false_alarms():
    seen = {("yamz536_re", 163), ("yamz236_re", 28), ("yamz236_re", 138)}
    rep = verify_answer("Страницы 28 и 138 РЭ расходятся [[yamz236_re:28]] [[yamz236_re:138]].", "ЯМЗ-236М2", seen)
    assert rep["numbers_unverified"] == []
    from app.kb.textutil import numbers_in

    assert "200000" in numbers_in("ремни — 200 000 км") and "200" in numbers_in("ремни — 200 000 км")


def test_rule_from_the_manual_itself_and_no_specialist():
    # разъяснение заказчика 27.11: правило выводится из руководства (единицы, ссылки разделов); механик сам специалист
    cs = {c.id: c for c in cf.load_conflicts()}
    c16, c17 = cs["C016"], cs["C017"]
    assert {(s.doc, s.page) for s in c16.statements} == {("yamz236_rk", 41), ("yamz236_rk", 248), ("yamz236_rk", 286)}
    note = c16.code_note()
    assert "По самому руководству" in note and "421–461 Н·м" in note and "три приёма" in note
    assert c17.status == "confirmed" and "400–700" in c17.safe_rule
    assert [c.id for c in cf.conflicts_for("ЯМЗ-236М2", text="В сколько приёмов затягивать болты коренных подшипников?")] == ["C016"]
    for c in cs.values():
        assert c.by_manual, c.id
        assert "специалист" not in c.code_note() and "уточните у производителя" in c.code_note()
        assert "производителя двигателя" in c.note_for_model()
