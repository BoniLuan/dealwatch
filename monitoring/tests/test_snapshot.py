from contextlib import closing
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from monitoring.management.commands import sqlite_snapshot


class SnapshotTests(SimpleTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.local = root / ".local"
        self.local.mkdir(mode=0o700)
        self.source = self.local / "dealwatch.sqlite3"
        self.backups = self.local / "backups"
        self.backups.mkdir(mode=0o700)
        with closing(sqlite3.connect(self.source)) as database:
            database.execute("CREATE TABLE item(label TEXT)")
            database.execute("INSERT INTO item VALUES ('preserved')")
            database.commit()
        mock = patch.object(sqlite_snapshot, "settings", SimpleNamespace(
            BASE_DIR=root, TELEGRAM_DIR=self.local / "telegram",
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": self.source}},
        ))
        mock.start()
        self.addCleanup(mock.stop)

    def test_online_backup_can_be_restored_without_overwriting_an_existing_database(self):
        output = StringIO()
        with closing(sqlite3.connect(self.source)) as writer:
            writer.execute("INSERT INTO item VALUES ('not committed')")
            call_command("sqlite_snapshot", "backup", "--directory", str(self.backups), stdout=output)
            writer.rollback()
        saved = Path(output.getvalue().strip())
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        restored = self.local / "restored.sqlite3"
        call_command("sqlite_snapshot", "restore", str(saved), str(restored), stdout=StringIO())
        with closing(sqlite3.connect(restored)) as database:
            self.assertEqual(database.execute("SELECT label FROM item").fetchall(), [("preserved",)])
            self.assertEqual(database.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        with self.assertRaisesMessage(CommandError, "already exists"):
            call_command("sqlite_snapshot", "restore", str(saved), str(restored), stdout=StringIO())

    def test_rejects_private_telegram_paths_and_unrestricted_directories(self):
        directory = self.local / "unchecked"
        directory.mkdir()
        directory.chmod(0o755)
        with self.assertRaisesMessage(CommandError, "directory must be private"):
            call_command("sqlite_snapshot", "backup", "--directory", str(directory), stdout=StringIO())
        with self.assertRaisesMessage(CommandError, "path inside DealWatch"):
            call_command("sqlite_snapshot", "restore", str(self.local / "telegram" / "dealwatch-invalid.sqlite3"),
                         str(self.local / "restore.sqlite3"), stdout=StringIO())
