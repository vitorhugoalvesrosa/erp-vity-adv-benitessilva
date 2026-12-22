from django.db import migrations, models


class Migration(migrations.Migration):
    """Só troca o texto de ajuda do campo (não altera o banco)."""

    dependencies = [
        ("crm", "0008_whatsapp_menu_bot"),
    ]

    operations = [
        migrations.AlterField(
            model_name="whatsappconfiguration",
            name="gateway_url",
            field=models.URLField(
                blank=True,
                help_text="Ex.: https://erp-vity-adv.benitessilva.com/wa-gateway (o serviço da pasta deploy/whatsapp-qr).",
                verbose_name="Endereço do serviço de QR code",
            ),
        ),
    ]
