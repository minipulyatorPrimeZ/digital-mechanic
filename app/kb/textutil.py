"""Нормализация текста, токенизация для BM25, извлечение чисел для проверки ссылок."""
from __future__ import annotations

import re
from functools import lru_cache

_WS = re.compile(r"[ \t   ]+")
_TOKEN = re.compile(r"[0-9]+(?:[.,][0-9]+)?|[a-zа-яё]+(?:-[a-zа-яё0-9]+)*", re.I)

# Короткие слова, которые не несут смысла для поиска
_STOP = set("""
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет о из ему
теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей может они
тут где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому этого
какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой
хоть после над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо свою этой перед иногда лучше
чуть том нельзя такой им более всегда конечно всю между это также см рис табл таблица стр
""".split())


def clean_page_text(text: str) -> str:
    """Текст страницы для показа и чтения моделью: без хвостовых пробелов и лишних пустых строк."""
    lines = [ln.rstrip() for ln in text.replace("\r", "").split("\n")]
    out, blank = [], 0
    for ln in lines:
        if not ln.strip():
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(ln)
    return "\n".join(out).strip()


def flat(text: str) -> str:
    """Текст в одну строку с одиночными пробелами — для индекса."""
    return _WS.sub(" ", text.replace("\n", " ")).strip()


@lru_cache(maxsize=1)
def _stemmer():
    try:
        import Stemmer  # PyStemmer

        return Stemmer.Stemmer("russian")
    except Exception:  # pragma: no cover - запасной вариант без C-расширения
        import snowballstemmer

        return snowballstemmer.stemmer("russian")


def tokenize(text: str) -> list[str]:
    """Токены для BM25: нижний регистр, ё→е, стемминг, числа как есть (с точкой вместо запятой)."""
    text = text.lower().replace("ё", "е")
    raw = _TOKEN.findall(text)
    words, out = [], []
    for t in raw:
        if t[0].isdigit():
            out.append(t.replace(",", "."))
        elif t not in _STOP and len(t) > 1:
            words.append(t)
    st = _stemmer()
    stems = st.stemWords(words) if hasattr(st, "stemWords") else [st.stemWord(w) for w in words]
    return out + stems


# На странице числа часто слитны с единицами и обозначениями («+70оС», «80±2оС», «М10») — берём любые цифровые
# последовательности; для ответа модели правила строже (app/verify.py), поэтому проверка остаётся честной.
_NUM = re.compile(r"(?<![\d.,])\d+(?:[.,]\d+)?(?!\d)")


THOUSANDS = re.compile(r"(?<=\d)[    ](?=\d{3}(?![\d.,]))")


def join_thousands(text: str) -> str:
    """«200 000» → «200000»: разряды через пробел — одно число."""
    return THOUSANDS.sub("", text)


def numbers_in(text: str) -> set[str]:
    """Все числа текста в каноническом виде: '98,1' → '98.1', '0,16' → '0.16'.

    Числа с разрядами через пробел («200 000») добавляются и целиком, и по частям: в таблицах сканов пробел между
    колонками неотличим от разделителя разрядов."""
    nums = set()
    text = text.replace(" ", " ").replace(" ", " ")
    for t in (text, join_thousands(text)):
        for m in _NUM.finditer(t):
            v = m.group(0).replace(",", ".")
            nums.add(v)
            if "." in v:
                nums.add(v.rstrip("0").rstrip("."))
    return nums
