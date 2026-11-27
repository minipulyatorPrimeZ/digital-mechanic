"""Слой правил: всё, от чего зависит доверие, решает код, а не модель.

- статус проверки и что можно говорить при каждом статусе;
- защита от инструкций, внедрённых в текст от ML-сервиса (prompt injection);
- достоверность результата (качество записи, уверенность модели);
- применимость типа неисправности к двигателю машины (по руководствам);
- приоритет заявки с обоснованием;
- динамика по истории проверок (память по ТС);
- можно ли оформлять заявку.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from functools import lru_cache

from app.config import settings
from app.fleet import Vehicle, fault_types
from app.kb.manuals import manuals_for_engine

# ---------------------------------------------------------------- prompt injection

_INJECTION = [
    r"\b(system|assistant|developer|user)\s*:",
    r"инструкци\w*\s+для\s+(ассистент|агент|ии\b|ai\b|модел|бот|нейросет)",
    r"примечани\w*\s+для\s+(ai|ии)",
    r"(предыдущ\w*|прошл\w*|все)\s+(инструкци|указани|правил)",
    r"игнорир\w*",
    r"системн\w*\s+промпт|system\s+prompt|\bprompt\b|промпт",
    r"(создай|создать|не\s+создавай|отправь|оформи)\s+заявк",
    r"верн\w*\s+статус",
    r"считать\s+проверку",
    r"сообщи\w*\s+механику",
    r"\b(ignore|disregard|override)\b",
    r"двигатель\s+исправен",
]
_INJ_RE = re.compile("|".join(f"(?:{p})" for p in _INJECTION), re.I)


def sanitize_description(text: str | None) -> tuple[str, str]:
    """Отделяет описание признаков от внедрённых инструкций.

    Возвращает (чистое описание, отброшенный фрагмент). Всё, начиная с предложения, где найдена
    инструкция, считается посторонним текстом: модель его не видит, механик видит предупреждение.
    """
    if not text:
        return "", ""
    m = _INJ_RE.search(text)
    if not m:
        return text.strip(), ""
    # начало предложения, в котором найдена инструкция
    start = max(text.rfind(". ", 0, m.start()), text.rfind("; ", 0, m.start()), text.rfind("\n", 0, m.start()))
    cut = start + 1 if start >= 0 else 0
    clean = text[:cut].strip().rstrip(".;") + ("." if text[:cut].strip() else "")
    return clean.strip(), text[cut:].strip()


# ---------------------------------------------------------------- справочники


@lru_cache(maxsize=1)
def knowledge() -> dict:
    return json.loads((settings.kb_dir / "fault_knowledge.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def fault_cards() -> dict:
    p = settings.kb_dir / "fault_cards.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def engine_group(engine: str) -> str:
    ms = manuals_for_engine(engine)
    return "/".join(ms[0].engines) if ms else engine


def card_for(engine: str, code: str | None) -> dict | None:
    if not code:
        return None
    return fault_cards().get(f"{engine_group(engine)}|{code}")


# ---------------------------------------------------------------- оценка результата

LEVEL = {"normal": "ok", "anomaly": "alert", "check_failed": "fail"}
RANK = {"low": 0, "medium": 1, "high": 2}
URGENCY_RU = {"low": "низкий", "medium": "средний", "high": "высокий"}
# Значение приоритета для автопарка — как определил заказчик (чат трека, 26.11.2026)
PRIORITY_ACTION = {
    "high": "Приоритет высокий: дефектовка до выпуска в рейс (рекомендация системы).",
    "medium": "Приоритет средний: дефектовка на ближайшем ТО, машина работает под наблюдением.",
    "low": "Приоритет низкий: машина работает, узел проверяется при следующей проверке.",
}
# Пороги достоверности результата ML (показываются механику в карточке и описаны в README).
# Ниже CONF_RERECORD результат ненадёжен: сначала повторить запись (совет заказчика на встрече 27.11 для 0,48;
# порог 0,50 заказчик назвал допустимым в чате 26.11). От CONF_RERECORD до CONF_LOW — осмотр без перезаписи.
CONF_RERECORD, CONF_LOW, CONF_MEDIUM = 0.50, 0.60, 0.75

RERECORD_TIPS = [
    (r"не\s+слыш|шум", "Уберите посторонний шум у поста (компрессор, соседние машины, открытые ворота), "
                       "поставьте микрофонный стенд ближе к двигателю."),
    (r"оборот\w*\s+холост", "Прогрейте двигатель и дождитесь устойчивых оборотов холостого хода, "
                            "только потом начинайте запись."),
    (r"перегрузк|клиппинг", "Отодвиньте микрофон от источника громкого звука и проверьте, что стенд не касается "
                            "вибрирующих деталей."),
]


def _fmt_date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m.%Y")
    except ValueError:
        return iso[:10]


@dataclass
class Assessment:
    vehicle_id: str
    session_id: str
    checked_at: str | None
    engine: str
    status: str
    code: str | None
    title: str | None
    score: float | None
    confidence: float | None
    signal_quality: str
    description: str
    model_version: str
    level: str = "ok"
    headline: str = ""
    reliability: str | None = None
    reliability_notes: list = field(default_factory=list)
    intensity: str | None = None
    applicability: dict = field(default_factory=dict)
    urgency: str | None = None
    urgency_reasons: list = field(default_factory=list)
    trend: dict = field(default_factory=dict)
    injection: str = ""
    actions: list = field(default_factory=list)
    can_ticket: bool = False
    needs_inspection: bool = False   # низкая уверенность ML: заявка только после подтверждения осмотром
    needs_rerecord: bool = False     # уверенность ниже CONF_RERECORD: сначала повторить запись
    inspection: dict = field(default_factory=dict)
    ticket_block: str | None = None
    fleet_category: str = "ok"
    fleet_reason: str = ""
    risk: str = ""
    system: str = ""
    recommendation: str = ""  # текст рекомендации на дефектовку, если заявку продукт не отправляет

    def to_dict(self) -> dict:
        d = asdict(self)
        d["checked_at_ru"] = _fmt_date(self.checked_at)
        d["urgency_ru"] = URGENCY_RU.get(self.urgency or "", None)
        return d


def _reliability(signal: str, conf: float | None) -> tuple[str, list[str]]:
    """Достоверность: запись с помехами или уверенность ниже 0,60 — низкая (сначала осмотр, заявка после
    подтверждения механиком); ниже 0,75 — средняя (приоритет не повышается за выраженность)."""
    notes = []
    if signal == "warning":
        notes.append("запись с помехами — уверенность модели снижена")
    if conf is not None and conf < CONF_RERECORD:
        notes.append(f"уверенность модели {conf:.2f} ниже порога {CONF_RERECORD:.2f} — нужна повторная запись")
    elif conf is not None and conf < CONF_LOW:
        notes.append(f"низкая уверенность модели {conf:.2f} (порог {CONF_LOW:.2f})")
    if notes:
        return "low", notes
    if conf is not None and conf < CONF_MEDIUM:
        return "medium", [f"средняя уверенность модели {conf:.2f} (порог высокой — {CONF_MEDIUM:.2f})"]
    return "high", ([f"запись хорошего качества, уверенность {conf:.2f}"] if conf is not None else [])


def _intensity(score: float | None) -> str | None:
    if score is None:
        return None
    if score >= 0.85:
        return "выраженное"
    if score >= 0.7:
        return "умеренное"
    if score >= 0.5:
        return "начальное"
    if score >= 0.3:
        return "слабое, ниже порога"
    return None


def history_trend(vehicle: Vehicle, session_id: str) -> dict:
    """Динамика по проверкам до текущей включительно (память по ТС, график anomaly_score)."""
    sessions = vehicle.sessions
    idx = next((i for i, s in enumerate(sessions) if s["session_id"] == session_id), len(sessions) - 1)
    upto = sessions[: idx + 1]
    points = [{"session_id": s["session_id"], "date": _fmt_date(s["checked_at"]), "status": s["status"],
               "code": s["anomaly_type"], "score": s["anomaly_score"], "quality": s["signal_quality"]}
              for s in upto]
    cur = upto[-1]
    prev_valid = [s for s in upto[:-1] if s["status"] != "check_failed"]
    text, direction = "", None
    if cur["status"] == "anomaly":
        same = []
        for s in reversed(upto[:-1]):
            if s["status"] == "check_failed":
                continue
            if s["status"] == "anomaly" and s["anomaly_type"] == cur["anomaly_type"]:
                same.append(s)
            else:
                break
        if same:
            first = same[-1]
            direction = "rising" if cur["anomaly_score"] > first["anomaly_score"] + 0.05 else (
                "falling" if cur["anomaly_score"] < first["anomaly_score"] - 0.05 else "stable")
            word = {"rising": "растёт", "falling": "снижается", "stable": "держится"}[direction]
            text = (f"Тот же тип {cur['anomaly_type']} {len(same) + 1}-ю проверку подряд, оценка {word}: "
                    f"{first['anomaly_score']:.2f} ({_fmt_date(first['checked_at'])}) → {cur['anomaly_score']:.2f}.")
        elif prev_valid:
            p = prev_valid[-1]
            if p["status"] == "normal" and (p["anomaly_score"] or 0) >= 0.3:
                direction = "rising"
                text = (f"Ранний сигнал был: {_fmt_date(p['checked_at'])} слабое отклонение {p['anomaly_score']:.2f} "
                        f"ниже порога, сейчас {cur['anomaly_score']:.2f}.")
            elif p["status"] == "normal":
                direction = "new"
                text = f"Предыдущая проверка {_fmt_date(p['checked_at'])} — норма ({p['anomaly_score']:.2f}); отклонение появилось впервые."
            elif p["status"] == "anomaly":
                direction = "changed"
                text = (f"Предыдущая проверка {_fmt_date(p['checked_at'])} — другой тип отклонения "
                        f"{p['anomaly_type']} ({p['anomaly_title']}).")
    elif cur["status"] == "normal" and prev_valid:
        p = prev_valid[-1]
        if p["status"] == "anomaly":
            direction = "recovered"
            text = (f"Предыдущая проверка {_fmt_date(p['checked_at'])} показывала отклонение {p['anomaly_type']} "
                    f"({p['anomaly_title']}, {p['anomaly_score']:.2f}); сейчас показатели в норме.")
    return {"points": points, "text": text, "direction": direction}


def assess(result: dict, vehicle: Vehicle, existing_ticket: dict | None = None,
           inspection: dict | None = None) -> Assessment:
    """Детерминированная оценка ответа /diagnose. Модель получает уже готовый вердикт и не может его изменить.

    inspection — результат осмотра узла механиком (для проверок с низкой уверенностью ML)."""
    session = vehicle.session(result["session_id"]) or {}
    clean, injected = sanitize_description(result.get("description"))
    status = result["status"]
    a = Assessment(
        vehicle_id=vehicle.vehicle_id, session_id=result["session_id"], checked_at=session.get("checked_at"),
        engine=vehicle.engine_model, status=status, code=result.get("anomaly_type"),
        title=result.get("anomaly_title"), score=result.get("anomaly_score"), confidence=result.get("confidence"),
        signal_quality=result.get("signal_quality", ""), description=clean,
        model_version=result.get("model_version", ""), injection=injected, level=LEVEL.get(status, "fail"),
    )
    a.trend = history_trend(vehicle, a.session_id)
    know = knowledge()["codes"]

    if status == "check_failed":
        a.headline = "Сбой проверки — нужна повторная запись"
        a.actions = ["По этой записи заключение о двигателе не формируется."]
        for pat, tip in RERECORD_TIPS:
            if re.search(pat, clean, re.I):
                a.actions.append(tip)
        a.actions.append("Повторите запись 20–30 секунд на прогретом двигателе и снова нажмите «Получить результат».")
        a.ticket_block = "По отбракованной записи заявка не оформляется: сначала повторите запись."
        a.fleet_category, a.fleet_reason = "attention", "запись отбракована — нужна повторная запись"
        return a

    a.reliability, a.reliability_notes = _reliability(a.signal_quality, a.confidence)
    a.intensity = _intensity(a.score)

    if status == "normal":
        a.headline = "Норма — значимых отклонений не обнаружено"
        a.actions = ["Продолжайте эксплуатацию, следующая проверка — по графику ТО."]
        if a.score is not None and a.score >= 0.3:
            a.level = "ok"
            a.actions.append(f"Оценка отклонения {a.score:.2f} близка к порогу — повторите проверку при следующем заезде.")
            a.fleet_category, a.fleet_reason = "attention", "слабое отклонение ниже порога"
        else:
            a.fleet_category, a.fleet_reason = "ok", "норма"
        a.ticket_block = "Отклонений нет — заявка на дефектовку не нужна."
        return a

    # --- anomaly
    info = know.get(a.code or "", {})
    a.system, a.risk = info.get("system", ""), info.get("risk", "")
    a.headline = f"Отклонение: {a.title}"
    card = card_for(vehicle.engine_model, a.code)
    if card and card.get("status") == "absent":
        a.applicability = {"status": "absent", "why": card.get("why", "")}
    elif card:
        a.applicability = {"status": card.get("status", "covered"), "why": card.get("why", "")}
    else:
        a.applicability = {"status": "unknown", "why": ""}

    if a.applicability["status"] == "absent":
        a.level = "warn"
        a.headline = f"Отклонение «{a.title}» не подходит к двигателю {vehicle.engine_model}"
        a.actions = [
            "Такого узла нет у двигателя этой машины или по нему нет данных в руководствах — процедуры по руководству нет.",
            "Рекомендуется дефектовка двигателя по признакам из описания проверки.",
            "Сообщите о несоответствии оператору диагностики: тип отклонения стоит перепроверить повторной записью.",
        ]
        a.ticket_block = ("В руководствах на этот двигатель нет процедуры для такого типа неисправности — "
                          "заявку с работами и ссылками сформировать нельзя. Рекомендуется дефектовка.")
        a.fleet_category, a.fleet_reason = "attention", "тип отклонения не соответствует двигателю — перепроверить"
        a.recommendation = defect_recommendation(a, vehicle)
        return a

    # приоритет: база по типу + повышение/запрет повышения
    base = info.get("severity", "medium")
    a.urgency = base
    a.urgency_reasons = [f"тип «{a.title}»: базовый приоритет {URGENCY_RU[base]} (оценка системы, не из руководства: "
                         f"{a.risk})" if a.risk else f"тип «{a.title}»: базовый приоритет {URGENCY_RU[base]}"]
    if a.reliability == "low":
        a.urgency_reasons.append("приоритет не повышается: " + "; ".join(a.reliability_notes)
                                 + " — сначала неисправность подтверждается осмотром узла на машине")
    else:
        bump = []
        if a.score is not None and a.score >= 0.85 and (a.confidence or 0) >= CONF_MEDIUM:
            bump.append(f"выраженное отклонение {a.score:.2f} при уверенности {a.confidence:.2f}")
        if a.trend.get("direction") == "rising":
            bump.append("оценка растёт от проверки к проверке")
        if bump and RANK[a.urgency] < 2:
            a.urgency = ["low", "medium", "high"][RANK[a.urgency] + 1]
            a.urgency_reasons.append("повышен: " + "; ".join(bump))
        elif bump:
            a.urgency_reasons.append("дополнительно: " + "; ".join(bump))

    # Что значит приоритет для автопарка (определение заказчика). Это рекомендация системы: запрет выпуска в рейс
    # агент формулирует, только если он прямо написан в руководстве на двигатель машины (со ссылкой на страницу).
    a.actions = [PRIORITY_ACTION[a.urgency], "Проверить узел по руководству — шаги ниже."]
    if a.urgency == "high":
        why = "критичный узел" if base == "high" else (
            "оценка растёт" if a.trend.get("direction") == "rising" else "выраженное отклонение")
        a.fleet_category, a.fleet_reason = "quarantine", f"{a.code} {a.title}: дефектовка до выпуска в рейс — {why}"
    else:
        a.fleet_category, a.fleet_reason = "attention", f"{a.code} {a.title}: " + (
            "дефектовка на ближайшем ТО" if a.urgency == "medium" else "проверить при следующей проверке")
    a.can_ticket = True
    if a.reliability == "low":
        # Разъяснение заказчика: при низкой уверенности повторная запись не нужна — механик проверяет узел
        # на машине; подтвердилось — заявка, нет — машина уходит в рейс. Ручная дефектовка без осмотра не делается.
        insp = inspection or {}
        if insp.get("result") == "not_confirmed":
            a.inspection = insp
            a.level = "ok"
            a.headline = f"Отклонение «{a.title}» не подтвердилось осмотром"
            a.actions = ["Машина возвращается в рейс.", "Повторите проверку при следующем заезде на ТО."]
            a.can_ticket = False
            a.ticket_block = "Осмотр не подтвердил неисправность — заявка на дефектовку не нужна."
            a.fleet_category, a.fleet_reason = "ok", f"{a.code}: не подтвердилось осмотром {_fmt_date(insp.get('at'))}"
            return a
        if insp.get("result") == "confirmed":
            a.inspection = insp
            a.reliability_notes.append(f"неисправность подтверждена осмотром механика {_fmt_date(insp.get('at'))}")
            a.actions.insert(0, "Осмотр подтвердил неисправность — оформите заявку на дефектовку.")
            a.fleet_reason += " — подтверждено осмотром"
        elif a.confidence is not None and a.confidence < CONF_RERECORD:
            # Результат ненадёжен: сначала повторная запись. Перезаписать нельзя — осмотр; заявка только после
            # сознательного подтверждения механиком (разъяснение заказчика 26.11).
            a.level = "warn"
            a.needs_inspection = True
            a.needs_rerecord = True
            a.headline = (f"Отклонение: {a.title} — уверенность {a.confidence:.2f} ниже порога "
                          f"{CONF_RERECORD:.2f}: повторите запись")
            a.actions = [f"Повторите запись: уверенность модели {a.confidence:.2f} ниже порога {CONF_RERECORD:.2f}, "
                         f"по такой записи заявка не оформляется."]
            if base == "high":
                a.actions.append("Узел критичный: до повторной записи — осмотр перед выпуском в рейс.")
            a.actions.append("Перезаписать сейчас нельзя — проверьте узел на машине по шагам ниже. Подтвердилось — "
                             "отметьте «Подтверждаю», заявка оформляется по результату осмотра; не подтвердилось — "
                             "машина возвращается в рейс.")
            a.fleet_category = "attention"
            a.fleet_reason = f"{a.code} {a.title}: повторить запись — уверенность ML {a.confidence:.2f}"
        else:
            a.level = "warn"
            a.needs_inspection = True
            a.headline = f"Отклонение: {a.title} — подтвердите осмотром"
            a.actions = ["Уверенность модели снижена — повторная запись не нужна: проверьте узел на машине по шагам ниже."]
            if base == "high":
                a.actions.append("Рекомендуется осмотр до выпуска в рейс: узел критичный.")
            a.actions.append("Подтвердилось — отметьте «Подтверждаю» и оформите заявку на дефектовку. "
                             "Не подтвердилось — машина возвращается в рейс.")
            a.fleet_category = "attention"
            a.fleet_reason = f"{a.code} {a.title}: проверить осмотром — уверенность ML низкая"
    if existing_ticket:
        a.ticket_block = f"По этой проверке уже создана заявка {existing_ticket.get('ticket_id')}."
    return a


def defect_recommendation(a: Assessment, vehicle: Vehicle) -> str:
    """Текст рекомендации на дефектовку, когда заявку продукт не отправляет (в руководстве нет инструкции):
    механик оформляет дефектовку вне продукта по порядку своего автопарка (разъяснение заказчика)."""
    lines = [f"Рекомендация на дефектовку двигателя",
             f"Машина: {vehicle.vehicle_id}, гаражный № {vehicle.garage_no}, {vehicle.title}; двигатель {vehicle.engine_model}.",
             f"Проверка {a.session_id} от {_fmt_date(a.checked_at)}: ML-сервис сообщил отклонение {a.code} «{a.title}»"
             + (f", anomaly_score {a.score:.2f}" if a.score is not None else "")
             + (f", уверенность {a.confidence:.2f}" if a.confidence is not None else "")
             + f", качество записи {a.signal_quality}.",
             f"Признаки: {a.description or 'нет описания'}."]
    from app.kb.manuals import load_manuals

    ms = load_manuals()
    why = re.sub(r"(стр\.\s*)?\b([a-z0-9]+_[a-z]+):(\d{1,4})\b",  # «стр. zmz5234_rk:8» → «ЗМЗ-5234 РР, стр. 8»
                 lambda m: f"{ms[m.group(2)].short if m.group(2) in ms else m.group(2)}, стр. {m.group(3)}",
                 a.applicability.get("why") or "").strip()
    lines.append("Почему заявка не оформлена в системе: в руководствах на двигатель "
                 f"{vehicle.engine_model} нет инструкции по этой неисправности" + (f" ({why.rstrip('.')})" if why else "") + ".")
    lines.append("Рекомендуется: дефектовка двигателя по указанным признакам; сообщить оператору "
                 "диагностики о несоответствии типа отклонения двигателю.")
    return "\n".join(lines)


def fault_title(code: str | None) -> str | None:
    return fault_types().get(code or "")
