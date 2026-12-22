#!/usr/bin/env bash
# Como root, SÓ depois de confirmar que "ssh root@IP" e "ssh erp@IP" entram COM CHAVE.
# - O root continua entrando, mas só com chave (o erp não tem senha e não consegue usar sudo).
# - O sshd usa o PRIMEIRO valor que encontra: o arquivo precisa vir antes do 50-cloud-init.conf,
#   que liga PasswordAuthentication. Por isso o nome começa com 01.
# - Se nada for confirmado em 3 minutos, a mudança se desfaz sozinha (proteção contra ficar trancado).
#   Teste em OUTRO terminal e, se entrar, rode: systemctl stop desfaz-ssh.timer
# Acesso de emergência: console VNC da Contabo, com a senha do root.
set -euo pipefail
cat > /etc/ssh/sshd_config.d/01-erp.conf <<CONF
# Endurecimento do SSH (sshd usa o PRIMEIRO valor: este arquivo precisa vir antes do 50-cloud-init.conf)
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
CONF
rm -f /etc/ssh/sshd_config.d/99-erp.conf
sshd -t
systemd-run --quiet --unit=desfaz-ssh --on-active=180 /bin/sh -c "rm -f /etc/ssh/sshd_config.d/01-erp.conf; systemctl reload ssh"
systemctl reload ssh
sshd -T | grep -E "^(permitrootlogin|passwordauthentication) "
echo "Aplicado. Teste em outro terminal e confirme com: systemctl stop desfaz-ssh.timer"
