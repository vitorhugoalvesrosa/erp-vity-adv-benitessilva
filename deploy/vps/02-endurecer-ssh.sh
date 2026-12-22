#!/usr/bin/env bash
# Como root, SÓ depois de confirmar que "ssh erp@IP" com chave funciona.
set -euo pipefail
cat > /etc/ssh/sshd_config.d/99-erp.conf <<CONF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
CONF
sshd -t && systemctl reload ssh
echo "Login por senha e por root desativados."
