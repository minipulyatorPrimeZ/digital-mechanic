"""Настройки приложения из .env. Адреса внешних сервисов и LLM меняются без правки кода (F6)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env.local", override=False)  # локальные переопределения для разработки (не в git)
load_dotenv(ROOT / ".env", override=False)

# Кэши моделей внутри папки проекта, если не заданы снаружи.
os.environ.setdefault("HF_HOME", str(ROOT / ".cache" / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(ROOT / ".cache" / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # обычная HTTP-загрузка надёжнее через прокси


def _hf_cached(repo: str) -> bool:
    snap = Path(os.environ["HF_HOME"]) / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots"
    return snap.exists() and any(snap.iterdir())


# Модели поиска уже скачаны — работаем без сети: иначе при старте библиотеки ходят на huggingface.co за проверками,
# а там, где сайт недоступен, запуск подвисает. Скачивание — scripts/download_models.py (до скачивания флаг не ставится).
if _hf_cached(os.getenv("EMB_MODEL", "BAAI/bge-m3")) and _hf_cached(os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")):
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def _path(value: str, default: str) -> Path:
    p = Path(value or default)
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class LLMChannel:
    base_url: str
    api_key: str
    model: str
    name: str = "main"

    @property
    def ok(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)


@dataclass(frozen=True)
class Settings:
    mock_ml_url: str = os.getenv("MOCK_ML_URL", "http://127.0.0.1:8001").rstrip("/")
    mock_toir_url: str = os.getenv("MOCK_TOIR_URL", "http://127.0.0.1:8002").rstrip("/")
    http_timeout: float = float(os.getenv("HTTP_TIMEOUT", "10"))

    llm_main: LLMChannel = field(default_factory=lambda: LLMChannel(
        os.getenv("LLM_BASE_URL", ""), os.getenv("LLM_API_KEY", ""), os.getenv("LLM_MODEL", ""), "main"))
    llm_fallback: LLMChannel = field(default_factory=lambda: LLMChannel(
        os.getenv("LLM_FALLBACK_BASE_URL", ""), os.getenv("LLM_FALLBACK_API_KEY", ""),
        os.getenv("LLM_FALLBACK_MODEL", ""), "fallback"))
    llm_timeout: float = float(os.getenv("LLM_TIMEOUT", "60"))
    llm_reasoning_effort: str = os.getenv("LLM_REASONING_EFFORT", "low")
    llm_thinking: str = os.getenv("LLM_THINKING", "off")
    # цена за 1 млн токенов, $ — для журнала и расчёта стоимости (по умолчанию: официальный API DeepSeek,
    # deepseek-flash в часы пик, без скидки за кэш — оценка сверху; см. docs/economics.md)
    price_in: float = float(os.getenv("LLM_PRICE_IN_PER_1M", "0.30"))
    price_out: float = float(os.getenv("LLM_PRICE_OUT_PER_1M", "1.20"))

    fleet_data_path: Path = _path(os.getenv("FLEET_DATA_PATH", ""), "mocks/neurodvs/data/vehicles.json")
    fault_types_path: Path = _path(os.getenv("FAULT_TYPES_PATH", ""), "mocks/neurodvs/data/fault_types.json")
    manuals_dir: Path = _path(os.getenv("MANUALS_DIR", ""), "materials")
    kb_dir: Path = _path(os.getenv("KB_DIR", ""), "kb")
    var_dir: Path = _path(os.getenv("VAR_DIR", ""), "var")

    # auto: есть GPU — гибридный поиск с реранкером (0,8 с); нет — BM25 (мгновенно; реранкер на CPU — ~36 с на запрос)
    retrieval_mode: str = os.getenv("RETRIEVAL_MODE", "auto")
    emb_device: str = os.getenv("EMB_DEVICE", "auto")
    emb_model: str = os.getenv("EMB_MODEL", "BAAI/bge-m3")
    rerank_model: str = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
    rerank: bool = os.getenv("RERANK", "1") not in ("0", "false", "no")


settings = Settings()
