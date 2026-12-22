from decimal import Decimal
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import translation
from .validators import validate_image_size, validate_product_video
from core.image_processing import OptimizedImageFieldsMixin


def localized_value(instance, field_name):
    if translation.get_language() == "ar":
        return getattr(instance, f"{field_name}_ar", "") or getattr(instance, field_name)
    return getattr(instance, field_name)


class Category(OptimizedImageFieldsMixin, models.Model):
    optimized_image_fields = ("image",)
    name = models.CharField(max_length=120)
    name_ar = models.CharField("الاسم بالعربية", max_length=120, blank=True)
    slug = models.SlugField(unique=True, db_index=True)
    description = models.TextField(blank=True)
    description_ar = models.TextField("الوصف بالعربية", blank=True)
    meta_title = models.CharField(max_length=160, blank=True)
    meta_title_ar = models.CharField("عنوان محركات البحث بالعربية", max_length=160, blank=True)
    meta_description = models.CharField(max_length=260, blank=True)
    meta_description_ar = models.CharField("وصف محركات البحث بالعربية", max_length=260, blank=True)
    image = models.ImageField(upload_to="categories/", blank=True, validators=[validate_image_size])
    icon = models.CharField(max_length=40, blank=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "name")
        indexes = [models.Index(fields=("is_active", "sort_order"))]
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("catalog:category", kwargs={"slug": self.slug})

    @property
    def display_name(self):
        return localized_value(self, "name")

    @property
    def display_description(self):
        return localized_value(self, "description")

    @property
    def display_meta_title(self):
        return localized_value(self, "meta_title") or f"{self.display_name} | {'روكس الوسام' if translation.get_language() == 'ar' else 'ROCKS ELWSAM Egypt'}"

    @property
    def display_meta_description(self):
        return localized_value(self, "meta_description") or self.display_description or (
            f"تصفح {self.display_name} من روكس الوسام في مصر، وراجع مواصفات المنتجات والأسعار المتاحة قبل الطلب."
            if translation.get_language() == "ar" else
            f"Browse {self.display_name} from ROCKS ELWSAM Egypt. Check product specifications and available prices before ordering."
        )


class SharedProductText(models.Model):
    name = models.CharField("اسم القالب", max_length=180)
    text = models.TextField("النص بالإنجليزية")
    text_ar = models.TextField("النص بالعربية")

    class Meta:
        abstract = True
        ordering = ("name", "pk")

    def __str__(self):
        return self.name

    @property
    def display_text(self):
        return localized_value(self, "text")


class SpecificationTemplate(SharedProductText):
    pass


class WarrantyTemplate(SharedProductText):
    pass


class Product(OptimizedImageFieldsMixin, models.Model):
    optimized_image_fields = ("main_image",)
    name = models.CharField(max_length=180)
    name_ar = models.CharField("الاسم بالعربية", max_length=180, blank=True)
    slug = models.SlugField(unique=True, db_index=True)
    sku = models.CharField(max_length=60, unique=True, db_index=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    short_description = models.CharField(max_length=260)
    short_description_ar = models.CharField("الوصف المختصر بالعربية", max_length=260, blank=True)
    description = models.TextField()
    specifications_text = models.TextField("المواصفات بالإنجليزية", blank=True)
    specifications_text_ar = models.TextField("المواصفات بالعربية", blank=True)
    warranty_text = models.TextField("الضمان بالإنجليزية", blank=True)
    warranty_text_ar = models.TextField("الضمان بالعربية", blank=True)
    specification_template = models.ForeignKey(
        SpecificationTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="products",
        verbose_name="قالب المواصفات المشترك",
    )
    warranty_template = models.ForeignKey(
        WarrantyTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="products",
        verbose_name="قالب الضمان المشترك",
    )
    description_ar = models.TextField("الوصف بالعربية", blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    old_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    main_image = models.ImageField(upload_to="products/", blank=True, validators=[validate_image_size])
    # New products follow manually ranked ones, newest first within the unranked group.
    sort_order = models.PositiveIntegerField(default=2147483647, editable=False)
    is_featured = models.BooleanField(default=False)
    is_best_seller = models.BooleanField(default=False)
    is_new = models.BooleanField(default=False)
    requires_car_type = models.BooleanField(
        default=False, verbose_name="إلزام العميل بإدخال نوع السيارة",
        help_text="يُطلب نوع السيارة عند إضافة هذا المنتج للسلة ويظهر ضمن تفاصيل الطلب.",
    )
    is_coming_soon = models.BooleanField(default=False, verbose_name="قريبًا — منتج جديد قيد التجهيز")
    is_active = models.BooleanField(default=True)
    stock_quantity = models.PositiveIntegerField(default=0)
    meta_title = models.CharField(max_length=180, blank=True)
    meta_title_ar = models.CharField("عنوان محركات البحث بالعربية", max_length=180, blank=True)
    meta_description = models.CharField(max_length=260, blank=True)
    meta_description_ar = models.CharField("وصف محركات البحث بالعربية", max_length=260, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "-created_at", "-pk")
        indexes = [models.Index(fields=("is_active", "category")), models.Index(fields=("is_active", "-created_at"))]
        constraints = [
            models.CheckConstraint(condition=Q(price__isnull=True) | Q(price__gt=0), name="product_price_positive"),
            models.CheckConstraint(
                condition=Q(old_price__isnull=True) | (Q(price__isnull=False) & Q(old_price__gte=F("price"))),
                name="product_old_price_valid",
            ),
        ]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("catalog:detail", kwargs={"slug": self.slug})

    @property
    def display_name(self):
        return localized_value(self, "name")

    @property
    def display_short_description(self):
        return localized_value(self, "short_description")

    @property
    def display_description(self):
        return localized_value(self, "description")

    @property
    def display_specifications_text(self):
        if self.specification_template_id:
            return self.specification_template.display_text
        return localized_value(self, "specifications_text")

    @property
    def display_warranty_text(self):
        if self.warranty_template_id:
            return self.warranty_template.display_text
        return localized_value(self, "warranty_text")

    @property
    def display_meta_title(self):
        return localized_value(self, "meta_title") or f"{self.display_name} | {'روكس الوسام' if translation.get_language() == 'ar' else 'ROCKS ELWSAM'}"

    @property
    def display_meta_description(self):
        return localized_value(self, "meta_description") or self.display_short_description

    @property
    def discount_percentage(self):
        if self.price is not None and self.old_price and self.old_price > self.price:
            return int((self.old_price - self.price) / self.old_price * Decimal("100"))
        return 0

    @property
    def has_variant_price(self):
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("variants")
        variants = prefetched if prefetched is not None else self.variants.filter(is_active=True)
        return any(variant.is_active and variant.price is not None for variant in variants)

    @property
    def has_price_options(self):
        return self.price is not None or self.has_variant_price

    @property
    def in_stock(self):
        if self.is_coming_soon:
            return False
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("variants")
        if prefetched is not None:
            quantities = [variant.stock_quantity for variant in prefetched if variant.is_active]
        else:
            quantities = list(self.variants.filter(is_active=True).values_list("stock_quantity", flat=True))
        return any(quantity > 0 for quantity in quantities) if quantities else self.stock_quantity > 0


class ProductVideo(OptimizedImageFieldsMixin, models.Model):
    optimized_image_fields = ("poster",)
    products = models.ManyToManyField(Product, related_name="videos", verbose_name="المنتجات المرتبطة")
    title = models.CharField("عنوان الفيديو بالإنجليزية", max_length=180)
    title_ar = models.CharField("عنوان الفيديو بالعربية", max_length=180)
    video = models.FileField("ملف الفيديو", upload_to="products/videos/", validators=[validate_product_video],
        help_text="MP4 حتى 50 ميجابايت. يُفضّل H.264 بدقة 720p مع تفعيل Fast Start، وحجم أقل من 15 ميجابايت. يبدأ التحميل عند الضغط فقط.")
    poster = models.ImageField("صورة الغلاف", upload_to="products/videos/posters/", blank=True, validators=[validate_image_size],
        help_text="اختياري. تُحسّن الصورة تلقائيًا إلى WebP ولا يُحمّل الفيديو لعرض الغلاف.")
    show_on_homepage = models.BooleanField("إظهار رابط في الصفحة الرئيسية", default=False)
    is_active = models.BooleanField("نشط", default=True)
    sort_order = models.PositiveIntegerField("ترتيب العرض", default=0)
    video_width = models.PositiveIntegerField(default=0, editable=False)
    video_height = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ("sort_order", "pk")
        verbose_name = "فيديو منتج"
        verbose_name_plural = "فيديوهات المنتجات"

    def __str__(self):
        return self.title_ar or self.title

    @property
    def display_title(self):
        return localized_value(self, "title")

    @property
    def video_ratio(self):
        return f"{self.video_width / self.video_height:.6f}" if self.video_width and self.video_height else "0.562500"

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if self.video and not self.video._committed and (update_fields is None or "video" in update_fields):
            from .video_metadata import mp4_dimensions
            self.video_width, self.video_height = mp4_dimensions(self.video)
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"video_width", "video_height"}
        super().save(*args, **kwargs)


class ProductImage(OptimizedImageFieldsMixin, models.Model):
    optimized_image_fields = ("image",)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products/gallery/", validators=[validate_image_size])
    alt_text = models.CharField(max_length=180)
    alt_text_ar = models.CharField("النص البديل بالعربية", max_length=180, blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order",)

    @property
    def display_alt_text(self):
        return localized_value(self, "alt_text")


class ProductSpecification(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="specifications")
    name = models.CharField(max_length=100)
    name_ar = models.CharField("اسم الخاصية بالعربية", max_length=100, blank=True)
    value = models.CharField(max_length=180)
    value_ar = models.CharField("القيمة بالعربية", max_length=180, blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order",)

    @property
    def display_name(self):
        return localized_value(self, "name")

    @property
    def display_value(self):
        return localized_value(self, "value")


class ProductAttribute(models.Model):
    name = models.CharField(max_length=80)
    name_ar = models.CharField("الاسم بالعربية", max_length=80, blank=True)
    slug = models.SlugField(unique=True)

    def __str__(self):
        return self.name

    @property
    def display_name(self):
        return localized_value(self, "name")


class ProductVariant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    sku = models.CharField(max_length=60, unique=True)
    label = models.CharField(max_length=120)
    label_ar = models.CharField("اسم الخيار بالعربية", max_length=120, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    stock_quantity = models.PositiveIntegerField(default=0)
    attributes = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.product.name} — {self.label}"

    @property
    def display_label(self):
        return localized_value(self, "label")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("product", "label"), name="unique_product_variant_label"),
            models.CheckConstraint(condition=Q(price__isnull=True) | Q(price__gt=0), name="variant_price_positive"),
        ]


class HomepageProduct(models.Model):
    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="homepage_placement")
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "pk")
        verbose_name = "Homepage product"
        verbose_name_plural = "Homepage products"

    def __str__(self):
        return self.product.name
