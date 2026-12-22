#!/usr/bin/env bash
# Publica a versão atual da branch em uso (produção: main). Como usuário erp.
# O GitHub Actions chama este script por SSH depois que os testes passam na main.
set -euo pipefail
cd /srv/erp/app

# Backup ANTES de qualquer mudança: as migrations rodam quando o serviço reinicia.
bash /srv/erp/app/deploy/vps/backup.sh

anterior="$(git rev-parse HEAD)"
git pull --ff-only
/srv/erp/venv/bin/pip install -q -r requirements.txt
set -a; . /srv/erp/.env; set +a
/srv/erp/venv/bin/python manage.py collectstatic --no-input
sudo /bin/systemctl restart erp   # migrate roda no ExecStartPre

# WhatsApp por QR: só reinstala e reinicia quando a pasta dele mudou (reiniciar derruba a
# conexão por alguns segundos; a sessão fica no banco e ele reconecta sozinho).
if ! git diff --quiet "$anterior" HEAD -- deploy/whatsapp-qr ':!deploy/whatsapp-qr/*.md'; then
  (cd deploy/whatsapp-qr && npm ci --omit=dev --no-audit --no-fund)
  sudo -n /bin/systemctl restart erp-whatsapp \
    || echo "AVISO: reinicie o WhatsApp à mão (sudo systemctl restart erp-whatsapp); falta a permissão no sudoers."
fi

echo "Deploy concluído: $(git log -1 --oneline)"
