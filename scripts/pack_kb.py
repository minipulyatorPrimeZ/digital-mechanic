"""Архив готовой базы знаний для стенда: тексты страниц, распознанные страницы, карточки страниц и поисковый индекс.

В открытый репозиторий эти файлы не входят: в них текст руководств заказчика. Архив передаётся на стенд вручную
(scp) или по закрытой ссылке (KB_URL), разворачивает его scripts/fetch_materials.py.

Запуск: .venv\\Scripts\\python scripts\\pack_kb.py [путь_к_архиву]   (по умолчанию .tmp/kb_data.zip)
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("pages", "ocr", "pagemeta", "index")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".tmp" / "kb_data.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for part in PARTS:
            for p in sorted((ROOT / "kb" / part).rglob("*")):
                if p.is_file():
                    z.write(p, Path("kb") / p.relative_to(ROOT / "kb"))
                    n += 1
    print(f"{n} файлов → {out} ({out.stat().st_size / 1e6:.1f} МБ)")


if __name__ == "__main__":
    main()
