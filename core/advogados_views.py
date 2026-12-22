"""Ficha do advogado: processos vinculados e busca dos processos da OAB no DJEN."""

import logging

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from juridico.djen import DJENErro, sincronizar_advogado
from juridico.models import Advogado, ProcessoEncontrado

logger = logging.getLogger(__name__)

PERIODOS = ((30, "Últimos 30 dias"), (90, "Últimos 3 meses"), (180, "Últimos 6 meses"), (365, "Último ano"))


def _require(request, *permissions):
    """Exige ao menos uma das permissões."""
    if not any(request.user.has_perm(p) for p in permissions):
        raise PermissionDenied


def _link_cadastro(encontrado, advogado):
    partes = [p for p in (encontrado.polo_ativo, encontrado.polo_passivo) if p]
    titulo = " x ".join(partes) or encontrado.classe or encontrado.numero_cnj
    params = {
        "numero_cnj": encontrado.numero_cnj,
        "titulo": titulo[:255],
        "tribunal": encontrado.tribunal,
        "vara": encontrado.orgao[:120],
        "parte_contraria": encontrado.polo_passivo[:255],
        "observacoes": (
            f"Encontrado no DJEN pela {advogado.oab}. Classe: {encontrado.classe or '—'}. "
            f"Polo ativo: {encontrado.polo_ativo or '—'}. Polo passivo: {encontrado.polo_passivo or '—'}."
        )[:500],
        "encontrado": encontrado.pk,
    }
    query = urlencode(params) + "&" + urlencode([("advogados", a.pk) for a in encontrado.advogados.all()])
    return f"{reverse('record-create', args=['processos'])}?{query}"


def processos_do_advogado(advogado_pk=None):
    url = reverse("record-list", args=["processos"])
    return f"{url}?{urlencode({'advogado': advogado_pk})}" if advogado_pk else url


@login_required
def advogado_detalhe(request, pk):
    """A consulta saiu da tela do advogado: os processos dele ficam em Processos, já filtrados."""
    _require(request, "juridico.view_advogado", "juridico.view_processo")
    advogado = get_object_or_404(Advogado, pk=pk)
    return redirect(processos_do_advogado(advogado.pk))


def buscar_e_avisar(request, advogado, dias):
    """Busca a OAB no DJEN agora (na hora) e deixa o resultado em mensagens."""
    try:
        resumo = sincronizar_advogado(advogado, dias=dias)
    except DJENErro as exc:
        messages.error(request, f"{advogado.oab}: {exc}")
        return None
    except Exception as exc:  # nunca deixar a busca virar erro 500
        logger.exception("Falha inesperada na busca do DJEN para o advogado %s", advogado.pk)
        messages.error(
            request,
            f"Erro inesperado na busca ({type(exc).__name__}). Tente de novo; se repetir, verifique o log do servidor (journalctl -u erp).",
        )
        return None
    if not resumo["processos"]:
        messages.info(request, f"Nenhuma publicação da {advogado.oab} no período no DJEN.")
        return resumo
    texto = (
        f"{advogado.nome}: {resumo['processos']} processo(s) em {resumo['publicacoes']} publicação(ões) — "
        f"{resumo['vinculados']} já no ERP (vinculados ao advogado) e {resumo['novos']} ainda não cadastrados."
    )
    if resumo.get("parceiros"):
        texto += f" {resumo['parceiros']} vínculo(s) de parceiros/associados citados nas mesmas publicações."
    novas = resumo.get("novas_publicacoes", 0)
    if novas:
        texto += f" {novas} publicação(ões) nova(s) entraram na fila de Publicações."
    messages.success(request, texto)
    if resumo.get("incompleto"):
        messages.warning(request, "Havia mais publicações do que o limite de uma busca. Busque com um período menor.")
    return resumo


@login_required
@require_POST
def advogado_buscar_djen(request, pk):
    _require(request, "juridico.change_advogado")
    advogado = get_object_or_404(Advogado, pk=pk)
    try:
        dias = int(request.POST.get("dias", 365))
    except ValueError:
        dias = 365
    dias = dias if dias in dict(PERIODOS) else 365
    buscar_e_avisar(request, advogado, dias)
    return redirect(processos_do_advogado(advogado.pk))


def _link_parceiro(outro):
    params = {"nome": outro.get("nome", ""), "oab_numero": outro.get("oab_numero", ""),
              "oab_uf": outro.get("oab_uf", ""), "tipo": Advogado.Tipo.PARCEIRO}
    return f"{reverse('record-create', args=['advogados'])}?{urlencode(params)}"


@login_required
def encontrado_consulta(request, pk):
    """Consulta salva de um processo achado no DJEN: dados, publicações na íntegra e advogados citados."""
    _require(request, "juridico.view_advogado", "juridico.view_processo")
    encontrado = get_object_or_404(ProcessoEncontrado.objects.select_related("processo"), pk=pk)
    advogados = list(encontrado.advogados.all())
    cadastrados = {(a.oab_numero, a.oab_uf): a for a in Advogado.objects.all()}
    outros = []
    for outro in encontrado.outros_advogados or []:
        if not isinstance(outro, dict):
            continue
        item = dict(outro)
        item["cadastrado"] = cadastrados.get((outro.get("oab_numero"), outro.get("oab_uf")))
        item["link_cadastro"] = _link_parceiro(outro)
        outros.append(item)
    voltar = request.GET.get("advogado", "")
    advogado_origem = next((a for a in advogados if str(a.pk) == voltar), advogados[0] if advogados else None)
    return render(
        request,
        "core/djen_consulta.html",
        {
            "page_title": encontrado.numero_cnj,
            "active_module": "processos",
            "encontrado": encontrado,
            "publicacoes": encontrado.publicacoes.all(),
            "advogados": advogados,
            "outros": outros,
            "advogado_origem": advogado_origem,
            "voltar_advogado": voltar.isdigit() and advogado_origem and str(advogado_origem.pk) == voltar,
            "link_cadastro": (
                _link_cadastro(encontrado, advogado_origem)
                if advogado_origem and not encontrado.processo_id else ""
            ),
            "can_add_processo": request.user.has_perm("juridico.add_processo"),
            "can_add_advogado": request.user.has_perm("juridico.add_advogado"),
        },
    )


@login_required
def djen_consultas(request):
    """Página antiga: os encontrados no DJEN agora ficam na tela de Processos."""
    _require(request, "juridico.view_advogado", "juridico.view_processo")
    params = {"situacao": "djen"}
    if request.GET.get("q"):
        params["q"] = request.GET["q"][:100]
    return redirect(f"{reverse('record-list', args=['processos'])}?{urlencode(params)}")


@login_required
@require_POST
def encontrado_situacao(request, pk):
    _require(request, "juridico.change_advogado", "juridico.change_processo")
    encontrado = get_object_or_404(ProcessoEncontrado, pk=pk)
    acao = request.POST.get("acao")
    if acao == "ignorar" and encontrado.situacao == ProcessoEncontrado.Situacao.NOVO:
        encontrado.situacao = ProcessoEncontrado.Situacao.IGNORADO
    elif acao == "restaurar" and encontrado.situacao == ProcessoEncontrado.Situacao.IGNORADO:
        encontrado.situacao = ProcessoEncontrado.Situacao.NOVO
    encontrado.save(update_fields=["situacao", "atualizado_em"])
    destino = request.POST.get("next", "")
    if destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return redirect(destino)
    voltar = request.POST.get("advogado", "")
    if voltar.isdigit():
        return redirect("advogado-detalhe", pk=int(voltar))
    return redirect("record-list", module="advogados")
