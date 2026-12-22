from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.db import models
from django.utils import timezone

from crm.models import Conta, Proposta
from financeiro.models import (
    TaxaCartao,
    ComissaoParceiro,
    CategoriaFinanceira,
    Contrato,
    ContaPagar,
    ContaReceber,
    Lancamento,
    PedidoVenda,
)
from juridico.models import (
    ColunaKanban,
    FeriadoCadastrado,
    UFS,
    Advogado,
    ModeloDocumento,
    Atendimento,
    Audiencia,
    Despesa,
    Honorario,
    Movimentacao,
    PecaJuridica,
    Prazo,
    Processo,
    Publicacao,
    Recurso,
    Tarefa,
    Timesheet,
)
from produtos.models import Produto

from .cep import atributos_campo_cep, formatar_cep
from .models import ArtigoAjuda


class ERPAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "username"}
        )
        self.fields["password"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "current-password"}
        )


class ERPPasswordResetForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "email"}
        )


class ProcessoBuscaWidget(forms.Widget):
    """Campo "Processo" em que se cola o número (com ou sem pontuação) ou se digita cliente/título.

    Envia o id escolhido no campo oculto; se a pessoa só colar o número e salvar, o texto vai em
    "<nome>_busca" e o formulário encontra o processo por ele.
    """

    def render(self, name, value, attrs=None, renderer=None):
        from django.urls import reverse
        from django.utils.html import format_html

        attrs = attrs or {}
        processo = None
        if value not in (None, ""):
            processo = Processo.objects.select_related("cliente").filter(pk=value).first()
        texto = f"{processo.numero_cnj} · {processo.titulo}" if processo else ""
        info = ""
        if processo:
            info = " · ".join(x for x in (processo.cliente.nome if processo.cliente_id else "", processo.tribunal) if x)
        return format_html(
            '<div class="proc-busca" data-proc-busca data-url="{url}">'
            '<input type="hidden" name="{name}" value="{valor}" data-proc-id>'
            '<div class="proc-busca-campo">'
            '<input type="search" id="{id}" name="{name}_busca" class="form-control" value="{texto}" autocomplete="off" '
            'spellcheck="false" placeholder="Cole o número do processo ou digite o cliente, a parte ou o título" '
            'data-proc-texto aria-autocomplete="list">'
            '<div class="proc-busca-lista" role="listbox" data-proc-lista hidden></div>'
            '</div>'
            '<p class="proc-busca-info{classe}" data-proc-info>{info}</p>'
            "</div>",
            url=reverse("processos-buscar"),
            name=name,
            valor=processo.pk if processo else "",
            id=attrs.get("id", f"id_{name}"),
            texto=texto,
            classe=" is-ok" if processo else "",
            info=f"✓ {info}" if processo else "",
        )

    def value_from_datadict(self, data, files, name):
        return data.get(name) or ""


class ProcessoBuscaMixin:
    """Troca o select enorme de processos pela busca por número colado (prazo, tarefa, recurso)."""

    def _usar_busca_de_processo(self):
        if "processo" in self.fields:
            self.fields["processo"].widget = ProcessoBuscaWidget()
            self.fields["processo"].help_text = (
                "Cole o número do processo (com ou sem pontos e traços) ou digite o nome do cliente."
            )

    def clean_processo(self):
        processo = self.cleaned_data.get("processo")
        texto = (self.data.get(self.add_prefix("processo_busca")) or "").strip()
        if processo or not texto:
            return processo
        from .processos_views import procurar_processos

        encontrados, numero = procurar_processos(texto)
        if numero and encontrados:
            return encontrados[0]
        if numero:
            raise forms.ValidationError(f"O processo {numero} não está cadastrado. Cadastre-o primeiro em Processos.")
        if len(encontrados) == 1:
            return encontrados[0]
        raise forms.ValidationError("Escolha o processo na lista de sugestões.")


class ERPModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxSelectMultiple):
                field.widget.attrs["class"] = "form-checkbox-list"
            elif isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = "form-checkbox"
            elif isinstance(field, forms.DateTimeField):
                field.widget = forms.DateTimeInput(
                    attrs={"type": "datetime-local", "class": "form-control"},
                    format="%Y-%m-%dT%H:%M",
                )
                field.input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"]
            elif isinstance(field, forms.DateField):
                field.widget.input_type = "date"
                # O campo de data do navegador só aceita AAAA-MM-DD; em dd/mm/aaaa ele aparece vazio.
                field.widget.format = "%Y-%m-%d"
                field.widget.attrs["class"] = "form-control"
                if "%Y-%m-%d" not in field.input_formats:
                    field.input_formats = ["%Y-%m-%d", *field.input_formats]
            elif isinstance(field, forms.DecimalField):
                field.widget.attrs.update({"class": "form-control", "step": "0.01"})
            elif isinstance(field, forms.IntegerField):
                field.widget.attrs.update({"class": "form-control", "step": "1"})
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = "form-select"
            else:
                field.widget.attrs["class"] = "form-control"


CAMPOS_PF = ("nacionalidade", "estado_civil", "profissao", "rg")
CAMPOS_PJ = (
    "representante_nome",
    "representante_cpf",
    "representante_rg",
    "representante_nacionalidade",
    "representante_estado_civil",
)


class ContaForm(ERPModelForm):
    class Meta:
        model = Conta
        fields = (
            "tipo_pessoa",
            "nome",
            "documento",
            "email",
            "telefone",
            "aceita_avisos_whatsapp",
            "status",
            *CAMPOS_PF,
            *CAMPOS_PJ,
            "cep",
            "endereco",
            "bairro",
            "cidade",
            "uf",
        )
        labels = {"nome": "Nome / razão social", "documento": "CPF / CNPJ", "tipo_pessoa": "Tipo de pessoa"}
        widgets = {"uf": forms.Select(choices=[("", "—"), *UFS])}

    # Tudo é obrigatório no cadastro do cliente, menos o e-mail e o RG (do cliente e do representante).
    OBRIGATORIOS = ("nome", "documento", "telefone", "status", "cep", "endereco", "bairro", "cidade", "uf")
    OBRIGATORIOS_PF = ("nacionalidade", "estado_civil", "profissao")
    OBRIGATORIOS_PJ = (
        "representante_nome", "representante_cpf", "representante_nacionalidade", "representante_estado_civil"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo_pessoa"].required = True
        self.fields["tipo_pessoa"].choices = [
            ("", "Selecione"),
            *[c for c in Conta.TipoPessoa.choices if c[0] != Conta.TipoPessoa.NAO_INFORMADO],
        ]
        if self.instance.pk and self.instance.tipo_pessoa == Conta.TipoPessoa.NAO_INFORMADO:
            self.initial["tipo_pessoa"] = ""
        for nome in self.OBRIGATORIOS:
            self.fields[nome].required = True
        # Obrigatórios só para o tipo escolhido (a tela mostra um grupo ou o outro).
        for nome in (*self.OBRIGATORIOS_PF, *self.OBRIGATORIOS_PJ):
            self.fields[nome].obrigatorio_condicional = True
        self.fields["documento"].help_text = "Só os números ou com pontuação."
        for nome in ("estado_civil", "representante_estado_civil"):
            self.fields[nome].widget.attrs["list"] = "opcoes-estado-civil"
        for nome in ("nacionalidade", "representante_nacionalidade"):
            self.fields[nome].widget.attrs["list"] = "opcoes-nacionalidade"
        self.fields["cep"].widget.attrs.update(
            atributos_campo_cep(
                {"logradouro": "id_endereco", "bairro": "id_bairro", "cidade": "id_cidade", "uf": "id_uf"},
                foco="id_endereco",
            )
        )
        # O endereço do cliente guarda rua, número e complemento juntos: deixa a vírgula para o número.
        self.fields["endereco"].widget.attrs["data-cep-sufixo"] = ", "
        for nome in CAMPOS_PF:
            self.fields[nome].widget.attrs["data-pessoa"] = "pf"
        for nome in CAMPOS_PJ:
            self.fields[nome].widget.attrs["data-pessoa"] = "pj"

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get("tipo_pessoa")
        obrigatorios = {Conta.TipoPessoa.PF: self.OBRIGATORIOS_PF, Conta.TipoPessoa.PJ: self.OBRIGATORIOS_PJ}
        for nome in obrigatorios.get(tipo, ()):
            if not (cleaned.get(nome) or "").strip():
                self.add_error(nome, "Este campo é obrigatório.")
        cep = "".join(ch for ch in cleaned.get("cep") or "" if ch.isdigit())
        if cleaned.get("cep") and len(cep) != 8:
            self.add_error("cep", "O CEP precisa ter 8 dígitos.")
        elif cep:
            cleaned["cep"] = f"{cep[:5]}-{cep[5:]}"
        telefone = "".join(ch for ch in cleaned.get("telefone") or "" if ch.isdigit())
        if cleaned.get("telefone") and len(telefone) < 10:
            self.add_error("telefone", "Informe o telefone com DDD.")
        digitos = "".join(ch for ch in cleaned.get("documento") or "" if ch.isdigit())
        if tipo == Conta.TipoPessoa.PF and digitos and len(digitos) != 11:
            self.add_error("documento", "CPF precisa ter 11 dígitos.")
        if tipo == Conta.TipoPessoa.PJ and digitos and len(digitos) != 14:
            self.add_error("documento", "CNPJ precisa ter 14 dígitos.")
        if len(digitos) in (11, 14) and "documento" not in self.errors:
            # O mesmo CPF/CNPJ não pode ser cadastrado de novo só por mudar a pontuação.
            from crm.models import contas_com_documento

            outro = contas_com_documento(digitos).exclude(pk=self.instance.pk).first()
            if outro:
                self.add_error("documento", f"Este CPF/CNPJ já está cadastrado para “{outro.nome}”.")
        cpf_rep = "".join(ch for ch in cleaned.get("representante_cpf") or "" if ch.isdigit())
        if cpf_rep and len(cpf_rep) != 11:
            self.add_error("representante_cpf", "CPF precisa ter 11 dígitos.")
        if cleaned.get("uf"):
            cleaned["uf"] = cleaned["uf"].upper()
        if cleaned.get("cep"):
            cleaned["cep"] = formatar_cep(cleaned["cep"])
        return cleaned

    def save(self, commit=True):
        # Guarda quando o cliente autorizou (ou deixou de autorizar) os avisos pelo WhatsApp.
        if "aceita_avisos_whatsapp" in self.changed_data:
            self.instance.aceita_avisos_whatsapp_em = timezone.now()
        return super().save(commit=commit)


class PropostaForm(ERPModelForm):
    class Meta:
        model = Proposta
        fields = ("conta", "valor_total", "condicao_pagamento", "status", "data_validade")


class ProdutoForm(ERPModelForm):
    class Meta:
        model = Produto
        fields = (
            "nome",
            "descricao",
            "sku",
            "preco",
            "eh_servico",
            "categoria_estetica",
            "duracao_minutos",
            "quantidade_estoque",
            "ativo",
        )


class PedidoVendaForm(ERPModelForm):
    class Meta:
        model = PedidoVenda
        fields = ("proposta", "valor_final", "data_faturamento")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = Proposta.objects.filter(status=Proposta.Status.GANHA)
        if self.instance.pk:
            queryset = Proposta.objects.filter(
                models.Q(status=Proposta.Status.GANHA)
                | models.Q(pk=self.instance.proposta_id)
            )
        self.fields["proposta"].queryset = queryset.order_by("-data_validade")


class ContratoForm(ERPModelForm):
    class Meta:
        model = Contrato
        fields = (
            "pedido_venda",
            "contract_date",
            "start_date",
            "end_date",
            "service_location",
            "service_description",
            "payment_terms",
            "client_representative",
            "termination_notice_days",
            "additional_clauses",
            "status",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = PedidoVenda.objects.filter(
            proposta__status=Proposta.Status.GANHA,
            contrato__isnull=True,
        )
        if self.instance.pk:
            queryset = PedidoVenda.objects.filter(
                models.Q(
                    proposta__status=Proposta.Status.GANHA,
                    contrato__isnull=True,
                )
                | models.Q(pk=self.instance.pedido_venda_id)
            )
        self.fields["pedido_venda"].queryset = queryset.select_related(
            "proposta__conta"
        )
        self.fields["service_description"].widget.attrs["rows"] = 5
        self.fields["payment_terms"].widget.attrs["rows"] = 4
        self.fields["additional_clauses"].widget.attrs["rows"] = 4


class ContaReceberForm(ERPModelForm):
    class Meta:
        model = ContaReceber
        fields = (
            "conta",
            "pedido_venda",
            "valor_parcela",
            "data_vencimento",
            "status_pagamento",
        )


def somar_meses(data, meses):
    """Mesmo dia nos meses seguintes; no fim do mês, usa o último dia (31/01 → 28/02)."""
    import calendar

    total = data.month - 1 + meses
    ano, mes = data.year + total // 12, total % 12 + 1
    return data.replace(year=ano, month=mes, day=min(data.day, calendar.monthrange(ano, mes)[1]))


class ContaPagarForm(ERPModelForm):
    repetir = forms.IntegerField(
        label="Repetir mensalmente",
        min_value=1,
        max_value=36,
        initial=1,
        required=False,
        help_text="Quantidade de meses (ex.: 12 para o aluguel do ano). 1 cria só esta conta.",
    )

    class Meta:
        model = ContaPagar
        fields = (
            "descricao",
            "favorecido",
            "categoria",
            "valor",
            "data_vencimento",
            "forma_pagamento",
            "codigo_barras",
            "cliente",
            "processo",
            "status",
            "data_pagamento",
            "valor_pago",
            "observacoes",
        )
        widgets = {"observacoes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.created_extra = []
        self.fields["repetir"].widget.attrs.update({"class": "form-control", "step": "1"})
        self.fields["cliente"].empty_label = "Nenhum"
        self.fields["processo"].empty_label = "Nenhum"
        self.fields["processo"].queryset = self.fields["processo"].queryset.select_related("cliente")
        if self.instance.pk:
            del self.fields["repetir"]
        else:
            # No cadastro a conta nasce em aberto; o pagamento é registrado depois.
            for name in ("status", "data_pagamento", "valor_pago"):
                del self.fields[name]

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        if status == ContaPagar.Status.PAGO and not cleaned.get("data_pagamento"):
            cleaned["data_pagamento"] = timezone.localdate()
        if status and status != ContaPagar.Status.PAGO:
            cleaned["data_pagamento"] = None
            cleaned["valor_pago"] = None
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=commit)
        repetir = self.cleaned_data.get("repetir") or 1
        if commit and not self.created_extra and repetir > 1:
            base = instance.data_vencimento
            for meses in range(1, repetir):
                copia = ContaPagar.objects.get(pk=instance.pk)
                copia.pk = None
                copia.data_vencimento = somar_meses(base, meses)
                copia.save()
                self.created_extra.append(copia)
        return instance


class RegistrarPagamentoForm(forms.ModelForm):
    class Meta:
        model = ContaPagar
        fields = ("data_pagamento", "valor_pago", "forma_pagamento")
        widgets = {
            "data_pagamento": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "valor_pago": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "forma_pagamento": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["data_pagamento"].required = True
        if not self.initial.get("data_pagamento"):
            self.initial["data_pagamento"] = timezone.localdate()
        if self.instance.valor_pago is None:
            self.initial["valor_pago"] = self.instance.valor

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.status = ContaPagar.Status.PAGO
        if instance.valor_pago is None:
            instance.valor_pago = instance.valor
        if commit:
            instance.save()
        return instance


class ProcessoForm(ERPModelForm):
    class Meta:
        model = Processo
        fields = (
            "numero_cnj",
            "titulo",
            "cliente",
            "parte_contraria",
            "tribunal",
            "vara",
            "area",
            "status",
            "responsavel",
            "valor_causa",
            "advogados",
            "observacoes",
        )
        widgets = {"advogados": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        ativos = models.Q(ativo=True)
        if self.instance.pk:
            ativos |= models.Q(pk__in=self.instance.advogados.values("pk"))
        self.fields["advogados"].queryset = Advogado.objects.filter(ativos)


class AdvogadoForm(ERPModelForm):
    oab_numero = forms.CharField(
        label="Número da OAB", max_length=20, help_text="Só os números, sem a UF. Ex.: 123456."
    )

    class Meta:
        model = Advogado
        fields = (
            "nome", "oab_numero", "oab_uf", "tipo", "email", "telefone", "usuario", "ativo",
            "cpf_cnpj", "banco", "agencia", "conta_bancaria", "tipo_conta", "titular_conta", "chave_pix",
            "observacoes",
        )
        widgets = {"observacoes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["usuario"].empty_label = "Nenhum"
        self.fields["oab_numero"].widget.attrs.update({"inputmode": "numeric", "autocomplete": "off"})

    def clean_oab_numero(self):
        numero = "".join(ch for ch in self.cleaned_data.get("oab_numero", "") if ch.isdigit()).lstrip("0")
        if not numero:
            raise forms.ValidationError("Informe o número da OAB.")
        if len(numero) > 10:
            raise forms.ValidationError("Número da OAB longo demais.")
        return numero


class MovimentacaoForm(ERPModelForm):
    class Meta:
        model = Movimentacao
        fields = ("processo", "data", "descricao", "origem")


class PrazoForm(ProcessoBuscaMixin, ERPModelForm):
    class Meta:
        model = Prazo
        fields = ("processo", "titulo", "data_vencimento", "responsavel", "status", "observacoes")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._usar_busca_de_processo()
        self.fields["titulo"].widget.attrs["placeholder"] = "Ex.: Contestação, réplica, recurso de apelação"


class RecursoForm(ProcessoBuscaMixin, ERPModelForm):
    class Meta:
        model = Recurso
        fields = (
            "processo",
            "tipo",
            "polo",
            "status",
            "prazo_final",
            "responsavel",
            "decisao_recorrida",
            "numero",
            "tribunal",
            "orgao_julgador",
            "relator",
            "data_interposicao",
            "data_julgamento",
            "resultado",
            "observacoes",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._usar_busca_de_processo()


class TarefaForm(ProcessoBuscaMixin, ERPModelForm):
    class Meta:
        model = Tarefa
        fields = (
            "processo",
            "titulo",
            "descricao",
            "responsavel",
            "prioridade",
            "status",
            "vencimento",
            "recorrencia",
            "recorrencia_fim",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._usar_busca_de_processo()

    def clean(self):
        cleaned = super().clean()
        recorrencia = cleaned.get("recorrencia")
        fim = cleaned.get("recorrencia_fim")
        vencimento = cleaned.get("vencimento")
        if recorrencia and recorrencia != Tarefa.Recorrencia.NAO_REPETE:
            if not vencimento:
                self.add_error("vencimento", "Informe o vencimento para a tarefa se repetir.")
            elif fim and fim < vencimento:
                self.add_error("recorrencia_fim", "A data final não pode ser antes do vencimento.")
        return cleaned


class PublicacaoForm(ERPModelForm):
    class Meta:
        model = Publicacao
        fields = (
            "processo",
            "titulo",
            "tipo_comunicacao",
            "tribunal",
            "orgao",
            "monitoramento",
            "disponibilizada_em",
            "publicada_em",
            "link",
            "urgente",
            "conteudo",
        )
        help_texts = {
            "disponibilizada_em": "Dia em que o ato saiu no diário eletrônico.",
            "publicada_em": "Em branco: o 1º dia útil após a disponibilização (CPC art. 224, § 2º; Lei 11.419/2006).",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["publicada_em"].required = False

    def clean(self):
        dados = super().clean()
        if not dados.get("publicada_em"):
            disponibilizada = dados.get("disponibilizada_em")
            if not disponibilizada:
                self.add_error("publicada_em", "Informe a data da publicação ou a da disponibilização no diário.")
                return dados
            from juridico.feriados import Calendario, local_do_processo

            processo = dados.get("processo")
            local = local_do_processo(
                numero_cnj=processo.numero_cnj if processo else "",
                tribunal=(processo.tribunal if processo else "") or dados.get("tribunal", ""),
                orgao=dados.get("orgao", ""),
            )
            dados["publicada_em"] = Calendario(local, suspensao=False).somar(disponibilizada, 1)[0]
            self.instance.publicada_em = dados["publicada_em"]
        return dados


class AudienciaForm(ERPModelForm):
    class Meta:
        model = Audiencia
        fields = (
            "tipo",
            "modalidade",
            "titulo",
            "data_hora",
            "processo",
            "cliente",
            "local",
            "responsavel",
            "status",
            "observacoes",
        )
        widgets = {
            "tipo": forms.RadioSelect,
            "modalidade": forms.RadioSelect,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nome in ("tipo", "modalidade"):
            self.fields[nome].widget.attrs["class"] = "choice-pill-input"

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get("tipo")
        local = (cleaned.get("local") or "").strip()
        if tipo == Audiencia.Tipo.AUDIENCIA and not cleaned.get("processo"):
            self.add_error("processo", "Informe o processo da audiência.")
        if tipo == Audiencia.Tipo.ATENDIMENTO and not cleaned.get("processo") and not cleaned.get("cliente"):
            self.add_error("cliente", "Informe o cliente ou o processo do atendimento.")
        if (
            cleaned.get("modalidade") == Audiencia.Modalidade.VIDEOCONFERENCIA
            and local
            and " " not in local
            and "." in local
            and not local.startswith(("http://", "https://"))
        ):
            cleaned["local"] = f"https://{local}"
        if cleaned.get("processo") and not cleaned.get("cliente"):
            cleaned["cliente"] = cleaned["processo"].cliente
        return cleaned


class AtendimentoForm(ERPModelForm):
    class Meta:
        model = Atendimento
        fields = ("cliente", "assunto", "data", "canal", "responsavel", "responsavel_2", "processo", "status", "relato")

    def clean(self):
        dados = super().clean()
        if dados.get("responsavel_2") and dados.get("responsavel_2") == dados.get("responsavel"):
            self.add_error("responsavel_2", "Escolha outra pessoa ou deixe em branco.")
        return dados


class FeriadoCadastradoForm(ERPModelForm):
    class Meta:
        model = FeriadoCadastrado
        fields = (
            "nome", "tipo", "tribunal", "uf", "municipio", "orgao", "repeticao", "data", "data_fim",
            "dias_apos_pascoa", "fundamento", "ativo",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].required = False

    def clean_tipo(self):
        return self.cleaned_data.get("tipo") or FeriadoCadastrado.Tipo.SUSPENSAO


class TimesheetForm(ERPModelForm):
    class Meta:
        model = Timesheet
        fields = ("processo", "usuario", "data", "minutos", "descricao", "valor_hora", "faturado")


class HonorarioForm(ERPModelForm):
    class Meta:
        model = Honorario
        fields = ("processo", "descricao", "tipo", "valor", "percentual_exito", "vencimento", "status")


class DespesaForm(ERPModelForm):
    class Meta:
        model = Despesa
        fields = ("processo", "descricao", "valor", "data", "status")


class PecaJuridicaForm(ERPModelForm):
    class Meta:
        model = PecaJuridica
        fields = ("tipo", "titulo", "processo", "instrucoes")
        widgets = {
            "instrucoes": forms.Textarea(
                attrs={
                    "rows": 10,
                    "placeholder": (
                        "Descreva os fatos, o que o cliente quer, provas disponíveis, valores, "
                        "datas e qualquer tese que deva ser usada."
                    ),
                }
            )
        }


class PecaConteudoForm(ERPModelForm):
    class Meta:
        model = PecaJuridica
        fields = ("titulo", "conteudo")
        widgets = {"conteudo": forms.Textarea(attrs={"rows": 30, "class": "form-control peca-editor"})}


class EmailNoticeForm(forms.Form):
    recipients = forms.ModelMultipleChoiceField(
        queryset=get_user_model().objects.none(),
        label="Destinatários",
        help_text="Somente usuários ativos com endereço de e-mail cadastrado.",
    )
    subject = forms.CharField(label="Assunto", max_length=200)
    message = forms.CharField(
        label="Mensagem",
        widget=forms.Textarea(attrs={"rows": 8}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipients"].queryset = get_user_model().objects.filter(
            is_active=True,
            email__gt="",
        ).order_by("username")
        self.fields["recipients"].widget.attrs["class"] = "form-select form-select-multiple"
        self.fields["subject"].widget.attrs["class"] = "form-control"
        self.fields["message"].widget.attrs["class"] = "form-control"

    def clean_subject(self):
        subject = self.cleaned_data["subject"]
        if "\r" in subject or "\n" in subject:
            raise forms.ValidationError("O assunto deve estar em uma única linha.")
        return subject


class ArtigoAjudaForm(ERPModelForm):
    class Meta:
        model = ArtigoAjuda
        fields = ("titulo", "texto", "palavras", "ativo")
        widgets = {"texto": forms.Textarea(attrs={"rows": 8})}


class TaxaCartaoForm(ERPModelForm):
    class Meta:
        model = TaxaCartao
        fields = ("parcelas", "percentual")
        help_texts = {"percentual": "Percentual descontado pela maquininha/banco. Ex.: 3,99 para 3,99%."}


class CobrancaForm(forms.Form):
    conta = forms.TypedChoiceField(label="Banco / conta", coerce=int)
    forma = forms.ChoiceField(label="Forma de pagamento", widget=forms.RadioSelect)
    parcelas = forms.TypedChoiceField(label="Parcelas no cartão", coerce=int, initial=1)
    repassar_taxa = forms.BooleanField(
        label="Repassar a taxa do cartão ao cliente", required=False,
        help_text="O cliente paga a mais para o escritório receber o valor cheio da parcela.",
    )

    def __init__(self, *args, contas=(), inicial=None, **kwargs):
        from financeiro.models import Cobranca

        super().__init__(*args, **kwargs)
        self.fields["conta"].choices = [(c.pk, f"{c}{' (testes)' if c.ambiente == 'sandbox' else ''}") for c in contas]
        self.fields["conta"].widget.attrs["class"] = "form-select"
        if inicial:
            self.fields["conta"].initial = inicial.pk
        self.fields["forma"].choices = Cobranca.Forma.choices
        self.fields["forma"].initial = Cobranca.Forma.LIVRE
        parcelas = list(TaxaCartao.objects.values_list("parcelas", flat=True)) or [1]
        self.fields["parcelas"].choices = [(n, f"{n}x") for n in parcelas]
        self.fields["parcelas"].widget.attrs["class"] = "form-select"


class ColunaKanbanForm(ERPModelForm):
    class Meta:
        model = ColunaKanban
        fields = ("nome", "status", "cor", "ordem", "ativa")
        widgets = {"cor": forms.TextInput(attrs={"type": "color"})}
        help_texts = {"ordem": "Colunas com número menor aparecem primeiro (à esquerda)."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = [
            (valor, rotulo) for valor, rotulo in self.fields["status"].choices if valor != "cancelada"
        ]


class ComissaoParceiroForm(ERPModelForm):
    class Meta:
        model = ComissaoParceiro
        fields = ("pedido_venda", "parceiro", "percentual", "base", "dias_para_pagar", "ativa", "observacoes")
        help_texts = {
            "pedido_venda": "A venda/contrato sobre a qual o parceiro recebe.",
            "base": "Entrada = a primeira parcela (vencimento mais antigo) da venda em Contas a receber.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pedido_venda"].queryset = PedidoVenda.objects.select_related("proposta__conta")
        self.fields["parceiro"].queryset = Advogado.objects.filter(ativo=True).order_by("nome")
        self.fields["parceiro"].label_from_instance = lambda a: f"{a.nome} — {a.get_tipo_display()} ({a.oab})"
        self.fields["percentual"].widget.attrs.update({"step": "0.01", "min": "0.01", "max": "100"})


class CategoriaFinanceiraForm(ERPModelForm):
    class Meta:
        model = CategoriaFinanceira
        fields = ("tipo", "nome", "ativa")


class _CategoriaSelect(forms.Select):
    """Marca cada opção com o tipo (entrada/saída) para o formulário filtrar a lista."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        instance = getattr(value, "instance", None)
        if instance is not None:
            option["attrs"]["data-tipo"] = instance.tipo
        return option


class LancamentoForm(ERPModelForm):
    class Meta:
        model = Lancamento
        fields = ("data", "tipo", "categoria", "descricao", "valor", "forma_pagamento", "observacoes")
        widgets = {"categoria": _CategoriaSelect(attrs={"data-filter-by": "id_tipo"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        ativas = CategoriaFinanceira.objects.filter(ativa=True)
        if self.instance.pk and self.instance.categoria_id:
            ativas = CategoriaFinanceira.objects.filter(
                models.Q(ativa=True) | models.Q(pk=self.instance.categoria_id)
            )
        self.fields["categoria"].queryset = ativas
        self.fields["forma_pagamento"].choices = [("", "—")] + list(ContaPagar.FormaPagamento.choices)


class ModeloDocumentoForm(ERPModelForm):
    class Meta:
        model = ModeloDocumento
        fields = (
            "nome", "titulo", "aplica_a", "corpo", "local", "assinatura",
            "incluir_telefone", "usar_logo", "rodape", "ordem", "ativo",
        )
        widgets = {"corpo": forms.Textarea(attrs={"rows": 16})}
