# DealWatch

DealWatch is a personalized deal monitoring and notification platform.

The 0.1.0 foundation includes a Django project, a local SQLite database, a development Compose definition and a Telegram proof of concept. The proof of concept monitors one authorized test channel and sends matching publication metadata to one private test chat. See [SPEC.md](SPEC.md), [ARCHITECTURE.md](ARCHITECTURE.md) and [ROADMAP.md](ROADMAP.md) for product scope and status.

## Proof-of-concept validation

**Automated.** The Django suite passed 27 tests using synthetic posts and mocked Telegram calls. It covers filters and prices, bounded recovery, duplicate prevention, and delivery outcomes including rate limits and uncertain sends.

## Local development

### MVP-A validation

The regression suite runs separately against Django's test database. The operator review covered those browser flows. The final Admin CSS refinement and mobile presentation were outside that manual review.

### Review the MVP-A web application

Use a separate SQLite database for the preview. From the DealWatch directory:

Create a regular user at `/admin/auth/user/add/` using the superuser account created interactively above. Sign out and log in as that user to try creating, editing, pausing, reactivating and deleting an alert. Create a second user if you want to verify that each account sees its own list. Enter terms on separate lines or use `|` as a separator. Use a Brazilian amount such as `1.999,90` for an optional cap.

| Route | Purpose |
| --- | --- |
| `/` | Public project introduction |
| `/login/` | User login |
| `/logout/` | Logout via POST |
| `/alertas/` | Dashboard and alert list |
| `/alertas/novo/` | Create an alert |
| `/alertas/<id>/editar/` | Edit an owned alert |
| `/alertas/<id>/pausar/`, `/alertas/<id>/ativar/` | Change an owned alert's state via POST |
| `/alertas/<id>/excluir/` | Confirm deletion, then submit via POST |
| `/notificacoes/telegram/` | Telegram linking and unlinking |
| `/notificacoes/historico/` | Private notification history |
| `/admin/` | Users, source authorization, and worker health |
| `/healthz/` | Web liveness |

Run `.venv/bin/python manage.py test` for the isolated automated suite. Stop the development server with Ctrl+C and unset `DEALWATCH_DATA_DIR` before running the original Telegram proof of concept. The default database remains `.local/data/dealwatch.sqlite3`. Set a private `DEALWATCH_SECRET_KEY` in the web environment if preview sessions should survive a server restart.

MVP-A uses the Discovery interface in Brazilian Portuguese. The landing page illustrates example offers with fictional prices. The interface serves its stylesheet, icons and artwork locally. The integrated worker, bot linking and private history are implemented. The operator validated the main MVP-B flow live.

## MVP-B validation

The [roadmap](ROADMAP.md#operational-follow-ups) lists the remaining production and controlled-environment checks.

## Validate MVP-B with an authorized test source

Use the same isolated database in both terminals. This setup preserves the proof-of-concept database and the MVP-A preview:

Use an available loopback port if needed. The web terminal needs only the public bot username, never the token or session. In Django Admin, create a regular user and add the owned or explicitly authorized test channel. Confirm **Coleta autorizada** and **Ativa**. Enable **Permite links públicos** only when direct links may be shared. Existing source records start without authorization after migration. The worker never joins a channel. Numeric channel IDs require that the account can already resolve the channel through the session. Prefer an authorized public `@username` for the first validation.

In a separate terminal, stop any running diagnostic watcher or other consumer of this bot. Reuse the local test session and private worker environment you configured for the PoC. Source only the trusted owner-only file in the worker terminal:

The worker verifies the bot name using its private token before polling. The private environment supplies `DEALWATCH_TELEGRAM_API_ID`, `DEALWATCH_TELEGRAM_API_HASH` and `DEALWATCH_BOT_TOKEN`. The local Telethon session must already be authorized. If an interactive login is required, stop the worker and use the `telegram_poc login` example below under the operator's control. The `DEALWATCH_TEST_*` variables remain specific to the PoC. Run one worker per database and bot. The diagnostic `chat-id`, login and worker commands share a file lock in the private session directory. External deployments using the same bot cannot share that lock and must stay stopped.

1. Sign in as the regular user. Open **Telegram** from the dashboard, generate a link and press **Iniciar** in the private bot chat. Return to the web page and refresh. Each new request replaces the previous code. Only its hash is stored, and it expires after ten minutes. Unlink first to move a chat. A chat linked to another account must be released from that account before a new association.
2. Create two active alerts with the same synthetic search term. Wait for the baseline log and publish one matching test post. Check that one notification lists both alerts and appears only in that user's history. A second account with a different private chat may receive its own alert independently.
3. Edit or pause an alert while the worker runs. Publish another synthetic post, then check the results. Disable the source or unlink the chat to review the corresponding gate.
4. With collection active, stop the worker, publish a matching post and restart within six hours. Verify recovery and restart again to check that the same post is not delivered twice. Django Admin shows the heartbeat, last failure, pending count and oldest pending age, plus success and gap timestamps for each source.

Stop the worker and web server with Ctrl+C. To return to the original PoC later, unset `DEALWATCH_DATA_DIR` before running its commands.

### Delivery states and operational limits

The history shows pending, sending, sent, failed, uncertain and suppressed outcomes. Pending work is sent at a maximum of one notification per second. A confirmed rate-limit rejection is retried after the provider delay. A DNS failure before a request is sent is retried after 15 seconds. Other explicit rejections are final. Timeouts, ambiguous responses and interrupted sends are recorded as uncertain without an automatic resend. Pending results expire when the publication leaves the six-hour window. Revoked sources, inactive users, changed links and alerts edited or paused since matching can suppress pending delivery. The check runs immediately before claiming the send. An HTTP request already in progress may still finish.

Each eligible source processes up to 100 posts, oldest first, per polling pass. Further pages remain eligible on the next pass. A first baseline or reactivation through Admin starts with new posts. Recovery covers history still visible in the last six hours, and outages that extend beyond that window record a gap. The bot's own update queue is limited by Telegram retention. Store a consistent SQLite backup using the SQLite backup API or a copy taken with both processes stopped. Exclude the worker's private directory from conventional backups.

## Configure Telegram in your own terminal

2. Create the private config file once. Edit it locally and fill in the API ID, API hash and bot token. Keep the file in the worker directory and preserve the permissions. Treat it as a shell file containing trusted assignments.

3. In Telegram, send exactly `/start` to the test bot from your private chat. Use the command below to read that chat ID locally and set `DEALWATCH_TEST_CHAT_ID` in your private config file. Run it within 24 hours of sending `/start`. If more than one private chat starts the bot, the command asks you to resolve the ambiguity locally.

4. Authenticate your Telegram account interactively. The command prompts for your phone number, login code and two-step verification password if enabled. Enter them only in your terminal. Leave the running worker stopped during login.

The worker directory must be owned by the operator and mode 0700. Keep `worker.env` and `dealwatch.session` owner-only and exclude the whole directory from conventional backups. The web process requires only the data directory. For incident response, stop the worker and terminate the DealWatch session in the official Telegram client under **Settings → Devices**. Revoke the test bot token through BotFather if it is exposed. Run a new interactive login after moving the revoked local session file aside in the same private directory.

## Run the live proof of concept

Use `Ctrl+C` to stop the worker. Wait for the baseline log before publishing the first post:

- Publish `DealWatch teste: produto sintético por R$ 1.899,90`. With the sample filter, expect one notification. Try the same wording as a caption to validate media captions. A new publication gets a new Telegram ID even if its text repeats.
- Try `DealWatch teste: 12x de R$ 199,90`, `DealWatch teste: R$ 2.001,00` and a post with `cancelado`. These should produce no alert with the sample filter.
- Stop the worker, post one matching message and restart within six hours. Expect one recovered alert. Restart again to check that it is not delivered twice. The initial baseline skips previous history. During later recovery at most five matches await delivery, and excess matches remain in history as suppressed.
- Enable `DEALWATCH_INCLUDE_SOURCE_LINK='1'` only if the channel permits sharing direct links. Protected publications omit their links. Alerts carry the source and publication ID, and the extracted total when available. The application omits full post text and media.
- Inspect the local delivery counts in the Django shell without printing credentials or post content.

The price parser requires an explicit `R$` amount. It recognizes common Brazilian values and some installment markers. Multiple distinct totals, ranges, qualifying values and unsupported amounts can yield no price. It skips unsupported offers rather than calculating prices or converting payment conditions. Without a price cap, textual matches can still trigger an alert. A rejected or uncertain delivery remains visible in local history and does not get an automatic retry.

## Production validation

## Discovery 2.0 preview

### Test alert rules

Open **Testar alerta** inside a new or existing alert. Paste a sample publication and run the test with the current terms and optional price limit. The result distinguishes required terms, alternatives, exclusions and the price condition. Editing the sample or rules invalidates the result. The editor can still save normally after a failed test.

The test compares rules only. It does not simulate source permissions, the link to a Telegram chat or delivery. The server accepts up to 4,000 characters of sample text and does not store or echo it. The optional tester uses JavaScript. Native create and edit forms remain usable without it.

## Isolated Compose development

Prepare `.local/data` for the Compose bind mount. Prepare the private Telegram config only if you intend to run a worker. Compose defaults to the integrated worker and shared local data volume. Use a non-root host user and export the UID/GID before starting the project. Use either the host worker or the Compose worker for the same data and session.

Explicitly targeting `worker` with `docker compose run` activates its profile for that invocation. The `dealwatch-dev` project uses its own network and has no host port mappings. To stop its services, use `docker compose --profile telegram stop`.

## 0.5 release

DealWatch 0.5.0 recognizes product headings and separately authorized commercial links. Cross-source equivalence runs in observational mode. See the [release record](ops/RELEASE-0.5.0.md).

## 0.4 release

The 0.4.0 release adds Telegram linking replies, a private command menu and portal connection checks. The administrative console adds paginated lists, permission-aware indicators and a password status panel that uses Django's existing reset form. See the [release record](ops/RELEASE-0.4.0.md).

## 0.3 release

The 0.3.4 release adds a Brazilian Portuguese [public guide](https://dealwatch.boniluan.com/guia/), with illustrated onboarding and help for alerts, prices, Telegram and history. See 3.4 release record](ops/RELEASE-0.3.4.md).

The [0.3.2 release record](ops/RELEASE-0.3.2.md) documents the pricing, notification and thumbnail refinements, rollout checks and rollback.

 Live media is enabled only on the authorized DealWatch Lab source. The [0.3.1 hotfix](ops/RELEASE-0.3.1.md) records the five production results, the photo queue fix and the remaining live photo-send check.
