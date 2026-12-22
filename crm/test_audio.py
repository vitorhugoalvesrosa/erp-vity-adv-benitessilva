import subprocess
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from core.secure_storage import encrypt_text

from . import audio, whatsapp, whatsapp_qr
from .models import MensagemWhatsApp, WhatsAppConfiguration
from .test_whatsapp_qr import SENHA, SERVICO, TEST_KEY, ServicoFalso

OGG = b"OggS\x00voz-convertida"


class ConversaoTests(TestCase):
    def test_sem_ffmpeg_avisa(self):
        with patch.object(audio.shutil, "which", return_value=None):
            with self.assertRaisesMessage(audio.ErroAudio, "ffmpeg"):
                audio.converter_para_voz(b"webm")

    def test_converte_com_ffmpeg_para_ogg_opus_mono(self):
        chamadas = []

        def falso_ffmpeg(comando, **kwargs):
            chamadas.append(comando)
            with open(comando[-1], "wb") as saida:
                saida.write(OGG)
            return subprocess.CompletedProcess(comando, 0, b"", b"")

        with patch.object(audio.shutil, "which", return_value="/usr/bin/ffmpeg"), patch.object(audio.subprocess, "run", falso_ffmpeg):
            self.assertEqual(audio.converter_para_voz(b"webm-gravado"), OGG)
        comando = chamadas[0]
        self.assertIn("libopus", comando)
        self.assertEqual(comando[comando.index("-ac") + 1], "1")
        self.assertEqual(comando[comando.index("-f") + 1], "ogg")

    def test_falha_do_ffmpeg_vira_mensagem_amigavel(self):
        falha = subprocess.CompletedProcess([], 1, b"", b"Invalid data")
        with patch.object(audio.shutil, "which", return_value="/usr/bin/ffmpeg"), patch.object(audio.subprocess, "run", return_value=falha):
            with self.assertRaisesMessage(audio.ErroAudio, "converter"):
                audio.converter_para_voz(b"lixo")


@override_settings(CONFIG_ENCRYPTION_KEY=TEST_KEY)
class AudioNaConversaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("audio-admin", password="x")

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
        self.client.force_login(self.admin)
        self.conversa = whatsapp.abrir_conversa("5521988887777", nome="Maria")

    def gravar(self, **extra):
        arquivo = SimpleUploadedFile("audio.webm", b"webm-gravado", content_type="audio/webm")
        return self.client.post(
            reverse("whatsapp-enviar", args=[self.conversa.pk]), {"audio": arquivo}, HTTP_X_REQUESTED_WITH="fetch", **extra
        )

    def test_audio_gravado_vai_como_mensagem_de_voz(self):
        with patch.object(audio, "converter_para_voz", return_value=OGG):
            resposta = self.gravar()

        self.assertEqual(resposta.status_code, 200, resposta.content)
        pedido = self.servico.ultimos("/enviar")[-1]["corpo"]
        self.assertEqual((pedido["tipo"], pedido["mime"], pedido["voz"]), ("audio", "audio/ogg", True))
        self.assertEqual(pedido["texto"], "")
        mensagem = MensagemWhatsApp.objects.get(direcao="saida")
        self.assertEqual((mensagem.tipo, mensagem.midia_mime), ("audio", "audio/ogg"))
        self.assertEqual(mensagem.midia_id, mensagem.provider_message_id)  # dá para ouvir na conversa
        self.assertIn("wa-audio", resposta.json()["mensagem"]["html"])

    def test_sem_ffmpeg_mostra_erro_e_nao_envia(self):
        with patch.object(audio.shutil, "which", return_value=None):
            resposta = self.gravar()
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("ffmpeg", resposta.json()["erro"])
        self.assertEqual(self.servico.ultimos("/enviar"), [])

    def test_audio_toca_em_pedacos_range(self):
        mensagem = MensagemWhatsApp.objects.create(
            conversa=self.conversa, direcao="entrada", tipo="audio", midia_id="3EB0AUDIO", midia_mime="audio/ogg",
        )
        url = reverse("whatsapp-midia", args=[mensagem.pk])

        inteiro = self.client.get(url)
        self.assertEqual(inteiro.status_code, 200)
        self.assertEqual(inteiro["Accept-Ranges"], "bytes")
        self.assertEqual(inteiro.content, b"%PDF-1.4")  # o serviço falso devolve sempre este arquivo

        pedaco = self.client.get(url, HTTP_RANGE="bytes=0-3")
        self.assertEqual(pedaco.status_code, 206)
        self.assertEqual(pedaco.content, b"%PDF")
        self.assertEqual(pedaco["Content-Range"], "bytes 0-3/8")
        self.assertEqual(len(self.servico.ultimos("/midia/3EB0AUDIO")), 1)  # o segundo pedido veio do cache

        self.assertEqual(self.client.get(url, HTTP_RANGE="bytes=50-").status_code, 416)
