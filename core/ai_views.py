"""Telas de IA: configuração da conta, publicações, processos e assistente."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from juridico.ai import (
    analisar_publicacao,
    criar_tarefa_sugerida,
    perguntar_assistente,
    resumir_processo,
)
from juridico.models import Processo, Publicacao, Recurso
from juridico.teor import estruturar_teor, titulo_legivel

from .ai import (
    ANTHROPIC_MODELS,
    DEFAULT_MODELS,
    AIError,
    feature_enabled,
    get_configuration,
    test_connection,
    tokens_used_this_month,
)
from .configuration_forms import AIConfigurationForm
from .models import AIConfiguration, AIUsageLog
from juridico.feriados import contar_da_publicacao, descrever_contagem

from .publicacoes_views import aplicar_prazo, destino_seguro
from .publicacoes_views import providencias_da_publicacao
from .secure_storage import decrypt_text

ASSISTANT_SESSION_KEY = "ai_assistant_history"
ASSISTANT_MAX_TURNS = 10
ASSISTANT_MAX_QUESTION = 8000


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


@login_required
def ai_settings(request):
    if not request.user.is_superuser:
        raise PermissionDenied

    config = get_configuration()
    if request.method == "POST" and request.POST.get("action") == "test":
        if not config or not config.has_api_key:
            messages.error(request, "Salve a conexão com uma chave antes de testar.")
            return redirect("ai-settings")
        try:
            api_key = decrypt_text(config.api_key_encrypted)
        except ImproperlyConfigured as exc:
            messages.error(request, str(exc))
            return redirect("ai-settings")
        ok, detail = test_connection(config.provider, api_key, config.model)
        config.last_test_at = timezone.now()
        config.last_test_ok = ok
        config.last_test_message = detail[:500]
        config.save(update_fields=["last_test_at", "last_test_ok", "last_test_message"])
        (messages.success if ok else messages.error)(request, detail)
        return redirect("ai-settings")

    initial = {}
    if not config:
        initial = {
            "provider": AIConfiguration.Provider.ANTHROPIC,
            "model": DEFAULT_MODELS[AIConfiguration.Provider.ANTHROPIC],
        }
    form = AIConfigurationForm(
        request.POST if request.method == "POST" else None,
        instance=config,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request,
            "Conexão de IA salva. Use “Testar conexão” para validar a chave.",
        )
        return redirect("ai-settings")

    month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_logs = AIUsageLog.objects.filter(created_at__gte=month_start)
    by_feature = list(
        month_logs.values("feature")
        .annotate(
            calls=Count("id"),
            tokens_in=Sum("input_tokens"),
            tokens_out=Sum("output_tokens"),
        )
        .order_by("-calls")
    )
    labels = dict(AIUsageLog.Feature.choices)
    for row in by_feature:
        row["label"] = labels.get(row["feature"], row["feature"])
        row["tokens"] = (row["tokens_in"] or 0) + (row["tokens_out"] or 0)
    used = tokens_used_this_month()
    limit = config.monthly_token_limit if config else 0
    return render(
        request,
        "core/ai_settings.html",
        {
            "page_title": "Inteligência artificial",
            "active_module": "administration",
            "form": form,
            "config": config,
            "anthropic_models": ANTHROPIC_MODELS,
            "default_models": {key.value: value for key, value in DEFAULT_MODELS.items()},
            "tokens_used": used,
            "token_limit": limit,
            "token_percent": min(100, round(used * 100 / limit)) if limit else None,
            "month_calls": month_logs.count(),
            "month_errors": month_logs.filter(success=False).count(),
            "by_feature": by_feature,
            "recent_logs": AIUsageLog.objects.select_related("user")[:15],
        },
    )


def _volta(request):
    destino = destino_seguro(request, "")
    return f"?{urlencode({'next': destino})}" if destino else ""


@login_required
def publicacao_ai(request, pk):
    _require(request, "juridico.view_publicacao")
    publicacao = get_object_or_404(
        Publicacao.objects.select_related("processo", "processo__cliente", "processo__responsavel"), pk=pk
    )
    can_analyze = request.user.has_perm("juridico.change_publicacao") and feature_enabled(
        AIUsageLog.Feature.PUBLICATION
    )

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "analisar":
            _require(request, "juridico.change_publicacao")
            try:
                analisar_publicacao(publicacao, user=request.user)
                messages.success(request, "Publicação analisada pela IA.")
            except AIError as exc:
                messages.error(request, str(exc))
        elif action == "criar_tarefa":
            _require(request, "juridico.add_tarefa")
            if not publicacao.analisada_em:
                messages.error(request, "Analise a publicação antes de criar a tarefa sugerida.")
            else:
                tarefa = criar_tarefa_sugerida(publicacao, request.user)
                messages.success(request, f"Tarefa “{tarefa.titulo}” criada. Confira o vencimento.")
        elif action == "criar_prazo":
            _require(request, "juridico.change_publicacao")
            aplicar_prazo(request, publicacao)
        elif action in ("processar", "concluir", "descartar", "reabrir"):
            _require(request, "juridico.change_publicacao")
            action = "concluir" if action == "processar" else action
            publicacao.marcar(action)
            messages.success(
                request,
                {
                    "concluir": "Publicação concluída: agora ela está em Tratadas.",
                    "descartar": "Publicação descartada.",
                    "reabrir": "Publicação voltou para a fila de não tratadas.",
                }[action],
            )
            if action != "reabrir":
                # Volta para a fila de onde veio, como no Astrea.
                return redirect(destino_seguro(request, reverse("record-list", args=["publicacoes"])))
        return redirect(f"{reverse('publicacao-ai', args=[publicacao.pk])}{_volta(request)}")

    prazos = list(publicacao.prazos.select_related("responsavel")) if publicacao.pk else []
    teor = estruturar_teor(publicacao.conteudo, oab_destaque=publicacao.monitoramento)
    cadastrar_processo = ""
    encontrado = None
    if not publicacao.processo_id and publicacao.numero_processo:
        from juridico.models import ProcessoEncontrado

        encontrado = ProcessoEncontrado.objects.filter(numero_cnj=publicacao.numero_processo).first()
        if request.user.has_perm("juridico.add_processo"):
            cadastrar_processo = f"{reverse('record-create', args=['processos'])}?" + urlencode({
                "numero_cnj": publicacao.numero_processo,
                "titulo": " x ".join(p for p in (getattr(encontrado, "polo_ativo", ""), getattr(encontrado, "polo_passivo", "")) if p)[:255]
                or (teor["cabecalho"][1] if len(teor["cabecalho"]) > 1 else publicacao.titulo)[:255],
                "tribunal": publicacao.tribunal[:100],
                "vara": publicacao.orgao[:120],
                **({"encontrado": encontrado.pk} if encontrado else {}),
            })
    return render(
        request,
        "core/publicacao_ai.html",
        {
            "page_title": titulo_legivel(publicacao.titulo),
            "active_module": "publicacoes",
            "publicacao": publicacao,
            "prazos": prazos,
            "voltar": destino_seguro(request, reverse("record-list", args=["publicacoes"])),
            "can_add_prazo": request.user.has_perm("juridico.add_prazo"),
            "prazo_padrao": publicacao.prazo_ia_dias or teor["prazo_dias"] or 15,
            "contagem_prazo": _texto_contagem_padrao(publicacao, publicacao.prazo_ia_dias or teor["prazo_dias"] or 15),
            "teor": teor,
            "titulo": titulo_legivel(publicacao.titulo),
            "cadastrar_processo": cadastrar_processo,
            "encontrado": encontrado,
            "can_analyze": can_analyze,
            "ai_enabled": feature_enabled(AIUsageLog.Feature.PUBLICATION),
            "can_create_task": request.user.has_perm("juridico.add_tarefa"),
            "can_change": request.user.has_perm("juridico.change_publicacao"),
            "providencias": providencias_da_publicacao(publicacao),
        },
    )


def _texto_contagem_padrao(publicacao, dias):
    contagem, local = contar_da_publicacao(publicacao, dias)
    return descrever_contagem(local, contagem)


def _instancias(processo):
    """Instâncias do DataJud (1º grau, recurso...) com as três últimas movimentações de cada uma."""
    instancias = list(processo.instancias.all())
    for instancia in instancias:
        instancia.ultimas = list(processo.movimentacoes.filter(instancia=instancia.rotulo[:60])[:3])
    return instancias


@login_required
def processo_ai(request, pk):
    _require(request, "juridico.view_processo")
    processo = get_object_or_404(
        Processo.objects.select_related("cliente", "responsavel"), pk=pk
    )
    if request.method == "POST":
        _require(request, "juridico.change_processo")
        try:
            resumir_processo(processo, user=request.user)
            messages.success(request, "Resumo do processo atualizado pela IA.")
        except AIError as exc:
            messages.error(request, str(exc))
        return redirect("processo-ai", pk=processo.pk)

    hoje = timezone.localdate()
    timesheets = list(processo.timesheets.all())
    honorarios = processo.honorarios.exclude(status="cancelado")
    despesas = processo.despesas.all()

    def soma(queryset, **filtros):
        return queryset.filter(**filtros).aggregate(total=Sum("valor"))["total"] or 0

    financeiro = {
        "horas": sum(t.minutos for t in timesheets) / 60,
        "timesheet_valor": sum(t.valor for t in timesheets),
        "timesheet_a_faturar": sum(t.valor for t in timesheets if not t.faturado),
        "honorarios_total": soma(honorarios),
        "honorarios_a_faturar": soma(honorarios, status="a_faturar"),
        "honorarios_recebidos": soma(honorarios, status="recebido"),
        "despesas_total": soma(despesas),
        "despesas_a_reembolsar": soma(despesas, status="a_reembolsar"),
        "exito": honorarios.filter(tipo="exito").values_list("percentual_exito", flat=True),
    }
    return render(
        request,
        "core/processo_ai.html",
        {
            "page_title": processo.numero_cnj,
            "active_module": "processos",
            "processo": processo,
            "today": hoje,
            "financeiro": financeiro,
            "pecas": processo.pecas.all()[:5],
            "atendimentos": processo.atendimentos.all()[:5],
            "movimentacoes": processo.movimentacoes.all()[:10],
            "instancias": _instancias(processo),
            "recursos": processo.recursos.select_related("responsavel"),
            "recurso_status": Recurso.Status.choices,
            "pode_editar_recurso": request.user.has_perm("juridico.change_recurso"),
            "pode_criar_recurso": request.user.has_perm("juridico.add_recurso"),
            "pode_excluir_recurso": request.user.has_perm("juridico.delete_recurso"),
            "prazos_abertos": processo.prazos.filter(status="aberto").order_by("data_vencimento")[:6],
            "documentos": (
                processo.documentos_cliente.defer("conteudo").order_by("-enviado_em")[:8]
                if request.user.has_perm("crm.view_anexocliente")
                else None
            ),
            "audiencias": processo.audiencias.filter(data_hora__date__gte=hoje).order_by("data_hora")[:4],
            "can_summarize": request.user.has_perm("juridico.change_processo")
            and feature_enabled(AIUsageLog.Feature.CASE_SUMMARY),
            "ai_enabled": feature_enabled(AIUsageLog.Feature.CASE_SUMMARY),
        },
    )


@login_required
def assistant(request):
    _require(request, "juridico.change_processo")
    history = request.session.get(ASSISTANT_SESSION_KEY, [])
    processo_id = request.POST.get("processo") or request.GET.get("processo") or ""
    processo = None
    if processo_id.isdigit():
        processo = Processo.objects.filter(pk=int(processo_id)).select_related(
            "cliente", "responsavel"
        ).first()

    if request.method == "POST":
        if request.POST.get("action") == "limpar":
            request.session[ASSISTANT_SESSION_KEY] = []
            return redirect("ai-assistant")
        pergunta = (request.POST.get("pergunta") or "").strip()[:ASSISTANT_MAX_QUESTION]
        if pergunta:
            try:
                resposta = perguntar_assistente(
                    pergunta,
                    processo=processo,
                    historico=[{"role": t["role"], "content": t["content"]} for t in history],
                    user=request.user,
                )
            except AIError as exc:
                messages.error(request, str(exc))
            else:
                history = (
                    history
                    + [
                        {"role": "user", "content": pergunta},
                        {"role": "assistant", "content": resposta},
                    ]
                )[-ASSISTANT_MAX_TURNS * 2 :]
                request.session[ASSISTANT_SESSION_KEY] = history
        url = redirect("ai-assistant").url
        return redirect(f"{url}?processo={processo.pk}" if processo else url)

    return render(
        request,
        "core/ai_assistant.html",
        {
            "page_title": "Assistente jurídico",
            "active_module": "assistente",
            "history": history,
            "processo": processo,
            "processos": Processo.objects.select_related("cliente").order_by("-atualizado_em")[:200],
            "ai_enabled": feature_enabled(AIUsageLog.Feature.ASSISTANT),
            "sugestoes": [
                "Quais providências devo tomar nos próximos 7 dias?",
                "Resuma o caso em linguagem simples para enviar ao cliente.",
                "Liste os riscos processuais e os pontos fracos da nossa tese.",
                "Faça um rascunho de petição simples de juntada de documentos.",
            ],
        },
    )


@login_required
@require_POST
def ai_settings_remove(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    AIConfiguration.objects.all().delete()
    messages.success(request, "Conta de IA desconectada e chave removida do banco.")
    return redirect("ai-settings")


@login_required
def processo_ficha_pdf(request, pk):
    """Ficha completa do processo em PDF: dados, andamentos, agenda, publicações, documentos e financeiro."""
    from django.http import HttpResponse

    from .relatorios import Relatorio, gerar_pdf_secoes

    _require(request, "juridico.view_processo")
    processo = get_object_or_404(
        Processo.objects.select_related("cliente", "responsavel").prefetch_related("advogados"), pk=pk
    )
    pode = request.user.has_perm

    def nome(usuario):
        return (usuario.get_full_name() or usuario.get_username()) if usuario else ""

    def secao(titulo, colunas, linhas, limite=300):
        linhas = list(linhas)
        return (titulo, Relatorio(titulo=titulo, colunas=colunas, linhas=linhas[:limite], total_registros=len(linhas)))

    dados = [
        ("Número CNJ", processo.numero_cnj),
        ("Título", processo.titulo),
        ("Cliente", f"{processo.cliente.nome} ({processo.cliente.documento})"),
        ("Parte contrária", processo.parte_contraria),
        ("Tribunal / vara", " · ".join(v for v in (processo.tribunal, processo.vara) if v)),
        ("Área / status", f"{processo.get_area_display()} · {processo.get_status_display()}"),
        ("Responsável", nome(processo.responsavel)),
        ("Advogados", ", ".join(f"{a.nome} ({a.oab})" for a in processo.advogados.all())),
        ("Valor da causa", processo.valor_causa and f"R$ {processo.valor_causa:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")),
        ("Observações", processo.observacoes),
    ]
    if processo.resumo_ia:
        dados.append(("Resumo (IA)", processo.resumo_ia))

    secoes = []
    if pode("juridico.view_movimentacao"):
        secoes.append(secao(
            "Movimentações", [("Data", "date"), ("Descrição", "text"), ("Origem", "text")],
            ([m.data, m.descricao, m.origem] for m in processo.movimentacoes.all()),
        ))
    if pode("juridico.view_prazo"):
        secoes.append(secao(
            "Prazos", [("Vencimento", "date"), ("Prazo", "text"), ("Responsável", "text"), ("Status", "text")],
            ([p.data_vencimento, p.titulo, nome(p.responsavel), p.get_status_display()]
             for p in processo.prazos.select_related("responsavel").order_by("data_vencimento")),
        ))
    if pode("juridico.view_audiencia"):
        secoes.append(secao(
            "Audiências", [("Data e hora", "datetime"), ("Audiência", "text"), ("Local", "text"), ("Status", "text")],
            ([a.data_hora, a.titulo, a.local or a.modalidade, a.get_status_display()]
             for a in processo.audiencias.order_by("data_hora")),
        ))
    if pode("juridico.view_tarefa"):
        secoes.append(secao(
            "Tarefas", [("Vencimento", "date"), ("Tarefa", "text"), ("Responsável", "text"), ("Prioridade", "text"), ("Status", "text")],
            ([t.vencimento, t.titulo, nome(t.responsavel), t.get_prioridade_display(), t.get_status_display()]
             for t in processo.tarefas.select_related("responsavel").order_by("vencimento")),
        ))
    if pode("juridico.view_publicacao"):
        secoes.append(secao(
            "Publicações", [("Data", "date"), ("Publicação", "text"), ("Tribunal", "text"), ("Situação", "text")],
            ([p.publicada_em, p.titulo, p.tribunal, "Tratada" if p.processada else ("Descartada" if p.descartada else "Pendente")]
             for p in processo.publicacoes.all()),
        ))
    if pode("crm.view_anexocliente"):
        secoes.append(secao(
            "Documentos", [("Enviado em", "date"), ("Documento", "text"), ("Tipo", "text"), ("Válido até", "date")],
            ([d.enviado_em.date(), d.descricao or d.nome_arquivo, d.get_categoria_display(), d.validade]
             for d in processo.documentos_cliente.defer("conteudo").order_by("-enviado_em")),
        ))
    if pode("juridico.view_honorario"):
        secoes.append(secao(
            "Honorários", [("Descrição", "text"), ("Tipo", "text"), ("Vencimento", "date"), ("Status", "text"), ("Valor", "currency")],
            ([h.descricao, h.get_tipo_display(), h.vencimento, h.get_status_display(), h.valor] for h in processo.honorarios.all()),
        ))
    if pode("juridico.view_despesa"):
        secoes.append(secao(
            "Despesas", [("Data", "date"), ("Descrição", "text"), ("Status", "text"), ("Valor", "currency")],
            ([d.data, d.descricao, d.get_status_display(), d.valor] for d in processo.despesas.order_by("data")),
        ))
    if pode("juridico.view_timesheet"):
        secoes.append(secao(
            "Horas trabalhadas", [("Data", "date"), ("Atividade", "text"), ("Profissional", "text"), ("Horas", "number"), ("Valor", "currency")],
            ([t.data, t.descricao, nome(t.usuario), round(t.minutos / 60, 2), (t.valor_hora * t.minutos / 60)]
             for t in processo.timesheets.select_related("usuario").order_by("data")),
        ))

    conteudo = gerar_pdf_secoes(
        f"Ficha do processo {processo.numero_cnj}", secoes, usuario=request.user,
        subtitulo=processo.cliente.nome, dados=dados,
    )
    response = HttpResponse(conteudo, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="ficha-processo-{processo.numero_cnj}.pdf"'
    return response
