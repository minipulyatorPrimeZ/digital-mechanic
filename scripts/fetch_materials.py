"""Материалы задачи и база знаний — по ссылкам из переменных окружения, а не из репозитория.

Организаторы (27.11.2026): PDF-руководства и данные заглушек в открытый репозиторий не коммитить (права
правообладателей); на стенде загружать их при развёртывании по ссылке из материалов задачи, ссылку держать в
переменной окружения.

Переменные (.env):
  MATERIALS_URL  ссылка на материалы задачи: прямая ссылка на файл или архив либо публичная ссылка Яндекс Диска
                 (папка скачивается архивом). Вместо ссылки — MATERIALS_DIR: локальная папка или архив.
  KB_URL         архив готовой базы знаний (тексты страниц, распознанные страницы, карточки страниц, индекс;
                 собирается scripts/pack_kb.py) или KB_ARCHIVE — локальный путь к нему. Без архива базу собирают
                 скрипты scripts/kb_0*.py (нужна LLM).

Что делает: PDF руководств кладёт в materials/ (узнаёт по имени файла или по числу страниц из kb/manuals.json и
сверяет контрольную сумму), архив заглушек организаторов разворачивает в mocks/neurodvs/, архив базы — в kb/.

Запуск: .venv\\Scripts\\python scripts\\fetch_materials.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

MANUALS_DIR = ROOT / "materials"
MOCKS_DIR = ROOT / "mocks" / "neurodvs"
KB_DIR = ROOT / "kb"
KB_PARTS = ("pages", "ocr", "pagemeta", "index")
WORK = ROOT / ".tmp" / "fetch"


def _norm(name: str) -> str:
    return unicodedata.normalize("NFC", name).lower().replace(" ", "_")


def _download(url: str, dest: Path) -> Path:
    import httpx

    host = urlparse(url).netloc.lower()
    if host.endswith(("disk.yandex.ru", "disk.yandex.com", "yadi.sk", "disk.360.yandex.ru")):
        r = httpx.get("https://cloud-api.yandex.net/v1/disk/public/resources/download",
                      params={"public_key": url}, timeout=60)
        r.raise_for_status()
        url = r.json()["href"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"скачиваю {urlparse(url).netloc} → {dest.name}", flush=True)
    t0, size = time.time(), 0
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60, read=300)) as r:
        r.raise_for_status()
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                size += len(chunk)
    print(f"  {size / 1e6:.1f} МБ за {time.time() - t0:.0f} с", flush=True)
    return dest


def _extract(zip_path: Path, dest: Path) -> None:
    """Распаковка без выхода за пределы папки; имена в cp866 (архивы Windows/Яндекс Диска) восстанавливаются."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename
            if not info.flag_bits & 0x800:
                try:
                    name = name.encode("cp437").decode("cp866")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            target = (dest / name).resolve()
            if root not in target.parents and target != root:
                print(f"  пропущено (путь вне папки): {name}")
                continue
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def _unpack_all(src: Path, dest: Path) -> Path:
    """Источник (файл, архив или папка) → папка, где все вложенные архивы тоже распакованы."""
    if src.is_dir():
        shutil.copytree(src, dest, dirs_exist_ok=True)
    elif zipfile.is_zipfile(src):
        _extract(src, dest)
    else:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / src.name)
    for _ in range(3):  # вложенные архивы (например, архив заглушек внутри папки материалов)
        nested = [p for p in dest.rglob("*.zip") if not (p.parent / (p.stem + "__unzipped")).exists()]
        if not nested:
            break
        for z in nested:
            if zipfile.is_zipfile(z):
                _extract(z, z.parent / (z.stem + "__unzipped"))
    return dest


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pdf_pages(p: Path) -> int:
    import pymupdf

    try:
        with pymupdf.open(p) as d:
            return d.page_count
    except Exception:
        return -1


def place_manuals(tree: Path) -> list[str]:
    manuals = json.loads((KB_DIR / "manuals.json").read_text(encoding="utf-8"))
    pdfs = list(tree.rglob("*.pdf")) + list(tree.rglob("*.PDF"))
    MANUALS_DIR.mkdir(exist_ok=True)
    missing = []
    for m in manuals:
        target = MANUALS_DIR / m["file"]
        found = [p for p in pdfs if _norm(p.name) == _norm(m["file"])]
        if not found:  # имя файла в ссылке может отличаться — узнаём по числу страниц (у всех руководств разное)
            found = [p for p in pdfs if _pdf_pages(p) == m["pages"]]
        if not found:
            missing.append(m["file"])
            print(f"  нет руководства: {m['code']} ({m['file']}, {m['pages']} стр.)")
            continue
        src = found[0]
        if m.get("sha256") and _sha256(src) != m["sha256"]:
            print(f"  ВНИМАНИЕ: {src.name} отличается от файла, по которому собрана база (другое издание?) — "
                  f"номера страниц в ссылках могут не совпасть")
        shutil.copy2(src, target)
        print(f"  руководство: {m['code']} → materials/{m['file']}")
    return missing


def place_mocks(tree: Path) -> bool:
    roots = [p.parent.parent for p in tree.rglob("vehicles.json")
             if p.parent.name == "data" and (p.parent.parent / "mock_ml" / "app.py").exists()]
    if not roots:
        print("  нет архива заглушек организаторов (mock_ml, mock_toir, data/vehicles.json)")
        return False
    MOCKS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copytree(roots[0], MOCKS_DIR, dirs_exist_ok=True)
    print(f"  заглушки организаторов → mocks/neurodvs ({roots[0].name})")
    return True


def place_kb(tree: Path) -> bool:
    roots = [p.parent for p in tree.rglob("pages") if p.is_dir() and (p.parent / "index").is_dir()]
    if not roots:
        print("  в архиве нет базы знаний (папки pages/ и index/)")
        return False
    for part in KB_PARTS:
        if (roots[0] / part).is_dir():
            shutil.copytree(roots[0] / part, KB_DIR / part, dirs_exist_ok=True)
    print("  база знаний → kb/ (" + ", ".join(p for p in KB_PARTS if (roots[0] / p).is_dir()) + ")")
    return True


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    run = WORK / time.strftime("%Y%m%d-%H%M%S")
    ok = True
    src_url, src_dir = os.getenv("MATERIALS_URL", "").strip(), os.getenv("MATERIALS_DIR", "").strip()
    if src_url or src_dir:
        src = Path(src_dir) if src_dir else _download(src_url, run / "materials.download")
        tree = _unpack_all(src, run / "materials")
        missing = place_manuals(tree)
        ok &= not missing
        ok &= place_mocks(tree)
    else:
        print("MATERIALS_URL не задан: материалы задачи (PDF руководств, заглушки) не загружены")
        ok = (MANUALS_DIR.exists() and any(MANUALS_DIR.glob("*.pdf"))) and (MOCKS_DIR / "data" / "vehicles.json").exists()
    kb_url, kb_file = os.getenv("KB_URL", "").strip(), os.getenv("KB_ARCHIVE", "").strip()
    if kb_url or kb_file:
        src = Path(kb_file) if kb_file else _download(kb_url, run / "kb.download")
        ok &= place_kb(_unpack_all(src, run / "kb"))
    elif not (KB_DIR / "pages").is_dir():
        print("KB_URL не задан и базы знаний нет: соберите её scripts/kb_01_pages.py … kb_07_figures.py "
              "или задайте KB_URL / KB_ARCHIVE")
        ok = False
    shutil.rmtree(run, ignore_errors=True)
    print("Готово." if ok else "Не всё на месте — см. сообщения выше.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
