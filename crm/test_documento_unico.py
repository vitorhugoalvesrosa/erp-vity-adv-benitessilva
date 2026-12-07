from django.test import TestCase

from core.forms import ContaForm
from crm.models import Conta, contas_com_documento
from crm.serializers import ContaSerializer

DADOS = {
    "tipo_pessoa": "pf", "nome": "Ana Souza", "documento": "529.982.247-25", "email": "ana@exemplo.com",
    "telefone": "21999990000", "status": "cliente", "nacionalidade": "brasileira", "estado_civil": "solteira",
    "profissao": "advogada", "cep": "20040-020", "endereco": "Praça Pio X, 15", "bairro": "Centro",
    "cidade": "Rio de Janeiro", "uf": "RJ",
}


class DocumentoUnicoTests(TestCase):
    def setUp(self):
        self.existente = Conta.objects.create(nome="Ana antiga", documento="52998224725", tipo_pessoa="pf")

    def test_busca_ignora_pontuacao(self):
        self.assertEqual(list(contas_com_documento("52998224725")), [self.existente])
        Conta.objects.filter(pk=self.existente.pk).update(documento="529.982.247-25")
        self.assertEqual(list(contas_com_documento("52998224725")), [self.existente])

    def test_formulario_recusa_mesmo_cpf_com_pontuacao(self):
        form = ContaForm(data=DADOS)
        self.assertFalse(form.is_valid())
        self.assertIn("já está cadastrado", str(form.errors["documento"]))

    def test_editar_o_proprio_cliente_continua_valido(self):
        form = ContaForm(data=DADOS, instance=self.existente)
        self.assertTrue(form.is_valid(), form.errors)

    def test_api_recusa_duplicado(self):
        serializer = ContaSerializer(data={"nome": "Outra", "documento": "529.982.247-25"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("documento", serializer.errors)

    def test_lead_do_whatsapp_nao_conflita(self):
        Conta.objects.create(nome="Lead", documento="WAPP:552199999000")
        form = ContaForm(data={**DADOS, "documento": "111.444.777-35"})
        self.assertTrue(form.is_valid(), form.errors)


class EmailOpcionalTests(TestCase):
    def test_cliente_sem_email(self):
        from core.forms import ContaForm

        dados = {
            "tipo_pessoa": "pf", "nome": "Sem E-mail", "documento": "52998224725", "email": "",
            "telefone": "21999990000", "status": "cliente", "nacionalidade": "brasileira", "estado_civil": "solteira",
            "profissao": "advogada", "cep": "20040020", "endereco": "Praça Pio X, 15", "bairro": "Centro",
            "cidade": "Rio de Janeiro", "uf": "RJ",
        }
        form = ContaForm(data=dados)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.fields["email"].required)
        self.assertEqual(form.save().email, "")
