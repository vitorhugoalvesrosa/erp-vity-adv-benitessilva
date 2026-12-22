# WhatsApp por QR code (aparelho conectado)

Liga o WhatsApp de um celular ao ERP do mesmo jeito que o WhatsApp Web: você lê um QR code e o
serviço passa a receber e enviar as mensagens daquele número. Não precisa de conta na Meta, de
modelos aprovados nem da regra das 24 horas da API oficial.

A API oficial continua disponível no ERP. Em **Administração → WhatsApp** você escolhe a forma de
conexão e pode voltar para a API oficial quando quiser.

## Antes de começar: riscos

- **Use um número dedicado**, não o principal do escritório. Os termos do WhatsApp não permitem
  clientes que não sejam os aplicativos oficiais. A Meta pode bloquear o número, principalmente se
  houver muitas mensagens automáticas ou denúncias de spam.
- O serviço usa a biblioteca [Baileys](https://github.com/WhiskeySockets/Baileys) (versão fixa no
  `package.json`). Quando o WhatsApp muda o protocolo, pode ser preciso atualizá-la.
- A sessão do WhatsApp fica guardada no banco (tabelas `wa_gateway_*`). Quem tem acesso ao banco
  consegue usar o número: mantenha o acesso restrito.

## Publicar na VPS (produção)

Na produção, o serviço roda na mesma VPS do ERP como `erp-whatsapp.service`, na porta 3000, e o
Nginx o publica em `https://<domínio do ERP>/wa-gateway/`. Instalação, como root:
`bash /srv/erp/app/deploy/vps/06-whatsapp.sh` (veja `deploy/vps/README.md`).

1. Em `/srv/erp/whatsapp.env`:
   - `DATABASE_URL`: o Postgres onde a sessão fica guardada. Pode ser o mesmo banco do ERP, já que
     as tabelas do serviço começam com `wa_gateway_`. **Use o banco do DEV para o serviço do DEV e
     o da produção para o da produção.** Nunca cruze os dois.
   - `GATEWAY_TOKEN`: uma senha longa e aleatória (24 caracteres ou mais). A tela do ERP sugere uma.
   - `ERP_WEBHOOK_URL`: o endereço mostrado na tela do ERP. Ele termina em `/api/crm/whatsapp/qrcode/webhook/`.
2. `systemctl restart erp-whatsapp`.
3. No ERP, em **Administração → WhatsApp**, escolha **Celular conectado por QR code**, informe o
   endereço `https://<domínio do ERP>/wa-gateway` e a mesma senha e salve.
4. Clique em **Gerar QR code**. No celular, abra **WhatsApp → Aparelhos conectados → Conectar um
   aparelho** e leia o código. Em alguns segundos aparece "Conectado".

O deploy (`deploy/vps/deploy.sh`) reinstala as dependências e reinicia o serviço quando esta pasta muda.

## Como fica no ar

- **Sem perder a conexão nos reinícios**: a sessão fica no Postgres, então, quando o serviço
  reinicia, ele reconecta sozinho, sem novo QR code.
- **Um serviço por sessão**: dois serviços usando a mesma sessão (por exemplo, um de teste e o da
  produção apontando para o mesmo banco) derrubam a conexão um do outro. Mantenha só um ligado.
- **Fila de entrega**: se o ERP estiver fora do ar ou reiniciando (num deploy, por exemplo), as mensagens ficam na tabela
  `wa_gateway_fila` e são reenviadas a cada 30 segundos, na ordem.
- O celular pode ficar desligado por alguns dias. Se passar umas duas semanas sem abrir o WhatsApp
  nele, o próprio WhatsApp desconecta os aparelhos conectados, e aí é preciso ler o QR de novo.

## O que é repassado ao ERP

- Mensagens de conversas individuais: texto, imagem, áudio, vídeo, documento, figurinha,
  localização, contato e reação. Grupos e status são ignorados.
- Status das mensagens enviadas: enviada, entregue e lida.
- Avisos de conexão (conectado, desconectado pelo celular, possível bloqueio).

As mensagens que você mandar pelo próprio celular não aparecem no ERP. Só aparece o que for enviado
pelo ERP.

## Rotas (para referência)

Todas, menos `/saude`, exigem `Authorization: Bearer <GATEWAY_TOKEN>`.

| Rota | O que faz |
| --- | --- |
| `GET /saude` | Responde `ok` (usado para manter acordado) |
| `GET /status` | `{status, qr, numero, nome, detalhe}`; `qr` é uma imagem `data:` |
| `POST /conectar` | Começa a conexão e gera o QR code (válido por 3 minutos) |
| `POST /desconectar` | Desconecta o celular e apaga a sessão |
| `POST /enviar` | `{telefone, texto}` ou `{telefone, arquivo (base64), mime, nome, tipo, texto}` |
| `POST /lida` | `{telefone, id}`: marca a mensagem como lida (✓✓ azul) |
| `GET /midia/<id>` | Baixa o arquivo de uma mensagem recebida |

## Testes

```bash
cd deploy/whatsapp-qr && npm ci && npm test
```
