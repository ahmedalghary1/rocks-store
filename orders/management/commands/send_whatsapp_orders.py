from django.core.management.base import BaseCommand, CommandError

from orders.models import Order, WhatsAppDelivery, WhatsAppRecipient
from orders.whatsapp import customer_numbers, process_queue, ready


class Command(BaseCommand):
    help = "Send pending admin WhatsApp notifications via Evolution."

    def add_arguments(self, parser):
        parser.add_argument("--status", action="store_true", help="Inspect the last five orders without sending anything.")

    def handle(self, *args, **options):
        if options["status"]:
            phones = set(WhatsAppRecipient.objects.values_list("phone", flat=True))
            self.stdout.write(f"Configured: {ready()} | Admin numbers: {len(phones)}")
            for order in Order.objects.order_by("-pk")[:5]:
                eligible = len(phones - customer_numbers(order))
                deliveries = WhatsAppDelivery.objects.filter(order=order).values_list("status", "last_error")
                states = ", ".join(f"{state} {error}".strip() for state, error in deliveries)
                self.stdout.write(f"{order.order_number} | Eligible now: {eligible} | {states or 'no messages'}")
            return
        if not ready():
            raise CommandError("Check WHATSAPP_ENABLED, EVOLUTION_API_KEY and EVOLUTION_INSTANCE.")
        count = process_queue()
        if count:
            self.stdout.write(f"Accepted by Evolution: {count}")
