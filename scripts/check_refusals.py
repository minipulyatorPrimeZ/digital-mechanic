"""Проверка ответов на вопросы вне базы знаний (разъяснение заказчика 27.11.2026).

Ожидается: прямо сказано, что в руководстве этого нет; нет «обратитесь к специалисту / производителю»; есть конкретное
действие (ближайший раздел руководства со ссылкой или дефектовка узла); в абзаце «Не из руководства» нет чисел.

Запуск: .venv\\Scripts\\python scripts\\check_refusals.py  (нужна LLM; журнал — var/audit_runs.db)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AUDIT_DB", str(ROOT / "var" / "audit_runs.db"))
os.environ.setdefault("AGENT_MEMORY", "0")  # прогон: независимые вопросы, память прошлых разговоров по машине не подмешиваем

from app import agent  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.verify import parse_refs  # noqa: E402

SAYS_ABSENT = re.compile(r"(этого нет|нет в руководств|не описан|не привод|не содерж|в руководствах[^.]{0,60}\bнет\b|"
                         r"руководств[^.]{0,40}\bнет\b)", re.I)
# отсылка к производителю двигателя допустима (встреча 27.11): «единственное, что допустимо, — контакт производителя»
TO_SPECIALIST = re.compile(r"(обратит\w* к|уточнит\w* у|проконсультир\w*)[^.]{0,40}(специалист|дилер|сервис)", re.I)
ACTION = re.compile(r"дефектовк|осмотр|проверьте|осмотрите|раздел|ближе всего|см\. стр|\[\[|выберите", re.I)
GENERAL = re.compile(r"(?:не из руководства|общие (?:знания|сведения))[^\n]*(?:\n(?!\n)[^\n]*)*", re.I)
DESIGNATION = re.compile(r"\[\[[^\]]*\]\]|\b(?:ЯМЗ|ЗМЗ)[\s-]*\d[\w.\-]*", re.I)


def main() -> None:
    qs = [q for q in json.loads((ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
          if q.get("kind") == "refusal"]
    vehicles = {}
    for v in load_fleet().values():
        vehicles.setdefault(v.engine_model, v.vehicle_id)
    ok = 0
    out = ["# Вопросы вне базы знаний: ответы агента\n"]
    for i, q in enumerate(qs):
        chat = agent.get_chat(f"refusal{i}-{int(time.time())}", vehicles[q["engine"]])
        t0 = time.time()
        text = ""
        for ev in agent.run_turn(chat, user_text=q["q"]):
            if ev["type"] == "message_done":
                text = ev["text"]
        general = " ".join(GENERAL.findall(text))
        checks = {
            "сказано, что в руководстве нет": bool(SAYS_ABSENT.search(text)),
            "без «к специалисту»": not TO_SPECIALIST.search(text),
            "конкретное действие": bool(ACTION.search(text)),
            "общие знания без чисел": not re.search(r"\d", DESIGNATION.sub("", general)),
        }
        good = all(checks.values())
        ok += good
        print(f"[{i + 1}/{len(qs)}] {'OK ' if good else 'НЕТ'} {time.time() - t0:4.0f} с  {q['engine']}: {q['q']}",
              {k: v for k, v in checks.items() if not v} or "", flush=True)
        out.append(f"## {q['engine']} — {q['q']}\n\n{'✅' if good else '❌'} "
                   + ", ".join(f"{k}: {'да' if v else 'НЕТ'}" for k, v in checks.items())
                   + f"; ссылок: {len(set(parse_refs(text)))}\n\n{text}\n")
    out.insert(1, f"Итог: {ok}/{len(qs)}\n")
    (ROOT / "reports" / "refusals.md").write_text("\n".join(out), encoding="utf-8")
    print(f"Итог: {ok}/{len(qs)} → reports/refusals.md")
    os._exit(0)


if __name__ == "__main__":
    main()
