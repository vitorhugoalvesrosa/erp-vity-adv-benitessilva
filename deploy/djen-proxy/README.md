# Ponto de acesso ao DJEN no Brasil

A API pública do DJEN (`comunicaapi.pje.jus.br`) só atende conexões vindas do Brasil. O ERP roda
numa VPS nos EUA, fora do país, então a busca de processos por OAB passa por esta função, publicada na
Vercel na região de São Paulo (`gru1`). O plano gratuito da Vercel é suficiente.

## Publicar (uma vez)

1. Crie uma conta em https://vercel.com (pode entrar com o GitHub).
2. **Add New → Project**, escolha este repositório e, em **Root Directory**, informe `deploy/djen-proxy`.
3. Em **Environment Variables**, crie `PROXY_TOKEN` com uma senha longa e aleatória.
4. Clique em **Deploy**. Anote o endereço gerado, por exemplo `https://djen-proxy-xxxx.vercel.app`.

## Ligar ao ERP

Em Administração → Integrações e APIs → DJEN, ou no `/srv/erp/.env` da VPS, configure:

- `DJEN_BASE_URL` = `https://djen-proxy-xxxx.vercel.app/api/comunicacao`
- `DJEN_PROXY_TOKEN` = a mesma senha do `PROXY_TOKEN`

Se mudar o `.env`, reinicie o ERP (`sudo systemctl restart erp`). O botão **Buscar processos no DJEN** passa a funcionar.

A função só repassa consultas de comunicações (filtros de OAB, processo, tribunal e datas) e
recusa qualquer chamada sem o token.


## DataJud (andamento dos processos)

O mesmo projeto também atende o DataJud pela rota `/api/datajud` (a API do CNJ não responde a servidores fora do Brasil). Depois de atualizar o código, faça um novo deploy na Vercel. Nada mais precisa ser configurado: o ERP usa o endereço e o token do DJEN (Administração → Integrações e APIs → DJEN) e troca `/api/comunicacao` por `/api/datajud`. A rota só aceita a busca de um processo por número e exige o mesmo `PROXY_TOKEN`.
