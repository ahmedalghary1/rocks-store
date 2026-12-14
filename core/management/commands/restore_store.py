from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.store_backup import BackupError, restore_backup


class Command(BaseCommand):
    help = "Replace store data and uploaded media from a trusted store ZIP after migrate."

    def add_arguments(self, parser):
        parser.add_argument("archive", type=Path)
        parser.add_argument("--replace", action="store_true", help="Confirm replacement of all data and media.")

    def handle(self, *args, **options):
        if not options["replace"]:
            raise CommandError("This replaces ALL data and media. Pass --replace to confirm.")
        try:
            with options["archive"].expanduser().open("rb") as source:
                restore_backup(source)
        except (OSError, BackupError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS("Store data and media restored."))
