"""WhatsApp pelo celular conectado por QR code (serviço deploy/whatsapp-qr).

O serviço mantém o WhatsApp conectado como um "aparelho conectado" e repassa as mensagens ao ERP
no mesmo formato do webhook da API oficial; aqui ficam só as chamadas do ERP ao serviço.
"""

import base64
import json
import urllib.request
from urllib.error import HTTPError, URLError

REQUEST_TIMEOUT = 60  # o serviço pode levar alguns segundos para responder logo após reiniciar
STATUS_TEXTO = {
    "conectado": "Conectado",
    "aguardando_qr": "Aguardando leitura do QR code",
    "reconectando": "Reconectando…",
    "desconectado": "Desconectado",
}


class ErroGateway(Exception):
    """Mensagem segura para exibir ao usuário."""


def _pedido(cred, method, path, payload=None, *, raw=False, timeout=REQUEST_TIMEOUT):
    if not cred.gateway_url or not cred.gateway_token:
        raise ErroGateway("Informe o endereço e a senha do serviço de QR code em Administração → WhatsApp.")
    url = f"{cred.gateway_url.rstrip('/')}/{path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {cred.gateway_token}"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
            if raw:
                return data, response.headers.get("Content-Type", "application/octet-stream")
            return json.loads(data.decode("utf-8") or "{}")
    except HTTPError as exc:
        try:
            detalhe = json.loads(exc.read().decode("utf-8")).get("erro", "")
        except (ValueError, AttributeError):
            detalhe = ""
        if exc.code == 401:
            detalhe = "O serviço de QR code recusou a senha: confira se é a mesma do GATEWAY_TOKEN."
        raise ErroGateway(detalhe or f"O serviço de QR code respondeu com erro (HTTP {exc.code}).") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ErroGateway(
            "Não foi possível falar com o serviço de QR code. Ele pode estar iniciando: tente de novo em 1 minuto."
        ) from exc
    except json.JSONDecodeError as exc:
        raise ErroGateway("Resposta inválida do serviço de QR code.") from exc


def status(cred):
    """{status, qr (imagem data:), numero, nome, detalhe}."""
    data = _pedido(cred, "GET", "status", timeout=30)
    data["status_texto"] = STATUS_TEXTO.get(data.get("status"), data.get("status") or "Desconhecido")
    return data


def conectar(cred):
    return _pedido(cred, "POST", "conectar", {})


def desconectar(cred):
    return _pedido(cred, "POST", "desconectar", {})


def enviar(cred, telefone, *, texto="", conteudo=None, mime="", nome="", tipo="", voz=False):
    """Envia texto ou arquivo. Devolve (id da mensagem, telefone confirmado pelo WhatsApp).

    `voz=True` com áudio OGG/Opus manda como mensagem de voz (o microfone do WhatsApp)."""
    pedido = {"telefone": telefone, "texto": texto}
    if conteudo is not None:
        pedido.update(arquivo=base64.b64encode(conteudo).decode("ascii"), mime=mime, nome=nome, tipo=tipo)
        if voz:
            pedido["voz"] = True
    data = _pedido(cred, "POST", "enviar", pedido)
    if not data.get("id"):
        raise ErroGateway("O WhatsApp não confirmou o envio.")
    return data["id"], data.get("telefone", "")


def marcar_lida(cred, telefone, message_id):
    return _pedido(cred, "POST", "lida", {"telefone": telefone, "id": message_id}, timeout=15)


def baixar(cred, message_id):
    return _pedido(cred, "GET", f"midia/{message_id}", raw=True)
