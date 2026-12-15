from django.core.management.base import BaseCommand, CommandError

from orders.whatsapp import process_queue, ready


class Command(BaseCommand):
    help = "Send pending admin WhatsApp notifications via Evolution."

    def handle(self, *args, **options):
        if not ready():
            raise CommandError("Check WHATSAPP_ENABLED, EVOLUTION_API_KEY and EVOLUTION_INSTANCE.")
        count = process_queue()
        if count:
            self.stdout.write(f"Accepted by Evolution: {count}")
