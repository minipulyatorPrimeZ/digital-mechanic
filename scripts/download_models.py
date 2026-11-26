"""Скачивает модели поиска (bge-m3, bge-reranker-v2-m3) в .cache/huggingface проекта без лишних файлов (ONNX и т.п.)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402  (задаёт HF_HOME внутри проекта)
from huggingface_hub import snapshot_download  # noqa: E402

SKIP = ["onnx/*", "*.onnx", "imgs/*", "colbert_linear.pt", "sparse_linear.pt", "*.md", ".gitattributes"]

for repo in (settings.emb_model, settings.rerank_model):
    print("скачиваю", repo, flush=True)
    path = snapshot_download(repo, ignore_patterns=SKIP)
    print("  готово:", path, flush=True)
