from django.db import migrations, models


def menu_do_escritorio(apps, schema_editor):
    # O menu de boas-vindas em uso já é numerado: 4 (horário/localização) e 5 (recepção) chamam a equipe.
    WhatsAppConfiguration = apps.get_model("crm", "WhatsAppConfiguration")
    WhatsAppConfiguration.objects.filter(menu_transfer_options="").update(menu_transfer_options="4, 5")


class Migration(migrations.Migration):
    dependencies = [
        ("crm", "0007_gestao_documentos"),
    ]

    operations = [
        migrations.AddField(
            model_name="conversawhatsapp",
            name="bot_menu_enviado",
            field=models.BooleanField(
                default=False,
                help_text="O bot já mandou as boas-vindas nesta sessão e espera o cliente escolher uma opção.",
                verbose_name="Menu do bot enviado",
            ),
        ),
        migrations.AddField(
            model_name="conversawhatsapp",
            name="bot_opcao",
            field=models.CharField(blank=True, max_length=10, verbose_name="Opção escolhida no menu"),
        ),
        migrations.AddField(
            model_name="whatsappconfiguration",
            name="menu_transfer_options",
            field=models.CharField(
                blank=True,
                help_text=(
                    "Números do menu das boas-vindas, separados por vírgula (ex.: 4, 5). Preenchido, o bot só "
                    "transfere para a equipe quando o cliente escolhe uma dessas opções; qualquer outra "
                    "mensagem antes de escolher reenvia o menu."
                ),
                max_length=50,
                verbose_name="Opções do menu que chamam um atendente",
            ),
        ),
        migrations.AddField(
            model_name="whatsappconfiguration",
            name="bot_inactivity_minutes",
            field=models.PositiveIntegerField(
                default=10,
                help_text="Passado esse tempo sem o cliente escrever, a próxima mensagem dele recebe as boas-vindas de novo. 0 desliga.",
                verbose_name="Reiniciar o atendimento após (minutos sem mensagem do cliente)",
            ),
        ),
        migrations.AlterField(
            model_name="whatsappconfiguration",
            name="handoff_keywords",
            field=models.CharField(
                default="atendente, humano, pessoa, falar com advogado",
                help_text=(
                    "Separadas por vírgula. Quando o cliente escreve uma delas, o bot para e chama a equipe. "
                    "Não vale quando o menu numerado está configurado."
                ),
                max_length=255,
                verbose_name="Palavras que chamam um atendente",
            ),
        ),
        migrations.RunPython(menu_do_escritorio, migrations.RunPython.noop),
    ]
