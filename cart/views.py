from django.contrib import messages
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from catalog.models import Product, ProductVariant
from .service import Cart


@never_cache
@require_GET
def session(request):
    """Refresh a WebView's CSRF cookie after a cached/prefetched page fails."""
    # Bootstrap the guest session before retrying its first mutation.
    request.session.get("cart")
    if not request.session.session_key:
        request.session.create()
    return JsonResponse({"csrfToken": get_token(request)})


def detail(request):
    cart = Cart(request)
    return render(request, "cart/cart.html", {"cart": cart, "cart_items": cart.items()})


@require_POST
def add(request, product_id):
    cart = Cart(request)
    try:
        cart.add(product_id, request.POST.get("quantity", 1), request.POST.get("variant_id") or None,
                 car_type=request.POST.get("car_type", ""))
    except (ValueError, Product.DoesNotExist, ProductVariant.DoesNotExist) as exc:
        message = str(exc) or "Could not add this product."
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "message": message}, status=400)
        messages.error(request, message)
        return redirect("cart:detail")
    message = "Product added to cart."
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "message": message, "count": cart.count, "total": str(cart.total)})
    messages.success(request, message)
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect("cart:detail")


@require_POST
def update(request, item_key):
    cart = Cart(request)
    try:
        cart.update(item_key, request.POST.get("quantity", 1))
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            updated_item = next((item for item in cart.items() if item["key"] == str(item_key)), None)
            return JsonResponse({
                "ok": True,
                "message": "Quantity updated.",
                "quantity": updated_item["quantity"] if updated_item else 0,
                "item_total": str(updated_item["total"]) if updated_item else "0.00",
                "count": cart.count,
                "subtotal": str(cart.subtotal),
                "shipping": str(cart.shipping),
                "discount": str(cart.discount),
                "total": str(cart.total),
            })
        messages.success(request, "Quantity updated.")
    except (ValueError, Product.DoesNotExist, ProductVariant.DoesNotExist) as exc:
        message = str(exc) or "Could not update the quantity."
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "message": message}, status=400)
        messages.error(request, message)
    return redirect("cart:detail")


@require_POST
def remove(request, item_key):
    Cart(request).remove(item_key)
    messages.info(request, "Product removed from cart.")
    return redirect("cart:detail")


@require_POST
def apply_coupon(request):
    if Cart(request).apply_coupon(request.POST.get("code", "")):
        messages.success(request, "Coupon applied.")
    else:
        messages.error(request, "This coupon is invalid or does not apply to your cart.")
    return redirect("cart:detail")


@require_POST
def remove_coupon(request):
    Cart(request).remove_coupon()
    messages.info(request, "Coupon removed.")
    return redirect("cart:detail")
