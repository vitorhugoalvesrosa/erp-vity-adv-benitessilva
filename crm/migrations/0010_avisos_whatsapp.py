import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Avisos automáticos aos clientes pelo WhatsApp. Só cria tabelas e campos novos:
    nenhum dado existente é alterado, e ninguém recebe aviso sem autorização no cadastro."""

    dependencies = [
        ("crm", "0009_gateway_url_help_text"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="conta",
            name="aceita_avisos_whatsapp",
            field=models.BooleanField(
                default=False,
                help_text="O cliente autorizou receber avisos do escritório pelo WhatsApp (audiências, documentos, "
                "parcelas). Ele pode cancelar a qualquer momento respondendo SAIR.",
                verbose_name="Aceita avisos pelo WhatsApp",
            ),
        ),
        migrations.AddField(
            model_name="conta",
            name="aceita_avisos_whatsapp_em",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.CreateModel(
            name="AvisosWhatsAppConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ativo", models.BooleanField(default=False, verbose_name="Avisos ligados")),
                (
                    "revisar_antes",
                    models.BooleanField(
                        default=True,
                        help_text="Os avisos ficam aguardando alguém aprovar em Atendimento WhatsApp → Avisos.",
                        verbose_name="Revisar antes de enviar",
                    ),
                ),
                ("limite_diario", models.PositiveSmallIntegerField(default=30, verbose_name="Limite de avisos por dia")),
                (
                    "intervalo_segundos",
                    models.PositiveSmallIntegerField(default=60, verbose_name="Intervalo mínimo entre envios (segundos)"),
                ),
                ("hora_inicio", models.PositiveSmallIntegerField(default=9, verbose_name="Enviar a partir de (hora)")),
                ("hora_fim", models.PositiveSmallIntegerField(default=18, verbose_name="Enviar até (hora)")),
                ("audiencia_ativo", models.BooleanField(default=True, verbose_name="Lembrete de audiência e atendimento")),
                ("audiencia_dias", models.PositiveSmallIntegerField(default=1, verbose_name="Dias de antecedência")),
                ("audiencia_texto", models.TextField(blank=True, default="", verbose_name="Mensagem")),
                ("andamento_ativo", models.BooleanField(default=False, verbose_name="Nova movimentação no processo")),
                ("andamento_texto", models.TextField(blank=True, default="", verbose_name="Mensagem")),
                ("documento_ativo", models.BooleanField(default=True, verbose_name="Documento perto de vencer")),
                ("documento_dias", models.PositiveSmallIntegerField(default=15, verbose_name="Dias de antecedência")),
                ("documento_texto", models.TextField(blank=True, default="", verbose_name="Mensagem")),
                ("parcela_ativo", models.BooleanField(default=False, verbose_name="Parcela perto de vencer")),
                ("parcela_dias", models.PositiveSmallIntegerField(default=3, verbose_name="Dias de antecedência")),
                ("parcela_texto", models.TextField(blank=True, default="", verbose_name="Mensagem")),
                ("atualizado_em", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Configuração dos avisos pelo WhatsApp",
                "verbose_name_plural": "Configuração dos avisos pelo WhatsApp",
            },
        ),
        migrations.CreateModel(
            name="AvisoWhatsApp",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "tipo",
                    models.CharField(
                        choices=[
                            ("audiencia", "Lembrete de audiência"),
                            ("andamento", "Movimentação no processo"),
                            ("documento", "Documento perto de vencer"),
                            ("parcela", "Parcela perto de vencer"),
                        ],
                        max_length=20,
                        verbose_name="Tipo",
                    ),
                ),
                ("chave", models.CharField(max_length=120, unique=True)),
                ("referencia_id", models.PositiveIntegerField(blank=True, null=True)),
                ("texto", models.TextField(verbose_name="Mensagem")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("revisao", "Aguardando revisão"),
                            ("fila", "Na fila"),
                            ("enviado", "Enviado"),
                            ("erro", "Erro"),
                            ("cancelado", "Cancelado"),
                        ],
                        db_index=True,
                        default="fila",
                        max_length=12,
                        verbose_name="Situação",
                    ),
                ),
                ("erro", models.CharField(blank=True, default="", max_length=500)),
                ("criado_em", models.DateTimeField(auto_now_add=True)),
                ("enviado_em", models.DateTimeField(blank=True, null=True)),
                (
                    "conta",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="avisos_whatsapp",
                        to="crm.conta",
                        verbose_name="Cliente",
                    ),
                ),
                (
                    "conversa",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="avisos",
                        to="crm.conversawhatsapp",
                    ),
                ),
                (
                    "revisado_por",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="avisos_whatsapp_revisados",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Aviso pelo WhatsApp",
                "verbose_name_plural": "Avisos pelo WhatsApp",
                "ordering": ["-criado_em", "-pk"],
            },
        ),
    ]
