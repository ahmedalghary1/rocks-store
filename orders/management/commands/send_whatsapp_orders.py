from django.core.management.base import BaseCommand, CommandError

from orders.models import Order, WhatsAppDelivery, WhatsAppRecipient
from orders.whatsapp import process_queue, ready


class Command(BaseCommand):
    help = "Send pending admin WhatsApp notifications via Evolution."

    def add_arguments(self, parser):
        parser.add_argument("--orders-only", action="store_true", help="Skip queued test messages.")
        parser.add_argument("--status", action="store_true", help="Inspect the last five orders without sending anything.")

    def handle(self, *args, **options):
        if options["status"]:
            eligible = WhatsAppRecipient.objects.count()
            self.stdout.write(f"Configured: {ready()} | Admin numbers: {eligible}")
            for order in Order.objects.order_by("-pk")[:5]:
                deliveries = WhatsAppDelivery.objects.filter(order=order).values_list("status", "attempts", "last_error")
                states = ", ".join(f"{state} (attempts={attempts}) {error}".strip()
                                   for state, attempts, error in deliveries)
                self.stdout.write(f"{order.order_number} (id={order.pk}) | Eligible now: {eligible} | {states or 'no messages'}")
            return
        if not ready():
            raise CommandError("Check WHATSAPP_ENABLED, EVOLUTION_API_KEY and EVOLUTION_INSTANCE.")
        count = process_queue(orders_only=options["orders_only"])
        if count:
            self.stdout.write(f"Accepted by Evolution: {count}")
