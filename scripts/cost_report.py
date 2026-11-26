"""Расчёт стоимости работы агента по измеренным токенам (методика — docs/economics.md).

1. Прогон N полных циклов механика через агента: «Получить результат» → объяснение → 2 вопроса → черновик заявки
   (в ТОиР ничего не отправляется). Токены и время каждого хода пишутся в журнал var/audit_runs.db.
2. Время поиска по руководствам на текущем устройстве (GPU или CPU).
3. Отчёт reports/cost.md и раздел cost в reports/summary.json.

Запуск: .venv\\Scripts\\python scripts\\cost_report.py [--cycles 10] [--no-run]
Цена за 1 млн токенов — LLM_PRICE_IN_PER_1M / LLM_PRICE_OUT_PER_1M (.env), курс — USD_RUB.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUDIT_DB", str(Path(__file__).resolve().parents[1] / "var" / "audit_runs.db"))

from app import agent, audit  # noqa: E402
from app.config import ROOT, settings  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb.search import get_retriever  # noqa: E402

QUESTIONS = ["Как проверить по шагам?", "Можно ли своим ходом перегнать машину на базу?"]


def run_cycles(n: int) -> list[str]:
    jobs = [(v, s) for v in load_fleet().values() for s in v.sessions
            if s["status"] == "anomaly" and s["signal_quality"] == "good"]
    step = max(1, len(jobs) // n)
    chat_ids = []
    for i, (v, s) in enumerate(jobs[::step][:n], 1):
        cid = f"cost{i}-{int(time.time())}"
        chat = agent.get_chat(cid, v.vehicle_id, s["session_id"])
        turns = [dict(user_text=f"Получить результат диагностики (проверка {s['session_id']})",
                      forced_tool=("get_diagnosis", {"session_id": s["session_id"]}))]
        turns += [dict(user_text=q) for q in QUESTIONS] + [dict(user_text="Создать заявку на дефектовку")]
        for t in turns:
            for _ in agent.run_turn(chat, **t):
                pass
        chat_ids.append(cid)
        print(f"[{i}/{n}] {v.vehicle_id} {s['session_id']} {s['anomaly_type']}", flush=True)
    return chat_ids


def search_latency(k: int = 8) -> dict:
    r = get_retriever()
    r.search("момент затяжки болтов крышек коренных подшипников", "ЯМЗ-536")  # прогрев
    qs = ["тепловой зазор клапанов", "давление масла на холостом ходу", "натяжение ремня генератора",
          "порядок затяжки болтов головки цилиндров", "проверка форсунок"]
    times = []
    for q in qs:
        t0 = time.time()
        r.search(q, "ЯМЗ-236М2", k=k)
        times.append(time.time() - t0)
    dev = r._device() if r.mode == "hybrid" else "cpu (BM25)"
    return {"device": dev, "mode": r.mode, "avg_s": round(statistics.mean(times), 2), "max_s": round(max(times), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=10)
    ap.add_argument("--no-run", action="store_true", help="только посчитать по уже накопленному журналу")
    args = ap.parse_args()
    if not args.no_run:
        run_cycles(args.cycles)
    rows = [r for r in audit.recent(100000) if (r["chat_id"] or "").startswith("cost")]
    by_kind: dict[str, list] = {}
    cycles: dict[str, list] = {}
    for r in rows:
        by_kind.setdefault(r["kind"] if r["kind"] != "question" or "заявк" not in (r["question"] or "").lower()
                           else "ticket", []).append(r)
        cycles.setdefault(r["chat_id"], []).append(r)
    rate = float(os.getenv("USD_RUB", "100"))

    def stat(rs):
        n = max(1, len(rs))
        return {"turns": len(rs), "llm_calls": round(sum(r["llm_calls"] or 0 for r in rs) / n, 2),
                "prompt": round(sum(r["prompt_tokens"] or 0 for r in rs) / n),
                "completion": round(sum(r["completion_tokens"] or 0 for r in rs) / n),
                "latency_s": round(sum(r["latency"] or 0 for r in rs) / n, 1),
                "cost_usd": round(sum(r["cost_usd"] for r in rs) / n, 5)}

    kinds = {k: stat(v) for k, v in by_kind.items()}
    full = [c for c in cycles.values() if len(c) >= 4]
    cyc = {"cycles": len(full),
           "prompt": round(statistics.mean(sum(r["prompt_tokens"] or 0 for r in c) for c in full)) if full else 0,
           "completion": round(statistics.mean(sum(r["completion_tokens"] or 0 for r in c) for c in full)) if full else 0,
           "cost_usd": round(statistics.mean(sum(r["cost_usd"] for r in c) for c in full), 5) if full else 0}
    cyc["cost_usd_offpeak"] = round(cyc["cost_usd"] / 2, 5)
    cyc["cost_rub"] = round(cyc["cost_usd"] * rate, 2)
    search = search_latency()
    out = {"price_in_per_1m": settings.price_in, "price_out_per_1m": settings.price_out, "usd_rub": rate,
           "by_turn": kinds, "cycle": cyc, "search": search}
    names = {"diagnose": "Результат проверки + объяснение", "question": "Уточняющий вопрос", "ticket": "Черновик заявки"}
    md = ["# Стоимость работы агента (измерено)", "",
          f"Цена: ${settings.price_in} за 1 млн входных и ${settings.price_out} за 1 млн выходных токенов "
          f"(официальный API DeepSeek, deepseek-flash, часы пик, без скидки за кэш — оценка сверху). Курс: {rate} ₽/$.", "",
          "| Ход | Ходов | Вызовов LLM | Токенов вход | Токенов выход | Время, с | Стоимость, $ |", "|---|---|---|---|---|---|---|"]
    for k, s in kinds.items():
        md.append(f"| {names.get(k, k)} | {s['turns']} | {s['llm_calls']} | {s['prompt']} | {s['completion']} | "
                  f"{s['latency_s']} | {s['cost_usd']} |")
    md += ["", f"**Полный цикл** (проверка, объяснение, 2 вопроса, заявка; {cyc['cycles']} циклов): "
           f"{cyc['prompt']} + {cyc['completion']} токенов, **${cyc['cost_usd']} ≈ {cyc['cost_rub']} ₽** "
           f"(вне часов пик — ${cyc['cost_usd_offpeak']}).", "",
           f"Поиск по руководствам ({search['mode']}, {search['device']}): в среднем {search['avg_s']} с, "
           f"максимум {search['max_s']} с на запрос."]
    (ROOT / "reports" / "cost.md").write_text("\n".join(md), encoding="utf-8")
    sp = ROOT / "reports" / "summary.json"
    s_all = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    s_all["cost"] = out
    sp.write_text(json.dumps(s_all, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
