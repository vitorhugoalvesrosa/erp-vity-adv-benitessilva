import smtplib
from datetime import timedelta
from io import BytesIO
from xml.sax.saxutils import escape

from django import forms
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.core.mail import EmailMessage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from crm.models import Conta, Proposta
from financeiro.models import CategoriaFinanceira, ComissaoParceiro, TaxaCartao, Contrato, ContaPagar, ContaReceber, Lancamento, PedidoVenda
from juridico.models import (
    Advogado,
    FeriadoCadastrado,
    Atendimento,
    ColunaKanban,
    Audiencia,
    Despesa,
    Honorario,
    ModeloDocumento,
    Movimentacao,
    Prazo,
    Recurso,
    Processo,
    ProcessoEncontrado,
    Publicacao,
    Tarefa,
    Timesheet,
)
from produtos.models import Produto
from .email_config import get_smtp_settings
from .configuration_forms import CompanyVisualIdentityForm
from .forms import (
    AdvogadoForm,
    ArtigoAjudaForm,
    AtendimentoForm,
    AudienciaForm,
    ContaForm,
    CategoriaFinanceiraForm,
    ColunaKanbanForm,
    ComissaoParceiroForm,
    ContaPagarForm,
    ContaReceberForm,
    ContratoForm,
    DespesaForm,
    ERPPasswordResetForm,
    EmailNoticeForm,
    HonorarioForm,
    LancamentoForm,
    ModeloDocumentoForm,
    MovimentacaoForm,
    PedidoVendaForm,
    PrazoForm,
    RecursoForm,
    ProcessoForm,
    ProdutoForm,
    PropostaForm,
    PublicacaoForm,
    TarefaForm,
    TaxaCartaoForm,
    TimesheetForm,
    FeriadoCadastradoForm,
)
from .models import ArtigoAjuda, CompanyProfile
from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio


SECTION_LABELS = {
    "juridico": "Jurídico",
    "crm": "CRM e vendas",
    "produtos": "Operação",
    "financeiro": "Financeiro",
}

STATUS_TONES = {
    "success": {
        "cliente", "ganha", "pago", "ativo", "concluido", "concluida", "realizada",
        "recebido", "reembolsada", "convertido",
    },
    "warning": {
        "negociacao", "enviada", "pendente", "aberto", "em_andamento", "agendada",
        "aguardando_assinatura", "suspenso", "adiada", "alta", "a_faturar", "a_reembolsar",
    },
    "danger": {"perdida", "atrasado", "perdido", "cancelada", "cancelado", "rescindido", "urgente"},
    "info": {"lead", "rascunho", "media", "faturado"},
}
BADGE_FIELDS = {"status", "status_pagamento", "prioridade"}
# Rótulos e tons de campos booleanos: (verdadeiro, falso, tom quando verdadeiro, tom quando falso)
BOOLEAN_LABELS = {
    "urgente": ("Urgente", "Normal", "danger", "neutral"),
    "processada": ("Tratada", "Pendente", "success", "warning"),
    "faturado": ("Faturado", "A faturar", "success", "warning"),
    "ativa": ("Ativa", "Inativa", "success", "neutral"),
}


MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _tone_for(value):
    for tone, values in STATUS_TONES.items():
        if value in values:
            return tone
    return "neutral"


def _gendered(config, masculine, feminine):
    return feminine if config.get("feminine") else masculine


MODULES = {
    "advogados": {
        "title": "Advogados",
        "singular": "advogado",
        "app": "juridico",
        "model": Advogado,
        "form": AdvogadoForm,
        "columns": [
            ("nome", "Advogado", "text"),
            ("oab", "OAB", "text"),
            ("tipo", "Tipo", "choice"),
            ("telefone", "Telefone", "text"),
            ("ativo", "Situação", "boolean"),
        ],
        "search": ("nome", "oab_numero", "email"),
        "select_related": (),
    },
    "modelos-documentos": {
        "title": "Modelos de documentos",
        "singular": "modelo",
        "app": "juridico",
        "model": ModeloDocumento,
        "form": ModeloDocumentoForm,
        "columns": [
            ("nome", "Modelo", "text"),
            ("aplica_a", "Para", "choice"),
            ("ativo", "Situação", "boolean"),
        ],
        "search": ("nome", "titulo", "corpo"),
        "select_related": (),
    },
    "base-conhecimento": {
        "title": "Base de conhecimento",
        "singular": "artigo",
        "app": "core",
        "section": "Suporte",
        "model": ArtigoAjuda,
        "form": ArtigoAjudaForm,
        "columns": [
            ("titulo", "Artigo", "text"),
            ("palavras", "Palavras-chave", "text"),
            ("ativo", "Situação", "boolean"),
        ],
        "search": ("titulo", "texto", "palavras"),
        "select_related": (),
    },
    "colunas-kanban": {
        "title": "Colunas do quadro de tarefas",
        "singular": "coluna",
        "feminine": True,
        "app": "juridico",
        "model": ColunaKanban,
        "form": ColunaKanbanForm,
        "columns": [
            ("ordem", "Ordem", "text"),
            ("nome", "Coluna", "text"),
            ("status", "Status das tarefas", "choice"),
            ("cor", "Cor", "text"),
            ("ativa", "Situação", "boolean"),
        ],
        "search": ("nome",),
        "select_related": (),
    },
    "processos": {
        "title": "Processos",
        "singular": "processo",
        "app": "juridico",
        "model": Processo,
        "form": ProcessoForm,
        "columns": [
            ("numero_cnj", "Número CNJ", "text"),
            ("titulo", "Processo", "text"),
            ("cliente", "Cliente", "text"),
            ("tribunal", "Tribunal", "text"),
            ("area", "Área", "choice"),
            ("status", "Status", "choice"),
            ("responsavel", "Responsável", "text"),
        ],
        "search": ("numero_cnj", "titulo", "parte_contraria", "tribunal", "cliente__nome"),
        "select_related": ("cliente", "responsavel"),
    },
    "movimentacoes": {
        "title": "Movimentações",
        "singular": "movimentação",
        "feminine": True,
        "app": "juridico",
        "model": Movimentacao,
        "form": MovimentacaoForm,
        "columns": [
            ("processo", "Processo", "text"),
            ("data", "Data", "date"),
            ("descricao", "Movimentação", "text"),
            ("origem", "Origem", "text"),
        ],
        "search": ("descricao", "processo__numero_cnj", "processo__titulo"),
        "select_related": ("processo",),
    },
    "prazos": {
        "title": "Prazos",
        "singular": "prazo",
        "app": "juridico",
        "model": Prazo,
        "form": PrazoForm,
        "columns": [
            ("processo", "Processo", "text"),
            ("titulo", "Prazo", "text"),
            ("responsavel", "Responsável", "text"),
            ("data_vencimento", "Vencimento", "date"),
            ("status", "Status", "choice"),
        ],
        "search": ("titulo", "processo__numero_cnj", "responsavel__username"),
        "select_related": ("processo", "responsavel"),
    },
    "recursos": {
        "title": "Recursos",
        "singular": "recurso",
        "app": "juridico",
        "model": Recurso,
        "form": RecursoForm,
        "columns": [
            ("processo", "Processo", "text"),
            ("tipo", "Recurso", "choice"),
            ("polo", "Quem recorre", "choice"),
            ("status", "Situação", "choice"),
            ("prazo_final", "Prazo final", "date"),
            ("responsavel", "Responsável", "text"),
        ],
        "search": ("processo__numero_cnj", "processo__titulo", "numero", "relator", "orgao_julgador"),
        "select_related": ("processo", "responsavel"),
    },
    "tarefas": {
        "title": "Tarefas",
        "singular": "tarefa",
        "feminine": True,
        "app": "juridico",
        "model": Tarefa,
        "form": TarefaForm,
        "columns": [
            ("titulo", "Tarefa", "text"),
            ("processo", "Processo", "text"),
            ("responsavel", "Responsável", "text"),
            ("prioridade", "Prioridade", "choice"),
            ("vencimento", "Vencimento", "date"),
            ("recorrencia", "Repetir", "choice"),
            ("status", "Status", "choice"),
        ],
        "search": ("titulo", "descricao", "processo__numero_cnj"),
        "select_related": ("processo", "responsavel"),
    },
    "audiencias": {
        "title": "Audiências e atendimentos",
        "singular": "audiência ou atendimento",
        "feminine": True,
        "app": "juridico",
        "model": Audiencia,
        "form": AudienciaForm,
        "columns": [
            ("data_hora", "Data e hora", "datetime"),
            ("tipo", "Tipo", "choice"),
            ("titulo", "Assunto", "text"),
            ("processo", "Processo", "text"),
            ("cliente", "Cliente", "text"),
            ("modalidade", "Modalidade", "choice"),
            ("responsavel", "Responsável", "text"),
            ("status", "Status", "choice"),
        ],
        "search": ("titulo", "local", "processo__numero_cnj", "processo__titulo", "cliente__nome"),
        "select_related": ("processo", "responsavel", "cliente"),
    },
    "atendimentos": {
        "title": "Atendimentos",
        "singular": "atendimento",
        "app": "juridico",
        "model": Atendimento,
        "form": AtendimentoForm,
        "columns": [
            ("data", "Data", "datetime"),
            ("assunto", "Assunto", "text"),
            ("cliente", "Cliente", "text"),
            ("canal", "Canal", "choice"),
            ("responsavel", "Responsável", "text"),
            ("responsavel_2", "Segundo responsável", "text"),
            ("status", "Status", "choice"),
        ],
        "search": (
            "assunto", "relato", "cliente__nome", "cliente__documento", "responsavel__first_name",
            "responsavel__username", "responsavel_2__first_name", "responsavel_2__username",
        ),
        "select_related": ("cliente", "responsavel", "responsavel_2"),
    },
    "feriados": {
        "title": "Feriados cadastrados",
        "singular": "feriado",
        "app": "juridico",
        "model": FeriadoCadastrado,
        "form": FeriadoCadastradoForm,
        "columns": [
            ("nome", "Nome", "text"),
            ("tribunal", "Tribunal", "text"),
            ("municipio", "Município / comarca", "text"),
            ("orgao", "Fórum / vara", "text"),
            ("data", "Data", "date"),
            ("data_fim", "Até", "date"),
            ("tipo", "Efeito", "choice"),
            ("fundamento", "Lei / ato", "text"),
            ("ativo", "Ativo", "boolean"),
        ],
        "search": ("nome", "municipio", "uf", "fundamento", "tribunal", "orgao"),
        "select_related": (),
    },
    "timesheets": {
        "title": "Timesheet",
        "singular": "lançamento de horas",
        "app": "juridico",
        "model": Timesheet,
        "form": TimesheetForm,
        "columns": [
            ("data", "Data", "date"),
            ("descricao", "Atividade", "text"),
            ("processo", "Processo", "text"),
            ("usuario", "Profissional", "text"),
            ("duracao", "Duração", "text"),
            ("valor", "Valor", "currency"),
            ("faturado", "Faturado", "boolean"),
        ],
        "search": ("descricao", "processo__numero_cnj", "processo__titulo", "usuario__username"),
        "select_related": ("processo", "usuario"),
    },
    "honorarios": {
        "title": "Honorários",
        "singular": "honorário",
        "app": "juridico",
        "model": Honorario,
        "form": HonorarioForm,
        "columns": [
            ("descricao", "Descrição", "text"),
            ("processo", "Processo", "text"),
            ("tipo", "Tipo", "choice"),
            ("valor", "Valor", "currency"),
            ("vencimento", "Vencimento", "date"),
            ("status", "Status", "choice"),
        ],
        "search": ("descricao", "processo__numero_cnj", "processo__titulo", "processo__cliente__nome"),
        "select_related": ("processo",),
    },
    "despesas": {
        "title": "Despesas",
        "singular": "despesa",
        "feminine": True,
        "app": "juridico",
        "model": Despesa,
        "form": DespesaForm,
        "columns": [
            ("data", "Data", "date"),
            ("descricao", "Descrição", "text"),
            ("processo", "Processo", "text"),
            ("valor", "Valor", "currency"),
            ("status", "Status", "choice"),
        ],
        "search": ("descricao", "processo__numero_cnj", "processo__titulo"),
        "select_related": ("processo",),
    },
    "publicacoes": {
        "title": "Publicações e Radar",
        "singular": "publicação",
        "feminine": True,
        "app": "juridico",
        "model": Publicacao,
        "form": PublicacaoForm,
        "columns": [
            ("processo", "Processo", "text"),
            ("titulo", "Publicação", "text"),
            ("tribunal", "Tribunal", "text"),
            ("publicada_em", "Publicado em", "date"),
            ("urgente", "Urgência", "boolean"),
            ("processada", "Tratada", "boolean"),
        ],
        "search": ("titulo", "conteudo", "monitoramento", "tribunal"),
        "select_related": ("processo",),
    },
    "contas": {
        "title": "Clientes",
        "singular": "cliente",
        "app": "crm",
        "section": "Jurídico",
        "model": Conta,
        "form": ContaForm,
        "columns": [
            ("nome", "Nome", "text"),
            ("tipo_pessoa", "Tipo", "choice"),
            ("documento", "Documento", "text"),
            ("telefone", "Telefone", "text"),
            ("status", "Etapa", "choice"),
        ],
        "search": ("nome", "documento", "email", "telefone", "representante_nome"),
        "select_related": (),
    },
    "propostas": {
        "title": "Orçamentos",
        "singular": "orçamento",
        "app": "crm",
        "model": Proposta,
        "form": PropostaForm,
        "columns": [
            ("conta", "Conta", "text"),
            ("valor_total", "Valor", "currency"),
            ("condicao_pagamento", "Condição", "choice"),
            ("status", "Status", "choice"),
            ("data_validade", "Validade", "date"),
        ],
        "search": ("conta__nome",),
        "select_related": ("conta",),
    },
    "produtos": {
        "title": "Produtos, estoque e serviços",
        "singular": "produto",
        "app": "produtos",
        "model": Produto,
        "form": ProdutoForm,
        "columns": [
            ("nome", "Produto", "text"),
            ("sku", "SKU", "text"),
            ("preco", "Preço", "currency"),
            ("eh_servico", "Tipo", "service_type"),
            ("categoria_estetica", "Categoria", "choice"),
            ("duracao_minutos", "Duração", "number"),
            ("quantidade_estoque", "Estoque", "number"),
            ("ativo", "Status", "boolean"),
        ],
        "search": ("nome", "sku"),
        "select_related": (),
    },
    "pedidos": {
        "title": "Pedidos de venda",
        "singular": "pedido",
        "app": "financeiro",
        "model": PedidoVenda,
        "form": PedidoVendaForm,
        "columns": [
            ("proposta", "Proposta / cliente", "text"),
            ("valor_final", "Valor", "currency"),
            ("data_faturamento", "Faturamento", "date"),
        ],
        "search": ("proposta__conta__nome",),
        "select_related": ("proposta__conta",),
    },
    "contratos": {
        "title": "Contratos",
        "singular": "contrato",
        "app": "financeiro",
        "model": Contrato,
        "form": ContratoForm,
        "columns": [
            ("number", "Contrato", "text"),
            ("cliente", "Cliente", "text"),
            ("status", "Status", "choice"),
            ("start_date", "Início", "date"),
            ("end_date", "Fim", "date"),
        ],
        "search": ("pedido_venda__proposta__conta__nome",),
        "select_related": ("pedido_venda__proposta__conta",),
    },
    "recebiveis": {
        "title": "Contas a receber",
        "singular": "conta a receber",
        "feminine": True,
        "app": "financeiro",
        "model": ContaReceber,
        "form": ContaReceberForm,
        "columns": [
            ("conta", "Cliente", "text"),
            ("pedido_venda", "Pedido", "text"),
            ("valor_parcela", "Valor", "currency"),
            ("data_vencimento", "Vencimento", "date"),
            ("status_pagamento", "Status", "choice"),
        ],
        "search": ("conta__nome",),
        "select_related": ("conta", "pedido_venda__proposta__conta"),
    },
    "contas-pagar": {
        "title": "Contas a pagar",
        "singular": "conta a pagar",
        "feminine": True,
        "app": "financeiro",
        "model": ContaPagar,
        "form": ContaPagarForm,
        "columns": [
            ("data_vencimento", "Vencimento", "date"),
            ("descricao", "Descrição", "text"),
            ("valor", "Valor", "currency"),
            ("status", "Status", "choice"),
        ],
        "search": ("descricao", "favorecido"),
        "select_related": ("cliente", "processo"),
    },
    "lancamentos": {
        "title": "Controle financeiro",
        "singular": "lançamento",
        "app": "financeiro",
        "model": Lancamento,
        "form": LancamentoForm,
        "columns": [
            ("data", "Data", "date"),
            ("tipo", "Tipo", "choice"),
            ("categoria", "Categoria", "text"),
            ("descricao", "Descrição", "text"),
            ("valor", "Valor", "currency"),
        ],
        "search": ("descricao", "categoria__nome", "observacoes"),
        "select_related": ("categoria",),
    },
    "comissoes": {
        "title": "Comissões de parceiros",
        "singular": "comissão",
        "feminine": True,
        "app": "financeiro",
        "model": ComissaoParceiro,
        "form": ComissaoParceiroForm,
        "columns": [
            ("parceiro", "Parceiro", "text"),
            ("cliente", "Cliente", "text"),
            ("percentual", "Comissão (%)", "text"),
            ("base", "Paga sobre", "choice"),
            ("total_gerado", "Gerado até agora", "currency"),
            ("ativa", "Situação", "boolean"),
        ],
        "search": ("parceiro__nome", "pedido_venda__proposta__conta__nome"),
        "select_related": ("parceiro", "pedido_venda__proposta__conta"),
    },
    "taxas-cartao": {
        "title": "Taxas do cartão de crédito",
        "singular": "taxa",
        "feminine": True,
        "app": "financeiro",
        "model": TaxaCartao,
        "form": TaxaCartaoForm,
        "columns": [
            ("parcelas", "Parcelas", "text"),
            ("percentual", "Taxa (%)", "text"),
        ],
        "search": (),
        "select_related": (),
    },
    "categorias-financeiras": {
        "title": "Categorias financeiras",
        "singular": "categoria",
        "feminine": True,
        "app": "financeiro",
        "model": CategoriaFinanceira,
        "form": CategoriaFinanceiraForm,
        "columns": [
            ("nome", "Categoria", "text"),
            ("tipo", "Tipo", "choice"),
            ("sigla", "CR / CP", "text"),
            ("ativa", "Situação", "boolean"),
        ],
        "search": ("nome",),
        "select_related": (),
    },
}


@login_required
def home(request):
    def can_view(model):
        return request.user.has_perm(
            f"{model._meta.app_label}.view_{model._meta.model_name}"
        )
    stats = []
    if can_view(Conta):
        stats.append(
            {
                "label": "Contas no CRM",
                "value": Conta.objects.count(),
                "icon": "clients",
                "tone": "violet",
                "url": "record-list",
                "module": "contas",
            }
        )
    if can_view(Produto):
        stats.append(
            {
                "label": "Produtos ativos",
                "value": Produto.objects.filter(ativo=True).count(),
                "icon": "products",
                "tone": "mint",
                "url": "record-list",
                "module": "produtos",
            }
        )
    if can_view(Proposta):
        stats.append(
            {
                "label": "Propostas em aberto",
                "value": Proposta.objects.filter(
                    status__in=[Proposta.Status.RASCUNHO, Proposta.Status.ENVIADA]
                ).count(),
                "icon": "budget",
                "tone": "amber",
                "url": "record-list",
                "module": "propostas",
            }
        )
    if can_view(Processo):
        stats.append(
            {
                "label": "Processos ativos",
                "value": Processo.objects.filter(status=Processo.Status.ATIVO).count(),
                "icon": "process",
                "tone": "violet",
                "url": "record-list",
                "module": "processos",
            }
        )
    if can_view(Prazo):
        open_deadlines = Prazo.objects.filter(status=Prazo.Status.ABERTO)
        stats.append(
            {
                "label": "Prazos abertos",
                "value": open_deadlines.count(),
                "icon": "calendar",
                "tone": "amber",
                "url": "record-list",
                "module": "prazos",
            }
        )
    if can_view(Publicacao):
        stats.append(
            {
                "label": "Publicações urgentes",
                "value": Publicacao.objects.filter(
                    Q(urgente=True) | Q(urgente_ia=True),
                    processada=False,
                    descartada=False,
                ).count(),
                "icon": "radar",
                "tone": "mint",
                "url": "record-list",
                "module": "publicacoes",
            }
        )

    open_receivables = ContaReceber.objects.exclude(
        status_pagamento=ContaReceber.StatusPagamento.PAGO
    )
    # Atrasado: vencido e não pago, ou marcado como atrasado.
    overdue_receivables = open_receivables.filter(
        Q(data_vencimento__lt=timezone.localdate())
        | Q(status_pagamento=ContaReceber.StatusPagamento.ATRASADO)
    )
    if can_view(ContaReceber):
        def _soma(queryset):
            dados = queryset.aggregate(total=Sum("valor_parcela"), quantidade=Count("pk"))
            return dados["total"] or 0, dados["quantidade"]

        no_prazo, qtd_no_prazo = _soma(open_receivables.exclude(pk__in=overdue_receivables.values("pk")))
        atrasado, qtd_atrasado = _soma(overdue_receivables)
        inicio_mes = timezone.localdate().replace(day=1)
        proximo_mes = (inicio_mes + timedelta(days=32)).replace(day=1)
        do_mes, qtd_do_mes = _soma(
            open_receivables.filter(data_vencimento__gte=inicio_mes, data_vencimento__lt=proximo_mes)
        )
        recebido_mes, _ = _soma(
            ContaReceber.objects.filter(
                status_pagamento=ContaReceber.StatusPagamento.PAGO,
                data_vencimento__gte=inicio_mes,
                data_vencimento__lt=proximo_mes,
            )
        )
        recebido, qtd_recebido = _soma(
            ContaReceber.objects.filter(status_pagamento=ContaReceber.StatusPagamento.PAGO)
        )
        stats += [
            {
                "label": "A receber",
                "value": no_prazo,
                "note": f"{qtd_no_prazo} parcela{'s' if qtd_no_prazo != 1 else ''} no prazo",
                "icon": "receivable",
                "tone": "blue",
                "kind": "currency",
                "url": "record-list",
                "module": "recebiveis",
            },
            {
                "label": "A receber no mês",
                "value": do_mes,
                "note": (
                    f"{qtd_do_mes} parcela{'s' if qtd_do_mes != 1 else ''} em aberto vencendo em "
                    f"{MESES[inicio_mes.month - 1]} · R$ {recebido_mes:,.2f} já recebido".replace(",", "X").replace(".", ",").replace("X", ".")
                ),
                "icon": "calendar",
                "tone": "violet",
                "kind": "currency",
                "url": "record-list",
                "module": "recebiveis",
            },
            {
                "label": "Recebimentos atrasados",
                "value": atrasado,
                "note": (
                    f"{qtd_atrasado} parcela{'s' if qtd_atrasado != 1 else ''} vencida{'s' if qtd_atrasado != 1 else ''}"
                    if qtd_atrasado
                    else "Nenhuma parcela atrasada"
                ),
                "icon": "alert",
                "tone": "danger" if qtd_atrasado else "blue",
                "variant": "danger" if qtd_atrasado else "",
                "kind": "currency",
                "url": "record-list",
                "module": "recebiveis",
            },
            {
                "label": "Recebido",
                "value": recebido,
                "note": f"{qtd_recebido} parcela{'s' if qtd_recebido != 1 else ''} recebida{'s' if qtd_recebido != 1 else ''}",
                "icon": "check",
                "tone": "success",
                "variant": "success",
                "kind": "currency",
                "url": "record-list",
                "module": "recebiveis",
            },
        ]
    if can_view(ContaPagar):
        a_pagar = ContaPagar.objects.filter(status=ContaPagar.Status.A_PAGAR)
        stats.append(
            {
                "label": "A pagar",
                "value": a_pagar.aggregate(total=Sum("valor"))["total"] or 0,
                "icon": "payment",
                "tone": "amber",
                "kind": "currency",
                "url": "record-list",
                "module": "contas-pagar",
            }
        )
    hoje = timezone.localdate()
    amanha = hoje + timedelta(days=1)
    agenda = {}
    if can_view(Audiencia):
        agenda["audiencias"] = list(
            Audiencia.objects.select_related("processo", "cliente")
            .filter(
                data_hora__date__in=[hoje, amanha],
                status=Audiencia.Status.AGENDADA,
            )
            .order_by("data_hora")[:8]
        )
    if can_view(Tarefa):
        tarefas_abertas = Tarefa.objects.select_related("processo").filter(
            status__in=[Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO]
        )
        agenda["tarefas_hoje"] = list(tarefas_abertas.filter(vencimento=hoje)[:8])
        agenda["tarefas_atrasadas"] = tarefas_abertas.filter(vencimento__lt=hoje).count()
    if can_view(Prazo):
        prazos_abertos = Prazo.objects.select_related("processo").filter(status=Prazo.Status.ABERTO)
        agenda["prazos_vencidos"] = list(
            prazos_abertos.filter(data_vencimento__lt=hoje).order_by("data_vencimento")[:6]
        )
        agenda["prazos_vencidos_total"] = prazos_abertos.filter(data_vencimento__lt=hoje).count()
        agenda["prazos_hoje"] = list(prazos_abertos.filter(data_vencimento=hoje)[:6])
    if agenda:
        agenda["em_atraso"] = agenda.get("tarefas_atrasadas", 0) + agenda.get(
            "prazos_vencidos_total", 0
        )

    recent_proposals = []
    if can_view(Proposta):
        recent_proposals = list(Proposta.objects.select_related("conta")[:5])
        for proposta in recent_proposals:
            proposta.status_tone = _tone_for(proposta.status)
    return render(
        request,
        "core/home.html",
        {
            "page_title": "Visão geral",
            "active_module": "dashboard",
            "stats": stats,
            "overdue_count": (
                overdue_receivables.count() if can_view(ContaReceber) else None
            ),
            "recent_proposals": recent_proposals,
            "agenda": agenda,
            "amanha": amanha,
            "show_proposals": can_view(Proposta),
            "today": timezone.localdate(),
        },
    )


@login_required
def administration(request):
    if not request.user.is_superuser:
        raise PermissionDenied

    return render(
        request,
        "core/administration.html",
        {
            "page_title": "Administração",
            "active_module": "administration",
        },
    )


@login_required
def visual_identity(request):
    if not request.user.is_superuser:
        raise PermissionDenied

    profile = CompanyProfile.objects.first()
    form = CompanyVisualIdentityForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        instance=profile,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Identidade visual atualizada com sucesso.")
        return redirect("visual-identity")

    return render(
        request,
        "core/visual_identity_form.html",
        {
            "page_title": "Identidade visual",
            "active_module": "administration",
            "form": form,
        },
    )


def _get_module(module):
    try:
        return MODULES[module]
    except KeyError as exc:
        raise Http404("Módulo não encontrado.") from exc


def _require_permission(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def _get_columns(module, objects):
    rows = []
    for obj in objects:
        cells = []
        for field_name, label, kind in module["columns"]:
            value = getattr(obj, field_name)
            display = getattr(obj, f"get_{field_name}_display", None)
            tone = _tone_for(value) if field_name in BADGE_FIELDS else None
            if field_name == "quantidade_estoque" and getattr(obj, "eh_servico", False):
                value = "Não controlado"
                kind = "text"
            elif kind == "service_type":
                value = "Serviço" if value else "Produto"
            elif display:
                value = display()
            elif kind == "boolean":
                yes, no, yes_tone, no_tone = BOOLEAN_LABELS.get(
                    field_name, ("Ativo", "Inativo", "success", "neutral")
                )
                tone = yes_tone if value else no_tone
                value = yes if value else no
            if tone:
                kind = "badge"
            cells.append({"value": value, "kind": kind, "tone": tone, "label": label})
        rows.append({"object": obj, "cells": cells})
    return rows


PUBLICATION_STATUS = {
    "pendentes": ("Não tratadas", {"processada": False, "descartada": False}),
    "tratadas": ("Tratadas", {"processada": True}),
    "descartadas": ("Descartadas", {"descartada": True}),
}


def _filtered_queryset(request, module, config):
    """Registros da listagem com a busca e os filtros da tela (usado também nos relatórios)."""
    queryset = config["model"].objects.all()
    if config["select_related"]:
        queryset = queryset.select_related(*config["select_related"])

    search = request.GET.get("q", "").strip()
    if search:
        query = Q()
        for field in config["search"]:
            query |= Q(**{f"{field}__icontains": search})
        queryset = queryset.filter(query)

    status_filter = request.GET.get("status", "")
    if module == "publicacoes" and status_filter in PUBLICATION_STATUS:
        queryset = queryset.filter(**PUBLICATION_STATUS[status_filter][1])
    else:
        status_filter = ""
    return queryset, search, status_filter


def _report_query(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


@login_required
def record_report(request, module, formato):
    """Relatório da listagem (Excel ou PDF) com a mesma busca e os mesmos filtros da tela."""
    config = _get_module(module)
    _require_permission(request, f"{config['app']}.view_{config['model']._meta.model_name}")
    queryset, search, status_filter = _filtered_queryset(request, module, config)
    total = queryset.count()
    objetos = list(queryset[: limite_de_linhas(formato)])
    colunas = []
    for _field, label, kind in config["columns"]:
        if kind in ("currency", "number", "date", "datetime"):
            colunas.append((label, kind))
        else:
            colunas.append((label, "text"))
    linhas = []
    for row in _get_columns(config, objetos):
        linha = []
        for cell, (_label, kind) in zip(row["cells"], colunas):
            valor = cell["value"]
            if kind == "text" and valor is not None and not isinstance(valor, str):
                valor = str(valor)
            linha.append(valor)
        linhas.append(linha)
    filtros = []
    if search:
        filtros.append(f"Busca: {search}")
    if status_filter:
        filtros.append(f"Situação: {PUBLICATION_STATUS[status_filter][0]}")
    relatorio = Relatorio(
        titulo=config["title"], colunas=colunas, linhas=linhas, filtros=filtros,
        usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)


@login_required
def record_list(request, module):
    if module == "publicacoes":
        from .publicacoes_views import lista

        return lista(request)
    if module == "processos":
        from .processos_views import lista as lista_processos

        return lista_processos(request)
    if module in ("prazos", "tarefas"):
        # Prazos e tarefas ficam concentrados na Agenda (visão Lista).
        from .agenda_views import url_agenda

        return redirect(url_agenda(visao="lista", tipo=module, q=request.GET.get("q", "")[:100]))
    config = _get_module(module)
    _require_permission(request, f"{config['app']}.view_{config['model']._meta.model_name}")

    queryset, search, status_filter = _filtered_queryset(request, module, config)

    page_obj = Paginator(queryset, 20).get_page(request.GET.get("page"))
    model_name = config["model"]._meta.model_name
    rows = _get_columns(config, page_obj.object_list)
    can_generate_order = module == "propostas" and request.user.has_perm(
        "financeiro.add_pedidovenda"
    )
    can_generate_contract = module == "pedidos" and request.user.has_perm(
        "financeiro.add_contrato"
    )
    if can_generate_order:
        existing_orders = dict(
            PedidoVenda.objects.filter(
                proposta_id__in=[row["object"].pk for row in rows]
            ).values_list("proposta_id", "pk")
        )
        for row in rows:
            row["order_id"] = existing_orders.get(row["object"].pk)
            row["can_generate_order"] = (
                row["object"].status == Proposta.Status.GANHA
                and row["order_id"] is None
            )
    if module == "recebiveis":
        from financeiro.models import Cobranca

        ultimas = {}
        for cobranca in Cobranca.objects.filter(conta_receber_id__in=[row["object"].pk for row in rows]).exclude(
            status__in=[Cobranca.Status.CANCELADA, Cobranca.Status.ERRO]
        ).order_by("criado_em"):
            ultimas[cobranca.conta_receber_id] = cobranca
        for row in rows:
            row["cobranca"] = ultimas.get(row["object"].pk)
    if can_generate_contract:
        existing_orders = set(
            Contrato.objects.filter(
                pedido_venda_id__in=[row["object"].pk for row in rows]
            ).values_list("pedido_venda_id", flat=True)
        )
        for row in rows:
            row["can_generate_contract"] = (
                row["object"].proposta.status == Proposta.Status.GANHA
                and row["object"].pk not in existing_orders
            )
    return render(
        request,
        "core/record_list.html",
        {
            "page_title": config["title"],
            "active_module": module,
            "module": config,
            "section": config.get("section") or SECTION_LABELS.get(config["app"], config["app"]),
            "new_label": _gendered(config, "Novo", "Nova"),
            "status_filter": status_filter,
            "report_query": _report_query(request),
            "columns": [column[1] for column in config["columns"]],
            "rows": rows,
            "page_obj": page_obj,
            "previous_page": (
                page_obj.previous_page_number() if page_obj.has_previous() else None
            ),
            "next_page": page_obj.next_page_number() if page_obj.has_next() else None,
            "search": search,
            "can_add": request.user.has_perm(
                f"{config['app']}.add_{model_name}"
            ),
            "can_change": request.user.has_perm(
                f"{config['app']}.change_{model_name}"
            ),
            "can_delete": request.user.has_perm(
                f"{config['app']}.delete_{model_name}"
            ),
            "can_generate_order": can_generate_order,
            "can_generate_contract": can_generate_contract,
        },
    )



def _voltar_para(request):
    """Endereço de volta (?next=) só se for deste site — ex.: editar um prazo e voltar à publicação."""
    from django.utils.http import url_has_allowed_host_and_scheme

    destino = request.POST.get("next") or request.GET.get("next") or ""
    if destino.startswith("/") and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return destino
    return ""


@login_required
def record_edit(request, module, pk=None):
    config = _get_module(module)
    model_name = config["model"]._meta.model_name
    action = "change" if pk is not None else "add"
    _require_permission(request, f"{config['app']}.{action}_{model_name}")
    instance = get_object_or_404(config["model"], pk=pk) if pk is not None else None
    # O form altera a instância ao validar: guarda a OAB de antes para saber se mudou.
    oab_antes = (instance.oab_numero, instance.oab_uf, instance.ativo) if module == "advogados" and instance else None
    form_kwargs = {
        "data": request.POST if request.method == "POST" else None,
        "instance": instance,
    }
    if not instance and request.method == "GET":
        # Permite links que já abrem o cadastro preenchido (ex.: cronômetro, converter atendimento).
        allowed = set(config["form"]._meta.fields or ())
        multiplos = {
            name for name, field in config["form"].base_fields.items()
            if isinstance(field, forms.ModelMultipleChoiceField)
        }
        form_kwargs["initial"] = {
            key: (request.GET.getlist(key) if key in multiplos else value[:500])
            for key, value in request.GET.items()
            if key in allowed
        }
        for user_field in ("responsavel", "usuario"):
            if user_field in allowed:
                form_kwargs["initial"].setdefault(user_field, request.user.pk)
    if module == "contratos" and not instance and request.GET.get("pedido_id"):
        form_kwargs.setdefault("initial", {})["pedido_venda"] = request.GET["pedido_id"]
    form = config["form"](**form_kwargs)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        if not instance and hasattr(saved, "criado_por_id"):
            # Registra quem criou (inclusive as cópias de contas repetidas).
            for obj in [saved, *getattr(form, "created_extra", [])]:
                type(obj).objects.filter(pk=obj.pk).update(criado_por=request.user)
        encontrado_id = request.GET.get("encontrado", "")
        if module == "processos" and not instance and encontrado_id.isdigit():
            encontrado = ProcessoEncontrado.objects.filter(pk=int(encontrado_id)).first()
            if encontrado:
                saved.advogados.add(*encontrado.advogados.all())
                encontrado.processo = saved
                encontrado.situacao = ProcessoEncontrado.Situacao.VINCULADO
                encontrado.save(update_fields=["processo", "situacao", "atualizado_em"])
        if module == "processos" and not instance:
            from juridico.djen import formatar_cnj

            digitos = "".join(ch for ch in saved.numero_cnj if ch.isdigit())
            if len(digitos) == 20:
                from juridico.models import vincular_tratamentos

                sem_processo = Publicacao.objects.filter(processo__isnull=True, numero_processo=formatar_cnj(digitos))
                ids = list(sem_processo.values_list("pk", flat=True))
                sem_processo.update(processo=saved)
                vincular_tratamentos(ids, saved.pk)
        atendimento_id = request.GET.get("atendimento", "")
        if module == "processos" and not instance and atendimento_id.isdigit():
            Atendimento.objects.filter(pk=int(atendimento_id), cliente=saved.cliente).update(
                processo=saved, status=Atendimento.Status.CONVERTIDO
            )
        messages.success(
            request,
            f"{config['singular'].capitalize()} "
            f"{_gendered(config, 'atualizado', 'atualizada') if instance else _gendered(config, 'criado', 'criada')}"
            " com sucesso.",
        )
        if module == "advogados" and (saved.oab_numero, saved.oab_uf, saved.ativo) != oab_antes:
            from juridico.djen_automatico import agendar_busca

            if agendar_busca(saved):
                messages.info(
                    request,
                    f"Buscando no DJEN os processos da {saved.oab}. Eles vão aparecendo em Processos "
                    "em alguns minutos, com o nome do advogado.",
                )
        proxima = getattr(saved, "proxima_ocorrencia", None) if module == "tarefas" else None
        if proxima:
            messages.info(
                request,
                f"Tarefa recorrente: a próxima foi agendada para {proxima.vencimento:%d/%m/%Y}.",
            )
        if module == "contas" and request.GET.get("depois") == "documentos":
            return redirect("cliente-documentos", pk=saved.pk)
        if _voltar_para(request):
            return redirect(_voltar_para(request))
        if module == "recursos":
            return redirect(f"{reverse('processo-ai', args=[saved.processo_id])}#recursos")
        if module in ("prazos", "tarefas"):
            from .agenda_views import url_agenda

            data = saved.data_vencimento if module == "prazos" else saved.vencimento
            return redirect(url_agenda(visao="semana", data=data.isoformat()) if data else url_agenda(visao="lista"))
        return redirect("record-list", module=module)

    return render(
        request,
        "core/record_form.html",
        {
            "page_title": (
                f"Editar {config['singular']}"
                if instance
                else f"{_gendered(config, 'Novo', 'Nova')} {config['singular']}"
            ),
            "active_module": module,
            "module": config,
            "section": config.get("section") or SECTION_LABELS.get(config["app"], config["app"]),
            "form": form,
            "instance": instance,
            "voltar": _voltar_para(request),
        },
    )


@login_required
@require_POST
def generate_sale_order(request, proposal_id):
    _require_permission(request, "crm.view_proposta")
    _require_permission(request, "financeiro.add_pedidovenda")
    with transaction.atomic():
        proposal = get_object_or_404(
            Proposta.objects.select_for_update(), pk=proposal_id
        )
        if proposal.status != Proposta.Status.GANHA:
            messages.error(request, "Apenas orçamentos aprovados podem gerar pedidos.")
            return redirect("record-list", module="propostas")
        order, created = PedidoVenda.objects.get_or_create(
            proposta=proposal,
            defaults={
                "valor_final": proposal.valor_total,
                "data_faturamento": timezone.localdate(),
            },
        )
    if created:
        messages.success(request, f"Pedido de venda {order.pk} gerado com sucesso.")
    else:
        messages.info(request, f"Este orçamento já possui o pedido {order.pk}.")
    return redirect("record-list", module="pedidos")


def _format_currency(value):
    return f"R$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _format_date(value):
    return value.strftime("%d/%m/%Y") if value else "Indeterminado"


@login_required
def contract_pdf(request, pk):
    _require_permission(request, "financeiro.view_contrato")
    contract = get_object_or_404(
        Contrato.objects.select_related("pedido_venda__proposta__conta"), pk=pk
    )
    company = CompanyProfile.objects.first()
    client = contract.pedido_venda.proposta.conta
    order = contract.pedido_venda
    primary = colors.HexColor(company.primary_color if company else "#34465A")
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=22 * mm,
        leftMargin=22 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title=f"Contrato de Prestação de Serviços {contract.number}",
        author=(company.trade_name or company.legal_name) if company else "ERP Vity ADV",
    )
    base_styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ContractTitle",
        parent=base_styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=19,
        textColor=primary,
        alignment=TA_CENTER,
        spaceAfter=5 * mm,
    )
    section_style = ParagraphStyle(
        "ContractSection",
        parent=base_styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=14,
        textColor=primary,
        spaceBefore=4 * mm,
        spaceAfter=1.5 * mm,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "ContractBody",
        parent=base_styles["BodyText"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        alignment=TA_JUSTIFY,
        spaceAfter=2.5 * mm,
    )
    detail_style = ParagraphStyle(
        "ContractDetail",
        parent=body_style,
        alignment=0,
        spaceAfter=0,
    )

    def paragraph(value, style=body_style):
        return Paragraph(escape(str(value)).replace("\n", "<br/>"), style)

    company_name = (company.trade_name or company.legal_name) if company else "Prestador de serviços"
    company_document = company.cnpj if company else "Não informado"
    company_address = ""
    if company:
        company_address = ", ".join(
            value
            for value in (
                " ".join(part for part in (company.street, company.street_number) if part),
                company.neighborhood,
                f"{company.city}/{company.state}",
                company.postal_code,
            )
            if value
        )
    client_representative = contract.client_representative or "representante legal"
    story = []
    logo_stream = None
    if company and company.has_logo:
        logo_stream = BytesIO(bytes(company.logo_data))
        story.append(Image(logo_stream, width=42 * mm, height=20 * mm, kind="proportional"))
        story.append(Spacer(1, 4 * mm))
    story.extend(
        [
            paragraph("CONTRATO DE PRESTAÇÃO DE SERVIÇOS", title_style),
            paragraph(f"{contract.number} | Minuta padrão v1.0", detail_style),
            Spacer(1, 4 * mm),
            paragraph(
                f"Pelo presente instrumento, de um lado, {company_name}, "
                f"inscrita no CNPJ sob nº {company_document}"
                f"{', com sede em ' + company_address if company_address else ''}, "
                "doravante denominada CONTRATADA; e, de outro lado, "
                f"{client.nome}, inscrita no CPF/CNPJ sob nº "
                f"{client.documento}, doravante denominada CONTRATANTE, "
                "resolvem celebrar este contrato, conforme as cláusulas abaixo.",
            ),
        ]
    )
    details = [
        [paragraph("Pedido de venda", detail_style), paragraph(str(order.pk), detail_style)],
        [paragraph("Valor total", detail_style), paragraph(_format_currency(order.valor_final), detail_style)],
        [paragraph("Data do contrato", detail_style), paragraph(_format_date(contract.contract_date), detail_style)],
        [paragraph("Vigência", detail_style), paragraph(f"{_format_date(contract.start_date)} a {_format_date(contract.end_date)}", detail_style)],
    ]
    details_table = Table(details, colWidths=[42 * mm, 118 * mm], hAlign="LEFT")
    details_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F4F7")),
                ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE2E8")),
                ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE2E8")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.extend([Spacer(1, 3 * mm), details_table])
    clauses = [
        (
            "1. OBJETO E ESCOPO",
            f"A CONTRATADA prestará os seguintes serviços: {contract.service_description}. "
            f"A execução ocorrerá em {contract.service_location or 'local a ser acordado entre as partes'}, "
            "observadas as especificações, entregáveis e critérios de aceite descritos neste instrumento "
            "e no orçamento aprovado que originou o pedido de venda.",
        ),
        (
            "2. OBRIGAÇÕES DA CONTRATADA",
            "Executar os serviços com diligência e observância do escopo acordado; manter a CONTRATANTE "
            "informada sobre o andamento e comunicar tempestivamente riscos ou impedimentos; corrigir, "
            "em prazo razoável, desconformidades comprovadamente atribuíveis à execução contratada; e "
            "manter as licenças e qualificações necessárias à sua atividade.",
        ),
        (
            "3. OBRIGAÇÕES DA CONTRATANTE",
            "Fornecer informações, acessos, aprovações e recursos necessários à execução; indicar pessoa "
            "responsável pelo acompanhamento; avaliar entregáveis em prazo razoável; e efetuar os pagamentos "
            "nas condições pactuadas. Atrasos decorrentes de dependências da CONTRATANTE poderão ajustar "
            "o cronograma mediante comunicação entre as partes.",
        ),
        (
            "4. PREÇO E PAGAMENTO",
            f"Pelos serviços, a CONTRATANTE pagará {_format_currency(order.valor_final)}, conforme: "
            f"{contract.payment_terms}. A emissão de documentos fiscais observará a legislação aplicável. "
            "Despesas extraordinárias somente serão reembolsáveis quando previamente aprovadas por escrito.",
        ),
        (
            "5. PRAZO E VIGÊNCIA",
            f"A vigência inicia em {_format_date(contract.start_date)} e termina em "
            f"{_format_date(contract.end_date)}. A continuidade ou prorrogação dependerá de acordo escrito "
            "entre as partes, inclusive quanto a escopo, preço e cronograma.",
        ),
        (
            "6. CONFIDENCIALIDADE",
            "As partes manterão em sigilo as informações confidenciais recebidas em razão deste contrato, "
            "utilizando-as apenas para sua execução e limitando o acesso a quem necessite conhecê-las. "
            "A obrigação não abrange informações públicas, obtidas legitimamente de terceiros ou cuja "
            "divulgação seja exigida por lei, hipótese em que a outra parte será avisada quando permitido.",
        ),
        (
            "7. PROTEÇÃO DE DADOS",
            "As partes tratarão dados pessoais somente na medida necessária à execução contratual e em "
            "conformidade com a Lei nº 13.709/2018 (LGPD), adotando medidas técnicas e administrativas "
            "proporcionais para protegê-los. Cada parte responderá pelos tratamentos sob sua responsabilidade "
            "e comunicará incidentes relevantes à outra parte sem demora injustificada.",
        ),
        (
            "8. PROPRIEDADE INTELECTUAL",
            "Materiais, ferramentas, métodos e conhecimentos preexistentes permanecem de titularidade de "
            "seus respectivos titulares. A titularidade ou licença de uso dos entregáveis produzidos sob "
            "encomenda deverá observar o escopo e as condições comerciais acordadas por escrito entre as partes.",
        ),
        (
            "9. RESPONSABILIDADE E CASO FORTUITO",
            "Cada parte responderá pelos danos diretos que causar por descumprimento comprovado de suas "
            "obrigações, observados os limites permitidos pela legislação. Nenhuma parte será responsável "
            "por atraso causado por evento de força maior ou caso fortuito enquanto durar o impedimento, "
            "desde que comunique a outra parte e adote medidas razoáveis para mitigar seus efeitos.",
        ),
        (
            "10. RESCISÃO",
            f"O contrato poderá ser rescindido por qualquer parte mediante aviso escrito com antecedência "
            f"mínima de {contract.termination_notice_days} dias. O descumprimento material não sanado em "
            "prazo razoável após notificação também poderá ensejar rescisão. Permanecem devidos os valores "
            "proporcionais aos serviços executados e despesas previamente aprovadas até a data de término.",
        ),
        (
            "11. DISPOSIÇÕES GERAIS E ASSINATURA",
            "Alterações somente terão validade se formalizadas por escrito. A eventual tolerância não implica "
            "renúncia de direito. As partes admitem assinatura física ou eletrônica, observada a legislação "
            "aplicável e a possibilidade de comprovação de autoria e integridade do documento.",
        ),
        (
            "12. FORO",
            f"Fica eleito o foro da comarca de {company.city if company else 'cidade a preencher'}"
            f"/{company.state if company else 'UF'}, ressalvadas as hipóteses legais de competência obrigatória, "
            "para dirimir controvérsias decorrentes deste contrato.",
        ),
    ]
    for heading, text in clauses:
        story.append(KeepTogether([paragraph(heading, section_style), paragraph(text)]))
    if contract.additional_clauses:
        story.extend(
            [
                paragraph("13. CONDIÇÕES ADICIONAIS", section_style),
                paragraph(contract.additional_clauses),
            ]
        )
    story.extend(
        [
            Spacer(1, 8 * mm),
            paragraph(
                f"E, por estarem de acordo, as partes assinam este instrumento em "
                f"{escape(company.city if company else '________________')}"
                f"/{escape(company.state if company else '___')}, em "
                f"{_format_date(contract.contract_date)}.",
            ),
            Spacer(1, 17 * mm),
            Table(
                [
                    ["____________________________________", "____________________________________"],
                    [escape(company_name), escape(client.nome)],
                    ["CONTRATADA", f"CONTRATANTE - {escape(client_representative)}"],
                    [f"CNPJ: {escape(company_document)}", f"CPF/CNPJ: {escape(client.documento)}"],
                ],
                colWidths=[80 * mm, 80 * mm],
                style=TableStyle(
                    [
                        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                        ("FONTNAME", (0, 1), (-1, 2), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ]
                ),
            ),
            Spacer(1, 10 * mm),
            paragraph(
                "Minuta padrão para servir de ponto de partida. Recomenda-se revisão jurídica "
                "e adequação ao serviço, à operação e à legislação aplicável antes da assinatura.",
                detail_style,
            ),
        ]
    )

    def add_footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(primary)
        canvas.setLineWidth(0.6)
        canvas.line(22 * mm, 15 * mm, A4[0] - 22 * mm, 15 * mm)
        canvas.setFillColor(colors.HexColor("#667085"))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(22 * mm, 10 * mm, contract.number)
        canvas.drawRightString(A4[0] - 22 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=add_footer, onLaterPages=add_footer)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{contract.number}.pdf"'
    return response


def company_logo(request):
    company = CompanyProfile.objects.first()
    if not company or not company.has_logo:
        raise Http404("Logo não configurado.")
    response = HttpResponse(bytes(company.logo_data), content_type=company.logo_content_type)
    response["Cache-Control"] = "private, max-age=86400"
    return response


@login_required
def record_delete(request, module, pk):
    config = _get_module(module)
    model_name = config["model"]._meta.model_name
    _require_permission(request, f"{config['app']}.delete_{model_name}")
    instance = get_object_or_404(config["model"], pk=pk)
    if request.method == "POST":
        try:
            instance.delete()
        except ProtectedError:
            messages.error(
                request,
                f"Não é possível excluir: há registros usando {_gendered(config, 'este', 'esta')} "
                f"{config['singular']}."
                + (" Desative a categoria para tirá-la da lista." if module == "categorias-financeiras" else ""),
            )
            return redirect(_voltar_para(request) or reverse("record-list", args=[module]))
        messages.success(request, f"{config['singular'].capitalize()} {_gendered(config, 'removido', 'removida')}.")
        return redirect(_voltar_para(request) or reverse("record-list", args=[module]))

    return render(
        request,
        "core/record_confirm_delete.html",
        {
            "page_title": f"Excluir {config['singular']}",
            "active_module": module,
            "module": config,
            "section": config.get("section") or SECTION_LABELS.get(config["app"], config["app"]),
            "instance": instance,
            "voltar": _voltar_para(request),
        },
    )


class ERPPasswordResetView(auth_views.PasswordResetView):
    template_name = "core/auth/password_reset_form.html"
    email_template_name = "core/auth/password_reset_email.html"
    subject_template_name = "core/auth/password_reset_subject.txt"
    form_class = ERPPasswordResetForm
    success_url = reverse_lazy("password_reset_done")

    def form_valid(self, form):
        try:
            smtp_settings = get_smtp_settings()
        except ImproperlyConfigured:
            form.add_error(
                None,
                "Não foi possível ler a configuração SMTP criptografada. "
                "Verifique CONFIG_ENCRYPTION_KEY no ambiente.",
            )
            return self.form_invalid(form)
        if not smtp_settings.is_configured:
            form.add_error(
                None,
                "O envio de e-mails ainda não está configurado neste ambiente.",
            )
            return self.form_invalid(form)

        try:
            self.from_email = smtp_settings.from_email
            return super().form_valid(form)
        except (OSError, smtplib.SMTPException) as exc:
            form.add_error(None, f"Não foi possível enviar o e-mail: {exc}")
            return self.form_invalid(form)


class ERPPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "core/auth/password_reset_confirm.html"

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        for field in form.fields.values():
            field.widget.attrs.update(
                {"class": "form-control", "autocomplete": "new-password"}
            )
        return form


@login_required
def send_notice(request):
    if not (request.user.is_superuser or request.user.has_perm("auth.change_user")):
        raise PermissionDenied

    form = EmailNoticeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            smtp_settings = get_smtp_settings()
        except ImproperlyConfigured:
            form.add_error(
                None,
                "Não foi possível ler a configuração SMTP criptografada. "
                "Verifique CONFIG_ENCRYPTION_KEY no ambiente.",
            )
            smtp_settings = None
        if smtp_settings is not None:
            if not smtp_settings.is_configured:
                form.add_error(
                    None,
                    "O envio de e-mails ainda não está configurado neste ambiente.",
                )
            else:
                recipients = list(form.cleaned_data["recipients"])
                email = EmailMessage(
                    subject=form.cleaned_data["subject"],
                    body=form.cleaned_data["message"],
                    from_email=smtp_settings.from_email,
                    to=[smtp_settings.from_email],
                    bcc=[user.email for user in recipients],
                )
                try:
                    sent = email.send(fail_silently=False)
                except (OSError, smtplib.SMTPException) as exc:
                    form.add_error(None, f"Não foi possível enviar o e-mail: {exc}")
                else:
                    if sent == 1:
                        messages.success(
                            request,
                            f"Comunicado enviado para {len(recipients)} usuário(s).",
                        )
                        return redirect("send-email-notice")
                    form.add_error(None, "O servidor de e-mail não aceitou o envio.")

    return render(
        request,
        "core/email_notice_form.html",
        {"form": form, "page_title": "Enviar comunicado", "active_module": "email"},
    )

