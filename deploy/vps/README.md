# ERP na VPS Contabo — guia de operação

Produção: https://erp-vity-adv.benitessilva.com, numa VPS da Contabo (Ubuntu 24.04, região US-east).

| Peça | Onde |
| --- | --- |
| Código (branch `main`) | `/srv/erp/app` |
| Python (venv) | `/srv/erp/venv` |
| Variáveis do ERP | `/srv/erp/.env` (chmod 600, modelo em `env.producao.exemplo`) |
| Variáveis do WhatsApp | `/srv/erp/whatsapp.env` |
| ERP (Gunicorn, 127.0.0.1:8000) | `erp.service` (migrations no `ExecStartPre`) |
| WhatsApp por QR (porta 3000) | `erp-whatsapp.service`, publicado em `https://<domínio>/wa-gateway/` |
| Banco | PostgreSQL 18 na própria VPS, só em localhost |
| Publicações do DJEN | `erp-publicacoes.timer` (7h, 11h, 15h e 19h de Brasília) |
| Avisos aos clientes (WhatsApp) | `erp-avisos.timer` (a cada 30 min, dias úteis, 8h–19h; liga em Administração → WhatsApp → Avisos) |
| Backup | `erp-backup.timer` (3h de Brasília, 14 dias em `/srv/backups`) |
| Nginx + HTTPS | `/etc/nginx/sites-available/erp`, certificado do Let's Encrypt |

## Deploy

A cada push na `main`, depois dos testes, o GitHub Actions entra por SSH como `erp` e roda
`deploy.sh`, que:

1. faz um **backup do banco** (antes de qualquer mudança);
2. `git pull --ff-only`, instala as dependências e roda `collectstatic`;
3. reinicia o `erp`, que roda `migrate`, `setup_access_control` e `bootstrap_erp_users` ao subir;
4. se `deploy/whatsapp-qr` mudou, reinstala e reinicia o `erp-whatsapp`.

Se algo falhar, o deploy para e o GitHub mostra o erro. O backup do passo 1 fica em `/srv/backups`.

Deploy à mão: `ssh erp@IP 'bash /srv/erp/app/deploy/vps/deploy.sh'`

### Ligar o deploy automático (uma vez)

1. Crie uma chave só para o GitHub (na sua máquina):
   `ssh-keygen -t ed25519 -N '' -C github-actions-deploy -f deploy_key`
2. Na VPS, como root, autorize a chave no usuário erp:
   `cat deploy_key.pub >> /home/erp/.ssh/authorized_keys`
3. Teste: `ssh -i deploy_key erp@IP 'echo ok'`
4. Em GitHub → Settings → Secrets and variables → Actions, crie:
   - `VPS_HOST`: IP da VPS
   - `VPS_SSH_KEY`: conteúdo do arquivo `deploy_key` (a chave privada)
   - `VPS_KNOWN_HOSTS`: saída de `ssh-keyscan IP`
5. O `erp` precisa poder reiniciar o WhatsApp: a linha em `/etc/sudoers.d/erp-deploy` inclui
   `/bin/systemctl restart erp-whatsapp` (o `01-preparar-servidor.sh` já cria assim).

Sem os secrets, o job de deploy só avisa e não publica nada.

## Instalação (uma vez)
1. Como root: `bash 01-preparar-servidor.sh "SUA_CHAVE_SSH_PUBLICA"`.
   Em outro terminal, confirme `ssh root@IP` e `ssh erp@IP` com chave. Só então: `bash 02-endurecer-ssh.sh`
   (desliga a senha no SSH; o root continua entrando só com chave; desfaz sozinho em 3 min se não confirmado).
2. Como erp: crie `/srv/erp/.env` a partir de `env.producao.exemplo` (copie os valores do `.env`
   do servidor atual; `CONFIG_ENCRYPTION_KEY` tem que ser a mesma). `chmod 600 /srv/erp/.env`.
3. Como erp: `bash 03-instalar-app.sh`
4. Postgres 18, como root: `bash /srv/erp/app/deploy/vps/05-postgres-18.sh`. Depois, como erp, restaure
   o último backup: `set -a; . /srv/erp/.env; set +a; pg_restore --no-owner -d "$DATABASE_URL" ARQUIVO.dump`
5. Como erp: `bash /srv/erp/app/deploy/vps/deploy.sh` (collectstatic) — o restart falha até o passo 6.
6. Como root: `bash /srv/erp/app/deploy/vps/04-servicos.sh novo.erp-vity-adv.benitessilva.com`
   e, com o DNS apontado: `certbot --nginx -d novo.erp-vity-adv.benitessilva.com`
7. WhatsApp por QR, como root: `bash /srv/erp/app/deploy/vps/06-whatsapp.sh`

## Dia a dia
- Logs do app: `journalctl -u erp -f` · WhatsApp: `journalctl -u erp-whatsapp -f` · Nginx: `/var/log/nginx/` · Postgres: `journalctl -u postgresql`
- Rotina de publicações: `systemctl list-timers erp-publicacoes` · `journalctl -u erp-publicacoes`
- Avisos aos clientes: `journalctl -u erp-avisos` · rodar à mão: `sudo systemctl start erp-avisos`
  (instalar numa VPS já pronta, como root: `cp /srv/erp/app/deploy/vps/erp-avisos.* /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now erp-avisos.timer`)
- Backup manual: `cd /tmp && sudo -u erp bash /srv/erp/app/deploy/vps/backup.sh`
- Backup externo: `rclone config` (como erp) e crie um remoto chamado `backup` (B2, Drive, S3...).
  Sem ele, os backups ficam só na VPS.
- Restaurar: `pg_restore --clean --if-exists --no-owner -d "$DATABASE_URL" /srv/backups/ARQUIVO.dump`
  (apaga os dados atuais do banco local; faça um backup e pare o app antes: `sudo systemctl stop erp`).
- Certificado: renova sozinho (`systemctl list-timers certbot`); teste com `certbot renew --dry-run`.

## DJEN e DataJud
A VPS fica nos EUA e as APIs do CNJ só respondem a acessos do Brasil: o ponto de acesso
`deploy/djen-proxy` (Vercel, São Paulo) continua necessário (`DJEN_BASE_URL` e `DJEN_PROXY_TOKEN`).

## Acesso SSH
- Só com chave (senha desligada em `/etc/ssh/sshd_config.d/01-erp.conf`). O `root` entra com chave;
  o `erp` também, mas não tem senha e só pode rodar os `systemctl` liberados no sudoers.
- Chaves autorizadas: `/root/.ssh/authorized_keys` e `/home/erp/.ssh/authorized_keys`
  (a do GitHub Actions tem o comentário `github-actions-deploy-erp`).
- Emergência (chave perdida): console VNC no painel da Contabo, com a senha do root.
