"""Реестр противоречий в руководствах: одна и та же операция или норматив описаны в документах по-разному.

Агент не выбирает одну формулировку как бесспорную: показывает обе со ссылками, отмечает противоречие и говорит,
что следует из самого руководства (разъяснение заказчика 27.11.2026: сравнить единицы, посмотреть, на какой раздел
ссылается страница), безопасный вариант, если он согласован, и рекомендует окончательно уточнить у производителя
двигателя для конкретной модификации (разъяснение 26.11.2026). «К специалисту» не отправляем: механик сам специалист
(разъяснение 27.11.2026).

Записи реестра (kb/conflicts.json):
- confirmed — противоречие подтверждено заказчиком, есть согласованное безопасное правило;
- auto — найдено автоматически (scripts/kb_06_conflicts.py), цитаты сверены со страницами кодом.
Цитата, которой нет на странице, делает запись недействительной — агент её не увидит.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterable

from app.config import settings
from app.kb.manuals import load_manuals
from app.kb.store import get_page

log = logging.getLogger("conflicts")


def norm_text(s: str) -> str:
    """Текст для сверки цитат: без переносов слов, лишних пробелов и различий ё/е."""
    s = (s or "").replace("­", "").replace("ё", "е").replace("Ё", "Е")
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)  # перенос слова на другую строку
    s = re.sub(r"[«»\"“”]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def quote_on_page(doc: str, page: int, quote: str) -> bool:
    p = get_page(doc, page)
    return bool(p and quote and norm_text(quote) in norm_text(p.text))


@dataclass
class Statement:
    doc: str
    page: int
    quote: str
    hl: str = ""  # короткая фраза для подсветки на снимке страницы

    def ref(self) -> str:
        return f"[[{self.doc}:{self.page}]]"


@dataclass
class Conflict:
    id: str
    engines: list
    topic: str
    summary: str
    statements: list
    triggers: list = field(default_factory=list)   # наборы регулярок: тема вопроса/ответа
    safe_rule: str = ""
    resolution: str = ""
    status: str = "auto"
    by_manual: str = ""   # что следует из самого руководства: единицы, ссылки разделов, к какой операции относится

    def maker(self) -> str:
        e = (self.engines or [""])[0]
        return "ЯМЗ" if e.startswith("ЯМЗ") else "ЗМЗ" if e.startswith("ЗМЗ") else ""

    def pages(self) -> set[tuple[str, int]]:
        return {(s.doc, s.page) for s in self.statements}

    def docs(self) -> set[str]:
        return {s.doc for s in self.statements}

    def about(self, text: str) -> bool:
        """Текст (вопрос механика или ответ) касается темы противоречия."""
        t = (text or "").lower().replace("ё", "е")
        return any(all(re.search(p, t) for p in group) for group in self.triggers)

    def to_dict(self) -> dict:
        ms = load_manuals()
        return {"id": self.id, "topic": self.topic, "summary": self.summary, "safe_rule": self.safe_rule,
                "resolution": self.resolution, "status": self.status, "by_manual": self.by_manual,
                "statements": [{"doc": s.doc, "page": s.page, "quote": s.quote, "hl": s.hl,
                                "short": ms[s.doc].short, "manual": ms[s.doc].code} for s in self.statements]}

    def note_for_model(self) -> str:
        ms = load_manuals()
        lines = [f"⚠ ПРОТИВОРЕЧИЕ В РУКОВОДСТВАХ ({'подтверждено заказчиком' if self.status == 'confirmed' else 'найдено автоматически, цитаты сверены'}) — «{self.topic}»:"]
        for s in self.statements:
            lines.append(f"- {s.ref()} «{ms[s.doc].code}», стр. {s.page}: «{s.quote}»")
        lines.append(f"Суть: {self.summary}")
        if self.by_manual:
            lines.append(f"По самому руководству: {self.by_manual}")
        if self.safe_rule:
            lines.append(f"Безопасный вариант: {self.safe_rule}"
                         + (f" ({self.resolution})" if self.resolution else "") + ".")
        lines.append("Если вопрос механика касается этой темы: приведи обе формулировки с ссылками, прямо назови это "
                     "противоречием, затем скажи, что следует из самого руководства (строка «По самому руководству», "
                     f"со ссылками), безопасный вариант, если он дан, и в конце — уточнить у производителя двигателя "
                     f"({self.maker() or 'завода-изготовителя'}) для конкретной модификации. «К специалисту» не "
                     "отправляй: механик сам специалист.")
        return "\n".join(lines)

    def code_note(self) -> str:
        """Предупреждение, которое код добавляет к ответу, если модель противоречие не показала."""
        ms = load_manuals()
        parts = [f"{ms[s.doc].short}: «{s.quote}» {s.ref()}" for s in self.statements]
        text = f"⚠ **Противоречие в руководствах — {self.topic.lower()}.** " + "; ".join(parts) + "."
        if self.by_manual:
            text += f" **По самому руководству:** {self.by_manual}"
        if self.safe_rule:
            text += f" Безопасный вариант: {self.safe_rule}."
        return text + (f" Для вашей модификации двигателя окончательно уточните у производителя"
                       f"{' (' + self.maker() + ')' if self.maker() else ''}.")


def _load(raw: list) -> list[Conflict]:
    out = []
    for r in raw:
        sts = [Statement(doc=s["doc"], page=int(s["page"]), quote=s["quote"], hl=s.get("hl", ""))
               for s in r.get("statements", [])]
        bad = [s for s in sts if not quote_on_page(s.doc, s.page, s.quote)]
        if bad or len(sts) < 2:
            log.warning("Противоречие %s пропущено: цитата не найдена на странице %s", r.get("id"),
                        ", ".join(f"{s.doc}:{s.page}" for s in bad) or "—")
            continue
        out.append(Conflict(id=r["id"], engines=list(r.get("engines", [])), topic=r["topic"],
                            summary=r.get("summary", ""), statements=sts, triggers=r.get("triggers", []),
                            safe_rule=r.get("safe_rule", ""), resolution=r.get("resolution", ""),
                            status=r.get("status", "auto"), by_manual=r.get("by_manual", "")))
    return out


@lru_cache(maxsize=1)
def load_conflicts() -> list[Conflict]:
    path = settings.kb_dir / "conflicts.json"
    if not path.exists():
        return []
    return _load(json.loads(path.read_text(encoding="utf-8")))


def conflicts_for(engine: str, pages: Iterable[tuple[str, int]] = (), text: str = "",
                  need_both: bool = False) -> list[Conflict]:
    """Противоречия для двигателя машины: по найденным страницам и/или по теме текста.

    need_both — страница из противоречия найдена И текст (запрос, вопрос) по его теме: на одной странице таблицы
    моментов бывает несколько противоречий, механику нужны только те, о которых он спрашивает."""
    pages = set(pages)
    out = []
    for c in load_conflicts():
        if engine not in c.engines:
            continue
        on_page, on_topic = bool(c.pages() & pages), bool(text) and c.about(text)
        if (on_page and on_topic) if need_both else (on_page or on_topic):
            out.append(c)
    return out
