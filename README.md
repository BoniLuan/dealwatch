# DealWatch

[Public application](https://dealwatch.boniluan.com/)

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
| `/admin/` | Django administration for users and Telegram source records |
| `/healthz/` | Web liveness |

Run `.venv/bin/python manage.py test` for the isolated automated suite. Stop the development server with Ctrl+C and unset `DEALWATCH_DATA_DIR` before running the original Telegram proof of concept. The default database remains `.local/data/dealwatch.sqlite3`. Set a private `DEALWATCH_SECRET_KEY` in the web environment if preview sessions should survive a server restart.

MVP-A uses the Discovery interface in Brazilian Portuguese. The landing page illustrates example offers with fictional prices. The interface serves its stylesheet, icons and artwork locally. Per-user bot linking, notification history and delivery from web alerts are future work. Adding a source in Django Admin records the channel without starting collection.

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

## Isolated Compose development

Prepare `.local/data` for the Compose bind mount. Prepare the private Telegram config only if you intend to run the proof-of-concept worker. Use a non-root host user and export the UID/GID before starting the project. Use either the host worker or the Compose worker for the same data and session.

Explicitly targeting `worker` with `docker compose run` activates its profile for that invocation. The `dealwatch-dev` project uses its own network and has no host port mappings. To stop its services, use `docker compose --profile telegram stop`.
