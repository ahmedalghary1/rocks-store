from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from catalog.models import Category, Product, ProductVariant
from .models import Coupon, Order, OrderNotification, ShippingZone, WhatsAppRecipient, WhatsAppDelivery
from .services import restore_order_stock, send_order_notifications


class CheckoutTests(TestCase):
    def setUp(self):
        cache.clear()
        category = Category.objects.create(name="Lighting", slug="lighting")
        self.product = Product.objects.create(name="12W Lamp", slug="lamp-12", sku="L-12", category=category, short_description="Energy efficient", description="Product description", price=95, stock_quantity=5)

    def test_required_car_type_separates_lines_and_shares_stock(self):
        from .whatsapp import message

        self.product.requires_car_type = True
        self.product.save()
        url = reverse("cart:add", args=[self.product.pk])
        page = self.client.get(f"/ar/products/{self.product.slug}/")
        self.assertContains(page, 'name="car_type"')
        self.assertContains(page, "نوع السيارة والموديل")
        for invalid in ("", "   ", "!" * 5, "x" * 101):
            response = self.client.post(url, {"car_type": invalid}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            self.assertEqual(response.status_code, 400)
        for car in ("  كيا   سبورتاج ", "Toyota Corolla", "toyota corolla"):
            self.client.post(url, {"car_type": car})
        cart_page = self.client.get(reverse("cart:detail"))
        self.assertEqual(cart_page.context["cart_count"], 3)
        lines = cart_page.context["cart_items"]
        self.assertEqual([line["quantity"] for line in lines], [1, 2])
        self.client.post(reverse("cart:update", args=[lines[0]["key"]]), {"quantity": 7})
        checkout = reverse("orders:checkout")
        self.assertContains(self.client.get(checkout), "كيا سبورتاج")
        self.client.post(checkout, self.checkout_payload())
        order = Order.objects.get()
        self.assertEqual(dict(order.items.values_list("car_type", "quantity")), {"كيا سبورتاج": 3, "toyota corolla": 2})
        self.assertIn("كيا سبورتاج", message(order))

    def test_car_type_enabled_after_adding_to_cart(self):
        self.client.post(reverse("cart:add", args=[self.product.pk]))
        self.product.requires_car_type = True
        self.product.save()
        checkout = reverse("orders:checkout")
        field = f"car_type_{self.product.pk}"
        self.assertContains(self.client.get(checkout), f'name="{field}"')
        self.client.post(checkout, self.checkout_payload())
        self.assertFalse(Order.objects.exists())
        self.client.post(checkout, self.checkout_payload(**{field: "BYD Dolphin"}))
        self.assertEqual(Order.objects.get().items.get().car_type, "BYD Dolphin")

    def checkout_payload(self, **overrides):
        payload = {"checkout_token": self.client.session["checkout_token"], "customer_name": "John Smith", "phone": "01012345678", "email": "", "second_phone": "", "governorate": "Cairo", "city": "Nasr City", "address": "1 Energy Street", "notes": ""}
        payload.update(overrides)
        return payload

    @override_settings(WHATSAPP_ENABLED=True, EVOLUTION_API_KEY="test")
    def test_checkout_creates_snapshot_and_decrements_stock(self):
        admin = WhatsAppRecipient.objects.create(name="Manager", phone="201111111111")
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        update_response = self.client.post(
            reverse("cart:update", args=[str(self.product.id)]),
            {"quantity": 2},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(update_response.json()["subtotal"], "190.00")
        checkout_page = self.client.get(reverse("orders:checkout"))
        self.assertContains(checkout_page, "2×")
        self.assertContains(checkout_page, "190.00")
        token = self.client.session["checkout_token"]
        response = self.client.post(reverse("orders:checkout"), {"checkout_token":token, "customer_name":"John Smith", "phone":"01012345678", "email":"", "second_phone":"", "governorate":"Cairo", "city":"Nasr City", "address":"1 Energy Street", "notes":"", "payment_method":"cod"})
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get()
        item = order.items.get()
        self.assertEqual(item.product_name, "12W Lamp")
        self.assertEqual(item.quantity, 2)
        self.assertEqual(item.price, 95)
        self.assertEqual(item.total, 190)
        self.assertEqual(order.subtotal, 190)
        success = self.client.get(response.url)
        self.assertContains(success, "2×")
        self.assertContains(success, "190.00")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 3)
        self.assertIn(str(order.public_token), response.url)
        self.assertEqual(order.payment_method, "cod")
        self.assertEqual(order.notification.status, "pending")
        self.assertEqual(WhatsAppDelivery.objects.get(order=order).recipient, admin)

    def test_arabic_checkout_preserves_technical_values_and_accepts_arabic_details(self):
        self.client.cookies["rocks_language"] = "ar"
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        checkout_page = self.client.get(reverse("orders:checkout"))
        zone = ShippingZone.objects.get(name="Cairo")
        token = self.client.session["checkout_token"]

        self.assertContains(checkout_page, f'value="{zone.pk}"')
        self.assertContains(checkout_page, f'name="checkout_token" value="{token}"')
        self.assertNotContains(checkout_page, 'value="القاهرة"')

        response = self.client.post(reverse("orders:checkout"), self.checkout_payload(
            governorate=str(zone.pk), customer_name="أحمد محمد", city="مدينة نصر",
            address="١٠ شارع الطاقة", notes="يرجى الاتصال قبل الوصول",
        ))
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get()
        self.assertEqual(order.customer_name, "أحمد محمد")
        self.assertEqual(order.governorate, "Cairo")
        self.assertEqual(order.city, "مدينة نصر")
        self.assertRedirects(response, reverse("orders:success", args=[order.public_token]))

    def test_checkout_accepts_legacy_translated_governorate_value(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        response = self.client.post(
            reverse("orders:checkout"),
            self.checkout_payload(governorate="القاهرة", customer_name="عميل عربي"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Order.objects.get().governorate, "Cairo")

    def test_empty_cart_redirects(self):
        response = self.client.get(reverse("orders:checkout"))
        self.assertRedirects(response, reverse("catalog:list"))

    def test_same_checkout_token_cannot_create_duplicate_order(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        token = self.client.session["checkout_token"]
        payload = {"checkout_token":token, "customer_name":"John", "phone":"01012345678", "email":"", "second_phone":"", "governorate":"Cairo", "city":"Cairo", "address":"Test Street", "notes":"", "payment_method":"cod"}
        first_response = self.client.post(reverse("orders:checkout"), payload)
        second_response = self.client.post(reverse("orders:checkout"), payload)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(second_response.status_code, 302)
        self.assertEqual(second_response.url, first_response.url)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 4)

    def test_stock_restore_is_idempotent(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 2})
        self.client.get(reverse("orders:checkout"))
        token = self.client.session["checkout_token"]
        self.client.post(reverse("orders:checkout"), {"checkout_token":token, "customer_name":"John", "phone":"01012345678", "email":"", "second_phone":"", "governorate":"Cairo", "city":"Cairo", "address":"Test Street", "notes":"", "payment_method":"cod"})
        order = Order.objects.get()
        self.assertTrue(restore_order_stock(order.pk))
        self.assertFalse(restore_order_stock(order.pk))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)

    def test_posted_payment_method_is_ignored_and_cod_is_saved(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        response = self.client.post(reverse("orders:checkout"), self.checkout_payload(payment_method="bank"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Order.objects.get().payment_method, "cod")

    def test_shipping_zone_controls_final_shipping_cost(self):
        ShippingZone.objects.filter(name="Cairo").update(shipping_cost=123, free_shipping_threshold=None)
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload())
        order = Order.objects.get()
        self.assertEqual(order.shipping_cost, 123)
        self.assertEqual(order.total, 218)

    def test_variant_referenced_by_order_cannot_be_deleted(self):
        variant = ProductVariant.objects.create(product=self.product, sku="L-12-W", label="White", stock_quantity=2)
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1, "variant_id": variant.id})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload())
        with self.assertRaises(ProtectedError):
            variant.delete()

    @override_settings(ORDER_NOTIFICATION_EMAIL="orders@example.com")
    def test_failed_notification_is_persisted_and_can_be_retried(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload())
        order = Order.objects.get()
        with patch("orders.services.send_mail", side_effect=OSError("SMTP unavailable")):
            self.assertFalse(send_order_notifications(order.pk))
        notification = OrderNotification.objects.get(order=order)
        self.assertEqual(notification.status, "failed")
        self.assertEqual(notification.attempts, 1)
        with patch("orders.services.send_mail", return_value=1):
            self.assertTrue(send_order_notifications(order.pk))
        notification.refresh_from_db()
        self.assertEqual(notification.status, "sent")
        self.assertEqual(notification.attempts, 2)

    def test_cancelled_order_restores_coupon_usage_once(self):
        coupon = Coupon.objects.create(code="SAVE", discount_type="fixed", value=10, start_date=timezone.now() - timedelta(days=1), end_date=timezone.now() + timedelta(days=1))
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.post(reverse("cart:apply_coupon"), {"code": coupon.code})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload())
        order = Order.objects.get()
        coupon.refresh_from_db()
        self.assertEqual(coupon.usage_count, 1)
        self.assertTrue(restore_order_stock(order.pk))
        coupon.refresh_from_db()
        self.assertEqual(coupon.usage_count, 0)

    def test_guest_can_track_order_with_number_and_phone(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload())
        order = Order.objects.get()
        session = self.client.session
        session.pop("last_order_token", None)
        session.save()
        response = self.client.post(reverse("orders:track"), {"order_number": order.order_number, "phone": order.phone})
        self.assertRedirects(response, reverse("orders:success", args=[order.public_token]))

    @override_settings(ORDER_NOTIFICATION_EMAIL="admin@rocks-ev.com")
    def test_checkout_triggers_order_notification_on_commit(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 1})
        self.client.get(reverse("orders:checkout"))
        with patch("orders.services.send_mail", return_value=1) as mock_send_mail:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(reverse("orders:checkout"), self.checkout_payload())
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get()
        notification = OrderNotification.objects.get(order=order)
        self.assertEqual(notification.status, "sent")
        self.assertTrue(mock_send_mail.called)
        call_kwargs = mock_send_mail.call_args.kwargs
        subject = mock_send_mail.call_args.args[0] if mock_send_mail.call_args.args else call_kwargs.get("subject", "")
        self.assertIn(order.order_number, subject)
        recipients = mock_send_mail.call_args.args[3] if len(mock_send_mail.call_args.args) > 3 else call_kwargs.get("recipient_list")
        self.assertEqual(recipients, ["admin@rocks-ev.com"])

    @override_settings(ORDER_NOTIFICATION_EMAIL="admin1@rocks-ev.com, admin2@rocks-ev.com")
    def test_send_order_notifications_supports_multiple_admin_recipients_and_renders_html(self):
        self.client.post(reverse("cart:add", args=[self.product.id]), {"quantity": 2})
        self.client.get(reverse("orders:checkout"))
        self.client.post(reverse("orders:checkout"), self.checkout_payload(
            customer_name="أحمد محمود", phone="01012345678", email="customer@example.com",
            governorate="Cairo", city="مدينة نصر", address="شارع الطاقة", notes="برجاء الاتصال قبل التوصيل"
        ))
        order = Order.objects.get()
        with patch("orders.services.send_mail", return_value=1) as mock_send_mail:
            self.assertTrue(send_order_notifications(order.pk))

        self.assertEqual(mock_send_mail.call_count, 2)
        admin_call = mock_send_mail.call_args_list[0]
        admin_recipients = admin_call.kwargs.get("recipient_list") or admin_call.args[3]
        self.assertEqual(admin_recipients, ["admin1@rocks-ev.com", "admin2@rocks-ev.com"])
        admin_subject = admin_call.kwargs.get("subject") or admin_call.args[0]
        self.assertIn(order.order_number, admin_subject)
        self.assertIn("طلب جديد", admin_subject)
        admin_html = admin_call.kwargs.get("html_message")
        self.assertIsNotNone(admin_html)
        self.assertIn("أحمد محمود", admin_html)
        self.assertIn("01012345678", admin_html)
        self.assertIn("برجاء الاتصال قبل التوصيل", admin_html)
        self.assertIn("wa.me/201012345678", admin_html)

        cust_call = mock_send_mail.call_args_list[1]
        cust_recipients = cust_call.kwargs.get("recipient_list") or cust_call.args[3]
        self.assertEqual(cust_recipients, ["customer@example.com"])
        cust_subject = cust_call.kwargs.get("subject") or cust_call.args[0]
        self.assertIn("تم استلام طلبك بنجاح", cust_subject)

