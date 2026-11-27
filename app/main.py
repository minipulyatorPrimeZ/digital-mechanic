"""Веб-приложение «Цифровой механик»: API + статический интерфейс (работает с телефона).

Запуск: .venv\\Scripts\\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import pymupdf
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import agent, audit, clients, tickets
from app.config import ROOT, settings
from app.fleet import fault_types, find_vehicle, get_vehicle, load_fleet
from app.kb.manuals import load_manuals, manuals_for_engine
from app.kb.search import get_retriever
from app.kb.store import get_page
from app.rules import assess, history_trend

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

app = FastAPI(title="Цифровой механик", version="1.0")
STATIC = ROOT / "app" / "static"

# Публичный стенд: ограничение частоты запросов к LLM с одного адреса (RATE_LIMIT_PER_10MIN, 0 — без ограничения),
# чтобы случайный бот не исчерпал лимит ключа LLM. Адрес клиента за https-прокси берёт uvicorn (proxy headers).
_RATE = int(os.getenv("RATE_LIMIT_PER_10MIN", "0") or 0)
_RATE_PATHS = ("/api/chat", "/api/photo", "/api/recognize_plate")
_hits: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def _rate_limit(request: Request, call_next):
    if _RATE and request.method == "POST" and request.url.path in _RATE_PATHS:
        ip = request.client.host if request.client else "?"
        now, q = time.time(), _hits[ip]
        while q and now - q[0] > 600:
            q.popleft()
        if len(q) >= _RATE:
            msg = "Слишком много запросов с этого адреса — подождите несколько минут и повторите."
            if request.url.path == "/api/chat":
                return Response(msg, status_code=429, media_type="text/plain; charset=utf-8")
            return JSONResponse({"error": msg}, status_code=429)
        q.append(now)
    return await call_next(request)


@app.on_event("startup")
def _warmup() -> None:
    def work():
        try:
            get_retriever().warmup()
            log.info("Поиск по руководствам готов")
        except Exception as e:  # приложение работает и без прогрева
            log.warning("Прогрев поиска не удался: %s", e)
    threading.Thread(target=work, daemon=True).start()


# ------------------------------------------------------------------ парк


def _latest_assessment(v, inspections: dict | None = None) -> dict:
    s = v.latest
    insp = (inspections if inspections is not None else tickets.all_inspections()).get((v.vehicle_id, s["session_id"]))
    a = assess(s, v, inspection=insp)
    sent = tickets.tickets_for(v.vehicle_id)
    d = a.to_dict()
    d["ticket"] = next((t["ticket_id"] for t in reversed(sent) if t["session_id"] == s["session_id"]), None)
    return d


@app.get("/api/vehicles")
def vehicles():
    out = []
    insp = tickets.all_inspections()
    for v in load_fleet().values():
        a = _latest_assessment(v, insp)
        out.append({**v.card(), "latest_session": v.latest["session_id"], "latest": {
            "status": a["status"], "code": a["code"], "fault": a["title"], "score": a["score"],
            "category": a["fleet_category"], "reason": a["fleet_reason"], "urgency": a["urgency"],
            "date": a["checked_at_ru"], "ticket": a["ticket"]},
            "sessions": [s["session_id"] for s in v.sessions]})
    return out


@app.get("/api/vehicle/{vehicle_id}/journal")
def vehicle_journal(vehicle_id: str):
    """Журнал работы по машине: что уже делали и на чём остановились (длящийся ремонт, смена механика)."""
    from app import journal

    if not get_vehicle(vehicle_id):
        raise HTTPException(404, "Машина не найдена")
    return journal.summary(vehicle_id) or {"entries": []}


@app.get("/api/vehicle/{vehicle_id}")
def vehicle(vehicle_id: str):
    v = get_vehicle(vehicle_id)
    if not v:
        raise HTTPException(404, "Машина не найдена")
    trend = history_trend(v, v.latest["session_id"])
    sent = tickets.tickets_for(vehicle_id)
    return {**v.card(), "manuals": [{"id": m.id, "code": m.code, "short": m.short, "pages": m.pages}
                                    for m in manuals_for_engine(v.engine_model)],
            "sessions": [{"session_id": s["session_id"], "checked_at": s["checked_at"], "status": s["status"],
                          "code": s["anomaly_type"], "title": s["anomaly_title"], "score": s["anomaly_score"],
                          "confidence": s["confidence"], "quality": s["signal_quality"]} for s in v.sessions],
            "trend": trend, "tickets": [{"ticket_id": t["ticket_id"], "session_id": t["session_id"],
                                         "sent_at": t["sent_at"], "urgency": t["payload"]["urgency"],
                                         "conclusion": t["payload"]["conclusion"]} for t in sent]}


@app.get("/api/fleet")
def fleet():
    rows = []
    insp = tickets.all_inspections()
    for v in load_fleet().values():
        a = _latest_assessment(v, insp)
        order = {"quarantine": 0, "attention": 1, "ok": 2}[a["fleet_category"]]
        urg = {"high": 0, "medium": 1, "low": 2, None: 3}[a["urgency"]]
        rows.append({**v.card(), "session_id": a["session_id"], "date": a["checked_at_ru"], "status": a["status"],
                     "code": a["code"], "fault": a["title"], "score": a["score"], "confidence": a["confidence"],
                     "category": a["fleet_category"], "reason": a["fleet_reason"], "urgency": a["urgency"],
                     "reliability": a["reliability"], "needs_inspection": a["needs_inspection"],
                     "needs_rerecord": a.get("needs_rerecord", False),
                     "applicability": (a.get("applicability") or {}).get("status"),
                     "trend": a["trend"]["text"], "ticket": a["ticket"],
                     "spark": [p["score"] for p in a["trend"]["points"]],
                     # внутри карантина первыми — критичные узлы (смазка, перегрев, тормоза, цепь ГРМ)
                     "_sort": (order, 0 if "критичный узел" in (a["fleet_reason"] or "") else 1, urg,
                               -(a["score"] or 0))})
    rows.sort(key=lambda r: r.pop("_sort"))
    counts = {c: sum(r["category"] == c for r in rows) for c in ("ok", "attention", "quarantine")}
    sent = len(tickets.all_sent())
    from app.fleetsummary import briefing, recurring

    return {"counts": counts, "total": len(rows), "rows": rows, "tickets": sent,
            "briefing": briefing(rows, sent), "recurring": recurring(load_fleet())}


@app.get("/api/find_vehicle")
def find(q: str):
    v = find_vehicle(q)
    return {"vehicle_id": v.vehicle_id if v else None}


@app.post("/api/recognize_plate")
async def recognize_plate(request: Request):
    """Фото госномера → машина из парка (механик подтверждает выбор в интерфейсе)."""
    from app import plates

    data = await request.body()
    if not data or len(data) > 15 * 1024 * 1024:
        raise HTTPException(400, "Нужно фото до 15 МБ")
    try:
        r = await run_in_threadpool(plates.recognize, data)
        audit.event("plate", r.get("vehicle_id") or "", detail={"plate": r.get("plate"), "found": bool(r.get("vehicle_id"))})
        return r
    except Exception as e:
        log.exception("plate")
        return JSONResponse({"error": f"Не удалось распознать номер: {e}"}, status_code=502)


@app.post("/api/photo")
async def photo(request: Request, vehicle_id: str, chat_id: str = "", session_id: str = ""):
    """Фото дефекта: сохраняется в журнал машины, vision-модель описывает видимое — дальше агент ищет по руководству."""
    from app import photos

    v = get_vehicle(vehicle_id)
    if not v:
        raise HTTPException(404, "Машина не найдена")
    data = await request.body()
    if not data or len(data) > 15 * 1024 * 1024:
        raise HTTPException(400, "Нужно фото до 15 МБ")
    try:
        name, img = await run_in_threadpool(photos.save, data, vehicle_id)
        desc = await run_in_threadpool(photos.describe, img, v.engine_model)
    except Exception as e:
        log.exception("photo")
        return JSONResponse({"error": f"Не удалось разобрать фото: {e}"}, status_code=502)
    url = f"/api/photo/{vehicle_id}/{name}.jpg"
    c = agent.CHATS.get(chat_id)
    if c and c.vehicle.vehicle_id == vehicle_id:
        c.photos.append({"url": url, "summary": desc["summary"], "session_id": session_id or c.session_id})
    audit.event("photo", vehicle_id, session_id or None, {"url": url, **desc}, chat_id or None)
    return {"url": url, **desc}


@app.get("/api/photo/{vehicle_id}/{name}.jpg")
def photo_file(vehicle_id: str, name: str):
    # машина — только из справочника парка, имя — только буквы, цифры и дефис: путь за пределы var/photos не собрать
    if not get_vehicle(vehicle_id) or not name.replace("-", "").isalnum():
        raise HTTPException(404, "Нет такого фото")
    p = settings.var_dir / "photos" / vehicle_id / f"{name}.jpg"
    if not p.exists():
        raise HTTPException(404, "Нет такого фото")
    return FileResponse(p, media_type="image/jpeg")


# ------------------------------------------------------------------ чат (SSE)


def _sse(gen):
    def stream():
        try:
            for ev in gen:
                yield "data: " + json.dumps(ev, ensure_ascii=False, default=str) + "\n\n"
        except Exception as e:  # ошибка не должна ронять страницу
            log.exception("chat stream")
            yield "data: " + json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False) + "\n\n"
        yield "data: " + json.dumps({"type": "done"}) + "\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat")
def chat(body: dict = Body(...)):
    chat_id = str(body.get("chat_id") or "")
    vehicle_id = str(body.get("vehicle_id") or "")
    if not chat_id or not get_vehicle(vehicle_id):
        raise HTTPException(400, "Нужны chat_id и существующий vehicle_id")
    session_id = body.get("session_id") or None
    style = body.get("style") if isinstance(body.get("style"), dict) else None
    c = agent.get_chat(chat_id, vehicle_id, session_id, style)
    action = body.get("action")
    if action == "diagnose":
        sid = session_id or get_vehicle(vehicle_id).latest["session_id"]
        return _sse(agent.run_turn(c, user_text=f"Получить результат диагностики (проверка {sid})",
                                   forced_tool=("get_diagnosis", {"session_id": sid})))
    if action == "ticket":  # кнопка «Создать заявку»: состав — из проверенной карточки неисправности, без модели
        note = str(body.get("note") or "").strip()[:500]
        text = "Создать заявку на дефектовку" + (f". {note}" if note else "")
        args = agent.ticket_args_from_card(c, note)
        if args:
            return _sse(agent.run_turn(c, user_text=text, forced_tool=("create_ticket", args)))
        return _sse(agent.run_turn(c, user_text=text))  # карточки нет — заявку собирает агент
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Пустое сообщение")
    return _sse(agent.run_turn(c, user_text=text[:2000]))


@app.post("/api/inspection")
def inspection(body: dict = Body(...)):
    """Механик отметил результат осмотра узла (низкая уверенность ML): подтвердилось / не подтвердилось."""
    vehicle_id, session_id = str(body.get("vehicle_id") or ""), str(body.get("session_id") or "")
    result, note = str(body.get("result") or ""), str(body.get("note") or "")
    v = get_vehicle(vehicle_id)
    if not v or not v.session(session_id):
        raise HTTPException(404, "Машина или проверка не найдена")
    if result not in ("confirmed", "not_confirmed"):
        raise HTTPException(422, "result: confirmed или not_confirmed")
    c = agent.CHATS.get(str(body.get("chat_id") or ""))
    if c and c.vehicle.vehicle_id == vehicle_id:
        with c.lock:
            a = agent.apply_inspection(c, session_id, result, note)
            c.messages.append({"role": "user", "content": "[Система] Механик отметил результат осмотра: " + (
                "неисправность подтвердилась." if result == "confirmed" else "неисправность не подтвердилась.")
                + (f" Заметка: {note}" if note else "")})
            c.messages.append({"role": "assistant", "content": "Отметка осмотра сохранена."})
    else:
        rec = tickets.record_inspection(vehicle_id, session_id, result, note)
        a = assess(v.session(session_id), v, inspection=rec)
    audit.event("inspection", vehicle_id, session_id, {"result": result, "note": note}, body.get("chat_id"))
    return {"ok": True, "assessment": a.to_dict() if a else None}


@app.post("/api/tickets/{draft_id}/submit")
def submit_ticket(draft_id: str, body: dict = Body(default={})):
    try:
        d = tickets.submit(draft_id, urgency=str(body.get("urgency") or "") or None)
    except clients.ServiceError as e:
        return JSONResponse({"ok": False, "message": str(e), "detail": e.detail}, status_code=502)
    except ValueError as e:
        raise HTTPException(404, str(e))
    c = agent.CHATS.get(str(body.get("chat_id") or ""))
    if c:
        agent.ticket_sent_note(c, d)
    audit.event("ticket_sent", d["vehicle_id"], d["session_id"],
                {"ticket_id": d["ticket_id"], "payload": d["payload"],
                 **({"urgency_system": d["urgency_system"], "urgency_by_mechanic": True}
                    if d.get("urgency_by_mechanic") else {})},
                body.get("chat_id"))
    return {"ok": True, "ticket_id": d["ticket_id"], "draft": d}


@app.get("/api/kb_audit")
def kb_audit():
    """Аудит документации заказчика: противоречия, покрытие типов неисправностей, несоответствия данных ML."""
    from app.kb.docaudit import build

    return build()


@app.get("/api/kb_audit.md")
def kb_audit_md():
    from app.kb.docaudit import to_markdown

    return Response(to_markdown(), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=doc_audit.md"})


@app.post("/api/feedback")
def feedback(body: dict = Body(...)):
    """Оценка ответа механиком (👍/👎 и комментарий) — в журнал: по ним видно, где агент ошибается."""
    rating = str(body.get("rating") or "")
    if rating not in ("up", "down"):
        raise HTTPException(422, "rating: up или down")
    audit.event("feedback", str(body.get("vehicle_id") or ""), body.get("session_id"),
                {"rating": rating, "comment": str(body.get("comment") or "")[:500],
                 "answer": str(body.get("answer") or "")[:300]}, body.get("chat_id"))
    return {"ok": True}


@app.post("/api/consent")
def consent(body: dict = Body(default={})):
    """Отметка согласия на обработку персональных данных (152-ФЗ): когда и какая версия текста."""
    audit.event("consent", "", detail={"at": str(body.get("at") or ""), "version": body.get("version")})
    return {"ok": True}


# ------------------------------------------------------------------ журнал (аудит)


@app.get("/api/audit")
def audit_list(limit: int = Query(default=100, le=1000), vehicle_id: str | None = None):
    return {"rows": audit.recent(limit, vehicle_id), "summary": audit.summary()}


@app.get("/api/audit.csv")
def audit_csv():
    return Response(audit.to_csv(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=audit.csv"})


# ------------------------------------------------------------------ страницы руководств


def _variants(term: str) -> list[str]:
    t = term.strip()
    out = {t, t.replace("-", "–"), t.replace("–", "-"), t.replace(".", ","), t.replace(",", "."),
           t.replace("...", "…"), t.replace("…", "...")}
    return [x for x in out if len(x) >= 2]


@app.get("/api/page/{doc}/{page}.png")
def page_png(doc: str, page: int, hl: str = Query(default=""), dpi: int = Query(default=110, le=200)):
    m = load_manuals().get(doc)
    if not m or not (1 <= page <= m.pages):
        raise HTTPException(404, "Нет такой страницы")
    terms = [t for t in hl.split("|") if sum(ch.isdigit() for ch in t) >= 2 or len(t.strip()) >= 4][:8]
    key = hashlib.sha1(f"{doc}|{page}|{dpi}|{'|'.join(terms)}".encode()).hexdigest()[:16]
    cache = settings.var_dir / "pages" / f"{doc}_{page}_{key}.png"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        if not m.path.exists():  # PDF не положили в materials/ — показываем текст страницы из базы знаний
            _text_page_png(doc, page, terms, cache)
            return FileResponse(cache, media_type="image/png")
        pdf = pymupdf.open(m.path)
        pg = pdf[page - 1]
        for t in terms:
            for var in _variants(t):
                rects = pg.search_for(var)
                if rects:
                    for r in rects[:6]:
                        annot = pg.add_highlight_annot(r)
                        annot.set_colors(stroke=(1.0, 0.82, 0.1))
                        annot.update()
                    break
        pg.get_pixmap(dpi=dpi).save(cache)
    return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/page/{doc}/{page}/crop.png")
def page_crop(doc: str, page: int, hl: str = Query(default="")):
    """Вырезка страницы вокруг подсвеченного значения — показывается прямо под ответом агента, без открытия страницы."""
    m = load_manuals().get(doc)
    if not m or not (1 <= page <= m.pages) or not m.path.exists():
        raise HTTPException(404, "Нет такой страницы")
    terms = [t for t in hl.split("|") if sum(ch.isdigit() for ch in t) >= 2 or len(t.strip()) >= 4][:6]
    if not terms:
        raise HTTPException(404, "Нечего подсвечивать")
    key = hashlib.sha1(f"crop|{doc}|{page}|{'|'.join(terms)}".encode()).hexdigest()[:16]
    cache = settings.var_dir / "pages" / f"crop_{doc}_{page}_{key}.png"
    if not cache.exists():
        pdf = pymupdf.open(m.path)
        pg = pdf[page - 1]
        if pg.rotation:  # повёрнутые таблицы: координаты текстового слоя не совпадают с картинкой
            raise HTTPException(404, "Вырезка недоступна")
        found = []
        for t in terms:
            for var in _variants(t):
                rects = pg.search_for(var)
                if rects:
                    found = rects[:3]
                    break
            if found:
                break
        if not found:
            raise HTTPException(404, "Значение на странице не найдено")
        for r in found:
            annot = pg.add_highlight_annot(r)
            annot.set_colors(stroke=(1.0, 0.82, 0.1))
            annot.update()
        box = pymupdf.Rect(found[0])
        for r in found[1:]:
            box |= r
        page_rect = pg.rect
        clip = pymupdf.Rect(page_rect.x0 + 18, max(page_rect.y0, box.y0 - 70), page_rect.x1 - 18,
                            min(page_rect.y1, box.y1 + 70))
        cache.parent.mkdir(parents=True, exist_ok=True)
        pg.get_pixmap(dpi=130, clip=clip).save(cache)
    return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


def _text_page_png(doc: str, page: int, terms: list[str], out: Path) -> None:
    import html as _html

    p = get_page(doc, page)
    m = load_manuals()[doc]
    body = _html.escape(p.text if p else "Текст страницы не найден")
    for t in terms:
        for var in _variants(t):
            esc_var = _html.escape(var)
            if esc_var in body:
                body = body.replace(esc_var, f'<span style="background:#ffd21a">{esc_var}</span>')
                break
    html_doc = (f'<p style="font-size:9px;color:#666">«{_html.escape(m.code)}», страница PDF {page}. '
                f'Файл PDF не найден в папке materials — показан текст страницы из базы знаний.</p>'
                f'<pre style="font-family:monospace;font-size:8px;white-space:pre-wrap">{body}</pre>')
    d = pymupdf.open()
    pg = d.new_page(width=595, height=842)
    pg.insert_htmlbox(pymupdf.Rect(28, 28, 567, 814), html_doc, scale_low=0.5)
    pg.get_pixmap(dpi=110).save(out)


@app.get("/api/page/{doc}/{page}")
def page_info(doc: str, page: int):
    p = get_page(doc, page)
    m = load_manuals().get(doc)
    if not p or not m:
        raise HTTPException(404, "Нет такой страницы")
    return {"doc": doc, "page": page, "manual": m.code, "title": m.title, "short": m.short, "section": p.section,
            "ocr": p.ocr, "text": p.text}


@app.get("/api/manual/{doc}.pdf")
def manual_pdf(doc: str):
    m = load_manuals().get(doc)
    if not m or not m.path.exists():
        raise HTTPException(404, "Нет документа")
    return FileResponse(m.path, media_type="application/pdf")


# ------------------------------------------------------------------ служебное


@app.get("/api/quality")
def quality():
    """Итоги автоматических проверок (scripts/check_fleet.py, scripts/eval_rag.py) для экрана главного механика."""
    from app.kb.conflicts import load_conflicts
    from app.kb.store import _figures

    p = ROOT / "reports" / "summary.json"
    out = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    out["kb"] = {"conflicts": len(load_conflicts()), "figures": sum(len(v) for v in _figures().values()),
                 "retrieval_mode": get_retriever().mode}
    return out


@app.get("/api/health")
def health():
    svc = clients.health()
    r = get_retriever()
    return {"app": True, "ml": svc["ml"], "toir": svc["toir"], "retrieval": r.mode,
            "ml_url": settings.mock_ml_url, "toir_url": settings.mock_toir_url,
            "llm": settings.llm_main.model, "fault_types": len(fault_types())}


def _lan_base(request: Request) -> str:
    """Адрес приложения для QR-наклеек: если страницу открыли как localhost — подставляем адрес компьютера в сети,
    иначе телефон по наклейке не откроет приложение."""
    import socket

    base = str(request.base_url).rstrip("/")
    host = request.url.hostname or ""
    if host in ("localhost", "127.0.0.1", "::1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                base = base.replace(host, s.getsockname()[0], 1)
        except OSError:
            pass
    return base


@app.get("/qr")
def qr_stickers(request: Request, v: str | None = None, base: str | None = None):
    """QR-наклейки на машины: механик наводит камеру телефона на кабину — открывается проверка этой машины."""
    import html

    import segno

    root = (base or _lan_base(request)).rstrip("/")
    fleet = load_fleet()
    vs = [fleet[v]] if v and v in fleet else list(fleet.values())
    cards = []
    for x in vs:
        url = f"{root}/?v={x.vehicle_id}&from=qr"
        svg = segno.make(url, error="m").svg_inline(scale=4, border=2)
        cards.append(f"""<div class="st">{svg}<div><b>{html.escape(x.vehicle_id)}</b><span>{html.escape(x.garage_no)} · \
{html.escape(x.title)}</span><span>{html.escape(x.engine_model)}</span><small>Наведите камеру телефона — откроется \
проверка этой машины</small></div></div>""")
    page = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>QR-наклейки — Цифровой механик</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body{{font-family:system-ui,Segoe UI,Roboto,sans-serif;margin:16px;color:#142033}}
.bar{{display:flex;gap:12px;align-items:center;margin-bottom:12px}} .bar small{{color:#5b6676}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}}
.st{{display:flex;gap:10px;align-items:center;border:2px dashed #b9c2cf;border-radius:10px;padding:8px;break-inside:avoid}}
.st svg{{width:120px;height:120px;flex:none}} .st b{{font-size:1.35rem;display:block}} .st span{{display:block;font-size:.9rem}}
.st small{{display:block;color:#5b6676;margin-top:4px;font-size:.75rem}}
@media print{{.bar{{display:none}} body{{margin:6mm}}}}
</style></head><body><div class="bar"><b>QR-наклейки для машин парка ({len(vs)})</b>
<button onclick="print()">Печать</button><small>Адрес в кодах: {html.escape(root)} — телефон механика должен быть
в той же сети.</small></div><div class="grid">{''.join(cards)}</div></body></html>"""
    return Response(page, media_type="text/html; charset=utf-8")


@app.get("/sw.js")
def service_worker():
    # service worker отдаётся из корня — его область действия весь сайт (установка как приложение на телефон)
    return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/")
def index():
    # без кэша: после обновления приложения телефон сразу получает новую страницу (скрипты — с версией в адресе)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)
