#!/usr/bin/env bash
# Como root. Sobe o serviço do WhatsApp por QR (deploy/whatsapp-qr) na VPS, em 127.0.0.1:3000,
# publicado em https://<dominio>/wa-gateway/ . Uso: bash 06-whatsapp.sh
set -euo pipefail
if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 22 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y -q nodejs
fi
cd /srv/erp/app/deploy/whatsapp-qr && sudo -u erp npm ci --omit=dev --no-audit --no-fund
if [ ! -f /srv/erp/whatsapp.env ]; then
  DB=$(grep ^DATABASE_URL= /srv/erp/.env | cut -d= -f2-)
  DOM=$(grep ^ERP_DOMINIO= /srv/erp/.env | cut -d= -f2-)
  cat > /srv/erp/whatsapp.env <<ENV
DATABASE_URL=$DB
PORT=3000
MANTER_ACORDADO=0
ERP_WEBHOOK_URL=https://$DOM/api/crm/whatsapp/qrcode/webhook/
# Cole abaixo o GATEWAY_TOKEN do Render (serviço whatsapp-qr-benitessilva -> Environment)
GATEWAY_TOKEN=
ENV
  chown erp:erp /srv/erp/whatsapp.env; chmod 600 /srv/erp/whatsapp.env
fi
cp /srv/erp/app/deploy/vps/erp-whatsapp.service /etc/systemd/system/
grep -q wa-gateway /etc/nginx/sites-available/erp || \
  sed -i '0,/location \/ {/s//location \/wa-gateway\/ {\n        proxy_pass http:\/\/127.0.0.1:3000\/;\n        proxy_set_header Host $host;\n        proxy_read_timeout 120s;\n        client_max_body_size 20m;\n    }\n\n    location \/ {/' /etc/nginx/sites-available/erp
nginx -t && systemctl reload nginx
systemctl daemon-reload && systemctl enable erp-whatsapp
echo "Pronto. Falta só colar o GATEWAY_TOKEN: nano /srv/erp/whatsapp.env"
