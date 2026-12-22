#!/usr/bin/env bash
# Publica a versão atual da branch em uso. Como usuário erp.
set -euo pipefail
cd /srv/erp/app
git pull --ff-only
/srv/erp/venv/bin/pip install -q -r requirements.txt
set -a; . /srv/erp/.env; set +a
/srv/erp/venv/bin/python manage.py collectstatic --no-input
sudo /bin/systemctl restart erp   # migrate roda no ExecStartPre
echo "Deploy concluído: $(git log -1 --oneline)"
