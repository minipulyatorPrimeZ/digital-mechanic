#!/usr/bin/env bash
# Развёртывание стенда с этого компьютера (Git Bash): код из последнего коммита, архив базы знаний и .env стенда
# уходят на сервер по SSH, дальше deploy/setup_server.sh всё ставит и запускает.
#
#   bash deploy/deploy.sh root@<IP сервера> [домен]
#
# SSH-ключ: .secrets/stand_ed25519 (в git не входит). Ключ LLM берётся из локального .env и на экран не выводится.
# Материалы задачи сервер скачивает сам по MATERIALS_URL (ссылка из материалов задачи, задаётся в .env стенда).
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="${1:?укажите root@<IP сервера>}"
DOMAIN="${2:-}"
KEY=.secrets/stand_ed25519
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=.secrets/known_hosts)
SCP=(scp -i "$KEY" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=.secrets/known_hosts)
OUT=.tmp/deploy
mkdir -p "$OUT"

echo "== код: последний коммит $(git log --oneline -1)"
git archive --format=tar.gz -o "$OUT/app.tar.gz" HEAD

echo "== база знаний"
.venv/Scripts/python -X utf8 scripts/pack_kb.py "$OUT/kb_data.zip"

echo "== .env стенда"
FILES=("$OUT/app.tar.gz" "$OUT/kb_data.zip" "$OUT/stand.env" deploy/setup_server.sh)
{
  grep -E '^LLM_(BASE_URL|API_KEY|MODEL|FALLBACK_[A-Z_]+|PRICE_[A-Z_0-9]+)=' .env || true
  grep -E '^MATERIALS_URL=.' .env || true
  echo "RETRIEVAL_MODE=bm25"
  echo "RATE_LIMIT_PER_10MIN=${RATE_LIMIT_PER_10MIN:-40}"
} > "$OUT/stand.env"
grep -q '^LLM_API_KEY=.' "$OUT/stand.env" || { echo "в .env нет LLM_API_KEY"; exit 1; }
if ! grep -q '^MATERIALS_URL=.' "$OUT/stand.env"; then
  # ссылки на материалы задачи нет — передаём их с этого компьютера (PDF руководств и архив заглушек)
  echo "MATERIALS_URL не задан в .env — материалы задачи уйдут на сервер с этого компьютера"
  .venv/Scripts/python -X utf8 -c "
import json, zipfile, glob
ms = json.load(open('kb/manuals.json', encoding='utf-8'))
with zipfile.ZipFile('$OUT/materials.zip', 'w') as z:
    for m in ms: z.write('materials/' + m['file'], m['file'])
    for p in glob.glob('materials/neurodvs_hackathon_mock_*.zip'): z.write(p, p.split('/')[-1])
"
  echo "MATERIALS_DIR=/root/mechanic-upload/materials.zip" >> "$OUT/stand.env"
  FILES+=("$OUT/materials.zip")
fi

echo "== загрузка на $HOST"
"${SSH[@]}" "$HOST" "mkdir -p /root/mechanic-upload && chmod 700 /root/mechanic-upload"
"${SCP[@]}" "${FILES[@]}" "$HOST:/root/mechanic-upload/"
rm -f "$OUT/stand.env"

echo "== установка на сервере"
"${SSH[@]}" "$HOST" "bash /root/mechanic-upload/setup_server.sh $DOMAIN"
