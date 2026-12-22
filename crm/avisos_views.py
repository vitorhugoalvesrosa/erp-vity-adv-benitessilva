"""Telas dos avisos aos clientes pelo WhatsApp: fila de revisão, histórico e configuração."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import avisos as avisos_service
from .forms import AvisosWhatsAppConfigForm
from .models import AvisosWhatsAppConfig, AvisoWhatsApp, Conta

PERM_VER = "crm.view_conversawhatsapp"
PERM_ATENDER = "crm.change_conversawhatsapp"
Status = AvisoWhatsApp.Status

ABAS = (
    ("revisao", "Para revisar", (Status.REVISAO,)),
    ("fila", "Na fila", (Status.FILA,)),
    ("enviados", "Enviados", (Status.ENVIADO,)),
    ("outros", "Erros e cancelados", (Status.ERRO, Status.CANCELADO)),
)


def _require(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


@login_required
def avisos(request):
    _require(request, PERM_VER)
    if request.method == "POST":
        _require(request, PERM_ATENDER)
        return _acao(request)

    aba = request.GET.get("aba") or "revisao"
    status = dict((chave, sts) for chave, _, sts in ABAS).get(aba)
    if status is None:
        aba, status = "revisao", (Status.REVISAO,)
    contagem = dict(AvisoWhatsApp.objects.values_list("status").annotate(n=Count("pk")))
    abas = [
        {"chave": chave, "rotulo": rotulo, "total": sum(contagem.get(s, 0) for s in sts), "ativa": chave == aba}
        for chave, rotulo, sts in ABAS
    ]
    lista = AvisoWhatsApp.objects.filter(status__in=status).select_related("conta", "conversa", "revisado_por")
    lista = lista.order_by("criado_em", "pk") if aba in ("revisao", "fila") else lista.order_by("-criado_em", "-pk")
    return render(
        request,
        "crm/whatsapp/avisos.html",
        {
            "page_title": "Avisos aos clientes",
            "active_module": "whatsapp",
            "config": AvisosWhatsAppConfig.atual(),
            "abas": abas,
            "aba": aba,
            "avisos": lista[:200],
            "pode_atender": request.user.has_perm(PERM_ATENDER),
            "clientes_autorizados": Conta.objects.filter(aceita_avisos_whatsapp=True).count(),
        },
    )


def _acao(request):
    action = request.POST.get("action", "")
    aba = request.POST.get("aba") or "revisao"
    voltar = redirect(f"{request.path}?aba={aba}")

    if action == "aprovar_todos":
        n = AvisoWhatsApp.objects.filter(status=Status.REVISAO).update(status=Status.FILA, revisado_por=request.user)
        messages.success(request, f"{n} aviso(s) aprovado(s). Eles saem aos poucos, no horário configurado.")
        return voltar

    aviso = get_object_or_404(AvisoWhatsApp, pk=request.POST.get("aviso"))
    if action == "aprovar" and aviso.status == Status.REVISAO:
        texto = (request.POST.get("texto") or "").strip()
        if not texto:
            messages.error(request, "A mensagem não pode ficar vazia.")
            return voltar
        if len(texto) > 4096:
            messages.error(request, "A mensagem passa do limite de 4.096 caracteres do WhatsApp.")
            return voltar
        aviso.texto = texto
        aviso.status = Status.FILA
        aviso.revisado_por = request.user
        aviso.save(update_fields=["texto", "status", "revisado_por"])
        messages.success(request, f"Aviso para {aviso.conta.nome} aprovado.")
    elif action == "cancelar" and aviso.status in (Status.REVISAO, Status.FILA, Status.ERRO):
        aviso.status = Status.CANCELADO
        aviso.erro = f"Cancelado por {request.user.get_username()} em {timezone.localtime():%d/%m/%Y %H:%M}."
        aviso.revisado_por = request.user
        aviso.save(update_fields=["status", "erro", "revisado_por"])
        messages.success(request, "Aviso cancelado.")
    elif action == "reenviar" and aviso.status == Status.ERRO:
        aviso.status = Status.FILA
        aviso.erro = ""
        aviso.revisado_por = request.user
        aviso.save(update_fields=["status", "erro", "revisado_por"])
        messages.success(request, "Aviso de volta à fila.")
    else:
        messages.error(request, "Esse aviso já mudou de situação. Atualize a página.")
    return voltar


@login_required
def configuracao(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    config = AvisosWhatsAppConfig.atual()
    if request.method == "POST" and request.POST.get("action") == "gerar":
        criados = avisos_service.gerar()
        total = sum(criados.values())
        if not config.ativo:
            messages.error(request, "Ligue os avisos e salve antes de gerar.")
        else:
            messages.success(
                request,
                f"{total} aviso(s) novo(s)." if total else "Nenhum aviso novo: nada vencendo ou nenhum cliente autorizado.",
            )
        return redirect("whatsapp-avisos")
    form = AvisosWhatsAppConfigForm(request.POST or None, instance=config)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Configuração dos avisos salva.")
        return redirect("whatsapp-avisos-config")
    return render(
        request,
        "crm/whatsapp/avisos_config.html",
        {
            "page_title": "Avisos aos clientes",
            "active_module": "whatsapp",
            "form": form,
            "config": config,
            "clientes_autorizados": Conta.objects.filter(aceita_avisos_whatsapp=True).count(),
            "tipos": [
                {"titulo": AvisoWhatsApp.Tipo(t).label, "ativo": form[f"{t}_ativo"], "dias": form[f"{t}_dias"] if f"{t}_dias" in form.fields else None, "texto": form[f"{t}_texto"]}
                for t in ("audiencia", "andamento", "documento", "parcela")
            ],
        },
    )
