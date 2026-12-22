#!/usr/bin/env bash
# Como root. Instala systemd (app + rotina de publicações) e Nginx. Uso: bash 04-servicos.sh DOMINIO
set -euo pipefail
DOMINIO="${1:?informe o domínio, ex.: novo.erp-vity-adv.benitessilva.com}"
D=/srv/erp/app/deploy/vps
cp $D/erp.service $D/erp-publicacoes.service $D/erp-publicacoes.timer $D/erp-backup.service $D/erp-backup.timer $D/erp-avisos.service $D/erp-avisos.timer /etc/systemd/system/
sed "s/__DOMINIO__/$DOMINIO/g" $D/nginx.conf > /etc/nginx/sites-available/erp
ln -sf /etc/nginx/sites-available/erp /etc/nginx/sites-enabled/erp
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
systemctl daemon-reload
systemctl enable --now erp erp-publicacoes.timer erp-backup.timer erp-avisos.timer
echo "Quando o DNS de $DOMINIO apontar para esta VPS: certbot --nginx -d $DOMINIO"
