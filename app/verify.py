"""Проверка ответа агента кодом: ссылки и числа.

- ссылка [[doc:page]] должна вести на руководство двигателя этой машины и на страницу, которую агент
  действительно нашёл или открыл в этом диалоге;
- каждое число из технического утверждения должно быть на одной из процитированных страниц
  (или во входных данных проверки — оценка, уверенность).
"""
from __future__ import annotations

import re

from app.kb.manuals import load_manuals, manuals_for_engine
from app.kb.store import get_page
from app.kb.textutil import join_thousands, numbers_in

REF_RE = re.compile(r"\[\[([a-z0-9_]+):(\d{1,4})\]\]")
_NUM_IN_TEXT = re.compile(r"(?<![\w.,/-])\d+(?:[.,]\d+)?(?![\w])")
_SKIP_LINE = re.compile(r"^\s*(#|>|\*\*Источник)", re.I)


def parse_refs(text: str) -> list[tuple[str, int]]:
    out = []
    for m in REF_RE.finditer(text):
        key = (m.group(1), int(m.group(2)))
        if key not in out:
            out.append(key)
    return out


_ABBR_NUM = re.compile(r"(?i)\b(стр|с|рис|табл|п|гл|разд|см)\.\s+(?=\d)")


def _sentences(text: str) -> list[str]:
    text = _ABBR_NUM.sub(lambda m: m.group(1) + ".", text)  # «стр. 31» — не конец предложения
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p for p in parts if p.strip()]


def verify_answer(text: str, engine: str, seen: set[tuple[str, int]], extra_numbers: set[str] | None = None) -> dict:
    allowed = {m.id for m in manuals_for_engine(engine)}
    manuals = load_manuals()
    refs = parse_refs(text)
    ref_report = []
    for doc, page in refs:
        status = "ok"
        if doc not in manuals:
            status = "unknown_doc"
        elif doc not in allowed:
            status = "foreign_engine"
        elif not get_page(doc, page):
            status = "no_page"
        elif (doc, page) not in seen:
            status = "not_retrieved"
        ref_report.append({"doc": doc, "page": page, "status": status,
                           "short": manuals[doc].short if doc in manuals else doc})

    extra = extra_numbers or set()
    checked, unverified = 0, []
    page_nums_cache: dict = {}

    def nums_of(doc, page):
        if (doc, page) not in page_nums_cache:
            p = get_page(doc, page)
            page_nums_cache[(doc, page)] = numbers_in(p.text) if p else set()
        return page_nums_cache[(doc, page)]

    seen_nums = set()
    for d, p in seen:
        seen_nums |= nums_of(d, p)

    for sent in _sentences(text):
        if _SKIP_LINE.match(sent):
            continue
        s_refs = parse_refs(sent)
        body = REF_RE.sub(" ", sent)
        for m in manuals.values():  # обозначения документов («536.01.02 РК») — не нормативы
            body = body.replace(m.code, " ")
        body = re.sub(r"\b\d{3}[.-]\d{7}\b|\b\d{3}\.\d{2}\.\d{2}\b", " ", body)  # 236-3902150, 536.01.02
        body = re.sub(r"\b\d{4,5}\.10\b", " ", body)  # модели двигателей: 40904.10, 5234.10
        body = re.sub(r"\bS-\d+\b|\bF\d{2}\b|\bTKT-\d+\b|\d{2}\.\d{2}\.\d{4}", " ", body)
        body = re.sub(r"\b(0[1-9]|[12]\d|3[01])\.(0[1-9]|1[0-2])\b", " ", body)  # даты вида 08.10
        # номера страниц, рисунков, пунктов и таблиц — не нормативы
        body = re.sub(r"(?i)\b(стр|с|страниц\w*|рис|рисун\w*|табл|таблиц\w*|п|пункт\w*|раздел\w*|гл)\.?\s*\d+(\.\d+)*"
                      r"(\s*(,|и|или)\s*\d+(\.\d+)*)*", " ", body)  # и списки: «страницы 28 и 138»
        body = re.sub(r"^\s*\d+[.)]\s+", " ", body)  # номер пункта списка
        nums = [n.replace(",", ".") for n in _NUM_IN_TEXT.findall(join_thousands(body))]  # «200 000» — одно число
        nums = [n for n in nums if not (len(n) == 1 and n.isdigit())]  # одиночные цифры не проверяем
        if not nums:
            continue
        pool = set()
        for d, p in (s_refs or refs):
            pool |= nums_of(d, p)
        for n in nums:
            checked += 1
            variants = {n, n.rstrip("0").rstrip(".") if "." in n else n}
            if variants & (pool | extra):
                continue
            if variants & seen_nums:
                continue  # число есть на найденных страницах, но ссылка указана неточно
            unverified.append(n)
    bad_refs = [r for r in ref_report if r["status"] != "ok"]
    return {
        "refs": ref_report,
        "refs_ok": len(ref_report) - len(bad_refs),
        "refs_total": len(ref_report),
        "numbers_checked": checked,
        "numbers_unverified": sorted(set(unverified)),
        "ok": not bad_refs and not unverified,
    }


def strip_bad_refs(text: str, report: dict) -> str:
    """Убирает из текста ссылки на чужой двигатель и несуществующие страницы."""
    bad = {(r["doc"], r["page"]) for r in report["refs"] if r["status"] in ("foreign_engine", "unknown_doc", "no_page")}
    if not bad:
        return text
    return REF_RE.sub(lambda m: "" if (m.group(1), int(m.group(2))) in bad else m.group(0), text)
