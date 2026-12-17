from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.access_control import MANAGER_GROUP, setup_access_groups
from core.test_advogados import CNJ_EXISTENTE, CNJ_NOVO, Resposta, item
from crm.models import Conta
from juridico import djen
from juridico.models import Advogado, Audiencia, Prazo, Processo, Publicacao, somar_dias_uteis


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        cls.user = get_user_model().objects.create_user("pub-gerente", password="x", first_name="Kátia")
        cls.user.groups.add(groups[MANAGER_GROUP])
        cls.cliente = Conta.objects.create(nome="Wagner Cliente", documento="12312312312")
        cls.processo = Processo.objects.create(
            numero_cnj=CNJ_EXISTENTE, titulo="Ação indenizatória", cliente=cls.cliente,
            tribunal="TJRJ", responsavel=cls.user,
        )
        cls.advogado = Advogado.objects.create(nome="Kátia Mileny", oab_numero="184436", oab_uf="RJ")

    def setUp(self):
        self.client.force_login(self.user)

    def pub(self, **extra):
        dados = {
            "processo": self.processo, "monitoramento": "Kátia", "tribunal": "TJRJ",
            "titulo": "Intimação", "conteudo": "Intime-se.", "publicada_em": timezone.localdate(),
        }
        dados.update(extra)
        return Publicacao.objects.create(**dados)


class DJENSalvaPublicacoesTests(Base):
    def sincronizar(self, itens):
        with mock.patch.object(djen, "urlopen", lambda request, timeout: Resposta({"count": len(itens), "items": itens})):
            return djen.sincronizar_advogado(self.advogado, dias=30, espera=lambda s: None)

    def test_grava_na_fila_sem_duplicar(self):
        primeiro = {**item(CNJ_EXISTENTE, "2026-11-27"), "id": 111, "tipoComunicacao": "Intimação",
                    "texto": "<p>Fica a parte <b>intimada</b>.</p><p>Prazo de 15 dias.</p>"}
        segundo = {**item(CNJ_NOVO, "2026-11-26"), "id": 222}
        resumo = self.sincronizar([primeiro, segundo])
        self.assertEqual(resumo["novas_publicacoes"], 2)

        pub = Publicacao.objects.get(djen_id="111")
        self.assertEqual(pub.processo, self.processo)
        self.assertEqual(pub.disponibilizada_em, date(2026, 11, 27))  # sexta
        self.assertEqual(pub.publicada_em, date(2026, 11, 30))  # segunda: 1º dia útil seguinte
        self.assertEqual(pub.conteudo, "Fica a parte intimada.\n\nPrazo de 15 dias.")
        self.assertEqual(pub.titulo, "Intimação · Procedimento Comum Cível")
        self.assertEqual(pub.orgao, "1ª Vara Cível da Capital")
        self.assertIn("OAB/RJ 184436", pub.monitoramento)
        self.assertFalse(pub.processada or pub.descartada)

        nao_cadastrado = Publicacao.objects.get(djen_id="222")
        self.assertIsNone(nao_cadastrado.processo)
        self.assertEqual(nao_cadastrado.numero_processo, CNJ_NOVO)

        # Buscar de novo não duplica nem reabre o que já foi tratado.
        pub.marcar("concluir")
        self.assertEqual(self.sincronizar([primeiro, segundo])["novas_publicacoes"], 0)
        self.assertEqual(Publicacao.objects.count(), 2)
        pub.refresh_from_db()
        self.assertTrue(pub.processada)

    def test_cadastrar_o_processo_puxa_as_publicacoes_salvas(self):
        self.sincronizar([{**item(CNJ_NOVO), "id": 333}])
        self.client.post(
            reverse("record-create", args=["processos"]),
            {"numero_cnj": CNJ_NOVO, "titulo": "Novo", "cliente": self.cliente.pk, "tribunal": "TRF2",
             "area": "civel", "status": "ativo", "responsavel": self.user.pk, "valor_causa": "0"},
        )
        processo = Processo.objects.get(numero_cnj=CNJ_NOVO)
        self.assertEqual(Publicacao.objects.get(djen_id="333").processo, processo)


class FilaDePublicacoesTests(Base):
    def test_lista_abre_nas_nao_tratadas_e_concluir_move_para_tratadas(self):
        pendente = self.pub(titulo="Pendente")
        self.pub(titulo="Já tratada", processada=True, tratada_em=timezone.now())
        lista = self.client.get(reverse("record-list", args=["publicacoes"]))
        self.assertEqual(lista.context["status_filter"], "pendentes")
        self.assertEqual(lista.context["page_obj"].paginator.count, 1)
        self.assertContains(lista, "Pendente")
        self.assertNotContains(lista, "Já tratada")
        self.assertEqual(lista.context["publication_kpis"]["nao_tratadas_hoje"], 1)

        voltar = reverse("record-list", args=["publicacoes"]) + "?status=pendentes"
        resposta = self.client.post(
            reverse("publicacao-tratar", args=[pendente.pk]), {"acao": "concluir", "next": voltar}
        )
        self.assertRedirects(resposta, voltar, fetch_redirect_response=False)
        pendente.refresh_from_db()
        self.assertTrue(pendente.processada)
        self.assertIsNotNone(pendente.tratada_em)

        tratadas = self.client.get(reverse("record-list", args=["publicacoes"]) + "?status=tratadas")
        self.assertEqual(tratadas.context["page_obj"].paginator.count, 2)
        self.assertEqual(tratadas.context["publication_kpis"]["tratadas_hoje"], 2)

    def test_concluir_e_descartar_em_lote(self):
        a, b, c = self.pub(titulo="A"), self.pub(titulo="B"), self.pub(titulo="C")
        self.client.post(reverse("publicacoes-lote"), {"acao": "concluir", "ids": [a.pk, b.pk]})
        self.client.post(reverse("publicacoes-lote"), {"acao": "descartar", "ids": [c.pk]})
        self.assertEqual(Publicacao.objects.filter(processada=True).count(), 2)
        c.refresh_from_db()
        self.assertTrue(c.descartada)

    def test_detalhe_concluir_volta_para_a_fila_e_ignora_destino_externo(self):
        pub = self.pub()
        url = reverse("publicacao-ai", args=[pub.pk])
        resposta = self.client.post(url, {"action": "concluir", "next": "https://malicioso.example/"})
        self.assertRedirects(resposta, reverse("record-list", args=["publicacoes"]), fetch_redirect_response=False)
        pagina = self.client.get(url)
        self.assertContains(pagina, "Tratada")

    def test_filtros_por_tribunal_e_periodo(self):
        hoje = timezone.localdate()
        self.pub(tribunal="TJRJ", publicada_em=hoje)
        self.pub(tribunal="TRF2", publicada_em=hoje - timedelta(days=10))
        base = reverse("record-list", args=["publicacoes"])
        self.assertEqual(self.client.get(base + "?tribunal=TRF2").context["page_obj"].paginator.count, 1)
        de = (hoje - timedelta(days=2)).isoformat()
        self.assertEqual(self.client.get(base + f"?de={de}").context["page_obj"].paginator.count, 1)


class PrazoDaPublicacaoTests(Base):
    def test_dias_uteis_pulam_fim_de_semana(self):
        self.assertEqual(somar_dias_uteis(date(2026, 11, 27), 1), date(2026, 11, 30))
        # 14 dias até 18/12; suspensão do CPC art. 220 de 20/12 a 20/01; o 15º é 21/01/2027.
        self.assertEqual(somar_dias_uteis(date(2026, 11, 30), 15), date(2027, 1, 21))
        self.assertEqual(somar_dias_uteis(date(2026, 11, 2), 15), date(2026, 11, 24))

    def test_adicionar_prazo_sugerido_sem_concluir(self):
        pub = self.pub(publicada_em=date(2026, 11, 30), prazo_ia_dias=15)
        self.client.post(reverse("publicacao-tratar", args=[pub.pk]), {"acao": "criar_prazo", "dias": "15"})
        prazo = Prazo.objects.get(publicacao=pub)
        # 08/12 (Dia da Justiça, TJRJ) e 20/12 a 20/01 (CPC art. 220) não contam.
        self.assertEqual((prazo.processo, prazo.data_vencimento), (self.processo, date(2027, 1, 22)))
        pub.refresh_from_db()
        self.assertFalse(pub.processada)  # só fica tratada quando concluir

    def test_texto_do_tratamento_vira_titulo_na_agenda(self):
        pub = self.pub(publicada_em=date(2026, 11, 30), prazo_ia_dias=15)
        url = reverse("publicacao-ai", args=[pub.pk])
        self.client.post(url, {"action": "criar_prazo", "dias": "15", "titulo": "  Apresentar   contestação "})
        prazo = Prazo.objects.get(publicacao=pub)
        self.assertEqual(prazo.titulo, "Apresentar contestação")
        agenda = self.client.get(reverse("agenda") + "?visao=lista")
        self.assertContains(agenda, "Apresentar contestação")
        # Outro tratamento no mesmo vencimento é outro prazo; o mesmo texto repetido não duplica.
        self.client.post(url, {"action": "criar_prazo", "dias": "15", "titulo": "Juntar procuração"})
        self.client.post(url, {"action": "criar_prazo", "dias": "15", "titulo": "Juntar procuração"})
        self.assertEqual(pub.prazos.count(), 2)

    def test_sem_processo_cria_prazo_e_vincula_depois(self):
        pub = self.pub(processo=None, publicada_em=date(2026, 11, 30))
        resposta = self.client.post(
            reverse("publicacao-ai", args=[pub.pk]), {"action": "criar_prazo", "dias": "5"}, follow=True
        )
        self.assertContains(resposta, "Prazo de 5 dias úteis criado")
        prazo = Prazo.objects.get(publicacao=pub)
        self.assertIsNone(prazo.processo)
        pub.processo = self.processo
        pub.save()
        prazo.refresh_from_db()
        self.assertEqual(prazo.processo, self.processo)


class AudienciaEAtendimentoTests(Base):
    def post(self, **dados):
        base = {"titulo": "Reunião", "data_hora": "2026-12-10T14:30", "responsavel": self.user.pk,
                "status": "agendada", "modalidade": "presencial", "tipo": "audiencia"}
        base.update(dados)
        return self.client.post(reverse("record-create", args=["audiencias"]), base)

    def test_atendimento_por_video_sem_processo(self):
        resposta = self.post(tipo="atendimento", modalidade="videoconferencia", cliente=self.cliente.pk,
                             local="meet.google.com/abc-defg-hij")
        self.assertEqual(resposta.status_code, 302)
        atendimento = Audiencia.objects.get()
        self.assertEqual(atendimento.tipo, "atendimento")
        self.assertEqual(atendimento.link_video, "https://meet.google.com/abc-defg-hij")

    def test_audiencia_exige_processo_e_atendimento_exige_cliente(self):
        self.assertEqual(self.post(tipo="audiencia").status_code, 200)
        self.assertEqual(self.post(tipo="atendimento").status_code, 200)
        self.assertFalse(Audiencia.objects.exists())

    def test_audiencia_presencial_herda_cliente_do_processo(self):
        self.post(processo=self.processo.pk, local="Fórum Central, sala 302")
        audiencia = Audiencia.objects.get()
        self.assertEqual(audiencia.cliente, self.cliente)
        self.assertEqual(audiencia.link_video, "")

    def test_formulario_mostra_as_opcoes(self):
        pagina = self.client.get(reverse("record-create", args=["audiencias"]) + "?tipo=atendimento")
        for texto in ("Audiência", "Atendimento", "Presencial", "Videoconferência"):
            self.assertContains(pagina, texto)
        self.assertEqual(pagina.context["form"].initial["tipo"], "atendimento")


class VisaoGeralPublicacoesTests(Base):
    def test_cartao_de_urgentes_ignora_descartadas_e_conta_as_da_ia(self):
        self.pub(urgente=True)
        self.pub(urgente_ia=True)
        self.pub(urgente=True, descartada=True, tratada_em=timezone.now())
        home = self.client.get(reverse("home"))
        cartao = next(s for s in home.context["stats"] if s["label"] == "Publicações urgentes")
        self.assertEqual(cartao["value"], 2)


class PublicacaoOrganizadaTests(Base):
    TEOR = (
        "Processo 0008381-11.2025.8.26.0005 - Cumprimento de sentença - Defeito, nulidade ou anulação - Antonio "
        "Sobral da Silva - Banco Bradesco S.A. - Vistos. Manifeste-se o autor. Prazo: 15 dias. Int. - ADV: KÁTIA "
        "MILENY BENITES PEREIRA DA SILVA (OAB 184436/RJ), RENATA CAMPOS (OAB 302879/SP)"
    )

    def test_tela_separa_partes_destaca_prazo_e_oferece_cadastro(self):
        pub = self.pub(
            processo=None, numero_processo="0008381-11.2025.8.26.0005", titulo="Intimação · CUMPRIMENTO DE SENTENçA",
            conteudo=self.TEOR, monitoramento="KATIA (OAB/RJ 184436)",
        )
        pagina = self.client.get(reverse("publicacao-ai", args=[pub.pk]))
        self.assertContains(pagina, "Intimação · Cumprimento de sentença")
        self.assertContains(pagina, '<mark class="pub-prazo">Prazo: 15 dias</mark>', html=False)
        self.assertContains(pagina, "Advogados intimados")
        self.assertContains(pagina, "is-escritorio")
        self.assertContains(pagina, "Banco Bradesco S.A.")
        self.assertContains(pagina, "Cadastrar processo")
        self.assertIn("numero_cnj=0008381-11.2025.8.26.0005", pagina.context["cadastrar_processo"])

    def test_prazo_do_texto_preenche_o_campo(self):
        pub = self.pub(conteudo=self.TEOR)
        pagina = self.client.get(reverse("publicacao-ai", args=[pub.pk]))
        self.assertEqual(pagina.context["prazo_padrao"], 15)

    def test_lista_comeca_pela_mais_recente(self):
        hoje = timezone.localdate()
        self.pub(titulo="Antiga", publicada_em=hoje - timedelta(days=5))
        self.pub(titulo="Nova", publicada_em=hoje)
        lista = self.client.get(reverse("record-list", args=["publicacoes"]))
        self.assertEqual([p.titulo for p in lista.context["page_obj"].object_list], ["Nova", "Antiga"])
        antigas = self.client.get(reverse("record-list", args=["publicacoes"]) + "?ordem=antigas")
        self.assertEqual([p.titulo for p in antigas.context["page_obj"].object_list], ["Antiga", "Nova"])
