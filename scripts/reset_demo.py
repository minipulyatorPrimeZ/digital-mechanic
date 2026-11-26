"""Сброс состояния демо перед записью видео: заявки, отметки осмотра, журнал приложения и фото дефектов.

Заглушка ТОиР хранит заявки в памяти — её тоже перезапустите, чтобы номер начинался с TKT-0001.
Журнал прогонов скриптов (var/audit_runs.db) и кэш LLM не трогаются.

Запуск: .venv\\Scripts\\python scripts\\reset_demo.py --yes
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="подтвердить удаление")
    args = ap.parse_args()
    targets = [ROOT / "var" / "tickets.db", ROOT / "var" / "audit.db", ROOT / "var" / "photos"]
    if not args.yes:
        print("Будут удалены:", *[str(t) for t in targets if t.exists()], sep="\n  ")
        print("Повторите с --yes.")
        sys.exit(1)
    for t in targets:
        if t.is_dir():
            shutil.rmtree(t)
            print("удалено", t)
        elif t.exists():
            t.unlink()
            print("удалено", t)
    print("Готово. Перезапустите run.py (заглушка ТОиР начнёт нумерацию с TKT-0001).")


if __name__ == "__main__":
    main()
