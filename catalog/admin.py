from django.contrib import admin
from django.utils.html import format_html
from .models import Category, HomepageProduct, Product, ProductVideo, ProductAttribute, ProductImage, ProductSpecification, ProductVariant, SpecificationTemplate, WarrantyTemplate


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 0


class ProductSpecificationInline(admin.TabularInline):
    model = ProductSpecification
    extra = 1


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 0


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "parent", "is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("name", "name_ar", "description", "description_ar", "meta_title", "meta_title_ar")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "sku", "category", "price", "stock_quantity", "is_coming_soon", "is_active", "thumbnail")
    list_filter = ("category", "is_active", "is_featured", "is_best_seller", "is_new", "requires_car_type", "is_coming_soon")
    search_fields = ("name", "sku", "description")
    prepopulated_fields = {"slug": ("name",)}
    autocomplete_fields = ("category",)
    inlines = (ProductImageInline, ProductSpecificationInline, ProductVariantInline)

    @admin.display(description="Image")
    def thumbnail(self, obj):
        return format_html('<img src="{}" width="44" height="44" style="object-fit:contain">', obj.main_image.url) if obj.main_image else "—"


admin.site.register(ProductAttribute)
admin.site.register(HomepageProduct)

admin.site.register(SpecificationTemplate)
admin.site.register(WarrantyTemplate)

@admin.register(ProductVideo)
class ProductVideoAdmin(admin.ModelAdmin):
    exclude = ("poster",)
    list_display = ("title_ar", "linked_products", "show_on_homepage", "is_active", "sort_order")
    list_filter = ("is_active", "show_on_homepage", "products")
    search_fields = ("title", "title_ar", "products__name", "products__name_ar", "products__sku")
    autocomplete_fields = ("products",)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("products")

    @admin.display(description="المنتجات المرتبطة")
    def linked_products(self, obj):
        return "، ".join(product.name_ar or product.name for product in obj.products.all())
