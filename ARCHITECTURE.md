# Architecture

DealWatch is a Django monolith with a web process and a single worker. Both use the same development image and a local SQLite volume. The web process serves the institutional page, Django authentication and administration, the alert dashboard, and `/healthz/` for liveness. The worker runs the `telegram_poc watch` management command. Development Compose uses its own network, publishes no host ports and gives only the worker access to the Telegram directory.

## Web and administration

`alerts.Alert` belongs to a Django user. The dashboard and all object actions scope database queries to the authenticated user. The form stores the original filter text, validates its normalized terms through the existing matcher and stores the optional maximum as integer centavos. Django handles sessions and CSRF. Discovery uses local CSS and SVG assets. The Admin stylesheet adjusts the native layout and colors while Django handles light, dark, and automatic theme selection.

`monitoring.TelegramSource` is the administrative catalog for named Telegram sources. It stores a unique channel identifier and an active flag. `ChannelProgress` holds the proof-of-concept cursor and delivery destination, so it remains independent from the catalog. The proof-of-concept worker continues to use its operator configuration. The next stage will connect web alerts and approved sources to the worker.

The additive migrations are `alerts.0001_initial`, `monitoring.0003_telegramsource`, and Django's built-in authentication, admin, and session migrations. The web preview can use a separate database directory selected by `DEALWATCH_DATA_DIR`.

## Collection and delivery

1. The first successful run for a channel records the latest publication as its baseline. Later scans use Telethon to check history every 15 seconds. Text posts and captions enter the same matcher. The worker pins the resolved channel ID across reconnects and binds its progress to the configured test chat.
2. Each scan reads after the persisted cursor, within the previous six hours. It processes up to the 500 newest publications in ID order. Scans exceeding that limit log the truncation and advance past the older publications. Recovery requires the posts to remain visible in channel history.
3. One short transaction inserts publication identities, extracted price, match results and statuses, and advances the cursor. A unique constraint protects channel/message identity. Only five matches can wait for delivery at once. Excess matches are marked suppressed and remain in history. Pending deliveries expire at six hours. Posts themselves and media files are omitted from storage.
4. A second transaction marks one pending delivery as sending before the Bot API call. A positive response marks it sent. Structured API rejections mark it failed. Network timeouts, server failures and unexpected responses mark it uncertain. Startup converts interrupted sending records to uncertain. Failed and uncertain publications receive no automatic retry. A rate limit delays the next send using a persisted deadline. Other recipients and cross-channel semantic deduplication are outside this proof of concept.
5. The worker prunes publication records older than 90 days at startup and during daily maintenance. The cursor remains durable. Network requests always run outside SQLite transactions. Console logs record operational events and delivery outcomes.

## SQLite and deployment

The proof of concept keeps SQLite's default rollback journal. The host exposes SQLite 3.46.1. Confirm vendor patch status or a fixed version before enabling WAL, then test representative web writes during recovery and monitor lock errors. Django uses a five-second lock timeout and short immediate transactions for writes. Consider a project-owned PostgreSQL instance if contention becomes persistent. See the [SQLite WAL notes](https://www.sqlite.org/wal.html#walreset).
