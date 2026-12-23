import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.secure_storage import encrypt_text

from . import whatsapp, whatsapp_qr
from .models import ConversaWhatsApp, LigacaoWhatsApp, MensagemWhatsApp, WhatsAppConfiguration
from .test_whatsapp import TEST_KEY, FakeGraph, WhatsAppBaseTestCase, texto
from .test_whatsapp_qr import SENHA, SERVICO, ServicoFalso


def evento_ligacao(call_id, evento, telefone="5521988887777", **extra):
    item = {"id": call_id, "from": telefone, "to": "552133334444", "event": evento, "direction": "USER_INITIATED"}
    item.update(extra)
    return {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "calls", "value": {
            "contacts": [{"wa_id": telefone, "profile": {"name": "Maria"}}],
            "calls": [item],
        }}]}],
    }


class GraphComLigacoes(FakeGraph):
    def __call__(self, method, path, cred, *, payload=None, body=None, content_type=None, raw=False):
        if path.endswith("/calls"):
            self.calls.append({"method": method, "path": path, "payload": payload})
            if self.fail_with:
                raise whatsapp.WhatsAppError(self.fail_with)
            if payload.get("action") == "connect":
                return {"messaging_product": "whatsapp", "calls": [{"id": "wacid.saida1"}]}
            return {"success": True}
        return super().__call__(method, path, cred, payload=payload, body=body, content_type=content_type, raw=raw)

    def acoes(self):
        return [c["payload"]["action"] for c in self.calls if c["path"].endswith("/calls")]


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class LigacoesPeloQRCodeTests(WhatsAppBaseTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        WhatsAppConfiguration.objects.create(
            provedor=WhatsAppConfiguration.Provedor.QRCODE,
            gateway_url=SERVICO,
            gateway_token_encrypted=encrypt_text(SENHA),
            gateway_token_hint=SENHA[-4:],
            bot_enabled=False,
        )
        patcher = patch.object(whatsapp_qr.urllib.request, "urlopen", ServicoFalso())
        patcher.start()
        self.addCleanup(patcher.stop)

    def gateway(self, payload):
        resposta = self.client.post(
            reverse("crm-whatsapp-qrcode-webhook"), json.dumps(payload), content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {SENHA}",
        )
        self.assertEqual(resposta.status_code, 200)

    def test_ligacao_tocando_aparece_e_atendida_no_celular_fica_no_historico(self):
        self.gateway(evento_ligacao("CALL1", "connect"))
        ligacao = LigacaoWhatsApp.objects.get()
        self.assertEqual((ligacao.status, ligacao.provedor, ligacao.direcao), ("tocando", "qrcode", "entrada"))

        self.client.force_login(self.manager)
        tocando = self.client.get(reverse("whatsapp-ligacoes-tocando")).json()["ligacoes"]
        self.assertEqual(len(tocando), 1)
        self.assertEqual(tocando[0]["nome"], "Maria")
        self.assertFalse(tocando[0]["voz"])  # pelo QR code a voz fica no celular
        self.assertNotIn("sdp", tocando[0])

        self.gateway(evento_ligacao("CALL1", "accept"))
        LigacaoWhatsApp.objects.filter(pk=ligacao.pk).update(atendida_em=timezone.now() - timedelta(seconds=125))
        self.gateway(evento_ligacao("CALL1", "terminate"))
        self.gateway(evento_ligacao("CALL1", "terminate"))  # repetido: ignorado

        ligacao.refresh_from_db()
        self.assertEqual(ligacao.status, "atendida")
        self.assertGreaterEqual(ligacao.duracao_segundos, 125)
        registro = MensagemWhatsApp.objects.get(tipo=MensagemWhatsApp.Tipo.LIGACAO)
        self.assertTrue(registro.texto.startswith("Ligação recebida · 2 min"))
        self.assertEqual(ligacao.mensagem, registro)
        self.assertEqual(self.client.get(reverse("whatsapp-ligacoes-tocando")).json()["ligacoes"], [])

        pagina = self.client.get(reverse("whatsapp-conversa", args=[ligacao.conversa_id]))
        self.assertContains(pagina, "atendida no celular")
        self.assertContains(pagina, "Ligar")

    def test_ligacao_perdida_vira_pendencia_para_a_equipe(self):
        self.gateway(evento_ligacao("CALL2", "connect"))
        self.gateway(evento_ligacao("CALL2", "timeout"))
        conversa = ConversaWhatsApp.objects.get()
        self.assertEqual(conversa.status, ConversaWhatsApp.Status.AGUARDANDO_VENDEDOR)
        self.assertEqual(conversa.nao_lidas, 1)
        self.assertIn("Ligação perdida", conversa.ultima_mensagem_texto)
        self.assertEqual(LigacaoWhatsApp.objects.get().status, "perdida")

    def test_ligacao_presa_tocando_expira_como_perdida(self):
        self.gateway(evento_ligacao("CALL3", "connect"))
        LigacaoWhatsApp.objects.update(iniciada_em=timezone.now() - timedelta(minutes=5))
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("whatsapp-ligacoes-tocando")).json()["ligacoes"], [])
        self.assertEqual(LigacaoWhatsApp.objects.get().status, "perdida")

    def test_ligar_pelo_erp_fica_indisponivel_pelo_qrcode(self):
        conversa = self.conversa_aberta()
        self.client.force_login(self.manager)
        resposta = self.client.post(
            reverse("whatsapp-ligar", args=[conversa.pk]), json.dumps({"sdp": "v=0"}), content_type="application/json"
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("API oficial", resposta.json()["erro"])
        self.assertNotContains(self.client.get(reverse("whatsapp-conversa", args=[conversa.pk])), "Ligar pelo ERP")


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class LigacoesPelaApiDaMetaTests(WhatsAppBaseTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.graph = GraphComLigacoes()
        patcher = patch.object(whatsapp, "_graph_request", self.graph)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.configure(bot_enabled=False, ligacoes_no_erp=True)
        self.client.force_login(self.manager)

    def test_atender_pelo_navegador_envia_a_resposta_para_a_meta(self):
        self.post_webhook(evento_ligacao("wacid.1", "connect", session={"sdp_type": "offer", "sdp": "v=0 oferta"}))
        tocando = self.client.get(reverse("whatsapp-ligacoes-tocando")).json()["ligacoes"]
        self.assertTrue(tocando[0]["voz"])
        self.assertEqual(tocando[0]["sdp"], "v=0 oferta")

        resposta = self.client.post(tocando[0]["atender_url"], json.dumps({"sdp": "v=0 resposta"}), content_type="application/json")
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.graph.acoes(), ["pre_accept", "accept"])
        self.assertEqual(self.graph.calls[-1]["payload"]["session"], {"sdp_type": "answer", "sdp": "v=0 resposta"})
        ligacao = LigacaoWhatsApp.objects.get()
        self.assertEqual((ligacao.status, ligacao.atendente), ("em_andamento", self.manager))

        self.post_webhook(evento_ligacao("wacid.1", "terminate", status="COMPLETED", duration=95))
        ligacao.refresh_from_db()
        self.assertEqual((ligacao.status, ligacao.duracao_segundos), ("atendida", 95))
        self.assertEqual(ligacao.mensagem.texto, "Ligação recebida · 1 min 35 s")

    def test_ligar_pelo_erp_e_receber_a_resposta_do_cliente(self):
        conversa = self.conversa_aberta()
        self.assertContains(self.client.get(reverse("whatsapp-conversa", args=[conversa.pk])), "Ligar pelo ERP")
        resposta = self.client.post(
            reverse("whatsapp-ligar", args=[conversa.pk]), json.dumps({"sdp": "v=0 oferta"}), content_type="application/json"
        )
        self.assertEqual(resposta.status_code, 200)
        enviado = self.graph.calls[-1]["payload"]
        self.assertEqual((enviado["to"], enviado["action"]), ("5521988887777", "connect"))

        self.post_webhook(evento_ligacao(
            "wacid.saida1", "connect", direction="BUSINESS_INITIATED", to="5521988887777",
            session={"sdp_type": "answer", "sdp": "v=0 resposta"},
        ))
        estado = self.client.get(resposta.json()["estado_url"]).json()
        self.assertEqual((estado["status"], estado["sdp_resposta"]), ("em_andamento", "v=0 resposta"))

        encerrada = self.client.post(resposta.json()["encerrar_url"]).json()
        self.assertTrue(encerrada["finalizada"])
        self.assertEqual(self.graph.acoes()[-1], "terminate")
        self.assertTrue(LigacaoWhatsApp.objects.get().mensagem.texto.startswith("Ligação feita"))

    def test_cliente_recusou_a_ligacao(self):
        conversa = self.conversa_aberta()
        self.client.post(reverse("whatsapp-ligar", args=[conversa.pk]), json.dumps({"sdp": "v=0"}), content_type="application/json")
        self.post_webhook({"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "calls", "value": {
            "statuses": [{"id": "wacid.saida1", "type": "call", "status": "REJECTED", "recipient_id": "5521988887777"}],
        }}]}]})
        self.assertEqual(LigacaoWhatsApp.objects.get().status, "recusada")


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class ConversasEncerradasTests(WhatsAppBaseTestCase):
    def setUp(self):
        super().setUp()
        self.configure(bot_enabled=False)
        self.client.force_login(self.manager)

    def test_encerrada_continua_disponivel_para_consulta(self):
        conversa = self.conversa_aberta()
        MensagemWhatsApp.objects.create(conversa=conversa, direcao="entrada", texto="Quero saber dos honorários")
        self.client.post(reverse("whatsapp-acao", args=[conversa.pk]), {"action": "encerrar"})
        conversa.refresh_from_db()
        self.assertEqual(conversa.status, ConversaWhatsApp.Status.ENCERRADA)
        self.assertEqual(conversa.encerrada_por, self.manager)
        self.assertIsNotNone(conversa.encerrada_em)
        self.assertTrue(conversa.mensagens.filter(tipo="event", texto__contains="encerrou").exists())

        andamento = self.client.get(reverse("whatsapp-lista")).json()
        self.assertNotIn("Maria Cliente", andamento["html"])
        encerradas = self.client.get(reverse("whatsapp-lista"), {"aba": "encerradas"}).json()
        self.assertIn("Maria Cliente", encerradas["html"])
        self.assertIn("Encerrada · Ana", encerradas["html"])
        antigo = self.client.get(reverse("whatsapp-inbox"), {"f": "encerradas"})  # endereço antigo
        self.assertContains(antigo, "Maria Cliente")
        busca = self.client.get(reverse("whatsapp-lista"), {"aba": "todas", "q": "honorários"}).json()
        self.assertIn("Maria Cliente", busca["html"])

        pagina = self.client.get(reverse("whatsapp-conversa", args=[conversa.pk]))
        self.assertContains(pagina, "aberta só para consulta")
        self.assertContains(pagina, "Reabrir conversa")
        self.assertNotContains(pagina, 'id="wa-composer"')
        self.assertContains(pagina, "Atendimentos anteriores")

        exportada = self.client.get(reverse("whatsapp-exportar", args=[conversa.pk]))
        self.assertContains(exportada, "Quero saber dos honorários")

        self.client.post(reverse("whatsapp-acao", args=[conversa.pk]), {"action": "reabrir"})
        conversa.refresh_from_db()
        self.assertEqual(conversa.status, ConversaWhatsApp.Status.AGUARDANDO_VENDEDOR)

    def test_periodo_das_encerradas(self):
        antiga = self.conversa_aberta(
            status=ConversaWhatsApp.Status.ENCERRADA, encerrada_em=timezone.now() - timedelta(days=200)
        )
        lista = self.client.get(reverse("whatsapp-lista"), {"aba": "encerradas"}).json()
        self.assertNotIn("Maria Cliente", lista["html"])
        lista = self.client.get(reverse("whatsapp-lista"), {"aba": "encerradas", "periodo": "365"}).json()
        self.assertIn("Maria Cliente", lista["html"])
        self.assertEqual(lista["total"], 1)
        self.assertEqual(antiga.pk, ConversaWhatsApp.objects.get().pk)

    def test_registrar_ligacao_feita_pelo_celular(self):
        conversa = self.conversa_aberta()
        self.client.post(
            reverse("whatsapp-ligacao-registrar", args=[conversa.pk]),
            {"resultado": "atendida", "minutos": "5", "anotacao": "Combinou de trazer os laudos"},
        )
        ligacao = LigacaoWhatsApp.objects.get()
        self.assertEqual((ligacao.provedor, ligacao.direcao, ligacao.status), ("manual", "saida", "atendida"))
        self.assertEqual(ligacao.mensagem.texto, "Ligação feita · 5 min")
        pagina = self.client.get(reverse("whatsapp-conversa", args=[conversa.pk]))
        self.assertContains(pagina, "Combinou de trazer os laudos")

    def test_registros_nao_vao_para_o_historico_do_bot(self):
        conversa = self.conversa_aberta()
        self.post_webhook({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
            "messages": [texto("wamid.h1", "Oi")],
        }}]}]})
        conversa = ConversaWhatsApp.objects.get(pk=conversa.pk)
        self.client.post(reverse("whatsapp-ligacao-registrar", args=[conversa.pk]), {"resultado": "sem_resposta"})
        self.client.post(reverse("whatsapp-acao", args=[conversa.pk]), {"action": "encerrar"})
        historico = whatsapp._historico_para_ia(conversa)
        self.assertEqual(historico, [{"role": "user", "content": "Oi"}])
