"""Клиенты внешних сервисов по контракту раздела 5 ТЗ. Адреса — из .env (MOCK_ML_URL, MOCK_TOIR_URL)."""
from __future__ import annotations

from urllib.parse import urlparse

import httpx

from app.config import settings

_LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _trust_env(url: str) -> bool:
    """Локальные заглушки вызываем напрямую: системный прокси/VPN не должен перехватывать 127.0.0.1."""
    return (urlparse(url).hostname or "") not in _LOCAL


def _post(url: str, payload: dict) -> httpx.Response:
    return httpx.post(url, json=payload, timeout=settings.http_timeout, trust_env=_trust_env(url))


class ServiceError(Exception):
    def __init__(self, service: str, message: str, status: int | None = None, detail=None):
        super().__init__(message)
        self.service, self.status, self.detail = service, status, detail


def diagnose(vehicle_id: str, session_id: str) -> dict:
    """POST /diagnose → результат проверки. 404 — нет такой машины/проверки."""
    url = f"{settings.mock_ml_url}/diagnose"
    try:
        r = _post(url, {"vehicle_id": vehicle_id, "session_id": session_id})
    except httpx.HTTPError as e:
        raise ServiceError("ml", f"Сервис диагностики недоступен ({settings.mock_ml_url}): {e.__class__.__name__}") from e
    if r.status_code == 200:
        return r.json()
    detail = _detail(r)
    if r.status_code == 404:
        raise ServiceError("ml", "Сервис диагностики не нашёл машину или проверку", 404, detail)
    raise ServiceError("ml", f"Сервис диагностики вернул ошибку {r.status_code}", r.status_code, detail)


def create_ticket(payload: dict) -> dict:
    """POST /tickets → {"ticket_id": "TKT-0001", "status": "created"}."""
    url = f"{settings.mock_toir_url}/tickets"
    try:
        r = _post(url, payload)
    except httpx.HTTPError as e:
        raise ServiceError("toir", f"Система ТОиР недоступна ({settings.mock_toir_url}): {e.__class__.__name__}") from e
    if r.status_code in (200, 201):
        return r.json()
    raise ServiceError("toir", f"ТОиР отклонила заявку (код {r.status_code})", r.status_code, _detail(r))


def health() -> dict:
    out = {}
    for name, base in (("ml", settings.mock_ml_url), ("toir", settings.mock_toir_url)):
        try:
            r = httpx.get(f"{base}/health", timeout=3, trust_env=_trust_env(base))
            out[name] = r.status_code == 200
        except httpx.HTTPError:
            out[name] = False
    return out


def _detail(r: httpx.Response):
    try:
        return r.json()
    except ValueError:
        return r.text[:500]
