from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.access_control import MANAGER_GROUP, OPERATOR_GROUP, setup_access_groups
from core.forms import PrazoForm
from crm.models import Conta
from juridico.models import Prazo, Processo, Recurso

CNJ = "0008381-11.2025.8.26.0005"
CNJ_DIGITOS = "00083811120258260005"


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        groups = setup_access_groups()
        users = get_user_model().objects
        cls.user = users.create_user("recurso-gerente", password="x", first_name="Kátia")
        cls.user.groups.add(groups[MANAGER_GROUP])
        cls.operador = users.create_user("recurso-operador", password="x")
        cls.operador.groups.add(groups[OPERATOR_GROUP])
        cls.cliente = Conta.objects.create(nome="Antonio Sobral da Silva", documento="98765432100")
        cls.processo = Processo.objects.create(
            numero_cnj=CNJ, titulo="Cumprimento de sentença", cliente=cls.cliente, tribunal="TJSP",
            vara="2ª Vara Cível", responsavel=cls.user,
        )
        Processo.objects.create(
            numero_cnj="0001111-22.2026.8.19.0001", titulo="Outro", cliente=cls.cliente, tribunal="TJRJ",
            responsavel=cls.user,
        )

    def setUp(self):
        self.client.force_login(self.user)


class BuscaDeProcessoTests(Base):
    def buscar(self, q):
        return self.client.get(reverse("processos-buscar"), {"q": q}).json()

    def test_numero_colado_com_ou_sem_pontuacao_acha_o_processo(self):
        for q in (CNJ, CNJ_DIGITOS, f"  Processo nº {CNJ} "):
            dados = self.buscar(q)
            self.assertTrue(dados["exato"], q)
            self.assertEqual([r["id"] for r in dados["resultados"]], [self.processo.pk])
            self.assertEqual(dados["resultados"][0]["cliente"], "Antonio Sobral da Silva")

    def test_por_nome_do_cliente_ou_titulo(self):
        self.assertEqual(len(self.buscar("sobral")["resultados"]), 2)
        self.assertEqual([r["numero"] for r in self.buscar("cumprimento")["resultados"]], [CNJ])

    def test_numero_nao_cadastrado_oferece_cadastro(self):
        dados = self.buscar("5009876-11.2026.4.02.5101")
        self.assertEqual((dados["exato"], dados["resultados"]), (False, []))
        self.assertIn("numero_cnj=5009876-11.2026.4.02.5101", dados["cadastrar"])

    def test_formulario_de_prazo_aceita_o_numero_colado_sem_escolher_na_lista(self):
        dados = {"processo": "", "processo_busca": CNJ_DIGITOS, "titulo": "Réplica",
                 "data_vencimento": "2026-12-20", "responsavel": self.user.pk, "status": "aberto"}
        form = PrazoForm(data=dados)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["processo"], self.processo)

        form = PrazoForm(data={**dados, "processo_busca": "5009876-11.2026.4.02.5101"})
        self.assertFalse(form.is_valid())
        self.assertIn("não está cadastrado", str(form.errors["processo"]))

    def test_tela_de_novo_prazo_tem_a_busca(self):
        pagina = self.client.get(reverse("record-create", args=["prazos"]) + f"?processo={self.processo.pk}")
        self.assertContains(pagina, "data-proc-busca")
        self.assertContains(pagina, "Cole o número do processo")
        self.assertContains(pagina, f"{CNJ} · Cumprimento de sentença")  # já vem preenchido
        resposta = self.client.post(reverse("record-create", args=["prazos"]), {
            "processo": self.processo.pk, "processo_busca": CNJ, "titulo": "Contestação",
            "data_vencimento": "2026-12-20", "responsavel": self.user.pk, "status": "aberto",
        })
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(Prazo.objects.get(titulo="Contestação").processo, self.processo)


class RecursosTests(Base):
    def test_novo_recurso_pela_ficha_e_volta_para_ela(self):
        ficha = reverse("processo-ai", args=[self.processo.pk])
        pagina = self.client.get(ficha)
        self.assertContains(pagina, 'id="recursos"')
        self.assertContains(pagina, "Nenhum recurso cadastrado")

        resposta = self.client.post(
            reverse("record-create", args=["recursos"]) + f"?processo={self.processo.pk}&next={ficha}%23recursos",
            {
                "processo": self.processo.pk, "tipo": "apelacao", "polo": "escritorio", "status": "a_interpor",
                "prazo_final": (timezone.localdate() - timedelta(days=1)).isoformat(), "responsavel": self.user.pk,
                "decisao_recorrida": "Sentença de 10/11/2026", "relator": "Des. Fulano",
                "orgao_julgador": "5ª Câmara de Direito Privado", "observacoes": "Juntar guia de preparo.",
            },
        )
        self.assertRedirects(resposta, f"{ficha}#recursos", fetch_redirect_response=False)
        recurso = Recurso.objects.get()
        self.assertTrue(recurso.prazo_vencido)
        pagina = self.client.get(ficha)
        for texto in ("Apelação", "A interpor", "Des. Fulano", "5ª Câmara de Direito Privado", "Juntar guia de preparo", "vencido"):
            self.assertContains(pagina, texto)

    def test_troca_rapida_da_situacao(self):
        recurso = Recurso.objects.create(processo=self.processo, responsavel=self.user)
        url = reverse("recurso-situacao", args=[recurso.pk])
        self.client.post(url, {"status": "interposto"})
        recurso.refresh_from_db()
        self.assertEqual((recurso.status, recurso.data_interposicao), ("interposto", timezone.localdate()))
        self.assertFalse(recurso.prazo_vencido)
        self.client.post(url, {"status": "julgado", "resultado": "parcial"})
        recurso.refresh_from_db()
        self.assertEqual((recurso.status, recurso.resultado, recurso.em_aberto), ("julgado", "parcial", False))
        self.client.post(url, {"status": "invalido"})
        recurso.refresh_from_db()
        self.assertEqual(recurso.status, "julgado")

    def test_editar_e_excluir_voltam_para_a_ficha(self):
        recurso = Recurso.objects.create(processo=self.processo, responsavel=self.user, tipo="agravo_instrumento")
        ficha = reverse("processo-ai", args=[self.processo.pk])
        resposta = self.client.post(
            reverse("record-edit", args=["recursos", recurso.pk]) + f"?next={ficha}",
            {"processo": self.processo.pk, "tipo": "embargos_declaracao", "polo": "contraria", "status": "contrarrazoes",
             "responsavel": self.user.pk, "relator": "Des. Beltrana"},
        )
        self.assertRedirects(resposta, ficha, fetch_redirect_response=False)
        recurso.refresh_from_db()
        self.assertEqual((recurso.tipo, recurso.relator), ("embargos_declaracao", "Des. Beltrana"))
        self.client.post(reverse("record-delete", args=["recursos", recurso.pk]) + f"?next={ficha}")
        self.assertFalse(Recurso.objects.exists())

    def test_sem_permissao_nao_troca_situacao(self):
        recurso = Recurso.objects.create(processo=self.processo, responsavel=self.user)
        self.client.force_login(self.operador)
        if self.operador.has_perm("juridico.change_recurso"):
            self.skipTest("o perfil operador pode alterar recursos")
        self.assertEqual(self.client.post(reverse("recurso-situacao", args=[recurso.pk]), {"status": "julgado"}).status_code, 403)
