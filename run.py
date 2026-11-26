"""Запуск одной командой: заглушки Mock ML (8001) и Mock ТОиР (8002) + приложение (8000).

    python run.py              # всё вместе
    python run.py --no-mocks   # только приложение (заглушки/рабочие сервисы уже запущены, адреса в .env)

Остановка — Ctrl+C. С телефона в той же сети: http://<IP компьютера>:8000
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOCKS = ROOT / "mocks" / "neurodvs"


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-mocks", action="store_true", help="не запускать заглушки")
    ap.add_argument("--port", type=int, default=int(os.getenv("APP_PORT", "8000")))
    args = ap.parse_args()
    env = dict(os.environ, PYTHONUTF8="1")
    procs = []
    if not args.no_mocks:
        for mod, port in (("mock_ml.app:app", 8001), ("mock_toir.app:app", 8002)):
            if port_busy(port):
                print(f"порт {port} занят — считаю, что {mod.split('.')[0]} уже запущен")
                continue
            procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", mod, "--port", str(port),
                                           "--app-dir", str(MOCKS), "--log-level", "warning"], cwd=ROOT, env=env))
            print(f"запущен {mod.split('.')[0]} на http://127.0.0.1:{port}")
    procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0",
                                   "--port", str(args.port)], cwd=ROOT, env=env))
    time.sleep(2)
    print(f"\nЦифровой механик: http://localhost:{args.port}   с телефона: http://{lan_ip()}:{args.port}\n"
          f"Остановка — Ctrl+C\n")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
