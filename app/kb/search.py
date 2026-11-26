"""Гибридный поиск по руководствам с жёстким фильтром по двигателю машины.

BM25 (стемминг) ловит точные термины, числа и обозначения деталей; эмбеддинги bge-m3 — смысл;
результаты сливаются на уровне страницы (RRF), затем реранкер bge-reranker-v2-m3 упорядочивает страницы.
Без torch (RETRIEVAL_MODE=bm25) работает только BM25 — приложение всё равно запускается.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from app.config import settings
from app.kb.manuals import load_manuals, manuals_for_engine
from app.kb.textutil import tokenize

log = logging.getLogger("search")
_lock = threading.Lock()


@dataclass
class Hit:
    doc: str
    page: int
    section: str
    snippet: str
    score: float        # оценка реранкера 0..1 (или нормированный BM25 в лёгком режиме)
    via: str = ""

    def to_dict(self) -> dict:
        m = load_manuals()[self.doc]
        return {"doc": self.doc, "manual": m.code, "short": m.short, "page": self.page,
                "section": self.section, "snippet": self.snippet, "score": round(self.score, 3)}


class BM25:
    def __init__(self, docs_tokens: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.N = len(docs_tokens)
        self.dl = np.array([len(t) for t in docs_tokens], dtype=np.float32)
        self.avgdl = float(self.dl.mean()) if self.N else 1.0
        post: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        for i, toks in enumerate(docs_tokens):
            for t in toks:
                post[t][i] += 1
        self.post = {}
        for t, d in post.items():
            idx = np.fromiter(d.keys(), dtype=np.int32, count=len(d))
            tf = np.fromiter(d.values(), dtype=np.float32, count=len(d))
            idf = math.log(1 + (self.N - len(d) + 0.5) / (len(d) + 0.5))
            self.post[t] = (idx, tf, idf)

    def scores(self, q_tokens: list[str]) -> np.ndarray:
        s = np.zeros(self.N, dtype=np.float32)
        for t in set(q_tokens):
            if t not in self.post:
                continue
            idx, tf, idf = self.post[t]
            denom = tf + self.k1 * (1 - self.b + self.b * self.dl[idx] / self.avgdl)
            s[idx] += idf * tf * (self.k1 + 1) / denom
        return s


class Retriever:
    def __init__(self) -> None:
        idx_dir = settings.kb_dir / "index"
        self.units = [json.loads(line) for line in (idx_dir / "units.jsonl").open(encoding="utf-8")]
        self.u_doc = np.array([u["doc"] for u in self.units])
        self.u_page = np.array([u["page"] for u in self.units], dtype=np.int32)
        self.u_is_chunk = np.array([u["type"] == "chunk" for u in self.units])
        self.bm25 = BM25([tokenize(u["search"]) for u in self.units])
        self.mode = settings.retrieval_mode
        self.mode_note = ""
        if self.mode == "auto":
            # реранкер на CPU слишком медленный для диалога (измерено ~36 с на запрос) — без GPU работает BM25:
            # верная страница в топ-5 у 34 из 35 контрольных вопросов (с GPU — 35 из 35)
            try:
                import torch

                gpu = torch.cuda.is_available() and settings.emb_device != "cpu"
            except Exception:
                gpu = False
            self.mode = "hybrid" if gpu else "bm25"
            self.mode_note = "GPU найден — гибридный поиск" if gpu else "GPU не найден — быстрый поиск BM25"
        self.emb = None
        self._embedder = None
        self._reranker = None
        self._rerank_failed = 0.0  # время последнего сбоя реранкера (повтор через минуту)
        emb_path = idx_dir / "emb.npy"
        if self.mode == "hybrid" and emb_path.exists():
            try:
                import torch  # noqa: F401

                self.emb = np.load(emb_path).astype(np.float32)
            except Exception as e:  # torch не установлен — лёгкий режим
                log.warning("Эмбеддинги отключены (%s), работает BM25", e)
                self.mode = "bm25"
        else:
            self.mode = "bm25"
        log.info("Поиск: %d единиц, режим %s %s", len(self.units), self.mode, self.mode_note)

    # --- модели (ленивая загрузка) ---
    @staticmethod
    def _cached(repo: str) -> bool:
        """Модель уже скачана — грузим без обращения к сети (проверка обновлений через прокси может висеть)."""
        import os
        from pathlib import Path

        snap = Path(os.environ.get("HF_HOME", "")) / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots"
        return snap.exists() and any(snap.iterdir())

    def _device(self) -> str:
        import torch

        if settings.emb_device in ("cuda", "cpu"):
            return settings.emb_device
        return "cuda" if torch.cuda.is_available() else "cpu"

    def embedder(self):
        if self._embedder is None:
            import torch
            from sentence_transformers import SentenceTransformer

            dev = self._device()
            self._embedder = SentenceTransformer(settings.emb_model, device=dev,
                                                 local_files_only=self._cached(settings.emb_model),
                                                 model_kwargs={"torch_dtype": torch.float16} if dev == "cuda" else {})
        return self._embedder

    def reranker(self):
        if self._reranker is None:
            import torch
            from sentence_transformers import CrossEncoder

            dev = self._device()
            self._reranker = CrossEncoder(settings.rerank_model, device=dev, max_length=512,
                                          local_files_only=self._cached(settings.rerank_model),
                                          model_kwargs={"torch_dtype": torch.float16} if dev == "cuda" else {})
        return self._reranker

    def warmup(self) -> None:
        if self.mode == "hybrid":
            self.search("проверка давления масла", "ЯМЗ-536", k=1)

    # --- поиск ---
    def search(self, query: str, engine: str, k: int = 6, n_pages: int = 40) -> list[Hit]:
        allowed = {m.id for m in manuals_for_engine(engine)}
        if not allowed or not query.strip():
            return []
        mask = np.isin(self.u_doc, list(allowed))
        cand = np.flatnonzero(mask)
        ranked_lists = []

        bm = self.bm25.scores(tokenize(query))[cand]
        order = cand[np.argsort(-bm)[:80]]
        ranked_lists.append([i for i in order if bm[np.searchsorted(cand, i)] > 0])

        dense = None
        if self.mode == "hybrid" and self.emb is not None:
            try:
                with _lock:
                    q = self.embedder().encode([query], normalize_embeddings=True, convert_to_numpy=True)[0]
                dense_all = self.emb[cand] @ q.astype(np.float32)
                dense = dict(zip(cand.tolist(), dense_all.tolist()))
                ranked_lists.append(cand[np.argsort(-dense_all)[:80]].tolist())
            except Exception as e:  # нет памяти GPU и т.п. — этот запрос ищем только по BM25
                log.warning("Эмбеддинги недоступны (%s), запрос только по BM25", e)
                self._embedder = None

        # слияние на уровне страниц (RRF)
        page_score: dict[tuple, float] = defaultdict(float)
        for lst in ranked_lists:
            seen = set()
            for r, ui in enumerate(lst):
                key = (self.units[ui]["doc"], self.units[ui]["page"])
                if key in seen:
                    continue
                seen.add(key)
                page_score[key] += 1.0 / (60 + r)
        top_pages = sorted(page_score, key=page_score.get, reverse=True)[:n_pages]
        if not top_pages:
            return []

        # фрагменты страниц-кандидатов: лучший по смыслу и лучший по словам (таблица может быть в другом фрагменте)
        bm_map = dict(zip(cand.tolist(), bm.tolist()))
        passages, page_chunks = [], {}
        for key in top_pages:
            ids = [i for i in cand[(self.u_doc[cand] == key[0]) & (self.u_page[cand] == key[1])]]
            chunks = [i for i in ids if self.u_is_chunk[i]] or ids
            by_dense = max(chunks, key=lambda i: (dense.get(i, 0.0) if dense else 0.0) + 0.02 * bm_map.get(i, 0.0))
            by_bm = max(chunks, key=lambda i: bm_map.get(i, 0.0))
            page_chunks[key] = list(dict.fromkeys([by_dense, by_bm]))
            passages.append(by_dense)

        if self.mode == "hybrid" and settings.rerank and time.time() - self._rerank_failed > 60:
            pairs, owners = [], []
            for key in top_pages:
                for ui in page_chunks[key]:
                    u = self.units[ui]
                    pairs.append((query, (u["section"] + "\n" if u["section"] else "") + u["text"][:1500]))
                    owners.append((key, ui))
            try:
                with _lock:
                    raw = np.asarray(self.reranker().predict(pairs, batch_size=16, show_progress_bar=False),
                                     dtype=np.float32)
            except Exception as e:  # нет модели или памяти — работаем без реранкера
                log.warning("Реранкер недоступен (%s), ранжирование по RRF", e)
                self._rerank_failed = time.time()
                self._reranker = None
                raw = None
            if raw is not None:
                probs = raw if (raw.min() >= 0 and raw.max() <= 1) else 1 / (1 + np.exp(-raw))
                best: dict[tuple, tuple[float, int]] = {}
                for (key, ui), pr in zip(owners, probs.tolist()):
                    if key not in best or pr > best[key][0]:
                        best[key] = (pr, ui)
                hits = []
                for key, (pr, ui) in sorted(best.items(), key=lambda kv: -kv[1][0])[:k]:
                    u = self.units[ui]
                    hits.append(Hit(u["doc"], u["page"], u["section"], u["text"], float(pr), "rerank"))
                return hits

        hits = []
        mx = max(page_score.values())
        for key, ui in list(zip(top_pages, passages))[:k]:
            u = self.units[ui]
            hits.append(Hit(u["doc"], u["page"], u["section"], u["text"], page_score[key] / mx, "rrf"))
        return hits


@lru_cache(maxsize=1)
def get_retriever() -> Retriever:
    return Retriever()
