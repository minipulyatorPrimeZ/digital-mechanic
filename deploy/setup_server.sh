#!/usr/bin/env bash
# Стенд «Цифровой механик» на чистом Ubuntu 22.04 / 24.04: Python-окружение, сервис systemd, https через Caddy.
# Запускается на сервере от root скриптом deploy/deploy.sh (или вручную): bash setup_server.sh [домен]
# Домен по умолчанию — <IP-с-дефисами>.sslip.io: сертификат Let's Encrypt без покупки домена.
# Повторный запуск обновляет код и перезапускает сервис; заявки, журнал и фото (var/) сохраняются.
set -euo pipefail
UP=/root/mechanic-upload          # сюда deploy.sh кладёт app.tar.gz, kb_data.zip, stand.env
APP=/opt/mechanic
DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  IP=$(curl -fsS -4 --max-time 10 https://api.ipify.org || hostname -I | awk '{print $1}')
  DOMAIN="$(echo "$IP" | tr . -).sslip.io"
fi
echo "== стенд: https://$DOMAIN"

export DEBIAN_FRONTEND=noninteractive
if ! command -v caddy >/dev/null || ! dpkg -s python3-venv python3-dev build-essential unzip ufw >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-pip python3-dev build-essential unzip curl ufw gnupg >/dev/null
  if ! command -v caddy >/dev/null; then
    apt-get install -y -qq caddy >/dev/null 2>&1 || {
      apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https >/dev/null
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
      apt-get update -qq && apt-get install -y -qq caddy >/dev/null
    }
  fi
fi

id mechanic >/dev/null 2>&1 || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin mechanic
mkdir -p "$APP"

echo "== код приложения"
tar -xzf "$UP/app.tar.gz" -C "$APP"
install -m 600 "$UP/stand.env" "$APP/.env"

echo "== Python-окружение (лёгкая установка: поиск BM25, без torch)"
[ -x "$APP/.venv/bin/python" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements-light.txt"

echo "== материалы задачи (по ссылке из .env) и база знаний"
cd "$APP"
KB_ARCHIVE="$UP/kb_data.zip" "$APP/.venv/bin/python" scripts/fetch_materials.py

chown -R mechanic:mechanic "$APP"

echo "== сервис"
install -m 644 "$APP/deploy/mechanic.service" /etc/systemd/system/mechanic.service
systemctl daemon-reload
systemctl enable --now mechanic >/dev/null 2>&1 || true
systemctl restart mechanic

echo "== https"
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
	encode gzip
	reverse_proxy 127.0.0.1:8000
}
EOF
systemctl enable --now caddy >/dev/null 2>&1 || true
systemctl reload caddy || systemctl restart caddy

ufw allow OpenSSH >/dev/null && ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw --force enable >/dev/null || true

for i in $(seq 1 60); do
  curl -fsS --max-time 3 http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS --max-time 5 http://127.0.0.1:8000/api/health && echo
echo "== готово: https://$DOMAIN"
