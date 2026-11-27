"""Прогон агента (с LLM) по проверкам с отклонением: кнопка «Получить результат» → объяснение.

Считает по каждому ответу: ссылки (на чужой двигатель, не из найденных страниц), числа, не найденные на страницах,
время ответа. Отчёт: reports/agent_fleet.md. Запуск: .venv\\Scripts\\python scripts\\check_agent_fleet.py [--limit N]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUDIT_DB", str(Path(__file__).resolve().parents[1] / "var" / "audit_runs.db"))
os.environ.setdefault("AGENT_MEMORY", "0")  # прогон: независимые вопросы, память прошлых разговоров по машине не подмешиваем

from app import agent  # noqa: E402
from app.config import ROOT  # noqa: E402
from app.fleet import load_fleet  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    jobs = [(v, s) for v in load_fleet().values() for s in v.sessions if s["status"] == "anomaly"]
    if args.limit:
        jobs = jobs[: args.limit]
    answers = []
    rows, agg = [], {"answers": 0, "refs": 0, "refs_bad": 0, "foreign": 0, "nums": 0, "nums_bad": 0, "lat": 0.0,
                     "errors": 0}
    for i, (v, s) in enumerate(jobs, 1):
        chat = agent.get_chat(f"fleet{i}-{int(time.time())}", v.vehicle_id, s["session_id"])
        t0 = time.time()
        final, verdict = None, None
        try:
            for ev in agent.run_turn(chat, user_text=f"Получить результат диагностики ({s['session_id']})",
                                     forced_tool=("get_diagnosis", {"session_id": s["session_id"]})):
                if ev["type"] == "verdict":
                    verdict = ev["assessment"]
                elif ev["type"] == "message_done":
                    final = ev
        except Exception as e:
            agg["errors"] += 1
            rows.append(f"| {v.vehicle_id} | {s['session_id']} | ОШИБКА {e} |")
            continue
        dt = time.time() - t0
        answers.append(f"### {v.vehicle_id} {v.engine_model} {s['session_id']} {s['anomaly_type']}\n\n"
                       f"{(final or {}).get('text', '')}\n")
        ver = (final or {}).get("verification") or {}
        refs = ver.get("refs", [])
        bad = [r for r in refs if r["status"] != "ok"]
        foreign = [r for r in refs if r["status"] == "foreign_engine"]
        agg["answers"] += 1
        agg["refs"] += len(refs)
        agg["refs_bad"] += len(bad)
        agg["foreign"] += len(foreign)
        agg["nums"] += ver.get("numbers_checked", 0)
        agg["nums_bad"] += len(ver.get("numbers_unverified", []))
        agg["lat"] += dt
        rows.append(f"| {v.vehicle_id} | {v.engine_model} | {s['session_id']} | {s['anomaly_type']} | "
                    f"{(verdict or {}).get('applicability', {}).get('status', '')} | {len(refs) - len(bad)}/{len(refs)} | "
                    f"{', '.join(ver.get('numbers_unverified', [])) or '—'} | {dt:.0f} с |")
        print(f"[{i}/{len(jobs)}] {v.vehicle_id} {s['session_id']} refs {len(refs) - len(bad)}/{len(refs)} "
              f"nums_bad {ver.get('numbers_unverified', [])} {dt:.0f}s", flush=True)
    n = max(1, agg["answers"])
    summary = {"answers": agg["answers"], "refs_ok": f"{agg['refs'] - agg['refs_bad']}/{agg['refs']}",
               "foreign_engine_refs": agg["foreign"], "numbers_ok": f"{agg['nums'] - agg['nums_bad']}/{agg['nums']}",
               "avg_latency_s": round(agg["lat"] / n, 1), "errors": agg["errors"]}
    out = ["# Агент по всем проверкам с отклонением", "", f"`{json.dumps(summary, ensure_ascii=False)}`", "",
           "| ТС | Двигатель | Проверка | Код | Применимость | Ссылки ок | Числа не найдены | Время |",
           "|---|---|---|---|---|---|---|---|", *rows]
    (ROOT / "reports" / "agent_fleet.md").write_text("\n".join(out), encoding="utf-8")
    (ROOT / "reports" / "agent_fleet_answers.md").write_text(
        "# Ответы агента по проверкам с отклонением\n\n" + "\n".join(answers), encoding="utf-8")
    sp = ROOT / "reports" / "summary.json"
    s_all = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    s_all["agent_fleet"] = summary
    sp.write_text(json.dumps(s_all, ensure_ascii=False, indent=1), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
