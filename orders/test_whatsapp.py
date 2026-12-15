import json
from io import StringIO
from unittest.mock import Mock, patch
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import Category, Product
from .models import Order, ShippingZone, WhatsAppDelivery, WhatsAppRecipient
from .whatsapp import _worker, process_queue, queue_admin_messages


@override_settings(WHATSAPP_ENABLED=True, EVOLUTION_API_KEY="dummy", EVOLUTION_INSTANCE="rocks")
class AutomaticDispatchTests(TransactionTestCase):
    def setUp(self):
        self.order = Order.objects.create(order_number="ROCKS-2", phone="01012345678",
            second_phone="01211111111", subtotal=50, total=50)
        self.recipient = WhatsAppRecipient.objects.create(name="Admin", phone="201111111111")

    @patch("orders.whatsapp.HTTPSConnection")
    def test_web_checkout_matching_admin_reaches_evolution_once(self, https):
        ShippingZone.objects.get_or_create(name="Cairo", defaults={"shipping_cost": 20})
        product = Product.objects.create(name="Cable", slug="test-cable", sku="C-1",
            category=Category.objects.create(name="Cables", slug="test-cables"),
            price=50, stock_quantity=2)
        state = Mock(status=200)
        state.read.return_value = b'{"instance":{"instanceName":"rocks","state":"open"}}'
        response = Mock(status=201)
        response.read.return_value = b'{"key":{"id":"test-only"}}'
        https.return_value.getresponse.side_effect = [state, response]
        self.client.post(reverse("cart:add", args=[product.pk]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        checkout = self.client.post(reverse("orders:checkout"), {
            "checkout_token": self.client.session["checkout_token"],
            "customer_name": "Admin Test", "phone": "01111111111",
            "governorate": "Cairo", "city": "Cairo", "address": "Test Street",
        })
        self.assertEqual(checkout.status_code, 302)
        _worker.submit(lambda: None).result(timeout=10)
        job = WhatsAppDelivery.objects.get()
        self.assertEqual(job.status, "accepted")
        self.assertEqual(job.order.phone, "01111111111")
        self.assertEqual(process_queue(), 0)
        self.assertEqual([c.args[0] for c in https.return_value.request.call_args_list], ["GET", "POST"])
        method, path, body, headers = https.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/message/sendText/rocks"))
        self.assertEqual(json.loads(body)["number"], self.recipient.phone)
        self.assertIn(job.order.order_number, json.loads(body)["text"])

    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_real_worker_after_commit_only_for_new_order(self, send):
        old = WhatsAppDelivery.objects.create(recipient=self.recipient)
        for phone in ["201012345678", "201211111111", "201555555555"]:
            WhatsAppRecipient.objects.create(name="Staff", phone=phone)
        with transaction.atomic():
            queue_admin_messages(self.order)
            send.assert_not_called()
        _worker.submit(lambda: None).result(timeout=10)
        self.assertCountEqual([c.args[0] for c in send.call_args_list],
                              ["201111111111", "201012345678", "201211111111", "201555555555"])
        self.assertTrue(all("ROCKS-2" in c.args[1] for c in send.call_args_list))
        self.assertEqual(WhatsAppDelivery.objects.filter(status="accepted").count(), 4)
        old.refresh_from_db()
        self.assertEqual(old.status, "pending")
        output = StringIO()
        call_command("send_whatsapp_orders", "--status", stdout=output)
        self.assertIn("Eligible now: 4", output.getvalue())
        self.assertNotIn(self.recipient.phone, output.getvalue())
        self.assertEqual(send.call_count, 4)
        old.delete()
        self.assertEqual(process_queue(), 0)

    @patch("orders.whatsapp._worker.submit")
    def test_rollback_does_not_start_worker(self, submit):
        with transaction.atomic():
            queue_admin_messages(self.order)
            transaction.set_rollback(True)
        submit.assert_not_called()
        self.assertFalse(WhatsAppDelivery.objects.exists())

    @patch("orders.whatsapp._worker.submit", side_effect=RuntimeError("worker unavailable"))
    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_failed_launch_dispatches_inline_after_commit(self, send, submit):
        with self.assertLogs("orders.whatsapp", level="WARNING"):
            with transaction.atomic():
                queue_admin_messages(self.order)
                send.assert_not_called()
        send.assert_called_once()
        self.assertEqual(WhatsAppDelivery.objects.get().status, "accepted")
        self.assertEqual(process_queue(), 0)


@override_settings(WHATSAPP_ENABLED=True, EVOLUTION_API_KEY="dummy", EVOLUTION_INSTANCE="روكس")
class AdminAlertsTests(TestCase):
    def setUp(self):
        self.url = reverse("controlpanel:whatsapp")
        self.admin = User.objects.create_superuser(username="owner")
        self.client.force_login(self.admin)
        self.order = Order.objects.create(order_number="ROCKS-1", phone="01012345678",
            second_phone="+201211111111", customer_name="عميل", address="شارع النيل", subtotal=50, total=50)
        self.order.items.create(product_name="Cable", product_name_ar="كابل", price=25, quantity=2, total=50)
        self.recipient = WhatsAppRecipient.objects.create(name="Admin", phone="201111111111")

    @patch("orders.whatsapp._session_check", return_value=None)
    @patch("orders.whatsapp.HTTPSConnection")
    def test_admin_only_and_no_duplicate(self, https, check):
        WhatsAppRecipient.objects.create(name="Staff", phone="201555555555")
        queue_admin_messages(self.order)
        https.assert_not_called()
        response = https.return_value.getresponse.return_value
        response.status = 201
        response.read.return_value = b'{"key":{"id":"123"}}'
        self.assertEqual(process_queue(), 2)
        self.assertEqual(process_queue(), 0)
        calls = https.return_value.request.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual({json.loads(call.args[2])["number"] for call in calls}, {"201111111111", "201555555555"})
        _, path, body, headers = calls[0].args
        self.assertEqual(unquote(path), "/message/sendText/روكس")
        self.assertEqual(headers["apikey"], "dummy")
        for part in ("كابل", "شارع النيل", "50.00", "ROCKS-1", "/dashboard/orders/"):
            self.assertIn(part, json.loads(body)["text"])
        self.assertContains(self.client.get(self.url), "ROCKS-1")

    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_only_admin_is_also_the_customer(self, send):
        self.recipient.phone = "201012345678"
        self.recipient.save()
        queue_admin_messages(self.order)
        self.assertEqual(process_queue(), 1)
        self.assertEqual(process_queue(), 0)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], self.recipient.phone)

    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_cron_ignores_stale_test_and_dispatches_pending_order_once(self, send):
        stale = WhatsAppDelivery.objects.create(recipient=self.recipient)
        queue_admin_messages(self.order)
        for _ in range(2):
            call_command("send_whatsapp_orders", "--orders-only", stdout=StringIO())
        send.assert_called_once()
        self.assertIn(self.order.order_number, send.call_args.args[1])
        stale.refresh_from_db()
        self.assertEqual(stale.status, "pending")

    @override_settings(WHATSAPP_ENABLED=False)
    def test_disabled(self):
        queue_admin_messages(self.order)
        self.assertFalse(WhatsAppDelivery.objects.exists())

    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_manage(self, send):
        for phone in ("01022222222", "+20 1022222222"):
            self.client.post(self.url, {"action":"add", "name":"Tester", "phone":phone})
        self.assertEqual(WhatsAppRecipient.objects.count(), 2)
        queue_admin_messages(self.order)
        response = self.client.post(self.url, {"action":"test", "id":self.recipient.pk}, follow=True)
        self.assertContains(response, "قبل Evolution الرسالة")
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], self.recipient.phone)
        self.assertEqual(WhatsAppDelivery.objects.get(order=None).status, "accepted")
        self.assertEqual(WhatsAppDelivery.objects.filter(order=self.order, status="pending").count(), 2)
        self.client.post(self.url, {"action":"remove", "id":self.recipient.pk})
        self.assertFalse(WhatsAppDelivery.objects.filter(recipient=self.recipient).exists())
        self.client.force_login(User.objects.create_user(username="staff", is_staff=True))
        self.assertEqual(self.client.post(self.url, {"action":"add","name":"x","phone":"01022222221"}).status_code, 403)
        self.assertEqual(WhatsAppRecipient.objects.count(), 1)

    @patch("orders.whatsapp._session_check", new=lambda *_: None)
    @patch("orders.whatsapp.send", side_effect=[("failed", "HTTP 401"), ("accepted", "")])
    def test_retry_only_selected_and_never_replay_accepted(self, send):
        response = self.client.post(self.url, {"action":"test", "id":self.recipient.pk}, follow=True)
        self.assertContains(response, "HTTP 401")
        job = WhatsAppDelivery.objects.get()
        queue_admin_messages(self.order)
        for _ in range(2):
            self.client.post(self.url, {"action":"retry", "id":job.pk})
        self.assertEqual(send.call_count, 2)
        self.assertEqual(WhatsAppDelivery.objects.get(order=self.order).status, "pending")
        job.refresh_from_db()
        self.assertEqual(job.status, "accepted")

    @override_settings(EVOLUTION_INSTANCE="rocks")
    @patch("orders.whatsapp.time.sleep")
    @patch("orders.whatsapp.HTTPSConnection")
    def test_cold_session_waits_until_open_before_single_post(self, https, sleep):
        queue_admin_messages(self.order)
        missing, connected, accepted = Mock(status=200), Mock(status=200), Mock(status=201)
        missing.read.return_value = b'{"instance":{"instanceName":"rocks"}}'
        connected.read.return_value = b'{"instance":{"instanceName":"rocks","state":"open"}}'
        accepted.read.return_value = b'{"key":{"id":"test-only"}}'
        https.return_value.getresponse.side_effect = [missing, missing, missing, missing, connected, accepted]
        self.assertEqual(process_queue(), 0)
        self.assertEqual(WhatsAppDelivery.objects.get().status, "pending")
        self.assertTrue(all(c.args[0] == "GET" for c in https.return_value.request.call_args_list))
        WhatsAppDelivery.objects.update(next_attempt=timezone.now())
        self.assertEqual(process_queue(), 1)
        self.assertEqual([c.args[0] for c in https.return_value.request.call_args_list].count("POST"), 1)

    @patch("orders.whatsapp._session_check", return_value=None)
    @patch("orders.whatsapp.HTTPSConnection")
    def test_server_error_is_sanitized_and_not_replayed(self, https, check):
        queue_admin_messages(self.order)
        response = https.return_value.getresponse.return_value
        response.status = 500
        response.read.return_value = b'{"message":"Connection Closed for private recipient"}'
        self.assertEqual(process_queue(), 0)
        self.assertEqual(process_queue(), 0)
        job = WhatsAppDelivery.objects.get()
        self.assertEqual(job.last_error, "HTTP 500 (connection closed)")
        self.assertEqual(job.status, "unknown")
        https.return_value.request.assert_called_once()
        body = https.return_value.request.call_args.args[2]
        self.assertIn("كابل".encode("utf-8"), body)

    @patch("orders.whatsapp._session_check", return_value=None)
    @patch("orders.whatsapp.HTTPSConnection")
    def test_rate_limit_then_timeout_is_not_replayed(self, https, check):
        queue_admin_messages(self.order)
        https.return_value.getresponse.return_value.status = 429
        process_queue()
        job = WhatsAppDelivery.objects.get()
        self.assertEqual(job.status, "pending")
        self.assertGreater(job.next_attempt, timezone.now())
        WhatsAppDelivery.objects.update(next_attempt=timezone.now())
        https.return_value.request.side_effect = TimeoutError
        process_queue()
        process_queue()
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), ("unknown", 2))

    @patch("orders.whatsapp.send", return_value=("accepted", ""))
    def test_cron_can_finish_during_stalled_check_without_duplicate(self, send):
        queue_admin_messages(self.order)

        def stalled_check(*args):
            with patch("orders.whatsapp._session_check", return_value=None):
                self.assertEqual(process_queue(orders_only=True), 1)
            return None

        with patch("orders.whatsapp._session_check", side_effect=stalled_check):
            self.assertEqual(process_queue(order_id=self.order.pk), 0)
        send.assert_called_once()
        self.assertEqual(WhatsAppDelivery.objects.get().status, "accepted")

    @patch("orders.whatsapp.time.sleep")
    @patch("orders.whatsapp.HTTPSConnection")
    def test_readiness_timeouts_retry_get_and_are_due_next_cron(self, https, sleep):
        queue_admin_messages(self.order)
        https.return_value.request.side_effect = TimeoutError
        self.assertEqual(process_queue(), 0)
        job = WhatsAppDelivery.objects.get()
        self.assertEqual(job.status, "pending")
        self.assertLessEqual((job.next_attempt - timezone.now()).total_seconds(), 3)
        self.assertEqual(job.last_error, "connectionState TimeoutError")
        self.assertEqual([c.args[0] for c in https.return_value.request.call_args_list], ["GET"] * 3)
