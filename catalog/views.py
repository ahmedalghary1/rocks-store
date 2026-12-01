from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from .models import Category, Product
from core.seo import absolute_url, product_schema, breadcrumbs_schema


def product_list(request, slug=None):
    products = Product.objects.filter(is_active=True, category__is_active=True).select_related("category").prefetch_related("variants")
    category_slug = slug or request.GET.get("category")
    default_category_filter = set(request.GET).issubset({"category", "sort"}) and request.GET.get("sort", "newest") == "newest"
    if not slug and category_slug and default_category_filter:
        category = get_object_or_404(Category, slug=category_slug, is_active=True)
        return redirect(category.get_absolute_url(), permanent=True)
    category = get_object_or_404(Category, slug=slug, is_active=True) if slug else None
    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", "newest")
    if category_slug:
        products = products.filter(category__slug=category_slug)
    if query:
        products = products.filter(Q(name__icontains=query) | Q(name_ar__icontains=query) | Q(short_description__icontains=query) | Q(short_description_ar__icontains=query) | Q(sku__icontains=query))
    if request.GET.get("available") == "1":
        products = products.filter(is_coming_soon=False).filter(
            Q(variants__isnull=True, stock_quantity__gt=0)
            | Q(variants__is_active=True, variants__stock_quantity__gt=0)
        ).distinct()
    sort_map = {"newest": "-created_at", "price-low": "price", "price-high": "-price", "name": "name"}
    products = products.order_by(sort_map.get(sort, "-created_at"))
    page_obj = Paginator(products, 24).get_page(request.GET.get("page"))
    requested_page = request.GET.get("page", "")
    valid_page = not requested_page or (requested_page.isdigit() and int(requested_page) == page_obj.number)
    return render(request, "catalog/product_list.html", {
        "page_obj": page_obj,
        "categories": Category.objects.filter(is_active=True),
        "selected_category": category_slug,
        "category": category,
        "breadcrumbs_json_ld": breadcrumbs_schema(request, category),
        "listing_indexable": valid_page and not any(key != "page" for key in request.GET),
    })


def product_detail(request, slug):
    product = get_object_or_404(Product.objects.select_related("category", "specification_template", "warranty_template").prefetch_related("images", "specifications", "variants"), slug=slug, is_active=True, category__is_active=True)
    related = Product.objects.filter(category=product.category, is_active=True, category__is_active=True).select_related("category").prefetch_related("variants").exclude(pk=product.pk)[:4]
    product_og_image = absolute_url(request, product.main_image.url) if product.main_image else None
    return render(request, "catalog/product_detail.html", {
        "product": product, "related_products": related, "product_og_image": product_og_image,
        "gallery_count": len(product.images.all()) + bool(product.main_image),
        "product_json_ld": product_schema(request, product),
        "breadcrumbs_json_ld": breadcrumbs_schema(request, product.category, product),
        "product_videos": product.videos.filter(is_active=True).exclude(video="").select_related("product"),
    })


def quick_view(request, slug):
    product = get_object_or_404(Product.objects.select_related("category").prefetch_related("variants"), slug=slug, is_active=True, category__is_active=True)
    return render(request, "catalog/quick_view.html", {"product": product})


def suggestions(request):
    query = request.GET.get("q", "").strip()[:80]
    if len(query) < 2:
        return JsonResponse({"results": []})
    products = Product.objects.filter(is_active=True, category__is_active=True).filter(
        Q(name__icontains=query) | Q(name_ar__icontains=query) | Q(sku__icontains=query)
    ).select_related("category")[:6]
    return JsonResponse({"results": [{"name": p.display_name, "price": str(p.price) if p.price is not None else None, "category": p.category.display_name, "url": p.get_absolute_url()} for p in products]})
