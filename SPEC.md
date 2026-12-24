# DealWatch specification

DealWatch is a personalized deal monitor in beta. See the [current baseline and release index](README.md#deployed-releases).

## Product contract

- The landing page and Brazilian Portuguese guide are public. An administrator creates accounts and manages sources. The authenticated user has their own preferences, alerts, private Telegram chat link and delivery history.
- Users create, edit, pause, reactivate and delete their own alerts. An alert has required, alternative and excluded terms and an optional inclusive maximum in BRL. It needs at least one meaningful required or alternative term. New alerts default to flexible matching. Legacy alerts retain precise mode until the user changes the mode. Templates retain the source alert's matching mode.
- Flexible matching uses controlled positive variants. Negatives use precise comparison. The shared offer parser associates price and product data with the matched block and chooses the lowest identifiable total. Installments use integer centavos. Freight, coupons and cashback are separate conditions. By default an unknown or ambiguous price does not satisfy a cap. Users can opt in, in which case the limit is marked unverified.
- The alert editor's tester evaluates unsaved rules and a bounded sample in memory. The tester explains matches, variants, price and identifiable product metadata. It uses JavaScript. Native create and edit forms remain available without it.
- The worker reads new publications only from active authorized Telegram sources. It verifies the chat binding and active alerts before sending. One private Telegram chat can be linked to one account. The bot supports `/start`, `/status`, `/teste` and `/ajuda`. The portal's connection test has a cooldown and records its outcome separately from offer history.
- Notifications identify matched alerts and show available product headings and prices. Publication links, commercial links and photo permissions are separate source grants. Product and price evidence comes from the post text or caption. Links may keep affiliate parameters and are not resolved or rewritten. The app relays disclosed prices and availability as unverified.
- Delivery history is private, filterable and paginated. Users can hide their own terminal records individually, as a selection, by filter or in bulk. Hiding keeps the delivery ledger and does not resend or delete a Telegram message.
- Collection and delivery recovery are bounded to six hours. History, publication metadata and associated media are retained for up to 90 days. Uncertain sends have no automatic retry. The separate six-hour cross-source comparison records potential equivalents per recipient in observational mode, allowing the normal send.
- Each alert has a private price history based on its visible, confirmed notifications from currently authorized, active and unprotected sources. Comparable series keep product identity and purchase conditions separate. Each shows the 90-day observed minimum, latest price and count with up to 20 dated points. Repeated equal observations for the same series within six hours of the first occurrence count once. Alert edits and pauses keep history, while deletion removes access through that alert.
- **Minhas fontes** lists active authorized public sources and sources explicitly granted to the account. New eligible sources start enabled. Each account can mute its own sources, canceling pending notifications and preserving history. A notification already submitted to Telegram can finish.
- Authenticated users can request public Telegram channels and view their own pending, approved or rejected status. Administrative approval prepares the source for explicit activation after collection-session verification. Global permissions and content grants are managed separately.

## Scope boundaries

The app uses source wording as evidence. It can omit a title, omit a link, or report an ambiguous price when the evidence is incomplete. It does not use OCR, AI, external product catalogs, link resolution or scraping. Price history requires a reliably identified product and comparable total. Observed prices do not establish availability or market minima. See the [price history rules](ARCHITECTURE.md#price-history).

See [architecture](ARCHITECTURE.md) for the security boundaries and worker behavior, md) for earlier validation evidence.

Source and media permissions govern use of restored content. Separate retention applies to encrypted backup copies. See
