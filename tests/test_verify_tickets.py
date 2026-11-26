"""Проверка ссылок и чисел в ответе агента и контракт заявки ТОиР."""
import pytest
from pydantic import ValidationError

from app.fleet import load_fleet
from app.rules import assess
from app.tickets import TicketPayload, build_draft, doc_by_manual_name
from app.verify import parse_refs, strip_bad_refs, verify_answer


def test_numbers_checked_against_cited_page():
    seen = {("yamz236_rk", 286)}
    ok = verify_answer("Вертикальные болты крышек коренных подшипников — 430-470 Н·м [[yamz236_rk:286]].",
                       "ЯМЗ-236М2", seen)
    assert ok["ok"] and ok["refs_ok"] == 1 and ok["numbers_unverified"] == []
    bad = verify_answer("Вертикальные болты — 330-370 Н·м [[yamz236_rk:286]].", "ЯМЗ-236М2", seen)
    assert not bad["ok"] and "330" in bad["numbers_unverified"]


def test_foreign_engine_reference_removed():
    text = "Момент 98…107,9 Н·м [[zmz409_rk:230]]."
    rep = verify_answer(text, "ЯМЗ-236М2", {("zmz409_rk", 230)})
    assert rep["refs"][0]["status"] == "foreign_engine"
    assert parse_refs(strip_bad_refs(text, rep)) == []


def test_not_retrieved_page_flagged():
    rep = verify_answer("См. [[yamz236_rk:100]].", "ЯМЗ-236М2", set())
    assert rep["refs"][0]["status"] == "not_retrieved"


def test_manual_name_resolution():
    assert doc_by_manual_name("236.01.01 РК") == "yamz236_rk"
    assert doc_by_manual_name("yamz536_re") == "yamz536_re"
    assert doc_by_manual_name("536 РЭ") == "yamz536_re"


def test_ticket_payload_contract():
    p = TicketPayload(vehicle_id="M333YK47", session_id="S-0005", anomaly_type="F08", conclusion="x",
                      urgency="medium", operations=["a"], spare_parts=[], references=[{"manual": "m", "pdf_page": 1}])
    assert set(p.model_dump()) == {"vehicle_id", "session_id", "anomaly_type", "conclusion", "urgency",
                                   "operations", "spare_parts", "references"}
    with pytest.raises(ValidationError):
        TicketPayload(vehicle_id="M333YK47", session_id="S-0005", anomaly_type="F15", conclusion="x",
                      urgency="medium", operations=["a"], spare_parts=[], references=[{"manual": "m", "pdf_page": 1}])


def test_draft_rejects_foreign_manual_and_check_failed():
    v = load_fleet()["M333YK47"]
    a = assess(v.session("S-0005"), v)
    draft, errors = build_draft(vehicle=v, assessment=a, conclusion="Дизельная топливоподача",
                                operations=["Проверить форсунки"], spare_parts=[],
                                refs=[{"manual": "zmz409_rk", "page": 100}])
    assert draft is None and any("не относится" in e for e in errors)
    v2 = load_fleet()["P456AT178"]
    a2 = assess(v2.session("S-0003"), v2)
    draft, errors = build_draft(vehicle=v2, assessment=a2, conclusion="x", operations=["y"], spare_parts=[],
                                refs=[{"manual": "yamz236_rk", "page": 286}])
    assert draft is None and errors
