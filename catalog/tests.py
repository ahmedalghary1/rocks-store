from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse
from django.utils import translation
from PIL import Image
from .models import Category, Product, ProductVariant


class CatalogTests(TestCase):
    def setUp(self):
        translation.activate("en")

    @classmethod
    def setUpTestData(cls):
        cls.category = Category.objects.create(name="Lighting", slug="lights")
        cls.product = Product.objects.create(name="Test Lamp", slug="test-lamp", sku="TEST-1", category=cls.category, short_description="A reliable lamp", description="Product description", price=100, old_price=125, stock_quantity=4, is_active=True)

    def test_product_detail(self):
        response = self.client.get(self.product.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test Lamp")
        self.assertContains(response, '"itemCondition":"https://schema.org/NewCondition"', html=False)
        self.assertContains(response, '"@type":"BreadcrumbList"', html=False)

    def test_coming_soon_product_is_visible_but_not_available(self):
        self.product.is_coming_soon = True
        self.product.save(update_fields=("is_coming_soon",))
        listing = self.client.get(reverse("catalog:list"))
        self.assertContains(listing, 'class="product-launch-graphic"')
        self.assertContains(listing, "coming-soon-flame.jpeg")
        self.assertNotContains(listing, 'class="new-product-ribbon"')
        self.assertContains(listing, "Coming soon")
        self.assertContains(listing, "A fresh ROCKS creation is almost here. Get a first look.")
        self.assertContains(listing, "See what's coming")
        self.assertNotContains(listing, f'action="{reverse("cart:add", args=[self.product.id])}"')
        filtered = self.client.get(reverse("catalog:list"), {"available": "1"})
        self.assertNotContains(filtered, "Test Lamp")
        detail = self.client.get(self.product.get_absolute_url())
        self.assertContains(detail, "A brand-new ROCKS creation is on its way")
        self.assertNotContains(detail, 'id="detail-cart-form"')
        self.assertContains(detail, '"availability":"https://schema.org/OutOfStock"', html=False)
        quick = self.client.get(reverse("catalog:quick_view", args=[self.product.slug]))
        self.assertContains(quick, "Coming soon")
        self.assertNotContains(quick, f'action="{reverse("cart:add", args=[self.product.id])}"')

    def test_coming_soon_copy_is_arabic_on_arabic_pages(self):
        self.product.is_coming_soon = True
        self.product.save(update_fields=("is_coming_soon",))
        response = self.client.get("/ar" + self.product.get_absolute_url())
        self.assertContains(response, "جديد من روكس · قريبًا")
        self.assertContains(response, "إبداع جديد من روكس في الطريق")
        listing = self.client.get("/ar/products/")
        self.assertContains(listing, "coming-soon-flame.jpeg")
        self.assertContains(listing, "إبداع جديد من روكس يقترب. اكتشفه قبل الجميع.")

    def test_available_new_product_has_small_badge_in_both_languages(self):
        self.product.is_new = True
        self.product.save(update_fields=("is_new",))
        english = self.client.get(reverse("catalog:list"))
        arabic = self.client.get("/ar/products/")
        self.assertContains(english, 'class="new-product-pill"')
        self.assertContains(english, "NEW PRODUCT")
        self.assertContains(english, "Discover the latest from ROCKS.")
        self.assertContains(arabic, "منتج جديد")
        self.assertContains(arabic, "اكتشف أحدث إبداعات روكس.")

    def test_filter_by_category(self):
        response = self.client.get(reverse("catalog:list"), {"category": "lights"})
        self.assertRedirects(response, self.category.get_absolute_url(), status_code=301)
        response = self.client.get(self.category.get_absolute_url())
        self.assertContains(response, "Test Lamp")

    def test_category_page_is_an_indexable_landing_page(self):
        self.category.description = "Modern lighting for homes and businesses."
        self.category.meta_title = "Modern Lighting | ROCKS Egypt"
        self.category.meta_description = "Shop reliable modern lighting from ROCKS in Egypt."
        self.category.save()
        response = self.client.get(self.category.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Modern Lighting | ROCKS Egypt")
        self.assertContains(response, '<meta name="robots" content="index,follow,max-image-preview:large">', html=False)
        self.assertContains(response, f'<link rel="canonical" href="http://testserver{self.category.get_absolute_url()}">', html=False)
        self.assertContains(response, '"@type":"BreadcrumbList"', html=False)

    def test_filtered_list_is_noindex(self):
        response = self.client.get(reverse("catalog:list"), {"q": "Lamp"})
        self.assertContains(response, '<meta name="robots" content="noindex,follow">', html=False)

    def test_product_list_includes_working_quick_view_dialog(self):
        response = self.client.get(reverse("catalog:list"))
        self.assertContains(response, 'id="quickModal"')
        self.assertContains(response, f'class="product-image-link" href="{self.product.get_absolute_url()}"')
        self.assertContains(response, f'data-quick="{reverse("catalog:quick_view", args=[self.product.slug])}"')

        quick_view = self.client.get(reverse("catalog:quick_view", args=[self.product.slug]))
        self.assertEqual(quick_view.status_code, 200)
        self.assertContains(quick_view, "Test Lamp")

    def test_product_detail_displays_length_prices(self):
        two_meter = ProductVariant.objects.create(
            product=self.product,
            sku="TEST-1-2M",
            label="2 meters",
            label_ar="٢ متر",
            price="180.00",
            stock_quantity=3,
        )
        ProductVariant.objects.create(
            product=self.product,
            sku="TEST-1-5M",
            label="5 meters",
            label_ar="٥ متر",
            price="320.00",
            stock_quantity=2,
        )

        response = self.client.get(self.product.get_absolute_url())

        self.assertContains(response, "Choose a length")
        self.assertContains(response, 'data-variant-option', count=2)
        self.assertContains(response, f'value="{two_meter.pk}"', html=False)
        self.assertContains(response, 'data-price="180.00"', html=False)
        self.assertContains(response, "320.00 EGP")
        self.assertContains(response, 'type="submit" disabled', html=False)

        self.client.post(reverse("set_language"), {"language": "ar", "next": self.product.get_absolute_url()})
        response = self.client.get(f"/ar/products/{self.product.slug}/")
        self.assertContains(response, "اختر الطول")
        self.assertContains(response, "٢ متر")
        self.assertContains(response, 'data-price="180.00"', html=False)
        self.assertNotContains(response, 'data-price="180,00"', html=False)

    def test_search_suggestions(self):
        response = self.client.get(reverse("catalog:suggestions"), {"q": "Lamp"})
        self.assertEqual(response.json()["results"][0]["name"], "Test Lamp")

    def test_variant_only_price_and_product_navigation_are_accessible(self):
        self.product.price = None
        self.product.old_price = None
        self.product.save()
        ProductVariant.objects.create(product=self.product, sku="VARIANT-ONLY", label="2 meters", price=180, stock_quantity=3)
        response = self.client.get(self.product.get_absolute_url())
        self.assertContains(response, 'data-variant-price-prompt', count=2)
        self.assertContains(response, 'data-variant-price-reveal hidden', count=2)
        self.assertContains(response, 'data-product-price')
        self.assertContains(response, 'data-mobile-price')
        self.assertContains(response, 'href="#product-information"')
        self.assertContains(response, '<summary>Specifications')
        self.assertContains(response, '<h1>', count=1)

    def test_arabic_product_content_and_search(self):
        self.category.name_ar = "الإضاءة"
        self.category.save(update_fields=("name_ar",))
        self.product.name_ar = "مصباح تجريبي"
        self.product.short_description_ar = "مصباح موثوق"
        self.product.save(update_fields=("name_ar", "short_description_ar"))
        self.client.post(reverse("set_language"), {"language": "ar", "next": self.product.get_absolute_url()})

        response = self.client.get(f"/ar/products/{self.product.slug}/")
        self.assertContains(response, "مصباح تجريبي")
        self.assertContains(response, "الإضاءة")

        response = self.client.get(reverse("catalog:suggestions"), {"q": "مصباح"})
        self.assertEqual(response.json()["results"][0]["name"], "مصباح تجريبي")

    def test_available_filter_includes_product_with_stocked_variant(self):
        product = Product.objects.create(
            name="Switch with Variants", slug="variant-switch", sku="SW-BASE", category=self.category,
            short_description="Multiple options", description="Product description", price=120, stock_quantity=0,
        )
        ProductVariant.objects.create(product=product, sku="SW-WHITE", label="White", stock_quantity=3)
        response = self.client.get(reverse("catalog:list"), {"available": "1"})
        self.assertContains(response, "Switch with Variants")

    def test_listing_query_count_does_not_grow_with_product_count(self):
        with CaptureQueriesContext(connection) as initial_queries:
            self.client.get(reverse("catalog:list"))
        for index in range(20):
            Product.objects.create(
                name=f"Extra lamp {index}", slug=f"extra-lamp-{index}", sku=f"EXTRA-{index}",
                category=self.category, short_description="Lamp", description="Lamp", price=100, stock_quantity=4,
            )
        with CaptureQueriesContext(connection) as listing_queries:
            response = self.client.get(reverse("catalog:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Extra lamp 19")
        self.assertEqual(len(listing_queries), len(initial_queries))
        self.assertLessEqual(len(listing_queries), 7)

    def test_prefetched_stock_uses_no_queries_and_ignores_inactive_variants(self):
        product = Product.objects.prefetch_related("variants").get(pk=self.product.pk)
        with self.assertNumQueries(0):
            self.assertTrue(product.in_stock)
        variant = ProductVariant.objects.create(
            product=self.product, sku="INACTIVE-1", label="Inactive", is_active=False, stock_quantity=0,
        )
        product = Product.objects.prefetch_related("variants").get(pk=self.product.pk)
        with self.assertNumQueries(0):
            self.assertTrue(product.in_stock)
        variant.is_active = True
        variant.save(update_fields=("is_active",))
        product = Product.objects.prefetch_related("variants").get(pk=self.product.pk)
        with self.assertNumQueries(0):
            self.assertFalse(product.in_stock)


class ProductImageProcessingTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Charging Cables", slug="charging-cables")

    @staticmethod
    def uploaded_image(name, image_format="JPEG", size=(3200, 1800), mode="RGB"):
        content = BytesIO()
        color = (18, 180, 60, 120) if mode == "RGBA" else (18, 180, 60)
        Image.new(mode, size, color).save(content, format=image_format)
        return SimpleUploadedFile(name, content.getvalue(), content_type=f"image/{image_format.lower()}")

    def test_product_image_keeps_dimensions_as_webp_and_old_files_are_removed(self):
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            product = Product.objects.create(
                name="Type 2 Cable",
                slug="type-2-cable",
                sku="TYPE2-TEST",
                category=self.category,
                short_description="Test cable",
                description="Test cable description",
                price=100,
                stock_quantity=1,
                main_image=self.uploaded_image("original.jpg"),
            )

            self.assertTrue(product.main_image.name.endswith(".webp"))
            first_name = product.main_image.name
            self.assertTrue(product.main_image.storage.exists(first_name))
            with product.main_image.open("rb") as saved_image:
                with Image.open(saved_image) as image:
                    self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (2000, 1125))

            response = self.client.get(product.get_absolute_url())
            self.assertContains(response, 'width="2000" height="1125"')

            product.main_image = self.uploaded_image("replacement.png", "PNG", (900, 900), "RGBA")
            product.save(update_fields=("main_image",))
            self.assertFalse(product.main_image.storage.exists(first_name))
            self.assertTrue(product.main_image.name.endswith("replacement.webp"))

            replacement_name = product.main_image.name
            product.delete()
            self.assertFalse(product.main_image.storage.exists(replacement_name))
