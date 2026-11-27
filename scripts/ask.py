"""Один вопрос агенту из консоли (для отладки): .venv\\Scripts\\python scripts\\ask.py <vehicle_id> "вопрос" [--diag S-0001]"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUDIT_DB", str(Path(__file__).resolve().parents[1] / "var" / "audit_runs.db"))
os.environ.setdefault("AGENT_MEMORY", "0")  # прогон: независимые вопросы, память прошлых разговоров по машине не подмешиваем

from app import agent  # noqa: E402

vid, question = sys.argv[1], sys.argv[2]
diag = sys.argv[sys.argv.index("--diag") + 1] if "--diag" in sys.argv else None
chat = agent.get_chat(f"cli{int(time.time())}", vid, diag)
t0 = time.time()
turns = []
if diag:
    turns.append(agent.run_turn(chat, user_text=f"Получить результат диагностики ({diag})",
                                forced_tool=("get_diagnosis", {"session_id": diag})))
if question:
    turns.append(agent.run_turn(chat, user_text=question))
for gen in turns:
    for ev in gen:
        if ev["type"] == "step":
            print(f"  [{ev['tool']}] {ev.get('label', '')} " + " ".join(f"{p['doc']}:{p['page']}" for p in ev.get("pages", [])[:6]))
        elif ev["type"] == "verdict":
            a = ev["assessment"]
            print(f"  [verdict] {a['headline']} | приоритет {a['urgency']} | {a['fleet_category']}")
        elif ev["type"] == "message_done":
            print("\n" + ev["text"] + "\n")
            v = ev.get("verification")
            if v:
                print("  проверка:", {k: v[k] for k in ("refs_ok", "refs_total", "numbers_checked", "numbers_unverified")})
        elif ev["type"] == "error":
            print("  ERROR", ev["message"])
print(f"  {time.time() - t0:.1f} с")
