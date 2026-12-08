from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from crm.models import Conta
from juridico import datajud
from juridico.models import Atendimento, CompromissoPessoal, Movimentacao, Processo, ProcessoInstancia, Tarefa

User = get_user_model()


class AgendaPessoalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        cls.ana = User.objects.create_user("ana", "a@example.com", "Senha-Forte-123", first_name="Ana")
        cls.ana.user_permissions.add(*Permission.objects.filter(codename__in=["view_tarefa", "view_prazo"]))
        cls.hoje = timezone.localdate()
        cls.compromisso = CompromissoPessoal.objects.create(dono=cls.ana, titulo="Dentista da Ana", data=cls.hoje)

    def test_dono_ve_na_agenda_com_cor_propria(self):
        self.client.force_login(self.ana)
        resposta = self.client.get(reverse("agenda"), {"visao": "semana", "data": self.hoje.isoformat()})
        self.assertContains(resposta, "Dentista da Ana")
        self.assertContains(resposta, "agenda-evento agenda-pessoal")
        lista = self.client.get(reverse("agenda"), {"visao": "lista"})
        self.assertContains(lista, "Dentista da Ana")

    def test_ninguem_mais_ve_nem_o_administrador(self):
        self.client.force_login(self.admin)
        for visao in ("semana", "lista", "mes", "dia", "equipe"):
            resposta = self.client.get(reverse("agenda"), {"visao": visao, "data": self.hoje.isoformat()})
            self.assertNotContains(resposta, "Dentista da Ana", msg_prefix=visao)
        url = reverse("agenda-pessoal-editar", args=[self.compromisso.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("agenda-pessoal-excluir", args=[self.compromisso.pk])).status_code, 404)
        self.client.post(reverse("agenda-concluir", args=["pessoal", self.compromisso.pk]))
        self.compromisso.refresh_from_db()
        self.assertFalse(self.compromisso.concluido)
        relatorio = self.client.get(reverse("agenda-relatorio", args=["xlsx"]), {"visao": "semana", "data": self.hoje.isoformat()})
        self.assertNotIn(b"Dentista", relatorio.content)
        self.assertEqual(self.client.get(f"/admin/juridico/compromissopessoal/").status_code, 404)

    def test_criar_editar_concluir_e_excluir(self):
        self.client.force_login(self.ana)
        self.client.post(reverse("agenda-pessoal-novo"), {"titulo": "Academia", "data": self.hoje.isoformat(), "hora_inicio": "18:00"})
        academia = CompromissoPessoal.objects.get(titulo="Academia")
        self.assertEqual(academia.dono, self.ana)
        self.client.post(reverse("agenda-concluir", args=["pessoal", academia.pk]))
        academia.refresh_from_db()
        self.assertTrue(academia.concluido)
        self.client.post(reverse("agenda-pessoal-excluir", args=[academia.pk]))
        self.assertFalse(CompromissoPessoal.objects.filter(pk=academia.pk).exists())

    def test_copiar_numero_do_processo(self):
        cliente = Conta.objects.create(nome="Cliente")
        processo = Processo.objects.create(
            numero_cnj="0801234-56.2026.8.19.0001", titulo="X", cliente=cliente, tribunal="TJRJ", responsavel=self.admin
        )
        Tarefa.objects.create(titulo="Peticionar", responsavel=self.admin, vencimento=self.hoje, processo=processo)
        self.client.force_login(self.admin)
        for visao in ("semana", "lista", "equipe"):
            resposta = self.client.get(reverse("agenda"), {"visao": visao, "data": self.hoje.isoformat()})
            self.assertContains(resposta, 'data-copiar="0801234-56.2026.8.19.0001"', msg_prefix=visao)


class EquipeConcluidoTests(TestCase):
    def test_concluidas_no_mes_entram_em_concluido(self):
        admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        hoje = timezone.localdate()
        Tarefa.objects.create(
            titulo="Feita sem data", responsavel=admin, status=Tarefa.Status.CONCLUIDA, concluida_em=timezone.now()
        )
        Tarefa.objects.create(
            titulo="Feita com vencimento antigo", responsavel=admin, status=Tarefa.Status.CONCLUIDA,
            vencimento=hoje - timedelta(days=90), concluida_em=timezone.now(),
        )
        self.client.force_login(admin)
        resposta = self.client.get(reverse("agenda"), {"visao": "equipe"})
        situacoes = {i["titulo"]: i["situacao_rotulo"] for i in resposta.context["equipe"]["itens"]}
        self.assertEqual(situacoes, {"Feita sem data": "Concluído", "Feita com vencimento antigo": "Concluído"})
        self.assertContains(resposta, "Concluído")
        self.assertEqual(resposta.context["equipe"]["totais"]["concluido"], 2)


class KanbanFlagsTests(TestCase):
    def test_marcadores_de_status(self):
        admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        self.client.force_login(admin)
        resposta = self.client.get(reverse("kanban"))
        self.assertContains(resposta, "data-flag-todos")
        self.assertContains(resposta, "data-flag=")


class AtendimentoSegundoResponsavelTests(TestCase):
    def test_segundo_responsavel(self):
        admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        bia = User.objects.create_user("bia", "b@example.com", "Senha-Forte-123", first_name="Bia")
        cliente = Conta.objects.create(nome="Cliente")
        self.client.force_login(admin)
        base = {"cliente": cliente.pk, "assunto": "Consulta", "data": "2026-12-08T10:00", "canal": "presencial",
                "responsavel": admin.pk, "status": "aberto", "relato": ""}
        self.client.post(reverse("record-create", args=["atendimentos"]), {**base, "responsavel_2": bia.pk})
        self.assertEqual(Atendimento.objects.get().responsavel_2, bia)
        resposta = self.client.post(reverse("record-create", args=["atendimentos"]), {**base, "responsavel_2": admin.pk})
        self.assertContains(resposta, "Escolha outra pessoa")
        self.assertContains(self.client.get(reverse("record-list", args=["atendimentos"])), "Segundo responsável")


class Resposta:
    def __init__(self, dados):
        import json

        self._corpo = json.dumps(dados).encode()

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class RecursoDataJudTests(TestCase):
    def test_traz_o_recurso_separado_do_primeiro_grau(self):
        admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        cliente = Conta.objects.create(nome="Simone")
        processo = Processo.objects.create(
            numero_cnj="0801234-56.2026.8.19.0001", titulo="Simone x Banco", cliente=cliente, tribunal="TJRJ",
            responsavel=admin,
        )
        dados = {"hits": {"hits": [
            {"_source": {"grau": "G1", "classe": {"nome": "Procedimento Comum Cível"},
                         "orgaoJulgador": {"nome": "1ª Vara Cível"}, "dataHoraUltimaAtualizacao": "2026-06-01T10:00:00",
                         "movimentos": [{"nome": "Sentença", "dataHora": "2026-05-10T10:00:00"},
                                        {"nome": "Remessa", "dataHora": "2026-06-01T10:00:00"}]}},
            {"_source": {"grau": "G2", "classe": {"nome": "Apelação Cível"}, "orgaoJulgador": {"nome": "5ª Câmara de Direito Privado"},
                         "assuntos": [{"nome": "Indenização por Dano Moral"}], "dataAjuizamento": "2026-06-05T00:00:00",
                         "dataHoraUltimaAtualizacao": "2026-11-20T10:00:00",
                         "movimentos": [{"nome": "Remessa", "dataHora": "2026-06-01T10:00:00"},
                                        {"nome": "Conclusão ao relator", "dataHora": "2026-11-20T10:00:00"}]}},
        ]}}
        with mock.patch.object(datajud, "urlopen", lambda request, timeout: Resposta(dados)):
            resumo = datajud.sincronizar_processo(processo)
            de_novo = datajud.sincronizar_processo(processo)
        self.assertTrue(resumo["recurso"])
        self.assertEqual((resumo["novas"], de_novo["novas"]), (4, 0))
        recurso = ProcessoInstancia.objects.get(processo=processo, grau="G2")
        self.assertEqual((recurso.classe, recurso.orgao), ("Apelação Cível", "5ª Câmara de Direito Privado"))
        self.assertTrue(Movimentacao.objects.filter(descricao="Conclusão ao relator", instancia="2º grau (recurso) · TJRJ").exists())
        processo.refresh_from_db()
        self.assertEqual(processo.vara, "1ª Vara Cível")
        self.client.force_login(admin)
        pagina = self.client.get(reverse("processo-ai", args=[processo.pk]))
        self.assertContains(pagina, "Apelação Cível")
        self.assertContains(pagina, "Recurso")
