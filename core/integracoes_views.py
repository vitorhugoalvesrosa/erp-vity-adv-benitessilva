"""Administração → Integrações e APIs: todas as conexões externas do sistema num só lugar."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .configuration_forms import IntegracaoAPIForm
from .models import A1Certificate, AIConfiguration, IntegracaoAPI, SMTPConfiguration

SERVICOS = {
    "autentique": {
        "titulo": "Autentique",
        "descricao": "Assinatura eletrônica: envia procurações, contratos e outros PDFs para o cliente assinar pelo link, e-mail ou WhatsApp.",
        "passos": [
            "Crie a conta em autentique.com.br.",
            "Em Configurações → API, gere o token e cole aqui.",
            "Opcional: em Configurações → Webhooks, cadastre a URL abaixo para o status atualizar sozinho.",
        ],
    },
    "datajud": {
        "titulo": "DataJud (CNJ)",
        "descricao": "Andamento dos processos de qualquer tribunal do Brasil. O tribunal é identificado pelo número CNJ.",
        "passos": [
            "A API pública do CNJ já vem configurada com a chave divulgada na wiki do DataJud.",
            "O DataJud não responde a servidores fora do Brasil (a VPS do ERP fica nos EUA): com o ponto de acesso do DJEN configurado, o mesmo projeto na Vercel atende o DataJud (rota /api/datajud; faça um novo deploy dele).",
            "Se o CNJ trocar a chave, cole a nova aqui (datajud-wiki.cnj.jus.br → API Pública → Acesso).",
            "Na ficha do processo, use “Atualizar pelo DataJud”.",
        ],
    },
    "djen": {
        "titulo": "DJEN — ponto de acesso no Brasil",
        "descricao": "A busca de processos por OAB no DJEN só aceita conexões do Brasil; o ponto de acesso faz essa ponte.",
        "passos": [
            "Publique o projeto deploy/djen-proxy na Vercel (região São Paulo) conforme o README da pasta.",
            "Cole aqui o endereço terminado em /api/comunicacao e a senha (PROXY_TOKEN).",
            "Sem configuração aqui, valem DJEN_BASE_URL e DJEN_PROXY_TOKEN do .env do servidor.",
        ],
    },
}


def _superuser(request):
    if not request.user.is_superuser:
        raise PermissionDenied


def _status(conectado, testado=None, ok=None, texto=""):
    if not conectado:
        return {"rotulo": "Não configurado", "tom": "neutral", "texto": texto}
    if testado and not ok:
        return {"rotulo": "Falha no teste", "tom": "danger", "texto": texto}
    return {"rotulo": "Configurado", "tom": "success", "texto": texto}


@login_required
def integracoes(request):
    _superuser(request)
    from crm.models import WhatsAppConfiguration
    from django.conf import settings
    from financeiro.models import ConfiguracaoCobranca

    apis = {i.servico: i for i in IntegracaoAPI.objects.all()}
    ia = AIConfiguration.objects.first()
    contas_banco = list(ConfiguracaoCobranca.objects.all())
    banco = next((c for c in contas_banco if c.padrao), contas_banco[0] if contas_banco else None)
    whatsapp = WhatsAppConfiguration.objects.first()
    smtp = SMTPConfiguration.objects.first()
    certificado = A1Certificate.objects.first()
    djen = apis.get("djen")
    datajud = apis.get("datajud")
    autentique_cfg = apis.get("autentique")
    cards = [
        {"grupo": "Financeiro", "titulo": "Banco e cobranças", "icone": "receivable", "url": reverse("banco-configuracao"),
         "descricao": "Asaas, Banco Inter, Mercado Pago ou Efí (uma ou várias contas) para boleto, Pix e cartão com baixa automática; qualquer outro banco por extrato OFX.",
         "status": _status(bool(banco and banco.tem_chave), banco and banco.ultimo_teste_em, banco and banco.ultimo_teste_ok,
                           f"{len(contas_banco)} conta(s) · padrão: {banco}" if banco else "")},
        {"grupo": "Documentos", "titulo": "Autentique (assinatura eletrônica)", "icone": "pen", "url": reverse("integracao-api", args=["autentique"]),
         "descricao": SERVICOS["autentique"]["descricao"],
         "status": _status(bool(autentique_cfg and autentique_cfg.tem_chave), autentique_cfg and autentique_cfg.ultimo_teste_em,
                           autentique_cfg and autentique_cfg.ultimo_teste_ok)},
        {"grupo": "Documentos", "titulo": "Certificado digital A1 (ICP-Brasil)", "icone": "shield", "url": reverse("certificate-settings"),
         "descricao": "Assina PDFs com validade ICP-Brasil e serve para integrações fiscais.",
         "status": _status(bool(certificado), certificado and True, certificado and certificado.valid_until > timezone.now(),
                           f"Válido até {certificado.valid_until:%d/%m/%Y}" if certificado else "")},
        {"grupo": "Jurídico", "titulo": "DataJud (CNJ)", "icone": "radar", "url": reverse("integracao-api", args=["datajud"]),
         "descricao": SERVICOS["datajud"]["descricao"],
         "status": {"rotulo": "Chave própria" if datajud and datajud.tem_chave else "Chave pública do CNJ", "tom": "success", "texto": ""}},
        {"grupo": "Jurídico", "titulo": "DJEN (busca por OAB)", "icone": "search", "url": reverse("integracao-api", args=["djen"]),
         "descricao": SERVICOS["djen"]["descricao"],
         "status": _status(bool((djen and djen.endereco) or getattr(settings, "DJEN_BASE_URL", "")),
                           texto="Pelo .env do servidor" if not (djen and djen.endereco) and getattr(settings, "DJEN_BASE_URL", "") else "")},
        {"grupo": "Atendimento", "titulo": "WhatsApp (Meta)", "icone": "phone-chat", "url": reverse("whatsapp-settings"),
         "descricao": "Caixa de entrada, bot e envio de mensagens aos clientes.",
         "status": _status(bool(whatsapp and whatsapp.access_token_encrypted))},
        {"grupo": "Atendimento", "titulo": "E-mail (SMTP)", "icone": "email", "url": reverse("email-settings"),
         "descricao": "Recuperação de senha, comunicados e avisos de chamados.",
         "status": _status(bool(smtp and smtp.is_active), texto=smtp.from_email if smtp else "")},
        {"grupo": "Inteligência artificial", "titulo": "IA (Claude, OpenAI ou Gemini)", "icone": "spark", "url": reverse("ai-settings"),
         "descricao": "Análise de publicações, resumos, peças, assistente e vity.IA.",
         "status": _status(bool(ia and ia.has_api_key), ia and ia.last_test_at, ia and ia.last_test_ok, str(ia) if ia else "")},
    ]
    return render(
        request, "core/integracoes.html",
        {"page_title": "Integrações e APIs", "active_module": "integracoes", "cards": cards},
    )


@login_required
def integracao_api(request, servico):
    _superuser(request)
    if servico not in SERVICOS:
        raise Http404
    config = IntegracaoAPI.objects.filter(servico=servico).first()
    if request.method == "POST" and request.POST.get("acao") == "testar":
        if not config:
            messages.error(request, "Salve a configuração antes de testar.")
            return redirect("integracao-api", servico=servico)
        ok, mensagem = _testar(servico, config)
        config.ultimo_teste_em, config.ultimo_teste_ok, config.ultimo_teste_mensagem = timezone.now(), ok, mensagem[:500]
        config.save(update_fields=["ultimo_teste_em", "ultimo_teste_ok", "ultimo_teste_mensagem"])
        (messages.success if ok else messages.error)(request, mensagem)
        return redirect("integracao-api", servico=servico)
    form = IntegracaoAPIForm(request.POST if request.method == "POST" else None, instance=config, servico=servico)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Integração salva. Use “Testar conexão” para conferir.")
        return redirect("integracao-api", servico=servico)
    webhook = ""
    if servico == "autentique" and config and config.webhook_token:
        webhook = request.build_absolute_uri(reverse("assinatura-webhook", args=[config.webhook_token]))
    return render(
        request,
        "core/settings/integracao_api.html",
        {
            "page_title": SERVICOS[servico]["titulo"],
            "active_module": "integracoes",
            "servico": servico,
            "info": SERVICOS[servico],
            "form": form,
            "config": config,
            "webhook": webhook,
        },
    )


def _testar(servico, config):
    if servico == "autentique":
        from juridico import autentique

        return autentique.testar()
    if servico == "datajud":
        from juridico import datajud

        return datajud.testar()
    from juridico import djen

    try:
        djen._get({"numeroOab": "1", "ufOab": "RJ", "itensPorPagina": 1, "pagina": 1}, espera=lambda s: None)
    except djen.DJENErro as exc:
        return False, str(exc)
    return True, "O ponto de acesso respondeu e o DJEN aceitou a consulta."


@login_required
@require_POST
def integracao_api_remover(request, servico):
    _superuser(request)
    IntegracaoAPI.objects.filter(servico=servico).delete()
    messages.success(request, "Integração removida e chave apagada.")
    return redirect("integracoes")
