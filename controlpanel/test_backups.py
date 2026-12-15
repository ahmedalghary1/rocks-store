import io
import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth.models import Group, Permission, User
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from accounts.models import Favorite
from catalog.models import Category, Product, ProductVariant, ProductVideo
from core.models import SiteSettings, VisitLog
from core.store_backup import BackupError, restore_backup, write_backup
from orders.models import Order, OrderItem, OrderNotification


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    CACHES={"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}},
)
class StoreBackupTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.media = self.folder / "media"
        self.media.mkdir()
        self.enterContext(override_settings(MEDIA_ROOT=self.media, BACKUP_DIRECTORY=str(self.folder)))
        self.url = reverse("controlpanel:backups")
        self.admin = User.objects.create_superuser("original", password="example")
        self.client.force_login(self.admin)

    def snapshot(self):
        output = io.BytesIO()
        write_backup(output)
        return output.getvalue()

    def test_dashboard_round_trip_replaces_accounts_files_and_related_rows(self):
        group = Group.objects.create(name="Sales")
        group.permissions.add(Permission.objects.get(codename="view_order"))
        user = User.objects.create_user("customer", password="customer-password")
        user.groups.add(group)
        category = Category.objects.create(name="Test", slug="test")
        (self.media / "products").mkdir()
        image = self.media / "products" / "test.webp"
        image.write_bytes(b"original image")
        product = Product.objects.create(
            name="Cable", name_ar="كابل", category=category, sku="sku", slug="cable",
            main_image="products/test.webp", stock_quantity=7,
        )
        variant = ProductVariant.objects.create(
            product=product, label="1m", sku="sku-1", attributes={"لون": "أحمر"},
        )
        (self.media / "video.mp4").write_bytes(b"original video")
        video = ProductVideo.objects.create(video="video.mp4", title="Video")
        video.products.add(product)
        Favorite.objects.create(user=user, product=product)
        order = Order.objects.create(
            user=user, order_number="ORD1", subtotal=Decimal("54.99"), total=Decimal("54.99"),
        )
        OrderItem.objects.create(
            order=order, product=product, variant=variant, price=order.total, quantity=1, total=order.total,
        )
        OrderNotification.objects.create(order=order, status="sent", attempts=2)
        SiteSettings.objects.update_or_create(pk=1, defaults={"company_name": "اختبار"})

        response = self.client.post(self.url, {"action": "download", "password": "example"})
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Content-Type"], "application/zip")
        archive = b"".join(response.streaming_content)
        with ZipFile(io.BytesIO(archive)) as zipped:
            self.assertNotIn("sessions.session", json.loads(zipped.read("manifest.json"))["schema"])
            self.assertEqual(zipped.read("media/video.mp4"), b"original video")

        Order.objects.all().delete()
        Product.objects.all().delete()
        User.objects.all().delete()
        SiteSettings.objects.all().delete()
        image.write_bytes(b"wrong image")
        (self.media / "old.png").write_bytes(b"old")
        temporary = User.objects.create_superuser("temporary", password="new-password")
        self.client.force_login(temporary)
        response = self.client.post(self.url, {
            "action": "restore", "password": "new-password", "confirm": "yes",
            "archive": SimpleUploadedFile("store.zip", archive),
        }, follow=True)
        self.assertContains(response, "تمت استعادة المتجر")
        self.assertFalse(Session.objects.exists())
        self.assertFalse(User.objects.filter(username="temporary").exists())
        self.assertTrue(self.client.login(username="original", password="example"))
        self.assertEqual(image.read_bytes(), b"original image")
        self.assertFalse((self.media / "old.png").exists())
        restored = Order.objects.get()
        self.assertEqual(restored.public_token, order.public_token)
        self.assertEqual(restored.created_at, order.created_at)
        self.assertEqual(restored.total, order.total)
        self.assertEqual(restored.notification.attempts, 2)
        self.assertTrue(restored.user.has_perm("orders.view_order"))
        item = restored.items.get()
        self.assertEqual(item.product.stock_quantity, 7)
        self.assertEqual(item.variant.attributes, variant.attributes)
        self.assertEqual(item.product.videos.get().pk, video.pk)
        self.assertEqual(restored.user.favorites.get().product, item.product)
        self.assertEqual(SiteSettings.objects.get(pk=1).company_name, "اختبار")

    def test_restricted_to_superusers_with_csrf_password_and_confirmation(self):
        self.assertContains(self.client.get(self.url), "تنزيل نسخة كاملة")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.url, {"action": "download"}).status_code, 403)
        response = self.client.post(self.url, {"action": "download", "password": "wrong"})
        self.assertContains(response, "غير صحيحة")
        response = self.client.post(self.url, {
            "action": "restore", "password": "example", "archive": SimpleUploadedFile("store.zip", b"bad"),
        })
        self.assertContains(response, "أكّد استبدال")
        self.client.force_login(User.objects.create_user("staff", is_staff=True))
        self.assertNotContains(self.client.get(reverse("controlpanel:index")), self.url)
        self.assertEqual(self.client.post(self.url, {"action": "download"}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_damaged_or_unsafe_archives_leave_original_data_intact(self):
        original = self.snapshot()
        with ZipFile(io.BytesIO(original)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            rows = archive.read("data.jsonl")
        self.admin.first_name = "Keep"
        self.admin.save()
        photo = self.media / "keep.jpg"
        photo.write_bytes(b"keep")
        for change in ({"format": "unknown"}, {"sha256": "bad"}, {"counts": {}},
                       {"media": {"../escape.png": ""}}, {"media": {"index.html": ""}}):
            with self.subTest(change=change):
                broken = io.BytesIO()
                with ZipFile(broken, "w") as archive:
                    archive.writestr("manifest.json", json.dumps({**manifest, **change}))
                    archive.writestr("data.jsonl", rows)
                    for name in change.get("media", {}):
                        archive.writestr("media/" + name, b"bad")
                with self.assertRaises(BackupError):
                    restore_backup(broken)
                self.assertEqual(User.objects.get().first_name, "Keep")
                self.assertEqual(photo.read_bytes(), b"keep")
        with override_settings(STORE_BACKUP_MAX_BYTES=1), self.assertRaises(BackupError):
            restore_backup(io.BytesIO(original))
        with self.assertRaises(BackupError):
            restore_backup(io.BytesIO(b"bad archive"))

    def test_restore_creates_missing_backup_directory(self):
        staging = self.folder / "rocks-backups"
        photo = self.media / "product.webp"
        photo.write_bytes(b"original")
        snapshot = self.snapshot()
        photo.unlink()
        with override_settings(BACKUP_DIRECTORY=str(staging)):
            restore_backup(io.BytesIO(snapshot), require_admin=True)
        self.assertEqual(photo.read_bytes(), b"original")
        self.assertEqual(list(staging.iterdir()), [])

    def test_filesystem_failure_rolls_back_database_and_files(self):
        archive = self.snapshot()
        User.objects.filter(pk=self.admin.pk).update(first_name="Keep")
        (self.media / "keep.jpg").write_bytes(b"keep")
        rename = Path.rename

        def fail_install(path, target):
            if path.name == "media" and target == self.media:
                raise OSError("simulated failure")
            return rename(path, target)

        with patch.object(Path, "rename", fail_install), self.assertRaises(OSError):
            restore_backup(io.BytesIO(archive))
        self.assertEqual(User.objects.get().first_name, "Keep")
        self.assertEqual((self.media / "keep.jpg").read_bytes(), b"keep")

    def test_management_commands_and_missing_media(self):
        call_command("backup_store", stdout=io.StringIO())
        archive = next(self.folder.glob("*.zip"))
        with self.assertRaises(CommandError):
            call_command("restore_store", str(archive))
        User.objects.all().delete()
        call_command("restore_store", str(archive), "--replace", stdout=io.StringIO())
        self.assertEqual(User.objects.get().username, "original")
        Category.objects.create(name="Missing", slug="missing", image="missing.jpg")
        with self.assertRaises(CommandError):
            call_command("backup_store")
        self.assertEqual(list(self.folder.glob("*.zip")), [archive])

    def test_large_tables_and_revocations_round_trip_without_bearer_credentials(self):
        VisitLog.objects.bulk_create([VisitLog(path=f"/{n}/") for n in range(510)])
        token = OutstandingToken.objects.create(
            jti="revoked", user=self.admin, token="sensitive-token", expires_at=timezone.now(),
        )
        BlacklistedToken.objects.create(token=token)
        snapshot = self.snapshot()
        with ZipFile(io.BytesIO(snapshot)) as archive:
            self.assertNotIn(b"sensitive-token", archive.read("data.jsonl"))
        VisitLog.objects.all().delete()
        OutstandingToken.objects.all().delete()
        restore_backup(io.BytesIO(snapshot))
        self.assertEqual(VisitLog.objects.count(), 510)
        self.assertEqual(BlacklistedToken.objects.get().token.jti, "revoked")
        self.assertTrue(VisitLog.objects.create(path="/new/").pk)

    def test_dashboard_restore_refuses_admin_lockout(self):
        User.objects.update(is_active=False)
        snapshot = self.snapshot()
        User.objects.update(is_active=True)
        with self.assertRaises(BackupError):
            restore_backup(io.BytesIO(snapshot), require_admin=True)
        self.assertTrue(User.objects.get().is_active)
