#!/usr/bin/env bash
# Como root. Troca o Postgres 16 (vazio) pelo 18, igual ao Neon, mantendo o usuário 'erp' e a senha.
# ATENÇÃO: apaga o cluster 16, que só tem o banco vazio criado no passo 01.
set -euo pipefail
sudo -u postgres pg_dumpall -p 5432 --roles-only > /tmp/roles.sql
apt-get install -y -q postgresql-common
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
DEBIAN_FRONTEND=noninteractive apt-get install -y -q postgresql-18 postgresql-client-18
pg_lsclusters
pg_dropcluster --stop 16 main
pg_lsclusters | grep -q '^18 *main' && pg_dropcluster --stop 18 main
pg_createcluster 18 main --port 5432 --start
sudo -u postgres psql -q -f /tmp/roles.sql 2>&1 | grep -v 'already exists' || true
sudo -u postgres psql -qc "CREATE DATABASE erp_vity_adv OWNER erp"
rm -f /tmp/roles.sql
pg_lsclusters
sed -i 's/postgresql.service/postgresql.service/' /srv/erp/app/deploy/vps/erp.service
echo "Postgres 18 pronto. pg_dump: $(pg_dump --version)"
