#!/usr/bin/env bash
# Roda UMA vez, como root, na VPS nova (Ubuntu 24.04).
# Uso: bash 01-preparar-servidor.sh "ssh-ed25519 AAAA... sua-chave-publica"
set -euo pipefail
CHAVE="${1:?Passe sua chave SSH pública entre aspas}"

apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade
DEBIAN_FRONTEND=noninteractive apt-get -y install \
  python3.12 python3.12-venv python3-dev build-essential libpq-dev \
  postgresql-common nginx certbot python3-certbot-nginx \
  git ufw fail2ban rclone unattended-upgrades ffmpeg

# Usuário de trabalho
id erp &>/dev/null || adduser --disabled-password --gecos "" erp
usermod -aG sudo erp
install -d -m 700 -o erp -g erp /home/erp/.ssh
echo "$CHAVE" > /home/erp/.ssh/authorized_keys
chown erp:erp /home/erp/.ssh/authorized_keys; chmod 600 /home/erp/.ssh/authorized_keys
echo "erp ALL=(ALL) NOPASSWD: /bin/systemctl restart erp, /bin/systemctl reload nginx, /bin/systemctl restart erp-whatsapp" > /etc/sudoers.d/erp-deploy

# Firewall (SSH continua liberado antes de ligar)
ufw allow OpenSSH; ufw allow 'Nginx Full'; ufw --force enable
systemctl enable --now fail2ban

# Postgres só em localhost (padrão do Ubuntu); cria banco e usuário
read -rsp "Senha para o usuário 'erp' do Postgres: " PGPASS; echo
sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DO \$\$BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='erp') THEN
  CREATE ROLE erp LOGIN PASSWORD '$PGPASS'; END IF; END\$\$;
SELECT 'CREATE DATABASE erp_vity_adv OWNER erp' WHERE NOT EXISTS
  (SELECT FROM pg_database WHERE datname='erp_vity_adv')\gexec
SQL

install -d -o erp -g erp /srv/erp /srv/backups
echo
echo "Pronto. ANTES de fechar esta sessão, teste em OUTRO terminal: ssh erp@IP"
echo "Se entrar, rode: bash 02-endurecer-ssh.sh"
