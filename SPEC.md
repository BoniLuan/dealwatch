# DealWatch specification

Version: 0.5.0. DealWatch is a personalized deal monitoring and notification platform in beta with an initial group of users.

## Approved product scope

- A public introduction and illustrated user guide, and a private area with login and logout. An administrator creates users and manages sources. Each user owns their alerts, preferences, Telegram link and history.
- The Telegram bot confirms private linking and answers status, test and help commands. A linked user can request one connection check at a time from the portal, with results kept apart from offer history.
- Alerts support creation, editing, deletion, pausing, all required terms, any alternative term, forbidden terms and an optional maximum price. Product types, model names and target prices come from configuration.
- Collect new publications using Telethon and send alerts through Telegram Bot API. Maintain basic match and delivery history, prevent duplicate delivery and report worker health.
- Limit recovery to the latest six hours. Retain notification history for 90 days. Record ambiguous delivery outcomes without an automatic retry.
- Include the source and original link when available and permitted. Explain that the price and availability come from the source and DealWatch has not verified them.
- Display a confidently identified product heading and separately authorized commercial link without resolving destinations. Record conservative cross-source equivalences per recipient. The initial production mode is observational.
- Use Brazilian Portuguese for the initial interface. Support English in a later milestone. The application uses free Telegram APIs.

## Validated proof of concept

One authorized public broadcast channel, one filter and one private test bot destination configured locally. The worker accepts text and media captions, normalizes case and accents, and matches whole words or phrases. The optional BRL price cap is inclusive. Missing or ambiguous totals fail the cap. Recovery, delivery states and limits are described in ARCHITECTURE.md.

The operator validated the live collection and delivery flow on the authorized test channel. See the [validation record](README.md#proof-of-concept-validation).

## Completed MVP-A

The root page introduces the project. Accounts are created by an administrator through Django Admin. Authenticated users can list, create, edit, pause, reactivate and delete their own alerts. The dashboard counts active and paused alerts from the database. An alert must contain at least one meaningful required or alternative term; the optional maximum is stored as exact BRL centavos.

Administrators can register authorized Telegram sources by name, channel identifier and active status. The MVP-B integration adds authenticated Telegram linking, user-owned delivery history, and delivery from persisted active web alerts. The Discovery templates use a warm palette, locally served SVG assets, and responsive page layouts. Landing-page prices are illustrative. See the [operator validation record](README.md#mvp-a-validation).

## Completed MVP-B

The worker visits explicitly authorized active sources and reads each source on its own checkpoint. Users can link one private bot chat to one account through a single-use code. Each publication can match several alerts and generate one logical delivery per recipient. The linked recipient and the current state of matched alerts are checked before a pending delivery is sent. The dashboard links to private, paginated notification history, and Admin shows worker health and collection status. Published-at time determines the six-hour recovery window and 90-day retention. Timestamps are stored in UTC and presented in America/Sao_Paulo. The operator validated the main live flow as recorded in the [README](README.md#mvp-b-validation).

The release uses a shared non-root Docker image for web and worker, a read-only root filesystem, private credentials, explicit migrations and consistent SQLite snapshots. The validation environment runs independently with synthetic data. MVP-C2 publishes the web at dealwatch.boniluan.com with HTTPS, restricted proxy trust and daily SQLite backups. The original MVP production validation used the authorized DealWatch Lab channel. The operator verified production account linking and received the expected notification for DealWatch Lab #25. The MVP is complete for this authorized source. Additional sources require permission and controlled validation before activation.

## Discovery 2.0

The public page demonstrates the existing alert workflow with illustrative values. The authenticated entry point opens the notification history. Search and filters preserve their URL, while alert and Telegram actions retain full-page Django forms for browsers without JavaScript. Discovery Dark groups administrative operations and shows live counters only where the staff account may view the corresponding models.

From the alert editor, a signed-in user can evaluate unsaved terms and the optional maximum price against a sample publication. The result explains the actual matcher conditions and price extraction. The test never creates an alert, publication or delivery and never sends the input to Telegram. It requires JavaScript, authentication, CSRF and ownership when the editor refers to an existing alert.

## 0.3.0 functional release

History removal hides the owner's terminal deliveries from the list, search and filter options. A single row, current-page selection, all filtered results and all retained history are supported. Pending and sending deliveries stay visible and continue through the worker. The seven-day sent count, shared publications, delivery state, matched-alert records and 90-day expiry are preserved.

New alerts use flexible matching; existing alerts retain precise matching and templates retain their source mode. Flexible mode expands approved spellings, separators and known quantities for required and alternative terms. Negatives retain precise comparison. The tester runs the same rule predicates and explains recognized variants before saving.

The integrated worker evaluates monetary candidates in their product block and compares the lowest identifiable purchase total against the cap. Freight, coupons and cashback are separate conditions. Alerts may opt in to unknown or ambiguous prices with a cap. The option defaults off and those matches are labeled as unverified. The tester applies the same strategy. Telegram text uses escaped HTML and inline buttons, subject to the existing publication-link authorization.

The private photo pilot allows one explicitly attached, unprotected photograph on an eligible matched publication. Storage consent and independent display and redistribution consents default off. An eligible image can appear in the recipient's authenticated history and in the existing Telegram delivery. A later image can enrich history while the original delivery remains unchanged. Text, placeholders and existing retention remain available when photos are absent or disabled. Production media is enabled only for DealWatch Lab. The five 0.3.0 samples validated matching and text delivery. The [0.3.1 release](ops/RELEASE-0.3.1.md) fixes media consumption and tracks the outstanding live photo send.

## Candidate sources

## Example alert configuration

Split inverter air conditioner, 12,000 BTU, cooling only, 220 V.

| Model | Example target |
| --- | --- |
| Midea AI Ecomaster 38EZVCA12M5 | R$ 1.900 Pix or R$ 2.000 interest-free |
| Gree G-Side Auto | R$ 1.850 Pix or R$ 1.950 with favorable payment terms |
| LG Dual Inverter Voice +AI | R$ 2.000 interest-free |
| Samsung WindFree AI AR12DYFAAWKNAZ | R$ 1.800 |
| Samsung WindFree AI Pro | R$ 2.000 |
| Elgin Eco III Wi-Fi | R$ 1.750 |
| Electrolux MaxComfort NI12F/NE12F | R$ 1.600 |
| Hisense Hi-Efficiency | R$ 1.950 |

Payment-specific limits are examples for future configuration. The proof of concept supports a single maximum and basic recognition of totals and installment amounts.
