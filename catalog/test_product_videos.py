from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Category, Product, ProductVideo
from .validators import validate_product_video


def mp4(name="unboxing.mp4"):
    return SimpleUploadedFile(name, b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24, "video/mp4")


class ProductVideoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser("video-admin", "admin@example.com", "test-password")
        cls.category = Category.objects.create(name="EV", slug="ev-video")
        cls.products = [Product.objects.create(name=f"Cable {i}", name_ar=f"كابل {i}",
            slug=f"video-cable-{i}", sku=f"VIDEO-{i}", category=cls.category,
            short_description="Cable", description="Cable") for i in range(2)]

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)

    def payload(self, **changes):
        data = {"product": self.products[0].pk, "title": "What's in the box?",
                "title_ar": "شوف إيه جوه العلبة", "video": mp4(),
                "show_on_homepage": "on", "is_active": "on", "sort_order": 0}
        data.update(changes)
        return data

    def test_dashboard_upload_reassign_and_remove(self):
        self.client.force_login(self.staff)
        create = reverse("controlpanel:create", args=("product-videos",))
        self.assertContains(self.client.get(create), 'accept="video/mp4,.mp4"')
        response = self.client.post(create, self.payload())
        self.assertEqual(response.status_code, 302)
        film = ProductVideo.objects.get()
        self.assertTrue(film.video.storage.exists(film.video.name))
        self.assertEqual(film.product, self.products[0])
        edit = reverse("controlpanel:edit", args=("product-videos", film.pk))
        data = self.payload(product=self.products[1].pk)
        del data["video"]
        self.assertEqual(self.client.post(edit, data).status_code, 302)
        film.refresh_from_db()
        self.assertEqual(film.product, self.products[1])
        self.assertNotContains(self.client.get(self.products[0].get_absolute_url()), "data-unboxing-open")
        self.assertContains(self.client.get(self.products[1].get_absolute_url()), "data-unboxing-open")
        film.delete()
        self.assertFalse(film.video.storage.exists(film.video.name))
        self.assertNotContains(self.client.get(reverse("core:home")), "data-unboxing-open")

    def test_public_visibility_language_and_deferred_source(self):
        film = ProductVideo.objects.create(product=self.products[0], title="Cable unboxing",
            title_ar="فتح علبة الكابل", video=mp4(), show_on_homepage=True)
        for url in (reverse("core:home"), self.products[0].get_absolute_url()):
            response = self.client.get(url)
            self.assertContains(response, 'data-video-title="Cable unboxing"')
            self.assertContains(response, f'href="{film.video.url}"')
            self.assertContains(response, 'preload="none" data-unboxing-video')
            self.assertNotContains(response, f'src="{film.video.url}"')
        self.assertContains(self.client.get("/ar/"), "فتح علبة الكابل")
        self.assertNotContains(self.client.get(self.products[1].get_absolute_url()), "data-unboxing-open")
        film.show_on_homepage = False
        film.save()
        self.assertNotContains(self.client.get(reverse("core:home")), "data-unboxing-open")
        self.assertContains(self.client.get(self.products[0].get_absolute_url()), "data-unboxing-open")
        film.is_active = False
        film.save()
        self.assertNotContains(self.client.get(self.products[0].get_absolute_url()), "data-unboxing-open")

    def test_inactive_product_and_category_hide_home_video(self):
        ProductVideo.objects.create(product=self.products[0], title="Cable unboxing",
            title_ar="فتح العلبة", video=mp4(), show_on_homepage=True)
        self.products[0].is_active = False
        self.products[0].save()
        self.assertNotContains(self.client.get(reverse("core:home")), "data-unboxing-open")
        self.products[0].is_active = True
        self.products[0].save()
        self.category.is_active = False
        self.category.save()
        self.assertNotContains(self.client.get(reverse("core:home")), "data-unboxing-open")

    def test_upload_validation_and_permissions(self):
        valid = mp4()
        valid.seek(3)
        validate_product_video(valid)
        self.assertEqual(valid.tell(), 3)
        for upload in (mp4("bad.html"), SimpleUploadedFile("fake.mp4", b"not a video")):
            with self.assertRaises(ValidationError):
                validate_product_video(upload)
        large = mp4()
        large.size = 51 * 1024 * 1024
        with self.assertRaises(ValidationError):
            validate_product_video(large)
        url = reverse("controlpanel:create", args=("product-videos",))
        self.assertEqual(self.client.post(url, self.payload()).status_code, 302)
        self.assertFalse(ProductVideo.objects.exists())
