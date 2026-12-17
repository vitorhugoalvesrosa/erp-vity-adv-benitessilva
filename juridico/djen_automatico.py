"""Busca automática no DJEN: ao cadastrar a OAB e, depois, uma vez por dia.

A busca leva de segundos a alguns minutos (a API limita o ritmo), então roda em segundo plano,
numa thread do próprio servidor. A trava fica no banco (busca_iniciada_em), para valer entre os
vários processos do gunicorn: só uma busca por advogado de cada vez.
"""

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import Advogado

logger = logging.getLogger(__name__)

# Depois disso, uma busca "em andamento" é considerada travada (servidor reiniciou no meio).
TRAVA_MAXIMA = timedelta(minutes=30)
PRIMEIRA_BUSCA_DIAS = 365
ATUALIZACAO_DIAS = 30


def ativa():
    return bool(getattr(settings, "DJEN_BUSCA_AUTOMATICA", False))


def em_andamento(advogado, agora=None):
    agora = agora or timezone.now()
    inicio = advogado.busca_iniciada_em
    if not inicio or agora - inicio > TRAVA_MAXIMA:
        return False
    return advogado.ultima_busca_em is None or advogado.ultima_busca_em < inicio


def _travar(pk):
    agora = timezone.now()
    livre = (
        Q(busca_iniciada_em__isnull=True)
        | Q(busca_iniciada_em__lt=agora - TRAVA_MAXIMA)
        | Q(ultima_busca_em__gte=F("busca_iniciada_em"))
    )
    return Advogado.objects.filter(pk=pk, ativo=True).filter(livre).update(busca_iniciada_em=agora) == 1


def _executar(pk, dias, em_thread):
    from .djen import DJENErro, sincronizar_advogado

    if em_thread:
        close_old_connections()
    try:
        advogado = Advogado.objects.get(pk=pk)
        sincronizar_advogado(advogado, dias=dias)
    except DJENErro:
        pass  # sincronizar_advogado já gravou a mensagem de erro na ficha do advogado
    except Exception as exc:  # a thread nunca pode derrubar o servidor
        logger.exception("Falha na busca automática do DJEN para o advogado %s", pk)
        Advogado.objects.filter(pk=pk).update(
            ultima_busca_em=timezone.now(),
            ultima_busca_mensagem=f"Erro na busca automática ({type(exc).__name__}). Tente pela ficha do advogado."[:255],
        )
    finally:
        if em_thread:
            connection.close()


def agendar_busca(advogado, dias=PRIMEIRA_BUSCA_DIAS):
    """Agenda a busca da OAB no DJEN logo depois de salvar. Devolve False se não agendou."""
    if not ativa() or not advogado.ativo or not _travar(advogado.pk):
        return False
    em_thread = getattr(settings, "DJEN_BUSCA_EM_SEGUNDO_PLANO", True)

    def iniciar():
        if em_thread:
            threading.Thread(
                target=_executar, args=(advogado.pk, dias, True), name=f"djen-{advogado.pk}", daemon=True
            ).start()
        else:
            _executar(advogado.pk, dias, False)

    transaction.on_commit(iniciar)
    return True


def atualizar_vencidos(horas=None):
    """Agenda a busca dos advogados ativos sem busca nas últimas N horas. Devolve quantos agendou."""
    if not ativa():
        return 0
    if horas is None:
        horas = getattr(settings, "DJEN_ATUALIZAR_A_CADA_HORAS", 24)
    limite = timezone.now() - timedelta(hours=horas)
    agendados = 0
    for advogado in Advogado.objects.filter(ativo=True).filter(
        Q(ultima_busca_em__isnull=True) | Q(ultima_busca_em__lt=limite)
    ):
        dias = ATUALIZACAO_DIAS if advogado.ultima_busca_em else PRIMEIRA_BUSCA_DIAS
        agendados += agendar_busca(advogado, dias=dias)
    return agendados
