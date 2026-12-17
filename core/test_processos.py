from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.access_control import MANAGER_GROUP, setup_access_groups
from core.test_advogados import CNJ_EXISTENTE, CNJ_NOVO, Resposta, item
from crm.models import Conta
from juridico import djen, djen_automatico
from juridico.models import Advogado, Processo, ProcessoEncontrado

AUTOMATICO = {"DJEN_BUSCA_AUTOMATICA": True, "DJEN_BUSCA_EM_SEGUNDO_PLANO": False}


def resposta_djen(itens):
    return lambda request, timeout: Resposta({"count": len(itens), "items": itens})


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        cls.user = get_user_model().objects.create_user("proc-gerente", password="x")
        cls.user.groups.add(groups[MANAGER_GROUP])
        cls.cliente = Conta.objects.create(nome="Wagner dos Santos", documento="98798798700")
        cls.processo = Processo.objects.create(
            numero_cnj=CNJ_EXISTENTE, titulo="Ação indenizatória", cliente=cls.cliente,
            tribunal="TJRJ", responsavel=cls.user,
        )

    def setUp(self):
        self.client.force_login(self.user)

    def cadastrar_advogado(self, **extra):
        dados = {"nome": "Kátia Mileny", "oab_numero": "184436", "oab_uf": "RJ", "tipo": "principal", "ativo": "on"}
        dados.update(extra)
        return self.client.post(reverse("record-create", args=["advogados"]), dados, follow=True)


@override_settings(**AUTOMATICO)
class BuscaAutomaticaTests(Base):
    def test_cadastrar_oab_popula_processos_com_o_nome_do_advogado(self):
        itens = [item(CNJ_EXISTENTE), item(CNJ_NOVO, polo_ativo="Carlos Celino", polo_passivo="Caixa Econômica Federal")]
        with mock.patch.object(djen, "urlopen", resposta_djen(itens)), self.captureOnCommitCallbacks(execute=True):
            resposta = self.cadastrar_advogado()
        self.assertContains(resposta, "Buscando no DJEN os processos da OAB/RJ 184436")

        advogado = Advogado.objects.get(oab_numero="184436")
        self.assertIsNotNone(advogado.ultima_busca_em)
        self.assertIn(advogado, self.processo.advogados.all())
        self.assertEqual(ProcessoEncontrado.objects.get(numero_cnj=CNJ_NOVO).situacao, "novo")

        lista = self.client.get(reverse("record-list", args=["processos"]))
        self.assertEqual(lista.context["page_obj"].paginator.count, 2)
        self.assertContains(lista, CNJ_NOVO)
        self.assertContains(lista, "Caixa Econômica Federal")
        self.assertContains(lista, "Kátia Mileny")
        self.assertContains(lista, "Cadastrar")

    def test_editar_sem_mudar_a_oab_nao_busca_de_novo(self):
        advogado = Advogado.objects.create(nome="Kátia", oab_numero="184436", oab_uf="RJ")
        with mock.patch.object(djen_automatico, "agendar_busca") as agendar:
            self.client.post(
                reverse("record-edit", args=["advogados", advogado.pk]),
                {"nome": "Kátia M.", "oab_numero": "184436", "oab_uf": "RJ", "tipo": "principal", "ativo": "on"},
            )
            agendar.assert_not_called()
            self.client.post(
                reverse("record-edit", args=["advogados", advogado.pk]),
                {"nome": "Kátia M.", "oab_numero": "999", "oab_uf": "RJ", "tipo": "principal", "ativo": "on"},
            )
            agendar.assert_called_once()

    def test_trava_evita_duas_buscas_ao_mesmo_tempo(self):
        advogado = Advogado.objects.create(nome="Kátia", oab_numero="1", oab_uf="RJ")
        with mock.patch.object(djen_automatico, "_executar"):
            self.assertTrue(djen_automatico.agendar_busca(advogado))
            self.assertFalse(djen_automatico.agendar_busca(advogado))
        advogado.refresh_from_db()
        self.assertTrue(djen_automatico.em_andamento(advogado))
        # Travada há mais de 30 minutos (servidor reiniciou): libera.
        Advogado.objects.filter(pk=advogado.pk).update(busca_iniciada_em=timezone.now() - timedelta(hours=1))
        with mock.patch.object(djen_automatico, "_executar"):
            self.assertTrue(djen_automatico.agendar_busca(advogado))

    def test_abrir_processos_atualiza_quem_esta_sem_busca_ha_um_dia(self):
        recente = Advogado.objects.create(nome="Recente", oab_numero="1", oab_uf="RJ", ultima_busca_em=timezone.now())
        antigo = Advogado.objects.create(
            nome="Antigo", oab_numero="2", oab_uf="RJ", ultima_busca_em=timezone.now() - timedelta(days=2)
        )
        Advogado.objects.create(nome="Inativo", oab_numero="3", oab_uf="RJ", ativo=False)
        with mock.patch.object(djen_automatico, "_executar") as executar, self.captureOnCommitCallbacks(execute=True):
            self.client.get(reverse("record-list", args=["processos"]))
        self.assertEqual([c.args[:2] for c in executar.call_args_list], [(antigo.pk, djen_automatico.ATUALIZACAO_DIAS)])
        self.assertNotIn(recente.pk, [c.args[0] for c in executar.call_args_list])

    def test_erro_inesperado_fica_registrado_na_ficha(self):
        advogado = Advogado.objects.create(nome="Kátia", oab_numero="1", oab_uf="RJ")
        with mock.patch.object(djen, "sincronizar_advogado", side_effect=RuntimeError("x")):
            djen_automatico._executar(advogado.pk, 30, em_thread=False)
        advogado.refresh_from_db()
        self.assertIn("Erro na busca automática", advogado.ultima_busca_mensagem)


class AtualizacaoIncrementalTests(Base):
    def test_busca_curta_nao_apaga_o_que_ja_foi_encontrado(self):
        advogado = Advogado.objects.create(nome="Kátia", oab_numero="12345", oab_uf="RJ")
        primeira = [item(CNJ_NOVO, "2026-10-01", polo_ativo="Ana"), item(CNJ_NOVO, "2026-11-01", polo_ativo="Ana")]
        with mock.patch.object(djen, "urlopen", resposta_djen(primeira)):
            djen.sincronizar_advogado(advogado, dias=365, espera=lambda s: None)
        with mock.patch.object(djen, "urlopen", resposta_djen([item(CNJ_NOVO, "2026-11-20", polo_ativo="Bruno")])):
            djen.sincronizar_advogado(advogado, dias=30, espera=lambda s: None)
        encontrado = ProcessoEncontrado.objects.get(numero_cnj=CNJ_NOVO)
        self.assertEqual(encontrado.total_publicacoes, 2)
        self.assertEqual(str(encontrado.ultima_publicacao), "2026-11-20")
        self.assertEqual(encontrado.polo_ativo, "Ana, Bruno")


class PesquisaDeProcessosTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.katia = Advogado.objects.create(nome="Kátia Mileny", oab_numero="184436", oab_uf="RJ")
        cls.outro = Advogado.objects.create(nome="Dr. Parceiro", oab_numero="222", oab_uf="SP", tipo="parceiro")
        cls.processo.advogados.add(cls.katia)
        cls.novo = ProcessoEncontrado.objects.create(
            numero_cnj=CNJ_NOVO, tribunal="TRF2", orgao="6ª Turma", classe="Procedimento Comum",
            polo_ativo="Carlos Celino", polo_passivo="Caixa Econômica Federal",
        )
        cls.novo.advogados.add(cls.outro)
        cls.ignorado = ProcessoEncontrado.objects.create(
            numero_cnj="0000001-00.2026.8.26.0001", tribunal="TJSP", situacao="ignorado", polo_ativo="Fulano"
        )

    def numeros(self, query=""):
        resposta = self.client.get(reverse("record-list", args=["processos"]) + query)
        self.assertEqual(resposta.status_code, 200)
        return {linha["numero"] for linha in resposta.context["page_obj"].object_list}

    def test_abas(self):
        self.assertEqual(self.numeros(), {CNJ_EXISTENTE, CNJ_NOVO})
        self.assertEqual(self.numeros("?situacao=erp"), {CNJ_EXISTENTE})
        self.assertEqual(self.numeros("?situacao=djen"), {CNJ_NOVO})
        self.assertEqual(self.numeros("?situacao=ignorados"), {"0000001-00.2026.8.26.0001"})

    def test_pesquisa_por_parte_cliente_advogado_oab_e_numero(self):
        self.assertEqual(self.numeros("?q=caixa"), {CNJ_NOVO})
        self.assertEqual(self.numeros("?q=wagner"), {CNJ_EXISTENTE})
        self.assertEqual(self.numeros("?q=K%C3%A1tia"), {CNJ_EXISTENTE})
        self.assertEqual(self.numeros("?q=184436"), {CNJ_EXISTENTE})
        digitos = "".join(c for c in CNJ_NOVO if c.isdigit())
        self.assertEqual(self.numeros(f"?q={digitos}"), {CNJ_NOVO})

    def test_filtros_por_advogado_e_tribunal(self):
        self.assertEqual(self.numeros(f"?advogado={self.outro.pk}"), {CNJ_NOVO})
        self.assertEqual(self.numeros("?tribunal=TJRJ"), {CNJ_EXISTENTE})
        self.assertEqual(self.numeros("?status=ativo"), {CNJ_EXISTENTE})

    def test_ignorar_volta_para_a_lista(self):
        voltar = reverse("record-list", args=["processos"]) + "?situacao=djen"
        resposta = self.client.post(
            reverse("encontrado-situacao", args=[self.novo.pk]), {"acao": "ignorar", "next": voltar}
        )
        self.assertRedirects(resposta, voltar, fetch_redirect_response=False)
        self.novo.refresh_from_db()
        self.assertEqual(self.novo.situacao, "ignorado")

    def test_consulta_do_djen_abre_pela_tela_de_processos(self):
        pagina = self.client.get(reverse("encontrado-consulta", args=[self.novo.pk]))
        self.assertEqual(pagina.status_code, 200)
        self.assertEqual(pagina.context["active_module"], "processos")


class BuscaPelaTelaDeProcessosTests(Base):
    def test_buscar_um_advogado_na_hora_e_ver_os_processos_dele(self):
        katia = Advogado.objects.create(nome="Kátia Mileny", oab_numero="184436", oab_uf="RJ")
        itens = [item(CNJ_EXISTENTE), item(CNJ_NOVO, polo_passivo="Caixa Econômica Federal")]
        with mock.patch.object(djen, "urlopen", resposta_djen(itens)):
            resposta = self.client.post(
                reverse("processos-buscar-djen"), {"advogado": katia.pk, "dias": "365"}, follow=True
            )
        self.assertEqual(resposta.context["advogado_id"], str(katia.pk))
        self.assertEqual({l["numero"] for l in resposta.context["page_obj"]}, {CNJ_EXISTENTE, CNJ_NOVO})
        self.assertContains(resposta, "Caixa Econômica Federal")
        self.assertContains(resposta, "Kátia Mileny: 2 processo(s)")

    @override_settings(**AUTOMATICO)
    def test_buscar_todos_roda_em_segundo_plano(self):
        Advogado.objects.create(nome="A", oab_numero="1", oab_uf="RJ", ultima_busca_em=timezone.now())
        Advogado.objects.create(nome="B", oab_numero="2", oab_uf="RJ", ultima_busca_em=timezone.now())
        with mock.patch.object(djen_automatico, "_executar") as executar, self.captureOnCommitCallbacks(execute=True):
            resposta = self.client.post(reverse("processos-buscar-djen"), {"advogado": "", "dias": "90"}, follow=True)
        self.assertEqual(sorted(c.args[1] for c in executar.call_args_list), [90, 90])
        self.assertContains(resposta, "Busca no DJEN iniciada para 2 advogado(s)")

    def test_tela_de_advogados_nao_tem_mais_a_consulta(self):
        katia = Advogado.objects.create(nome="Kátia", oab_numero="184436", oab_uf="RJ")
        lista = self.client.get(reverse("record-list", args=["advogados"]))
        self.assertNotContains(lista, "Processos encontrados no DJEN")
        self.assertContains(lista, reverse("record-list", args=["processos"]) + f"?advogado={katia.pk}")
        ficha = self.client.get(reverse("advogado-detalhe", args=[katia.pk]))
        self.assertRedirects(ficha, reverse("record-list", args=["processos"]) + f"?advogado={katia.pk}",
                             fetch_redirect_response=False)


@override_settings(ROTINA_TOKEN="segredo-de-teste", **AUTOMATICO)
class RotinaPublicacoesTests(Base):
    url = "/rotinas/publicacoes/"

    def setUp(self):
        self.client.logout()  # a rotina roda sem usuário logado
        self.advogado = Advogado.objects.create(nome="Kátia Mileny", oab_numero="184436", oab_uf="RJ", ativo=True)

    def chamar(self, token="segredo-de-teste"):
        with mock.patch.object(djen, "urlopen", resposta_djen([item(CNJ_NOVO)])), self.captureOnCommitCallbacks(
            execute=True
        ):
            return self.client.post(self.url, HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_token_certo_puxa_publicacoes_de_todos_os_advogados(self):
        resposta = self.chamar()
        self.assertEqual(resposta.json(), {"agendados": 1})
        self.advogado.refresh_from_db()
        self.assertIsNotNone(self.advogado.ultima_busca_em)

    def test_nao_repete_quem_acabou_de_ser_atualizado(self):
        self.chamar()
        self.assertEqual(self.chamar().json(), {"agendados": 0})
        duas_horas = timezone.now() - timedelta(hours=2)
        Advogado.objects.update(busca_iniciada_em=duas_horas, ultima_busca_em=duas_horas)
        self.assertEqual(self.chamar().json(), {"agendados": 1})

    def test_token_errado_ou_get_recusados(self):
        self.assertEqual(self.chamar("outro").status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.advogado.refresh_from_db()
        self.assertIsNone(self.advogado.ultima_busca_em)

    @override_settings(ROTINA_TOKEN="")
    def test_sem_token_configurado_o_endereco_nao_existe(self):
        self.assertEqual(self.chamar("").status_code, 404)
