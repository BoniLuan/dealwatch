#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

project=dealwatch-c1-check
mock="$project-synthetic-worker"
if docker inspect "$mock" >/dev/null 2>&1 || [[ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$project")" ||
      -n "$(docker network ls -q --filter "label=com.docker.compose.project=$project")" ]]; then
    echo "The validation project already exists." >&2
    exit 1
fi
[[ "$(id -u)" != 0 ]] || { echo "Run as a non-root user with Docker access."; exit 1; }
export DEALWATCH_VALIDATION_PORT=18090
if [[ -n "${1:-}" && "$1" != "--skip-suite" ]]; then export DEALWATCH_VALIDATION_PORT="$1"; fi
[[ -z "$(ss -lntH "sport = :$DEALWATCH_VALIDATION_PORT")" ]] ||
    { echo "Selected loopback port is in use." >&2; exit 1; }

compose() {
    docker compose --env-file /dev/null -p "$project" -f compose.production.yaml -f compose.validation.yaml "$@"
}
umask 077
mkdir -p .local
scratch="$(mktemp -d "$PWD/.local/c1-validation.XXXXXX")"
cleanup() {
    result=$?
    trap - EXIT
    if (( result != 0 )); then
        compose ps --all || :
        compose logs --tail 35 web || :
        docker logs --tail 35 "$mock" || :
    fi
    if [[ "$(docker ps -aq --filter "name=^/$mock$" --filter "label=com.docker.compose.project=$project")" ]]; then
        docker rm -f "$mock" >/dev/null || result=1
    fi
    if ! compose --profile telegram down --timeout 45; then
        echo "Could not stop the validation project. Preserved data at $scratch." >&2
        exit 1
    fi
    rm -r -- "$scratch"
    exit "$result"
}
trap cleanup EXIT
mkdir "$scratch/data" "$scratch/telegram" "$scratch/backups" "$scratch/restore"
python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > "$scratch/synthetic-web-key"
export DEALWATCH_STORAGE="$scratch/data" DEALWATCH_WEB_SECRET_FILE="$scratch/synthetic-web-key"
export DEALWATCH_WORKER_PRIVATE="$scratch/telegram"
export DEALWATCH_UID="$(id -u)" DEALWATCH_GID="$(id -g)" DEALWATCH_IMAGE="${DEALWATCH_IMAGE:-dealwatch:0.6.1}"
export DEALWATCH_BOT_USERNAME=DealWatchExampleBot
export DEALWATCH_ALLOWED_HOSTS="" DEALWATCH_CSRF_TRUSTED_ORIGINS=""
export DEALWATCH_TRUSTED_PROXY_IPS="" DEALWATCH_HSTS_SECONDS=0

docker image inspect "$DEALWATCH_IMAGE" >/dev/null
compose --profile telegram config --quiet
compose run --rm --no-deps web python manage.py migrate --noinput
compose run --rm --no-deps web python manage.py migrate --check
compose run --rm --no-deps web python manage.py makemigrations --check --dry-run

if [[ "$*" != *"--skip-suite"* ]]; then
    docker run --rm --network none --read-only --tmpfs /tmp:rw,size=32m --memory 640m --cpus .75 \
    "${DEALWATCH_TEST_IMAGE:-dealwatch:0.6.1-test}" python manage.py test --verbosity 1
fi
docker run --rm --network none "$DEALWATCH_IMAGE" python -m pip --no-cache-dir check
docker run --rm --network none "$DEALWATCH_IMAGE" python -c \
    'import os,sqlite3,sys; from pathlib import Path; assert os.getuid()!=0; assert not any(Path("/app/.local").glob("**/*.*")); print(f"Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}, UID {os.getuid()}")'
docker run --rm --network none "$DEALWATCH_IMAGE" dpkg-query -W libsqlite3-0

production() {
    compose run --rm --no-deps -e DJANGO_SETTINGS_MODULE=config.production \
        -e DEALWATCH_ALLOWED_HOSTS=dealwatch.example.test \
        -e DEALWATCH_CSRF_TRUSTED_ORIGINS=https://dealwatch.example.test web "$@"
}
production python manage.py check --deploy
production python manage.py shell -c '
from django.conf import settings
from django.test import Client
assert not settings.DEBUG and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
assert settings.SECURE_PROXY_SSL_HEADER is None
client = Client(enforce_csrf_checks=True, HTTP_HOST="dealwatch.example.test")
assert client.get("/login/").status_code == 301
response = client.get("/login/", secure=True)
assert response.status_code == 200 and response.cookies["csrftoken"]["secure"]
assert response["X-Frame-Options"] == "DENY" and response["Referrer-Policy"] == "same-origin"
for path in ("/", "/static/dealwatch.css"):
    assert Client(HTTP_HOST="untrusted.invalid").get(path, secure=True).status_code == 400
form = {"csrfmiddlewaretoken": response.cookies["csrftoken"].value}
assert client.post("/login/", form, secure=True, HTTP_ORIGIN="https://untrusted.invalid").status_code == 403
assert client.post("/login/", form, secure=True, HTTP_ORIGIN="https://dealwatch.example.test").status_code == 200
print("Production HTTPS, cookies, Host and CSRF checks passed.")
'

compose up -d --wait --wait-timeout 25 web
web_id="$(compose ps -q web)"
url="http://127.0.0.1:$DEALWATCH_VALIDATION_PORT"
status() {
    curl --noproxy '*' --silent --show-error --output /dev/null --write-out '%{http_code}' "$url$1"
}
for path in / /login/ /healthz/ /static/dealwatch.css /static/admin/css/base.css \
    /alertas/ /alertas/precos/ /alertas/1/precos/ /notificacoes/fontes/ /notificacoes/historico/ /admin/ /.local/data/dealwatch.sqlite3 /.local/telegram/dealwatch.session; do
    case "$path" in
        /.local/*) expected=404 ;;
        /alertas/*|/notificacoes/fontes/|/notificacoes/historico/|/admin/) expected=302 ;;
        *) expected=200 ;;
    esac
    actual="$(status "$path")"
    [[ "$actual" == "$expected" ]]
    echo "$actual $path"
done
css="$(curl --noproxy '*' --silent --show-error "$url/" | python3 -c '
import re,sys
html=sys.stdin.read()
assert "DealWatch" in html
print(re.search(r"href=\"(/static/dealwatch\.[a-f0-9]+\.css)\"", html)[1])
')"
[[ "$(status "$css")" == 200 ]]
docker inspect --format '{{json .Config.Env}}' "$web_id" | python3 -c '
import json,sys
keys={pair.split("=", 1)[0] for pair in json.load(sys.stdin)}
assert not keys & {"DEALWATCH_BOT_TOKEN", "DEALWATCH_TELEGRAM_API_ID", "DEALWATCH_TELEGRAM_API_HASH"}
'
docker inspect --format '{{json .Mounts}}' "$web_id" | python3 -c '
import json,sys
destinations={entry["Destination"] for entry in json.load(sys.stdin)}
assert destinations == {"/app/.local/data", "/run/secrets/web_key"}, destinations
'
docker inspect --format 'Published web bindings: {{json .NetworkSettings.Ports}}' "$web_id"
docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} memory={{.MemUsage}}' "$web_id"

compose run -T --rm --no-deps web python manage.py shell <<'PYTHON'
from django.contrib.auth import get_user_model
from django.utils import timezone
from alerts.models import Alert
from monitoring.delivery import start_worker, claim_next
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource

now = timezone.now()
user = get_user_model().objects.create_user("c1-synthetic")
alert = Alert.objects.create(owner=user, name="Synthetic", required_terms="split")
link = TelegramLink.objects.create(user=user, chat_id=123, linked_at=now)
source = TelegramSource.objects.create(name="Synthetic", identifier="@synthetic", is_authorized=True,
                                       peer_id=-1000000000001, cursor=1, covered_until=now, public_audience=True)
publication = CollectedPublication.objects.create(source=source, peer_id=source.peer_id, message_id=1, published_at=now)
delivery = Delivery.objects.create(publication=publication, user=user, link_id_at_match=link.pk, linked_at_match=now)
AlertMatch.objects.create(delivery=delivery, alert=alert, name=alert.name, alert_updated_at=alert.updated_at)
start_worker(777, now)
assert claim_next(now)[0] == delivery.pk
PYTHON

compose run -d --no-deps --name "$mock" --entrypoint python \
    -v "$PWD/ops/validate_worker.py:/app/validate_worker.py:ro" worker /app/validate_worker.py
[[ "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$mock")" == "none" ]]
for ((i=0; i<100; i++)); do
    if docker logs "$mock" 2>&1 | grep -F 'synthetic attempt in flight' >/dev/null; then break; fi
    [[ "$(docker inspect --format '{{.State.Running}}' "$mock")" == true ]]
    sleep .15
done
docker logs "$mock" 2>&1 | grep -F 'synthetic attempt in flight' >/dev/null
docker exec "$mock" python -c '
import fcntl, os
with os.fdopen(os.open("/app/.local/telegram/worker.lock", os.O_RDONLY | os.O_NOFOLLOW), "rb") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Concurrent worker lock rejected")
    else:
        raise AssertionError("A second worker acquired the active session lock")
'
docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} memory={{.MemUsage}}' "$mock"
docker kill --signal=TERM "$mock" >/dev/null
sleep .3
touch "$scratch/data/complete-synthetic-send"
timeout 40 docker wait "$mock" >/dev/null
[[ "$(docker inspect --format '{{.State.ExitCode}}' "$mock")" == "0" ]]
docker logs "$mock" 2>&1 | grep -F 'synthetic client disconnected' >/dev/null
echo "SIGTERM completed the in-flight delivery and exited cleanly."
docker start "$mock" >/dev/null
for ((i=0; i<100; i++)); do
    if [[ "$(docker logs "$mock" 2>&1 | grep -Fc 'synthetic polling ready')" == "2" ]]; then break; fi
    [[ "$(docker inspect --format '{{.State.Running}}' "$mock")" == true ]]
    sleep .15
done
[[ "$(docker logs "$mock" 2>&1 | grep -Fc 'synthetic polling ready')" == "2" ]]
docker stop "$mock" >/dev/null
[[ "$(docker inspect --format '{{.State.ExitCode}}' "$mock")" == "0" ]]
[[ "$(docker logs "$mock" 2>&1 | grep -Fc 'synthetic attempt in flight')" == "1" ]]

compose up -d --force-recreate --wait --wait-timeout 25 web
compose run -T --rm --no-deps web python manage.py shell -c '
from django.db import connection
from monitoring.models import AlertMatch, Delivery, TelegramSource, WorkerState
assert list(Delivery.objects.order_by("publication__message_id").values_list("status", flat=True)) == ["uncertain", "sent"]
match = AlertMatch.objects.get(delivery__publication__message_id=2)
assert len(match.history_product) == 64 and "url" not in match.offer_details
assert match.price_decision["selected"]["cents"] == 185000
source=TelegramSource.objects.get(identifier="@synthetic")
assert source.cursor == 2 and source.last_success_at
state=WorkerState.objects.get(pk=1)
assert state.heartbeat_at and state.bot_offset == 8 and state.last_failure == "Bot getUpdates: 503"
with connection.cursor() as cursor:
    assert cursor.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert cursor.execute("PRAGMA integrity_check").fetchone() == ("ok",)
print("Graceful stop, checkpoint, heartbeat, interrupted delivery, bot offset, price evidence and restart deduplication verified.")
'

snapshot="$(compose run -T --rm --no-deps -v "$scratch/backups:/app/.local/backups" web \
    python manage.py sqlite_snapshot backup)"
compose run -T --rm --no-deps -v "$scratch/backups:/app/.local/backups:ro" \
    -v "$scratch/restore:/app/.local/restore" web python manage.py sqlite_snapshot restore \
    "$snapshot" /app/.local/restore/restore.sqlite3
compose run -T --rm --no-deps -v "$scratch/restore:/app/.local/restore:ro" web python -c '
import os, sqlite3
path = "/app/.local/restore/restore.sqlite3"
assert os.stat(path).st_mode & 0o777 == 0o600
db = sqlite3.connect("file:" + path + "?mode=ro", uri=True)
assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
assert db.execute("SELECT status FROM monitoring_delivery ORDER BY id").fetchall() == [("uncertain",),("sent",)]
print("Online backup restored with preserved data and private permissions.")
'
echo "Container validation completed."
