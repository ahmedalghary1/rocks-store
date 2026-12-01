from tempfile import TemporaryDirectory
from io import BytesIO
import struct

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Category, Product, ProductVideo
from .validators import validate_product_video
from .video_metadata import mp4_dimensions


def mp4(name="unboxing.mp4"):
    return SimpleUploadedFile(name, b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24, "video/mp4")


def dimensioned_mp4(width=480, height=848, rotated=False):
    def box(kind, data):
        return struct.pack(">I4s", len(data) + 8, kind) + data
    matrix = (0, 65536, 0, -65536, 0, 0, 0, 0, 1073741824) if rotated else (65536, 0, 0, 0, 65536, 0, 0, 0, 1073741824)
    header = bytes(40) + struct.pack(">9iII", *matrix, width * 65536, height * 65536)
    return box(b"ftyp", b"mp42" + bytes(12)) + box(b"mdat", bytes(1024 * 1024)) + box(b"moov", box(b"trak", box(b"tkhd", header)))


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
        data = {"products": [self.products[0].pk], "title": "What's in the box?",
                "title_ar": "شوف إيه جوه العلبة", "video": mp4(),
                "show_on_homepage": "on", "is_active": "on", "sort_order": 0}
        data.update(changes)
        return data

    def test_dashboard_upload_reassign_and_remove(self):
        self.client.force_login(self.staff)
        create = reverse("controlpanel:create", args=("product-videos",))
        self.assertContains(self.client.get(create), 'accept="video/mp4,.mp4"')
        self.assertContains(self.client.get(create), "data-product-search")
        self.assertEqual(self.client.post(create, self.payload(products=[])).status_code, 200)
        self.assertFalse(ProductVideo.objects.exists())
        response = self.client.post(create, self.payload(products=[product.pk for product in self.products]))
        self.assertEqual(response.status_code, 302)
        film = ProductVideo.objects.get()
        self.assertTrue(film.video.storage.exists(film.video.name))
        original_file = film.video.name
        self.assertCountEqual(film.products.all(), self.products)
        for product in self.products:
            self.assertContains(self.client.get(product.get_absolute_url()), f'href="{film.video.url}"')
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, f'href="{film.video.url}"', count=1)
        for product in self.products:
            self.assertContains(home, f'{product.get_absolute_url()}#product-video-{film.pk}')

        listing = reverse("controlpanel:list", args=("product-videos",))
        self.assertContains(self.client.get(listing, {"q": "Cable"}), film.title_ar, count=1)
        self.assertContains(self.client.get(listing, {"products": self.products[1].pk}), film.title_ar, count=1)
        self.assertContains(self.client.get(listing, {"export": "csv"}), film.title_ar, count=1)
        edit = reverse("controlpanel:edit", args=("product-videos", film.pk))
        self.assertCountEqual(self.client.get(edit).context["form"]["products"].value(),
                              [product.pk for product in self.products])
        data = self.payload(products=[self.products[1].pk])
        del data["video"]
        self.assertEqual(self.client.post(edit, data).status_code, 302)
        film.refresh_from_db()
        self.assertEqual(list(film.products.all()), [self.products[1]])
        self.assertEqual(film.video.name, original_file)
        self.assertNotContains(self.client.get(self.products[0].get_absolute_url()), "data-unboxing-open")
        self.assertContains(self.client.get(self.products[1].get_absolute_url()), "data-unboxing-open")
        film.delete()
        self.assertFalse(film.video.storage.exists(film.video.name))
        self.assertNotContains(self.client.get(reverse("core:home")), "data-unboxing-open")

    def test_public_visibility_language_and_deferred_source(self):
        film = ProductVideo.objects.create(title="Cable unboxing",
            title_ar="فتح علبة الكابل", video=mp4(), show_on_homepage=True)
        film.products.add(self.products[0])
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, 'data-video-title="Cable unboxing"')
        self.assertContains(home, f'href="{film.video.url}"')
        self.assertContains(home, 'preload="none" data-unboxing-video')
        self.assertNotContains(home, f'src="{film.video.url}"')
        detail = self.client.get(self.products[0].get_absolute_url())
        self.assertContains(detail, 'ev-button ev-button--solid ev-unboxing__cta')
        self.assertContains(home, 'ev-button ev-button--solid ev-unboxing__cta')
        for page in (home, detail):
            self.assertContains(page, 'data-product-video-styles', count=1)
            self.assertNotContains(page, 'css/ev-unboxing.css')
        for page in (home, detail):
            self.assertContains(page, 'data-product-video-styles', count=1)
            self.assertNotContains(page, 'css/ev-unboxing.css')
        self.assertContains(detail, 'data-unboxing-open')
        self.assertContains(detail, 'preload="none" data-unboxing-video')
        self.assertNotContains(detail, f'src="{film.video.url}"')
        self.assertNotContains(detail, 'autoplay')
        self.assertNotContains(detail, 'poster=')
        self.assertContains(detail, 'id="unboxing-dialog"')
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
        film = ProductVideo.objects.create(title="Cable unboxing",
            title_ar="فتح العلبة", video=mp4(), show_on_homepage=True)
        film.products.add(*self.products)
        self.products[0].is_active = False
        self.products[0].save()
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "data-unboxing-open", count=1)
        self.assertNotContains(home, f'{self.products[0].get_absolute_url()}#product-video-{film.pk}')
        self.products[0].delete()
        self.assertContains(self.client.get(self.products[1].get_absolute_url()), f'href="{film.video.url}"')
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

    def test_dimensions_saved_on_upload_and_replacement_without_poster(self):
        film = ProductVideo.objects.create(title="Unboxing", title_ar="فتح العلبة",
            video=SimpleUploadedFile("portrait.mp4", dimensioned_mp4(), "video/mp4"))
        film.products.add(self.products[0])
        self.assertEqual((film.video_width, film.video_height), (480, 848))
        response = self.client.get(self.products[0].get_absolute_url())
        self.assertContains(response, 'data-video-ratio="0.566038"')
        self.assertContains(response, 'ev-button ev-button--solid ev-unboxing__cta')
        self.assertNotContains(response, 'poster=')
        self.assertNotContains(response, f'src="{film.video.url}"')
        film.video = SimpleUploadedFile("landscape.mp4", dimensioned_mp4(1920, 1080), "video/mp4")
        film.save()
        film.refresh_from_db()
        self.assertEqual((film.video_width, film.video_height), (1920, 1080))
        self.client.force_login(self.staff)
        form = self.client.get(reverse("controlpanel:create", args=("product-videos",)))
        self.assertNotContains(form, 'name="poster"')

    def test_dimensions_handle_rotation_and_skip_large_media_payload(self):
        class MeasuredFile(BytesIO):
            bytes_read = 0
            def read(self, size=-1):
                data = super().read(size)
                self.bytes_read += len(data)
                return data
        video = MeasuredFile(dimensioned_mp4(1920, 1080, rotated=True))
        video.seek(5)
        self.assertEqual(mp4_dimensions(video), (1080, 1920))
        self.assertEqual(video.tell(), 5)
        self.assertLess(video.bytes_read, 512)
        self.assertEqual(mp4_dimensions(BytesIO(b"invalid")), (0, 0))
