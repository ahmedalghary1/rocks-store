import csv
import errno
import logging
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import Group, User
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db import DatabaseError, models, transaction
from django.db.models import Max, Q, Sum
from django.db.models.deletion import ProtectedError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from catalog.models import Product, ProductImage, SpecificationTemplate, WarrantyTemplate
from catalog.validators import MAX_IMAGE_SIZE, validate_image_size
from core.models import ContactMessage, VisitLog
from core.store_backup import BackupError, restore_backup, write_backup
from orders.models import Order, WhatsAppDelivery, WhatsAppRecipient
from orders.whatsapp import normalize_phone, process_queue, ready
from orders.services import restore_order_stock, send_order_notifications

from .forms import StaffAuthenticationForm, form_for, product_length_formset
from django import forms
from .registry import CHOICE_LABELS, FIELD_LABELS, GROUPS, RESOURCES, permission_name, resource_for


staff_required = user_passes_test(lambda user: user.is_active and user.is_staff, login_url="/dashboard/login/")


class PanelLoginView(LoginView):
    template_name = "controlpanel/login.html"
    authentication_form = StaffAuthenticationForm
    redirect_authenticated_user = False

    def get_success_url(self):
        return self.get_redirect_url() or reverse("controlpanel:index")


def _config_or_404(resource):
    config = resource_for(resource)
    if not config:
        raise Http404("القسم المطلوب غير موجود")
    return config


def _allowed(request, config, action="view"):
    if config.get("allow_all_staff") and request.user.is_staff:
        return True
    if config["model"] in (User, Group) and action != "view" and not request.user.is_superuser:
        return False
    return request.user.has_perm(permission_name(config, action))


def _require(request, config, action="view"):
    if not _allowed(request, config, action):
        raise PermissionDenied


def _panel_context(request, active=None, **extra):
    groups = []
    for group_key, group_label in GROUPS:
        entries = []
        for key, config in RESOURCES.items():
            if config["group"] == group_key and config.get("nav", True) and _allowed(request, config):
                entry_data = {"key": key, **config}
                if config.get("url_name"):
                    entry_data["url"] = reverse(config["url_name"])
                else:
                    entry_data["url"] = reverse("controlpanel:list", args=[key])
                entries.append(entry_data)
        if entries:
            groups.append({"key": group_key, "label": group_label, "entries": entries})
    return {
        "panel_groups": groups,
        "active_resource": active,
        "unread_message_count": ContactMessage.objects.filter(is_read=False).count() if request.user.has_perm("core.view_contactmessage") else 0,
        **extra,
    }


@never_cache
@staff_required
@require_http_methods(["GET", "POST"])
def whatsapp(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method == "POST":
        action = request.POST.get("action")
        pk = request.POST.get("id", "")
        if action == "add":
            name = request.POST.get("name", "").strip()
            raw = request.POST.get("phone", "").strip()
            number = normalize_phone(raw)
            if not name or len(name) > 80 or not number:
                messages.error(request, "أدخل اسمًا ورقم موبايل مصريًا أو رقمًا دوليًا يبدأ بعلامة +.")
            elif WhatsAppRecipient.objects.get_or_create(phone=number, defaults={"name": name})[1]:
                messages.success(request, "اتضاف الرقم لاستقبال تنبيهات الطلبات الجديدة.")
            else:
                messages.error(request, "الرقم مسجّل بالفعل.")
        elif not pk.isascii() or not pk.isdigit() or len(pk) > 18:
            raise Http404
        elif action == "remove":
            get_object_or_404(WhatsAppRecipient, pk=pk).delete()
            messages.success(request, "تم حذف الرقم وسجلّه وإلغاء رسائله المعلّقة.")
        elif not ready():
            messages.error(request, "فعّل إعدادات واتساب على الخادم أولًا.")
        elif action == "test":
            admin = get_object_or_404(WhatsAppRecipient, pk=pk)
            job = WhatsAppDelivery.objects.create(recipient=admin)
            process_queue(delivery_id=job.pk)
            _delivery_feedback(request, job.pk)
        elif action == "retry":
            if WhatsAppDelivery.objects.filter(pk=pk, status__in=["failed", "unknown"]).update(
                status="pending", attempts=0, next_attempt=timezone.now(), last_error=""
            ):
                process_queue(delivery_id=pk)
                _delivery_feedback(request, pk)
        else:
            raise Http404
        return redirect("controlpanel:whatsapp")
    return render(request, "controlpanel/whatsapp.html", _panel_context(
        request, active="whatsapp", page_title="تنبيهات واتساب", configured=ready(),
        recipients=WhatsAppRecipient.objects.order_by("name"),
        deliveries=WhatsAppDelivery.objects.select_related("recipient", "order").order_by("-pk")[:50],
    ))


def _delivery_feedback(request, pk):
    job = WhatsAppDelivery.objects.filter(pk=pk).first()
    if not job:
        messages.warning(request, "لم تعد الرسالة في سجل الإرسال.")
    elif job.status == "accepted":
        messages.success(request, "قبل Evolution الرسالة. تحقّق من وصولها على هاتف المستلم.")
    elif job.status == "pending":
        messages.warning(request, "تعذّر الإرسال الآن. ستعيد المهمة المجدولة المحاولة.")
    elif job.status == "sending":
        messages.info(request, "جارٍ إرسال الرسالة.")
    else:
        messages.error(request, f"{job.get_status_display()} — {job.last_error}")


def _backup_action(request):
    action = request.POST.get("action")
    if action not in {"download", "restore"}:
        raise BackupError("اختر عملية النسخ أو الاستعادة.")
    key = f"backup-password:{request.user.pk}"
    attempts = cache.get(key, 0)
    if attempts >= 5:
        raise BackupError("محاولات كثيرة. انتظر دقيقة ثم أعد المحاولة.")
    if not request.user.check_password(request.POST.get("password", "")):
        cache.set(key, attempts + 1, timeout=60)
        raise BackupError("كلمة مرور حسابك الحالي غير صحيحة.")
    cache.delete(key)
    if action == "download":
        output = tempfile.TemporaryFile()
        try:
            write_backup(output)
            output.seek(0)
            return FileResponse(
                output, as_attachment=True, content_type="application/zip",
                filename=f"rocks-store-{timezone.localtime():%Y%m%d-%H%M%S}.zip",
            )
        except BaseException:
            output.close()
            raise

    archive = request.FILES.get("archive")
    if not archive or request.POST.get("confirm") != "yes":
        raise BackupError("اختر ملف النسخة وأكّد استبدال البيانات والملفات الحالية.")
    restore_backup(archive, require_admin=True)
    logout(request)
    messages.success(request, "تمت استعادة المتجر. سجّل الدخول بحساب مدير النظام الموجود في النسخة.")
    return redirect("controlpanel:login")


@never_cache
@staff_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("password")
def backups(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method == "POST":
        try:
            return _backup_action(request)
        except BackupError as exc:
            messages.error(request, str(exc))
        except OSError as exc:
            logging.getLogger(__name__).exception("Store backup operation failed")
            if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
                reason = "المساحة المتاحة أو حصة التخزين على الخادم غير كافية."
            elif exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                reason = "تحقق من صلاحيات الكتابة في مجلد النسخ الاحتياطية والمجلد الأب للوسائط ومجلد الملفات المؤقتة."
            elif exc.errno == errno.EXDEV:
                reason = "يجب أن يكون مجلدا النسخ الاحتياطية والوسائط على نفس نظام الملفات."
            else:
                reason = f"تعذّرت عملية الملفات. راجع سجل الخادم (errno {exc.errno})."
            messages.error(request, reason)
        except DatabaseError:
            logging.getLogger(__name__).exception("Store backup operation failed")
            messages.error(request, "تعذّر الوصول إلى قاعدة البيانات أثناء العملية. راجع سجل الخادم.")
    return render(request, "controlpanel/backups.html", _panel_context(
        request, active="backups", page_title="النسخ الاحتياطي والاستعادة",
        product_count=Product.objects.count(), order_count=Order.objects.count(),
        user_count=User.objects.count(),
    ))


def _field_label(model, name):
    try:
        return FIELD_LABELS.get(name, model._meta.get_field(name).verbose_name)
    except models.FieldDoesNotExist:
        return FIELD_LABELS.get(name, name.replace("_", " "))


def _raw_display(obj, name):
    value = getattr(obj, name, None)
    field = obj._meta.get_field(name)
    display_method = getattr(obj, f"get_{name}_display", None)
    if callable(display_method):
        code = value
        return CHOICE_LABELS.get(code, display_method())
    if isinstance(field, (models.ImageField, models.FileField)):
        if value:
            try:
                return {"kind": "image", "url": value.url, "text": str(value)}
            except ValueError:
                pass
        return {"kind": "empty", "text": "—"}
    if isinstance(field, models.BooleanField):
        return {"kind": "boolean", "value": bool(value), "text": "نعم" if value else "لا"}
    if isinstance(field, models.ManyToManyField):
        return "، ".join(str(item) for item in value.all()) or "—"
    if isinstance(field, models.DateTimeField) and value:
        return date_format(timezone.localtime(value), "Y-m-d، H:i")
    if isinstance(field, models.DateField) and value:
        return date_format(value, "Y-m-d")
    if value in (None, ""):
        return "—"
    return str(value)


def _queryset(config):
    queryset = config["model"].objects.all()
    if config.get("select"):
        queryset = queryset.select_related(*config["select"])
    if config.get("prefetch"):
        queryset = queryset.prefetch_related(*config["prefetch"])
    if not queryset.ordered:
        queryset = queryset.order_by("-pk")
    return queryset


@staff_required
def index(request):
    today = timezone.localdate()
    month_start = today.replace(day=1)
    order_qs = Order.objects.all() if request.user.has_perm("orders.view_order") else Order.objects.none()
    product_qs = Product.objects.all() if request.user.has_perm("catalog.view_product") else Product.objects.none()
    messages_qs = ContactMessage.objects.all() if request.user.has_perm("core.view_contactmessage") else ContactMessage.objects.none()
    completed = order_qs.exclude(status="cancelled")
    stats = {
        "orders_today": order_qs.filter(created_at__date=today).count(),
        "pending_orders": order_qs.filter(status__in=("pending", "confirmed", "processing")).count(),
        "monthly_revenue": completed.filter(created_at__date__gte=month_start).aggregate(value=Sum("total"))["value"] or 0,
        "active_products": product_qs.filter(is_active=True).count(),
        "low_stock": product_qs.filter(is_active=True, is_coming_soon=False, stock_quantity__lte=5).count(),
        "unread_messages": messages_qs.filter(is_read=False).count(),
    }
    recent_orders = list(order_qs.order_by("-created_at")[:7])
    for order in recent_orders:
        order.panel_status = CHOICE_LABELS.get(order.status, order.get_status_display())
    status_counts = []
    max_count = 1
    if request.user.has_perm("orders.view_order"):
        raw_counts = {row["status"]: row["count"] for row in order_qs.values("status").annotate(count=models.Count("id"))}
        max_count = max(raw_counts.values(), default=1)
        status_counts = [
            {"code": code, "label": CHOICE_LABELS.get(code, label), "count": raw_counts.get(code, 0), "width": round(raw_counts.get(code, 0) / max_count * 100)}
            for code, label in Order.STATUSES
        ]
    access = {
        "orders": request.user.has_perm("orders.view_order"),
        "products": request.user.has_perm("catalog.view_product"),
        "messages": request.user.has_perm("core.view_contactmessage"),
        "add_product": request.user.has_perm("catalog.add_product"),
    }
    today_traffic = VisitLog.objects.filter(created_at__date=today)
    traffic_stats = {
        "views_today": today_traffic.count(),
        "visitors_today": today_traffic.filter(is_bot=False).values("visitor_id").distinct().count(),
        "registered_today": today_traffic.filter(is_authenticated=True).values("user").distinct().count(),
        "guests_today": today_traffic.filter(is_bot=False, is_authenticated=False).values("visitor_id").distinct().count(),
        "bots_today": today_traffic.filter(is_bot=True).count(),
    }
    context = _panel_context(
        request,
        page_title="نظرة عامة",
        stats=stats,
        traffic_stats=traffic_stats,
        recent_orders=recent_orders,
        low_stock_products=product_qs.filter(is_active=True, is_coming_soon=False, stock_quantity__lte=5).order_by("stock_quantity")[:6],
        recent_messages=messages_qs.order_by("-created_at")[:5],
        status_counts=status_counts,
        dashboard_access=access,
    )
    return render(request, "controlpanel/index.html", context)


@staff_required
def traffic_analytics(request):
    now = timezone.now()
    today = timezone.localdate()

    period = request.GET.get("period", "7days").strip()
    start_date_str = request.GET.get("start_date", "").strip()
    end_date_str = request.GET.get("end_date", "").strip()

    qs = VisitLog.objects.all().select_related("user")

    if period == "today":
        qs = qs.filter(created_at__date=today)
        period_label = "اليوم"
    elif period == "yesterday":
        yesterday = today - timedelta(days=1)
        qs = qs.filter(created_at__date=yesterday)
        period_label = "أمس"
    elif period == "7days":
        qs = qs.filter(created_at__gte=now - timedelta(days=7))
        period_label = "آخر 7 أيام"
    elif period == "30days":
        qs = qs.filter(created_at__gte=now - timedelta(days=30))
        period_label = "آخر 30 يوم"
    elif period == "month":
        qs = qs.filter(created_at__date__gte=today.replace(day=1))
        period_label = "هذا الشهر"
    elif period == "custom":
        period_label = "فترة مخصصة"
        if start_date_str:
            try:
                s_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
                qs = qs.filter(created_at__date__gte=s_date)
            except ValueError:
                pass
        if end_date_str:
            try:
                e_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
                qs = qs.filter(created_at__date__lte=e_date)
            except ValueError:
                pass
    elif period == "all":
        period_label = "كل الأوقات"
    else:
        period = "7days"
        qs = qs.filter(created_at__gte=now - timedelta(days=7))
        period_label = "آخر 7 أيام"

    base_qs = qs

    path_type = request.GET.get("path_type", "").strip()
    if path_type and path_type != "all":
        qs = qs.filter(path_type=path_type)

    user_type = request.GET.get("user_type", "all").strip()
    if user_type == "human":
        qs = qs.filter(is_bot=False)
    elif user_type == "registered":
        qs = qs.filter(is_authenticated=True)
    elif user_type == "guest":
        qs = qs.filter(is_bot=False, is_authenticated=False)
    elif user_type == "bot":
        qs = qs.filter(is_bot=True)

    device = request.GET.get("device", "").strip()
    if device and device != "all":
        qs = qs.filter(device_type=device)

    status = request.GET.get("status", "").strip()
    if status == "200":
        qs = qs.filter(status_code=200)
    elif status == "404":
        qs = qs.filter(status_code=404)
    elif status == "500":
        qs = qs.filter(status_code__gte=500)
    elif status == "3xx":
        qs = qs.filter(status_code__gte=300, status_code__lt=400)

    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(ip_address__icontains=q)
            | Q(path__icontains=q)
            | Q(user__username__icontains=q)
            | Q(bot_name__icontains=q)
            | Q(referer__icontains=q)
        )

    # Calculate overall KPIs on base_qs
    total_views = base_qs.count()
    unique_visitors = base_qs.values("visitor_id").distinct().count()

    human_views = base_qs.filter(is_bot=False).count()
    human_visitors = base_qs.filter(is_bot=False).values("visitor_id").distinct().count()

    registered_views = base_qs.filter(is_authenticated=True).count()
    registered_users = base_qs.filter(is_authenticated=True).values("user").distinct().count()

    guest_views = base_qs.filter(is_bot=False, is_authenticated=False).count()
    guest_visitors = base_qs.filter(is_bot=False, is_authenticated=False).values("visitor_id").distinct().count()

    bot_hits = base_qs.filter(is_bot=True).count()
    bot_crawlers = base_qs.filter(is_bot=True).values("bot_name").distinct().count()

    human_pct = round((human_views / total_views * 100) if total_views else 0, 1)
    bot_pct = round((bot_hits / total_views * 100) if total_views else 0, 1)
    reg_pct = round((registered_views / total_views * 100) if total_views else 0, 1)
    guest_pct = round((guest_views / total_views * 100) if total_views else 0, 1)

    # Top Visited Pages
    top_pages = list(
        base_qs.filter(is_bot=False)
        .values("path")
        .annotate(views=models.Count("id"), visitors=models.Count("visitor_id", distinct=True))
        .order_by("-views")[:10]
    )
    max_page_views = top_pages[0]["views"] if top_pages else 1
    for p in top_pages:
        p["pct"] = round((p["views"] / max_page_views) * 100)

    # Top Referrers
    raw_referrers = list(
        base_qs.filter(is_bot=False)
        .exclude(referer="")
        .values("referer")
        .annotate(count=models.Count("id"))
        .order_by("-count")[:10]
    )
    top_referrers = []
    max_ref = raw_referrers[0]["count"] if raw_referrers else 1
    for r in raw_referrers:
        top_referrers.append({
            "url": r["referer"],
            "count": r["count"],
            "pct": round((r["count"] / max_ref) * 100),
        })

    # Devices & Browsers
    device_counts = list(
        base_qs.filter(is_bot=False)
        .values("device_type")
        .annotate(count=models.Count("id"))
        .order_by("-count")
    )
    max_dev = sum(d["count"] for d in device_counts) or 1
    for d in device_counts:
        d["pct"] = round((d["count"] / max_dev) * 100, 1)

    browser_counts = list(
        base_qs.filter(is_bot=False)
        .values("browser")
        .annotate(count=models.Count("id"))
        .order_by("-count")[:6]
    )
    max_br = sum(b["count"] for b in browser_counts) or 1
    for b in browser_counts:
        b["pct"] = round((b["count"] / max_br) * 100, 1)

    # Top Bots
    top_bots = list(
        base_qs.filter(is_bot=True)
        .values("bot_name")
        .annotate(count=models.Count("id"))
        .order_by("-count")[:8]
    )
    max_bot = top_bots[0]["count"] if top_bots else 1
    for b in top_bots:
        b["pct"] = round((b["count"] / max_bot) * 100)

    # Timeline points
    timeline_days = 7 if period in ("today", "yesterday", "7days") else 14
    timeline_start = today - timedelta(days=timeline_days - 1)

    day_views = {
        row["created_at__date"]: row["views"]
        for row in base_qs.filter(created_at__date__gte=timeline_start)
        .values("created_at__date")
        .annotate(views=models.Count("id"))
    }
    day_visitors = {
        row["created_at__date"]: row["visitors"]
        for row in base_qs.filter(created_at__date__gte=timeline_start, is_bot=False)
        .values("created_at__date")
        .annotate(visitors=models.Count("visitor_id", distinct=True))
    }
    day_bots = {
        row["created_at__date"]: row["bots"]
        for row in base_qs.filter(created_at__date__gte=timeline_start, is_bot=True)
        .values("created_at__date")
        .annotate(bots=models.Count("id"))
    }

    timeline = []
    max_t_views = max(day_views.values(), default=1)
    for i in range(timeline_days):
        d = timeline_start + timedelta(days=i)
        v = day_views.get(d, 0)
        u = day_visitors.get(d, 0)
        b = day_bots.get(d, 0)
        timeline.append({
            "date": d,
            "label": d.strftime("%m/%d"),
            "views": v,
            "visitors": u,
            "bots": b,
            "height": round((v / max_t_views) * 100) if max_t_views else 0,
        })

    # Pagination
    filtered_count = qs.count()
    paginator = Paginator(qs, 30)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)

    query_params = request.GET.copy()
    if "page" in query_params:
        query_params.pop("page")
    preserved_query = query_params.urlencode()

    context = _panel_context(
        request,
        active="traffic",
        page_title="سجل الزيارات والتحليلات",
        period=period,
        period_label=period_label,
        start_date=start_date_str,
        end_date=end_date_str,
        user_type=user_type,
        path_type=path_type,
        device=device,
        status=status,
        search_query=q,
        preserved_query=preserved_query,
        stats={
            "total_views": total_views,
            "unique_visitors": unique_visitors,
            "human_views": human_views,
            "human_visitors": human_visitors,
            "registered_views": registered_views,
            "registered_users": registered_users,
            "guest_views": guest_views,
            "guest_visitors": guest_visitors,
            "bot_hits": bot_hits,
            "bot_crawlers": bot_crawlers,
            "human_pct": human_pct,
            "bot_pct": bot_pct,
            "reg_pct": reg_pct,
            "guest_pct": guest_pct,
        },
        top_pages=top_pages,
        top_referrers=top_referrers,
        device_counts=device_counts,
        browser_counts=browser_counts,
        top_bots=top_bots,
        timeline=timeline,
        page_obj=page_obj,
        filtered_count=filtered_count,
    )
    return render(request, "controlpanel/traffic_analytics.html", context)


@staff_required
def traffic_export_csv(request):
    now = timezone.now()
    today = timezone.localdate()

    period = request.GET.get("period", "7days").strip()
    start_date_str = request.GET.get("start_date", "").strip()
    end_date_str = request.GET.get("end_date", "").strip()

    qs = VisitLog.objects.all().select_related("user")

    if period == "today":
        qs = qs.filter(created_at__date=today)
    elif period == "yesterday":
        yesterday = today - timedelta(days=1)
        qs = qs.filter(created_at__date=yesterday)
    elif period == "7days":
        qs = qs.filter(created_at__gte=now - timedelta(days=7))
    elif period == "30days":
        qs = qs.filter(created_at__gte=now - timedelta(days=30))
    elif period == "month":
        qs = qs.filter(created_at__date__gte=today.replace(day=1))
    elif period == "custom":
        if start_date_str:
            try:
                qs = qs.filter(created_at__date__gte=datetime.strptime(start_date_str, "%Y-%m-%d").date())
            except ValueError:
                pass
        if end_date_str:
            try:
                qs = qs.filter(created_at__date__lte=datetime.strptime(end_date_str, "%Y-%m-%d").date())
            except ValueError:
                pass

    path_type = request.GET.get("path_type", "").strip()
    if path_type and path_type != "all":
        qs = qs.filter(path_type=path_type)

    user_type = request.GET.get("user_type", "all").strip()
    if user_type == "human":
        qs = qs.filter(is_bot=False)
    elif user_type == "registered":
        qs = qs.filter(is_authenticated=True)
    elif user_type == "guest":
        qs = qs.filter(is_bot=False, is_authenticated=False)
    elif user_type == "bot":
        qs = qs.filter(is_bot=True)

    device = request.GET.get("device", "").strip()
    if device and device != "all":
        qs = qs.filter(device_type=device)

    status = request.GET.get("status", "").strip()
    if status == "200":
        qs = qs.filter(status_code=200)
    elif status == "404":
        qs = qs.filter(status_code=404)
    elif status == "500":
        qs = qs.filter(status_code__gte=500)
    elif status == "3xx":
        qs = qs.filter(status_code__gte=300, status_code__lt=400)

    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(ip_address__icontains=q)
            | Q(path__icontains=q)
            | Q(user__username__icontains=q)
            | Q(bot_name__icontains=q)
            | Q(referer__icontains=q)
        )

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response.write("\ufeff")
    response["Content-Disposition"] = f'attachment; filename="traffic_logs_{today}.csv"'
    writer = csv.writer(response)

    writer.writerow([
        "التاريخ والوقت",
        "عنوان IP",
        "نوع الزائر",
        "اسم المستخدم",
        "اسم الروبوت",
        "المسار",
        "طريقة الطلب",
        "كود الاستجابة",
        "نوع الجهاز",
        "المتصفح",
        "نظام التشغيل",
        "المصدر",
        "وقت الاستجابة (ms)",
        "معرف الزائر",
    ])

    for row in qs.order_by("-created_at")[:5000]:
        v_type = "روبوت" if row.is_bot else ("مسجل" if row.is_authenticated else "ضيف")
        u_name = row.user.username if row.user else ""
        writer.writerow([
            date_format(timezone.localtime(row.created_at), "Y-m-d H:i:s"),
            row.ip_address or "",
            v_type,
            u_name,
            row.bot_name or "",
            row.path,
            row.method,
            row.status_code,
            row.device_type,
            row.browser,
            row.os,
            row.referer or "",
            row.response_time_ms or "",
            row.visitor_id or "",
        ])

    return response


@staff_required
def traffic_log_detail(request, pk):
    log = get_object_or_404(VisitLog.objects.select_related("user"), pk=pk)
    return JsonResponse({
        "id": log.pk,
        "created_at": date_format(timezone.localtime(log.created_at), "Y-m-d H:i:s"),
        "ip_address": log.ip_address or "—",
        "visitor_id": log.visitor_id or "—",
        "user": log.user.username if log.user else None,
        "is_authenticated": log.is_authenticated,
        "is_bot": log.is_bot,
        "bot_name": log.bot_name or "—",
        "path": log.path,
        "method": log.method,
        "status_code": log.status_code,
        "referer": log.referer or "—",
        "query_string": log.query_string or "—",
        "device_type": log.device_type,
        "browser": log.browser or "—",
        "browser_version": log.browser_version or "—",
        "os": log.os or "—",
        "user_agent": log.user_agent or "—",
        "path_type": log.get_path_type_display(),
        "response_time_ms": log.response_time_ms or "—",
    })



def _apply_filters(request, queryset, config):
    q = request.GET.get("q", "").strip()
    if q and config.get("search"):
        query = Q()
        for field in config["search"]:
            query |= Q(**{f"{field}__icontains": q})
        queryset = queryset.filter(query)
    for name in config.get("filters", ()):
        value = request.GET.get(name, "")
        if value != "":
            queryset = queryset.filter(**{name: value})
    if config.get("distinct"):
        queryset = queryset.distinct()
    return queryset, q


def _filter_options(request, config):
    options = []
    model = config["model"]
    for name in config.get("filters", ()):
        field = model._meta.get_field(name)
        values = []
        if isinstance(field, models.BooleanField):
            values = [("1", "نعم"), ("0", "لا")]
        elif field.choices:
            values = [(value, CHOICE_LABELS.get(value, label)) for value, label in field.choices]
        elif isinstance(field, (models.ForeignKey, models.ManyToManyField)):
            values = [(str(item.pk), str(item)) for item in field.remote_field.model.objects.all()[:200]]
        options.append({"name": name, "label": _field_label(model, name), "values": values, "selected": request.GET.get(name, "")})
    return options


def _export_csv(queryset, config):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response.write("\ufeff")
    response["Content-Disposition"] = f'attachment; filename="{config["model"]._meta.model_name}.csv"'
    writer = csv.writer(response)
    writer.writerow([_field_label(config["model"], name) for name in config["list"]])
    for obj in queryset.iterator(chunk_size=2000):
        row = []
        for name in config["list"]:
            displayed = _raw_display(obj, name)
            row.append(displayed.get("text", "") if isinstance(displayed, dict) else displayed)
        writer.writerow(row)
    return response


def _bulk_action(request, queryset, config):
    ids = request.POST.getlist("selected")
    action = request.POST.get("action")
    selected = queryset.filter(pk__in=ids)
    if not ids:
        messages.warning(request, "اختر عنصرًا واحدًا على الأقل.")
        return
    if action in ("activate", "deactivate") and any(field.name == "is_active" for field in config["model"]._meta.fields):
        _require(request, config, "change")
        count = selected.update(is_active=action == "activate")
        messages.success(request, f"تم تحديث {count} عنصر بنجاح.")
    elif action == "mark_read" and config["model"] is ContactMessage:
        _require(request, config, "change")
        count = selected.update(is_read=True)
        messages.success(request, f"تم تعليم {count} رسالة كمقروءة.")
    elif action == "retry_notifications" and config["model"]._meta.model_name == "ordernotification":
        _require(request, config, "change")
        sent = sum(1 for item in selected if send_order_notifications(item.order_id))
        messages.success(request, f"تم إرسال {sent} من أصل {selected.count()} إشعار.")
    elif action == "delete":
        _require(request, config, "delete")
        try:
            count = selected.count()
            selected.delete()
            messages.success(request, f"تم حذف {count} عنصر.")
        except ProtectedError:
            messages.error(request, "تعذر الحذف لأن بعض العناصر مرتبطة ببيانات أخرى.")
    else:
        messages.error(request, "الإجراء المحدد غير متاح لهذا القسم.")


ORDERABLE_PRODUCTS = ("products", "homepage-products")


@staff_required
@require_http_methods(["GET", "POST"])
@never_cache
def reorder_products(request, resource):
    if resource not in ORDERABLE_PRODUCTS:
        raise Http404
    config = _config_or_404(resource)
    _require(request, config)
    _require(request, config, "change")
    model = config["model"]
    if request.method == "POST":
        with transaction.atomic():
            items = model.objects.select_for_update().only("pk", "sort_order")
            by_id = {str(item.pk): item for item in items}
            order = request.POST.get("order", "").split(",")
            if request.POST.get("original") != ",".join(by_id):
                messages.warning(request, "تغيّرت القائمة أثناء التعديل. راجع الترتيب الحالي وحاول مرة أخرى.")
                return redirect("controlpanel:reorder", resource=resource)
            if len(order) != len(by_id) or set(order) != by_id.keys():
                return HttpResponse("قائمة المنتجات غير صالحة.", status=400)
            changed = []
            for position, key in enumerate(order, start=1):
                item = by_id[key]
                if item.sort_order != position:
                    item.sort_order = position
                    changed.append(item)
            model.objects.bulk_update(changed, ["sort_order"], batch_size=250)
        messages.success(request, "تم حفظ ترتيب العرض.")
        return redirect("controlpanel:list", resource=resource)

    rows = []
    for item in _queryset(config):
        product = item if resource == "products" else item.product
        rows.append({"id": item.pk, "product": product, "active": item.is_active and product.is_active})
    return render(request, "controlpanel/reorder.html", _panel_context(
        request, active=resource, page_title="ترتيب العرض", resource=resource,
        config=config, rows=rows, original=",".join(str(row["id"]) for row in rows),
    ))


@staff_required
def resource_list(request, resource):
    config = _config_or_404(resource)
    _require(request, config)
    queryset, q = _apply_filters(request, _queryset(config), config)
    if request.GET.get("export") == "csv":
        return _export_csv(queryset, config)
    if request.method == "POST":
        _bulk_action(request, queryset, config)
        return redirect("controlpanel:list", resource=resource)
    if config.get("singleton") and queryset.count() == 1:
        return redirect("controlpanel:edit", resource=resource, pk=queryset.first().pk)
    page = Paginator(queryset, 25).get_page(request.GET.get("page"))
    preserved_query = request.GET.copy()
    preserved_query.pop("page", None)
    preserved_query.pop("export", None)
    columns = [{"name": name, "label": _field_label(config["model"], name)} for name in config["list"]]
    rows = [{"object": obj, "cells": [_raw_display(obj, name) for name in config["list"]]} for obj in page]
    if resource == "orders":
        order_ids = [order.pk for order in page.object_list]
        order_map = {
            order.pk: order
            for order in Order.objects.filter(pk__in=order_ids).prefetch_related("items")
        }
        page.object_list = [order_map[order.pk] for order in page.object_list]
        for order in page.object_list:
            order.panel_status = CHOICE_LABELS.get(order.status, order.get_status_display())
            order.panel_payment_status = CHOICE_LABELS.get(order.payment_status, order.get_payment_status_display())
        order_context = _panel_context(
            request,
            active=resource,
            page_title="الطلبات",
            config=config,
            resource=resource,
            page=page,
            query=q,
            filter_options=_filter_options(request, config),
            can_change=_allowed(request, config, "change"),
            query_string=preserved_query.urlencode(),
        )
        return render(request, "controlpanel/order_list.html", order_context)

    context = _panel_context(
        request,
        active=resource,
        page_title=config["label"],
        config=config,
        resource=resource,
        page=page,
        columns=columns,
        rows=rows,
        query=q,
        filter_options=_filter_options(request, config),
        can_add=_allowed(request, config, "add") and not (config.get("singleton") and config["model"].objects.exists()),
        can_reorder=resource in ORDERABLE_PRODUCTS and _allowed(request, config, "change"),
        can_change=_allowed(request, config, "change"),
        can_delete=_allowed(request, config, "delete"),
        supports_active=any(field.name == "is_active" for field in config["model"]._meta.fields),
        query_string=preserved_query.urlencode(),
    )
    return render(request, "controlpanel/resource_list.html", context)


@staff_required
def resource_form(request, resource, pk=None):
    config = _config_or_404(resource)
    action = "change" if pk else "add"
    if config["model"] is Order and pk and request.method == "GET":
        _require(request, config, "view")
    else:
        _require(request, config, action)
    if config["model"] in (SpecificationTemplate, WarrantyTemplate):
        _require(request, RESOURCES["products"], "change")
    if not pk and config.get("singleton") and config["model"].objects.exists():
        existing = config["model"].objects.first()
        return redirect("controlpanel:edit", resource=resource, pk=existing.pk)
    instance = get_object_or_404(config["model"], pk=pk) if pk else None
    previous_order_status = instance.status if isinstance(instance, Order) else None
    FormClass = form_for(config)
    form = FormClass(request.POST or None, request.FILES or None, instance=instance)
    length_formset = None
    gallery_images = []
    gallery_primary = ""
    can_add_gallery_images = False
    can_delete_gallery_images = False
    gallery_errors = []
    deleted_gallery_ids = []
    delete_main_image = False
    old_main = None
    main_image_data = None
    main_image_name = ""
    if config["model"] is Product:
        can_add_gallery_images = request.user.has_perm("catalog.add_productimage")
        can_delete_gallery_images = request.user.has_perm("catalog.delete_productimage")
        gallery_primary = request.POST.get("gallery_primary", "current") if request.method == "POST" else "current"
        main_image_upload = request.FILES.get("main_image")
        delete_main_image = request.method == "POST" and request.POST.get("delete_main_image") == "1"
        requested_gallery_deletions = request.POST.getlist("delete_gallery_images")
        if requested_gallery_deletions:
            if not can_delete_gallery_images:
                gallery_errors.append("ليس لديك صلاحية حذف صور المنتجات.")
            elif not instance or any(not image_id.isdecimal() for image_id in requested_gallery_deletions):
                gallery_errors.append("اختيار الصور المراد حذفها غير صالح.")
            else:
                deleted_gallery_ids = list(dict.fromkeys(requested_gallery_deletions))
                if instance.images.filter(pk__in=deleted_gallery_ids).count() != len(deleted_gallery_ids):
                    gallery_errors.append("إحدى الصور المختارة لا تتبع هذا المنتج.")
        if delete_main_image and (not instance or not instance.main_image):
            gallery_errors.append("لا توجد صورة رئيسية لحذفها.")
        if delete_main_image and main_image_upload:
            gallery_errors.append("ارفع صورة جديدة أو اختر حذف الصورة الرئيسية، وليس الاثنين معًا.")
        if delete_main_image and gallery_primary == "current":
            gallery_primary = ""
        if main_image_upload and main_image_upload.size <= MAX_IMAGE_SIZE:
            main_image_upload.seek(0)
            main_image_data = main_image_upload.read()
            main_image_name = main_image_upload.name
            main_image_upload.seek(0)
        if isinstance(instance, Product) and instance.main_image and (
            main_image_upload or gallery_primary not in ("", "current")
        ) and not delete_main_image:
            with instance.main_image.open("rb") as stored:
                old_main = ContentFile(stored.read(), name=Path(instance.main_image.name).name)
        if request.method == "POST" and can_add_gallery_images:
            image_field = forms.ImageField(validators=[validate_image_size])
            for uploaded in request.FILES.getlist("gallery_images"):
                try:
                    image_field.clean(uploaded)
                    uploaded.seek(0)
                    gallery_images.append(uploaded)
                except forms.ValidationError as error:
                    gallery_errors.append(f"{uploaded.name}: {error.messages[0]}")
        elif request.method == "POST" and request.FILES.getlist("gallery_images"):
            gallery_errors.append("ليس لديك صلاحية إضافة صور للمنتجات.")
        if request.method == "POST" and gallery_primary not in ("", "current"):
            if request.FILES.get("main_image"):
                gallery_errors.append("اختر طريقة واحدة لتحديد الصورة الرئيسية: رفع مباشر أو اختيار من المعرض.")
            if gallery_primary.startswith("existing:"):
                image_id = gallery_primary.partition(":")[2]
                if not instance or not image_id.isdecimal() or not instance.images.filter(pk=image_id).exists():
                    gallery_errors.append("الصورة الرئيسية المختارة لا تتبع هذا المنتج.")
                elif image_id in deleted_gallery_ids:
                    gallery_errors.append("لا يمكن تعيين صورة للحذف كصورة رئيسية.")
            elif gallery_primary.startswith("new:"):
                image_index = gallery_primary.partition(":")[2]
                if not can_add_gallery_images or not image_index.isdecimal() or int(image_index) >= len(gallery_images):
                    gallery_errors.append("اختر صورة مرفوعة صالحة لتكون الرئيسية.")
            else:
                gallery_errors.append("اختيار الصورة الرئيسية غير صالح.")
        can_manage_lengths = (
            request.user.has_perm("catalog.add_productvariant")
            and request.user.has_perm("catalog.change_productvariant")
        )
        if can_manage_lengths:
            FormSet = product_length_formset(
                can_delete=request.user.has_perm("catalog.delete_productvariant")
            )
            length_formset = FormSet(
                request.POST or None,
                instance=form.instance,
                prefix="lengths",
            )
    forms_are_valid = form.is_valid()
    if forms_are_valid and main_image_data is not None:
        main_image_copy = ContentFile(main_image_data, name=main_image_name)
        form.cleaned_data["main_image"] = main_image_copy
        form.instance.main_image = main_image_copy
    for error in gallery_errors:
        form.add_error(None, error)
    if gallery_errors:
        forms_are_valid = False
    if length_formset is not None:
        forms_are_valid = length_formset.is_valid() and forms_are_valid
    if request.method == "POST" and forms_are_valid:
        if isinstance(instance, User) and instance == request.user and (not form.cleaned_data.get("is_active") or not form.cleaned_data.get("is_staff")):
            form.add_error("is_staff", "لا يمكنك تعطيل حسابك الإداري الحالي أو إزالة صفة الموظف منه.")
        else:
            with transaction.atomic():
                obj = form.save()
                if isinstance(obj, Product):
                    order = obj.images.aggregate(max_order=Max("sort_order"))["max_order"] or 0
                    if old_main is not None:
                        order += 1
                        ProductImage.objects.create(product=obj, image=old_main, alt_text=obj.name, alt_text_ar=obj.name_ar, sort_order=order)
                    new_gallery = []
                    for uploaded in gallery_images:
                        order += 1
                        new_gallery.append(ProductImage.objects.create(product=obj, image=uploaded, alt_text=obj.name, alt_text_ar=obj.name_ar, sort_order=order))
                    selected = None
                    if gallery_primary.startswith("existing:"):
                        selected = obj.images.get(pk=int(gallery_primary.partition(":")[2]))
                    elif gallery_primary.startswith("new:"):
                        selected = new_gallery[int(gallery_primary.partition(":")[2])]
                    elif not obj.main_image and new_gallery:
                        selected = new_gallery[0]
                    if selected:
                        with selected.image.open("rb") as stored:
                            obj.main_image = ContentFile(stored.read(), name=Path(selected.image.name).name)
                        obj.save(update_fields=("main_image",))
                    elif delete_main_image:
                        obj.main_image = ""
                        obj.save(update_fields=("main_image",))
                    if deleted_gallery_ids:
                        for image in obj.images.filter(pk__in=deleted_gallery_ids):
                            image.image.delete(save=False)
                            image.delete()
                if length_formset is not None:
                    length_formset.instance = obj
                    length_formset.save()
                if isinstance(obj, Order) and obj.status == "cancelled" and previous_order_status != "cancelled":
                    restore_order_stock(obj.pk)
            messages.success(request, f"تم حفظ {config['singular']} بنجاح.")
            if request.POST.get("save_continue"):
                return redirect("controlpanel:edit", resource=resource, pk=obj.pk)
            return redirect("controlpanel:list", resource=resource)
    context = _panel_context(
        request,
        active=resource,
        page_title=f"{'تعديل' if pk else 'إضافة'} {config['singular']}",
        config=config,
        resource=resource,
        form=form,
        length_formset=length_formset,
        gallery_images=instance.images.all() if isinstance(instance, Product) else (),
        can_add_gallery_images=can_add_gallery_images,
        can_delete_gallery_images=can_delete_gallery_images,
        product_content_fields=(
            "specifications_text", "specifications_text_ar", "specification_template",
            "warranty_text", "warranty_text_ar", "warranty_template",
        ) if config["model"] is Product else (),
        object=instance,
        can_change=bool(instance and _allowed(request, config, "change")),
        can_delete=bool(instance and _allowed(request, config, "delete") and instance != request.user),
    )
    if isinstance(instance, Order):
        context["order_items"] = instance.items.select_related("product", "variant").all()
        context["status_label"] = CHOICE_LABELS.get(instance.status, instance.get_status_display())
        context["payment_status_label"] = CHOICE_LABELS.get(instance.payment_status, instance.get_payment_status_display())
        return render(request, "controlpanel/order_detail.html", context)
    return render(request, "controlpanel/resource_form.html", context)


@staff_required
def resource_delete(request, resource, pk):
    config = _config_or_404(resource)
    _require(request, config, "delete")
    obj = get_object_or_404(config["model"], pk=pk)
    if obj == request.user:
        messages.error(request, "لا يمكنك حذف حسابك المستخدم حاليًا.")
        return redirect("controlpanel:edit", resource=resource, pk=pk)
    if request.method == "POST":
        try:
            obj.delete()
            messages.success(request, f"تم حذف {config['singular']} بنجاح.")
            return redirect("controlpanel:list", resource=resource)
        except ProtectedError:
            messages.error(request, "تعذر الحذف لأن هذا العنصر مرتبط ببيانات أخرى.")
    context = _panel_context(request, active=resource, page_title="تأكيد الحذف", config=config, resource=resource, object=obj)
    return render(request, "controlpanel/confirm_delete.html", context)
