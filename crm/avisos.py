"""Avisos automáticos aos clientes pelo WhatsApp.

Só recebe aviso o cliente que autorizou no cadastro ("Aceita avisos pelo WhatsApp"). Para o número
não parecer disparo em massa (e não ser bloqueado), o envio é:
- limitado por dia e por rodada, com intervalo variável entre as mensagens;
- só em dias úteis e no horário configurado;
- feito uma única vez por evento (a `chave` do aviso não se repete);
- conferido de novo na hora de enviar (audiência remarcada, parcela paga… o aviso é cancelado).

Fluxo: `gerar()` cria os avisos (aguardando revisão ou já na fila) e `enviar()` manda os da fila.
O comando `python manage.py avisos_whatsapp` faz os dois; na VPS ele roda pelo timer `erp-avisos`.
O cliente que responder SAIR deixa de receber avisos (`tratar_descadastro`).
"""

import logging
import random
import re
import time
import unicodedata
from collections import Counter
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import AvisosWhatsAppConfig, AvisoWhatsApp, Conta

logger = logging.getLogger(__name__)

Tipo = AvisoWhatsApp.Tipo
Status = AvisoWhatsApp.Status

MAX_POR_RODADA = 10  # o timer roda a cada 30 min: os avisos do dia saem espalhados
RODAPE = "\n\nPara não receber mais estes avisos, responda SAIR."
PALAVRAS_SAIR = {"sair", "parar", "pare", "stop", "cancelar avisos", "nao quero mais avisos"}

PADROES = {
    Tipo.AUDIENCIA: (
        "Olá, {nome}! Mensagem de {escritorio}. Lembrete: {compromisso} no dia {data}, às {hora}{local}. "
        "Se tiver alguma dúvida ou não puder comparecer, é só responder esta mensagem."
    ),
    Tipo.ANDAMENTO: (
        "Olá, {nome}! Mensagem de {escritorio}. Houve uma nova movimentação no seu processo {processo}. "
        "Se for algo que precise da sua atenção, entraremos em contato. Dúvidas? É só responder esta mensagem."
    ),
    Tipo.DOCUMENTO: (
        "Olá, {nome}! Mensagem de {escritorio}. O documento \"{documento}\" que temos no seu cadastro "
        "vence em {data}. Quando puder, envie a versão atualizada por aqui."
    ),
    Tipo.PARCELA: (
        "Olá, {nome}! Mensagem de {escritorio}. Lembrete: a parcela de {valor} vence em {data}.{link} "
        "Se já pagou, pode desconsiderar."
    ),
}

CAMPOS = {
    Tipo.AUDIENCIA: ("nome", "escritorio", "compromisso", "data", "hora", "local", "processo"),
    Tipo.ANDAMENTO: ("nome", "escritorio", "processo"),
    Tipo.DOCUMENTO: ("nome", "escritorio", "documento", "data"),
    Tipo.PARCELA: ("nome", "escritorio", "valor", "data", "link"),
}


class _Valores(dict):
    """Campo desconhecido no texto ({xyz}) fica como está, sem quebrar o envio."""

    def __missing__(self, chave):
        return "{" + chave + "}"


def texto_do_tipo(config, tipo):
    return config.texto(tipo) or PADROES[tipo]


def montar_texto(modelo, valores):
    try:
        texto = modelo.format_map(_Valores(valores))
    except (ValueError, IndexError):  # chave mal escrita, ex.: "{nome" — usa o padrão
        texto = modelo
    return texto.strip() + RODAPE


def _escritorio():
    from core.models import CompanyProfile

    perfil = CompanyProfile.objects.defer("logo_data").first()
    return ((perfil.trade_name or perfil.legal_name) if perfil else "") or "seu escritório de advocacia"


def _primeiro_nome(conta):
    nome = (conta.representante_nome if conta.tipo_pessoa == Conta.TipoPessoa.PJ else "") or conta.nome
    return (nome or "").split()[0].title() if nome else ""


def _reais(valor):
    texto = f"{valor:,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _telefone_valido(conta):
    return len(re.sub(r"\D", "", conta.telefone or "")) >= 10


def pode_receber(conta):
    return bool(conta.aceita_avisos_whatsapp and _telefone_valido(conta))


# --- Geração ------------------------------------------------------------------------


def _audiencias(config, agora, hoje):
    from juridico.models import Audiencia

    limite = hoje + timedelta(days=config.dias(Tipo.AUDIENCIA))
    qs = Audiencia.objects.filter(
        status=Audiencia.Status.AGENDADA, data_hora__gt=agora, data_hora__date__lte=limite
    ).select_related("cliente", "processo__cliente")
    for a in qs:
        conta = a.cliente or (a.processo.cliente if a.processo_id else None)
        if not conta:
            continue
        quando = timezone.localtime(a.data_hora)
        compromisso = "sua audiência" if a.tipo == Audiencia.Tipo.AUDIENCIA else "nosso atendimento"
        if a.processo_id:
            compromisso += f" do processo {a.processo.numero_cnj}"
        if a.por_video:
            local = " por videoconferência" + (f" ({a.local})" if a.local else "")
        else:
            local = f", em {a.local}" if a.local else ""
        yield conta, f"audiencia:{a.pk}:{quando:%Y%m%d%H%M}", a.pk, {
            "compromisso": compromisso,
            "data": f"{quando:%d/%m/%Y}",
            "hora": f"{quando:%H:%M}",
            "local": local,
            "processo": a.processo.numero_cnj if a.processo_id else "",
        }


def _andamentos(config, agora, hoje):
    from juridico.models import Movimentacao, Processo

    # Só o que é novo de verdade: importações do DataJud trazem o histórico antigo de uma vez.
    processos = (
        Movimentacao.objects.filter(
            processo__status=Processo.Status.ATIVO,
            criada_em__gte=agora - timedelta(days=2),
            data__gte=hoje - timedelta(days=7),
        )
        .values_list("processo_id", flat=True)
        .distinct()
    )
    for processo in Processo.objects.filter(pk__in=list(processos)).select_related("cliente"):
        yield processo.cliente, f"andamento:{processo.pk}:{hoje:%Y%m%d}", processo.pk, {
            "processo": processo.numero_cnj,
        }


def _documento_substituido(anexo):
    """O cliente já mandou um documento do mesmo tipo com validade maior ("Outro" não dá para comparar)."""
    from .models import AnexoCliente

    if anexo.categoria == AnexoCliente.Categoria.OUTRO:
        return False
    return (
        AnexoCliente.objects.filter(conta_id=anexo.conta_id, categoria=anexo.categoria, validade__gt=anexo.validade)
        .exclude(pk=anexo.pk)
        .exists()
    )


def _documentos(config, agora, hoje):
    from .models import AnexoCliente

    limite = hoje + timedelta(days=config.dias(Tipo.DOCUMENTO))
    for anexo in AnexoCliente.objects.filter(validade__gte=hoje, validade__lte=limite).select_related("conta").defer(
        "conteudo"
    ):
        if _documento_substituido(anexo):
            continue
        yield anexo.conta, f"documento:{anexo.pk}:{anexo.validade:%Y%m%d}", anexo.pk, {
            "documento": anexo.descricao or anexo.get_categoria_display(),
            "data": f"{anexo.validade:%d/%m/%Y}",
        }


def _cobranca_aberta(parcela):
    from financeiro.models import Cobranca

    return (
        Cobranca.objects.filter(conta_receber=parcela, status__in=(Cobranca.Status.PENDENTE, Cobranca.Status.VENCIDA))
        .exclude(link_pagamento="")
        .order_by("-criado_em")
        .first()
    )


def _parcela_paga(parcela):
    from financeiro.models import Cobranca, ContaReceber

    return parcela.status_pagamento != ContaReceber.StatusPagamento.PENDENTE or Cobranca.objects.filter(
        conta_receber=parcela, status=Cobranca.Status.PAGA
    ).exists()


def _parcelas(config, agora, hoje):
    from financeiro.models import ContaReceber

    limite = hoje + timedelta(days=config.dias(Tipo.PARCELA))
    qs = ContaReceber.objects.filter(
        status_pagamento=ContaReceber.StatusPagamento.PENDENTE, data_vencimento__gte=hoje, data_vencimento__lte=limite
    ).select_related("conta")
    for parcela in qs:
        if _parcela_paga(parcela):
            continue
        cobranca = _cobranca_aberta(parcela)
        yield parcela.conta, f"parcela:{parcela.pk}:{parcela.data_vencimento:%Y%m%d}", parcela.pk, {
            "valor": _reais(cobranca.valor if cobranca else parcela.valor_parcela),
            "data": f"{parcela.data_vencimento:%d/%m/%Y}",
            "link": f" Para pagar: {cobranca.link_pagamento}" if cobranca else "",
        }


GERADORES = {
    Tipo.AUDIENCIA: _audiencias,
    Tipo.ANDAMENTO: _andamentos,
    Tipo.DOCUMENTO: _documentos,
    Tipo.PARCELA: _parcelas,
}


def gerar(agora=None):
    """Cria os avisos novos. Devolve quantos foram criados por tipo."""
    config = AvisosWhatsAppConfig.atual()
    if not config.ativo:
        return {}
    agora = agora or timezone.now()
    hoje = timezone.localdate(agora)
    status_inicial = Status.REVISAO if config.revisar_antes else Status.FILA
    escritorio = _escritorio()
    criados = Counter()
    for tipo, gerador in GERADORES.items():
        if not config.tipo_ativo(tipo):
            continue
        for conta, chave, referencia, valores in gerador(config, agora, hoje):
            if not pode_receber(conta) or AvisoWhatsApp.objects.filter(chave=chave).exists():
                continue
            texto = montar_texto(texto_do_tipo(config, tipo), {"nome": _primeiro_nome(conta), "escritorio": escritorio, **valores})
            _, novo = AvisoWhatsApp.objects.get_or_create(
                chave=chave,
                defaults={"conta": conta, "tipo": tipo, "referencia_id": referencia, "texto": texto, "status": status_inicial},
            )
            criados[tipo] += int(novo)
    return dict(criados)


# --- Envio --------------------------------------------------------------------------


def motivo_para_cancelar(aviso, agora=None):
    """Confere, na hora de enviar, se o aviso ainda faz sentido. Devolve o motivo ou ""."""
    agora = agora or timezone.now()
    if not pode_receber(aviso.conta):
        return "O cliente não aceita mais avisos ou está sem telefone."
    ref = aviso.referencia_id
    if aviso.tipo == Tipo.AUDIENCIA:
        from juridico.models import Audiencia

        a = Audiencia.objects.filter(pk=ref).first()
        if not a or a.status != Audiencia.Status.AGENDADA or a.data_hora <= agora:
            return "A audiência não está mais agendada."
        if not aviso.chave.endswith(f":{timezone.localtime(a.data_hora):%Y%m%d%H%M}"):
            return "A audiência foi remarcada (um novo aviso será criado)."
    elif aviso.tipo == Tipo.ANDAMENTO:
        from juridico.models import Processo

        if not Processo.objects.filter(pk=ref, status=Processo.Status.ATIVO).exists():
            return "O processo não está mais ativo."
    elif aviso.tipo == Tipo.DOCUMENTO:
        from .models import AnexoCliente

        anexo = AnexoCliente.objects.filter(pk=ref).defer("conteudo").first()
        if not anexo or not anexo.validade or anexo.validade < timezone.localdate(agora):
            return "O documento foi removido ou já venceu."
        if _documento_substituido(anexo):
            return "O cliente já enviou um documento mais novo."
    elif aviso.tipo == Tipo.PARCELA:
        from financeiro.models import ContaReceber

        parcela = ContaReceber.objects.filter(pk=ref).first()
        if not parcela or _parcela_paga(parcela):
            return "A parcela foi paga ou removida."
    return ""


def _fora_do_horario(config, agora):
    local = timezone.localtime(agora)
    if local.weekday() >= 5:
        return "Avisos só saem em dias úteis."
    if not (config.hora_inicio <= local.hour < config.hora_fim):
        return f"Fora do horário de envio ({config.hora_inicio}h às {config.hora_fim}h)."
    return ""


def enviar(agora=None, dormir=time.sleep):
    """Envia os avisos da fila, respeitando horário, limite diário e intervalo. Devolve um resumo."""
    from .whatsapp import WhatsAppError, abrir_conversa, credenciais, enviar_texto

    resumo = {"enviados": 0, "erros": 0, "cancelados": 0, "motivo": ""}
    config = AvisosWhatsAppConfig.atual()
    agora = agora or timezone.now()
    if not config.ativo:
        resumo["motivo"] = "Avisos desligados."
        return resumo
    motivo = _fora_do_horario(config, agora)
    if motivo:
        resumo["motivo"] = motivo
        return resumo
    cred = credenciais()
    if not cred.pode_enviar:
        resumo["motivo"] = "WhatsApp não configurado."
        return resumo
    inicio_do_dia = timezone.localtime(agora).replace(hour=0, minute=0, second=0, microsecond=0)
    enviados_hoje = AvisoWhatsApp.objects.filter(status=Status.ENVIADO, enviado_em__gte=inicio_do_dia).count()
    restante = min(config.limite_diario - enviados_hoje, MAX_POR_RODADA)
    if restante <= 0:
        resumo["motivo"] = "Limite diário atingido."
        return resumo

    ids = list(
        AvisoWhatsApp.objects.filter(status=Status.FILA).order_by("criado_em", "pk").values_list("pk", flat=True)[:restante]
    )
    intervalo = max(config.intervalo_segundos, 20)
    primeiro = True
    for pk in ids:
        aviso = AvisoWhatsApp.objects.select_related("conta").filter(pk=pk, status=Status.FILA).first()
        if not aviso:  # cancelado na tela enquanto a rodada esperava
            continue
        motivo = motivo_para_cancelar(aviso, agora)
        if motivo:
            AvisoWhatsApp.objects.filter(pk=pk).update(status=Status.CANCELADO, erro=motivo[:500])
            resumo["cancelados"] += 1
            continue
        if not primeiro:
            dormir(intervalo + random.uniform(0, intervalo / 2))
        primeiro = False
        try:
            conversa = abrir_conversa(aviso.conta.telefone, nome=aviso.conta.nome, conta=aviso.conta)
            enviar_texto(conversa, aviso.texto, cred=cred)
        except WhatsAppError as exc:
            AvisoWhatsApp.objects.filter(pk=pk).update(status=Status.ERRO, erro=str(exc)[:500])
            resumo["erros"] += 1
            continue
        except Exception as exc:  # um aviso com problema não pode travar os outros
            logger.exception("Falha inesperada ao enviar o aviso %s.", pk)
            AvisoWhatsApp.objects.filter(pk=pk).update(status=Status.ERRO, erro=f"Erro inesperado: {type(exc).__name__}")
            resumo["erros"] += 1
            continue
        AvisoWhatsApp.objects.filter(pk=pk).update(
            status=Status.ENVIADO, enviado_em=timezone.now(), conversa=conversa, erro=""
        )
        resumo["enviados"] += 1
    return resumo


# --- Descadastro (SAIR) ---------------------------------------------------------------


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", texto.lower()).strip()


def tratar_descadastro(conversa, entrada):
    """Cliente respondeu SAIR: para de receber avisos. Devolve True se tratou (o bot não responde)."""
    from .models import MensagemWhatsApp
    from .whatsapp import WhatsAppError, enviar_texto

    if entrada.tipo not in (MensagemWhatsApp.Tipo.TEXTO, MensagemWhatsApp.Tipo.BOTAO):
        return False
    if _normalizar(entrada.texto) not in PALAVRAS_SAIR:
        return False
    conta = conversa.conta
    if not conta or not conta.aceita_avisos_whatsapp:
        return False
    with transaction.atomic():
        Conta.objects.filter(pk=conta.pk).update(aceita_avisos_whatsapp=False, aceita_avisos_whatsapp_em=timezone.now())
        AvisoWhatsApp.objects.filter(conta=conta, status__in=(Status.REVISAO, Status.FILA)).update(
            status=Status.CANCELADO, erro="O cliente pediu para não receber avisos (SAIR)."
        )
    conta.aceita_avisos_whatsapp = False
    try:
        enviar_texto(
            conversa,
            "Pronto, você não vai mais receber avisos automáticos do escritório. "
            "Se precisar falar com a gente, é só mandar mensagem por aqui.",
        )
    except WhatsAppError:
        logger.warning("Não foi possível confirmar o descadastro de avisos (conversa %s).", conversa.pk)
    return True
