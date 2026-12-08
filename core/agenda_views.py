"""Agenda do escritório: audiências, prazos e tarefas por dia, semana ou mês."""

import calendar
from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from juridico.models import Audiencia, CompromissoPessoal, Prazo, Tarefa

from . import relatorios
from .relatorios import Relatorio, limite_de_linhas, resposta_relatorio

VISOES = (("lista", "Lista"), ("dia", "Dia"), ("semana", "Semana"), ("mes", "Mês"))
VISAO_EQUIPE = ("equipe", "Equipe")
# Situação de cada tarefa/prazo no acompanhamento da equipe.
SITUACOES = (
    ("atrasado", "Atrasado"),
    ("fazendo", "Fazendo"),
    ("a_fazer", "A fazer"),
    ("concluido", "Concluído"),
    ("perdido", "Prazo perdido"),
)
PROXIMOS_DIAS = 30
DIAS_SEMANA = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _periodo(visao, referencia):
    if visao == "dia":
        return referencia, referencia
    if visao == "semana":
        inicio = referencia - timedelta(days=referencia.weekday())
        return inicio, inicio + timedelta(days=6)
    primeiro = referencia.replace(day=1)
    ultimo = referencia.replace(day=calendar.monthrange(referencia.year, referencia.month)[1])
    # A grade do mês começa na segunda-feira e termina no domingo.
    return primeiro - timedelta(days=primeiro.weekday()), ultimo + timedelta(days=6 - ultimo.weekday())


def _navegacao(visao, referencia):
    if visao == "dia":
        return referencia - timedelta(days=1), referencia + timedelta(days=1)
    if visao == "semana":
        return referencia - timedelta(days=7), referencia + timedelta(days=7)
    anterior = (referencia.replace(day=1) - timedelta(days=1)).replace(day=1)
    proximo = (referencia.replace(day=28) + timedelta(days=4)).replace(day=1)
    return anterior, proximo


def _titulo(visao, referencia, inicio, fim):
    if visao == "dia":
        return f"{DIAS_SEMANA[referencia.weekday()]}, {referencia:%d/%m/%Y}"
    if visao == "semana":
        return f"{inicio:%d/%m} a {fim:%d/%m/%Y}"
    return f"{MESES[referencia.month - 1].capitalize()} de {referencia.year}"


def url_agenda(**params):
    """Endereço da Agenda com filtros (usado no lugar das antigas telas de Prazos e de Tarefas)."""
    limpos = [(k, v) for k, v in params.items() if v not in (None, "", [])]
    pares = []
    for chave, valor in limpos:
        pares += [(chave, v) for v in valor] if isinstance(valor, (list, tuple)) else [(chave, valor)]
    return reverse("agenda") + (f"?{urlencode(pares)}" if pares else "")


def _evento_prazo(item, hoje):
    aberto = item.status == Prazo.Status.ABERTO
    return {
        "tipo": "prazo", "rotulo": "Prazo", "pk": item.pk, "data": item.data_vencimento, "hora": "",
        "titulo": item.titulo, "detalhe": item.processo.numero_cnj if item.processo_id else "",
                "processo": item.processo.numero_cnj if item.processo_id else "",
        "responsavel": item.responsavel, "status": item.get_status_display(),
        "atrasado": aberto and item.data_vencimento < hoje, "concluido": not aberto, "pode_concluir": aberto,
        "url": reverse("record-edit", kwargs={"module": "prazos", "pk": item.pk}), "ordem": time.min,
    }


def _evento_tarefa(item, hoje):
    aberta = item.status in (Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO)
    return {
        "tipo": "tarefa", "rotulo": "Tarefa", "pk": item.pk, "data": item.vencimento, "hora": "",
        "titulo": item.titulo, "detalhe": item.processo.numero_cnj if item.processo_id else "",
                "processo": item.processo.numero_cnj if item.processo_id else "",
        "responsavel": item.responsavel, "status": item.get_status_display(),
        "atrasado": aberta and item.vencimento is not None and item.vencimento < hoje, "concluido": not aberta,
        "pode_concluir": aberta, "prioridade": item.get_prioridade_display(), "urgente": item.prioridade in ("alta", "urgente"),
        "recorrencia": item.get_recorrencia_display() if item.recorrente else "",
        "url": reverse("record-edit", kwargs={"module": "tarefas", "pk": item.pk}), "ordem": time.min,
    }


def _evento_audiencia(item):
    local = timezone.localtime(item.data_hora)
    return {
        "tipo": "audiencia", "rotulo": "Atendimento" if item.tipo == "atendimento" else "Audiência", "pk": item.pk,
        "data": local.date(), "hora": local.strftime("%H:%M"), "titulo": item.titulo,
        "detalhe": item.processo.numero_cnj if item.processo_id else (item.cliente.nome if item.cliente_id else ""),
        "processo": item.processo.numero_cnj if item.processo_id else "",
        "responsavel": item.responsavel, "status": item.get_status_display(), "atrasado": False,
        "concluido": item.status != Audiencia.Status.AGENDADA, "pode_concluir": False,
        "modalidade": item.get_modalidade_display(), "link_video": item.link_video,
        "url": reverse("record-edit", kwargs={"module": "audiencias", "pk": item.pk}), "ordem": local.time(),
    }


def _evento_pessoal(item, hoje):
    """Compromisso da agenda pessoal: só aparece para quem criou."""
    return {
        "tipo": "pessoal", "rotulo": "Pessoal", "pk": item.pk, "data": item.data,
        "hora": item.hora_inicio.strftime("%H:%M") if item.hora_inicio else "", "titulo": item.titulo,
        "detalhe": item.local, "processo": "", "responsavel": item.dono,
        "status": "Concluído" if item.concluido else "Agendado",
        "atrasado": not item.concluido and item.data < hoje, "concluido": item.concluido, "pode_concluir": not item.concluido,
        "url": reverse("agenda-pessoal-editar", args=[item.pk]), "ordem": item.hora_inicio or time.min,
    }


def _pendencias(user, pode, tipos, somente_meus, busca, hoje):
    """Visão Lista: em atraso, hoje, próximos dias e tarefas sem data (só o que está em aberto)."""
    ate = hoje + timedelta(days=PROXIMOS_DIAS)
    eventos = []
    texto = Q()
    if busca:
        texto = Q(titulo__icontains=busca) | Q(processo__numero_cnj__icontains=busca) | Q(processo__titulo__icontains=busca)
    if pode["prazos"] and "prazos" in tipos:
        qs = Prazo.objects.select_related("processo", "responsavel").filter(
            status=Prazo.Status.ABERTO, data_vencimento__lte=ate
        ).filter(texto)
        if somente_meus:
            qs = qs.filter(responsavel=user)
        eventos += [_evento_prazo(p, hoje) for p in qs]
    if pode["tarefas"] and "tarefas" in tipos:
        qs = Tarefa.objects.select_related("processo", "responsavel").filter(
            status__in=[Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO]
        ).filter(Q(vencimento__lte=ate) | Q(vencimento__isnull=True)).filter(texto)
        if somente_meus:
            qs = qs.filter(responsavel=user)
        eventos += [_evento_tarefa(t, hoje) for t in qs]
    if pode["audiencias"] and "audiencias" in tipos:
        tz = timezone.get_current_timezone()
        qs = Audiencia.objects.select_related("processo", "responsavel", "cliente").filter(
            status=Audiencia.Status.AGENDADA,
            data_hora__gte=timezone.make_aware(datetime.combine(hoje, time.min), tz),
            data_hora__lt=timezone.make_aware(datetime.combine(ate + timedelta(days=1), time.min), tz),
        ).filter(texto)
        if somente_meus:
            qs = qs.filter(responsavel=user)
        eventos += [_evento_audiencia(a) for a in qs]

    if "pessoais" in tipos:
        qs = CompromissoPessoal.objects.filter(dono=user, concluido=False, data__lte=ate)
        if busca:
            qs = qs.filter(Q(titulo__icontains=busca) | Q(local__icontains=busca))
        eventos += [_evento_pessoal(c, hoje) for c in qs]

    grupos = [
        ("atraso", "Em atraso", [e for e in eventos if e["data"] and e["data"] < hoje]),
        ("hoje", "Hoje", [e for e in eventos if e["data"] == hoje]),
        ("proximos", f"Próximos {PROXIMOS_DIAS} dias", [e for e in eventos if e["data"] and e["data"] > hoje]),
        ("sem_data", "Tarefas sem data", [e for e in eventos if not e["data"]]),
    ]
    for _, _, itens in grupos:
        itens.sort(key=lambda e: (e["data"] or date.max, e["ordem"], e["tipo"], e["titulo"]))
    return [{"chave": c, "titulo": t, "itens": i} for c, t, i in grupos if i]


def _em_atraso(user, pode, somente_meus, hoje):
    total = 0
    if pode["prazos"]:
        qs = Prazo.objects.filter(status=Prazo.Status.ABERTO, data_vencimento__lt=hoje)
        total += (qs.filter(responsavel=user) if somente_meus else qs).count()
    if pode["tarefas"]:
        qs = Tarefa.objects.filter(
            status__in=[Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO], vencimento__lt=hoje
        )
        total += (qs.filter(responsavel=user) if somente_meus else qs).count()
    return total


TIPOS_ROTULO = (("audiencias", "Audiências"), ("prazos", "Prazos"), ("tarefas", "Tarefas"), ("pessoais", "Pessoal"))


def e_gestor(user):
    """Administradores e gerentes acompanham as tarefas de toda a equipe."""
    return user.is_superuser or user.has_perm("auth.change_user")


def _situacao_tarefa(tarefa, hoje):
    if tarefa.status == Tarefa.Status.CONCLUIDA:
        return "concluido"
    if tarefa.vencimento and tarefa.vencimento < hoje:
        return "atrasado"
    return "fazendo" if tarefa.status == Tarefa.Status.EM_ANDAMENTO else "a_fazer"


def _situacao_prazo(prazo, hoje):
    if prazo.status == Prazo.Status.CONCLUIDO:
        return "concluido"
    if prazo.status == Prazo.Status.PERDIDO:
        return "perdido"
    return "atrasado" if prazo.data_vencimento < hoje else "a_fazer"


def _equipe(pode, tipos, referencia, responsavel_id, situacao, hoje):
    """Tarefas e prazos de todos no mês, mais os atrasados e as tarefas sem data ainda em aberto."""
    inicio = referencia.replace(day=1)
    fim = referencia.replace(day=calendar.monthrange(referencia.year, referencia.month)[1])
    itens = []
    if pode["tarefas"] and "tarefas" in tipos:
        abertas = [Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO]
        qs = Tarefa.objects.select_related("processo", "responsavel").exclude(status=Tarefa.Status.CANCELADA).filter(
            Q(vencimento__range=(inicio, fim))
            | Q(status__in=abertas, vencimento__lt=inicio)
            | Q(status__in=abertas, vencimento__isnull=True)
            # Concluídas no mês entram em Concluído, mesmo sem data ou com vencimento em outro mês.
            | Q(status=Tarefa.Status.CONCLUIDA, concluida_em__date__range=(inicio, fim))
        )
        if responsavel_id:
            qs = qs.filter(responsavel_id=responsavel_id)
        for t in qs:
            itens.append({
                "tipo": "tarefa", "rotulo": "Tarefa", "pk": t.pk, "titulo": t.titulo, "data": t.vencimento,
                "detalhe": t.processo.numero_cnj if t.processo_id else "", "processo": t.processo.numero_cnj if t.processo_id else "", "responsavel": t.responsavel,
                "situacao": _situacao_tarefa(t, hoje), "prioridade": t.get_prioridade_display(),
                "concluido_em": t.concluida_em,
                "url": reverse("record-edit", kwargs={"module": "tarefas", "pk": t.pk}),
            })
    if pode["prazos"] and "prazos" in tipos:
        qs = Prazo.objects.select_related("processo", "responsavel").filter(
            Q(data_vencimento__range=(inicio, fim)) | Q(status=Prazo.Status.ABERTO, data_vencimento__lt=inicio)
        )
        if responsavel_id:
            qs = qs.filter(responsavel_id=responsavel_id)
        for p in qs:
            itens.append({
                "tipo": "prazo", "rotulo": "Prazo", "pk": p.pk, "titulo": p.titulo, "data": p.data_vencimento,
                "detalhe": p.processo.numero_cnj if p.processo_id else "", "processo": p.processo.numero_cnj if p.processo_id else "", "responsavel": p.responsavel,
                "situacao": _situacao_prazo(p, hoje), "prioridade": "", "concluido_em": None,
                "url": reverse("record-edit", kwargs={"module": "prazos", "pk": p.pk}),
            })

    rotulos = dict(SITUACOES)
    resumo = {}
    for item in itens:
        item["situacao_rotulo"] = rotulos[item["situacao"]]
        pessoa = item["responsavel"]
        linha = resumo.setdefault(pessoa.pk, {"pessoa": pessoa, "total": 0, **{c: 0 for c, _ in SITUACOES}})
        linha[item["situacao"]] += 1
        linha["total"] += 1
    ordem = {c: i for i, (c, _) in enumerate(SITUACOES)}
    if situacao:
        itens = [i for i in itens if i["situacao"] == situacao]
    itens.sort(key=lambda i: (ordem[i["situacao"]], i["data"] or date.max, i["titulo"]))
    pessoas = sorted(
        resumo.values(),
        key=lambda l: (-l["atrasado"], (l["pessoa"].get_full_name() or l["pessoa"].get_username()).lower()),
    )
    totais = {c: sum(l[c] for l in pessoas) for c, _ in SITUACOES}
    totais["total"] = sum(l["total"] for l in pessoas)
    return {"itens": itens, "pessoas": pessoas, "totais": totais, "inicio": inicio, "fim": fim}


@login_required
def agenda(request):
    user = request.user
    pode = {
        "audiencias": user.has_perm("juridico.view_audiencia"),
        "prazos": user.has_perm("juridico.view_prazo"),
        "tarefas": user.has_perm("juridico.view_tarefa"),
        "pessoais": True,  # a agenda pessoal é de cada um
    }
    gestor = e_gestor(user)
    visoes = VISOES + ((VISAO_EQUIPE,) if gestor and (pode["tarefas"] or pode["prazos"]) else ())
    visao = request.GET.get("visao") if request.GET.get("visao") in dict(visoes) else "semana"
    busca = (request.GET.get("q") or "").strip()[:100]
    hoje = timezone.localdate()
    try:
        referencia = date.fromisoformat(request.GET.get("data", ""))
    except ValueError:
        referencia = hoje
    somente_meus = request.GET.get("meus") == "1"
    tipos = [t for t in request.GET.getlist("tipo") if t in pode] or [t for t, ok in pode.items() if ok]
    if visao == "equipe":
        return _agenda_equipe(request, pode, visoes, referencia, hoje)
    inicio, fim = _periodo("semana" if visao == "lista" else visao, referencia)
    pendencias = _pendencias(user, pode, tipos, somente_meus, busca, hoje) if visao == "lista" else []

    eventos = {}

    def add(dia, evento):
        eventos.setdefault(dia, []).append(evento)

    tz = timezone.get_current_timezone()
    if pode["audiencias"] and "audiencias" in tipos:
        qs = Audiencia.objects.select_related("processo", "responsavel").filter(
            data_hora__gte=timezone.make_aware(datetime.combine(inicio, time.min), tz),
            data_hora__lt=timezone.make_aware(datetime.combine(fim + timedelta(days=1), time.min), tz),
        ).exclude(status=Audiencia.Status.CANCELADA)
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            local = timezone.localtime(item.data_hora)
            add(local.date(), {
                "tipo": "audiencia", "rotulo": "Audiência", "hora": local.strftime("%H:%M"), "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "",
                "processo": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "url": reverse("record-edit", kwargs={"module": "audiencias", "pk": item.pk}), "ordem": local.time(),
            })
    if pode["prazos"] and "prazos" in tipos:
        qs = Prazo.objects.select_related("processo").filter(data_vencimento__range=(inicio, fim))
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            add(item.data_vencimento, {
                "tipo": "prazo", "rotulo": "Prazo", "hora": "", "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "",
                "processo": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "atrasado": item.status == Prazo.Status.ABERTO and item.data_vencimento < hoje,
                "concluido": item.status != Prazo.Status.ABERTO,
                "url": reverse("record-edit", kwargs={"module": "prazos", "pk": item.pk}), "ordem": time.min,
            })
    if pode["tarefas"] and "tarefas" in tipos:
        qs = Tarefa.objects.select_related("processo").filter(vencimento__range=(inicio, fim)).exclude(
            status=Tarefa.Status.CANCELADA
        )
        if somente_meus:
            qs = qs.filter(responsavel=user)
        for item in qs:
            aberta = item.status in (Tarefa.Status.PENDENTE, Tarefa.Status.EM_ANDAMENTO)
            add(item.vencimento, {
                "tipo": "tarefa", "rotulo": "Tarefa", "hora": "", "titulo": item.titulo,
                "detalhe": item.processo.numero_cnj if item.processo_id else "",
                "processo": item.processo.numero_cnj if item.processo_id else "", "status": item.get_status_display(),
                "atrasado": aberta and item.vencimento < hoje, "concluido": not aberta,
                "url": reverse("record-edit", kwargs={"module": "tarefas", "pk": item.pk}), "ordem": time.min,
            })

    if "pessoais" in tipos:
        for item in CompromissoPessoal.objects.filter(dono=user, data__range=(inicio, fim)):
            add(item.data, _evento_pessoal(item, hoje))

    dias = []
    atual = inicio
    while atual <= fim:
        lista = sorted(eventos.get(atual, []), key=lambda e: (e["ordem"], e["tipo"], e["titulo"]))
        dias.append({
            "data": atual, "eventos": lista, "hoje": atual == hoje, "fora_do_mes": visao == "mes" and atual.month != referencia.month,
            "nome": DIAS_SEMANA[atual.weekday()],
        })
        atual += timedelta(days=1)
    semanas = [dias[i:i + 7] for i in range(0, len(dias), 7)] if visao == "mes" else []
    anterior, proximo = _navegacao(visao, referencia)
    total = sum(len(d["eventos"]) for d in dias if not d["fora_do_mes"])
    if visao == "lista":
        titulo = "Pendências"
    else:
        titulo = _titulo(visao, referencia, inicio, fim)
    return render(
        request,
        "core/agenda.html",
        {
            "page_title": "Agenda",
            "active_module": "agenda",
            "pendencias": pendencias,
            "total_lista": sum(len(g["itens"]) for g in pendencias),
            "busca": busca,
            "em_atraso": _em_atraso(user, pode, somente_meus, hoje),
            "url_atraso": url_agenda(visao="lista", meus="1" if somente_meus else ""),
            "voltar": request.get_full_path(),
            "pode_concluir": {
                "prazo": user.has_perm("juridico.change_prazo"),
                "tarefa": user.has_perm("juridico.change_tarefa"),
            },
            "pode_quadro": pode["tarefas"],
            "visao": visao,
            "visoes": visoes,
            "referencia": referencia,
            "titulo_periodo": titulo,
            "dias": dias,
            "semanas": semanas,
            "dias_semana": DIAS_SEMANA,
            "anterior": anterior,
            "proximo": proximo,
            "hoje": hoje,
            "somente_meus": somente_meus,
            "tipos": tipos,
            "pode": pode,
            "total": total,
            "consulta": _consulta(request),
            "links_novos": [
                (rotulo, reverse("record-create", kwargs={"module": modulo}))
                for chave, modulo, rotulo, perm in (
                    ("audiencias", "audiencias", "Audiência", "juridico.add_audiencia"),
                    ("prazos", "prazos", "Prazo", "juridico.add_prazo"),
                    ("tarefas", "tarefas", "Tarefa", "juridico.add_tarefa"),
                )
                if user.has_perm(perm)
            ] + [("Compromisso pessoal", reverse("agenda-pessoal-novo"))],
        },
    )


def _agenda_equipe(request, pode, visoes, referencia, hoje):
    from django.contrib.auth import get_user_model

    tipos_equipe = [t for t in request.GET.getlist("tipo") if t in ("tarefas", "prazos") and pode[t]]
    tipos_equipe = tipos_equipe or [t for t in ("tarefas", "prazos") if pode[t]]
    responsavel = request.GET.get("responsavel", "")
    responsavel_id = int(responsavel) if responsavel.isdigit() else None
    situacao = request.GET.get("situacao", "")
    situacao = situacao if situacao in dict(SITUACOES) else ""
    dados = _equipe(pode, tipos_equipe, referencia, responsavel_id, situacao, hoje)
    titulo = f"Equipe · {MESES[referencia.month - 1]} de {referencia.year}"
    usuarios = get_user_model().objects.filter(is_active=True).order_by("first_name", "username")

    def nome(pessoa):
        return (pessoa.get_full_name() or pessoa.get_username()) if pessoa else ""

    if relatorios.formato_pedido(request):
        escolhido = next((u for u in usuarios if u.pk == responsavel_id), None)
        return relatorios.exportar(
            request,
            f"Agenda - {titulo}",
            [("Responsável", "text"), ("Situação", "text"), ("Tipo", "text"), ("Título", "text"),
             ("Vencimento", "date"), ("Processo", "text"), ("Prioridade", "text"), ("Concluída em", "datetime")],
            [
                [nome(i["responsavel"]), i["situacao_rotulo"], i["rotulo"], i["titulo"], i["data"], i["detalhe"],
                 i["prioridade"], i["concluido_em"]]
                for i in dados["itens"]
            ],
            filtros=relatorios.filtros_usados(
                ("Tipos", ", ".join(dict(TIPOS_ROTULO)[t] for t in tipos_equipe)),
                ("Responsável", nome(escolhido)),
                ("Situação", dict(SITUACOES).get(situacao, "")),
            ),
        )
    anterior, proximo = _navegacao("mes", referencia)
    return render(
        request,
        "core/agenda.html",
        {
            "page_title": "Agenda da equipe",
            "active_module": "agenda",
            "visao": "equipe",
            "visoes": visoes,
            "titulo_periodo": titulo,
            "referencia": referencia,
            "anterior": anterior,
            "proximo": proximo,
            "hoje": hoje,
            "tipos": tipos_equipe,
            "pode": {**pode, "audiencias": False, "pessoais": False},
            "equipe": dados,
            "situacoes": SITUACOES,
            "situacao": situacao,
            "responsavel": responsavel_id,
            "usuarios": usuarios,
            "voltar": request.get_full_path(),
            "pode_concluir": {
                "prazo": request.user.has_perm("juridico.change_prazo"),
                "tarefa": request.user.has_perm("juridico.change_tarefa"),
            },
            "pode_quadro": pode["tarefas"],
            "links_novos": [],
        },
    )


@login_required
@require_POST
def concluir(request, tipo, pk):
    """Botão "Concluir" da Agenda para prazos e tarefas (tarefa recorrente gera a próxima)."""
    destino = request.POST.get("next", "")
    if not (destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure())):
        destino = url_agenda(visao="lista")
    if tipo == "prazo":
        if not request.user.has_perm("juridico.change_prazo"):
            raise PermissionDenied
        prazo = get_object_or_404(Prazo, pk=pk)
        prazo.status = Prazo.Status.CONCLUIDO
        prazo.save(update_fields=["status"])
        messages.success(request, f"Prazo “{prazo.titulo}” concluído.")
    elif tipo == "tarefa":
        if not request.user.has_perm("juridico.change_tarefa"):
            raise PermissionDenied
        tarefa = get_object_or_404(Tarefa, pk=pk)
        tarefa.status = Tarefa.Status.CONCLUIDA
        tarefa.concluida_em = timezone.now()
        tarefa.save(update_fields=["status", "concluida_em"])
        messages.success(request, f"Tarefa “{tarefa.titulo}” concluída.")
        proxima = getattr(tarefa, "proxima_ocorrencia", None)
        if proxima:
            messages.info(request, f"Tarefa recorrente: a próxima foi agendada para {proxima.vencimento:%d/%m/%Y}.")
    elif tipo == "pessoal":
        compromisso = get_object_or_404(CompromissoPessoal, pk=pk, dono=request.user)
        compromisso.concluido = True
        compromisso.save(update_fields=["concluido"])
        messages.success(request, f"Compromisso “{compromisso.titulo}” concluído.")
    else:
        raise PermissionDenied
    return redirect(destino)


def _consulta(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


def _nome(usuario):
    return (usuario.get_full_name() or usuario.get_username()) if usuario else ""


@login_required
def agenda_relatorio(request, formato):
    """Relatório da Agenda com a mesma visão, período, tipos e filtros da tela."""
    user = request.user
    pode = {
        "audiencias": user.has_perm("juridico.view_audiencia"),
        "prazos": user.has_perm("juridico.view_prazo"),
        "tarefas": user.has_perm("juridico.view_tarefa"),
        "pessoais": True,
    }
    visao = request.GET.get("visao") if request.GET.get("visao") in dict(VISOES) else "semana"
    busca = (request.GET.get("q") or "").strip()[:100]
    hoje = timezone.localdate()
    try:
        referencia = date.fromisoformat(request.GET.get("data", ""))
    except ValueError:
        referencia = hoje
    somente_meus = request.GET.get("meus") == "1"
    tipos = [t for t in request.GET.getlist("tipo") if t in pode] or [t for t, ok in pode.items() if ok]
    nomes = {"audiencias": "Audiências", "prazos": "Prazos", "tarefas": "Tarefas", "pessoais": "Agenda pessoal"}
    filtros = ["Tipos: " + ", ".join(nomes[t] for t in tipos)]

    if visao == "lista":
        eventos = []
        for grupo in _pendencias(user, pode, tipos, somente_meus, busca, hoje):
            eventos += [(grupo["titulo"], e) for e in grupo["itens"]]
        filtros.insert(0, f"Pendências em aberto até {hoje + timedelta(days=PROXIMOS_DIAS):%d/%m/%Y}")
    else:
        inicio, fim = _periodo(visao, referencia)
        if visao == "mes":
            inicio = referencia.replace(day=1)
            fim = referencia.replace(day=calendar.monthrange(referencia.year, referencia.month)[1])
        tz = timezone.get_current_timezone()
        lista = []
        if pode["audiencias"] and "audiencias" in tipos:
            qs = Audiencia.objects.select_related("processo", "responsavel", "cliente").filter(
                data_hora__gte=timezone.make_aware(datetime.combine(inicio, time.min), tz),
                data_hora__lt=timezone.make_aware(datetime.combine(fim + timedelta(days=1), time.min), tz),
            ).exclude(status=Audiencia.Status.CANCELADA)
            lista += [_evento_audiencia(a) for a in (qs.filter(responsavel=user) if somente_meus else qs)]
        if pode["prazos"] and "prazos" in tipos:
            qs = Prazo.objects.select_related("processo", "responsavel").filter(data_vencimento__range=(inicio, fim))
            lista += [_evento_prazo(p, hoje) for p in (qs.filter(responsavel=user) if somente_meus else qs)]
        if pode["tarefas"] and "tarefas" in tipos:
            qs = Tarefa.objects.select_related("processo", "responsavel").filter(
                vencimento__range=(inicio, fim)
            ).exclude(status=Tarefa.Status.CANCELADA)
            lista += [_evento_tarefa(t, hoje) for t in (qs.filter(responsavel=user) if somente_meus else qs)]
        if "pessoais" in tipos:
            lista += [_evento_pessoal(c, hoje) for c in CompromissoPessoal.objects.filter(dono=user, data__range=(inicio, fim))]
        if busca:
            termo = busca.lower()
            lista = [e for e in lista if termo in e["titulo"].lower() or termo in (e["detalhe"] or "").lower()]
        lista.sort(key=lambda e: (e["data"] or date.max, e["ordem"], e["tipo"], e["titulo"]))
        eventos = [("", e) for e in lista]
        filtros.insert(0, f"Período: {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}")
    if busca:
        filtros.append(f"Busca: {busca}")
    if somente_meus:
        filtros.append("Só os meus")

    linhas = []
    for grupo, evento in eventos:
        situacao = evento["status"] + (" (atrasado)" if evento.get("atrasado") else "")
        linha = [evento["data"], evento["hora"], evento["rotulo"], evento["titulo"], evento["detalhe"],
                 _nome(evento["responsavel"]), situacao]
        linhas.append(([grupo] if visao == "lista" else []) + linha)
    colunas = [("Data", "date"), ("Hora", "text"), ("Tipo", "text"), ("Compromisso", "text"),
               ("Processo / cliente", "text"), ("Responsável", "text"), ("Situação", "text")]
    if visao == "lista":
        colunas = [("Grupo", "text")] + colunas
    relatorio = Relatorio(
        titulo="Agenda", colunas=colunas, linhas=linhas[: limite_de_linhas(formato)], filtros=filtros,
        usuario=user, total_registros=len(linhas),
    )
    return resposta_relatorio(relatorio, formato)


# --- Agenda pessoal: só o dono vê, cria, altera e exclui -----------------------------------------------


def _form_pessoal():
    from django import forms

    class CompromissoPessoalForm(forms.ModelForm):
        class Meta:
            model = CompromissoPessoal
            fields = ("titulo", "data", "hora_inicio", "hora_fim", "local", "observacoes", "concluido")
            widgets = {
                "data": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                "hora_inicio": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
                "hora_fim": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
                "observacoes": forms.Textarea(attrs={"rows": 4}),
            }

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for campo in self.fields.values():
                css = "form-checkbox" if isinstance(campo.widget, forms.CheckboxInput) else "form-control"
                campo.widget.attrs.setdefault("class", css)

    return CompromissoPessoalForm


def _destino(request):
    destino = request.POST.get("next") or request.GET.get("next") or ""
    if destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return destino
    return reverse("agenda") + "?tipo=pessoais"


@login_required
def pessoal_editar(request, pk=None):
    compromisso = get_object_or_404(CompromissoPessoal, pk=pk, dono=request.user) if pk else None
    Form = _form_pessoal()
    if request.method == "POST":
        form = Form(request.POST, instance=compromisso)
        if form.is_valid():
            item = form.save(commit=False)
            item.dono = request.user
            item.save()
            messages.success(request, f"Compromisso pessoal “{item.titulo}” salvo. Só você vê esta agenda.")
            return redirect(_destino(request))
    else:
        inicial = {}
        try:
            inicial["data"] = date.fromisoformat(request.GET.get("data", ""))
        except ValueError:
            inicial["data"] = timezone.localdate()
        form = Form(instance=compromisso, initial=None if compromisso else inicial)
    return render(request, "core/agenda_pessoal_form.html", {
        "page_title": "Compromisso pessoal",
        "active_module": "agenda",
        "form": form,
        "compromisso": compromisso,
        "voltar": _destino(request),
    })


@login_required
@require_POST
def pessoal_excluir(request, pk):
    compromisso = get_object_or_404(CompromissoPessoal, pk=pk, dono=request.user)
    compromisso.delete()
    messages.success(request, "Compromisso pessoal excluído.")
    return redirect(_destino(request))
