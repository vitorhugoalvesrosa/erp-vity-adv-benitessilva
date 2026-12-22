#!/usr/bin/env bash
# Como root, SÓ numa VPS nova. Troca o Postgres 16 (vazio, criado no passo 01) pelo 18,
# mantendo o usuário 'erp' e a senha.
# Proteção: se o Postgres 18 já existir, o script para sem mexer em nada (é onde ficam os dados).
set -euo pipefail
if pg_lsclusters --no-header 2>/dev/null | grep -q '^18 '; then
  echo "O Postgres 18 já existe nesta máquina. Nada foi alterado."; exit 1
fi
if sudo -u postgres psql -p 5432 -d erp_vity_adv -tAc "select count(*) from pg_tables where schemaname='public'" 2>/dev/null | grep -qv '^0$'; then
  echo "O banco erp_vity_adv do Postgres 16 tem tabelas. Nada foi alterado."; exit 1
fi
sudo -u postgres pg_dumpall -p 5432 --roles-only > /tmp/roles.sql
apt-get install -y -q postgresql-common
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
DEBIAN_FRONTEND=noninteractive apt-get install -y -q postgresql-18 postgresql-client-18
pg_lsclusters
pg_dropcluster --stop 16 main
pg_createcluster 18 main --port 5432 --start
sudo -u postgres psql -q -f /tmp/roles.sql 2>&1 | grep -v 'already exists' || true
sudo -u postgres psql -qc "CREATE DATABASE erp_vity_adv OWNER erp"
rm -f /tmp/roles.sql
pg_lsclusters
echo "Postgres 18 pronto. pg_dump: $(pg_dump --version)"
