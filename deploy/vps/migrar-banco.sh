#!/usr/bin/env bash
# Como erp. Copia o banco do Neon para o Postgres local e compara as contagens.
# Uso: NEON_URL='postgres://...neon.tech/...?sslmode=require' bash migrar-banco.sh
# ATENÇÃO: --clean apaga e recria os objetos do banco LOCAL (o Neon não é alterado).
set -euo pipefail
: "${NEON_URL:?defina NEON_URL (connection string DIRETA, sem -pooler)}"
# Limpa o "Copy snippet" do Neon: tira "psql", aspas, espaços e channel_binding.
NEON_URL="${NEON_URL#psql }"; NEON_URL="$(printf '%s' "$NEON_URL" | tr -d "'\"[:space:]")"
NEON_URL="$(printf '%s' "$NEON_URL" | sed -E 's/[&?]channel_binding=[a-z]+//')"
case "$NEON_URL" in postgres*://*) ;; *) echo "Isso não parece uma connection string do Neon."; exit 1;; esac
case "$NEON_URL" in *-pooler*) echo "Use a conexão DIRETA (sem -pooler)."; exit 1;; esac
set -a; . /srv/erp/.env; set +a
ARQ=/srv/backups/neon-$(date +%F-%H%M).dump
pg_dump -Fc --no-owner --no-acl "$NEON_URL" -f "$ARQ"
pg_restore --clean --if-exists --no-owner --no-acl -d "$DATABASE_URL" "$ARQ"
Q="SELECT string_agg(format('SELECT %L t, count(*) n FROM %I.%I', table_name, table_schema, table_name), ' UNION ALL ') FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'"
contar(){ psql "$1" -Atc "$(psql "$1" -Atc "$Q") ORDER BY 1"; }
diff <(contar "$NEON_URL") <(contar "$DATABASE_URL") && echo "OK: todas as tabelas com a mesma contagem." || echo "ATENÇÃO: diferenças acima."
