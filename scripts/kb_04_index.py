"""Шаг 4: поисковые единицы и эмбеддинги.

Единицы двух типов, обе привязаны к одной странице PDF:
- chunk — фрагмент текста страницы (~900 символов), никогда не переходит границу страницы;
- card  — карточка страницы: раздел, краткое содержание, вопросы механика, термины (шаг 3).
Эмбеддинги bge-m3 считаются только для новых или изменившихся единиц (продолжение после обрыва).
Итог: kb/index/units.jsonl и kb/index/emb.npy (float16). Запуск: .venv\\Scripts\\python scripts\\kb_04_index.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from app.config import settings  # noqa: E402
from app.kb.store import load_pages  # noqa: E402
from app.kb.textutil import flat  # noqa: E402

OUT = settings.kb_dir / "index"
TARGET, MAX, OVERLAP = 900, 1300, 150


def split_page(text: str) -> list[str]:
    lines = [ln for ln in text.split("\n")]
    chunks, cur = [], []
    size = 0
    for ln in lines:
        if size + len(ln) > TARGET and cur:
            chunks.append("\n".join(cur))
            # перекрытие: хвост предыдущего фрагмента
            tail, tsize = [], 0
            for prev in reversed(cur):
                if tsize + len(prev) > OVERLAP:
                    break
                tail.insert(0, prev)
                tsize += len(prev)
            cur, size = tail, tsize
        while len(ln) > MAX:  # очень длинная строка
            chunks.append(ln[:MAX])
            ln = ln[MAX - OVERLAP:]
        cur.append(ln)
        size += len(ln)
    if cur and "".join(cur).strip():
        chunks.append("\n".join(cur))
    # слишком короткий хвост приклеиваем к предыдущему
    if len(chunks) >= 2 and len(chunks[-1]) < 250:
        chunks[-2] = chunks[-2] + "\n" + chunks[-1]
        chunks.pop()
    return [c.strip() for c in chunks if c.strip()]


def build_units() -> list[dict]:
    units = []
    for (doc, page), p in sorted(load_pages().items()):
        head = p.section
        if len(p.text.strip()) >= 20:
            for i, c in enumerate(split_page(p.text)):
                units.append({"uid": f"{doc}:{page}:c{i}", "type": "chunk", "doc": doc, "page": page,
                              "section": head, "text": c,
                              "search": flat(f"{head}. {c}" if head else c)})
        norms = "; ".join(f"{n.get('param', '')} {n.get('value', '')} {n.get('unit', '')}".strip()
                          for n in (p.norms or []) if isinstance(n, dict))
        card = " ".join(x for x in [head, p.summary, " ".join(p.questions), ", ".join(map(str, p.keywords)),
                                    ("Нормативы: " + norms) if norms else ""] if x)
        if card.strip():
            units.append({"uid": f"{doc}:{page}:card", "type": "card", "doc": doc, "page": page,
                          "section": head, "text": card, "search": flat(card)})
    return units


def embed(units: list[dict]) -> np.ndarray:
    from sentence_transformers import SentenceTransformer
    import torch

    OUT.mkdir(parents=True, exist_ok=True)
    old = {}
    if (OUT / "units.jsonl").exists() and (OUT / "emb.npy").exists():
        old_units = [json.loads(line) for line in (OUT / "units.jsonl").open(encoding="utf-8")]
        old_emb = np.load(OUT / "emb.npy")
        if len(old_units) == len(old_emb):
            for u, v in zip(old_units, old_emb):
                old[u.get("h")] = v
    for u in units:
        u["h"] = hashlib.sha1(u["search"].encode("utf-8")).hexdigest()[:16]
    todo = [i for i, u in enumerate(units) if u["h"] not in old]
    print(f"единиц: {len(units)}, новых для эмбеддинга: {len(todo)}", flush=True)
    emb = np.zeros((len(units), 1024), dtype=np.float16)
    for i, u in enumerate(units):
        if u["h"] in old:
            emb[i] = old[u["h"]]
    if todo:
        from app.kb.search import Retriever

        device = "cuda" if torch.cuda.is_available() and settings.emb_device != "cpu" else "cpu"
        model = SentenceTransformer(settings.emb_model, device=device,
                                    local_files_only=Retriever._cached(settings.emb_model),
                                    model_kwargs={"torch_dtype": torch.float16} if device == "cuda" else {})
        model.max_seq_length = 512
        t0 = time.time()
        B = 256
        for s in range(0, len(todo), B):
            idx = todo[s:s + B]
            vec = model.encode([units[i]["search"] for i in idx], batch_size=32, normalize_embeddings=True,
                               convert_to_numpy=True, show_progress_bar=False)
            emb[idx] = vec.astype(np.float16)
            print(f"  {min(s + B, len(todo))}/{len(todo)} ({time.time() - t0:.0f} с)", flush=True)
    return emb


def main() -> None:
    units = build_units()
    n_chunk = sum(u["type"] == "chunk" for u in units)
    print(f"фрагментов {n_chunk}, карточек {len(units) - n_chunk}")
    if "--units-only" in sys.argv:  # без эмбеддингов: для лёгкого режима BM25
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "units.jsonl").open("w", encoding="utf-8") as f:
            for u in units:
                u["h"] = hashlib.sha1(u["search"].encode("utf-8")).hexdigest()[:16]
                f.write(json.dumps(u, ensure_ascii=False) + "\n")
        print("готово (без эмбеддингов):", OUT)
        return
    emb = embed(units)
    tmp_u, tmp_e = OUT / "units.tmp", OUT / "emb.tmp.npy"
    with tmp_u.open("w", encoding="utf-8") as f:
        for u in units:
            f.write(json.dumps(u, ensure_ascii=False) + "\n")
    np.save(tmp_e, emb)
    tmp_u.replace(OUT / "units.jsonl")
    tmp_e.replace(OUT / "emb.npy")
    print("готово:", OUT)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)  # фоновые потоки torch/HF иногда не дают процессу завершиться на Windows
