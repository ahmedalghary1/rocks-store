import hashlib
import logging
from xml.etree import ElementTree as ET

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import connection, transaction
from django.db.models import Case, Exists, F, IntegerField, Prefetch, Q, Value, When
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils import translation
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from catalog.models import Category, HomepageProduct, Product, ProductVideo
from marketing.models import Banner, Subscriber
from .forms import ContactForm, NewsletterForm
from .seo import absolute_url, faq_context, language_urls

logger = logging.getLogger(__name__)


def _rate_key(request, action):
    identity = request.META.get("REMOTE_ADDR", "unknown")
    digest = hashlib.sha256(identity.encode()).hexdigest()[:20]
    return f"rate:{action}:{digest}"


def home(request):
    products = Product.objects.filter(is_active=True, category__is_active=True).select_related("category")
    now = timezone.now()
    banner = Banner.objects.filter(is_active=True, location="hero").filter(
        Q(start_date__isnull=True) | Q(start_date__lte=now),
        Q(end_date__isnull=True) | Q(end_date__gte=now),
    ).first()
    active_homepage_products = HomepageProduct.objects.filter(
        is_active=True,
        product__is_active=True,
        product__category__is_active=True,
    )
    homepage_products = (
        products.annotate(_has_active_homepage=Exists(active_homepage_products))
        .filter(
            Q(homepage_placement__is_active=True)
            | Q(_has_active_homepage=False, is_featured=True)
        )
        .annotate(
            _homepage_order=Case(
                When(
                    homepage_placement__is_active=True,
                    then=F("homepage_placement__sort_order"),
                ),
                default=Value(0),
                output_field=IntegerField(),
            )
        )
        .order_by("_homepage_order", "homepage_placement__pk", "sort_order", "-created_at", "-pk")[:8]
    )
    return render(request, "core/home.html", {
        "featured_products": homepage_products,
        "marketing_banner": banner,
        "product_videos": ProductVideo.objects.filter(
            is_active=True, show_on_homepage=True,
            products__is_active=True, products__category__is_active=True,
        ).exclude(video="").distinct().prefetch_related(
            Prefetch("products", queryset=products.order_by("pk"), to_attr="public_products"),
        ),
        **faq_context(),
    })


def about(request):
    return render(request, "core/about.html")


def buying_guide(request):
    return render(request, "core/buying_guide.html", faq_context())


def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            if not cache.add(_rate_key(request, "contact"), True, timeout=60):
                form.add_error(None, "Please wait one minute before sending another message.")
            else:
                contact_message = form.save()
                if settings.ORDER_NOTIFICATION_EMAIL:
                    transaction.on_commit(lambda: _notify_contact(contact_message.pk))
                messages.success(request, "Your message has been received. The ROCKS team will contact you shortly.")
                return redirect("core:contact")
    return render(request, "core/contact.html", {"form": form})


def _notify_contact(message_id):
    from .models import ContactMessage
    item = ContactMessage.objects.get(pk=message_id)
    try:
        send_mail(
            f"Contact message: {item.subject}",
            f"Name: {item.name}\nPhone: {item.phone}\nEmail: {item.email}\n\n{item.message}",
            settings.DEFAULT_FROM_EMAIL, [settings.ORDER_NOTIFICATION_EMAIL], fail_silently=False,
        )
    except Exception:
        logger.exception("Could not send contact notification %s", message_id)


@require_POST
def newsletter_subscribe(request):
    form = NewsletterForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid email address.")
    elif not cache.add(_rate_key(request, "newsletter"), True, timeout=30):
        messages.error(request, "Please wait before trying again.")
    else:
        subscriber, created = Subscriber.objects.get_or_create(email=form.cleaned_data["email"].lower())
        if not subscriber.is_active:
            subscriber.is_active = True
            subscriber.save(update_fields=("is_active",))
        messages.success(request, "You have successfully subscribed." if created else "This email is already subscribed.")
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect("core:home")


def wishlist(request):
    ids = request.session.get("wishlist", [])[:100]
    products = Product.objects.filter(id__in=ids, is_active=True, category__is_active=True).select_related("category").prefetch_related("variants")
    return render(request, "core/wishlist.html", {"products": products})


@require_POST
def wishlist_toggle(request, product_id):
    get_object_or_404(Product, pk=product_id, is_active=True, category__is_active=True)
    wishlist = list(dict.fromkeys(request.session.get("wishlist", [])))[:100]
    if product_id in wishlist:
        wishlist.remove(product_id)
        active = False
    else:
        if len(wishlist) >= 100:
            return JsonResponse({"ok": False, "message": "Your wishlist has reached its limit."}, status=400)
        wishlist.append(product_id)
        active = True
    request.session["wishlist"] = wishlist
    return JsonResponse({"ok": True, "active": active, "count": len(wishlist)})


def sitemap(request):
    if request.path != "/sitemap.xml":
        return redirect("/sitemap.xml", permanent=True)
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    image_namespace = "http://www.google.com/schemas/sitemap-image/1.1"
    ET.register_namespace("", namespace)
    ET.register_namespace("image", image_namespace)
    xhtml_namespace = "http://www.w3.org/1999/xhtml"
    ET.register_namespace("xhtml", xhtml_namespace)
    root = ET.Element(f"{{{namespace}}}urlset")

    def add_url(path, lastmod=None, image_url=None, image_title=None):
        node = ET.SubElement(root, f"{{{namespace}}}url")
        ET.SubElement(node, f"{{{namespace}}}loc").text = absolute_url(request, path)
        for code, url in language_urls(request, path).items():
            ET.SubElement(node, f"{{{xhtml_namespace}}}link", rel="alternate", hreflang="ar-EG" if code == "ar" else "en", href=url)
        if lastmod:
            ET.SubElement(node, f"{{{namespace}}}lastmod").text = lastmod.date().isoformat()
        if image_url:
            image = ET.SubElement(node, f"{{{image_namespace}}}image")
            ET.SubElement(image, f"{{{image_namespace}}}loc").text = absolute_url(request, image_url)
            if image_title:
                ET.SubElement(image, f"{{{image_namespace}}}title").text = image_title

    categories = list(Category.objects.filter(is_active=True, products__is_active=True).distinct())
    products = list(Product.objects.filter(is_active=True, category__is_active=True).select_related("category"))
    for code in ("en", "ar"):
        with translation.override(code):
            for name in ("core:home", "catalog:list", "core:about", "core:contact", "core:buying_guide", "core:privacy", "core:terms", "core:shipping_policy", "core:returns_policy"):
                add_url(reverse(name))
            for category in categories:
                add_url(category.get_absolute_url(), category.updated_at, category.image.url if category.image else None, category.display_name)
            for product in products:
                add_url(product.get_absolute_url(), product.updated_at, product.main_image.url if product.main_image else None, product.display_name)
    return HttpResponse(ET.tostring(root, encoding="unicode"), content_type="application/xml")


def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return JsonResponse({"status": "ok"})
    except Exception:
        logger.exception("Health check failed")
        return JsonResponse({"status": "unavailable"}, status=503)


def legal_page(request, template_name):
    return render(request, template_name)


def error_404(request, exception):
    return render(request, "404.html", status=404)


def error_500(request):
    return render(request, "500.html", status=500)
