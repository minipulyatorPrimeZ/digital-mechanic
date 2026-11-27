"""Расчёт стоимости работы агента по измеренным токенам (методика — docs/economics.md).

Как просил заказчик: сценарий — от получения результата проверки до ответа механику или заявки; все шаги модели
внутри сценария суммируются (выбор инструмента, генерация ответа, повторные вызовы, заявка), эмбеддинги запроса
тоже входят; разовая индексация руководств — отдельной строкой; разбивка по шагам и пересчёт на парк с явными
допущениями (по умолчанию — пример заказчика: 50 машин, проверка раз в две недели, 2–3 вопроса на проверку).

1. Прогон N полных сценариев через агента: «Получить результат» → объяснение → 2 вопроса → черновик заявки
   (в ТОиР ничего не отправляется). Токены, шаги и время каждого хода пишутся в журнал var/audit_runs.db.
2. Время поиска по руководствам на текущем устройстве (GPU или CPU) → доля сервера на один поиск.
3. Разовая сборка базы знаний — фактические токены из кэша ответов модели (.cache/llm).
4. Отчёт reports/cost.md и раздел cost в reports/summary.json.

Запуск: .venv\\Scripts\\python scripts\\cost_report.py [--cycles 10] [--no-run] [--vehicles 50]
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
os.environ.setdefault("AGENT_MEMORY", "0")  # прогон: независимые вопросы, память прошлых разговоров по машине не подмешиваем

from app import agent, audit  # noqa: E402
from app.config import ROOT, settings  # noqa: E402
from app.fleet import load_fleet  # noqa: E402
from app.kb.search import get_retriever  # noqa: E402

QUESTIONS = ["Как проверить по шагам?", "Можно ли своим ходом перегнать машину на базу?"]
PRO_IN, PRO_OUT = 1.32, 3.96           # deepseek-v4-pro, часы пик (прайс DeepSeek от 26.11.2026)
GPU_SERVER_RUB_MONTH = 21999.36         # Selectel GPU Line «от», НДС включён (прайс от 26.11.2026)
SEC_PER_MONTH = 30 * 24 * 3600
NAMES = {"diagnose": "Результат проверки + объяснение", "question": "Уточняющий вопрос", "ticket": "Черновик заявки"}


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


def indexing_costs() -> tuple[list[dict], float]:
    """Разовая сборка базы знаний: фактические токены из кэша ответов модели (.cache/llm), по моделям."""
    agg: dict[str, dict] = {}
    for f in (ROOT / ".cache" / "llm").glob("*/*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        u = d.get("usage") or {}
        a = agg.setdefault(d.get("model", "?"), {"calls": 0, "prompt": 0, "completion": 0})
        a["calls"] += 1
        a["prompt"] += int(u.get("prompt_tokens") or 0)
        a["completion"] += int(u.get("completion_tokens") or 0)
    rows, total = [], 0.0
    for m, a in sorted(agg.items()):
        pin, pout = (PRO_IN, PRO_OUT) if "pro" in m else (settings.price_in, settings.price_out)
        cost = (a["prompt"] * pin + a["completion"] * pout) / 1e6
        total += cost
        rows.append({"model": m, **a, "cost_usd": round(cost, 2)})
    return rows, round(total, 2)


def turn_stats(rs: list[dict], rub_per_search: float) -> dict:
    n = max(1, len(rs))
    searches = sum(sum(1 for t in (r["tools"] or []) if t.get("tool") == "search_manual") for r in rs) / n
    return {"turns": len(rs), "llm_calls": round(sum(r["llm_calls"] or 0 for r in rs) / n, 2),
            "prompt": round(sum(r["prompt_tokens"] or 0 for r in rs) / n),
            "completion": round(sum(r["completion_tokens"] or 0 for r in rs) / n),
            "searches": round(searches, 2), "latency_s": round(sum(r["latency"] or 0 for r in rs) / n, 1),
            "cost_usd": round(sum(r["cost_usd"] for r in rs) / n, 5), "search_rub": round(searches * rub_per_search, 4)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=10)
    ap.add_argument("--no-run", action="store_true", help="только посчитать по уже накопленному журналу")
    ap.add_argument("--vehicles", type=int, default=50, help="машин в парке (пример заказчика — 50)")
    ap.add_argument("--checks-per-month", type=float, default=26 / 12,
                    help="проверок одной машины в месяц (раз в две недели — 26 в год)")
    args = ap.parse_args()
    if not args.no_run:
        run_cycles(args.cycles)
    rows = [r for r in audit.recent(100000) if (r["chat_id"] or "").startswith("cost")]
    by_kind: dict[str, list] = {}
    cycles: dict[str, list] = {}
    for r in rows:
        kind = "ticket" if r["kind"] == "question" and "заявк" in (r["question"] or "").lower() else r["kind"]
        by_kind.setdefault(kind, []).append(r)
        cycles.setdefault(r["chat_id"], []).append(r)
    rate = float(os.getenv("USD_RUB", "100"))
    search = search_latency()
    rub_per_search = search["avg_s"] * GPU_SERVER_RUB_MONTH / SEC_PER_MONTH if search["mode"] == "hybrid" else 0.0
    kinds = {k: turn_stats(v, rub_per_search) for k, v in by_kind.items()}

    full = [c for c in cycles.values() if len(c) >= 4]
    cyc = {"cycles": len(full),
           "prompt": round(statistics.mean(sum(r["prompt_tokens"] or 0 for r in c) for c in full)) if full else 0,
           "completion": round(statistics.mean(sum(r["completion_tokens"] or 0 for r in c) for c in full)) if full else 0,
           "cost_usd": round(statistics.mean(sum(r["cost_usd"] for r in c) for c in full), 5) if full else 0}
    cyc["cost_usd_offpeak"] = round(cyc["cost_usd"] / 2, 5)
    cyc["cost_rub"] = round(cyc["cost_usd"] * rate, 2)

    # пересчёт на парк — допущения названы явно в отчёте
    sessions = [s for v in load_fleet().values() for s in v.sessions]
    share = sum(s["status"] == "anomaly" for s in sessions) / max(1, len(sessions))
    checks = args.vehicles * args.checks_per_month
    cost = {k: kinds.get(k, {}).get("cost_usd", 0) for k in NAMES}
    srch = {k: kinds.get(k, {}).get("search_rub", 0) for k in NAMES}
    park = []
    for nq in (2, 3):
        llm = checks * (share * (cost["diagnose"] + cost["ticket"]) + nq * cost["question"])
        s_rub = checks * (share * (srch["diagnose"] + srch["ticket"]) + nq * srch["question"])
        park.append({"questions": nq, "llm_usd": round(llm, 2), "llm_rub": round(llm * rate),
                     "search_rub": round(s_rub, 1), "per_vehicle_rub": round((llm * rate + s_rub) / args.vehicles, 2)})
    idx_rows, idx_total = indexing_costs()
    out = {"price_in_per_1m": settings.price_in, "price_out_per_1m": settings.price_out, "usd_rub": rate,
           "by_turn": kinds, "cycle": cyc, "search": search, "rub_per_search": round(rub_per_search, 4),
           "fleet": {"vehicles": args.vehicles, "checks_per_month": round(checks, 1),
                     "anomaly_share": round(share, 3), "variants": park},
           "indexing": {"by_model": idx_rows, "total_usd": idx_total}}

    md = ["# Стоимость работы агента (измерено)", "",
          f"Цена LLM: ${settings.price_in} за 1 млн входных и ${settings.price_out} за 1 млн выходных токенов "
          f"(официальный API DeepSeek, deepseek-flash, часы пик, без скидки за кэш — оценка сверху). "
          f"Курс: {rate:.0f} ₽/$ (допущение).", "",
          "## Один сценарий: от результата проверки до ответа механику и заявки", "",
          "Суммируются все шаги модели: выбор инструмента, генерация ответа, повторные вызовы, формирование заявки. "
          "Поиск (эмбеддинг запроса и реранкер) работает на своём сервере — его доля считается по времени работы.", "",
          "| Шаг | Ходов | Вызовов LLM | Поисков | Токенов вход | Токенов выход | Время, с | LLM, $ | Поиск, ₽ |",
          "|---|---|---|---|---|---|---|---|---|"]
    for k, s_ in kinds.items():
        md.append(f"| {NAMES.get(k, k)} | {s_['turns']} | {s_['llm_calls']} | {s_['searches']} | {s_['prompt']} | "
                  f"{s_['completion']} | {s_['latency_s']} | {s_['cost_usd']} | {s_['search_rub']} |")
    md += ["", f"**Полный сценарий** (проверка, объяснение, 2 вопроса, заявка; {cyc['cycles']} прогонов): "
               f"{cyc['prompt']} + {cyc['completion']} токенов, **${cyc['cost_usd']} ≈ {cyc['cost_rub']} ₽** "
               f"(вне часов пик — ${cyc['cost_usd_offpeak']}).", "",
           f"Поиск по руководствам ({search['mode']}, {search['device']}): в среднем {search['avg_s']} с на запрос; "
           f"доля GPU-сервера ({GPU_SERVER_RUB_MONTH:.0f} ₽/мес) — {rub_per_search:.4f} ₽ на запрос.", "",
           "## Пересчёт на парк", "",
           f"Допущения: {args.vehicles} машин; проверка раз в две недели — {checks:.1f} проверок в месяц; доля проверок "
           f"с отклонением {share:.0%} (как в синтетических данных заказчика): им нужны объяснение и заявка, а норму и "
           f"сбой записи модель не обрабатывает; механик задаёт 2–3 вопроса на каждую проверку, в том числе с нормой "
           f"(оценка сверху).", "",
           "| Вопросов на проверку | LLM в месяц | Поиск в месяц | На машину в месяц |", "|---|---|---|---|"]
    for v in park:
        md.append(f"| {v['questions']} | ${v['llm_usd']} ≈ {v['llm_rub']} ₽ | {v['search_rub']} ₽ | "
                  f"{v['per_vehicle_rub']} ₽ |")
    md += ["", f"Сервер приложения — постоянная статья: с GPU (гибридный поиск) — от {GPU_SERVER_RUB_MONTH:.0f} ₽ в месяц "
               "на один или несколько парков; без GPU поиск идёт по BM25, подходит обычный сервер.", "",
           "## Разовая сборка базы знаний (отдельной строкой)", "",
           "Фактически потрачено на сборку базы из 6 руководств (1743 страницы), включая повторные прогоны при отладке; "
           "токены — из кэша ответов модели.", "",
           "| Модель | Вызовов | Токенов вход | Токенов выход | Стоимость, $ |", "|---|---|---|---|---|"]
    for r_ in idx_rows:
        md.append(f"| {r_['model']} | {r_['calls']} | {r_['prompt']} | {r_['completion']} | {r_['cost_usd']} |")
    md += [f"| **Итого** | | | | **${idx_total} ≈ {idx_total * rate:.0f} ₽** |", "",
           "Плюс эмбеддинги 6101 фрагмента на GPU — минуты работы видеокарты. Новое руководство обходится "
           "пропорционально числу страниц."]
    (ROOT / "reports" / "cost.md").write_text("\n".join(md), encoding="utf-8")
    sp = ROOT / "reports" / "summary.json"
    s_all = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    s_all["cost"] = out
    sp.write_text(json.dumps(s_all, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("cycle", "fleet", "indexing", "rub_per_search")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)
