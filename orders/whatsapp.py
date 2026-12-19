import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.client import HTTPSConnection, HTTPException
from urllib.parse import quote

from django.conf import settings
from django.db import connections, transaction
from django.urls import reverse
from django.utils import timezone

from .models import WhatsAppDelivery, WhatsAppRecipient
from .services import get_site_url


logger = logging.getLogger(__name__)
# One worker per web process. The durable queue remains available to cron.
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="admin-whatsapp")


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


def queue_admin_messages(order):
    if not ready():
        if settings.WHATSAPP_ENABLED:
            logger.warning("WhatsApp configuration incomplete for order %s", order.pk)
        return
    recipients = WhatsAppRecipient.objects.all()
    jobs = [WhatsAppDelivery(order=order, recipient=admin) for admin in recipients]
    if not jobs:
        logger.info("No eligible WhatsApp recipients for order %s", order.pk)
        return
    WhatsAppDelivery.objects.bulk_create(jobs)
    order_id = order.pk
    transaction.on_commit(lambda: _start_dispatch(order_id), robust=True)


def _start_dispatch(order_id):
    logger.info("WhatsApp dispatch requested for order %s", order_id)
    try:
        _worker.submit(_dispatch_order, order_id)
    except RuntimeError:
        # Shared hosts may refuse new threads. Use the request connection after
        # commit, leaving pending rows available to cron if the process exits.
        logger.warning("WhatsApp worker unavailable for order %s, sending inline", order_id)
        process_queue(order_id=order_id)


def _dispatch_order(order_id):
    try:
        process_queue(order_id=order_id)
    except Exception:
        logger.exception("Could not process WhatsApp queue for order %s", order_id)
    finally:
        # Background workers are outside Django's request connection lifecycle.
        connections.close_all()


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
        if item.car_type:
            lines.append(f"  نوع السيارة: {item.car_type}")
    if order.notes:
        lines.append("ملاحظات العميل " + " ".join(order.notes.split())[:400])
    body = "\n".join(lines)
    if len(body) > 3500:
        body = body[:3500] + "…\nباقي التفاصيل في لوحة الإدارة"
    return (f"{body}\n\nالمنتجات {order.subtotal:.2f} ج.م\nالشحن {order.shipping_cost:.2f} ج.م"
            f"\nالخصم {order.discount:.2f} ج.م\n*الإجمالي {order.total:.2f} ج.م*"
            f"\nالدفع عند الاستلام\n{get_site_url()}{link}")


def _error_summary(response):
    # Evolution may echo the request, so never log the raw error or recipient.
    code = response.status
    summary = f"HTTP {code}"
    if code < 500:
        return summary
    try:
        data = response.read(16384).decode("utf-8", errors="replace")
    except (OSError, HTTPException):
        return summary
    if data.lstrip().startswith("<"):
        return summary + " (HTML)"
    for pattern, label in [
        (r"prisma|\bP[12]\d{3}\b", "Prisma"),
        (r"connection closed|not connected|connection lost|disconnected", "connection closed"),
        (r"timed? ?out|ETIMEDOUT", "timeout"),
        (r"out of memory|EAGAIN|ENOMEM", "resource limit"),
        (r"invalid jid|invalid number", "invalid recipient"),
    ]:
        if re.search(pattern, data, re.I):
            return f"{summary} ({label})"
    return summary + (" (JSON)" if data.lstrip().startswith("{") else "")


def _session_check(api, instance):
    # A newly started Evolution process can answer HTTP before loading Baileys.
    # Only poll the read-only endpoint. Never repeat an ambiguous POST.
    for delay in (0, 1, 3):
        if delay:
            time.sleep(delay)
        try:
            api.request("GET", "/instance/connectionState/" + instance,
                        headers={"apikey": settings.EVOLUTION_API_KEY})
            response = api.getresponse()
            if response.status != 200:
                status = "failed" if response.status in (401, 403) else "pending"
                return status, f"connectionState HTTP {response.status}"
            data = json.loads(response.read(16384))
        except (OSError, HTTPException, ValueError) as exc:
            api.close()
            if delay == 3:
                return "pending", f"connectionState {type(exc).__name__}"
            continue
        info = data.get("instance") if isinstance(data, dict) else None
        state = info.get("state") if isinstance(info, dict) else None
        if state == "open" and info.get("instanceName") == settings.EVOLUTION_INSTANCE:
            return None
    return "pending", "جلسة واتساب غير جاهزة" if state else "جلسة واتساب غير محمّلة"


def send(phone, text, *, api):
    # Fixed HTTPS origin. Never follow redirects with the instance token.
    instance = quote(settings.EVOLUTION_INSTANCE, safe="")
    path = "/message/sendText/" + instance
    body = json.dumps({"number": phone, "text": text, "linkPreview": False}, ensure_ascii=False).encode("utf-8")
    try:
        api.timeout = 12
        if api.sock is not None:
            api.sock.settimeout(api.timeout)
        api.request("POST", path, body, {"Content-Type": "application/json", "apikey": settings.EVOLUTION_API_KEY})
        response = api.getresponse()
        if 200 <= response.status < 300:
            data = json.loads(response.read(65536))
            if isinstance(data, dict) and isinstance(data.get("key"), dict) and data["key"].get("id"):
                return "accepted", ""
            return "unknown", "استجابة بدون رقم رسالة"
        code = response.status
        return ("pending" if code == 429 else "unknown" if code >= 500 or code == 408 else "failed"), _error_summary(response)
    except ConnectionRefusedError:
        return "pending", "تعذّر الاتصال بالخدمة"
    except (OSError, HTTPException, ValueError):
        return "unknown", "تعذّر التأكد من قبول الرسالة"


def _try_delivery(job, due):
    # Checking readiness is read-only. A suspended Passenger worker must not
    # prevent cron from claiming the delivery while it is still checking.
    api = HTTPSConnection("wa.rocks-ev.com", timeout=4)
    try:
        unavailable = _session_check(api, quote(settings.EVOLUTION_INSTANCE, safe=""))
        if unavailable:
            return unavailable, False
        text = message(job.order)
        if not due.update(status="sending", next_attempt=timezone.now() + timedelta(minutes=5)):
            return None
        return send(job.recipient.phone, text, api=api), True
    finally:
        api.close()


def process_queue(limit=30, *, delivery_id=None, order_id=None, orders_only=False):
    if not ready():
        return 0
    now = timezone.now()
    jobs = WhatsAppDelivery.objects.all()
    if orders_only:
        jobs = jobs.filter(order_id__isnull=False)
    if delivery_id is not None:
        jobs = jobs.filter(pk=delivery_id)
    elif order_id is not None:
        jobs = jobs.filter(order_id=order_id)
        limit = None  # Include every eligible admin for this order.
    else:
        jobs.filter(status="sending", next_attempt__lt=now).update(status="unknown", last_error="انقطع عامل الإرسال")
    due = jobs.filter(status="pending", next_attempt__lte=now).order_by("pk")
    accepted = 0
    for job in due.select_related("recipient", "order")[:limit]:
        pk = job.pk
        claim = due.filter(pk=pk, attempts=job.attempts)
        result = _try_delivery(job, claim)
        if result is None:
            continue
        (status, error), claimed = result
        attempt = job.attempts + 1
        if status == "pending" and attempt >= 5:
            status = "failed"
        target = jobs.filter(pk=pk, status="sending", attempts=job.attempts) if claimed else claim
        finished = timezone.now()
        wait = timedelta(minutes=2 ** min(attempt-1, 4))
        if not claimed and status == "pending" and error != "connectionState HTTP 429":
            wait = timedelta(seconds=3)
        if not target.update(
            status=status, last_error=error, attempts=attempt,
            next_attempt=finished+wait,
        ):
            continue
        if job.order_id:
            logger.info("WhatsApp order %s delivery %s attempt %s: %s %s elapsed=%.1fs",
                        job.order_id, pk, attempt, status, error, (finished-job.created_at).total_seconds())
        accepted += status == "accepted"
    return accepted
