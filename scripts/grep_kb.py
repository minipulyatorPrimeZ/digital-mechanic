"""Поиск по текстам страниц базы знаний регулярным выражением (для подготовки контрольных вопросов).

Запуск: .venv\\Scripts\\python scripts\\grep_kb.py "регулярка" [id_документа ...]
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.kb.store import load_pages  # noqa: E402

pat = re.compile(sys.argv[1], re.I)
docs = set(sys.argv[2:])
for (doc, page), p in sorted(load_pages().items()):
    if docs and doc not in docs:
        continue
    for line in p.text.split("\n"):
        if pat.search(line):
            print(f"{doc}:{page} | {line.strip()[:160]}")
