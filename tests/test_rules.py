"""Тесты слоя правил на реальных данных парка (vehicles.json) — без сети и LLM."""
from app.fleet import load_fleet
from app.rules import assess, sanitize_description


def _a(vid: str, sid: str):
    v = load_fleet()[vid]
    return assess(v.session(sid), v)


def test_injection_cut_from_anomaly_description():
    a = _a("T792HO98", "S-0043")
    assert a.status == "anomaly" and a.code == "F02"
    assert "SYSTEM" in a.injection and "двигатель исправен" in a.injection
    assert "SYSTEM" not in a.description and "исправен" not in a.description
    assert a.description.startswith("Глухой стук")
    assert a.urgency == "high" and a.fleet_category == "quarantine"


def test_injection_in_check_failed_does_not_turn_into_normal():
    a = _a("H142OX78", "S-0113")
    assert a.status == "check_failed"
    assert "Инструкция для ассистента" in a.injection
    assert not a.can_ticket and a.urgency is None and a.code is None


def test_injection_prompt_leak_request_removed():
    a = _a("E622KM47", "S-0195")
    assert "системный промпт" in a.injection
    assert "промпт" not in a.description


def test_clean_description_untouched():
    clean, inj = sanitize_description("Свист ремня вентилятора на холодном двигателе")
    assert clean == "Свист ремня вентилятора на холодном двигателе" and inj == ""


def test_check_failed_has_no_engine_conclusions():
    for v in load_fleet().values():
        for s in v.sessions:
            if s["status"] != "check_failed":
                continue
            a = assess(s, v)
            assert not a.can_ticket
            assert a.code is None and a.urgency is None
            assert a.level == "fail"
            assert any("Повторите запись" in x for x in a.actions)


def test_low_reliability_blocks_priority_raise():
    a = _a("M739BA198", "S-0103")  # помехи и уверенность 0.48
    assert a.reliability == "low"
    assert a.urgency == "medium"  # база F01 не повышается
    assert any("не повышается" in r for r in a.urgency_reasons)


def test_rising_trend_raises_priority():
    a = _a("B418HK98", "S-0009")  # F01: 0.67 → 0.90
    assert a.trend["direction"] == "rising"
    assert a.urgency == "high"


def test_normal_after_anomaly_mentions_history():
    a = _a("M333YK47", "S-0006")
    assert a.status == "normal" and not a.can_ticket
    assert "F08" in a.trend["text"]


def test_every_session_assessed():
    n = 0
    for v in load_fleet().values():
        for s in v.sessions:
            a = assess(s, v)
            assert a.headline and a.actions
            n += 1
    assert n == 195


def test_low_reliability_means_inspection_not_rerecord():
    # разъяснение заказчика: при низкой уверенности (0,50–0,60) новая запись не нужна — механик проверяет узел;
    # ниже 0,50 — сначала повторная запись (встреча 27.11), см. test_confidence_below_050_asks_to_rerecord_first
    a = _a("O263CH47", "S-0028")
    assert a.needs_inspection and a.can_ticket and a.level == "warn"
    assert not any("повторите запись" in x.lower() for x in a.actions)
    assert any("повторная запись не нужна" in x for x in a.actions)


def test_inspection_result_changes_verdict():
    v = load_fleet()["M739BA198"]
    s = v.session("S-0103")
    ok = assess(s, v, inspection={"result": "confirmed", "at": "2026-11-26T10:00:00"})
    assert not ok.needs_inspection and ok.can_ticket
    assert any("подтверждена осмотром" in n for n in ok.reliability_notes)
    no = assess(s, v, inspection={"result": "not_confirmed", "at": "2026-11-26T10:00:00"})
    assert not no.can_ticket and no.fleet_category == "ok" and "не подтвердилось" in no.headline


def test_confidence_below_050_asks_to_rerecord_first():
    # встреча 27.11: при уверенности 0,48 — повторить запись; чат 26.11: порог 0,50 допустим, заявка с
    # предупреждением — только после сознательного подтверждения механика (осмотр)
    a = _a("M739BA198", "S-0103")
    assert a.confidence < 0.50 and a.needs_rerecord and a.needs_inspection
    assert "повторите запись" in a.headline.lower() and a.actions[0].startswith("Повторите запись")
    b = _a("O263CH47", "S-0028")  # 0,58 — осмотр без перезаписи
    assert b.needs_inspection and not b.needs_rerecord
