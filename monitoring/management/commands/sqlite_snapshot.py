import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import mkstemp
from time import monotonic

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def project_path(value):
    candidate = Path(value)
    if candidate.is_symlink():
        raise CommandError("Use a real database or backup path, without a file symlink.")
    path = candidate.resolve()
    if (
        not path.is_relative_to(settings.BASE_DIR / ".local")
        or path.is_relative_to(settings.TELEGRAM_DIR.resolve())
        or any(part == "telegram" or ".session" in part for part in path.parts)
    ):
        raise CommandError("Choose an application database or backup path inside DealWatch.")
    return path


def copy_database(source, destination):
    if not source.is_file():
        raise CommandError("The source SQLite file does not exist.")
    if not destination.parent.is_dir():
        raise CommandError("Prepare the destination directory first.")
    if destination.parent.stat().st_mode & 0o077:
        raise CommandError("The destination directory must be private (0700).")
    if destination.exists() or destination.is_symlink():
        raise CommandError("The destination already exists.")

    deadline = monotonic() + 30

    def check_deadline(status, remaining, total):
        if monotonic() > deadline:
            raise TimeoutError("Timed out while taking a consistent SQLite snapshot.")

    descriptor, filename = mkstemp(prefix=".sqlite-snapshot-", dir=destination.parent)
    os.close(descriptor)
    temporary = Path(filename)
    try:
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=2)) as original,
            closing(sqlite3.connect(temporary, timeout=2)) as snapshot,
        ):
            original.backup(snapshot, pages=128, progress=check_deadline, sleep=0.1)
            if snapshot.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise CommandError("The copied SQLite database failed its integrity check.")
        with temporary.open("rb") as copied:
            os.fsync(copied.fileno())
        # Publish the complete file atomically and never replace an existing database.
        os.link(temporary, destination)
        parent = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except FileExistsError:
        raise CommandError("The destination already exists.") from None
    finally:
        temporary.unlink()


class Command(BaseCommand):
    help = "Create or restore a consistent DealWatch SQLite snapshot."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        backup = actions.add_parser("backup")
        backup.add_argument("--directory", default=settings.BASE_DIR / ".local" / "backups")
        restore = actions.add_parser("restore")
        restore.add_argument("snapshot")
        restore.add_argument("destination")

    def handle(self, *args, **options):
        try:
            database = settings.DATABASES["default"]
            if database["ENGINE"] != "django.db.backends.sqlite3":
                raise CommandError("This command requires the DealWatch SQLite backend.")
            if options["action"] == "backup":
                source = project_path(database["NAME"])
                directory = project_path(options["directory"])
                timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                destination = directory / f"dealwatch-{timestamp}.sqlite3"
            else:
                source = project_path(options["snapshot"])
                if not source.name.startswith("dealwatch-") or source.suffix != ".sqlite3":
                    raise CommandError("Select a DealWatch SQLite snapshot to restore.")
                destination = project_path(options["destination"])
            copy_database(source, destination)
        except (OSError, sqlite3.Error) as error:
            raise CommandError(f"SQLite snapshot failed ({type(error).__name__}).") from None
        self.stdout.write(str(destination))
