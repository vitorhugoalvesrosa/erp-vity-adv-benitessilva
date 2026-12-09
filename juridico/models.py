import calendar
import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from crm.models import Conta


UFS = [
    (uf, uf)
    for uf in (
        "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
        "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
    )
]


def somar_dias_uteis(inicio, dias, local=None):
    """Conta `dias` úteis a partir do dia seguinte a `inicio`, pulando fins de semana, feriados
    (nacionais, forenses, do estado e do município do `local`) e a suspensão de 20/12 a 20/01."""
    from .feriados import Calendario

    return Calendario(local).somar(inicio, dias)[0]


def proximo_dia_util(data, local=None):
    """Dia útil seguinte: a publicação no DJEN conta do primeiro dia útil após a disponibilização
    (aqui sem a suspensão de fim de ano, que só afeta a contagem dos prazos)."""
    from .feriados import Calendario

    return Calendario(local, suspensao=False).somar(data, 1)[0]


def somente_digitos(valor):
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


class Advogado(models.Model):
    class Tipo(models.TextChoices):
        PRINCIPAL = "principal", "Advogado principal"
        ASSOCIADO = "associado", "Associado"
        PARCEIRO = "parceiro", "Parceiro"

    class TipoConta(models.TextChoices):
        CORRENTE = "corrente", "Conta corrente"
        POUPANCA = "poupanca", "Poupança"
        PAGAMENTO = "pagamento", "Conta de pagamento"

    nome = models.CharField("Nome", max_length=255)
    oab_numero = models.CharField("Número da OAB", max_length=10, help_text="Só os números, sem a UF.")
    oab_uf = models.CharField("UF da OAB", max_length=2, choices=UFS, default="RJ")
    tipo = models.CharField("Tipo", max_length=20, choices=Tipo.choices, default=Tipo.PRINCIPAL)
    email = models.EmailField("E-mail", blank=True)
    telefone = models.CharField("Telefone", max_length=30, blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="advogados", verbose_name="Usuário no sistema",
        help_text="Opcional: liga o advogado a um login do ERP.",
    )
    ativo = models.BooleanField("Ativo", default=True)
    # Dados bancários: usados para pagar comissões de parceiros e associados.
    cpf_cnpj = models.CharField("CPF/CNPJ", max_length=20, blank=True)
    banco = models.CharField("Banco", max_length=80, blank=True, help_text="Ex.: 341 - Itaú, 260 - Nubank.")
    agencia = models.CharField("Agência", max_length=10, blank=True)
    conta_bancaria = models.CharField("Conta", max_length=20, blank=True)
    tipo_conta = models.CharField("Tipo de conta", max_length=10, choices=TipoConta.choices, blank=True)
    titular_conta = models.CharField("Titular da conta", max_length=255, blank=True, help_text="Em branco, o próprio advogado.")
    chave_pix = models.CharField("Chave Pix", max_length=120, blank=True)
    observacoes = models.TextField("Observações", blank=True)
    ultima_busca_em = models.DateTimeField("Última busca no DJEN", null=True, blank=True, editable=False)
    ultima_busca_mensagem = models.CharField(max_length=255, blank=True, editable=False)
    # Início da busca automática em andamento (serve de trava entre os processos do servidor).
    busca_iniciada_em = models.DateTimeField(null=True, blank=True, editable=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["tipo", "nome"]
        verbose_name = "Advogado"
        verbose_name_plural = "Advogados"
        constraints = [
            models.UniqueConstraint(fields=["oab_numero", "oab_uf"], name="advogado_oab_unica"),
        ]

    def __str__(self):
        return f"{self.nome} ({self.oab})"

    @property
    def oab(self):
        return f"OAB/{self.oab_uf} {self.oab_numero}"

    @property
    def dados_bancarios(self):
        partes = []
        if self.banco:
            partes.append(self.banco)
        if self.agencia or self.conta_bancaria:
            partes.append(f"Ag. {self.agencia or '—'} / Conta {self.conta_bancaria or '—'}")
        if self.chave_pix:
            partes.append(f"Pix: {self.chave_pix}")
        return " · ".join(partes)

    def clean(self):
        self.oab_numero = somente_digitos(self.oab_numero).lstrip("0")
        if not self.oab_numero:
            raise ValidationError({"oab_numero": "Informe o número da OAB."})


class Processo(models.Model):
    class Area(models.TextChoices):
        CIVEL = "civel", "Cível"
        TRABALHISTA = "trabalhista", "Trabalhista"
        TRIBUTARIO = "tributario", "Tributário"
        EMPRESARIAL = "empresarial", "Empresarial"
        CRIMINAL = "criminal", "Criminal"
        FAMILIA = "familia", "Família"
        OUTRA = "outra", "Outra"

    class Status(models.TextChoices):
        ATIVO = "ativo", "Ativo"
        SUSPENSO = "suspenso", "Suspenso"
        ARQUIVADO = "arquivado", "Arquivado"
        ENCERRADO = "encerrado", "Encerrado"

    numero_cnj = models.CharField("Número CNJ", max_length=25, unique=True)
    titulo = models.CharField("Título", max_length=255)
    cliente = models.ForeignKey(
        Conta,
        on_delete=models.PROTECT,
        related_name="processos",
        verbose_name="Cliente",
    )
    parte_contraria = models.CharField("Parte contrária", max_length=255, blank=True)
    tribunal = models.CharField("Tribunal", max_length=100)
    vara = models.CharField("Vara/comarca", max_length=120, blank=True)
    area = models.CharField(max_length=20, choices=Area.choices, default=Area.CIVEL)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ATIVO,
    )
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="processos_responsavel",
        verbose_name="Responsável",
    )
    valor_causa = models.DecimalField(
        "Valor da causa",
        max_digits=14,
        decimal_places=2,
        default=0,
    )
    advogados = models.ManyToManyField(
        Advogado, blank=True, related_name="processos", verbose_name="Advogados",
        help_text="Advogados do escritório e parceiros que atuam no processo.",
    )
    observacoes = models.TextField("Observações", blank=True)
    resumo_ia = models.TextField("Resumo gerado por IA", blank=True, editable=False)
    resumo_ia_em = models.DateTimeField(null=True, blank=True, editable=False)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-atualizado_em"]
        verbose_name = "Processo"
        verbose_name_plural = "Processos"

    def __str__(self):
        return f"{self.numero_cnj} - {self.titulo}"


class Movimentacao(models.Model):
    processo = models.ForeignKey(
        Processo,
        on_delete=models.CASCADE,
        related_name="movimentacoes",
    )
    data = models.DateField("Data")
    descricao = models.CharField("Descrição", max_length=500)
    origem = models.CharField(
        "Origem",
        max_length=30,
        default="manual",
    )
    instancia = models.CharField("Instância", max_length=60, blank=True, default="")
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data", "-criada_em"]
        verbose_name = "Movimentação"
        verbose_name_plural = "Movimentações"


class Prazo(models.Model):
    class Status(models.TextChoices):
        ABERTO = "aberto", "Aberto"
        CONCLUIDO = "concluido", "Concluído"
        PERDIDO = "perdido", "Perdido"

    processo = models.ForeignKey(
        Processo,
        on_delete=models.CASCADE,
        related_name="prazos",
        null=True,
        blank=True,
        help_text="Opcional: o prazo de uma publicação pode ser criado antes de o processo ser cadastrado.",
    )
    titulo = models.CharField("Título", max_length=255)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="prazos_responsavel",
    )
    data_vencimento = models.DateField("Vencimento")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ABERTO)
    observacoes = models.TextField("Observações", blank=True)
    publicacao = models.ForeignKey(
        "Publicacao",
        on_delete=models.SET_NULL,
        related_name="prazos",
        null=True,
        blank=True,
        editable=False,
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["data_vencimento", "titulo"]
        verbose_name = "Prazo"
        verbose_name_plural = "Prazos"


class Tarefa(models.Model):
    class Prioridade(models.TextChoices):
        BAIXA = "baixa", "Baixa"
        MEDIA = "media", "Média"
        ALTA = "alta", "Alta"
        URGENTE = "urgente", "Urgente"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        EM_ANDAMENTO = "em_andamento", "Em andamento"
        CONCLUIDA = "concluida", "Concluída"
        CANCELADA = "cancelada", "Cancelada"

    class Recorrencia(models.TextChoices):
        NAO_REPETE = "nao_repete", "Não se repete"
        DIAS_UTEIS = "dias_uteis", "Todos os dias úteis (seg. a sex.)"
        SEMANAL = "semanal", "Toda semana (mesmo dia da semana)"
        MENSAL = "mensal", "Todo mês (mesmo dia do mês)"

    processo = models.ForeignKey(
        Processo,
        on_delete=models.CASCADE,
        related_name="tarefas",
        null=True,
        blank=True,
    )
    titulo = models.CharField("Título", max_length=255)
    descricao = models.TextField("Descrição", blank=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="tarefas_responsavel",
    )
    prioridade = models.CharField(
        max_length=20,
        choices=Prioridade.choices,
        default=Prioridade.MEDIA,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDENTE,
    )
    vencimento = models.DateField("Vencimento", null=True, blank=True)
    coluna = models.ForeignKey(
        "ColunaKanban", on_delete=models.SET_NULL, null=True, blank=True, related_name="tarefas",
        verbose_name="Coluna no quadro", help_text="Em branco, a tarefa fica na primeira coluna do seu status.",
    )
    recorrencia = models.CharField(
        "Repetir",
        max_length=20,
        choices=Recorrencia.choices,
        default=Recorrencia.NAO_REPETE,
        help_text="Ao concluir, a próxima tarefa da série é criada automaticamente.",
    )
    recorrencia_fim = models.DateField(
        "Repetir até",
        null=True,
        blank=True,
        help_text="Opcional. Sem data, a tarefa se repete sem fim.",
    )
    # Marca que a ocorrência seguinte já foi gerada (evita duplicar ao reabrir e concluir de novo).
    proxima_criada = models.BooleanField(default=False, editable=False)
    publicacao = models.ForeignKey(
        "Publicacao", on_delete=models.SET_NULL, null=True, blank=True, related_name="tarefas",
        verbose_name="Publicação de origem", editable=False,
    )
    concluida_em = models.DateTimeField(null=True, blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "vencimento", "-prioridade"]
        verbose_name = "Tarefa"
        verbose_name_plural = "Tarefas"

    @property
    def recorrente(self):
        return self.recorrencia != self.Recorrencia.NAO_REPETE

    @staticmethod
    def _avancar(data, recorrencia, dia_mes):
        if recorrencia == Tarefa.Recorrencia.DIAS_UTEIS:
            data += datetime.timedelta(days=1)
            while data.weekday() >= 5:  # sábado e domingo
                data += datetime.timedelta(days=1)
            return data
        if recorrencia == Tarefa.Recorrencia.SEMANAL:
            return data + datetime.timedelta(weeks=1)
        # Mensal: mesmo dia do mês; em meses mais curtos, o último dia (31 → 30, 28/29).
        ano, mes = (data.year + 1, 1) if data.month == 12 else (data.year, data.month + 1)
        return datetime.date(ano, mes, min(dia_mes, calendar.monthrange(ano, mes)[1]))

    def proxima_data(self, hoje=None):
        """Próximo vencimento da série, sempre a partir de hoje (atrasadas não geram passado)."""
        if not self.recorrente:
            return None
        hoje = hoje or timezone.localdate()
        base = self.vencimento or hoje
        dia_mes = base.day
        proxima = self._avancar(base, self.recorrencia, dia_mes)
        while proxima < hoje:
            proxima = self._avancar(proxima, self.recorrencia, dia_mes)
        if self.recorrencia_fim and proxima > self.recorrencia_fim:
            return None
        return proxima

    def gerar_proxima(self):
        """Cria a próxima ocorrência se esta tarefa recorrente estiver concluída."""
        if self.status != self.Status.CONCLUIDA or not self.recorrente or self.proxima_criada:
            return None
        Tarefa.objects.filter(pk=self.pk).update(proxima_criada=True)
        self.proxima_criada = True
        data = self.proxima_data()
        if data is None:
            return None
        return Tarefa.objects.create(
            processo=self.processo,
            titulo=self.titulo,
            descricao=self.descricao,
            responsavel=self.responsavel,
            prioridade=self.prioridade,
            vencimento=data,
            recorrencia=self.recorrencia,
            recorrencia_fim=self.recorrencia_fim,
        )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.proxima_ocorrencia = self.gerar_proxima()


class Publicacao(models.Model):
    processo = models.ForeignKey(
        Processo,
        on_delete=models.SET_NULL,
        related_name="publicacoes",
        null=True,
        blank=True,
    )
    monitoramento = models.CharField("Nome pesquisado (OAB/CPF/CNPJ)", max_length=255)
    tribunal = models.CharField("Tribunal / diário", max_length=100)
    orgao = models.CharField("Órgão (vara)", max_length=255, blank=True)
    tipo_comunicacao = models.CharField("Tipo de comunicação", max_length=100, blank=True)
    numero_processo = models.CharField("Número do processo", max_length=25, blank=True)
    titulo = models.CharField("Título", max_length=255)
    conteudo = models.TextField("Conteúdo")
    disponibilizada_em = models.DateField("Divulgada em", null=True, blank=True)
    publicada_em = models.DateField("Data da publicação")
    link = models.URLField("Inteiro teor", max_length=500, blank=True)
    # Identificador da comunicação no DJEN: evita gravar a mesma publicação duas vezes.
    djen_id = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    capturada_em = models.DateTimeField(auto_now_add=True)
    urgente = models.BooleanField("Urgente", default=False)
    processada = models.BooleanField("Tratada", default=False)
    descartada = models.BooleanField("Descartada", default=False)
    tratada_em = models.DateTimeField("Tratada/descartada em", null=True, blank=True, editable=False)

    class ClassificacaoIA(models.TextChoices):
        INTIMACAO = "intimacao", "Intimação"
        CITACAO = "citacao", "Citação"
        DESPACHO = "despacho", "Despacho"
        DECISAO = "decisao", "Decisão interlocutória"
        SENTENCA = "sentenca", "Sentença"
        ACORDAO = "acordao", "Acórdão"
        AUDIENCIA = "audiencia", "Designação de audiência"
        PAUTA = "pauta", "Pauta de julgamento"
        EDITAL = "edital", "Edital"
        OUTRO = "outro", "Outro"

    resumo_ia = models.TextField("Resumo da IA", blank=True, editable=False)
    classificacao_ia = models.CharField(
        "Classificação da IA",
        max_length=20,
        choices=ClassificacaoIA.choices,
        blank=True,
        editable=False,
    )
    providencia_ia = models.CharField(
        "Providência sugerida", max_length=255, blank=True, editable=False
    )
    prazo_ia_dias = models.PositiveSmallIntegerField(
        "Prazo sugerido (dias)", null=True, blank=True, editable=False
    )
    prazo_ia_fundamento = models.CharField(
        "Fundamento do prazo", max_length=255, blank=True, editable=False
    )
    urgente_ia = models.BooleanField("Urgente (IA)", default=False, editable=False)
    analisada_em = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-publicada_em", "-capturada_em"]
        verbose_name = "Publicação"
        verbose_name_plural = "Publicações"

    def __str__(self):
        return self.titulo

    @property
    def situacao(self):
        if self.processada:
            return "tratada"
        if self.descartada:
            return "descartada"
        return "nao_tratada"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.processo_id:
            vincular_tratamentos(Publicacao.objects.filter(pk=self.pk), self.processo_id)

    def marcar(self, acao):
        """acao: 'concluir' (tratada), 'descartar' ou 'reabrir' (volta para não tratada)."""
        self.processada = acao == "concluir"
        self.descartada = acao == "descartar"
        self.tratada_em = None if acao == "reabrir" else timezone.now()
        self.save(update_fields=["processada", "descartada", "tratada_em"])


class Audiencia(models.Model):
    class Status(models.TextChoices):
        AGENDADA = "agendada", "Agendada"
        REALIZADA = "realizada", "Realizada"
        ADIADA = "adiada", "Adiada"
        CANCELADA = "cancelada", "Cancelada"

    class Tipo(models.TextChoices):
        AUDIENCIA = "audiencia", "Audiência"
        ATENDIMENTO = "atendimento", "Atendimento"

    class Modalidade(models.TextChoices):
        PRESENCIAL = "presencial", "Presencial"
        VIDEOCONFERENCIA = "videoconferencia", "Videoconferência"

    tipo = models.CharField("Tipo", max_length=20, choices=Tipo.choices, default=Tipo.AUDIENCIA)
    processo = models.ForeignKey(
        Processo,
        on_delete=models.CASCADE,
        related_name="audiencias",
        null=True,
        blank=True,
        help_text="Obrigatório para audiência. No atendimento, é opcional.",
    )
    cliente = models.ForeignKey(
        Conta,
        on_delete=models.SET_NULL,
        related_name="audiencias",
        null=True,
        blank=True,
        verbose_name="Cliente",
        help_text="Para atendimentos sem processo.",
    )
    titulo = models.CharField("Título", max_length=255)
    data_hora = models.DateTimeField("Data e hora")
    modalidade = models.CharField(
        "Modalidade", max_length=50, choices=Modalidade.choices, default=Modalidade.PRESENCIAL
    )
    local = models.CharField("Local ou link", max_length=255, blank=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="audiencias_responsavel",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.AGENDADA,
    )
    observacoes = models.TextField("Observações", blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["data_hora"]
        verbose_name = "Audiência"
        verbose_name_plural = "Audiências"

    def __str__(self):
        return f"{self.titulo} - {self.data_hora:%d/%m/%Y %H:%M}"

    @property
    def por_video(self):
        return self.modalidade == self.Modalidade.VIDEOCONFERENCIA

    @property
    def link_video(self):
        local = (self.local or "").strip()
        return local if self.por_video and local.startswith(("https://", "http://")) else ""


class IntegracaoTribunal(models.Model):
    class Provider(models.TextChoices):
        DATAJUD = "datajud", "CNJ DataJud"
        PJE = "pje", "PJe"
        ESAJ = "esaj", "e-SAJ"
        PROJUDI = "projudi", "Projudi"
        OUTRO = "outro", "Outro"

    nome = models.CharField("Nome", max_length=100)
    provider = models.CharField(
        "Provedor",
        max_length=20,
        choices=Provider.choices,
        default=Provider.DATAJUD,
    )
    uf = models.CharField("UF", max_length=2)
    tribunal = models.CharField("Tribunal", max_length=100)
    endpoint = models.URLField("Endpoint", max_length=500)
    api_key_encrypted = models.BinaryField(
        "Chave criptografada",
        editable=False,
        default=bytes,
    )
    ativo = models.BooleanField(default=True)
    ultima_sincronizacao = models.DateTimeField(null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uf", "tribunal"]
        unique_together = ("provider", "uf", "tribunal")
        verbose_name = "Integração judicial"
        verbose_name_plural = "Integrações judiciais"

    def __str__(self):
        return f"{self.nome} ({self.uf})"


class Atendimento(models.Model):
    class Status(models.TextChoices):
        ABERTO = "aberto", "Em andamento"
        CONVERTIDO = "convertido", "Convertido em processo"
        ENCERRADO = "encerrado", "Encerrado"

    cliente = models.ForeignKey(Conta, on_delete=models.PROTECT, related_name="atendimentos", verbose_name="Cliente")
    assunto = models.CharField("Assunto", max_length=255)
    data = models.DateTimeField("Data do atendimento", default=timezone.now)
    canal = models.CharField(
        "Canal",
        max_length=20,
        choices=[
            ("presencial", "Presencial"),
            ("telefone", "Telefone"),
            ("video", "Videochamada"),
            ("whatsapp", "WhatsApp"),
            ("email", "E-mail"),
        ],
        default="presencial",
    )
    relato = models.TextField("Relato do atendimento", blank=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="atendimentos_responsavel",
        verbose_name="Responsável",
    )
    responsavel_2 = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="atendimentos_responsavel_2",
        verbose_name="Segundo responsável",
    )
    processo = models.ForeignKey(
        Processo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="atendimentos",
        verbose_name="Processo vinculado",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ABERTO)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data"]
        verbose_name = "Atendimento"
        verbose_name_plural = "Atendimentos"

    def __str__(self):
        return f"{self.assunto} — {self.cliente}"


class Timesheet(models.Model):
    processo = models.ForeignKey(
        Processo,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="timesheets",
        verbose_name="Processo",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="timesheets",
        verbose_name="Profissional",
    )
    data = models.DateField("Data", default=timezone.localdate)
    minutos = models.PositiveIntegerField("Duração (minutos)")
    descricao = models.CharField("Atividade", max_length=255)
    valor_hora = models.DecimalField("Valor da hora", max_digits=10, decimal_places=2, default=0)
    faturado = models.BooleanField("Faturado", default=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data", "-criado_em"]
        verbose_name = "Timesheet"
        verbose_name_plural = "Timesheets"

    def __str__(self):
        return f"{self.descricao} ({self.duracao})"

    @property
    def duracao(self):
        horas, minutos = divmod(self.minutos, 60)
        return f"{horas}h{minutos:02d}"

    @property
    def valor(self):
        return (self.valor_hora * self.minutos / 60).quantize(Decimal("0.01"))


class Honorario(models.Model):
    class Tipo(models.TextChoices):
        FIXO = "fixo", "Fixo"
        MENSAL = "mensal", "Mensal"
        EXITO = "exito", "Êxito (%)"
        HORA = "hora", "Por hora"

    class Status(models.TextChoices):
        A_FATURAR = "a_faturar", "A faturar"
        FATURADO = "faturado", "Faturado"
        RECEBIDO = "recebido", "Recebido"
        CANCELADO = "cancelado", "Cancelado"

    processo = models.ForeignKey(Processo, on_delete=models.CASCADE, related_name="honorarios", verbose_name="Processo")
    descricao = models.CharField("Descrição", max_length=255)
    tipo = models.CharField("Tipo", max_length=10, choices=Tipo.choices, default=Tipo.FIXO)
    valor = models.DecimalField("Valor", max_digits=12, decimal_places=2, default=0)
    percentual_exito = models.DecimalField(
        "Percentual de êxito", max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Para honorário de êxito: percentual sobre o proveito econômico.",
    )
    vencimento = models.DateField("Vencimento", null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.A_FATURAR)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["vencimento", "-criado_em"]
        verbose_name = "Honorário"
        verbose_name_plural = "Honorários"

    def __str__(self):
        return f"{self.descricao} — {self.processo.numero_cnj}"

    def clean(self):
        super().clean()
        if self.tipo == self.Tipo.EXITO and not self.percentual_exito:
            raise ValidationError({"percentual_exito": "Informe o percentual do honorário de êxito."})
        if self.percentual_exito is not None and not (0 < self.percentual_exito <= 100):
            raise ValidationError({"percentual_exito": "O percentual deve estar entre 0 e 100."})


class Despesa(models.Model):
    class Status(models.TextChoices):
        A_REEMBOLSAR = "a_reembolsar", "A reembolsar"
        REEMBOLSADA = "reembolsada", "Reembolsada"
        NAO_REEMBOLSAVEL = "nao_reembolsavel", "Não reembolsável"

    processo = models.ForeignKey(Processo, on_delete=models.CASCADE, related_name="despesas", verbose_name="Processo")
    descricao = models.CharField("Descrição", max_length=255, help_text="Custas, diligências, cópias, deslocamento…")
    valor = models.DecimalField("Valor", max_digits=12, decimal_places=2)
    data = models.DateField("Data", default=timezone.localdate)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.A_REEMBOLSAR)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data", "-criado_em"]
        verbose_name = "Despesa"
        verbose_name_plural = "Despesas"

    def __str__(self):
        return f"{self.descricao} — R$ {self.valor}"


class PecaJuridica(models.Model):
    class Tipo(models.TextChoices):
        PETICAO_INICIAL = "peticao_inicial", "Petição inicial cível"
        RECLAMACAO_TRABALHISTA = "reclamacao_trabalhista", "Reclamação trabalhista"
        CONTESTACAO = "contestacao", "Contestação"
        REPLICA = "replica", "Réplica"
        ESPECIFICACAO_PROVAS = "especificacao_provas", "Especificação de provas"
        APELACAO = "apelacao", "Apelação"
        EMBARGOS_DECLARACAO = "embargos_declaracao", "Embargos de declaração"
        AGRAVO_INSTRUMENTO = "agravo_instrumento", "Agravo de instrumento"
        OUTRA = "outra", "Outra peça"

    tipo = models.CharField("Tipo de peça", max_length=30, choices=Tipo.choices)
    titulo = models.CharField("Título", max_length=255)
    processo = models.ForeignKey(
        Processo,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pecas",
        verbose_name="Processo",
    )
    instrucoes = models.TextField("Fatos e instruções")
    conteudo = models.TextField("Conteúdo", blank=True)
    gerada_por_ia = models.BooleanField(default=True, editable=False)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="pecas_criadas",
        editable=False,
    )
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-atualizada_em"]
        verbose_name = "Peça jurídica"
        verbose_name_plural = "Peças jurídicas"

    def __str__(self):
        return self.titulo


class ProcessoEncontrado(models.Model):
    """Processo achado nas publicações do DJEN pela OAB de um advogado cadastrado."""

    class Situacao(models.TextChoices):
        NOVO = "novo", "Não cadastrado"
        VINCULADO = "vinculado", "Já no ERP"
        IGNORADO = "ignorado", "Ignorado"

    numero_cnj = models.CharField("Número CNJ", max_length=25, unique=True)
    tribunal = models.CharField("Tribunal", max_length=30, blank=True)
    orgao = models.CharField("Órgão", max_length=255, blank=True)
    classe = models.CharField("Classe", max_length=255, blank=True)
    polo_ativo = models.CharField("Polo ativo", max_length=500, blank=True)
    polo_passivo = models.CharField("Polo passivo", max_length=500, blank=True)
    ultima_publicacao = models.DateField("Última publicação", null=True, blank=True)
    total_publicacoes = models.PositiveIntegerField("Publicações", default=0)
    link = models.URLField("Link da última publicação", max_length=500, blank=True)
    advogados = models.ManyToManyField(Advogado, related_name="processos_encontrados")
    processo = models.ForeignKey(
        Processo, on_delete=models.SET_NULL, null=True, blank=True, related_name="encontrados_djen"
    )
    situacao = models.CharField(max_length=20, choices=Situacao.choices, default=Situacao.NOVO)
    outros_advogados = models.JSONField(
        "Outros advogados nas publicações", default=list, blank=True,
        help_text="Lista de {nome, oab_numero, oab_uf} citados junto com a OAB pesquisada.",
    )
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-ultima_publicacao", "numero_cnj"]
        verbose_name = "Processo encontrado no DJEN"
        verbose_name_plural = "Processos encontrados no DJEN"

    def __str__(self):
        return self.numero_cnj


class PublicacaoDJEN(models.Model):
    """Íntegra de uma publicação do DJEN, guardada para consulta dentro do ERP."""

    encontrado = models.ForeignKey(
        ProcessoEncontrado, on_delete=models.CASCADE, related_name="publicacoes", verbose_name="Processo"
    )
    djen_id = models.CharField("ID no DJEN", max_length=40, unique=True)
    data = models.DateField("Disponibilizada em", null=True, blank=True)
    tribunal = models.CharField("Tribunal", max_length=30, blank=True)
    orgao = models.CharField("Órgão", max_length=255, blank=True)
    tipo = models.CharField("Tipo de comunicação", max_length=120, blank=True)
    texto = models.TextField("Texto", blank=True)
    link = models.URLField("Link no tribunal", max_length=500, blank=True)
    advogados = models.CharField("Advogados citados", max_length=1000, blank=True)
    capturada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data", "-pk"]
        verbose_name = "Publicação do DJEN"
        verbose_name_plural = "Publicações do DJEN"

    def __str__(self):
        return f"{self.encontrado.numero_cnj} — {self.data or ''}"


class ColunaKanban(models.Model):
    """Coluna do quadro de tarefas. Cada coluna corresponde a um status da tarefa."""

    nome = models.CharField("Nome da coluna", max_length=60)
    status = models.CharField(
        "Status das tarefas nesta coluna", max_length=20, choices=Tarefa.Status.choices,
        help_text="Ao mover uma tarefa para cá, ela recebe este status.",
    )
    cor = models.CharField("Cor", max_length=7, default="#64748b", help_text="Hexadecimal, ex.: #2563eb.")
    ordem = models.PositiveSmallIntegerField("Ordem", default=0)
    ativa = models.BooleanField("Ativa", default=True)

    class Meta:
        ordering = ["ordem", "pk"]
        verbose_name = "Coluna do quadro"
        verbose_name_plural = "Colunas do quadro"

    def __str__(self):
        return self.nome

    def clean(self):
        cor = (self.cor or "").strip()
        if len(cor) != 7 or not cor.startswith("#") or any(c not in "0123456789abcdefABCDEF" for c in cor[1:]):
            raise ValidationError({"cor": "Use o formato #RRGGBB."})


LAYOUT_PADRAO_KANBAN = (
    ("A fazer", Tarefa.Status.PENDENTE, "#64748b"),
    ("Fazendo", Tarefa.Status.EM_ANDAMENTO, "#2563eb"),
    ("Aguardando cliente/tribunal", Tarefa.Status.EM_ANDAMENTO, "#d97706"),
    ("Concluída", Tarefa.Status.CONCLUIDA, "#16a34a"),
)


def aplicar_layout_padrao_kanban():
    """Substitui as colunas pelas do layout padrão e devolve as tarefas às colunas do seu status."""
    ColunaKanban.objects.all().delete()
    colunas = [
        ColunaKanban.objects.create(nome=nome, status=status, cor=cor, ordem=i)
        for i, (nome, status, cor) in enumerate(LAYOUT_PADRAO_KANBAN)
    ]
    return colunas


class ModeloDocumento(models.Model):
    """Procurações, declarações e afins, preenchidos com a qualificação do cliente."""

    class AplicaA(models.TextChoices):
        PF = "pf", "Pessoa física"
        PJ = "pj", "Pessoa jurídica"

    nome = models.CharField("Nome do modelo", max_length=120, help_text="Como aparece na lista. Ex.: Procuração PF.")
    titulo = models.CharField("Título impresso", max_length=120, help_text="Ex.: PROCURAÇÃO")
    aplica_a = models.CharField("Para", max_length=2, choices=AplicaA.choices)
    corpo = models.TextField(
        "Texto",
        help_text="Parágrafos separados por uma linha em branco. **negrito**, *itálico* e ***negrito e itálico***.",
    )
    local = models.CharField("Cidade da assinatura", max_length=80, default="Rio de Janeiro")
    assinatura = models.CharField("Legenda da assinatura", max_length=120, default="ASSINATURA DO(A) OUTORGANTE")
    incluir_telefone = models.BooleanField("Mostrar telefone do cliente", default=False)
    usar_logo = models.BooleanField("Usar o logo do escritório", default=False)
    rodape = models.CharField("Rodapé", max_length=255, blank=True)
    ativo = models.BooleanField("Ativo", default=True)
    ordem = models.PositiveSmallIntegerField("Ordem", default=0)

    class Meta:
        ordering = ["ordem", "nome"]
        verbose_name = "Modelo de documento"
        verbose_name_plural = "Modelos de documentos"

    def __str__(self):
        return self.nome


class DocumentoAssinatura(models.Model):
    """PDF enviado para assinatura (Autentique) e/ou assinado com o certificado A1 do escritório (ICP-Brasil)."""

    class Status(models.TextChoices):
        RASCUNHO = "rascunho", "Não enviado"
        ENVIADO = "enviado", "Aguardando assinaturas"
        PARCIAL = "parcial", "Assinado em parte"
        ASSINADO = "assinado", "Assinado por todos"
        RECUSADO = "recusado", "Recusado"
        CANCELADO = "cancelado", "Cancelado"

    titulo = models.CharField("Título", max_length=200)
    conta = models.ForeignKey(
        Conta, on_delete=models.SET_NULL, null=True, blank=True, related_name="documentos_assinatura", verbose_name="Cliente"
    )
    origem = models.CharField("Origem", max_length=120, blank=True)
    nome_arquivo = models.CharField(max_length=255)
    arquivo = models.BinaryField(editable=False)
    arquivo_assinado = models.BinaryField(editable=False, null=True, blank=True)
    status = models.CharField("Status", max_length=12, choices=Status.choices, default=Status.RASCUNHO)
    id_autentique = models.CharField("ID no Autentique", max_length=80, blank=True, db_index=True)
    signatarios = models.JSONField("Signatários", default=list, blank=True)
    icp_titular = models.CharField("Assinado com certificado de", max_length=255, blank=True)
    icp_em = models.DateTimeField("Assinado com certificado em", null=True, blank=True)
    mensagem = models.CharField(max_length=500, blank=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="documentos_assinatura"
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]
        verbose_name = "Documento para assinatura"
        verbose_name_plural = "Documentos para assinatura"
        permissions = [("assinar_com_certificado", "Pode assinar com o certificado A1 do escritório")]

    def __str__(self):
        return self.titulo

    @property
    def pdf_atual(self):
        """Versão mais recente: a assinada (Autentique ou ICP), senão a original."""
        return bytes(self.arquivo_assinado) if self.arquivo_assinado else bytes(self.arquivo)


def vincular_tratamentos(publicacoes, processo_id):
    """Prazos e tarefas criados sem processo passam para o processo quando a publicação é vinculada."""
    Prazo.objects.filter(processo__isnull=True, publicacao__in=publicacoes).update(processo_id=processo_id)
    Tarefa.objects.filter(processo__isnull=True, publicacao__in=publicacoes).update(processo_id=processo_id)


class FeriadoCadastrado(models.Model):
    """Feriado municipal (ou outro dia sem expediente) cadastrado pelo escritório.

    Os nacionais, forenses e estaduais por lei já estão no sistema (juridico/feriados.py).
    """

    class Repeticao(models.TextChoices):
        ANUAL = "anual", "Todo ano na mesma data"
        PASCOA = "pascoa", "Data móvel (dias a partir da Páscoa)"
        UNICA = "unica", "Só nesta data (um ano)"

    nome = models.CharField("Nome", max_length=120)
    uf = models.CharField("UF", max_length=2, choices=UFS, blank=True, help_text="Em branco: vale para todo o país.")
    municipio = models.CharField(
        "Município / comarca", max_length=120, blank=True, help_text="Em branco: vale para todo o estado."
    )
    class Tipo(models.TextChoices):
        SUSPENSAO = "suspensao", "Suspende os prazos"
        PRORROGACAO = "prorrogacao", "Prorroga início/vencimento"

    tipo = models.CharField(
        "Efeito no prazo", max_length=12, choices=Tipo.choices, default=Tipo.SUSPENSAO,
        help_text="Prorrogação: falha de sistema; o dia conta no meio do prazo, mas o prazo não começa nem vence nele.",
    )
    tribunal = models.CharField(
        "Tribunal", max_length=12, blank=True,
        help_text="Ex.: TJRJ. Em branco: vale para qualquer tribunal do local (TJ, TRT e TRF).",
    )
    orgao = models.CharField(
        "Fórum / vara", max_length=120, blank=True,
        help_text="Só quando o ato atinge um fórum ou vara: trecho do nome do órgão (ex.: Regional de Madureira).",
    )
    repeticao = models.CharField("Repete", max_length=10, choices=Repeticao.choices, default=Repeticao.ANUAL)
    data = models.DateField("Data", null=True, blank=True, help_text="Para 'todo ano', vale o dia e o mês.")
    data_fim = models.DateField(
        "Até", null=True, blank=True, help_text="Para um período (só nesta data): último dia, inclusive.",
    )
    dias_apos_pascoa = models.SmallIntegerField(
        "Dias após a Páscoa", null=True, blank=True, help_text="Ex.: -2 Sexta-feira Santa, 60 Corpus Christi."
    )
    fundamento = models.CharField(
        "Lei / ato", max_length=255, blank=True, help_text="Ex.: Lei municipal 1.234/2001 ou Ato do tribunal."
    )
    ativo = models.BooleanField("Ativo", default=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uf", "municipio", "data", "nome"]
        verbose_name = "Feriado cadastrado"
        verbose_name_plural = "Feriados cadastrados"

    def __str__(self):
        local = " / ".join(p for p in (self.municipio, self.uf) if p) or "Brasil"
        return f"{self.nome} ({local})"

    def clean(self):
        if self.municipio and not self.uf:
            raise ValidationError({"uf": "Informe a UF do município."})
        if self.repeticao == self.Repeticao.PASCOA:
            if self.dias_apos_pascoa is None:
                raise ValidationError({"dias_apos_pascoa": "Informe quantos dias após a Páscoa (negativo para antes)."})
        elif not self.data:
            raise ValidationError({"data": "Informe a data."})
        if self.data_fim:
            if self.repeticao != self.Repeticao.UNICA:
                raise ValidationError({"data_fim": "Período só para datas de um ano (repete: só nesta data)."})
            if self.data and self.data_fim < self.data:
                raise ValidationError({"data_fim": "O fim do período não pode ser antes do início."})
        if self.orgao and not self.uf:
            raise ValidationError({"uf": "Informe a UF do fórum ou vara."})
        self.municipio = " ".join(self.municipio.split())
        self.orgao = " ".join(self.orgao.split())
        self.tribunal = "".join(self.tribunal.split()).upper()

    def datas_no_ano(self, ano):
        """Todas as datas do cadastro no ano (um dia, ou cada dia de um período)."""
        if self.repeticao == self.Repeticao.UNICA and self.data and self.data_fim:
            inicio = max(self.data, datetime.date(ano, 1, 1))
            fim = min(self.data_fim, datetime.date(ano, 12, 31))
            return [inicio + datetime.timedelta(days=n) for n in range((fim - inicio).days + 1)]
        data = self.data_no_ano(ano)
        return [data] if data else []

    def data_no_ano(self, ano):
        if self.repeticao == self.Repeticao.PASCOA:
            if self.dias_apos_pascoa is None:
                return None
            from .feriados import pascoa

            return pascoa(ano) + datetime.timedelta(days=self.dias_apos_pascoa)
        if not self.data:
            return None
        if self.repeticao == self.Repeticao.UNICA:
            return self.data if self.data.year == ano else None
        if (self.data.month, self.data.day) == (2, 29) and not calendar.isleap(ano):
            return None
        return self.data.replace(year=ano)


class ProcessoInstancia(models.Model):
    """Cada grau em que o processo tramita, como o DataJud devolve (1º grau, recurso no tribunal etc.)."""

    GRAUS = {
        "G1": "1º grau",
        "G2": "2º grau (recurso)",
        "JE": "Juizado especial",
        "TR": "Turma recursal (recurso)",
        "TRU": "Turma regional de uniformização",
        "TNU": "Turma nacional de uniformização",
        "SUP": "Tribunal superior",
    }

    processo = models.ForeignKey(Processo, on_delete=models.CASCADE, related_name="instancias")
    tribunal = models.CharField("Tribunal", max_length=20)
    grau = models.CharField("Grau", max_length=10)
    classe = models.CharField("Classe", max_length=255, blank=True)
    orgao = models.CharField("Órgão julgador", max_length=255, blank=True)
    assuntos = models.CharField("Assuntos", max_length=500, blank=True)
    sistema = models.CharField("Sistema", max_length=60, blank=True)
    ajuizamento = models.DateField("Ajuizamento / distribuição", null=True, blank=True)
    ultima_atualizacao = models.DateField("Última atualização no tribunal", null=True, blank=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["processo", "grau"]
        constraints = [
            models.UniqueConstraint(fields=["processo", "tribunal", "grau"], name="instancia_unica_por_processo"),
        ]
        verbose_name = "Instância do processo"
        verbose_name_plural = "Instâncias do processo"

    def __str__(self):
        return f"{self.rotulo} — {self.processo.numero_cnj}"

    @property
    def rotulo(self):
        return f"{self.GRAUS.get(self.grau, self.grau)} · {self.tribunal.upper()}"

    @property
    def recurso(self):
        return self.grau in ("G2", "TR", "TRU", "TNU", "SUP")


class CompromissoPessoal(models.Model):
    """Agenda pessoal: só quem criou vê e altera (nem administradores têm acesso pelo sistema)."""

    dono = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="compromissos_pessoais")
    titulo = models.CharField("Título", max_length=255)
    data = models.DateField("Data")
    hora_inicio = models.TimeField("Início", null=True, blank=True)
    hora_fim = models.TimeField("Fim", null=True, blank=True)
    local = models.CharField("Local", max_length=255, blank=True)
    observacoes = models.TextField("Observações", blank=True)
    concluido = models.BooleanField("Concluído", default=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["data", "hora_inicio", "titulo"]
        verbose_name = "Compromisso pessoal"
        verbose_name_plural = "Compromissos pessoais"
        default_permissions = ()  # não entra nos perfis: o acesso é só do dono

    def __str__(self):
        return self.titulo

    def clean(self):
        if self.hora_inicio and self.hora_fim and self.hora_fim < self.hora_inicio:
            raise ValidationError({"hora_fim": "O fim deve ser depois do início."})


class Recurso(models.Model):
    """Recurso acompanhado pelo escritório dentro de um processo, editável como uma tarefa."""

    class Tipo(models.TextChoices):
        APELACAO = "apelacao", "Apelação"
        AGRAVO_INSTRUMENTO = "agravo_instrumento", "Agravo de instrumento"
        AGRAVO_INTERNO = "agravo_interno", "Agravo interno"
        EMBARGOS_DECLARACAO = "embargos_declaracao", "Embargos de declaração"
        RECURSO_INOMINADO = "recurso_inominado", "Recurso inominado"
        RECURSO_ORDINARIO = "recurso_ordinario", "Recurso ordinário"
        AGRAVO_PETICAO = "agravo_peticao", "Agravo de petição"
        RECURSO_REVISTA = "recurso_revista", "Recurso de revista"
        RECURSO_ESPECIAL = "recurso_especial", "Recurso especial (STJ)"
        RECURSO_EXTRAORDINARIO = "recurso_extraordinario", "Recurso extraordinário (STF)"
        AGRAVO_RESP_RE = "agravo_resp_re", "Agravo em REsp / RE"
        OUTRO = "outro", "Outro"

    class Polo(models.TextChoices):
        ESCRITORIO = "escritorio", "Interposto por nós"
        CONTRARIA = "contraria", "Interposto pela parte contrária (contrarrazões)"

    class Status(models.TextChoices):
        A_INTERPOR = "a_interpor", "A interpor"
        INTERPOSTO = "interposto", "Interposto"
        CONTRARRAZOES = "contrarrazoes", "Contrarrazões"
        AGUARDANDO = "aguardando", "Aguardando julgamento"
        JULGADO = "julgado", "Julgado"
        TRANSITADO = "transitado", "Transitado em julgado"
        DESISTENCIA = "desistencia", "Desistência / não interposto"

    class Resultado(models.TextChoices):
        PROVIDO = "provido", "Provido"
        PARCIAL = "parcial", "Parcialmente provido"
        IMPROVIDO = "improvido", "Não provido"
        NAO_CONHECIDO = "nao_conhecido", "Não conhecido"

    processo = models.ForeignKey(Processo, on_delete=models.CASCADE, related_name="recursos", verbose_name="Processo")
    tipo = models.CharField("Tipo de recurso", max_length=30, choices=Tipo.choices, default=Tipo.APELACAO)
    polo = models.CharField("Quem recorre", max_length=20, choices=Polo.choices, default=Polo.ESCRITORIO)
    status = models.CharField("Situação", max_length=20, choices=Status.choices, default=Status.A_INTERPOR)
    numero = models.CharField(
        "Número do recurso", max_length=30, blank=True, help_text="Se o recurso tiver número próprio no tribunal."
    )
    tribunal = models.CharField("Tribunal", max_length=100, blank=True)
    orgao_julgador = models.CharField("Câmara / turma", max_length=255, blank=True)
    relator = models.CharField("Relator(a)", max_length=255, blank=True)
    decisao_recorrida = models.CharField(
        "Decisão recorrida", max_length=255, blank=True, help_text="Ex.: sentença de 10/11/2026, decisão de fls. 230."
    )
    prazo_final = models.DateField(
        "Prazo final", null=True, blank=True, help_text="Último dia para interpor o recurso ou as contrarrazões."
    )
    data_interposicao = models.DateField("Interposto em", null=True, blank=True)
    data_julgamento = models.DateField("Julgamento", null=True, blank=True, help_text="Data da sessão ou do julgamento.")
    resultado = models.CharField("Resultado", max_length=20, choices=Resultado.choices, blank=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="recursos_responsavel", verbose_name="Responsável"
    )
    observacoes = models.TextField("Observações", blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    ENCERRADOS = (Status.JULGADO, Status.TRANSITADO, Status.DESISTENCIA)

    class Meta:
        ordering = ["processo", "-criado_em"]
        verbose_name = "Recurso"
        verbose_name_plural = "Recursos"

    def __str__(self):
        return f"{self.get_tipo_display()} — {self.processo.numero_cnj}"

    @property
    def em_aberto(self):
        return self.status not in self.ENCERRADOS

    @property
    def prazo_vencido(self):
        return bool(
            self.prazo_final
            and self.status in (self.Status.A_INTERPOR, self.Status.CONTRARRAZOES)
            and self.prazo_final < timezone.localdate()
        )
