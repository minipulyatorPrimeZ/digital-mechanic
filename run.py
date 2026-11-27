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


def self_signed_cert(ip: str) -> tuple[Path, Path]:
    """Самоподписанный сертификат для https в локальной сети: браузер телефона даёт микрофон только по https."""
    import datetime
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    d = ROOT / "var" / "tls"
    d.mkdir(parents=True, exist_ok=True)
    cert, key = d / f"cert-{ip}.pem", d / f"key-{ip}.pem"
    if cert.exists() and key.exists():
        return cert, key
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Цифровой механик (локальная сеть)")])
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if ip != "127.0.0.1":
        san.append(x509.IPAddress(ipaddress.ip_address(ip)))
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=365))
         .add_extension(x509.SubjectAlternativeName(san), critical=False).sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    return cert, key


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-mocks", action="store_true", help="не запускать заглушки")
    ap.add_argument("--port", type=int, default=int(os.getenv("APP_PORT", "8000")))
    ap.add_argument("--https", action="store_true",
                    help="https с самоподписанным сертификатом — голосовой ввод с телефона в локальной сети")
    ap.add_argument("--host", default=os.getenv("APP_HOST", "0.0.0.0"),
                    help="адрес приложения: 0.0.0.0 — доступно с телефона в сети; на стенде за https-прокси — 127.0.0.1")
    args = ap.parse_args()
    fleet = Path(os.getenv("FLEET_DATA_PATH") or "mocks/neurodvs/data/vehicles.json")
    missing = [str(p) for p in ((fleet if fleet.is_absolute() else ROOT / fleet), ROOT / "kb" / "pages") if not p.exists()]
    if missing or not any((ROOT / os.getenv("MANUALS_DIR", "materials")).glob("*.pdf")):
        print("Нет материалов задачи (" + (", ".join(missing) or "PDF руководств") + "). В открытом репозитории их нет "
              "по просьбе организаторов: задайте MATERIALS_URL и KB_URL в .env и запустите: "
              "python scripts/fetch_materials.py")
        sys.exit(1)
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
    app_cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", args.host, "--port", str(args.port)]
    scheme, ip = "http", lan_ip()
    if args.https:
        try:
            cert, key = self_signed_cert(ip)
            app_cmd += ["--ssl-certfile", str(cert), "--ssl-keyfile", str(key)]
            scheme = "https"
        except ImportError:
            print("Для --https нужен пакет cryptography: pip install cryptography. Запускаю по http.")
    procs.append(subprocess.Popen(app_cmd, cwd=ROOT, env=env))
    time.sleep(2)
    print(f"\nЦифровой механик: {scheme}://localhost:{args.port}   с телефона: {scheme}://{ip}:{args.port}\n"
          + ("Сертификат самоподписанный: в браузере телефона один раз нажмите «Дополнительно → Перейти на сайт».\n"
             if scheme == "https" else "")
          + "Остановка — Ctrl+C\n")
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
