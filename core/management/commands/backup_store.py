import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.utils import timezone

from core.store_backup import BackupError, write_backup


class Command(BaseCommand):
    help = "Write a portable ZIP backup of store records and uploaded media."

    def add_arguments(self, parser):
        parser.add_argument("--directory", default=settings.BACKUP_DIRECTORY)

    def handle(self, *args, **options):
        if not options["directory"]:
            raise CommandError("Set BACKUP_DIRECTORY or pass --directory.")
        directory = Path(options["directory"]).expanduser().resolve()
        if not directory.is_dir() or any(
            directory.is_relative_to(Path(p).resolve())
            for p in [settings.MEDIA_ROOT, settings.STATIC_ROOT, *settings.STATICFILES_DIRS]
        ):
            raise CommandError("Choose an existing private directory outside media and static.")
        path = directory / f"rocks-store-{timezone.localtime():%Y%m%d-%H%M%S-%f}.zip"
        try:
            output = open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600))
            try:
                with output:
                    write_backup(output)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        except (OSError, DatabaseError, BackupError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Backup created: {path}"))
