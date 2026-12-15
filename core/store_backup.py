"""Portable store snapshots. Only application data and local uploads cross servers."""

import hashlib
import json
import logging
import os
import shutil
import stat
import tempfile
import zlib
from itertools import chain
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management.color import no_style
from django.db import DatabaseError, connection, models, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)
FORMAT = "rocks-store-v1"
MANIFEST = "manifest.json"
DATA = "data.jsonl"
MAX_MANIFEST = 16 * 1024 * 1024
MAX_ROW = 16 * 1024 * 1024
MEDIA_TYPES = {".jpg", ".jpeg", ".webp", ".png", ".gif", ".avif", ".bmp", ".ico", ".mp4", ".webm"}


class BackupError(Exception):
    """A backup problem safe to display to the operator."""


def _models():
    # Include join tables explicitly to preserve their IDs and every relationship.
    return {
        model._meta.label_lower: model
        for model in apps.get_models(include_auto_created=True)
        if model._meta.managed and not model._meta.proxy
        # Keep the local admin allowlist when importing another store snapshot.
        and model._meta.label_lower != "orders.whatsapprecipient"
    }


def _schema(tables):
    return {
        name: [[f.attname, f.get_internal_type()] for f in model._meta.concrete_fields]
        for name, model in tables.items()
        # Clear the outgoing queue on restore. Never replay another store's messages.
        if model._meta.app_label != "sessions" and name != "orders.whatsappdelivery"
    }


def _media_root():
    path = Path(settings.MEDIA_ROOT)
    root = path.resolve()
    protected = [settings.BASE_DIR, settings.STATIC_ROOT, *settings.STATICFILES_DIRS]
    if connection.vendor == "sqlite":
        protected.append(connection.settings_dict["NAME"])
    if settings.BACKUP_DIRECTORY:
        protected.append(settings.BACKUP_DIRECTORY)
    if (not settings.MEDIA_ROOT or path.is_symlink() or root.is_mount()
            or (root.exists() and not root.is_dir())
            or getattr(path, "is_junction", lambda: False)()
            or any(Path(p).resolve().is_relative_to(root) for p in protected if p)):
        raise BackupError("استخدم مجلد وسائط مستقلًا عن ملفات الموقع وقاعدة البيانات والنسخ الاحتياطية.")
    return root


def _validate_media_name(name):
    if (not isinstance(name, str) or any(c in name for c in "\\:\x00")
            or any(not part or part.startswith(".") or part.endswith((" ", ".")) for part in name.split("/"))
            or Path(name).suffix.lower() not in MEDIA_TYPES
            or (hasattr(os.path, "isreserved") and os.path.isreserved(name))):
        raise BackupError("يوجد مسار غير آمن أو نوع ملف غير مدعوم في الوسائط.")


def _media_files(root):
    if not root.exists():
        return

    def fail(error):
        raise error

    for folder, directories, files in os.walk(root, onerror=fail):
        for entry in chain(directories, files):
            path = Path(folder, entry)
            if (path.is_symlink() or getattr(path, "is_junction", lambda: False)()
                    or (entry in directories and path.is_mount())):
                raise BackupError("لا يمكن نسخ روابط الملفات أو المجلدات داخل الوسائط.")
        for entry in files:
            path = Path(folder, entry)
            name = path.relative_to(root).as_posix()
            _validate_media_name(name)
            if not path.is_file():
                raise BackupError("يوجد عنصر غير صالح داخل مجلد الوسائط.")
            yield name, path


def _copy(source, target):
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        target.write(chunk)
    return digest.hexdigest()


def _check_references(fields, row, media):
    for field, value in zip(fields, row):
        if isinstance(field, models.FileField) and value:
            if not isinstance(value, str) or value not in media:
                raise BackupError("توجد صورة أو فيديو مسجّل في قاعدة البيانات ومفقود من ملفات الوسائط.")


def write_backup(target):
    """Write to a seekable binary stream, without holding the store in RAM."""
    root = _media_root()
    tables = _models()
    schema = _schema(tables)
    files = dict(_media_files(root))
    counts = {}
    digest = hashlib.sha256()
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        start_snapshot = connection.vendor == "postgresql" and not connection.in_atomic_block
        with transaction.atomic(), archive.open(DATA, "w", force_zip64=True) as output:
            if start_snapshot:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            for name in schema:
                model = tables[name]
                fields = model._meta.concrete_fields
                columns = [f.attname for f in fields]
                if name == "token_blacklist.outstandingtoken":
                    # Retain token IDs and revocations without exporting bearer credentials.
                    columns[columns.index("token")] = models.Value("")
                rows = model._base_manager.order_by("pk").values_list(*columns)
                counts[name] = 0
                for row in rows.iterator(chunk_size=500):
                    _check_references(fields, row, files)
                    line = (json.dumps([name, row], default=str, ensure_ascii=False) + "\n").encode()
                    if len(line) > MAX_ROW:
                        raise BackupError("يوجد سجل يتجاوز الحجم المسموح به للنسخ.")
                    digest.update(line)
                    output.write(line)
                    counts[name] += 1
        hashes = {}
        for name, path in files.items():
            with path.open("rb") as src, archive.open("media/" + name, "w", force_zip64=True) as dst:
                hashes[name] = _copy(src, dst)
        manifest = json.dumps({
            "format": FORMAT, "created": timezone.now().isoformat(), "schema": schema,
            "counts": counts, "sha256": digest.hexdigest(), "media": hashes,
        }, ensure_ascii=False).encode()
        if len(manifest) > MAX_MANIFEST:
            raise BackupError("عدد ملفات الوسائط يتجاوز سعة فهرس النسخة.")
        archive.writestr(MANIFEST, manifest)
        _check_limits(archive)


def _check_limits(archive):
    if (sum(f.file_size for f in archive.infolist()) > settings.STORE_BACKUP_MAX_BYTES
            or archive.getinfo(MANIFEST).file_size > MAX_MANIFEST):
        raise BackupError("حجم النسخة بعد فك الضغط يتجاوز الحد المحدد على الخادم.")


def _stage(archive, directory, schema):
    _check_limits(archive)
    for info in archive.infolist():
        if (info.filename != info.orig_filename or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or info.flag_bits & 1 or stat.S_ISLNK(info.external_attr >> 16)):
            raise BackupError("تحتوي النسخة على ملف غير مسموح به.")
    manifest = json.loads(archive.read(MANIFEST))
    if (not isinstance(manifest, dict) or manifest.get("format") != FORMAT
            or manifest.get("schema") != schema or not isinstance(manifest.get("media"), dict)):
        raise BackupError("النسخة لا تتوافق مع إصدار المتجر الحالي. استخدم نفس إصدار الموقع.")
    media = manifest["media"]
    expected = {DATA, MANIFEST, *("media/" + name for name in media)}
    if len(expected) != len(archive.infolist()) or set(archive.namelist()) != expected:
        raise BackupError("ملفات النسخة ناقصة أو مكررة أو لا تطابق الفهرس.")
    for name in media:
        _validate_media_name(name)
    (directory / "media").mkdir()
    uploads = (("media/" + k, v) for k, v in media.items())
    for name, checksum in chain([(DATA, manifest["sha256"])], uploads):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(name) as src, path.open("xb") as dst:
            if _copy(src, dst) != checksum:
                raise BackupError("فشل التحقق من سلامة النسخة. استخدم نسخة سليمة.")
    return manifest


def _insert_batch(cursor, model, batch):
    # Bind values through Django's field adapters. No save hooks, image re-encoding,
    # automatic timestamps, order notifications, or SQL supplied by the archive.
    quote = connection.ops.quote_name
    fields = model._meta.concrete_fields
    columns = ", ".join(quote(f.column) for f in fields)
    params = ", ".join(["%s"] * len(fields))
    cursor.executemany(
        f"INSERT INTO {quote(model._meta.db_table)} ({columns}) VALUES ({params})", batch
    )


def _replace_rows(source, manifest, tables):
    counts = dict.fromkeys(manifest["schema"], 0)
    with connection.cursor() as cursor:
        # ORM deletes would also delete live images through post_delete signals.
        for model in tables.values():
            cursor.execute(f"DELETE FROM {connection.ops.quote_name(model._meta.db_table)}")
        batch = []
        previous = None
        while line := source.readline(MAX_ROW + 1):
            if len(line) > MAX_ROW:
                raise BackupError("حجم سجل البيانات غير صالح.")
            name, row = json.loads(line)
            if name not in counts or not isinstance(row, list) or len(row) != len(manifest["schema"][name]):
                raise BackupError("يوجد سجل غير متوافق مع قاعدة البيانات.")
            if batch and (name != previous or len(batch) >= 500):
                _insert_batch(cursor, tables[previous], batch)
                batch.clear()
            fields = tables[name]._meta.concrete_fields
            _check_references(fields, row, manifest["media"])
            batch.append([f.get_db_prep_save(value, connection) for f, value in zip(fields, row)])
            counts[name] += 1
            previous = name
        if batch:
            _insert_batch(cursor, tables[previous], batch)
        if counts != manifest["counts"]:
            raise BackupError("عدد السجلات لا يطابق فهرس النسخة.")
        connection.check_constraints()


def restore_backup(source, *, require_admin=False):
    """Fully validate in private staging, then replace rows and swap media at commit."""
    root = _media_root()
    tables = _models()
    if connection.vendor not in {"sqlite", "postgresql", "mysql"}:
        raise BackupError("قاعدة البيانات لا تدعم الاستعادة.")
    if connection.vendor == "mysql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND ENGINE <> 'InnoDB'"
            )
            unsafe_tables = {name for name, in cursor.fetchall()}
        if any(model._meta.db_table in unsafe_tables for model in tables.values()):
            raise BackupError("يجب استخدام InnoDB لكل جداول المتجر قبل الاستعادة.")
    root.parent.mkdir(parents=True, exist_ok=True)
    # Refuse to replace a misconfigured directory containing unrelated files.
    for _ in _media_files(root):
        pass
    staging = Path(settings.BACKUP_DIRECTORY or root.parent)
    staging.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix=".rocks-restore-") as tmp:
        work = Path(tmp)
        try:
            with ZipFile(source) as archive:
                manifest = _stage(archive, work, _schema(tables))
            _install(work, root, tables, manifest, require_admin)
        except (BadZipFile, EOFError, zlib.error, KeyError, ValueError, TypeError, OverflowError,
                RecursionError, NotImplementedError, ValidationError, DatabaseError) as exc:
            raise BackupError("النسخة تالفة أو بياناتها غير متوافقة مع قاعدة البيانات الحالية.") from exc
    ContentType.objects.clear_cache()


def _has_admin():
    admins = get_user_model().objects.filter(is_active=True, is_staff=True, is_superuser=True)
    for password in admins.values_list("password", flat=True):
        try:
            identify_hasher(password)
        except ValueError:
            continue
        return True
    return False


def _install(work, root, tables, manifest, require_admin):
    incoming = work / "media"
    previous = work.with_name(work.name + "-previous")
    moved = installed = False
    try:
        with transaction.atomic(durable=True):
            # MySQL checks references immediately. Validate every relationship
            # in _replace_rows before committing the complete snapshot.
            with connection.constraint_checks_disabled(), (work / DATA).open("rb") as data:
                _replace_rows(data, manifest, tables)
            if require_admin and not _has_admin():
                raise BackupError("النسخة لا تحتوي على حساب مدير نظام نشط يمكن تسجيل الدخول به.")
            if root.exists():
                root.rename(previous)
                moved = True
            incoming.rename(root)
            installed = True
            with connection.cursor() as cursor:
                for statement in connection.ops.sequence_reset_sql(no_style(), tables.values()):
                    cursor.execute(statement)
    except BaseException:
        # Also undo the filesystem swap if the database commit itself fails.
        if installed:
            root.rename(incoming)
        if moved:
            previous.rename(root)
        raise
    if moved:
        try:
            shutil.rmtree(previous)
        except OSError:
            logger.warning("Previous media could not be removed: %s", previous)
