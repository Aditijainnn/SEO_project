#!/usr/bin/env bash
# Provision RankSEO on a fresh Ubuntu 24.04 VPS: gunicorn + systemd + Nginx + Let's Encrypt.
# Run as root from the project directory:
#   DOMAIN=example.com EMAIL=you@example.com ANTHROPIC_API_KEY=sk-ant-... bash deploy/vps-setup.sh
set -euo pipefail

: "${DOMAIN:?Set DOMAIN}"
: "${EMAIL:?Set EMAIL for certificate notices}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR=/opt/rankseo
DATA_DIR=/var/lib/rankseo

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3-venv nginx certbot python3-certbot-nginx ufw rsync

id rankseo >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin rankseo
mkdir -p "$APP_DIR" "$DATA_DIR"
rsync -a --delete --exclude .venv --exclude data --exclude .git --exclude .env "$SRC/" "$APP_DIR/"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --no-cache-dir -r "$APP_DIR/requirements.txt"
chown -R rankseo:rankseo "$APP_DIR" "$DATA_DIR"

if [ ! -f /etc/rankseo.env ]; then
  umask 077
  cat > /etc/rankseo.env <<ENV
APP_ENV=production
SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
DATABASE_PATH=$DATA_DIR/rankseo.db
ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY:-}
ANTHROPIC_MODEL=${ANTHROPIC_MODEL:-claude-sonnet-5-5}
TRUST_PROXY_HOPS=1
ENV
  echo "Wrote /etc/rankseo.env (edit it to change settings, then: systemctl restart rankseo)"
fi

cp "$APP_DIR/deploy/rankseo.service" /etc/systemd/system/rankseo.service
sed "s/DOMAIN_PLACEHOLDER/$DOMAIN/g" "$APP_DIR/deploy/nginx.conf" > /etc/nginx/sites-available/rankseo
ln -sf /etc/nginx/sites-available/rankseo /etc/nginx/sites-enabled/rankseo
rm -f /etc/nginx/sites-enabled/default

systemctl daemon-reload
systemctl enable --now rankseo
nginx -t && systemctl reload nginx

ufw allow OpenSSH && ufw allow 'Nginx Full' && ufw --force enable

certbot --nginx -d "$DOMAIN" -d "www.$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect

echo "Done. Check: curl -s https://$DOMAIN/api/health"
