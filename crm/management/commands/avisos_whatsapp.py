from django.core.management.base import BaseCommand

from crm import avisos


class Command(BaseCommand):
    help = "Gera os avisos aos clientes pelo WhatsApp e envia os que estão na fila (respeitando horário e limites)."

    def add_arguments(self, parser):
        parser.add_argument("--so-gerar", action="store_true", help="Só cria os avisos, sem enviar.")

    def handle(self, *args, **options):
        criados = avisos.gerar()
        total = sum(criados.values())
        self.stdout.write(f"Avisos criados: {total}" + (f" ({', '.join(f'{k}: {v}' for k, v in criados.items())})" if total else ""))
        if options["so_gerar"]:
            return
        r = avisos.enviar()
        linha = f"Enviados: {r['enviados']} · erros: {r['erros']} · cancelados: {r['cancelados']}"
        if r["motivo"]:
            linha += f" · {r['motivo']}"
        self.stdout.write(self.style.SUCCESS(linha))
