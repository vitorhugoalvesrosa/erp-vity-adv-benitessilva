"""Publicações: fila de não tratadas, tratadas e descartadas, no estilo de triagem do Astrea."""

from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from juridico.models import Prazo, Publicacao, Tarefa
from juridico.teor import estruturar_teor, titulo_legivel

from .forms import PrazoForm, TarefaForm

ABAS = (
    ("pendentes", "Não tratadas"),
    ("tratadas", "Tratadas"),
    ("descartadas", "Descartadas"),
    ("todas", "Todas"),
)
ACOES = {
    "concluir": "concluída{s} e marcada{s} como tratada{s}",
    "descartar": "descartada{s}",
    "reabrir": "de volta à fila de não tratadas",
}
BUSCA = (
    "titulo", "conteudo", "monitoramento", "tribunal", "orgao", "numero_processo",
    "processo__numero_cnj", "processo__titulo", "processo__cliente__nome",
)


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def destino_seguro(request, padrao):
    destino = request.POST.get("next") or request.GET.get("next") or ""
    if destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return destino
    return padrao


def _data(texto):
    try:
        return date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def kpis():
    hoje = timezone.localdate()
    pendentes = Publicacao.objects.filter(processada=False, descartada=False)
    return {
        "nao_tratadas_hoje": pendentes.filter(publicada_em=hoje).count(),
        "nao_tratadas": pendentes.count(),
        "urgentes": pendentes.filter(Q(urgente=True) | Q(urgente_ia=True)).count(),
        "tratadas_hoje": Publicacao.objects.filter(processada=True, tratada_em__date=hoje).count(),
        "descartadas_hoje": Publicacao.objects.filter(descartada=True, tratada_em__date=hoje).count(),
    }


def vencimento_da_publicacao(publicacao, dias):
    """(vencimento, local, contagem): CPC em dias úteis ou CPP em dias corridos, conforme o processo."""
    from juridico.feriados import contar_da_publicacao

    contagem, local = contar_da_publicacao(publicacao, dias)
    return contagem.vencimento, local, contagem


def titulo_do_prazo(publicacao, dias, texto=""):
    """O texto do tratamento digitado vem primeiro: é o que aparece na agenda."""
    texto = " ".join((texto or "").split())
    return (texto or publicacao.providencia_ia or f"Prazo de {dias} dias — {publicacao.tipo_comunicacao or publicacao.titulo}")[:255]


def criar_prazo(publicacao, dias, responsavel, texto=""):
    """Prazo contado a partir da publicação, com os feriados do local do processo."""
    from juridico.feriados import descrever_contagem

    vencimento, local, contagem = vencimento_da_publicacao(publicacao, dias)
    titulo = titulo_do_prazo(publicacao, dias, texto)
    observacoes = (
        f"Criado a partir da publicação de {publicacao.publicada_em:%d/%m/%Y} ({publicacao.tribunal}"
        f"{' · ' + publicacao.orgao if publicacao.orgao else ''}). "
        + descrever_contagem(local, contagem)
    )
    if publicacao.prazo_ia_fundamento:
        observacoes += f"\nFundamento sugerido: {publicacao.prazo_ia_fundamento}"
    processo = publicacao.processo
    return Prazo.objects.create(
        processo=processo,
        publicacao=publicacao,
        titulo=titulo,
        responsavel=processo.responsavel if processo and processo.responsavel_id else responsavel,
        data_vencimento=vencimento,
        observacoes=observacoes,
    )


def _filtrar(request):
    """Aba e filtros da fila de publicações (usados também no relatório)."""
    aba = request.GET.get("status") or "pendentes"
    if aba not in dict(ABAS):
        aba = "pendentes"
    queryset = Publicacao.objects.select_related("processo", "processo__cliente", "processo__responsavel").annotate(
        total_prazos=Count("prazos")
    )
    if aba == "pendentes":
        queryset = queryset.filter(processada=False, descartada=False)
    elif aba == "tratadas":
        queryset = queryset.filter(processada=True)
    elif aba == "descartadas":
        queryset = queryset.filter(descartada=True)

    busca = request.GET.get("q", "").strip()
    if busca:
        filtro = Q()
        for campo in BUSCA:
            filtro |= Q(**{f"{campo}__icontains": busca})
        queryset = queryset.filter(filtro)
    tribunal = request.GET.get("tribunal", "").strip()
    if tribunal:
        queryset = queryset.filter(tribunal=tribunal)
    de, ate = _data(request.GET.get("de")), _data(request.GET.get("ate"))
    if de:
        queryset = queryset.filter(publicada_em__gte=de)
    if ate:
        queryset = queryset.filter(publicada_em__lte=ate)
    if request.GET.get("urgentes") == "1":
        queryset = queryset.filter(Q(urgente=True) | Q(urgente_ia=True))

    # Mais recentes primeiro em todas as abas; "Mais antigas primeiro" continua disponível no filtro.
    ordem = request.GET.get("ordem") or "recentes"
    if ordem == "antigas":
        queryset = queryset.order_by("publicada_em", "capturada_em", "pk")
    else:
        queryset = queryset.order_by("-publicada_em", "-capturada_em", "-pk")

    return {"queryset": queryset, "aba": aba, "busca": busca, "tribunal": tribunal, "de": de, "ate": ate, "ordem": ordem}


@login_required
def lista(request):
    _require(request, "juridico.view_publicacao")
    filtrado = _filtrar(request)
    queryset, aba, busca, tribunal, de, ate, ordem = (
        filtrado["queryset"], filtrado["aba"], filtrado["busca"], filtrado["tribunal"],
        filtrado["de"], filtrado["ate"], filtrado["ordem"],
    )
    page_obj = Paginator(queryset, 25).get_page(request.GET.get("page"))
    hoje = timezone.localdate()
    grupos = []
    for publicacao in page_obj.object_list:
        if not grupos or grupos[-1]["data"] != publicacao.publicada_em:
            grupos.append({"data": publicacao.publicada_em, "itens": []})
        grupos[-1]["itens"].append(publicacao)

    filtros = request.GET.copy()
    filtros.pop("page", None)
    filtros_sem_aba = filtros.copy()
    filtros_sem_aba.pop("status", None)
    return render(
        request,
        "core/publicacoes.html",
        {
            "page_title": "Publicações",
            "active_module": "publicacoes",
            "publication_kpis": kpis(),
            "status_filter": aba,
            "abas": ABAS,
            "grupos": grupos,
            "page_obj": page_obj,
            "search": busca,
            "tribunal": tribunal,
            "tribunais": Publicacao.objects.exclude(tribunal="").order_by("tribunal").values_list("tribunal", flat=True).distinct(),
            "de": request.GET.get("de", ""),
            "ate": request.GET.get("ate", ""),
            "ordem": ordem,
            "urgentes": request.GET.get("urgentes") == "1",
            "query_string": filtros.urlencode(),
            "query_sem_aba": filtros_sem_aba.urlencode(),
            "today": hoje,
            "yesterday": hoje - timedelta(days=1),
            "can_change": request.user.has_perm("juridico.change_publicacao"),
            "can_add": request.user.has_perm("juridico.add_publicacao"),
            "can_add_prazo": request.user.has_perm("juridico.add_prazo"),
            "has_filters": bool(busca or tribunal or de or ate or request.GET.get("urgentes")),
        },
    )


@login_required
@require_POST
def lote(request):
    """Concluir, descartar ou reabrir várias publicações de uma vez."""
    _require(request, "juridico.change_publicacao")
    acao = request.POST.get("acao")
    ids = [pk for pk in request.POST.getlist("ids") if pk.isdigit()]
    voltar = destino_seguro(request, reverse("record-list", args=["publicacoes"]))
    if acao not in ACOES or not ids:
        messages.error(request, "Selecione ao menos uma publicação e a ação.")
        return redirect(voltar)
    publicacoes = list(Publicacao.objects.filter(pk__in=ids))
    for publicacao in publicacoes:
        publicacao.marcar(acao)
    total = len(publicacoes)
    plural = "s" if total != 1 else ""
    messages.success(request, f"{total} publicação{'ões' if plural else ''} {ACOES[acao].format(s=plural)}.")
    return redirect(voltar)


@login_required
@require_POST
def tratar(request, pk):
    """Ações rápidas a partir da fila: concluir, descartar, reabrir ou aplicar o prazo sugerido."""
    _require(request, "juridico.change_publicacao")
    publicacao = Publicacao.objects.select_related("processo").filter(pk=pk).first()
    voltar = destino_seguro(request, reverse("record-list", args=["publicacoes"]))
    if not publicacao:
        messages.error(request, "Publicação não encontrada.")
        return redirect(voltar)
    acao = request.POST.get("acao")
    if acao in ACOES:
        publicacao.marcar(acao)
        messages.success(request, f"“{publicacao.titulo}” {ACOES[acao].format(s='')}.")
    elif acao == "criar_prazo":
        aplicar_prazo(request, publicacao)
    return redirect(voltar)


def aplicar_prazo(request, publicacao):
    _require(request, "juridico.add_prazo")
    try:
        dias = int(request.POST.get("dias") or publicacao.prazo_ia_dias or 0)
    except ValueError:
        dias = 0
    if not 1 <= dias <= 365:
        messages.error(request, "Informe o prazo em dias (de 1 a 365).")
        return None
    texto = request.POST.get("titulo", "")
    vencimento = vencimento_da_publicacao(publicacao, dias)[0]
    repetido = publicacao.prazos.filter(
        data_vencimento=vencimento, titulo=titulo_do_prazo(publicacao, dias, texto), status=Prazo.Status.ABERTO
    ).first()
    if repetido:
        messages.warning(
            request,
            f"Já existe o prazo “{repetido.titulo}” vencendo em {vencimento:%d/%m/%Y} para esta publicação; "
            "nada foi criado. Para mudar, use Editar.",
        )
        return repetido
    from juridico.feriados import e_penal

    prazo = criar_prazo(publicacao, dias, request.user, texto)
    messages.success(
        request,
        f"Prazo de {dias} dias {'corridos (processo penal)' if e_penal(publicacao) else 'úteis'} criado "
        f"(“{prazo.titulo}”), "
        f"vencendo em {prazo.data_vencimento:%d/%m/%Y}. "
        "Quando terminar de tratar, conclua a publicação.",
    )
    return prazo


# ---------------------------------------------------------------- Nova tarefa / prazo a partir da publicação

TIPOS_PROVIDENCIA = {
    "tarefa": {"form": TarefaForm, "permissao": "juridico.add_tarefa", "rotulo": "tarefa"},
    "prazo": {"form": PrazoForm, "permissao": "juridico.add_prazo", "rotulo": "prazo"},
}


class _MarcarTratada(forms.Form):
    marcar_tratada = forms.BooleanField(
        label="Marcar a publicação como tratada",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-checkbox"}),
    )


def _texto_contagem(publicacao):
    """Explica, no formulário, como o vencimento sugerido foi contado."""
    from juridico.feriados import descrever_contagem

    teor = estruturar_teor(publicacao.conteudo, oab_destaque=publicacao.monitoramento)
    dias = publicacao.prazo_ia_dias or teor["prazo_dias"]
    if not dias:
        return "Sem prazo identificado na publicação: informe o vencimento."
    _, local, contagem = vencimento_da_publicacao(publicacao, dias)
    return descrever_contagem(local, contagem)


def _iniciais(publicacao, tipo, usuario):
    processo = publicacao.processo
    titulo = publicacao.providencia_ia or f"Tratar publicação: {publicacao.titulo}"
    teor = estruturar_teor(publicacao.conteudo, oab_destaque=publicacao.monitoramento)
    dias = publicacao.prazo_ia_dias or teor["prazo_dias"]
    vencimento = vencimento_da_publicacao(publicacao, dias)[0] if dias else None
    iniciais = {
        "processo": processo.pk if processo else None,
        "titulo": titulo[:255],
        "responsavel": processo.responsavel_id if processo else usuario.pk,
    }
    if tipo == "tarefa":
        urgente = publicacao.urgente or publicacao.urgente_ia
        iniciais.update(
            {
                # A descrição é um campo novo, em branco: o teor fica no alto da página, só para consulta.
                "descricao": "",
                "prioridade": Tarefa.Prioridade.URGENTE if urgente else Tarefa.Prioridade.ALTA,
                "vencimento": vencimento,
            }
        )
    else:
        iniciais.update({"observacoes": "", "data_vencimento": vencimento})
    return iniciais


@login_required
def publicacao_providencia(request, pk):
    if not request.user.has_perm("juridico.view_publicacao"):
        raise PermissionDenied
    publicacao = get_object_or_404(Publicacao.objects.select_related("processo"), pk=pk)
    tipo = request.GET.get("tipo", "tarefa")
    if tipo not in TIPOS_PROVIDENCIA:
        tipo = "tarefa"
    config = TIPOS_PROVIDENCIA[tipo]
    if not request.user.has_perm(config["permissao"]):
        raise PermissionDenied
    pode_tratar = request.user.has_perm("juridico.change_publicacao")

    dados = request.POST if request.method == "POST" else None
    form = config["form"](dados, initial=None if dados else _iniciais(publicacao, tipo, request.user))
    extra = _MarcarTratada(
        dados,
        initial={"marcar_tratada": not (publicacao.processada or publicacao.descartada)},
        prefix="pub",
    )
    if not pode_tratar:
        extra.fields.pop("marcar_tratada")
    if not publicacao.processo:
        form.fields["processo"].help_text = (
            "A publicação ainda não tem processo: escolha um para vincular os dois, "
            "ou deixe em branco e vincule depois, ao cadastrar o processo."
        )

    if request.method == "POST" and form.is_valid() and extra.is_valid():
        with transaction.atomic():
            registro = form.save(commit=False)
            registro.publicacao = publicacao
            registro.save()
            form.save_m2m()
            alterados = []
            if not publicacao.processo_id and registro.processo_id:
                publicacao.processo_id = registro.processo_id
                alterados.append("processo")
            if alterados:
                publicacao.save(update_fields=alterados)
            if extra.cleaned_data.get("marcar_tratada") and not publicacao.processada:
                publicacao.marcar("concluir")
        texto = f"{config['rotulo'].capitalize()} “{registro.titulo}” criad{'a' if tipo == 'tarefa' else 'o'}"
        if "processo" in alterados:
            texto += " e publicação vinculada ao processo"
        elif not registro.processo_id:
            texto += ", sem processo vinculado"
        messages.success(request, texto + ".")
        return redirect("publicacao-ai", pk=publicacao.pk)

    return render(
        request,
        "core/publicacao_providencia.html",
        {
            "page_title": f"Nov{'a' if tipo == 'tarefa' else 'o'} {config['rotulo']} da publicação",
            "active_module": "publicacoes",
            "publicacao": publicacao,
            "titulo_publicacao": titulo_legivel(publicacao.titulo),
            "teor": estruturar_teor(publicacao.conteudo, oab_destaque=publicacao.monitoramento),
            "contagem": _texto_contagem(publicacao),
            "tipo": tipo,
            "form": form,
            "extra": extra,
            "pode_tarefa": request.user.has_perm("juridico.add_tarefa"),
            "pode_prazo": request.user.has_perm("juridico.add_prazo"),
        },
    )


def providencias_da_publicacao(publicacao):
    """Tarefas e prazos criados a partir da publicação, para a tela de detalhe."""
    tarefas = list(publicacao.tarefas.select_related("responsavel").order_by("-criada_em"))
    prazos = list(publicacao.prazos.select_related("responsavel").order_by("data_vencimento"))
    for item in tarefas:
        item.tipo = "tarefa"
    for item in prazos:
        item.tipo = "prazo"
    return tarefas + prazos


@login_required
def relatorio(request, formato):
    from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

    _require(request, "juridico.view_publicacao")
    filtrado = _filtrar(request)
    queryset = filtrado["queryset"]
    total = queryset.count()
    linhas = []
    for pub in queryset.defer("conteudo")[: limite_de_linhas(formato)]:
        situacao = "Tratada" if pub.processada else ("Descartada" if pub.descartada else "Não tratada")
        linhas.append([
            pub.publicada_em, pub.titulo, pub.tribunal,
            pub.processo.numero_cnj if pub.processo_id else "",
            pub.processo.cliente.nome if pub.processo_id else "",
            "Sim" if (pub.urgente or pub.urgente_ia) else "", situacao, pub.total_prazos,
        ])
    filtros = [f"Aba: {dict(ABAS)[filtrado['aba']]}"]
    if filtrado["busca"]:
        filtros.append(f"Busca: {filtrado['busca']}")
    if filtrado["tribunal"]:
        filtros.append(f"Tribunal: {filtrado['tribunal']}")
    if filtrado["de"] or filtrado["ate"]:
        filtros.append(
            "Período: " + (f"{filtrado['de']:%d/%m/%Y}" if filtrado["de"] else "…")
            + " a " + (f"{filtrado['ate']:%d/%m/%Y}" if filtrado["ate"] else "…")
        )
    if request.GET.get("urgentes") == "1":
        filtros.append("Só urgentes")
    relatorio = Relatorio(
        titulo="Publicações",
        colunas=[("Data", "date"), ("Publicação", "text"), ("Tribunal", "text"), ("Processo", "text"),
                 ("Cliente", "text"), ("Urgente", "text"), ("Situação", "text"), ("Prazos", "number")],
        linhas=linhas, filtros=filtros, usuario=request.user, total_registros=total,
    )
    return resposta_relatorio(relatorio, formato)
