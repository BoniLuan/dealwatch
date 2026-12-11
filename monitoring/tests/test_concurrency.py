import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase


SETUP = """
from django.contrib.auth import get_user_model
from django.utils import timezone
from alerts.models import Alert
from monitoring.delivery import start_worker
from monitoring.models import CollectedPublication, Delivery, TelegramLink, TelegramSource

user = get_user_model().objects.create_user("editor")
Alert.objects.create(pk=1, owner=user, name="Editor", required_terms="split")
Alert.objects.create(pk=2, owner=user, name="Steady match", required_terms="split")
TelegramLink.objects.create(user=user, chat_id=123, linked_at=timezone.now())
source = TelegramSource.objects.create(pk=1, name="Source", identifier="@source", is_authorized=True,
                              peer_id=-1000000000001, cursor=0, covered_until=timezone.now())
publication = CollectedPublication.objects.create(source=source, peer_id=source.peer_id, message_id=0, published_at=timezone.now())
Delivery.objects.create(publication=publication, user=user, status="sent", link_id_at_match=1, linked_at_match=timezone.now())
start_worker(123456, timezone.now())
"""

WEB = """
import re
from django.contrib.auth import get_user_model
from django.test import Client
from alerts.models import Alert

client = Client(HTTP_HOST="localhost")
client.force_login(get_user_model().objects.get(username="editor"))
for index in range(35):
    if index == 1:
        confirmation = client.get("/notificacoes/historico/remover/", {"scope": "selected", "delivery": 1})
        assert confirmation.status_code == 200
        token = re.search('name="confirmation" value="([^"]+)"', confirmation.content.decode())[1]
        assert client.post("/notificacoes/historico/remover/", {"confirmation": token}).status_code == 302
    response = client.post("/alertas/1/editar/", {
        "name": f"Edited {index}", "required_terms": "split", "is_active": "on",
    })
    assert response.status_code == 302, response.status_code
assert Alert.objects.get(pk=1).name == "Edited 34"
"""

WORKER = """
from types import SimpleNamespace
from django.utils import timezone
from monitoring.bot import DeliveryResult
from monitoring.collection import prepare_page, persist_page
from monitoring.delivery import claim_next, finish_delivery
from monitoring.models import Delivery, TelegramSource

for index in range(1, 36):
    source = TelegramSource.objects.get(pk=1)
    now = timezone.now()
    publication = SimpleNamespace(id=index, date=now, message="split R$ 1.900", noforwards=False)
    persist_page(source, prepare_page([publication]), "", index, now, False)
    item = claim_next(timezone.now())
    assert item is not None, index
    finish_delivery(item[0], DeliveryResult(Delivery.Status.SENT, index), timezone.now())
"""

CHECK = """
from django.db import connection
from alerts.models import Alert
from monitoring.models import CollectedPublication, Delivery, TelegramSource

assert Alert.objects.get(pk=1).name == "Edited 34"
assert TelegramSource.objects.get(pk=1).cursor == 35
assert CollectedPublication.objects.count() == 36
assert Delivery.objects.filter(status=Delivery.Status.SENT).count() == 36
assert Delivery.objects.get(publication__message_id=0).hidden_at is not None
with connection.cursor() as cursor:
    assert cursor.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert cursor.execute("PRAGMA integrity_check").fetchone() == ("ok",)
"""


class SQLiteConcurrencyTests(SimpleTestCase):
    def test_web_and_worker_write_from_independent_processes(self):
        private_directory = Path(os.environ.get("TMPDIR") or settings.BASE_DIR / ".local")
        private_directory.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="concurrency-", dir=private_directory) as directory:
            environment = dict(os.environ, DEALWATCH_DATA_DIR=directory)
            command = [sys.executable, str(settings.BASE_DIR / "manage.py")]
            subprocess.run(
                [*command, "migrate", "--noinput"], env=environment, check=True,
                capture_output=True, timeout=20,
            )
            subprocess.run(
                [*command, "shell", "-c", SETUP], env=environment, check=True,
                capture_output=True, timeout=20,
            )
            # Each child signals readiness after Django starts, then waits for a shared start file.
            barrier = """
from pathlib import Path
from time import monotonic, sleep
import os
directory = Path(os.environ["DEALWATCH_DATA_DIR"])
(directory / os.environ["DEALWATCH_TEST_ROLE"]).touch()
deadline = monotonic() + 15
while not (directory / "start").exists():
    assert monotonic() < deadline, "other child did not start"
    sleep(0.01)
"""
            processes = [
                subprocess.Popen(
                    [*command, "shell", "-c", barrier + program],
                    env=dict(environment, DEALWATCH_TEST_ROLE=role),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                for role, program in (("web", WEB), ("worker", WORKER))
            ]
            try:
                from time import monotonic, sleep

                deadline = monotonic() + 12
                root = Path(directory)
                while not ((root / "web").exists() and (root / "worker").exists()):
                    self.assertLess(monotonic(), deadline, "children did not reach concurrency barrier")
                    sleep(0.01)
                (root / "start").touch()
                for process in processes:
                    _, errors = process.communicate(timeout=20)
                    self.assertEqual(process.returncode, 0, errors)
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                    process.communicate()
            result = subprocess.run(
                [*command, "shell", "-c", CHECK], env=environment, capture_output=True, timeout=20, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
