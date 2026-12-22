from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models


class ERPUserBootstrap(models.Model):
    name = models.CharField(max_length=50, unique=True)
    completed_at = models.DateTimeField(auto_now_add=True)


class ERPAdminPasswordReset(models.Model):
    token_hash = models.CharField(max_length=64, unique=True)
    completed_at = models.DateTimeField(auto_now_add=True)


class CompanyProfile(models.Model):
    class TaxRegime(models.TextChoices):
        MEI = "mei", "MEI"
        SIMPLES = "simples", "Simples Nacional"
        PRESUMIDO = "presumido", "Lucro Presumido"
        REAL = "real", "Lucro Real"

    legal_name = models.CharField("Razão social", max_length=255)
    trade_name = models.CharField("Nome fantasia", max_length=255, blank=True)
    cnpj = models.CharField(
        "CNPJ",
        max_length=18,
        unique=True,
        validators=[
            RegexValidator(
                r"^[A-Za-z0-9]{12}\d{2}$",
                "Informe o CNPJ com 14 caracteres, sem pontuação.",
            )
        ],
        help_text="Informe os 14 caracteres sem pontuação; aceita o novo padrão alfanumérico.",
    )
    municipal_registration = models.CharField(
        "Inscrição municipal",
        max_length=40,
        blank=True,
    )
    state_registration = models.CharField(
        "Inscrição estadual",
        max_length=40,
        blank=True,
    )
    tax_regime = models.CharField(
        "Regime tributário",
        max_length=20,
        choices=TaxRegime.choices,
        default=TaxRegime.MEI,
    )
    cnae = models.CharField("CNAE principal", max_length=10, blank=True)
    postal_code = models.CharField("CEP", max_length=9, blank=True)
    street = models.CharField("Logradouro", max_length=255, blank=True)
    street_number = models.CharField("Número", max_length=20, blank=True)
    address_complement = models.CharField("Complemento", max_length=100, blank=True)
    neighborhood = models.CharField("Bairro", max_length=100, blank=True)
    city = models.CharField("Município", max_length=100, default="Rio de Janeiro")
    state = models.CharField("UF", max_length=2, default="RJ")
    phone = models.CharField("Telefone", max_length=30, blank=True)
    email = models.EmailField("E-mail da empresa", blank=True)
    # O logo fica no banco: assim entra no backup junto com o resto dos dados.
    logo_data = models.BinaryField("Logo", editable=False, default=bytes)
    logo_content_type = models.CharField(max_length=30, blank=True, editable=False)
    primary_color = models.CharField(
        "Cor principal",
        max_length=7,
        default="#0B7A83",
        validators=[
            RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Informe uma cor hexadecimal.")
        ],
    )
    sidebar_color = models.CharField(
        "Cor do menu lateral",
        max_length=7,
        default="#0D3B45",
        validators=[
            RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Informe uma cor hexadecimal.")
        ],
    )
    accent_color = models.CharField(
        "Cor de destaque",
        max_length=7,
        default="#F08A4B",
        validators=[RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Informe uma cor hexadecimal.")],
    )
    class HeadingFont(models.TextChoices):
        PADRAO = "padrao", "Padrão do sistema (Manrope)"
        CINZEL = "cinzel", "Clássica (Cinzel)"

    heading_font = models.CharField(
        "Fonte dos títulos",
        max_length=20,
        choices=HeadingFont.choices,
        default=HeadingFont.PADRAO,
        help_text="Usada nos títulos das páginas e painéis e no nome da empresa no menu.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Cadastro da empresa"
        verbose_name_plural = "Cadastro da empresa"

    def __str__(self):
        return self.trade_name or self.legal_name

    @property
    def has_logo(self):
        return bool(self.logo_content_type)


class SMTPConfiguration(models.Model):
    host = models.CharField("Servidor SMTP", max_length=255)
    port = models.PositiveIntegerField("Porta", default=587)
    username = models.CharField("Usuário SMTP", max_length=255)
    password_encrypted = models.BinaryField(
        "Senha SMTP criptografada",
        editable=False,
        default=bytes,
    )
    from_email = models.EmailField("E-mail remetente")
    use_tls = models.BooleanField("Usar TLS", default=True)
    use_ssl = models.BooleanField("Usar SSL", default=False)
    timeout = models.PositiveIntegerField("Timeout (segundos)", default=10)
    is_active = models.BooleanField("Ativa", default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Configuração SMTP"
        verbose_name_plural = "Configuração SMTP"

    def __str__(self):
        return f"{self.from_email} via {self.host}"


class A1Certificate(models.Model):
    encrypted_file = models.BinaryField(
        "Certificado criptografado",
        editable=False,
        default=bytes,
    )
    encrypted_password = models.BinaryField(
        "Senha criptografada",
        editable=False,
        default=bytes,
    )
    original_filename = models.CharField(max_length=255, editable=False)
    serial_number = models.CharField(max_length=100, editable=False)
    valid_until = models.DateTimeField("Válido até", editable=False)
    uploaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Certificado digital A1"
        verbose_name_plural = "Certificado digital A1"

    def __str__(self):
        return f"Certificado A1 válido até {self.valid_until:%d/%m/%Y}"


class AIConfiguration(models.Model):
    """Conta de IA conectada ao ERP. Existe no máximo um registro."""

    class Provider(models.TextChoices):
        ANTHROPIC = "anthropic", "Claude (Anthropic)"
        OPENAI = "openai", "OpenAI (ChatGPT)"
        GEMINI = "gemini", "Google Gemini"

    provider = models.CharField(
        "Provedor",
        max_length=20,
        choices=Provider.choices,
        default=Provider.ANTHROPIC,
    )
    model = models.CharField("Modelo", max_length=100)
    api_key_encrypted = models.BinaryField(
        "Chave de API criptografada",
        editable=False,
        default=bytes,
    )
    api_key_hint = models.CharField(max_length=12, blank=True, editable=False)
    is_active = models.BooleanField("IA ativa", default=True)
    monthly_token_limit = models.PositiveIntegerField(
        "Limite mensal de tokens",
        default=0,
        help_text="0 = sem limite. Ao atingir o limite, a IA fica pausada até o mês seguinte.",
    )
    enable_publications = models.BooleanField("Analisar publicações", default=True)
    enable_case_summary = models.BooleanField("Resumo de processos", default=True)
    enable_assistant = models.BooleanField("Assistente jurídico", default=True)
    enable_drafts = models.BooleanField("Criação de peças", default=True)
    enable_whatsapp = models.BooleanField("Atendimento inicial no WhatsApp", default=False)
    enable_support = models.BooleanField("Suporte do sistema (vity.IA)", default=True)
    last_test_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_test_ok = models.BooleanField(default=False, editable=False)
    last_test_message = models.CharField(max_length=500, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Conexão de IA"
        verbose_name_plural = "Conexão de IA"

    def __str__(self):
        return f"{self.get_provider_display()} · {self.model}"

    @property
    def has_api_key(self):
        return bool(self.api_key_encrypted)


class AIUsageLog(models.Model):
    class Feature(models.TextChoices):
        PUBLICATION = "publicacao", "Análise de publicação"
        CASE_SUMMARY = "resumo_processo", "Resumo de processo"
        ASSISTANT = "assistente", "Assistente jurídico"
        DRAFT = "peca", "Criação de peça"
        WHATSAPP = "whatsapp", "Atendimento WhatsApp"
        SUPPORT = "suporte", "Suporte do sistema"
        TEST = "teste", "Teste de conexão"

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_usage",
    )
    feature = models.CharField(max_length=30, choices=Feature.choices)
    provider = models.CharField(max_length=20)
    model = models.CharField(max_length=100)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    success = models.BooleanField(default=True)
    error_message = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Uso de IA"
        verbose_name_plural = "Uso de IA"

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


class ArtigoAjuda(models.Model):
    """Artigo da base de conhecimento escrito pelo escritório (somado aos artigos padrão do sistema)."""

    titulo = models.CharField("Título", max_length=150)
    texto = models.TextField("Texto", help_text="Explique o passo a passo com os nomes dos menus e botões.")
    palavras = models.CharField("Palavras-chave", max_length=255, blank=True, help_text="Ajudam a busca. Ex.: boleto pagar banco.")
    ativo = models.BooleanField("Publicado", default=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["titulo"]
        verbose_name = "Artigo da base de conhecimento"
        verbose_name_plural = "Base de conhecimento"

    def __str__(self):
        return self.titulo


class ChamadoSuporte(models.Model):
    """Pedido de atendimento humano, aberto quando a vity.IA não resolve a dúvida."""

    class Status(models.TextChoices):
        ABERTO = "aberto", "Aberto"
        EM_ATENDIMENTO = "em_atendimento", "Em atendimento"
        RESOLVIDO = "resolvido", "Resolvido"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chamados_suporte", verbose_name="Usuário"
    )
    assunto = models.CharField("Assunto", max_length=255)
    descricao = models.TextField("O que aconteceu", blank=True)
    conversa = models.TextField("Conversa com a vity.IA", blank=True, editable=False)
    pagina = models.CharField("Tela", max_length=120, blank=True)
    status = models.CharField("Status", max_length=20, choices=Status.choices, default=Status.ABERTO)
    resposta = models.TextField("Resposta do suporte", blank=True)
    respondido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="chamados_respondidos"
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]
        verbose_name = "Chamado de suporte"
        verbose_name_plural = "Chamados de suporte"

    def __str__(self):
        return f"#{self.pk} {self.assunto}"


class IntegracaoAPI(models.Model):
    """Chave e opções de um serviço externo, configuradas em Administração → Integrações e APIs."""

    class Servico(models.TextChoices):
        AUTENTIQUE = "autentique", "Autentique (assinatura eletrônica)"
        DATAJUD = "datajud", "DataJud – CNJ (andamento dos processos)"
        DJEN = "djen", "DJEN – ponto de acesso no Brasil (busca por OAB)"

    servico = models.CharField("Serviço", max_length=20, choices=Servico.choices, unique=True)
    chave_encrypted = models.BinaryField(editable=False, default=bytes)
    chave_hint = models.CharField(max_length=8, blank=True, editable=False)
    endereco = models.URLField("Endereço (URL)", max_length=500, blank=True)
    webhook_token = models.CharField(max_length=64, blank=True, editable=False)
    ativa = models.BooleanField("Ativa", default=True)
    ultimo_teste_em = models.DateTimeField(null=True, blank=True, editable=False)
    ultimo_teste_ok = models.BooleanField(default=False, editable=False)
    ultimo_teste_mensagem = models.CharField(max_length=500, blank=True, editable=False)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Integração (API)"
        verbose_name_plural = "Integrações (APIs)"

    def __str__(self):
        return self.get_servico_display()

    @property
    def tem_chave(self):
        return bool(self.chave_encrypted)

    def chave(self):
        from .secure_storage import decrypt_text

        return decrypt_text(self.chave_encrypted) if self.chave_encrypted else ""

    def definir_chave(self, valor):
        import secrets

        from .secure_storage import encrypt_text

        self.chave_encrypted = encrypt_text(valor)
        self.chave_hint = valor[-4:]
        if not self.webhook_token:
            self.webhook_token = secrets.token_urlsafe(32)


def integracao(servico):
    """Configuração ativa de um serviço, ou None."""
    return IntegracaoAPI.objects.filter(servico=servico, ativa=True).first()


class TrocaSenhaObrigatoria(models.Model):
    """Marca o usuário que precisa trocar a senha no próximo acesso.

    Criada quando o administrador cadastra o usuário ou redefine a senha dele;
    apagada quando o próprio usuário escolhe a nova senha.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="troca_senha_obrigatoria",
    )
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Troca de senha obrigatória"
        verbose_name_plural = "Trocas de senha obrigatórias"

    def __str__(self):
        return self.user.get_username()


def exigir_troca_de_senha(user):
    TrocaSenhaObrigatoria.objects.get_or_create(user=user)


def precisa_trocar_senha(user):
    return TrocaSenhaObrigatoria.objects.filter(user=user).exists()
