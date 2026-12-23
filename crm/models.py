import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

# A Meta só permite texto livre até 24 h depois da última mensagem do cliente.
JANELA_ATENDIMENTO = timedelta(hours=24)


class Conta(models.Model):
    class Status(models.TextChoices):
        LEAD = "lead", "Lead"
        NEGOCIACAO = "negociacao", "Negociação"
        CLIENTE = "cliente", "Cliente"

    class TipoPessoa(models.TextChoices):
        NAO_INFORMADO = "nao_informado", "Não informado"
        PF = "pf", "Pessoa Física"
        PJ = "pj", "Pessoa Jurídica"

    nome = models.CharField(max_length=255)
    documento = models.CharField(max_length=20, unique=True, help_text="CNPJ ou CPF")
    email = models.EmailField(blank=True, default="")
    telefone = models.CharField(max_length=30, blank=True, default="")
    tipo_pessoa = models.CharField(
        max_length=20,
        choices=TipoPessoa.choices,
        default=TipoPessoa.NAO_INFORMADO,
    )
    origem = models.CharField(max_length=50, blank=True, default="")
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leads_responsavel",
    )
    # Qualificação usada para preencher procurações e declarações.
    nacionalidade = models.CharField("Nacionalidade", max_length=60, blank=True, default="")
    estado_civil = models.CharField("Estado civil", max_length=40, blank=True, default="")
    profissao = models.CharField("Profissão", max_length=120, blank=True, default="")
    rg = models.CharField("Identidade (RG)", max_length=30, blank=True, default="")
    cep = models.CharField("CEP", max_length=9, blank=True, default="")
    endereco = models.CharField(
        "Endereço", max_length=255, blank=True, default="", help_text="Rua, número e complemento."
    )
    bairro = models.CharField("Bairro", max_length=120, blank=True, default="")
    cidade = models.CharField("Cidade", max_length=120, blank=True, default="")
    uf = models.CharField("UF", max_length=2, blank=True, default="")
    representante_nome = models.CharField("Representante legal", max_length=255, blank=True, default="")
    representante_cpf = models.CharField("CPF do representante", max_length=14, blank=True, default="")
    representante_rg = models.CharField("RG do representante", max_length=30, blank=True, default="")
    representante_nacionalidade = models.CharField(
        "Nacionalidade do representante", max_length=60, blank=True, default=""
    )
    representante_estado_civil = models.CharField(
        "Estado civil do representante", max_length=40, blank=True, default=""
    )
    qualificacao = models.JSONField(default=dict, blank=True)
    score_lead = models.PositiveSmallIntegerField(default=0)
    data_ultima_interacao = models.DateTimeField(null=True, blank=True)
    aceita_avisos_whatsapp = models.BooleanField(
        "Aceita avisos pelo WhatsApp",
        default=False,
        help_text="O cliente autorizou receber avisos do escritório pelo WhatsApp (audiências, documentos, "
        "parcelas). Ele pode cancelar a qualquer momento respondendo SAIR.",
    )
    aceita_avisos_whatsapp_em = models.DateTimeField(null=True, blank=True, editable=False)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.LEAD,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data_criacao"]
        verbose_name = "Conta"
        verbose_name_plural = "Contas"

    def __str__(self):
        return self.nome


def contas_com_documento(digitos):
    """Clientes cujo CPF/CNPJ tem esses dígitos, com ou sem pontuação no cadastro."""
    so_digitos = models.Func(
        models.F("documento"), models.Value(r"\D"), models.Value(""), models.Value("g"),
        function="regexp_replace", output_field=models.CharField(),
    )
    return Conta.objects.annotate(documento_digitos=so_digitos).filter(documento_digitos=digitos)


ANEXO_TAMANHO_MAXIMO = 10 * 1024 * 1024  # 10 MB por arquivo


class AnexoCliente(models.Model):
    """Arquivo do cliente (RG, comprovante, contrato assinado…). Guardado no banco: assim entra no backup junto com o resto dos dados."""

    class Categoria(models.TextChoices):
        IDENTIDADE = "identidade", "Documento de identidade (RG/CNH)"
        CPF_CNPJ = "cpf_cnpj", "CPF / cartão CNPJ"
        RESIDENCIA = "residencia", "Comprovante de residência"
        PROCURACAO = "procuracao", "Procuração"
        CONTRATO_HONORARIOS = "contrato_honorarios", "Contrato de honorários"
        DECLARACAO = "declaracao", "Declaração"
        ATOS_SOCIETARIOS = "atos_societarios", "Contrato social / atos societários"
        RENDA = "renda", "Comprovante de renda"
        PROVA = "prova", "Prova / documento do caso"
        PROCESSUAL = "processual", "Peça ou decisão do processo"
        OUTRO = "outro", "Outro"

    # O que o escritório costuma precisar de cada tipo de cliente.
    ESSENCIAIS = {
        "pf": (Categoria.IDENTIDADE, Categoria.CPF_CNPJ, Categoria.RESIDENCIA, Categoria.PROCURACAO, Categoria.CONTRATO_HONORARIOS),
        "pj": (Categoria.ATOS_SOCIETARIOS, Categoria.CPF_CNPJ, Categoria.PROCURACAO, Categoria.CONTRATO_HONORARIOS),
    }

    conta = models.ForeignKey(Conta, on_delete=models.CASCADE, related_name="anexos", verbose_name="Cliente")
    nome_arquivo = models.CharField("Arquivo", max_length=255)
    descricao = models.CharField("Descrição", max_length=255, blank=True, help_text="Ex.: RG, comprovante de residência.")
    categoria = models.CharField("Tipo de documento", max_length=30, choices=Categoria.choices, default=Categoria.OUTRO, db_index=True)
    processo = models.ForeignKey(
        "juridico.Processo", on_delete=models.SET_NULL, null=True, blank=True, related_name="documentos_cliente",
        verbose_name="Processo", help_text="Opcional: o processo a que o documento se refere.",
    )
    validade = models.DateField(
        "Válido até", null=True, blank=True, help_text="Para documentos que vencem (procuração, certidões, CNH…).",
    )
    content_type = models.CharField(max_length=100, default="application/octet-stream")
    tamanho = models.PositiveIntegerField(default=0)
    conteudo = models.BinaryField(editable=False)
    enviado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="anexos_enviados"
    )
    enviado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-enviado_em", "-pk"]
        verbose_name = "Anexo do cliente"
        verbose_name_plural = "Anexos dos clientes"

    def __str__(self):
        return self.descricao or self.nome_arquivo

    @property
    def dias_para_vencer(self):
        if not self.validade:
            return None
        return (self.validade - timezone.localdate()).days

    @property
    def situacao_validade(self):
        """"vencido", "a_vencer" (até 30 dias), "valido" ou "" quando não vence."""
        dias = self.dias_para_vencer
        if dias is None:
            return ""
        if dias < 0:
            return "vencido"
        return "a_vencer" if dias <= 30 else "valido"


class Proposta(models.Model):
    class CondicaoPagamento(models.TextChoices):
        A_VISTA = "a_vista", "À vista"
        TRINTA_DIAS = "30_dias", "30 dias"
        TRINTA_SIXENTA_NOVENTA = "30_60_90", "30/60/90"

    class Status(models.TextChoices):
        RASCUNHO = "rascunho", "Rascunho"
        ENVIADA = "enviada", "Enviada"
        GANHA = "ganha", "Ganha"
        PERDIDA = "perdida", "Perdida"

    conta = models.ForeignKey(
        Conta,
        on_delete=models.CASCADE,
        related_name="propostas",
    )
    valor_total = models.DecimalField(max_digits=12, decimal_places=2)
    condicao_pagamento = models.CharField(
        max_length=20,
        choices=CondicaoPagamento.choices,
        default=CondicaoPagamento.A_VISTA,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.RASCUNHO,
    )
    data_validade = models.DateField()

    class Meta:
        ordering = ["-data_validade"]
        verbose_name = "Proposta"
        verbose_name_plural = "Propostas"

    def __str__(self):
        return f"Proposta {self.pk} - {self.conta.nome}"


class LeadDistributionRule(models.Model):
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="regras_distribuicao_leads",
    )
    ativo = models.BooleanField(default=True)
    atribuicoes = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["atribuicoes", "pk"]
        verbose_name = "Regra de distribuição de leads"
        verbose_name_plural = "Regras de distribuição de leads"

    def __str__(self):
        return self.vendedor.get_full_name() or self.vendedor.username


class ConversaWhatsApp(models.Model):
    class Status(models.TextChoices):
        ATIVA = "ativa", "Ativa"
        AGUARDANDO_CLIENTE = "aguardando_cliente", "Aguardando cliente"
        AGUARDANDO_VENDEDOR = "aguardando_vendedor", "Aguardando atendente"
        ENCERRADA = "encerrada", "Encerrada"

    conta = models.ForeignKey(
        Conta,
        on_delete=models.CASCADE,
        related_name="conversas_whatsapp",
    )
    telefone = models.CharField(max_length=30, db_index=True)
    nome_contato = models.CharField("Nome no WhatsApp", max_length=255, blank=True)
    provider_conversation_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.ATIVA,
    )
    bot_ativo = models.BooleanField(
        "Bot respondendo",
        default=True,
        help_text="Desligado quando um atendente assume a conversa.",
    )
    bot_menu_enviado = models.BooleanField(
        "Menu do bot enviado",
        default=False,
        help_text="O bot já mandou as boas-vindas nesta sessão e espera o cliente escolher uma opção.",
    )
    bot_opcao = models.CharField("Opção escolhida no menu", max_length=10, blank=True)
    atendente = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversas_whatsapp",
    )
    nao_lidas = models.PositiveIntegerField(default=0)
    ultima_mensagem_em = models.DateTimeField(null=True, blank=True, db_index=True)
    ultima_entrada_em = models.DateTimeField(null=True, blank=True)
    ultima_mensagem_texto = models.CharField(max_length=255, blank=True)
    encerrada_em = models.DateTimeField("Encerrada em", null=True, blank=True)
    encerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Encerrada por",
    )
    iniciada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-ultima_mensagem_em", "-atualizada_em"]
        verbose_name = "Conversa WhatsApp"
        verbose_name_plural = "Conversas WhatsApp"

    def __str__(self):
        return f"{self.nome_exibicao} - {self.get_status_display()}"

    @property
    def nome_exibicao(self):
        if self.conta_id and not self.conta.nome.startswith("Lead WhatsApp"):
            return self.conta.nome
        return self.nome_contato or self.telefone

    @property
    def janela_aberta(self):
        # Pelo celular conectado (QR code) não existe a janela de 24 h da API oficial.
        if conectado_por_qrcode():
            return True
        return bool(
            self.ultima_entrada_em
            and timezone.now() - self.ultima_entrada_em < JANELA_ATENDIMENTO
        )

    @property
    def janela_expira_em(self):
        if not self.ultima_entrada_em or conectado_por_qrcode():
            return None
        return self.ultima_entrada_em + JANELA_ATENDIMENTO


class MensagemWhatsApp(models.Model):
    class Direcao(models.TextChoices):
        ENTRADA = "entrada", "Entrada"
        SAIDA = "saida", "Saída"

    class Tipo(models.TextChoices):
        TEXTO = "text", "Texto"
        IMAGEM = "image", "Imagem"
        AUDIO = "audio", "Áudio"
        VIDEO = "video", "Vídeo"
        DOCUMENTO = "document", "Documento"
        FIGURINHA = "sticker", "Figurinha"
        LOCALIZACAO = "location", "Localização"
        CONTATO = "contacts", "Contato"
        BOTAO = "interactive", "Resposta de botão"
        REACAO = "reaction", "Reação"
        MODELO = "template", "Modelo"
        OUTRO = "unsupported", "Não suportado"
        LIGACAO = "call", "Ligação"
        EVENTO = "event", "Registro do atendimento"

    class Status(models.TextChoices):
        RECEBIDA = "recebida", "Recebida"
        PENDENTE = "pendente", "Enviando"
        ENVIADA = "enviada", "Enviada"
        ENTREGUE = "entregue", "Entregue"
        LIDA = "lida", "Lida"
        FALHOU = "falhou", "Falhou"

    conversa = models.ForeignKey(
        ConversaWhatsApp,
        on_delete=models.CASCADE,
        related_name="mensagens",
    )
    provider_message_id = models.CharField(max_length=255, blank=True, db_index=True)
    direcao = models.CharField(max_length=10, choices=Direcao.choices)
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.TEXTO)
    texto = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RECEBIDA)
    erro = models.CharField(max_length=500, blank=True)
    gerada_por_ia = models.BooleanField(default=False)
    enviada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mensagens_whatsapp",
    )
    midia_id = models.CharField(max_length=255, blank=True)
    midia_mime = models.CharField(max_length=100, blank=True)
    midia_nome = models.CharField(max_length=255, blank=True)
    dados_provedor = models.JSONField(default=dict, blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["criada_em", "pk"]
        verbose_name = "Mensagem WhatsApp"
        verbose_name_plural = "Mensagens WhatsApp"

    @property
    def tem_midia(self):
        return bool(self.midia_id)

    @property
    def e_imagem(self):
        return self.tipo in (self.Tipo.IMAGEM, self.Tipo.FIGURINHA)

    @property
    def e_registro(self):
        """Ligações e registros do atendimento (encerrada, reaberta): não são mensagens do WhatsApp."""
        return self.tipo in (self.Tipo.LIGACAO, self.Tipo.EVENTO)


class LigacaoWhatsApp(models.Model):
    """Ligação de voz pelo WhatsApp.

    Pelo celular conectado por QR code o ERP só fica sabendo da ligação (tocando, atendida no
    celular, perdida): a voz não passa pelo ERP. Pela API oficial da Meta (com as ligações
    ligadas na configuração) o ERP atende e liga direto pelo navegador.
    """

    class Provedor(models.TextChoices):
        QRCODE = "qrcode", "Celular conectado (QR code)"
        META = "meta", "API oficial da Meta"
        MANUAL = "manual", "Registrada pela equipe"

    class Direcao(models.TextChoices):
        ENTRADA = "entrada", "Recebida"
        SAIDA = "saida", "Feita"

    class Status(models.TextChoices):
        TOCANDO = "tocando", "Tocando"
        EM_ANDAMENTO = "em_andamento", "Em andamento"
        ATENDIDA = "atendida", "Atendida"
        PERDIDA = "perdida", "Perdida"
        RECUSADA = "recusada", "Recusada"
        SEM_RESPOSTA = "sem_resposta", "Não atendida pelo cliente"
        FALHOU = "falhou", "Não completada"

    conversa = models.ForeignKey(ConversaWhatsApp, on_delete=models.CASCADE, related_name="ligacoes")
    mensagem = models.OneToOneField(
        MensagemWhatsApp,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ligacao",
    )
    provider_call_id = models.CharField(max_length=255, blank=True, db_index=True)
    provedor = models.CharField(max_length=10, choices=Provedor.choices, default=Provedor.QRCODE)
    direcao = models.CharField(max_length=10, choices=Direcao.choices, default=Direcao.ENTRADA)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TOCANDO)
    video = models.BooleanField(default=False)
    atendente = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ligacoes_whatsapp",
    )
    iniciada_em = models.DateTimeField(default=timezone.now)
    atendida_em = models.DateTimeField(null=True, blank=True)
    encerrada_em = models.DateTimeField(null=True, blank=True)
    duracao_segundos = models.PositiveIntegerField(null=True, blank=True)
    anotacao = models.TextField("Anotação", blank=True)
    dados_provedor = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-iniciada_em", "-pk"]
        verbose_name = "Ligação WhatsApp"
        verbose_name_plural = "Ligações WhatsApp"

    def __str__(self):
        return f"{self.descricao} - {self.conversa.nome_exibicao}"

    @property
    def finalizada(self):
        return self.status not in (self.Status.TOCANDO, self.Status.EM_ANDAMENTO)

    @property
    def duracao_texto(self):
        if not self.duracao_segundos:
            return ""
        minutos, segundos = divmod(self.duracao_segundos, 60)
        if not minutos:
            return f"{segundos} s"
        return f"{minutos} min {segundos:02d} s" if segundos else f"{minutos} min"

    @property
    def descricao(self):
        tipo = "Ligação de vídeo" if self.video else "Ligação"
        entrada = self.direcao == self.Direcao.ENTRADA
        textos = {
            self.Status.TOCANDO: f"{tipo} tocando",
            self.Status.EM_ANDAMENTO: f"{tipo} em andamento",
            self.Status.ATENDIDA: f"{tipo} recebida" if entrada else f"{tipo} feita",
            self.Status.PERDIDA: f"{tipo} perdida",
            self.Status.RECUSADA: f"{tipo} recusada" if entrada else "O cliente recusou a ligação",
            self.Status.SEM_RESPOSTA: "O cliente não atendeu",
            self.Status.FALHOU: f"{tipo} não completada",
        }
        texto = textos.get(self.status, tipo)
        if self.status == self.Status.ATENDIDA and self.duracao_texto:
            texto += f" · {self.duracao_texto}"
        return texto


def _novo_verify_token():
    return secrets.token_urlsafe(24)


CACHE_PROVEDOR = "whatsapp-conectado-por-qrcode"


def conectado_por_qrcode():
    """True quando o WhatsApp ativo é o celular conectado por QR code (guardado 30 s em cache)."""
    from django.core.cache import cache

    valor = cache.get(CACHE_PROVEDOR)
    if valor is None:
        valor = WhatsAppConfiguration.objects.filter(
            provedor=WhatsAppConfiguration.Provedor.QRCODE, is_active=True
        ).exists()
        cache.set(CACHE_PROVEDOR, valor, 30)
    return valor


class WhatsAppConfiguration(models.Model):
    """Número de WhatsApp do escritório: API oficial da Meta ou celular conectado por QR code.

    Existe no máximo um registro.
    """

    class Provedor(models.TextChoices):
        QRCODE = "qrcode", "Celular conectado por QR code"
        META = "meta", "API oficial da Meta (WhatsApp Cloud API)"

    provedor = models.CharField(
        "Forma de conexão", max_length=10, choices=Provedor.choices, default=Provedor.META
    )
    gateway_url = models.URLField(
        "Endereço do serviço de QR code",
        blank=True,
        help_text="Ex.: https://erp-vity-adv.benitessilva.com/wa-gateway (o serviço da pasta deploy/whatsapp-qr).",
    )
    gateway_token_encrypted = models.BinaryField(editable=False, default=bytes)
    gateway_token_hint = models.CharField(max_length=8, blank=True, editable=False)
    phone_number_id = models.CharField(
        "ID do número de telefone",
        max_length=40,
        blank=True,
        help_text="Meta for Developers → WhatsApp → Configuração da API → ID do número de telefone.",
    )
    business_account_id = models.CharField(
        "ID da conta do WhatsApp Business",
        max_length=40,
        blank=True,
        help_text="Opcional. Permite listar os modelos aprovados para iniciar conversas.",
    )
    access_token_encrypted = models.BinaryField(editable=False, default=bytes)
    access_token_hint = models.CharField(max_length=8, blank=True, editable=False)
    app_secret_encrypted = models.BinaryField(editable=False, default=bytes)
    verify_token = models.CharField(
        "Token de verificação do webhook",
        max_length=100,
        default=_novo_verify_token,
    )
    is_active = models.BooleanField("Integração ativa", default=True)
    ligacoes_no_erp = models.BooleanField(
        "Atender e fazer ligações pelo ERP",
        default=False,
        help_text="Só pela API oficial da Meta, com as ligações ativadas no número (WhatsApp Business Calling). "
        "Pelo QR code o ERP avisa as ligações e registra no histórico, mas a voz fica no celular.",
    )
    bot_enabled = models.BooleanField("Bot de atendimento ligado", default=True)
    bot_instructions = models.TextField(
        "Instruções para o bot",
        blank=True,
        help_text=(
            "Informações que o bot pode usar: áreas de atuação, endereço, horário, "
            "documentos que o cliente deve separar, etc."
        ),
    )
    welcome_message = models.TextField(
        "Mensagem de boas-vindas",
        default=(
            "Olá! Obrigado por falar com o nosso escritório. Para agilizar, conte em poucas "
            "palavras como podemos ajudar e informe seu nome. Um atendente vai continuar "
            "por aqui."
        ),
        help_text="Usada quando a IA não está ligada: é enviada na primeira mensagem do cliente.",
    )
    handoff_message = models.TextField(
        "Mensagem ao transferir para atendente",
        default="Certo! Vou passar sua conversa para um atendente da equipe. Em instantes alguém responde por aqui.",
    )
    handoff_keywords = models.CharField(
        "Palavras que chamam um atendente",
        max_length=255,
        default="atendente, humano, pessoa, falar com advogado",
        help_text=(
            "Separadas por vírgula. Quando o cliente escreve uma delas, o bot para e chama a equipe. "
            "Não vale quando o menu numerado está configurado."
        ),
    )
    menu_transfer_options = models.CharField(
        "Opções do menu que chamam um atendente",
        max_length=50,
        blank=True,
        help_text=(
            "Números do menu das boas-vindas, separados por vírgula (ex.: 4, 5). Preenchido, o bot só "
            "transfere para a equipe quando o cliente escolhe uma dessas opções; qualquer outra "
            "mensagem antes de escolher reenvia o menu."
        ),
    )
    bot_inactivity_minutes = models.PositiveIntegerField(
        "Reiniciar o atendimento após (minutos sem mensagem do cliente)",
        default=10,
        help_text="Passado esse tempo sem o cliente escrever, a próxima mensagem dele recebe as boas-vindas de novo. 0 desliga.",
    )
    display_phone_number = models.CharField(max_length=30, blank=True, editable=False)
    verified_name = models.CharField(max_length=255, blank=True, editable=False)
    last_test_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_test_ok = models.BooleanField(default=False, editable=False)
    last_test_message = models.CharField(max_length=500, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Conexão WhatsApp"
        verbose_name_plural = "Conexão WhatsApp"

    def __str__(self):
        return self.display_phone_number or (f"Número {self.phone_number_id}" if self.phone_number_id else "WhatsApp")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from django.core.cache import cache

        cache.delete(CACHE_PROVEDOR)

    def delete(self, *args, **kwargs):
        resultado = super().delete(*args, **kwargs)
        from django.core.cache import cache

        cache.delete(CACHE_PROVEDOR)
        return resultado

    @property
    def por_qrcode(self):
        return self.provedor == self.Provedor.QRCODE

    @property
    def has_gateway_token(self):
        return bool(self.gateway_token_encrypted)

    @property
    def has_access_token(self):
        return bool(self.access_token_encrypted)

    @property
    def has_app_secret(self):
        return bool(self.app_secret_encrypted)

    def menu_options_transfer(self):
        return {o.strip().rstrip(".)") for o in self.menu_transfer_options.split(",") if o.strip()}

    def handoff_terms(self):
        return [t.strip().lower() for t in self.handoff_keywords.split(",") if t.strip()]


class FollowUp(models.Model):
    class Canal(models.TextChoices):
        WHATSAPP = "whatsapp", "WhatsApp"
        EMAIL = "email", "E-mail"
        TELEFONE = "telefone", "Telefone"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        CONCLUIDO = "concluido", "Concluído"
        CANCELADO = "cancelado", "Cancelado"

    conta = models.ForeignKey(
        Conta,
        on_delete=models.CASCADE,
        related_name="followups",
    )
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="followups_responsavel",
    )
    canal = models.CharField(max_length=20, choices=Canal.choices, default=Canal.WHATSAPP)
    agendamento = models.DateTimeField()
    assunto = models.CharField(max_length=255)
    notas = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDENTE)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["agendamento"]
        verbose_name = "Follow-up"
        verbose_name_plural = "Follow-ups"


class AvisosWhatsAppConfig(models.Model):
    """Configuração (única) dos avisos automáticos aos clientes pelo WhatsApp.

    Os textos vazios usam o padrão de crm/avisos.py. Os limites de envio existem para o número
    não parecer disparo em massa: poucas mensagens por dia, espaçadas e só em horário comercial.
    """

    ativo = models.BooleanField("Avisos ligados", default=False)
    revisar_antes = models.BooleanField(
        "Revisar antes de enviar",
        default=True,
        help_text="Os avisos ficam aguardando alguém aprovar em Atendimento WhatsApp → Avisos.",
    )
    limite_diario = models.PositiveSmallIntegerField("Limite de avisos por dia", default=30)
    intervalo_segundos = models.PositiveSmallIntegerField("Intervalo mínimo entre envios (segundos)", default=60)
    hora_inicio = models.PositiveSmallIntegerField("Enviar a partir de (hora)", default=9)
    hora_fim = models.PositiveSmallIntegerField("Enviar até (hora)", default=18)

    audiencia_ativo = models.BooleanField("Lembrete de audiência e atendimento", default=True)
    audiencia_dias = models.PositiveSmallIntegerField("Dias de antecedência", default=1)
    audiencia_texto = models.TextField("Mensagem", blank=True, default="")
    andamento_ativo = models.BooleanField("Nova movimentação no processo", default=False)
    andamento_texto = models.TextField("Mensagem", blank=True, default="")
    documento_ativo = models.BooleanField("Documento perto de vencer", default=True)
    documento_dias = models.PositiveSmallIntegerField("Dias de antecedência", default=15)
    documento_texto = models.TextField("Mensagem", blank=True, default="")
    parcela_ativo = models.BooleanField("Parcela perto de vencer", default=False)
    parcela_dias = models.PositiveSmallIntegerField("Dias de antecedência", default=3)
    parcela_texto = models.TextField("Mensagem", blank=True, default="")

    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Configuração dos avisos pelo WhatsApp"
        verbose_name_plural = "Configuração dos avisos pelo WhatsApp"

    def __str__(self):
        return "Avisos pelo WhatsApp"

    @classmethod
    def atual(cls):
        return cls.objects.order_by("pk").first() or cls()

    @staticmethod
    def _campo(tipo, sufixo):
        return f"{getattr(tipo, 'value', tipo)}_{sufixo}"

    def tipo_ativo(self, tipo):
        return bool(getattr(self, self._campo(tipo, "ativo"), False))

    def dias(self, tipo):
        return getattr(self, self._campo(tipo, "dias"), 0)

    def texto(self, tipo):
        return (getattr(self, self._campo(tipo, "texto"), "") or "").strip()


class AvisoWhatsApp(models.Model):
    """Um aviso gerado para um cliente. A `chave` impede mandar o mesmo aviso duas vezes."""

    class Tipo(models.TextChoices):
        AUDIENCIA = "audiencia", "Lembrete de audiência"
        ANDAMENTO = "andamento", "Movimentação no processo"
        DOCUMENTO = "documento", "Documento perto de vencer"
        PARCELA = "parcela", "Parcela perto de vencer"

    class Status(models.TextChoices):
        REVISAO = "revisao", "Aguardando revisão"
        FILA = "fila", "Na fila"
        ENVIADO = "enviado", "Enviado"
        ERRO = "erro", "Erro"
        CANCELADO = "cancelado", "Cancelado"

    conta = models.ForeignKey(Conta, on_delete=models.CASCADE, related_name="avisos_whatsapp", verbose_name="Cliente")
    tipo = models.CharField("Tipo", max_length=20, choices=Tipo.choices)
    chave = models.CharField(max_length=120, unique=True)
    referencia_id = models.PositiveIntegerField(null=True, blank=True)
    texto = models.TextField("Mensagem")
    status = models.CharField("Situação", max_length=12, choices=Status.choices, default=Status.FILA, db_index=True)
    conversa = models.ForeignKey(
        ConversaWhatsApp, on_delete=models.SET_NULL, null=True, blank=True, related_name="avisos"
    )
    erro = models.CharField(max_length=500, blank=True, default="")
    criado_em = models.DateTimeField(auto_now_add=True)
    enviado_em = models.DateTimeField(null=True, blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="avisos_whatsapp_revisados",
    )

    class Meta:
        ordering = ["-criado_em", "-pk"]
        verbose_name = "Aviso pelo WhatsApp"
        verbose_name_plural = "Avisos pelo WhatsApp"

    def __str__(self):
        return f"{self.get_tipo_display()} — {self.conta}"
