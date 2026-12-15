import json
import re
from datetime import timedelta
from http.client import HTTPSConnection, HTTPException
from urllib.parse import quote

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from .models import WhatsAppDelivery, WhatsAppRecipient
from .services import get_site_url


def ready():
    return bool(settings.WHATSAPP_ENABLED and settings.EVOLUTION_API_KEY and settings.EVOLUTION_INSTANCE)


def normalize_phone(raw):
    number = re.sub(r"[\s()-]", "", raw or "")
    if not re.fullmatch(r"\+?\d+", number):
        return ""
    number = "".join(str(int(c)) for c in number.lstrip("+"))
    international = raw.strip().startswith("+") or number.startswith("00")
    number = number.removeprefix("00")
    if re.fullmatch(r"01[0125]\d{8}", number):
        return "2" + number
    if not international and re.fullmatch(r"1[0125]\d{8}", number):
        return "20" + number
    if number.startswith("20"):
        return number if re.fullmatch(r"201[0125]\d{8}", number) else ""
    return number if international and re.fullmatch(r"[1-9]\d{7,14}", number) else ""


def customer_numbers(order):
    return {normalize_phone(order.phone), normalize_phone(order.second_phone)}


def queue_admin_messages(order):
    if ready():
        recipients = WhatsAppRecipient.objects.exclude(phone__in=customer_numbers(order))
        WhatsAppDelivery.objects.bulk_create([
            WhatsAppDelivery(order=order, recipient=admin) for admin in recipients
        ])


def message(order):
    if order is None:
        return "رسالة اختبار من ROCKS EV للتأكد من وصول تنبيهات الطلبات للإدارة."
    link = reverse("controlpanel:edit", args=["orders", order.pk])
    lines = [
        f"*طلب جديد من ROCKS EV رقم {order.order_number}*",
        timezone.localtime(order.created_at).strftime("%Y-%m-%d %H:%M"),
        f"العميل {order.customer_name}",
        " / ".join(filter(None, [order.phone, order.second_phone])),
        "، ".join([order.governorate, order.city, order.address]),
        "", "*المنتجات*",
    ]
    for item in order.items.all():
        lines.append(f"• {item.product_name_ar or item.product_name} ({item.sku}) × {item.quantity} = {item.total:.2f} ج.م")
    if order.notes:
        lines.append("ملاحظات العميل " + " ".join(order.notes.split())[:400])
    body = "\n".join(lines)
    if len(body) > 3500:
        body = body[:3500] + "…\nباقي التفاصيل في لوحة الإدارة"
    return (f"{body}\n\nالمنتجات {order.subtotal:.2f} ج.م\nالشحن {order.shipping_cost:.2f} ج.م"
            f"\nالخصم {order.discount:.2f} ج.م\n*الإجمالي {order.total:.2f} ج.م*"
            f"\nالدفع عند الاستلام\n{get_site_url()}{link}")


def send(phone, text):
    # Fixed HTTPS origin. Never follow redirects with the instance token.
    api = HTTPSConnection("wa.rocks-ev.com", timeout=12)
    path = "/message/sendText/" + quote(settings.EVOLUTION_INSTANCE, safe="")
    body = json.dumps({"number": phone, "text": text, "linkPreview": False})
    try:
        api.request("POST", path, body, {"Content-Type": "application/json", "apikey": settings.EVOLUTION_API_KEY})
        response = api.getresponse()
        if 200 <= response.status < 300:
            data = json.loads(response.read(65536))
            if isinstance(data, dict) and isinstance(data.get("key"), dict) and data["key"].get("id"):
                return "accepted", ""
            return "unknown", "استجابة بدون رقم رسالة"
        code = response.status
        return ("pending" if code == 429 else "unknown" if code >= 500 or code == 408 else "failed"), f"HTTP {code}"
    except ConnectionRefusedError:
        return "pending", "تعذّر الاتصال بالخدمة"
    except (OSError, HTTPException, ValueError):
        return "unknown", "تعذّر التأكد من قبول الرسالة"
    finally:
        api.close()


def process_queue(limit=30, *, delivery_id=None):
    if not ready():
        return 0
    now = timezone.now()
    jobs = WhatsAppDelivery.objects.all()
    if delivery_id is not None:
        jobs = jobs.filter(pk=delivery_id)
    else:
        jobs.filter(status="sending", next_attempt__lt=now).update(status="unknown", last_error="انقطع عامل الإرسال")
    due = jobs.filter(status="pending", next_attempt__lte=now).order_by("pk")
    accepted = 0
    for pk in list(due.values_list("pk", flat=True)[:limit]):
        if not due.filter(pk=pk).update(status="sending", next_attempt=timezone.now()+timedelta(minutes=5)):
            continue
        job = jobs.select_related("recipient", "order").filter(pk=pk, status="sending").first()
        if not job:
            continue
        phone = job.recipient.phone
        if job.order and phone in customer_numbers(job.order):
            job.delete()
            continue
        status, error = send(phone, message(job.order))
        attempt = job.attempts + 1
        if status == "pending" and attempt >= 5:
            status = "failed"
        jobs.filter(pk=pk, status="sending").update(
            status=status, last_error=error, attempts=attempt,
            next_attempt=timezone.now()+timedelta(minutes=2 ** min(attempt-1, 4)),
        )
        accepted += status == "accepted"
    return accepted
