"""Rotinas chamadas por um agendador externo (GitHub Actions), sem usuário logado.

O plano gratuito do Render não tem cron: o GitHub Actions chama estes endereços nos horários
combinados, com o token de ROTINA_TOKEN no cabeçalho Authorization.
"""

import hmac

from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from juridico import djen_automatico

# Evita buscar de novo quem acabou de ser atualizado (ex.: a rotina rodou duas vezes seguidas).
INTERVALO_MINIMO_HORAS = 1


def _autorizado(request):
    token = getattr(settings, "ROTINA_TOKEN", "")
    if not token:
        raise Http404
    enviado = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(enviado.encode(), token.encode())


@csrf_exempt
@require_POST
def atualizar_publicacoes(request):
    """Puxa do DJEN as publicações de todos os advogados ativos, em segundo plano."""
    if not _autorizado(request):
        return JsonResponse({"erro": "Token inválido."}, status=403)
    if not djen_automatico.ativa():
        return JsonResponse({"agendados": 0, "aviso": "Busca automática do DJEN desligada."})
    agendados = djen_automatico.atualizar_vencidos(horas=INTERVALO_MINIMO_HORAS)
    return JsonResponse({"agendados": agendados})
