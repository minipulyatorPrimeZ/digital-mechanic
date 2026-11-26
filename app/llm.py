"""Клиент LLM: OpenAI-совместимый API, основной и резервный каналы, дисковый кэш ответов.

Канал и модель задаются в .env (LLM_* и LLM_FALLBACK_*), переключение без правки кода.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterator

import httpx
from openai import OpenAI

from app.config import LLMChannel, ROOT, settings

log = logging.getLogger("llm")
CACHE_DIR = ROOT / ".cache" / "llm"

_clients: dict[str, OpenAI] = {}


def _client(ch: LLMChannel) -> OpenAI:
    key = f"{ch.base_url}|{ch.model}"
    if key not in _clients:
        _clients[key] = OpenAI(base_url=ch.base_url, api_key=ch.api_key, timeout=settings.llm_timeout, max_retries=0)
    return _clients[key]


def channels() -> list[LLMChannel]:
    return [c for c in (settings.llm_main, settings.llm_fallback) if c.ok]


def _cache_key(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _extra(ch: LLMChannel, kw: dict, model: str | None = None) -> dict:
    """Параметры рассуждений. По умолчанию для агента рассуждения выключены (LLM_THINKING=off): ответ на ~3 с быстрее."""
    kw = dict(kw)
    thinking = kw.pop("thinking", settings.llm_thinking)
    effort = kw.pop("reasoning_effort", settings.llm_reasoning_effort)
    model = (model or ch.model).lower()
    if "deepseek" not in model or "vision" in model:
        return kw
    if thinking in (False, "off", "0", "false"):
        extra = dict(kw.get("extra_body") or {})
        extra.setdefault("thinking", {"type": "disabled"})
        kw["extra_body"] = extra
    elif effort:
        kw["reasoning_effort"] = effort
    return kw


def complete(messages: list[dict], *, model: str | None = None, tools: list | None = None, cache: bool = True,
             retries: int = 2, **kw: Any) -> dict:
    """Один запрос без стрима. Возвращает dict: content, tool_calls, usage, channel, cached."""
    last_err: Exception | None = None
    for ch in channels():
        m = model or ch.model
        payload = {"model": m, "messages": messages, "tools": tools, **kw}
        key = _cache_key({"base": ch.base_url, **payload})
        path = CACHE_DIR / key[:2] / f"{key}.json"
        if cache and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            data["cached"] = True
            return data
        for attempt in range(retries + 1):
            try:
                t0 = time.time()
                args = {"model": m, "messages": messages, **_extra(ch, kw, m)}
                if tools:
                    args["tools"] = tools
                r = _client(ch).chat.completions.create(**args)
                msg = r.choices[0].message
                data = {
                    "content": msg.content or "",
                    "tool_calls": [
                        {"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                        for tc in (msg.tool_calls or [])
                    ],
                    "finish_reason": r.choices[0].finish_reason,
                    "usage": r.usage.model_dump() if r.usage else {},
                    "channel": ch.name,
                    "model": m,
                    "latency": round(time.time() - t0, 2),
                    "cached": False,
                }
                if cache:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                return data
            except Exception as e:  # сеть, лимиты, 5xx — повтор, затем резервный канал
                last_err = e
                log.warning("LLM %s/%s попытка %d: %s", ch.name, m, attempt + 1, e)
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"LLM недоступна: {last_err}")


STREAM_ATTEMPTS = int(os.getenv("LLM_STREAM_ATTEMPTS", "2"))
STREAM_READ_TIMEOUT = float(os.getenv("LLM_STREAM_READ_TIMEOUT", "35"))


def _retryable(e: Exception) -> bool:
    """Повторять имеет смысл сеть, тайм-ауты, 5xx и лимиты; ошибку ключа или запроса — нет."""
    import openai

    if isinstance(e, openai.APIStatusError):
        return e.status_code >= 500 or e.status_code in (408, 409, 429)
    return True


def stream(messages: list[dict], *, tools: list | None = None, model: str | None = None,
           **kw: Any) -> Iterator[dict]:
    """Стрим ответа: события {"type": "delta", "text"} и в конце {"type": "done", "content", "tool_calls"}.

    Провайдер завис (нет данных STREAM_READ_TIMEOUT секунд) или упал до первого токена — повтор, затем резервный
    канал. Если не помогло ничего — исключение: агент ответит без модели (найденные страницы руководства).
    """
    last_err: Exception | None = None
    for ch in channels():
        m = model or ch.model
        for attempt in range(STREAM_ATTEMPTS):
            try:
                yield from _stream_once(ch, m, messages, tools, kw)
                return
            except Exception as e:
                last_err = e
                log.warning("LLM stream %s/%s попытка %d: %s", ch.name, m, attempt + 1, e)
                if getattr(e, "_started", False):  # часть ответа уже показана механику
                    raise
                if not _retryable(e):
                    break
                if attempt + 1 < STREAM_ATTEMPTS:
                    time.sleep(1.0)
    raise RuntimeError(f"LLM недоступна: {last_err}")


def _stream_once(ch: LLMChannel, m: str, messages: list[dict], tools: list | None, kw: dict) -> Iterator[dict]:
    started = False
    try:
        args = {"model": m, "messages": messages, "stream": True, **_extra(ch, kw, m),
                "timeout": httpx.Timeout(connect=10.0, read=STREAM_READ_TIMEOUT, write=30.0, pool=10.0)}
        if tools:
            args["tools"] = tools
        t0 = time.time()
        try:  # расход токенов в стриме — для журнала и расчёта стоимости
            resp = _client(ch).chat.completions.create(**args, stream_options={"include_usage": True})
        except Exception as e:
            if "stream_options" not in str(e):
                raise
            resp = _client(ch).chat.completions.create(**args)
        content, calls = [], {}
        finish, usage = None, {}
        for chunk in resp:
            if getattr(chunk, "usage", None):
                usage = chunk.usage.model_dump()
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            d = choice.delta
            if d.content:
                started = True  # текст уже ушёл в интерфейс — после этого повторять запрос нельзя
                content.append(d.content)
                yield {"type": "delta", "text": d.content}
            for tc in d.tool_calls or []:
                slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    slot["arguments"] += tc.function.arguments
            finish = choice.finish_reason or finish
        yield {"type": "done", "content": "".join(content),
               "tool_calls": [calls[i] for i in sorted(calls)], "finish_reason": finish,
               "channel": ch.name, "model": m, "latency": round(time.time() - t0, 2), "usage": usage}
    except Exception as e:
        if started:
            try:
                e._started = True
            except Exception:
                pass
        raise


def image_part(png_bytes: bytes) -> dict:
    import base64

    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png_bytes).decode()}}


def parse_json(text: str) -> Any:
    """JSON из ответа модели (допускает обёртку ```json ... ```)."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        t = t.rsplit("```", 1)[0]
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=0)
    return json.loads(t[start:])


def cache_path_info() -> Path:
    return CACHE_DIR
