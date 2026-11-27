"""Правила текста ответа, которым не нужны материалы задачи: работают и в чистой копии репозитория."""
import os

os.environ.setdefault("RETRIEVAL_MODE", "bm25")

from app import agent  # noqa: E402
from app.kb.textutil import join_thousands  # noqa: E402


def test_general_knowledge_block_without_numbers_and_steps():
    # разъяснение заказчика 27.11: общие знания — с пометкой «не из руководства», без чисел и порядка работ
    text = ("В руководствах на ЯМЗ-236М2 этого нет.\n\n**Не из руководства (общие знания):** на ЯМЗ-236М2 его нет. "
            "Ресурс — 150 тыс. км. Осмотрите выпускной тракт.\n\n**Не из руководства:**\n1. Снимите трубу.")
    out, removed = agent._guard_general_knowledge(text)
    assert removed == 2 and "150" not in out and "Снимите" not in out and "Осмотрите выпускной тракт" in out


def test_thousands_joined():
    assert join_thousands("пробег 200 000 км") == "пробег 200000 км"


def test_kb_gap_goes_to_admin(monkeypatch, tmp_path):
    # встреча 27.11: нет ответа в руководствах — честно сказать и подсветить проблему администратору
    from app import audit, escalation

    monkeypatch.setenv("AUDIT_DB", str(tmp_path / "a.db"))
    assert escalation.is_kb_gap("Как заменить сажевый фильтр?",
                                "В руководствах на ЯМЗ-236М2 этого нет: сажевого фильтра на этом двигателе нет.")
    assert not escalation.is_kb_gap("Получить результат диагностики (проверка S-0009)", "В руководствах на ЯМЗ этого нет")
    assert not escalation.is_kb_gap("Какой зазор клапанов?", "Зазор 0,25–0,30 мм [[yamz236_re:31]].")
    escalation.escalate("B418HK98", "ЯМЗ-236М2", "S-0009", "Как заменить сажевый фильтр?",
                        "В руководствах на ЯМЗ-236М2 этого нет [[yamz236_re:52]]", [("yamz236_re", 52)], "c1")
    r = audit.recent(5)[0]
    assert r["kind"] == "escalation" and r["detail"]["nearest"] == ["yamz236_re:52"] and "[[" not in r["detail"]["answer"]
