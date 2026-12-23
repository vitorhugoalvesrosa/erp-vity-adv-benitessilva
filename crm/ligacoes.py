"""Ligações de voz pelo WhatsApp.

Dois caminhos, com o mesmo registro (`LigacaoWhatsApp`) e o mesmo formato de evento:

- Celular conectado por QR code: o serviço do QR code repassa os avisos de ligação
  (tocando, atendida no celular, recusada, perdida, encerrada). A voz fica no celular; o ERP
  avisa a equipe em qualquer tela e registra a ligação na conversa.
- API oficial da Meta (WhatsApp Business Calling), quando `ligacoes_no_erp` está ligado:
  o navegador atende e liga direto (WebRTC). O ERP troca o SDP com a Meta pelos endpoints
  `/{phone_number_id}/calls` e recebe os eventos pelo webhook (campo "calls").

Os eventos chegam no formato do webhook da Meta: `value.calls[]` com `id`, `from`/`to`,
`event` e `direction`. O serviço do QR code usa também os eventos `accept`, `reject` e
`timeout`, que a Meta não manda.
"""

import logging
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import ConversaWhatsApp, LigacaoWhatsApp, MensagemWhatsApp

logger = logging.getLogger(__name__)

TEMPO_MAXIMO_TOCANDO = timedelta(seconds=90)
TEMPO_MAXIMO_EM_ANDAMENTO = timedelta(hours=3)
STATUS_CHAMADA_META = {"ACCEPTED": "accept", "REJECTED": "reject"}


def voz_no_erp(cred):
    """True quando o ERP atende e faz as ligações pelo navegador (API oficial da Meta)."""
    return bool(
        cred
        and not cred.por_qrcode
        and cred.pode_enviar
        and cred.config is not None
        and cred.config.ligacoes_no_erp
    )


# --- Eventos (webhook) --------------------------------------------------------------


def processar_eventos(value, nomes, provedor):
    """Registra os eventos de ligação de um `value` do webhook. Devolve as ligações tocadas."""
    tocadas = []
    for item in value.get("calls", []) or []:
        try:
            ligacao = registrar_evento(item, nomes, provedor)
        except Exception:  # uma ligação com problema não impede o registro das mensagens
            logger.exception("Falha ao registrar o evento de ligação %s.", item.get("id"))
            continue
        if ligacao:
            tocadas.append(ligacao)
    for status in value.get("statuses", []) or []:
        if status.get("type") != "call":
            continue
        evento = STATUS_CHAMADA_META.get(str(status.get("status", "")).upper())
        if evento and status.get("id"):
            registrar_evento({"id": status["id"], "event": evento, "direction": "BUSINESS_INITIATED"}, nomes, provedor)
    return tocadas


def registrar_evento(item, nomes, provedor):
    call_id = str(item.get("id") or "")
    evento = str(item.get("event") or "").lower()
    if not call_id or not evento:
        return None
    saida = str(item.get("direction") or "").upper() == "BUSINESS_INITIATED"
    telefone = re.sub(r"\D", "", str(item.get("to") if saida else item.get("from")) or "")
    from .whatsapp import abrir_conversa

    with transaction.atomic():
        ligacao = LigacaoWhatsApp.objects.select_for_update().filter(provider_call_id=call_id).first()
        if ligacao is None:
            if not telefone or evento not in ("connect", "terminate", "timeout", "reject"):
                return None
            conversa = abrir_conversa(telefone, nome=nomes.get(telefone, ""))
            ligacao = LigacaoWhatsApp.objects.create(
                conversa=conversa,
                provider_call_id=call_id,
                provedor=provedor,
                direcao=LigacaoWhatsApp.Direcao.SAIDA if saida else LigacaoWhatsApp.Direcao.ENTRADA,
                video=bool(item.get("is_video")),
            )
        if ligacao.finalizada:
            return ligacao  # evento repetido ou atrasado
        agora = timezone.now()
        sessao = item.get("session") or {}
        if evento == "connect":
            if sessao.get("sdp"):
                chave = "sdp_resposta" if ligacao.direcao == LigacaoWhatsApp.Direcao.SAIDA else "sdp_oferta"
                ligacao.dados_provedor = {**ligacao.dados_provedor, chave: sessao["sdp"]}
            if ligacao.direcao == LigacaoWhatsApp.Direcao.SAIDA:
                # Na ligação feita pelo escritório, o "connect" chega quando o cliente atende.
                _marcar_em_andamento(ligacao, agora)
            ligacao.save()
        elif evento == "accept":
            _marcar_em_andamento(ligacao, agora)
            ligacao.save()
        elif evento == "reject":
            finalizar(ligacao, LigacaoWhatsApp.Status.RECUSADA)
        elif evento == "timeout":
            finalizar(
                ligacao,
                LigacaoWhatsApp.Status.PERDIDA
                if ligacao.direcao == LigacaoWhatsApp.Direcao.ENTRADA
                else LigacaoWhatsApp.Status.SEM_RESPOSTA,
            )
        elif evento == "terminate":
            duracao = _inteiro(item.get("duration"))
            if ligacao.atendida_em or duracao:
                # Sem a duração no evento (QR code), conta do momento em que foi atendida.
                finalizar(ligacao, LigacaoWhatsApp.Status.ATENDIDA, duracao=duracao or None)
            elif str(item.get("status") or "").upper() == "FAILED" and ligacao.direcao == LigacaoWhatsApp.Direcao.SAIDA:
                finalizar(ligacao, LigacaoWhatsApp.Status.FALHOU)
            else:
                finalizar(
                    ligacao,
                    LigacaoWhatsApp.Status.PERDIDA
                    if ligacao.direcao == LigacaoWhatsApp.Direcao.ENTRADA
                    else LigacaoWhatsApp.Status.SEM_RESPOSTA,
                )
    return ligacao


def _inteiro(valor):
    try:
        return max(int(float(valor)), 0)
    except (TypeError, ValueError):
        return 0


def _marcar_em_andamento(ligacao, agora):
    ligacao.status = LigacaoWhatsApp.Status.EM_ANDAMENTO
    ligacao.atendida_em = ligacao.atendida_em or agora


def finalizar(ligacao, status, *, duracao=None, usuario=None):
    """Fecha a ligação, registra na conversa e, se perdida, devolve a conversa para a equipe."""
    agora = timezone.now()
    ligacao.status = status
    ligacao.encerrada_em = agora
    if status == LigacaoWhatsApp.Status.ATENDIDA:
        if duracao is None and ligacao.atendida_em:
            duracao = int((agora - ligacao.atendida_em).total_seconds())
        ligacao.duracao_segundos = duracao or ligacao.duracao_segundos
    if usuario is not None and not ligacao.atendente_id:
        ligacao.atendente = usuario
    entrada = ligacao.direcao == LigacaoWhatsApp.Direcao.ENTRADA
    mensagem = MensagemWhatsApp.objects.create(
        conversa=ligacao.conversa,
        direcao=MensagemWhatsApp.Direcao.ENTRADA if entrada else MensagemWhatsApp.Direcao.SAIDA,
        tipo=MensagemWhatsApp.Tipo.LIGACAO,
        texto=ligacao.descricao,
        status=MensagemWhatsApp.Status.RECEBIDA if entrada else MensagemWhatsApp.Status.ENVIADA,
        enviada_por=ligacao.atendente if not entrada else None,
    )
    ligacao.mensagem = mensagem
    ligacao.save()

    conversa = ConversaWhatsApp.objects.select_for_update().get(pk=ligacao.conversa_id)
    conversa.ultima_mensagem_em = agora
    conversa.ultima_mensagem_texto = f"📞 {ligacao.descricao}"[:255]
    campos = ["ultima_mensagem_em", "ultima_mensagem_texto", "atualizada_em"]
    if entrada and status == LigacaoWhatsApp.Status.PERDIDA:
        # Ligação perdida vira pendência: a equipe precisa retornar.
        conversa.nao_lidas += 1
        conversa.status = ConversaWhatsApp.Status.AGUARDANDO_VENDEDOR
        campos += ["nao_lidas", "status"]
    conversa.save(update_fields=campos)
    ligacao.conversa = conversa
    return ligacao


def expirar_presas():
    """Ligação que ficou "tocando" sem evento final (o aviso de fim se perdeu) vira perdida."""
    agora = timezone.now()
    presas = LigacaoWhatsApp.objects.filter(
        status=LigacaoWhatsApp.Status.TOCANDO, iniciada_em__lt=agora - TEMPO_MAXIMO_TOCANDO
    ) | LigacaoWhatsApp.objects.filter(
        status=LigacaoWhatsApp.Status.EM_ANDAMENTO, iniciada_em__lt=agora - TEMPO_MAXIMO_EM_ANDAMENTO
    )
    for pk in list(presas.values_list("pk", flat=True)[:20]):
        with transaction.atomic():
            ligacao = LigacaoWhatsApp.objects.select_for_update().select_related("conversa").get(pk=pk)
            if ligacao.status == LigacaoWhatsApp.Status.TOCANDO:
                finalizar(
                    ligacao,
                    LigacaoWhatsApp.Status.PERDIDA
                    if ligacao.direcao == LigacaoWhatsApp.Direcao.ENTRADA
                    else LigacaoWhatsApp.Status.SEM_RESPOSTA,
                )
            elif ligacao.status == LigacaoWhatsApp.Status.EM_ANDAMENTO:
                finalizar(ligacao, LigacaoWhatsApp.Status.ATENDIDA, duracao=0)


def tocando_agora():
    expirar_presas()
    return list(
        LigacaoWhatsApp.objects.select_related("conversa", "conversa__conta")
        .filter(status=LigacaoWhatsApp.Status.TOCANDO, direcao=LigacaoWhatsApp.Direcao.ENTRADA)
        .order_by("-iniciada_em")[:3]
    )


# --- Registro manual (opção sem a API de voz) ---------------------------------------


def registrar_manual(conversa, *, usuario, atendida, minutos=0, anotacao=""):
    """Ligação feita pelo celular ou pelo WhatsApp do computador, registrada pela equipe."""
    with transaction.atomic():
        ligacao = LigacaoWhatsApp.objects.create(
            conversa=conversa,
            provedor=LigacaoWhatsApp.Provedor.MANUAL,
            direcao=LigacaoWhatsApp.Direcao.SAIDA,
            atendente=usuario,
            anotacao=(anotacao or "").strip()[:2000],
        )
        return finalizar(
            ligacao,
            LigacaoWhatsApp.Status.ATENDIDA if atendida else LigacaoWhatsApp.Status.SEM_RESPOSTA,
            duracao=max(int(minutos or 0), 0) * 60 if atendida else None,
        )


# --- API de ligações da Meta (WhatsApp Business Calling) ----------------------------


def _chamada_meta(cred, corpo):
    from .whatsapp import WhatsAppError, _envio_bloqueado_no_dev, _graph_request

    if _envio_bloqueado_no_dev():
        raise WhatsAppError("Ligações bloqueadas no ambiente DEV (ERP_DEV_PERMITIR_ENVIOS desligado).")
    if not voz_no_erp(cred):
        raise WhatsAppError(
            "As ligações pelo ERP precisam da API oficial da Meta com as ligações ligadas em Administração → WhatsApp."
        )
    return _graph_request(
        "POST", f"{cred.phone_number_id}/calls", cred, payload={"messaging_product": "whatsapp", **corpo}
    )


def iniciar_meta(conversa, sdp, *, usuario, cred):
    """Liga para o cliente. `sdp` é a oferta WebRTC do navegador; a resposta chega pelo webhook."""
    from .whatsapp import WhatsAppError

    if not (sdp or "").strip():
        raise WhatsAppError("O navegador não preparou o áudio da ligação. Tente de novo.")
    dados = _chamada_meta(
        cred, {"to": conversa.telefone, "action": "connect", "session": {"sdp_type": "offer", "sdp": sdp}}
    )
    try:
        call_id = dados["calls"][0]["id"]
    except (KeyError, IndexError, TypeError) as exc:
        raise WhatsAppError("Resposta inesperada do WhatsApp ao ligar.") from exc
    return LigacaoWhatsApp.objects.create(
        conversa=conversa,
        provider_call_id=call_id,
        provedor=LigacaoWhatsApp.Provedor.META,
        direcao=LigacaoWhatsApp.Direcao.SAIDA,
        atendente=usuario,
    )


def atender_meta(ligacao, sdp, *, usuario, cred):
    """Atende pelo navegador: `sdp` é a resposta WebRTC à oferta que chegou no webhook."""
    from .whatsapp import WhatsAppError

    if ligacao.status != LigacaoWhatsApp.Status.TOCANDO:
        raise WhatsAppError("Esta ligação já foi atendida ou encerrada.")
    sessao = {"sdp_type": "answer", "sdp": sdp}
    _chamada_meta(cred, {"call_id": ligacao.provider_call_id, "action": "pre_accept", "session": sessao})
    _chamada_meta(cred, {"call_id": ligacao.provider_call_id, "action": "accept", "session": sessao})
    with transaction.atomic():
        ligacao = LigacaoWhatsApp.objects.select_for_update().get(pk=ligacao.pk)
        _marcar_em_andamento(ligacao, timezone.now())
        ligacao.atendente = usuario
        ligacao.save()
    return ligacao


def recusar_meta(ligacao, *, usuario, cred):
    _chamada_meta(cred, {"call_id": ligacao.provider_call_id, "action": "reject"})
    with transaction.atomic():
        ligacao = LigacaoWhatsApp.objects.select_for_update().get(pk=ligacao.pk)
        if not ligacao.finalizada:
            finalizar(ligacao, LigacaoWhatsApp.Status.RECUSADA, usuario=usuario)
    return ligacao


def encerrar_meta(ligacao, *, usuario, cred):
    _chamada_meta(cred, {"call_id": ligacao.provider_call_id, "action": "terminate"})
    with transaction.atomic():
        ligacao = LigacaoWhatsApp.objects.select_for_update().get(pk=ligacao.pk)
        if not ligacao.finalizada:
            if ligacao.atendida_em:
                finalizar(ligacao, LigacaoWhatsApp.Status.ATENDIDA)
            else:
                finalizar(
                    ligacao,
                    LigacaoWhatsApp.Status.SEM_RESPOSTA
                    if ligacao.direcao == LigacaoWhatsApp.Direcao.SAIDA
                    else LigacaoWhatsApp.Status.RECUSADA,
                    usuario=usuario,
                )
    return ligacao


