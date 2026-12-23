import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Ligações pelo WhatsApp e histórico das conversas encerradas. Só cria tabelas e campos
    novos: nenhum dado existente é alterado."""

    dependencies = [
        ("crm", "0010_avisos_whatsapp"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="conversawhatsapp",
            name="encerrada_em",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Encerrada em"),
        ),
        migrations.AddField(
            model_name="conversawhatsapp",
            name="encerrada_por",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
                verbose_name="Encerrada por",
            ),
        ),
        migrations.AlterField(
            model_name="mensagemwhatsapp",
            name="tipo",
            field=models.CharField(
                choices=[
                    ("text", "Texto"),
                    ("image", "Imagem"),
                    ("audio", "Áudio"),
                    ("video", "Vídeo"),
                    ("document", "Documento"),
                    ("sticker", "Figurinha"),
                    ("location", "Localização"),
                    ("contacts", "Contato"),
                    ("interactive", "Resposta de botão"),
                    ("reaction", "Reação"),
                    ("template", "Modelo"),
                    ("unsupported", "Não suportado"),
                    ("call", "Ligação"),
                    ("event", "Registro do atendimento"),
                ],
                default="text",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="whatsappconfiguration",
            name="ligacoes_no_erp",
            field=models.BooleanField(
                default=False,
                help_text="Só pela API oficial da Meta, com as ligações ativadas no número (WhatsApp Business Calling). "
                "Pelo QR code o ERP avisa as ligações e registra no histórico, mas a voz fica no celular.",
                verbose_name="Atender e fazer ligações pelo ERP",
            ),
        ),
        migrations.CreateModel(
            name="LigacaoWhatsApp",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider_call_id", models.CharField(blank=True, db_index=True, max_length=255)),
                (
                    "provedor",
                    models.CharField(
                        choices=[
                            ("qrcode", "Celular conectado (QR code)"),
                            ("meta", "API oficial da Meta"),
                            ("manual", "Registrada pela equipe"),
                        ],
                        default="qrcode",
                        max_length=10,
                    ),
                ),
                (
                    "direcao",
                    models.CharField(
                        choices=[("entrada", "Recebida"), ("saida", "Feita")], default="entrada", max_length=10
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("tocando", "Tocando"),
                            ("em_andamento", "Em andamento"),
                            ("atendida", "Atendida"),
                            ("perdida", "Perdida"),
                            ("recusada", "Recusada"),
                            ("sem_resposta", "Não atendida pelo cliente"),
                            ("falhou", "Não completada"),
                        ],
                        default="tocando",
                        max_length=20,
                    ),
                ),
                ("video", models.BooleanField(default=False)),
                ("iniciada_em", models.DateTimeField(default=django.utils.timezone.now)),
                ("atendida_em", models.DateTimeField(blank=True, null=True)),
                ("encerrada_em", models.DateTimeField(blank=True, null=True)),
                ("duracao_segundos", models.PositiveIntegerField(blank=True, null=True)),
                ("anotacao", models.TextField(blank=True, verbose_name="Anotação")),
                ("dados_provedor", models.JSONField(blank=True, default=dict)),
                (
                    "atendente",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="ligacoes_whatsapp",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "conversa",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="ligacoes",
                        to="crm.conversawhatsapp",
                    ),
                ),
                (
                    "mensagem",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="ligacao",
                        to="crm.mensagemwhatsapp",
                    ),
                ),
            ],
            options={
                "verbose_name": "Ligação WhatsApp",
                "verbose_name_plural": "Ligações WhatsApp",
                "ordering": ["-iniciada_em", "-pk"],
            },
        ),
    ]
