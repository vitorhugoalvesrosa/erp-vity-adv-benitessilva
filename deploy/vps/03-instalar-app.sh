#!/usr/bin/env bash
# Como usuário erp. Antes, crie /srv/erp/.env (modelo: env.producao.exemplo).
set -euo pipefail
cd /srv/erp
[ -d app/.git ] || git clone -b deploy-vps https://github.com/vitorhugoalvesrosa/erp-vity-adv-benitessilva app
[ -f .env ] || { echo "Crie /srv/erp/.env primeiro"; exit 1; }
chmod 600 .env
python3.12 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r app/requirements.txt
echo "Agora: sudo bash app/deploy/vps/04-servicos.sh"
