# ERP na VPS Contabo — guia de operação

## Instalação (uma vez)
1. Como root: `bash 01-preparar-servidor.sh "SUA_CHAVE_SSH_PUBLICA"`.
   Em outro terminal, confirme `ssh erp@IP`. Só então: `bash 02-endurecer-ssh.sh`.
2. Como erp: crie `/srv/erp/.env` a partir de `env.producao.exemplo` (valores do Render;
   `CONFIG_ENCRYPTION_KEY` tem que ser a mesma). `chmod 600 /srv/erp/.env`.
3. Como erp: `bash 03-instalar-app.sh`
4. Como erp: `NEON_URL='...' bash /srv/erp/app/deploy/vps/migrar-banco.sh`
5. Como erp: `bash /srv/erp/app/deploy/vps/deploy.sh` (collectstatic) — o restart falha até o passo 6.
6. Como root: `bash /srv/erp/app/deploy/vps/04-servicos.sh novo.erp-vity-adv.benitessilva.com`
   e, com o DNS apontado: `certbot --nginx -d novo.erp-vity-adv.benitessilva.com`

## Dia a dia
- Deploy: `ssh erp@IP /srv/erp/app/deploy/vps/deploy.sh`
- Logs do app: `journalctl -u erp -f` · Nginx: `/var/log/nginx/` · Postgres: `journalctl -u postgresql`
- Rotina de publicações: `systemctl list-timers erp-publicacoes` · `journalctl -u erp-publicacoes`
- Backup manual: `/srv/erp/app/deploy/vps/backup.sh` (diário às 3h, 14 dias em /srv/backups)
- Backup externo: `rclone config` e crie um remoto chamado `backup` (B2, Drive, S3...).
- Restaurar: `pg_restore --clean --if-exists --no-owner -d "$DATABASE_URL" /srv/backups/ARQUIVO.dump`
  (apaga os dados atuais do banco local; pare o app antes: `sudo systemctl stop erp`).
- Certificado: renova sozinho (`systemctl list-timers certbot`); teste com `certbot renew --dry-run`.
