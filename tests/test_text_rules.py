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
