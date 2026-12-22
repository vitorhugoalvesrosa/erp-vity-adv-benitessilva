from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.secure_storage import encrypt_text

from . import avisos, whatsapp, whatsapp_qr
from .models import AnexoCliente, AvisosWhatsAppConfig, AvisoWhatsApp, Conta, Proposta, WhatsAppConfiguration
from .test_whatsapp_qr import SENHA, SERVICO, TEST_KEY, ServicoFalso, payload_mensagem

Status = AvisoWhatsApp.Status
Tipo = AvisoWhatsApp.Tipo


def quando(dia=16, hora=10, minuto=0):
    """16/12/2026 é uma quarta-feira."""
    return timezone.make_aware(datetime(2026, 12, dia, hora, minuto))


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class AvisosWhatsAppTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("avisos-admin", password="x")
        cls.conta = Conta.objects.create(
            nome="MARIA DA SILVA", documento="12345678901", tipo_pessoa=Conta.TipoPessoa.PF,
            telefone="(21) 98888-7777", aceita_avisos_whatsapp=True,
        )

    def setUp(self):
        cache.clear()
        WhatsAppConfiguration.objects.create(
            provedor=WhatsAppConfiguration.Provedor.QRCODE,
            gateway_url=SERVICO,
            gateway_token_encrypted=encrypt_text(SENHA),
            gateway_token_hint=SENHA[-4:],
            bot_enabled=False,
        )
        self.servico = ServicoFalso()
        patcher = patch.object(whatsapp_qr.urllib.request, "urlopen", self.servico)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = AvisosWhatsAppConfig.objects.create(ativo=True, parcela_ativo=True, andamento_ativo=True)
        self.agora = quando()

    # --- dados -----------------------------------------------------------------------

    def processo(self, conta=None, numero="0000001-00.2026.8.19.0001"):
        from juridico.models import Processo

        return Processo.objects.create(
            numero_cnj=numero, titulo="Ação de cobrança", cliente=conta or self.conta, tribunal="TJRJ", responsavel=self.admin
        )

    def audiencia(self, data_hora=None, **extra):
        from juridico.models import Audiencia

        return Audiencia.objects.create(
            processo=self.processo(), titulo="Conciliação", data_hora=data_hora or quando(17, 14, 30),
            responsavel=self.admin, local="Fórum Central, sala 3", **extra,
        )

    def parcela(self, vencimento, valor="350.00"):
        from financeiro.models import ContaReceber, PedidoVenda

        proposta = Proposta.objects.create(conta=self.conta, valor_total=valor, data_validade=vencimento)
        pedido = PedidoVenda.objects.create(proposta=proposta, valor_final=valor, data_faturamento=vencimento)
        return ContaReceber.objects.create(conta=self.conta, pedido_venda=pedido, valor_parcela=valor, data_vencimento=vencimento)

    def anexo(self, validade, categoria=AnexoCliente.Categoria.PROCURACAO, **extra):
        return AnexoCliente.objects.create(
            conta=self.conta, nome_arquivo="doc.pdf", categoria=categoria, validade=validade, conteudo=b"x", **extra
        )

    # --- geração ---------------------------------------------------------------------

    def test_gera_um_aviso_por_evento_e_nao_repete(self):
        self.audiencia()
        self.anexo(self.agora.date() + timedelta(days=10), descricao="Procuração")
        self.parcela(self.agora.date() + timedelta(days=2))

        criados = avisos.gerar(self.agora)

        self.assertEqual(criados, {Tipo.AUDIENCIA: 1, Tipo.DOCUMENTO: 1, Tipo.PARCELA: 1})
        self.assertEqual(avisos.gerar(self.agora), {})
        audiencia = AvisoWhatsApp.objects.get(tipo=Tipo.AUDIENCIA)
        self.assertEqual(audiencia.status, Status.REVISAO)  # revisar antes é o padrão
        self.assertIn("Olá, Maria!", audiencia.texto)
        self.assertIn("17/12/2026, às 14:30", audiencia.texto)
        self.assertIn("Fórum Central", audiencia.texto)
        self.assertTrue(audiencia.texto.endswith("responda SAIR."))
        self.assertIn("R$ 350,00", AvisoWhatsApp.objects.get(tipo=Tipo.PARCELA).texto)

    def test_sem_autorizacao_ou_desligado_nao_gera(self):
        Conta.objects.filter(pk=self.conta.pk).update(aceita_avisos_whatsapp=False)
        self.audiencia()
        self.assertEqual(avisos.gerar(self.agora), {})
        Conta.objects.filter(pk=self.conta.pk).update(aceita_avisos_whatsapp=True)
        self.config.ativo = False
        self.config.save()
        self.assertEqual(avisos.gerar(self.agora), {})
        self.assertFalse(AvisoWhatsApp.objects.exists())

    def test_fora_da_antecedencia_e_documento_ja_substituido_nao_geram(self):
        self.audiencia(data_hora=quando(20, 10))  # 4 dias depois; antecedência padrão é 1
        self.anexo(self.agora.date() + timedelta(days=5))
        self.anexo(self.agora.date() + timedelta(days=700))  # o cliente já mandou a procuração nova
        self.assertEqual(avisos.gerar(self.agora), {})

    def test_andamento_so_para_movimentacao_recente(self):
        from juridico.models import Movimentacao

        processo = self.processo()
        Movimentacao.objects.create(processo=processo, data=self.agora.date() - timedelta(days=60), descricao="Antiga")
        self.assertEqual(avisos.gerar(self.agora), {})
        Movimentacao.objects.create(processo=processo, data=self.agora.date(), descricao="Juntada de petição")
        Movimentacao.objects.create(processo=processo, data=self.agora.date(), descricao="Conclusos")
        self.assertEqual(avisos.gerar(self.agora), {Tipo.ANDAMENTO: 1})  # um por processo por dia

    def test_texto_personalizado_com_campo_errado_nao_quebra(self):
        self.config.audiencia_texto = "Oi {nome}, {data} {campo_que_nao_existe}"
        self.config.save()
        self.audiencia()
        avisos.gerar(self.agora)
        self.assertIn("Oi Maria, 17/12/2026 {campo_que_nao_existe}", AvisoWhatsApp.objects.get().texto)

    # --- envio -----------------------------------------------------------------------

    def na_fila(self, n=1):
        for i in range(n):
            AvisoWhatsApp.objects.create(conta=self.conta, tipo=Tipo.ANDAMENTO, chave=f"teste:{i}", texto=f"Aviso {i}",
                                         referencia_id=self.processo(numero=f"000000{i}-00.2026.8.19.0002").pk)

    def test_envia_com_limite_e_intervalo(self):
        self.config.limite_diario = 2
        self.config.intervalo_segundos = 60
        self.config.save()
        self.na_fila(3)
        esperas = []

        resumo = avisos.enviar(self.agora, dormir=esperas.append)

        self.assertEqual(resumo["enviados"], 2)
        self.assertEqual(len(self.servico.ultimos("/enviar")), 2)
        self.assertEqual(len(esperas), 1)
        self.assertGreaterEqual(esperas[0], 60)
        self.assertEqual(AvisoWhatsApp.objects.filter(status=Status.ENVIADO).count(), 2)
        self.assertEqual(AvisoWhatsApp.objects.filter(status=Status.FILA).count(), 1)
        self.assertIsNotNone(AvisoWhatsApp.objects.filter(status=Status.ENVIADO).first().conversa_id)
        # Limite do dia já atingido: a próxima rodada não manda nada.
        self.assertEqual(avisos.enviar(self.agora + timedelta(hours=1), dormir=esperas.append)["enviados"], 0)

    def test_nao_envia_fora_do_horario_nem_no_fim_de_semana(self):
        self.na_fila()
        self.assertIn("dias úteis", avisos.enviar(quando(19, 10), dormir=lambda s: None)["motivo"])  # sábado
        self.assertIn("horário", avisos.enviar(quando(16, 20), dormir=lambda s: None)["motivo"])
        self.assertEqual(self.servico.ultimos("/enviar"), [])

    def test_aviso_em_revisao_nao_sai(self):
        self.audiencia()
        avisos.gerar(self.agora)
        self.assertEqual(avisos.enviar(self.agora, dormir=lambda s: None)["enviados"], 0)

    def test_cancela_audiencia_remarcada_e_parcela_paga(self):
        from financeiro.models import ContaReceber

        self.config.revisar_antes = False
        self.config.save()
        audiencia = self.audiencia()
        parcela = self.parcela(self.agora.date() + timedelta(days=1))
        avisos.gerar(self.agora)
        audiencia.data_hora = quando(17, 16)
        audiencia.save()
        ContaReceber.objects.filter(pk=parcela.pk).update(status_pagamento=ContaReceber.StatusPagamento.PAGO)

        resumo = avisos.enviar(self.agora, dormir=lambda s: None)

        self.assertEqual((resumo["enviados"], resumo["cancelados"]), (0, 2))
        self.assertEqual(self.servico.ultimos("/enviar"), [])
        # A audiência remarcada ganha um aviso novo na próxima geração.
        self.assertEqual(avisos.gerar(self.agora), {Tipo.AUDIENCIA: 1})

    def test_envio_bloqueado_no_dev(self):
        self.na_fila()
        with override_settings(AMBIENTE_DEV=True, DEV_PERMITIR_ENVIOS=False):
            resumo = avisos.enviar(self.agora, dormir=lambda s: None)
        self.assertEqual(resumo["erros"], 1)
        self.assertEqual(self.servico.ultimos("/enviar"), [])
        self.assertIn("DEV", AvisoWhatsApp.objects.get().erro)

    # --- SAIR ------------------------------------------------------------------------

    def test_cliente_responde_sair_e_para_de_receber(self):
        self.na_fila()
        whatsapp.abrir_conversa("5521988887777", conta=self.conta)

        whatsapp.processar_webhook(payload_mensagem("wamid.sair", " Sair! "))

        self.conta.refresh_from_db()
        self.assertFalse(self.conta.aceita_avisos_whatsapp)
        self.assertEqual(AvisoWhatsApp.objects.get().status, Status.CANCELADO)
        confirmacao = self.servico.ultimos("/enviar")[-1]["corpo"]["texto"]
        self.assertIn("não vai mais receber avisos", confirmacao)

    def test_sair_de_quem_nao_recebe_avisos_segue_para_o_atendimento_normal(self):
        Conta.objects.filter(pk=self.conta.pk).update(aceita_avisos_whatsapp=False)
        whatsapp.abrir_conversa("5521988887777", conta=self.conta)
        whatsapp.processar_webhook(payload_mensagem("wamid.sair2", "sair"))
        self.assertEqual(self.servico.ultimos("/enviar"), [])

    # --- telas -----------------------------------------------------------------------

    def test_revisao_aprova_com_texto_editado(self):
        self.client.force_login(self.admin)
        self.audiencia()
        avisos.gerar(self.agora)
        aviso = AvisoWhatsApp.objects.get()

        resposta = self.client.get(reverse("whatsapp-avisos"))
        self.assertContains(resposta, "MARIA DA SILVA")
        self.client.post(reverse("whatsapp-avisos"), {"action": "aprovar", "aviso": aviso.pk, "texto": "Texto revisado"})

        aviso.refresh_from_db()
        self.assertEqual((aviso.status, aviso.texto, aviso.revisado_por), (Status.FILA, "Texto revisado", self.admin))

    def test_configuracao_recusa_limites_arriscados(self):
        self.client.force_login(self.admin)
        dados = {
            "ativo": "on", "revisar_antes": "on", "limite_diario": 500, "intervalo_segundos": 5,
            "hora_inicio": 9, "hora_fim": 18, "audiencia_dias": 1, "documento_dias": 15, "parcela_dias": 3,
        }
        resposta = self.client.post(reverse("whatsapp-avisos-config"), dados)
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(set(resposta.context["form"].errors), {"limite_diario", "intervalo_segundos"})

        dados.update(limite_diario=20, intervalo_segundos=90)
        self.assertRedirects(self.client.post(reverse("whatsapp-avisos-config"), dados), reverse("whatsapp-avisos-config"))
        self.config.refresh_from_db()
        self.assertEqual((self.config.limite_diario, self.config.intervalo_segundos), (20, 90))

    def test_configuracao_so_para_administrador(self):
        usuario = get_user_model().objects.create_user("avisos-comum", password="x")
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(reverse("whatsapp-avisos-config")).status_code, 403)
        self.assertEqual(self.client.get(reverse("whatsapp-avisos")).status_code, 403)

    def test_reais(self):
        self.assertEqual(avisos._reais(Decimal("1234.5")), "R$ 1.234,50")
