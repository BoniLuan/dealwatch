# Install DealWatch

Follow the [local quickstart](../README.md#run-locally) for a browser preview and automated tests. Use a fresh database. The public repository contains the app, its migrations and generic deployment profiles. The development Compose file also binds the web service to loopback on port 8000 by default. Set DEALWATCH_DEV_PORT to use a different local port.

## Local Telegram integration

Skip this section for local matching and UI work. To try Telegram, create a dedicated bot and use a Telegram account permitted to read a test channel you control.

~~~bash
umask 077
install -d -m 700 .local/telegram
install -m 600 .env.example .local/telegram/worker.env
~~~

Fill in the API ID, API hash and bot token privately in the copied file. Keep the file and Telethon session readable only by the worker account. Set the web process's bot username separately, without the @ prefix. Load this file only from a trusted operator-controlled path. The development and production Compose worker entrypoints source the file as shell configuration.

~~~bash
set -a
. ./.local/telegram/worker.env
set +a
.venv/bin/python manage.py telegram_poc login
.venv/bin/python manage.py telegram_worker
~~~

Run the first login in an interactive terminal. The session, worker lock and private environment share an owner-only directory. Keep one worker per bot and collection session. Activate the test source in Django Admin after verifying that the collection account has access and permission to use it. Use the web app's **Telegram** settings to pair a private chat with the test account. Set the public HTTPS URL of your own instance to include a DealWatch button in Telegram messages.

## Environment variables

| Variable | Purpose |
| --- | --- |
| DEALWATCH_DEBUG | Set to 1 only for local development. Production settings disable debug. |
| DEALWATCH_DATA_DIR | Host path for a native run's SQLite directory. Defaults to .local/data. |
| DEALWATCH_SECRET_KEY | Optional persistent development key. Production requires a dedicated signing key. |
| DEALWATCH_SECRET_KEY_FILE | Web signing key mounted into the production container. Compose uses DEALWATCH_WEB_SECRET_FILE on the host. |
| DEALWATCH_ALLOWED_HOSTS | Explicit comma-separated hostnames for production. |
| DEALWATCH_CSRF_TRUSTED_ORIGINS | Explicit comma-separated HTTPS origins when needed by the deployment. |
| DEALWATCH_TRUSTED_PROXY_IPS | Explicit comma-separated IP addresses of the reverse proxy on the trusted link to Gunicorn. |
| DEALWATCH_HSTS_SECONDS | HSTS duration in seconds for HTTPS. Set after validating routing and HTTPS. |
| DEALWATCH_BOT_USERNAME | Optional user-facing bot username without @. It enables the web linking workflow. |
| DEALWATCH_PUBLIC_URL | Optional canonical HTTPS URL for Telegram buttons. |
| DEALWATCH_TELEGRAM_API_ID, DEALWATCH_TELEGRAM_API_HASH, DEALWATCH_BOT_TOKEN | Worker-only credentials for the collection account and bot. |
| DEALWATCH_CROSS_SOURCE_DEDUPE | Keep at observe for observational cross-source comparison. |

The worker example also documents test-channel and chat variables for the single-channel diagnostic command. They are optional for the integrated worker. For Compose paths, user IDs and media quota, see [the production template](../.env.production.example) and [media overlay](../compose.media.yaml).

## Independent Docker installation

Docker with Compose v2 can build the production image and validate the service definitions. The proxy and its TLS certificate are supplied by the operator. A fresh installation starts with its own SQLite database and only starts the Telegram worker when enabled explicitly.

~~~bash
umask 077
install -d -m 700 .local/runtime/data .local/runtime/telegram .local/runtime/media
install -m 600 .env.production.example .local/runtime/compose.env
python3 -c 'import secrets; print(secrets.token_urlsafe(64))' > .local/runtime/web-secret-key
docker build --target production -t dealwatch:0.6.1 .
~~~

Use those provisioning commands once in a fresh checkout. The private Compose file owns all host-side paths. Edit it to set the deployment hostname, HTTPS origin, the actual proxy address and the deploy user's UID and GID. Ensure the non-root container user owns the SQLite directory and can read its own private mounts. The web secret file is mounted only into the web service.

~~~bash
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml config --quiet
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml run --rm --no-deps web python manage.py migrate
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml run --rm --no-deps web python manage.py createsuperuser
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml up -d web
~~~

Connect the operator's HTTPS proxy to the web service on a private Docker network. The Compose base publishes no host ports. Forward the original Host and set X-Forwarded-Proto from the proxy's actual connection scheme, replacing any client-supplied value. Gunicorn trusts forwarded scheme headers only from the configured proxy addresses. Block direct public access to the application port and internal health endpoint. Validate hostname rejection, HTTPS redirect, secure cookies and CSRF before opening access.

For Telegram in this setup, put the worker environment and its own session in the owner-only directory configured by DEALWATCH_WORKER_PRIVATE. With the worker stopped, use the worker container as the same UID for the interactive Telegram login.

~~~bash
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml --profile telegram run --rm --no-deps worker python manage.py telegram_poc login
docker compose --env-file .local/runtime/compose.env -f compose.production.yaml --profile telegram up -d worker
~~~

Add compose.media.yaml after compose.production.yaml only if you provision private photo storage and authorize storage per source. Web receives a read-only media mount. Keep SQLite snapshots in a private directory and test recovery to a new path with the sqlite_snapshot management command. Reconcile pending delivery state and checkpoints before resuming a restored worker.
