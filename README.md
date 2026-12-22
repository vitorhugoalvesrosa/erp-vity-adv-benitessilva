# ERP Vity ADV

ERP Vity ADV é uma plataforma jurídica e comercial em Django, com API REST para CRM, jurídico, produtos e financeiro.

## Requisitos

- Python 3.11 ou superior
- PostgreSQL local ou uma URL de conexão PostgreSQL
- pip

## Configuração local

```bash
python -m venv .venv
source .venv/bin/activate  # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Para desenvolvimento local, mantenha `DEBUG=True` e configure `.env` com os dados do PostgreSQL local. Quando `DATABASE_URL` estiver vazia, a aplicação usa `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` e `DB_PORT`. Defina também uma `SECRET_KEY` própria para o ambiente. Em produção (`DEBUG=False`), `DATABASE_URL` é obrigatória.

```bash
python manage.py migrate
python manage.py setup_access_control
python manage.py create_erp_users
python manage.py runserver
```

Acesse `http://127.0.0.1:8000/` para entrar no sistema. O frontend inclui painel geral e operações de consulta, cadastro, edição e exclusão para CRM, produtos, pedidos e financeiro. Os perfis de gerente e operador usam essa interface conforme suas permissões.

No cadastro de produtos, marque **É um serviço (não controla estoque)** para que a quantidade não seja mantida e apareça como não controlada.

## Orçamentos e contratos

Cadastre o orçamento no módulo **Orçamentos**. Quando ele for aprovado (status **Ganha**), o sistema cria automaticamente o pedido de venda e os recebíveis conforme a condição comercial; o pedido fica vinculado ao orçamento. Em **Pedidos de venda**, use **Gerar contrato** para preparar a minuta do serviço. Um pedido pode ter apenas um contrato. Preencha o escopo, local, vigência, condições de pagamento e representante do cliente; na lista de contratos, use **PDF para impressão** para gerar o documento com os dados e o logo da empresa. A minuta inclui cláusulas comerciais, confidencialidade, proteção de dados, propriedade intelectual, rescisão, foro e campos de assinatura. É um modelo de partida, que deve ser revisado por assessoria jurídica antes da assinatura e adequado a cada operação.

O logo e as cores principais do sistema são configurados em **Administração → Empresa e integrações → Dados da empresa**. Envie um PNG, JPG ou WebP de até 2 MB; cores devem ser escolhidas nos seletores de cor.

O menu lateral pode ser recolhido e reaberto e lembra a preferência no navegador. A área **Administração**, visível somente para superusuários, reúne atalhos para usuários, grupos/permissões e todos os registros gerenciados pelo Django Admin. O Django Admin fica em `/admin/` e só pode ser acessado por uma conta superusuária (`admin`). O login e os recursos de negócio ficam no frontend próprio.

`create_erp_users` solicita senhas sem exibi-las, valida cada senha e cria ou atualiza as contas `admin`, `gerente` e `operador`. Use senhas fortes e exclusivas; elas não devem ser incluídas no repositório ou na documentação.

Na VPS, o comando interativo pode ser rodado direto: `ssh erp@IP`, `cd /srv/erp/app`, `set -a; . /srv/erp/.env; set +a` e `/srv/erp/venv/bin/python manage.py create_erp_users`. Como alternativa sem terminal, configure temporariamente `ERP_BOOTSTRAP_ADMIN_PASSWORD`, `ERP_BOOTSTRAP_GERENTE_PASSWORD` e `ERP_BOOTSTRAP_OPERADOR_PASSWORD` em `/srv/erp/.env` e reinicie o serviço (`sudo systemctl restart erp`). O deploy executa o bootstrap uma única vez após as migrations; quando o deploy concluir, remova essas três variáveis. A conclusão fica registrada no banco e reinícios seguintes não redefinem as senhas.

Se precisar redefinir a senha de `admin` depois do bootstrap, configure `ERP_BOOTSTRAP_ADMIN_PASSWORD` com a nova senha e `ERP_ADMIN_PASSWORD_RESET_TOKEN` com um token aleatório de pelo menos 32 caracteres. Após o deploy concluir, remova as duas variáveis. O token é registrado como usado e não redefinirá a senha novamente em reinícios.

## E-mail

Um superusuário pode cadastrar SMTP autenticado em **Administração → Empresa e integrações**. A senha é criptografada no banco e a conexão pode ser testada no Django Admin. Se não houver configuração salva, o sistema aceita as variáveis `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` e `DEFAULT_FROM_EMAIL`. Para Gmail ou Outlook, use uma senha de aplicativo quando exigida pelo provedor; nunca coloque credenciais no repositório. Use `EMAIL_USE_TLS=True` na porta 587 ou `EMAIL_USE_SSL=True` na porta 465, sem ativar as duas opções ao mesmo tempo.

Antes de salvar senhas SMTP ou certificado A1, configure `CONFIG_ENCRYPTION_KEY` em `/srv/erp/.env` na VPS e no `.env` local. Gere uma chave com `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. A chave não é armazenada no banco nem no repositório; guarde-a em local seguro e não a troque sem recriptografar os dados. O certificado `.pfx`/`.p12` e sua senha são validados e criptografados no banco, sem publicação em `/media/`.

O link **Esqueci minha senha** na tela de login envia um link de uso único para o endereço cadastrado no usuário. Administradores e gerentes também podem enviar comunicados aos usuários ativos com e-mail cadastrado pelo módulo **E-mails** no menu lateral. Cadastre e mantenha os endereços em Usuários no Django Admin.

## Perfis de acesso

- `admin`: superusuário com acesso total.
- `gerente`: acesso de leitura e escrita aos módulos do ERP e à API, sem acesso ao Django Admin.
- `operador`: somente leitura nos módulos de CRM, produtos e financeiro, sem permissões de escrita ou gestão de usuários.

Perfis do escritório (grupos em Administração → Grupos e permissões; atribua ao usuário no Django Admin), definidos em `core/access_control.py`:

| Perfil | Pode |
| --- | --- |
| Recepcionista | clientes e CRM (sem excluir), atendimentos, audiências e tarefas; vê processos; não vê financeiro nem honorários |
| Diretor comercial | CRM, produtos e financeiro completos (inclusive comissões); vê o jurídico |
| Assistente jurídica | jurídico e clientes (sem excluir); vê contas a receber |
| Advogado associado | jurídico (sem excluir), edita clientes, vê as comissões |

O deploy atualiza os grupos e suas permissões após aplicar as migrations.

## Aplicações

- `crm`: contas (leads, negociações e clientes) e propostas comerciais.
- `produtos`: catálogo, SKU, preços e quantidade em estoque.
- `financeiro`: pedidos de venda, contratos, contas a receber e pagamentos.
- `pdv`: tela independente de caixa, movimentações, vendas com pagamentos divididos e histórico persistido no ERP.
- `core`: frontend, autenticação, comunicação por e-mail e configuração do projeto Django em `erp_vity_adv`.

As alterações de esquema do banco estão registradas nas migrations de cada aplicação.

## Operação jurídica

O módulo `juridico` adiciona uma base própria para escritórios e operações jurídicas:

- cadastro de processos com número CNJ, tribunal, vara, área, responsável e valor da causa;
- movimentações processuais com origem manual ou integrada;
- prazos com responsável, vencimento e status;
- agenda e tarefas por processo;
- publicações e monitoramento de CPF, CNPJ ou OAB;
- indicadores de processos ativos, prazos abertos e publicações urgentes no painel.

A API jurídica está disponível em:

| Recurso | Endpoint |
| --- | --- |
| Processos | `/api/juridico/processos/` |
| Movimentações | `/api/juridico/movimentacoes/` |
| Prazos | `/api/juridico/prazos/` |
| Tarefas | `/api/juridico/tarefas/` |
| Publicações | `/api/juridico/publicacoes/` |

As APIs jurídicas usam autenticação JWT ou sessão, respeitam as permissões dos perfis e suportam busca, filtros e ordenação.

Exemplos:

- `/api/juridico/processos/?search=CNJ&status=ativo&area=civel`
- `/api/juridico/prazos/?vencidos=true&responsavel=1`
- `/api/juridico/tarefas/?status=pendente&prioridade=urgente`
- `/api/juridico/publicacoes/?urgente=true&processada=false`
- `/api/juridico/processos/resumo/`
- `POST /api/juridico/tarefas/ID/concluir/`
- `POST /api/juridico/publicacoes/ID/processar/`

O PDV abre em uma nova aba sem a navegação geral do ERP. A operação comercial não depende de cadastro fiscal nem de comunicação com a SEFAZ: ao concluir uma pré-venda, o sistema registra a venda no ERP, atualiza o estoque de mercadorias e o caixa para valores recebidos em dinheiro. Pix e cartões são lançamentos manuais; o sistema não processa transações. A emissão de documentos fiscais permanece pendente e nenhuma NFS-e ou NFC-e é enviada pelo PDV.

## API

Todas as rotas abaixo são prefixadas por `/api/` e exigem autenticação. Para obter tokens, envie `username` e `password` a `POST /api/auth/token/`; use o token de acesso no cabeçalho `Authorization: Bearer <access>`. Renove-o em `POST /api/auth/token/refresh/` e valide-o em `POST /api/auth/token/verify/`.

| Recurso | Endpoint |
| --- | --- |
| Contas e clientes | `/api/crm/contas/`, `/api/crm/clientes/` |
| Propostas | `/api/crm/propostas/` |
| Produtos | `/api/produtos/` |
| Pedidos de venda | `/api/financeiro/pedidos-venda/` |
| Contas a receber | `/api/financeiro/contas-receber/` |
| Pagamentos | `/api/financeiro/pagamentos/` |

Os recursos oferecem operações de listagem, consulta por ID, criação, atualização e exclusão. Os endpoints de autenticação aceitam JSON.

Configure `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` ou `FRONTEND_URL` no `.env` quando a aplicação for acessada por um frontend em outra origem.

## Atendimento WhatsApp

O ERP recebe e envia mensagens pelo número do escritório usando a **WhatsApp Cloud API** da Meta.

**Configuração** (superusuário): **Administração → WhatsApp** (`/administracao/whatsapp/`). Informe o ID do número de telefone, o ID da conta do WhatsApp Business (opcional, para listar modelos), o token permanente de um usuário do sistema e a chave secreta do app. Token e chave são criptografados com `CONFIG_ENCRYPTION_KEY`. A tela mostra a URL do webhook e o token de verificação para colar no painel da Meta (assine o campo `messages`), e tem o botão **Testar conexão**. O número usado na Cloud API deixa de funcionar no aplicativo WhatsApp do celular.

**Caixa de entrada** (`/whatsapp/`, menu CRM e vendas → Atendimento WhatsApp):

- toda mensagem que chega cria ou reutiliza a conversa e o lead (com o nome do perfil do WhatsApp), distribui o lead entre os vendedores e atualiza o score;
- a lista e a conversa se atualizam sozinhas a cada poucos segundos, com contador de não lidas no menu;
- texto, imagens, áudios, vídeos, documentos, localização e contatos recebidos; envio de texto e de arquivos (PDF, Word, Excel, imagens, áudio, vídeo, até 16 MB);
- status de envio (enviada, entregue, lida, falhou) e “visto” automático ao abrir a conversa;
- filtros: abertas, não lidas, aguardando equipe, minhas, com o bot, encerradas;
- ações: assumir, devolver ao bot, encerrar e reabrir.

**Bot**: com a IA conectada e o recurso “Atendimento inicial no WhatsApp” ligado, o bot conversa usando o histórico recente, coleta nome, PF/PJ, assunto e urgência, e passa para a equipe quando o cliente pede ou quando já tem os dados. Sem IA, envia a mensagem de boas-vindas e coloca a conversa na fila da equipe. O cliente pode chamar um atendente pelas palavras configuradas (ex.: “atendente”). Quando alguém da equipe responde, o bot para de responder aquele contato; ao encerrar a conversa, ele volta a atender se o cliente escrever de novo.

**Iniciar conversa** (`/whatsapp/nova/`): pelas regras da Meta, só é possível mandar texto livre até 24 h depois da última mensagem do cliente. Para chamar alguém pela primeira vez, ou depois desse prazo, envie um **modelo aprovado** no WhatsApp Manager, com as variáveis preenchidas.

**Áudio**: os áudios recebidos tocam direto na conversa (o player aceita avançar e voltar). Para responder por voz, use o botão de microfone ao lado de **Enviar**: grave, ouça antes se quiser e clique em **Enviar áudio**. A gravação (WebM, OGG ou M4A, conforme o navegador) é convertida no servidor para OGG/Opus e chega ao cliente como mensagem de voz, igual ao microfone do WhatsApp; o áudio enviado também fica para ouvir na conversa. Precisa do `ffmpeg` no servidor (`apt install ffmpeg`), do site em HTTPS e da permissão de microfone no navegador. Limite: 15 minutos por gravação.

**Avisos aos clientes** (`/whatsapp/avisos/`; configuração em Administração → WhatsApp → Avisos aos clientes): lembretes automáticos de audiência e atendimento, nova movimentação no processo, documento perto de vencer e parcela perto de vencer. Só recebe quem tem **“Aceita avisos pelo WhatsApp”** marcado no cadastro (a data da autorização fica registrada), e o cliente para de receber respondendo **SAIR**. Cada evento gera um aviso só; na hora de sair ele é conferido de novo (audiência remarcada ou cancelada, parcela paga, documento já substituído: o aviso é cancelado). Para o número não ser tratado como disparo em massa, os avisos saem em dias úteis, no horário configurado, com limite por dia, no máximo 10 por rodada e intervalo variável entre um e outro; por padrão cada aviso precisa ser aprovado na tela antes de sair (dá para editar o texto). Os textos são editáveis, com campos como `{nome}`, `{data}` e `{processo}`. A rotina roda pelo comando `python manage.py avisos_whatsapp` (na VPS, timer `erp-avisos`, a cada 30 min). Pela API oficial da Meta, aviso fora da janela de 24 h falha (exige modelo aprovado); pelo QR code não há essa restrição.

**Permissões**: ver conversas exige `crm.view_conversawhatsapp` (operador); responder exige `crm.change_conversawhatsapp` e iniciar exige `crm.add_conversawhatsapp` (gerente e administrador).

Webhook: `GET`/`POST /api/crm/whatsapp/webhook/` (a mesma URL valida e recebe). Eventos sem a assinatura `X-Hub-Signature-256` válida são recusados. Como alternativa à tela de configuração, valem as variáveis `WHATSAPP_PHONE_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` e `WHATSAPP_BUSINESS_ACCOUNT_ID`; `WHATSAPP_GRAPH_VERSION` define a versão da Graph API (padrão `v23.0`). As variáveis `AI_API_URL`, `AI_API_KEY` e `AI_MODEL` continuam aceitas como IA alternativa do bot.

## Inteligência artificial

Um superusuário conecta a conta de IA do escritório em **Administração → Inteligência artificial**. Provedores suportados:

- **Claude (Anthropic)** — chave em console.anthropic.com. Usa o SDK oficial; modelo padrão `claude-opus-5-5` (também disponíveis `claude-sonnet-5-5` e `claude-haiku-5-5`). Nos modelos que aceitam, o fallback do servidor refaz automaticamente um pedido recusado por engano.
- **OpenAI** — chave em platform.openai.com; informe o modelo liberado na conta.
- **Google Gemini** — chave no Google AI Studio, pelo endpoint compatível com OpenAI.

Assinaturas de chat (ChatGPT Plus, Claude Pro/Max, Gemini Advanced) não dão acesso por API: é preciso uma chave de API, cobrada por uso pelo provedor. A chave é criptografada com `CONFIG_ENCRYPTION_KEY` e nunca é exibida; o botão **Testar conexão** valida chave e modelo sem gerar texto.

Recursos (cada um pode ser ligado ou desligado na mesma tela):

- **Publicações**: resumo em linguagem simples, classificação do ato, urgência, providência e prazo sugeridos; cria a tarefa sugerida com um clique. API: `POST /api/juridico/publicacoes/{id}/analisar-ia/`.
- **Resumo do processo**: na ficha do processo (`/app/processos/{id}/ia/`), a partir de movimentações, prazos, tarefas, audiências e publicações.
- **Assistente jurídico** (`/assistente/`): conversa com contexto opcional de um processo.
- **Suporte do sistema**: a vity.IA responde dúvidas de uso (ver "Ajuda").
- **Atendimento inicial no WhatsApp**: bot que conversa com os leads e passa para a equipe (ver "Atendimento WhatsApp").

O **limite mensal de tokens** pausa a IA quando atingido. O ERP registra apenas o consumo (recurso, usuário, modelo e tokens), nunca o conteúdo enviado. Prazos sugeridos pela IA são estimativas: confira sempre a contagem em dias úteis.

## Ajuda (suporte do sistema)

A **vity.IA**, chatbot no canto inferior direito de todas as telas, responde as dúvidas da equipe sobre como usar o sistema. A conversa continua aberta ao trocar de tela (na mesma aba). As respostas vêm da base de artigos em `core/support.py` (um artigo por tela ou recurso, com o link para abri-la) e a central com todos os artigos fica em `/ajuda/`.

- Com a IA conectada e o recurso **Suporte do sistema** ligado em Administração → Inteligência artificial, o assistente responde com as palavras do usuário, usando somente os artigos. Ele recebe a pergunta, a tela atual e o perfil do usuário, nunca dados de clientes ou processos.
- Sem IA, a busca por palavras (sem diferenciar acentos) devolve os artigos mais próximos.
- Cada usuário vê só os artigos das telas a que tem acesso. O limite é de 30 perguntas a cada 10 minutos por usuário.
- Ao criar ou mudar uma tela, atualize o artigo correspondente em `core/support.py`. Um teste confere se todos os links dos artigos existem.
- **Base de conhecimento do escritório**: o administrador escreve artigos próprios em Administração → Suporte → Base de conhecimento; eles entram na busca e nas respostas da vity.IA.
- **Atendimento humano**: abaixo de cada resposta, “Não resolveu? Falar com um atendente” abre um chamado com a conversa e avisa os superusuários por e-mail. O usuário acompanha em `/ajuda/chamados/`; o administrador responde e muda o status ali.

## Peças, kanban, timesheet e atendimentos

- **Peças com IA** (`/pecas/`): petição inicial cível, reclamação trabalhista, contestação, réplica, especificação de provas, apelação, embargos de declaração, agravo de instrumento e outras. A minuta usa os fatos informados e os dados do processo vinculado, deixa marcadores como `[NOME DO AUTOR]` onde faltar informação, pode ser editada e baixada em `.docx` (Times New Roman 12, justificado, espaçamento 1,5).
- **Quadro de tarefas** (`/tarefas/quadro/`): arrastar e soltar e filtro Minhas/Todas. As colunas são personalizáveis em “Personalizar colunas” (nome, cor, ordem, status); “Restaurar layout padrão” volta para A fazer, Fazendo, Aguardando cliente/tribunal e Concluída.
- **Agenda** (`/agenda/`): audiências, prazos e tarefas por dia, semana ou mês, com filtro por tipo e “Só os meus”.
- **Consultas salvas do DJEN**: a busca por OAB guarda a íntegra de cada publicação; o número do processo abre a consulta dentro do ERP (`/app/djen/encontrados/`). Outros advogados citados nas mesmas publicações ficam listados; os já cadastrados como parceiros/associados são vinculados ao processo automaticamente.
- **Comissões de parceiros** (`/app/comissoes/`): percentual sobre a venda, pago só na entrada, entrada + parcelas ou a partir da primeira parcela. Ao marcar a parcela do cliente como paga, o ERP cria a conta a pagar da comissão (categoria Correspondentes e parceiros) com os dados bancários do parceiro; se a parcela voltar para em aberto, a comissão não paga é cancelada.
- **Documentos dos clientes**: em Clientes → Documentos e anexos, até 10 MB por arquivo, guardados no banco (assim entram no backup junto com o resto dos dados). Cada anexo tem tipo (RG/CNH, CPF/CNPJ, comprovante de residência, procuração, contrato de honorários etc., detectado pelo nome se não for escolhido), processo vinculado e validade. A página do cliente mostra o checklist dos documentos essenciais de PF/PJ e marca os vencidos ou a vencer em 30 dias. A central em **Jurídico → Documentos** (`/app/documentos/`) busca em todos os clientes e filtra por tipo e validade; a ficha do processo lista os documentos ligados a ele.
- **Importar clientes** (Clientes → Importar planilha, `/app/contas/importar/`): baixe a planilha modelo, preencha e envie (.xlsx ou .csv). O sistema mostra na tela o que será criado, o que já existe (pelo CPF/CNPJ) e as linhas com erro antes de gravar; opcionalmente atualiza os já cadastrados (só os campos preenchidos) e completa o endereço pelo CEP.
- **CEP**: nos cadastros de cliente e da empresa, ao digitar o CEP o endereço é preenchido pela base nacional (ViaCEP, com a BrasilAPI de reserva), consultada pelo servidor em `/cep/<cep>/` com cache.
- **Relatórios**: toda listagem e as telas de agenda, peças, assinaturas, processos do DJEN, contas a pagar, cobranças e documentos têm os botões **Relatório → Excel / PDF**, gerados com a mesma busca e os mesmos filtros da tela (na agenda, o período e os tipos escolhidos), totais dos valores e o logo da empresa. A ficha do processo tem **Ficha em PDF**: dados do processo, movimentações, prazos, audiências, tarefas, publicações, documentos, honorários, despesas e horas, conforme as permissões de quem gera.
- **Timesheet com cronômetro**: o botão "Timesheet" no topo conta o tempo mesmo trocando de página; ao parar, abre o lançamento de horas preenchido (e com o processo, se estiver numa ficha de processo).
- **Honorários** (fixo, mensal, êxito em %, por hora) e **despesas** por processo, com totais na ficha do processo.
- **Atendimentos**: registro de conversas com o cliente; "Converter em processo" abre o cadastro preenchido e vincula o atendimento.
- **Publicações**: tratar, descartar ou reabrir, com indicadores de não tratadas, urgentes, tratadas e descartadas no dia. Na publicação (ou na lista), **Nova tarefa** / **Novo prazo** abre o cadastro já preenchido com o processo, o responsável, o texto e a sugestão da IA (se houver); a tarefa/prazo fica ligada à publicação, a publicação sem processo passa a ser vinculada ao processo escolhido e pode ser marcada como tratada no mesmo passo.

## Integrações e APIs

Todas as conexões externas ficam em **Administração → Integrações e APIs** (`/administracao/integracoes/`), só para superusuários, com situação, passo a passo e "Testar conexão". As chaves são criptografadas com `CONFIG_ENCRYPTION_KEY` e nunca são exibidas.

| Integração | Para quê | Onde no código |
| --- | --- | --- |
| Banco e cobranças | boleto, Pix e cartão com baixa automática: Asaas, Banco Inter, Mercado Pago e Efí (várias contas ao mesmo tempo); qualquer outro banco por extrato OFX | `financeiro/bancos/`, `financeiro/cobranca.py`, `financeiro/conciliacao.py` |
| Autentique | o cliente assina PDFs pelo link, e-mail ou WhatsApp | `juridico/autentique.py`, `core/assinaturas_views.py` |
| Certificado A1 (ICP-Brasil) | o escritório assina PDFs (PAdES, conferível em validar.iti.gov.br) | `juridico/assinatura_icp.py` |
| DataJud (CNJ) | andamento de processos de qualquer tribunal, pelo número CNJ | `juridico/datajud.py` |
| DJEN | busca de processos por OAB | `juridico/djen.py` |
| WhatsApp, e-mail e IA | já existentes; agora também listados aqui | — |

### Cobrança bancária (vários bancos)

| Banco | Boleto | Pix | Cartão | Credenciais |
| --- | --- | --- | --- | --- |
| Asaas | sim | sim | até 21x | chave de API |
| Banco Inter | sim (com QR Pix) | sim | não | Client ID/Secret + certificado `.crt` e `.key` (mTLS) |
| Mercado Pago | sim | sim | link, até 12x | Access Token |
| Efí (Gerencianet) | sim (bolix) | sim | link | Client ID/Secret da API de Cobranças |
| Qualquer outro | — | — | — | extrato OFX (conciliação) |

- Conecte uma ou várias contas em Administração → Integrações e APIs → Banco e cobranças; uma é a padrão e cada cobrança escolhe a conta. A tela de emissão só mostra as formas que o banco escolhido aceita.
- Cada conta tem o próprio webhook `/app/cobrancas/webhook/<conta>/<token>/`. Avisos que não são assinados pelo banco (Inter, Mercado Pago, Efí) são confirmados consultando a API antes da baixa.
- Na baixa: parcela paga, pagamento registrado, tarifa em Contas a pagar e comissões geradas; estorno desfaz. `python manage.py sincronizar_cobrancas` consulta as cobranças em aberto, caso algum aviso se perca.
- **Conciliação OFX** (`/app/recebiveis/conciliacao/`): para bancos sem API, o extrato exportado do internet banking dá baixa nas parcelas de mesmo valor, com confirmação; cada crédito (FITID) só é usado uma vez.
- Para incluir outro banco, crie um provedor em `financeiro/bancos/` seguindo `base.Provedor` e registre em `financeiro/bancos/__init__.py`.
- Comece no ambiente de testes (sandbox) e troque para produção quando validar.

### Taxas do cartão

Tabela em Financeiro → Taxas do cartão (padrão: 1x 3,99%, 2x 5,99%, 3x 6,99%, 4x 7,89%, 5x 8,79%, 6x 9,59%, 7x 10,49%, 8x 11,49%, 9x 13,99%, 10x 14,99%). O simulador mostra quanto o escritório recebe e quanto cobrar para repassar a taxa; a cobrança no cartão usa a mesma tabela.

### DataJud e DJEN fora do Brasil

As APIs do CNJ não respondem a servidores de fora do país (a VPS da produção fica nos EUA). O ponto de acesso em `deploy/djen-proxy` (Vercel, região São Paulo) atende o DJEN (`/api/comunicacao`) e o DataJud (`/api/datajud`). `python manage.py sincronizar_datajud` atualiza os processos ativos.

### Jurisprudência

Jurídico → Jurisprudência monta a pesquisa nos sites oficiais de todos os tribunais (STF, STJ, TST, TSE, STM, 27 TJs, 6 TRFs, 24 TRTs) e no JusBrasil. Não há API pública única de jurisprudência.

## Roadmap (referência SisJud e Astrea)

Entregue: conexão de IA, análise de publicações, resumo de processos, assistente jurídico, peças com IA, audiências, "Resumo do dia", kanban, timesheet, honorários, despesas, atendimentos e triagem de publicações.

Próximas fases sugeridas:

1. **Tarefas e prazos**: tipo de prazo (fatal/interno/livre), contagem em dias úteis com feriados, recorrência, etiquetas e listas.
2. **Processos**: filtros rápidos (vencidos, hoje, semana, sem movimentação), fases processuais, apensos e subclientes.
3. **Captura automática**: publicações por OAB e importação via ComunicA/DataJud, com cadastro do caso a partir da publicação.
4. **Financeiro jurídico**: honorários, parcerias com percentual, boletos (Inter/Asaas), NFS-e e régua de cobrança.
5. **Documentos**: modelos com dados do caso, GED e assinatura digital.
6. **Gestão**: auditoria, permissões por usuário (financeiro, honorários, exclusão), 2FA, central de alertas, indicadores com gráficos e construtor de relatórios.
7. **Relacionamento**: cadastro completo de contatos (documentos, dados bancários e Pix), mesclagem de duplicados e portal do cliente.
8. **Faturamento**: faturas por cliente somando honorários, despesas e timesheet, com retenção de PCC/IRRF.

## Integrações judiciais

O cadastro jurídico já controla processos, movimentações, prazos, tarefas, publicações e audiências. O módulo de integrações permite cadastrar provedores por UF e tribunal e oferece sincronização via CNJ DataJud.

Para DataJud, cadastre a integração com o endpoint público do tribunal/segmento e configure `DATAJUD_API_KEY`. Nem todos os tribunais possuem API oficial pública com os mesmos dados e permissões; PJe, e-SAJ e Projudi podem exigir credenciamento ou adaptações por tribunal.

Os recursos judiciais estão disponíveis em `/api/juridico/audiencias/` e `/api/juridico/integracoes-tribunais/`.

## Ambientes: DEV e produção

Toda mudança passa primeiro pelo **ERP VITY ADV - DEV** e só depois chega aos escritórios.

| Ambiente | Branch | Servidor | Banco | Deploy |
| --- | --- | --- | --- | --- |
| DEV | `dev` | ambiente próprio, no repositório `erp-vity-adv-dev` | banco próprio do DEV | pelo repositório `erp-vity-adv-dev` |
| Produção | `main` | VPS da Contabo (https://erp-vity-adv.benitessilva.com) | PostgreSQL 18 na própria VPS | push na `main`, depois dos testes: o GitHub Actions roda `deploy/vps/deploy.sh` por SSH |

Fluxo: crie a mudança numa branch e abra o PR para a `dev`; com os testes passando, faça o merge e confira no DEV. Aprovada, abra o PR `dev` → `main`; o merge publica na produção para todos os escritórios.

Desde 22/12/2026 o banco de produção fica no PostgreSQL da VPS da Contabo.

O DEV usa `ERP_AMBIENTE=dev`, que mostra a faixa “AMBIENTE DEV” em todas as telas e o prefixo [DEV] no título, manda os e-mails para o log em vez de enviá-los e bloqueia o envio pelo WhatsApp (libere com `ERP_DEV_PERMITIR_ENVIOS=true`, de preferência com credenciais de teste). Use uma `CONFIG_ENCRYPTION_KEY` diferente da produção: assim as senhas e tokens copiados do banco de produção não funcionam no DEV.

## Deploy na VPS (produção)

A produção roda numa VPS da Contabo (Ubuntu 24.04): Gunicorn no serviço systemd `erp`, Nginx com HTTPS do Let's Encrypt, PostgreSQL 18 local, WhatsApp por QR no serviço `erp-whatsapp`, e timers para a rotina de publicações e o backup diário. Instalação, operação e restauração de backup estão em [`deploy/vps/README.md`](deploy/vps/README.md).

A cada push na `main`, depois dos testes, o GitHub Actions entra na VPS por SSH (usuário `erp`) e roda `deploy/vps/deploy.sh`: backup do banco, `git pull`, dependências, `collectstatic` e reinício do serviço, que aplica as migrations, atualiza os grupos de acesso e tenta o bootstrap único das contas antes de subir o Gunicorn.

As variáveis ficam em `/srv/erp/.env` (modelo em `deploy/vps/env.producao.exemplo`). Não publique arquivos `.env` ou credenciais.
