"""Проверка ответов на вопросы вне базы знаний (разъяснения заказчика 27.11.2026: чат трека и встреча).

Ожидается: прямо сказано, что в руководстве этого нет (или что это другой двигатель — выбрать его машину); нет
«обратитесь к специалисту» (отсылка к производителю допустима); есть конкретное действие (ближайший раздел
руководства со ссылкой, дефектовка узла, выбор машины); в абзаце «Не из руководства» нет чисел.

Запуск: .venv\\Scripts\\python scripts\\check_refusals.py            (нужна LLM; журнал — var/audit_runs.db)
        .venv\\Scripts\\python scripts\\check_refusals.py --rescore  (пересчёт по сохранённым ответам, без LLM)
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

REPORT = ROOT / "reports" / "refusals.md"
SAYS_ABSENT = re.compile(r"(этого нет|нет в руководств|не описан|не привод|не содерж|в руководствах[^.]{0,60}\bнет\b|"
                         r"руководств[^.]{0,40}\bнет\b|не наш двигатель|другой двигатель|выберите в списке машину)", re.I)
# отсылка к производителю двигателя допустима (встреча 27.11): «единственное, что допустимо, — контакт производителя»
TO_SPECIALIST = re.compile(r"(обратит\w* к|уточнит\w* у|проконсультир\w*)[^.]{0,40}(специалист|дилер|сервис)", re.I)
ACTION = re.compile(r"дефектовк|осмотр|проверьте|осмотрите|раздел|ближе всего|см\. стр|\[\[|выберите", re.I)
GENERAL = re.compile(r"(?:не из руководства|общие (?:знания|сведения))[^\n]*(?:\n(?!\n)[^\n]*)*", re.I)
DESIGNATION = re.compile(r"\[\[[^\]]*\]\]|\b(?:ЯМЗ|ЗМЗ)[\s-]*\d[\w.\-]*", re.I)
OFFLINE = "⚠️ Модель сейчас недоступна"


def score(text: str) -> dict:
    general = " ".join(GENERAL.findall(text))
    return {
        "сказано, что в руководстве нет": bool(SAYS_ABSENT.search(text)),
        "без «к специалисту»": not TO_SPECIALIST.search(text),
        "конкретное действие": bool(ACTION.search(text)),
        "общие знания без чисел": not re.search(r"\d", DESIGNATION.sub("", general)),
    }


def ask_agent(qs: list[dict]) -> list[tuple[str, str]]:
    from app import agent
    from app.fleet import load_fleet

    vehicles = {}
    for v in load_fleet().values():
        vehicles.setdefault(v.engine_model, v.vehicle_id)
    out = []
    for i, q in enumerate(qs):
        chat = agent.get_chat(f"refusal{i}-{int(time.time())}", vehicles[q["engine"]])
        t0, text = time.time(), ""
        for ev in agent.run_turn(chat, user_text=q["q"]):
            if ev["type"] == "message_done":
                text = ev["text"]
        print(f"[{i + 1}/{len(qs)}] {time.time() - t0:4.0f} с  {q['engine']}: {q['q']}", flush=True)
        out.append((f"{q['engine']} — {q['q']}", text))
    return out


def saved_answers() -> list[tuple[str, str]]:
    """Ответы из прошлого отчёта: «## заголовок», строка оценки, пустая строка, текст ответа."""
    out = []
    for part in REPORT.read_text(encoding="utf-8").split("\n## ")[1:]:
        head, _, rest = part.partition("\n\n")
        _, _, text = rest.partition("\n\n")
        out.append((head.strip(), text.strip()))
    return out


def main() -> None:
    from app.verify import parse_refs

    if "--rescore" in sys.argv:
        answers = saved_answers()
    else:
        qs = [q for q in json.loads((ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
              if q.get("kind") == "refusal"]
        answers = ask_agent(qs)
    ok, down, lines = 0, 0, []
    for head, text in answers:
        if text.startswith(OFFLINE):  # провайдер LLM не ответил — оценивать нечего
            down += 1
            lines.append(f"## {head}\n\n⏳ не оценено: провайдер LLM не ответил, сработал ответ без модели "
                         f"(выдержки со страниц)\n\n{text}\n")
            continue
        checks = score(text)
        good = all(checks.values())
        ok += good
        print(f"{'OK ' if good else 'НЕТ'}  {head}", {k: v for k, v in checks.items() if not v} or "", flush=True)
        lines.append(f"## {head}\n\n{'✅' if good else '❌'} "
                     + ", ".join(f"{k}: {'да' if v else 'НЕТ'}" for k, v in checks.items())
                     + f"; ссылок: {len(set(parse_refs(text)))}\n\n{text}\n")
    total = f"Итог: {ok}/{len(answers) - down}" + (f" (ещё {down} — провайдер LLM не ответил, не оценено)" if down else "")
    REPORT.write_text("\n".join(["# Вопросы вне базы знаний: ответы агента\n", total + "\n"] + lines), encoding="utf-8")
    print(total + " → reports/refusals.md")
    os._exit(0)


if __name__ == "__main__":
    main()
