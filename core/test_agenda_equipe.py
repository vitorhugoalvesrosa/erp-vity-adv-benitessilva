from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from juridico.models import Prazo, Tarefa

User = get_user_model()


class AgendaEquipeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("chefe", "c@example.com", "Admin-Forte-2026!")
        cls.ana = User.objects.create_user("ana", "a@example.com", "Senha-Forte-123", first_name="Ana")
        cls.bia = User.objects.create_user("bia", "b@example.com", "Senha-Forte-123", first_name="Bia")
        hoje = timezone.localdate()
        cls.hoje = hoje
        Tarefa.objects.create(titulo="Atrasada da Ana", responsavel=cls.ana, vencimento=hoje - timedelta(days=40))
        Tarefa.objects.create(
            titulo="Fazendo da Ana", responsavel=cls.ana, vencimento=hoje, status=Tarefa.Status.EM_ANDAMENTO
        )
        Tarefa.objects.create(titulo="Feita da Bia", responsavel=cls.bia, vencimento=hoje, status=Tarefa.Status.CONCLUIDA)
        Tarefa.objects.create(titulo="Sem data da Bia", responsavel=cls.bia)
        Prazo.objects.create(titulo="Prazo da Bia", responsavel=cls.bia, data_vencimento=hoje)

    def test_admin_ve_tarefas_de_todos_com_a_situacao(self):
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse("agenda"), {"visao": "equipe"})
        self.assertEqual(resposta.status_code, 200)
        equipe = resposta.context["equipe"]
        situacoes = {i["titulo"]: i["situacao"] for i in equipe["itens"]}
        self.assertEqual(situacoes, {
            "Atrasada da Ana": "atrasado", "Fazendo da Ana": "fazendo", "Feita da Bia": "concluido",
            "Sem data da Bia": "a_fazer", "Prazo da Bia": "a_fazer",
        })
        resumo = {l["pessoa"].username: l for l in equipe["pessoas"]}
        self.assertEqual((resumo["ana"]["atrasado"], resumo["ana"]["fazendo"]), (1, 1))
        self.assertEqual((resumo["bia"]["concluido"], resumo["bia"]["a_fazer"], resumo["bia"]["total"]), (1, 2, 3))
        self.assertContains(resposta, "Atrasado")
        self.assertContains(resposta, "Fazendo")

    def test_filtros_por_responsavel_e_situacao_e_relatorio(self):
        self.client.force_login(self.admin)
        url = reverse("agenda")
        itens = self.client.get(url, {"visao": "equipe", "responsavel": self.ana.pk}).context["equipe"]["itens"]
        self.assertEqual({i["responsavel"] for i in itens}, {self.ana})
        itens = self.client.get(url, {"visao": "equipe", "situacao": "concluido"}).context["equipe"]["itens"]
        self.assertEqual([i["titulo"] for i in itens], ["Feita da Bia"])
        resposta = self.client.get(url, {"visao": "equipe", "exportar": "xlsx"})
        self.assertIn("attachment;", resposta["Content-Disposition"])

    def test_quem_nao_e_gestor_nao_ve_a_visao_da_equipe(self):
        self.ana.user_permissions.add(*Permission.objects.filter(codename__in=["view_tarefa", "view_prazo"]))
        self.client.force_login(self.ana)
        resposta = self.client.get(reverse("agenda"), {"visao": "equipe"})
        self.assertEqual(resposta.status_code, 200)
        self.assertNotIn("equipe", resposta.context)
        self.assertNotContains(resposta, 'value="equipe"')

    def test_quadro_abre_com_todas_para_o_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("kanban")).context["escopo"], "todas")
        self.ana.user_permissions.add(Permission.objects.get(codename="view_tarefa"))
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse("kanban")).context["escopo"], "minhas")
