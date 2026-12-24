# Architecture

DealWatch is a Python 3.14 and Django 5.2 monolith. Gunicorn and WhiteNoise serve the web process, while a single `telegram_worker` process collects posts with Telethon and sends notifications through the Telegram Bot API. Both use the same image and SQLite database. Discovery uses Django templates, local CSS and SVG assets, and vanilla JavaScript. Pillow handles private photo conversion. Exact versions are pinned by the [Dockerfile](Dockerfile) and [requirements](requirements.txt).

## Web, permissions and history

- User-owned alerts, history, Telegram links and photos are scoped to the authenticated account. Django sessions and CSRF protect forms and actions. Private responses use no-store caching. Public templates use illustrative data. Discovery Admin uses native model permissions, bounded operational metrics and 25-row pages. The user panel exposes password availability and Django's reset action without displaying the password hash.
- History queries separate visible rows from the ledger used for deduplication and the seven-day sent count. Removal confirms the user, scope, cutoff and set digest in a signed expiring token. After checking ownership, retention and terminal state, the server updates only `hidden_at` in batches of up to 200. A retry skips rows that are already hidden.
- The tester uses an authenticated, CSRF-protected POST. For an edit it loads only an alert owned by the requesting user. The worker's rule and price predicates run in memory against a bounded sample. The sample is neither echoed nor persisted. Terms and inferred results are escaped, and the client cancels or invalidates stale results. The tester reports link identification without opening the destination.
- SQLite stores timestamps in UTC. Django presents dates in America/Sao_Paulo.

## Matching, prices and offer metadata

The worker compiles active alerts and folds each publication once. `monitoring/matching.py` selects the block associated with its terms. Positive terms try exact tokens before controlled aliases and unit variants in flexible mode. Negative terms use the precise representation. `monitoring/prices.py` parses the original text or caption into blocks, keeping the product's instructions and price conditions together while filtering known promotional footers. Matching terms from one product must not supply a price for another.

`AlertMatch` stores a versioned price snapshot and optional versioned product metadata. A single publication may associate different products and prices with different recipients or matched alerts. Web and Telegram presentations group only compatible snapshots and use the publication's legacy price for older records. The snapshot stores a bounded heading and, when expressly authorized, a single unambiguous commercial URL. Full source text and unauthorized raw URLs are discarded. `monitoring/offer_quality.py` preserves the original product URL and affiliate parameters without resolving redirects or consulting external sources.

## Price history

The alert price history uses the matching ledger and its existing retention and delivery pipeline. A single query starts from the alert foreign-key index and streams one owner's visible sent matches from active, authorized and currently unprotected sources in the existing 90-day window. Source grants, publication text, links and chat identifiers are excluded from the response. Hidden deliveries are excluded before aggregation. Changes to the alert's rules, name or pause status leave historical observations attached to its ID. Deletion clears the existing alert foreign key, keeping the delivery ledger under its existing retention rule.

Before persistence, the worker derives a versioned SHA-256 identity from a single recognized direct product URL, the exact normalized product heading and the explicit seller if present. It retains the original URL bytes in the identity calculation, including variant and query data. The match stores the digest in a nullable column. It can group across sources with identical evidence even when commercial link sharing is disabled. The existing authorization and unprotected-message checks still gate persistence. A product with multiple candidates, a short link, an ambiguous price or unsupported conditions does not enter the series. The strict eligibility check runs only for a single interpretable block and never changes the notification price decision.

The selected integer total is categorized by payment method, installment terms, coupon details, minimum purchase and promotional terms. Freight and cashback are outside the product total. The first occurrence of an equal total with the same identity and terms anchors a six-hour inclusive comparison across sources, independent of notification equivalence. Later repeats within that window do not update the count or timestamp. The query rebuilds the aggregates from eligible rows and keeps the latest 20 points for each chart. Exact URL and title matching can split an offer when its link or wording changes. Existing snapshots are retained without backfill.

## Source permissions and private media

`TelegramSource` scopes active collection, original publication links, commercial-link redistribution, and three media grants. Collection requires an active source with explicit collection authorization. A public publication link requires its own grant and a current verified channel username. Commercial links require their separate explicit grant and unprotected content. Review the source grants before enabling commercial redistribution.

A photo requires specific storage authorization. Web display and bot redistribution are separate grants that depend on storage. Use a disposable channel you control for any authorized live check. The worker checks protection and permission during collection, acquisition and before sending. Authenticated history rechecks the user's non-hidden delivery and current source access. A withdrawal blocks subsequent use, while a response or Telegram upload already in progress may finish.

Media files reside in a private quota-limited mount outside static paths. The worker writes files atomically and the web mount is read-only. SQLite stores bounded metadata and checksums, rather than photo blobs. Eligible photos can enrich history after an offer goes out as text, and missing files use placeholders.

## Source audience and requests

Active, globally authorized sources have a verified public audience or explicit account grants. A successful peer check establishes whether a channel is public and unprotected. A private or protected channel requires an account grant to appear in the portal or produce new notifications. The migration marks the existing verified public sources without changing their collection, sharing, or media permissions. A newly available source starts enabled for each eligible account.

A unique account-source preference records when the account disabled the source. The worker excludes muted or ineligible accounts during matching and rechecks eligibility when persisting and reserving deliveries. Disabling suppresses pending rows in the same immediate SQLite transaction. The sender checks the account again immediately before text or photo I/O. A disable followed by a re-enable still invalidates older reserved deliveries. A Telegram request already in progress can finish and record its result. Historical deliveries and price series retain their original visibility rules.

An authenticated user submits a canonical public handle. Pending equivalent requests share a proposal, with separate private receipts for the applicants. SQLite immediate transactions serialize quota and duplicate checks. The worker validates only records explicitly queued by staff, using the existing authenticated collection session. It resolves the exact handle, checks a canonical broadcast identity, and reads at most one message. It never joins a channel. Approval records staff, time and an internal reason, and can prepare an inactive, unauthorized source with the pinned peer. Separate source activation requires fresh validation and explicit collection authorization. Existing content and media grants control all further use.

A background task coalesces administrative notices into one batch per 15 minutes for up to five active linked superusers. The message contains a generic notice and a link to Admin. A claimed batch is attempted once. Transport errors are isolated from the offer queue.

## Collection, delivery and Telegram linking

1. Telethon pins each authorized source's peer and maintains its own checkpoint. The first scan establishes a baseline. Each subsequent poll reads up to 100 posts per source, oldest first, on a 15-second polling cadence. The checkpoint commits with publication and delivery rows. The six-hour recovery window is bounded by publication time. Gaps are recorded when older history cannot be recovered. A silent source can still have successful scans.
2. Publications are unique by Telegram peer and message ID. Deliveries are unique by publication and recipient. Matched alerts and their snapshots stay attached to each delivery. The sender rechecks the source, active recipient, chat binding and matching alert versions before reserving the send.
3. The sender reserves a `sending` row before network I/O. A confirmed 429 or a known pre-send failure can be retried. Other explicit 4xx rejections are final. Timeouts, ambiguous responses and interrupted sends become uncertain and receive no automatic retry. Historical publications, deliveries and media expire after up to 90 days. Pending deliveries expire outside the six-hour recovery window. Recovery limits and retention are defined in [policy.py](monitoring/policy.py).
4. A Telegram code is single use with a ten-minute validity. The stored digest, redeemed link and consumed bot update offset are transactionally coordinated. The worker confirms links after commit. Private commands use the Bot API's native menu. Portal connection tests are bound to the exact current link, have a one-minute per-account cooldown and expire from the queue in two minutes. Test results and used-code digests are pruned separately from offers. The persisted polling offset is omitted after six days of inactivity so a new Telegram sequence can establish itself.
5. A single worker owns Telethon, bot long polling, delivery, media jobs and heartbeat. The same filesystem lock protects interactive diagnostics. The legacy `telegram_poc` command uses separate `Publication` and `ChannelProgress` records and legacy prices. Admin shows worker diagnostics only to authorized staff.

## Cross-source observation

An evidence digest requires one identifiable offer, explicit seller, exact direct product URL, stable product wording and identified monetary conditions. A title and price alone are insufficient. Short links and incomplete evidence do not produce a suppression candidate. Distinct variants, sellers, URLs or terms stay independent.

At reservation, a single indexed lookup looks for a confirmed send to the same user and chat binding from a different source, within six hours of the publication and the earlier send. Previously hidden entries still count. Pending, failed, uncertain and suppressed deliveries cannot be anchors. This comparison window is separate from Telegram recovery. In 0.5.0 the worker records the previous delivery ID while allowing the normal send. The release notes describe the review and approval required before changing this mode. [Observation and activation](ops/RELEASE-0.5.0.md#observation-and-activation)

## SQLite and migrations

The application uses the rollback journal. Django uses immediate transactions and a five-second busy timeout. Network I/O happens outside transactions, and asynchronous worker tasks bridge ORM calls through a synchronous thread with bounded lock retries. The automated two-process test checks concurrent alert edits and delivery changes, cursor consistency and SQLite integrity under a bounded synthetic workload. Its process-start barrier can time out under contention. Review observed load before considering WAL or PostgreSQL.

The 0.5.0 migration adds nullable offer, source and diagnostic columns and an index. Preserve additive schemas during a compatible code rollback to retain the delivery ledger.

## Recovery storage boundary

The SQLite snapshot command uses SQLite's online backup API and validates integrity. Store database snapshots and other recovery materials privately. Verify database restoration in an isolated directory and reconcile disputed deliveries and checkpoints before restarting a worker.
