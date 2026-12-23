"""Suporte do sistema: base de artigos de ajuda e o assistente que responde dúvidas de uso.

Com a IA conectada, a resposta é escrita pelo modelo a partir dos artigos abaixo (e só
deles). Sem IA, a busca por palavras devolve os artigos mais próximos da pergunta.
Nenhum dado do escritório (clientes, processos, valores) é enviado: só a pergunta, a
tela em que o usuário está e o perfil dele.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from django.urls import NoReverseMatch, reverse


@dataclass(frozen=True)
class Artigo:
    id: str
    titulo: str
    texto: str
    url_name: str = ""
    url_kwargs: dict = field(default_factory=dict)
    perm: str = ""
    superuser: bool = False
    palavras: str = ""

    def url(self):
        if not self.url_name:
            return ""
        try:
            return reverse(self.url_name, kwargs=self.url_kwargs or None)
        except NoReverseMatch:
            return ""

    def disponivel_para(self, user):
        if self.superuser:
            return user.is_superuser
        return not self.perm or user.has_perm(self.perm)


def _modulo(slug):
    return {"url_name": "record-list", "url_kwargs": {"module": slug}}


ARTIGOS = [
    Artigo(
        "primeiros-passos",
        "Primeiros passos no sistema",
        "A Visão geral mostra os números do escritório e o que vence hoje: audiências, tarefas e prazos. "
        "O menu lateral reúne os módulos; use “Buscar no menu” para achar uma tela pelo nome (Enter abre o "
        "primeiro resultado) e o botão de recolher para deixar só os ícones. O ícone de lua no topo alterna o "
        "tema claro e escuro. O botão “Timesheet” no topo inicia um cronômetro que continua contando ao trocar de "
        "página; ao parar, abre o lançamento de horas preenchido.",
        url_name="home",
        palavras="inicio começar menu buscar recolher tema escuro claro cronometro visao geral painel",
    ),
    Artigo(
        "senha",
        "Senha e acesso",
        "Na tela de entrada, use “Esqueci minha senha”: o sistema envia um link de uso único para o e-mail "
        "cadastrado no seu usuário (o e-mail do escritório precisa estar configurado). Se você não tem e-mail "
        "cadastrado ou não recebeu o link, peça ao administrador para redefinir a senha em Administração → "
        "Usuários. O que cada pessoa vê depende do perfil: administrador (tudo), gerente (lê e altera os "
        "módulos) e operador (só consulta).",
        palavras="senha esqueci login entrar acesso usuario perfil permissao bloqueado gerente operador administrador",
    ),
    Artigo(
        "clientes",
        "Cadastrar clientes",
        "Em Clientes, clique em “Novo cliente”. Escolha pessoa física ou jurídica: o formulário mostra só os "
        "campos daquele tipo (na PJ, inclui o representante legal). Informe o CEP para preencher o endereço "
        "automaticamente. A qualificação completa é usada nas procurações e declarações.",
        perm="crm.view_conta",
        palavras="cliente cadastro novo cpf cnpj pessoa fisica juridica cep endereco qualificacao representante",
        **_modulo("contas"),
    ),
    Artigo(
        "documentos-cliente",
        "Procuração e declaração do cliente",
        "Na lista de Clientes, abra “Documentos” do cliente. O sistema gera a procuração e a declaração de "
        "hipossuficiência já preenchidas com a qualificação, em PDF ou Word. Marque vários documentos para "
        "baixar todos de uma vez. Os textos-base são editados em Modelos de documentos.",
        perm="crm.view_conta",
        palavras="procuracao declaracao hipossuficiencia documento pdf word gerar baixar lote",
        **_modulo("contas"),
    ),
    Artigo(
        "modelos-documentos",
        "Modelos de documentos",
        "Em Modelos de documentos ficam os textos da procuração e da declaração (PF e PJ) com a redação do "
        "escritório. Edite o texto mantendo os campos de preenchimento; todos os documentos gerados a partir "
        "daí usam a nova redação.",
        perm="juridico.view_modelodocumento",
        palavras="modelo texto procuracao declaracao editar redacao",
        **_modulo("modelos-documentos"),
    ),
    Artigo(
        "processos",
        "Cadastrar e acompanhar processos",
        "Em Processos ficam os processos do ERP e os encontrados no DJEN pelas OABs dos advogados cadastrados, "
        "com o nome do advogado de cada um. Ao cadastrar a OAB de um advogado, o ERP busca sozinho os processos "
        "dele (último ano) e depois atualiza uma vez por dia. Use a pesquisa (número CNJ, parte, cliente, advogado, "
        "OAB, tribunal ou classe), os filtros e as abas Todos, No ERP, Encontrados no DJEN e Ignorados. Nos "
        "encontrados, “Ver publicações” mostra a íntegra, “Cadastrar” abre o processo preenchido e “Ignorar” tira "
        "da lista. “Ficha” abre o resumo do caso: movimentações, prazos, audiências, peças e honorários.",
        perm="juridico.view_processo",
        palavras="processo cnj cadastrar novo ficha caso movimentacao resumo tribunal vara pesquisar buscar "
        "djen oab advogado encontrados ignorar automatico",
        **_modulo("processos"),
    ),
    Artigo(
        "advogados-djen",
        "Advogados e busca de processos no DJEN",
        "Em Advogados, cadastre cada advogado com OAB e UF e marque se é principal, associado ou parceiro (com "
        "telefone, e-mail e dados bancários). Ao salvar a OAB, o ERP busca sozinho no DJEN os processos dele e "
        "eles aparecem na tela Processos, com o nome do advogado. Para buscar de novo, use “Buscar no DJEN” na "
        "tela Processos (um advogado ou todos). Em Advogados, “Processos” abre a tela Processos já filtrada pelo "
        "advogado. Os outros advogados citados nas publicações aparecem na consulta de cada processo; use "
        "“Cadastrar como parceiro” e, nas próximas buscas, eles também são vinculados.",
        perm="juridico.view_advogado",
        palavras="advogado oab djen buscar processos parceiro associado principal comunicacao diario consulta publicacao banco",
        **_modulo("advogados"),
    ),
    Artigo(
        "cobrancas",
        "Cobrança por boleto, Pix ou cartão (baixa automática)",
        "Em Financeiro → Contas a receber, clique em “Gerar cobrança” na parcela, escolha o banco (Asaas, Banco "
        "Inter, Mercado Pago ou Efí, conforme as contas conectadas) e a forma: boleto, Pix, cartão (com parcelas) ou "
        "deixar o cliente escolher. No cartão, a tabela mostra quanto você recebe e permite "
        "repassar a taxa ao cliente. Depois, copie o link, a linha digitável ou o Pix, ou use “Enviar pelo "
        "WhatsApp”. Quando o cliente paga, o banco avisa o sistema: a parcela fica paga, a tarifa do banco vai "
        "para Contas a pagar e as comissões dos parceiros são geradas. Acompanhe em Financeiro → Cobranças.",
        perm="financeiro.view_cobranca",
        palavras="boleto pix cartao cobranca cobrar banco asaas inter mercado pago efi baixa automatica link pagamento parcela",
        url_name="cobrancas",
    ),
    Artigo(
        "conciliacao-ofx",
        "Baixa pelo extrato bancário (OFX) — qualquer banco",
        "Para bancos sem integração (Itaú, Bradesco, Banco do Brasil, Caixa, Santander, Sicoob, Nubank…), exporte o "
        "extrato em OFX no internet banking e envie em Contas a receber → “Baixar pelo extrato (OFX)”. O sistema "
        "sugere a parcela em aberto de mesmo valor para cada crédito; confira e clique em “Confirmar baixas”. "
        "Créditos já usados não são baixados de novo.",
        perm="financeiro.change_contareceber",
        palavras="extrato ofx conciliacao conciliar baixa banco itau bradesco caixa santander sicoob nubank credito",
        url_name="conciliacao",
    ),
    Artigo(
        "taxas-cartao",
        "Taxas do cartão de crédito",
        "Em Financeiro → Taxas do cartão, veja o simulador: para cada parcelamento (1x a 10x), a taxa, quanto o "
        "escritório recebe e quanto cobrar para repassar a taxa ao cliente. “Editar taxas” altera a tabela.",
        perm="financeiro.view_taxacartao",
        palavras="taxa cartao credito juros parcelamento maquininha simulador repasse",
        url_name="simulador-cartao",
    ),
    Artigo(
        "assinaturas",
        "Assinar documentos (Autentique e certificado ICP-Brasil)",
        "Em Clientes → Documentos e anexos, clique em “Assinar” ao lado da procuração, declaração ou de um anexo "
        "PDF; em Contratos, use “Enviar para assinatura”. Na tela do documento: “Assinar com certificado A1” "
        "aplica a assinatura digital ICP-Brasil do escritório; em “Assinatura do cliente”, informe os signatários "
        "e envie pelo Autentique (e-mail, WhatsApp ou só o link). Quando todos assinam, baixe o PDF assinado. "
        "A lista completa fica em Jurídico → Assinaturas.",
        perm="juridico.view_documentoassinatura",
        palavras="assinar assinatura autentique certificado a1 icp brasil digital procuracao contrato documento",
        url_name="assinaturas",
    ),
    Artigo(
        "jurisprudencia",
        "Pesquisa de jurisprudência",
        "Em Jurídico → Jurisprudência, digite os termos e pesquise de uma vez no STF, STJ, TST, TSE, STM, em todos os "
        "Tribunais de Justiça, TRFs e TRTs, ou no JusBrasil. Cada link abre a busca no site do tribunal; “Abrir "
        "todos” abre o grupo inteiro em abas.",
        perm="juridico.view_processo",
        palavras="jurisprudencia julgado acordao sumula pesquisa tribunais stf stj tj trf trt",
        url_name="jurisprudencia",
    ),
    Artigo(
        "datajud",
        "Andamento pelo DataJud (todos os tribunais)",
        "Na ficha do processo, em Últimas movimentações, clique em “Atualizar pelo DataJud”. O sistema identifica o "
        "tribunal pelo número CNJ (qualquer TJ, TRF, TRT, TRE ou superior) e importa as movimentações novas. "
        "Processos em segredo de justiça não aparecem no DataJud.",
        perm="juridico.change_processo",
        palavras="datajud cnj andamento movimentacao atualizar processo tribunal brasil importar",
        **_modulo("processos"),
    ),
    Artigo(
        "integracoes",
        "Integrações e APIs",
        "Em Administração → Integrações e APIs ficam todas as conexões: banco e cobranças (Asaas), Autentique, "
        "certificado A1, DataJud, DJEN, WhatsApp, e-mail e IA. Cada uma mostra a situação, os passos para "
        "configurar e o botão “Testar conexão”.",
        superuser=True,
        palavras="integracao api chave token configurar asaas autentique datajud djen banco",
        url_name="integracoes",
    ),
    Artigo(
        "agenda",
        "Agenda do escritório",
        "Em Jurídico → Agenda ficam audiências, prazos e tarefas. A visão Lista mostra o que está em atraso, hoje, "
        "nos próximos 30 dias e as tarefas sem data, com pesquisa e o botão “Concluir”. Dia, Semana e Mês mostram "
        "o calendário; use as setas e “Hoje” para navegar. Os filtros mostram só um tipo e “Só os meus”, apenas os "
        "seus. Os botões “+ Audiência”, “+ Prazo” e “+ Tarefa” cadastram, e “Quadro de tarefas” abre o quadro.",
        palavras="agenda calendario dia semana mes lista pendencias atraso audiencia prazo tarefa compromisso concluir",
        url_name="agenda",
    ),
    Artigo(
        "comissoes",
        "Comissão de parceiros e associados",
        "Em Financeiro → Comissões de parceiros, ligue o parceiro a uma venda (pedido) e informe o percentual e "
        "sobre o que ele recebe: só na entrada, entrada + parcelas, ou a partir da primeira parcela. A entrada é a "
        "parcela com vencimento mais antigo em Contas a receber. Ao marcar uma parcela do cliente como paga, o "
        "sistema cria a conta a pagar da comissão com os dados bancários do parceiro; se a parcela voltar para "
        "em aberto, a comissão ainda não paga é cancelada.",
        perm="financeiro.view_comissaoparceiro",
        palavras="comissao parceiro associado porcentagem percentual entrada parcela pagar repasse",
        **_modulo("comissoes"),
    ),
    Artigo(
        "anexos-cliente",
        "Anexos do cliente",
        "Em Clientes, clique em “Documentos e anexos” na linha do cliente. Na seção Anexos, escolha um ou vários "
        "arquivos (até 10 MB cada), escreva uma descrição se quiser e clique em “Anexar”. Depois é só abrir, baixar "
        "ou excluir. A mesma tela gera a procuração e as declarações já preenchidas.",
        perm="crm.view_anexocliente",
        palavras="anexo anexar arquivo documento rg cpf comprovante upload cliente",
        **_modulo("contas"),
    ),
    Artigo(
        "kanban-personalizar",
        "Personalizar o quadro de tarefas",
        "No Quadro de tarefas, clique em “Personalizar colunas” para criar, renomear, reordenar, pintar ou "
        "desativar colunas. Cada coluna corresponde a um status (a fazer, em andamento ou concluída). “Restaurar "
        "layout padrão” volta para A fazer, Fazendo, Aguardando cliente/tribunal e Concluída.",
        perm="juridico.change_colunakanban",
        palavras="kanban quadro coluna personalizar layout padrao cor tarefa",
        url_name="kanban",
    ),
    Artigo(
        "atendimento-humano",
        "Falar com um atendente",
        "Se a vity.IA não resolver, clique em “Não resolveu? Falar com um atendente” embaixo da resposta e conte "
        "o que precisa. Isso abre um chamado com a conversa para a equipe de suporte. Acompanhe a resposta em "
        "Ajuda → Meus chamados.",
        palavras="atendente humano suporte chamado ajuda pessoa falar contato",
        url_name="ajuda-chamados",
    ),
    Artigo(
        "prazos",
        "Prazos",
        "Os prazos ficam na Agenda. Use “+ Prazo” para cadastrar com processo, responsável e vencimento. Na visão "
        "Lista, os vencidos aparecem em “Em atraso”; clique em “Concluir” quando cumprir. Prazos sugeridos pela IA "
        "a partir de publicações são estimativas: confira sempre a contagem em dias úteis.",
        perm="juridico.view_prazo",
        palavras="prazo vencimento vencido dias uteis contagem fatal concluir",
        url_name="agenda",
    ),
    Artigo(
        "tarefas",
        "Tarefas e quadro",
        "As tarefas ficam na Agenda. Use “+ Tarefa” para cadastrar com responsável, prioridade e vencimento; na "
        "visão Lista, “Concluir” encerra a tarefa. “Quadro de tarefas” mostra as colunas A fazer, Fazendo e "
        "Concluída para arrastar os cartões. Em “Repetir”, escolha Todos os dias úteis (seg. a sex.), Toda semana "
        "ou Todo mês: ao concluir, a próxima da série é criada sozinha. Use “Repetir até” para encerrar a série.",
        perm="juridico.view_tarefa",
        palavras="tarefa agenda quadro kanban arrastar fazer fazendo concluida prioridade repetir recorrente "
        "semanal mensal diaria dias uteis rotina",
        url_name="agenda",
    ),
    Artigo(
        "audiencias",
        "Audiências e atendimentos",
        "Em Audiências, use “Nova audiência” ou “Novo atendimento” e escolha a modalidade: Presencial (informe "
        "endereço/sala) ou Videoconferência (cole o link da sala). Audiência exige processo; atendimento pode ser "
        "só com o cliente. Os de hoje e amanhã aparecem na Visão geral, com o botão “Entrar na sala” quando há link.",
        perm="juridico.view_audiencia",
        palavras="audiencia atendimento data hora conciliacao instrucao link virtual video videoconferencia "
        "presencial reuniao zoom teams meet",
        **_modulo("audiencias"),
    ),
    Artigo(
        "publicacoes",
        "Publicações",
        "Em Publicações, as publicações ficam salvas e separadas nas abas Não tratadas, Tratadas, Descartadas e "
        "Todas, agrupadas por data. As buscas no DJEN (tela de Advogados) gravam cada publicação nova na fila, "
        "sem duplicar. Abra a publicação (Acessar publicação), adicione o prazo (em dias úteis) ou a tarefa, e "
        "clique em Concluir: ela passa para Tratadas. Também dá para concluir ou descartar várias de uma vez "
        "marcando as caixas, e reabrir se precisar.",
        perm="juridico.view_publicacao",
        palavras="publicacao intimacao diario tratar tratada nao tratada concluir descartar reabrir analisar ia "
        "urgente radar djen prazo lote",
        **_modulo("publicacoes"),
    ),
    Artigo(
        "atendimentos",
        "Atendimentos",
        "Em Atendimentos, registre as conversas com clientes. Quando o caso virar processo, use “Converter em "
        "processo”: o cadastro abre preenchido e o atendimento fica vinculado.",
        perm="juridico.view_atendimento",
        palavras="atendimento consulta conversa converter processo reuniao",
        **_modulo("atendimentos"),
    ),
    Artigo(
        "pecas",
        "Peças com IA",
        "Em Peças com IA, clique em “Nova peça”, escolha o tipo (petição inicial, contestação, réplica, apelação, "
        "embargos, agravo e outras), vincule o processo e descreva os fatos. A minuta usa os dados do processo e "
        "deixa marcadores como [NOME DO AUTOR] onde faltar informação. Revise, edite e baixe em Word.",
        perm="juridico.view_pecajuridica",
        palavras="peca peticao contestacao replica apelacao embargos agravo minuta word docx ia gerar",
        url_name="pecas",
    ),
    Artigo(
        "assistente",
        "Assistente jurídico com IA",
        "O Assistente IA responde dúvidas jurídicas, faz rascunhos e analisa um processo escolhido como "
        "contexto. Revise sempre a resposta antes de usar. Para dúvidas sobre como usar o sistema, pergunte à "
        "vity.IA.",
        perm="juridico.change_processo",
        palavras="assistente ia juridico duvida rascunho analise",
        url_name="ai-assistant",
    ),
    Artigo(
        "whatsapp",
        "Atendimento pelo WhatsApp",
        "Em Atendimento WhatsApp chegam todas as mensagens do número do escritório. O bot faz o primeiro "
        "atendimento; clique em “Assumir conversa” para responder (ao responder, o bot para). “Devolver ao bot” "
        "religa o atendimento automático e “Encerrar” fecha a conversa. As conversas encerradas ficam na aba "
        "“Encerradas” para consulta (com busca no texto das mensagens e exportação em PDF) e voltam para “Em "
        "andamento” se o cliente escrever de novo. Quando um cliente liga, aparece um aviso em qualquer tela do "
        "ERP e a ligação fica registrada na conversa; o botão “Ligar” abre o WhatsApp do computador ou registra "
        "uma ligação feita pelo celular. O número pode ser conectado de duas "
        "formas, em Administração → WhatsApp: lendo um QR code com o celular (como no WhatsApp Web), em que "
        "“Nova conversa” e as respostas funcionam a qualquer momento; ou pela API oficial da Meta, em que para "
        "chamar alguém pela primeira vez ou depois de 24 h sem resposta do cliente é preciso um modelo aprovado.",
        perm="crm.view_conversawhatsapp",
        palavras="whatsapp mensagem conversa bot assumir devolver encerrar modelo 24 horas janela enviar arquivo "
        "qr code qrcode celular conectar aparelho conectado encerradas historico ligacao ligar chamada",
        url_name="whatsapp-inbox",
    ),
    Artigo(
        "contas-receber",
        "Contas a receber",
        "Em Contas a receber ficam as parcelas a receber dos clientes, com vencimento e status (pendente, pago, "
        "atrasado). Orçamentos ganhos geram as parcelas automaticamente conforme a condição de pagamento.",
        perm="financeiro.view_contareceber",
        palavras="receber recebivel parcela cliente pagamento atrasado boleto",
        **_modulo("recebiveis"),
    ),
    Artigo(
        "contas-pagar",
        "Contas a pagar",
        "Em Contas a pagar, cadastre aluguel, folha, fornecedores, custas e impostos com favorecido, categoria, "
        "valor e vencimento. Use “Repetir mensalmente” para criar a conta dos próximos meses de uma vez. Na "
        "lista, “Pagar” registra a data, o valor pago (com juros ou desconto) e a forma; “Desfazer pagamento” "
        "volta a conta para em aberto. Os indicadores mostram em aberto, atrasadas, próximos 7 dias e pagas no mês.",
        perm="financeiro.view_contapagar",
        palavras="pagar conta despesa fornecedor aluguel boleto vencimento atrasada repetir mensal pagamento",
        url_name="contas-pagar",
    ),
    Artigo(
        "controle-financeiro",
        "Controle financeiro (livro caixa)",
        "Em Controle financeiro, registre as entradas e saídas do escritório no formato da planilha, com "
        "categoria (Entrada = CR, Saída = CP). A tela mostra totais, saldo e resumo por categoria, e permite "
        "importar e exportar o arquivo .xlsx no mesmo formato. As categorias são mantidas em Categorias.",
        perm="financeiro.view_lancamento",
        palavras="controle financeiro livro caixa lancamento entrada saida saldo planilha excel xlsx importar exportar categoria cr cp",
        url_name="lancamentos",
    ),
    Artigo(
        "honorarios-despesas-timesheet",
        "Honorários, despesas e timesheet",
        "Honorários registra valores fixos, mensais, por êxito (%) ou por hora, vinculados ao processo. Despesas "
        "guarda custas, diligências e deslocamentos do processo, a reembolsar ou não. Timesheet registra as horas "
        "trabalhadas; use o cronômetro do topo para lançar o tempo automaticamente. Os totais aparecem na ficha "
        "do processo.",
        perm="juridico.view_honorario",
        palavras="honorario exito hora despesa custas reembolso timesheet horas cronometro faturar",
        **_modulo("honorarios"),
    ),
    Artigo(
        "orcamentos-contratos",
        "Orçamentos, pedidos e contratos",
        "Em Orçamentos, cadastre a proposta do cliente. Ao mudar o status para Ganha, o sistema cria o pedido "
        "de venda e as parcelas em Contas a receber. Em Pedidos de venda, use “Gerar contrato” para preparar a "
        "minuta; na lista de contratos, “PDF para impressão” gera o documento com o logo do escritório.",
        perm="crm.view_proposta",
        palavras="orcamento proposta ganha pedido venda contrato minuta pdf imprimir",
        **_modulo("propostas"),
    ),
    Artigo(
        "pdv",
        "Ponto de venda",
        "O Ponto de venda abre em outra aba: abra o caixa, registre vendas com pagamentos divididos e feche o "
        "caixa no fim do dia. Pix e cartões são lançamentos manuais; o sistema não processa transações nem emite "
        "nota fiscal.",
        perm="pdv.view_sale",
        palavras="pdv ponto venda caixa abrir fechar venda",
        url_name="pdv:terminal",
    ),
    Artigo(
        "emails",
        "Enviar comunicados por e-mail",
        "Em E-mails, administradores e gerentes enviam comunicados para os usuários ativos que têm e-mail "
        "cadastrado. O envio usa o e-mail configurado em Administração → E-mail (SMTP).",
        perm="auth.change_user",
        palavras="email comunicado enviar aviso equipe",
        url_name="send-email-notice",
    ),
    Artigo(
        "identidade-visual",
        "Logo, cores e fonte do sistema",
        "Em Administração → Identidade visual, envie o logo (PNG, JPG ou WebP até 2 MB) e defina a cor principal "
        "(botões e links), a do menu lateral e a de destaque. Digite o código em hexadecimal (#062D4F) ou RGB "
        "(6, 45, 79), ou escolha na paleta. Em “Fonte dos títulos”, escolha a padrão ou a clássica (Cinzel).",
        superuser=True,
        palavras="logo cor cores marca identidade visual fonte rgb hexadecimal menu tela entrada",
        url_name="visual-identity",
    ),
    Artigo(
        "dados-empresa",
        "Dados da empresa, e-mail e certificado",
        "Em Administração → Empresa e integrações: Dados da empresa (razão social, CNPJ, endereço, usados em "
        "contratos e documentos); E-mail (SMTP) com “Testar conexão” e atalhos para Gmail e Outlook (use senha de "
        "app); Certificado A1 (.pfx ou .p12), que avisa quando está perto de vencer.",
        superuser=True,
        palavras="empresa cnpj razao social endereco smtp email gmail outlook senha app certificado a1 pfx",
        url_name="company-data",
    ),
    Artigo(
        "configurar-ia",
        "Conectar a inteligência artificial",
        "Em Administração → Inteligência artificial, escolha o provedor (Claude, OpenAI ou Gemini), cole a chave "
        "de API e clique em “Testar conexão”. Ligue ou desligue cada recurso e defina um limite mensal de tokens. "
        "Assinaturas de chat (ChatGPT Plus, Claude Pro) não dão acesso por API.",
        superuser=True,
        palavras="ia inteligencia artificial chave api claude openai gemini token limite conectar",
        url_name="ai-settings",
    ),
    Artigo(
        "configurar-whatsapp",
        "Conectar o WhatsApp",
        "Em Administração → WhatsApp, informe o ID do número, o token permanente e a chave secreta do app da "
        "Meta; copie a URL do webhook e o token de verificação para o painel da Meta e assine “messages”. Depois "
        "use “Testar conexão”. Ali também ficam as instruções do bot e as mensagens de boas-vindas e de "
        "transferência.",
        superuser=True,
        palavras="configurar whatsapp meta token webhook numero bot conectar",
        url_name="whatsapp-settings",
    ),
    Artigo(
        "usuarios",
        "Usuários e permissões",
        "Em Administração → Acessos e permissões, o administrador cria usuários, redefine senhas e escolhe o "
        "perfil de cada um: Administrador, Gerente, Operador, Recepcionista, Diretor comercial, Assistente "
        "jurídica ou Advogado associado. As permissões de cada perfil são atualizadas a cada deploy.",
        superuser=True,
        palavras="usuario novo criar senha redefinir grupo permissao acesso perfil",
        url_name="admin-settings",
    ),
]

_POR_ID = {artigo.id: artigo for artigo in ARTIGOS}
STOPWORDS = set(
    "a o e de da do das dos em no na nos nas um uma para por com como que qual quais onde quando eu meu minha "
    "se ao os as é ou mais posso faco fazer consigo tem ter esta isso esse essa sistema tela".split()
)


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(ch for ch in texto if not unicodedata.combining(ch))


def _termos(texto):
    return [t for t in re.findall(r"[a-z0-9]+", _normalizar(texto)) if len(t) > 1 and t not in STOPWORDS]


def artigos_do_escritorio():
    """Artigos escritos pelo escritório em Administração → Base de conhecimento."""
    from .models import ArtigoAjuda

    try:
        return [
            Artigo(f"kb-{a.pk}", a.titulo, a.texto, palavras=a.palavras)
            for a in ArtigoAjuda.objects.filter(ativo=True)
        ]
    except Exception:  # noqa: BLE001 - tabela ainda não migrada não pode derrubar a ajuda
        return []


def todos_os_artigos():
    return [*ARTIGOS, *artigos_do_escritorio()]


def artigos_para(user):
    return [artigo for artigo in todos_os_artigos() if artigo.disponivel_para(user)]


def buscar_artigos(pergunta, user, limite=3):
    """Busca por palavras (sem acento): título e palavras-chave pesam mais que o texto."""
    termos = _termos(pergunta)
    if not termos:
        return []
    resultados = []
    for artigo in artigos_para(user):
        titulo = _normalizar(artigo.titulo)
        chaves = _normalizar(artigo.palavras)
        corpo = _normalizar(artigo.texto)
        pontos = 0
        for termo in termos:
            raiz = termo[:5] if len(termo) > 5 else termo
            if raiz in titulo:
                pontos += 3
            if raiz in chaves:
                pontos += 2
            elif raiz in corpo:
                pontos += 1
        if pontos:
            resultados.append((pontos, artigo))
    resultados.sort(key=lambda item: -item[0])
    return [artigo for _, artigo in resultados[:limite]]


def artigo_por_id(artigo_id):
    if artigo_id in _POR_ID:
        return _POR_ID[artigo_id]
    return next((a for a in artigos_do_escritorio() if a.id == artigo_id), None)


def perfil_do_usuario(user):
    if user.is_superuser:
        return "Administrador"
    if user.has_perm("auth.change_user"):
        return "Gerente"
    return "Operador"


SUPORTE_SYSTEM = (
    "Você é a vity.IA, assistente de suporte do sistema de gestão do escritório (um ERP jurídico). Ajude a equipe a USAR o "
    "sistema: onde fica cada tela, como cadastrar, como resolver um problema de uso. Responda em português, "
    "em no máximo 6 frases ou uma lista curta de passos, citando os nomes de menus e botões entre aspas. "
    "Baseie-se SOMENTE nos artigos fornecidos; se a resposta não estiver neles, diga que não encontrou e "
    "sugira o botão “Falar com um atendente”, logo abaixo da resposta. Não invente telas, botões ou recursos. Não dê "
    "orientação jurídica (para isso existe o Assistente IA). Se o usuário não tiver acesso a uma tela, diga "
    "que ele precisa pedir a permissão ao administrador. Em `artigos`, liste os ids dos artigos usados "
    "(no máximo 3)."
)
SUPORTE_SCHEMA = {
    "type": "object",
    "properties": {
        "resposta": {"type": "string"},
        "artigos": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["resposta", "artigos"],
    "additionalProperties": False,
}


def _base_para_ia(user):
    blocos = []
    for artigo in todos_os_artigos():
        acesso = "sim" if artigo.disponivel_para(user) else "não (pedir ao administrador)"
        blocos.append(f'<artigo id="{artigo.id}" titulo="{artigo.titulo}" usuario_tem_acesso="{acesso}">\n{artigo.texto}\n</artigo>')
    return "\n".join(blocos)


def responder(pergunta, user, *, pagina="", historico=None):
    """Retorna {"resposta": str, "artigos": [Artigo], "origem": "ia" | "artigos"}."""
    from .ai import AIError, feature_enabled, generate
    from .models import AIUsageLog

    if feature_enabled(AIUsageLog.Feature.SUPPORT):
        system = (
            f"{SUPORTE_SYSTEM}\n\nPerfil do usuário: {perfil_do_usuario(user)}. "
            f"Tela em que ele está: {pagina or 'não informada'}.\n\nArtigos de ajuda:\n{_base_para_ia(user)}"
        )
        try:
            resultado = generate(
                AIUsageLog.Feature.SUPPORT,
                pergunta,
                system=system,
                user=user,
                history=historico,
                json_schema=SUPORTE_SCHEMA,
                max_tokens=2000,
                effort="low",
            )
        except AIError:
            pass
        else:
            data = resultado.data or {}
            texto = (data.get("resposta") or "").strip()
            if texto:
                artigos = [
                    artigo
                    for artigo in (artigo_por_id(i) for i in data.get("artigos") or [])
                    if artigo and artigo.disponivel_para(user)
                ][:3]
                return {"resposta": texto, "artigos": artigos, "origem": "ia"}

    artigos = buscar_artigos(pergunta, user)
    if artigos:
        texto = "Encontrei estes artigos que podem ajudar:"
    else:
        texto = (
            "Não encontrei um artigo sobre isso. Tente com outras palavras (por exemplo, o nome da tela) "
            "ou use “Falar com um atendente” logo abaixo para abrir um chamado."
        )
    return {"resposta": texto, "artigos": artigos, "origem": "artigos"}
