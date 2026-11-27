"""Большинство тестов работает на материалах задачи: заглушках организаторов (карточки машин, результаты проверок) и
текстах руководств. В открытом репозитории их нет (просьба организаторов) — их загружает
scripts/fetch_materials.py. Без материалов такие тесты пропускаются, тесты правил текста работают всегда."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEEDED = ("mocks/neurodvs/data/vehicles.json", "kb/pages", "kb/index", "materials")
MISSING = [p for p in NEEDED if not (ROOT / p).exists()]

collect_ignore = []
if MISSING:
    collect_ignore = ["test_agent_tools.py", "test_conflicts.py", "test_rules.py", "test_verify_tickets.py"]


def pytest_report_header(config):
    if MISSING:
        return ("нет материалов задачи (" + ", ".join(MISSING) + ") — тесты на них пропущены; загрузка: "
                "scripts/fetch_materials.py")
    return None
