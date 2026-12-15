# Roadmap

The MVP was completed on 2026-12-10 with the production validation documented in

1. **Foundation and offline proof of concept — complete.** Local Git, Django, SQLite, development Compose definition and Telegram management command. All 27 automated tests passed with synthetic input and mocked Telegram calls.
2. **Live proof of concept — complete.** The operator validated authentication, startup, baseline, filtering, live delivery, downtime recovery, restart without duplicates, and SQLite persistence. The final result was four sent and four ignored. See the [validation record](README.md#proof-of-concept-validation). Permission checks for additional sources remain pending.
3. **MVP-A, web and alert management — complete.** Public introduction, Django-managed accounts, private alert CRUD and dashboard, and administrative source catalog. The operator approved Discovery and verified the recorded [browser flows](README.md#mvp-a-validation).
4. **MVP-B, worker integration — complete.** The operator validated the main flow with the authorized DealWatch Lab and received the four expected notifications. Automated tests cover independent checkpoints, user isolation and restart deduplication. See the [validation record](README.md#mvp-b-validation).
5. **MVP-C1, production preparation — complete.** The release image, isolated Compose validation, simulated worker and database restore are documented in
6. **MVP-C2, internal production deployment — complete.** The `dealwatch` Compose project initially ran web only. See
8. **Production worker activation — complete for DealWatch Lab.** Bot connectivity, Telethon authorization, heartbeat and source checkpoint are verified. The operator confirmed production account linking and receipt for publication #25. The database recorded one sent delivery.

## Discovery 2.0

- Published as 0.2.0 on 2026-12-11 after owner approval. Landing and brand assets, workspace navigation, responsive history, live filters, alert editor and confirmations, the alert rule tester, and Discovery Dark make up the Discovery 2.0 release.

## 0.3.0 functional evolution

- Released: select the lowest identifiable purchase total tied to the matched product. Compute installment totals in integer centavos. Display freight separately and avoid automatic deductions from cashback or coupons. Offer a per-alert opt-in to accept unknown or ambiguous prices with a cap, disabled initially. Payment-method preferences are deferred.

## 0.3.4 public user guide

- The public guide at `/guia/` explains onboarding, alert rules, price interpretation, the tester, Telegram messages, history, privacy and feedback in Brazilian Portuguese. Illustrations use fictional examples.

## 0.4.0 Telegram and administration

- Private bot commands for linking, status, communication tests and help. The portal can request a connection test for the current link. Instructions appear in the public guide.
- Discovery Admin adds clearer navigation, paginated operational records and user details. The password panel displays only password availability and opens the native reset form.

## 0.5.0 offer quality

- Identify bounded product headings and approved commercial links in the same offer blocks as price matching. Maintain recipient-specific cross-source observations and preserve existing sends.
- Review real observations against the [activation criteria](ops/RELEASE-0.5.0.md#observation-and-activation) before considering active suppression.

## Operational follow-ups

### Before expanding collection

- Assess and obtain permission for external channels before enabling them.
- Test two authorized sources running together and two accounts linked to distinct chats. Confirm independent cursors and verify isolation in both Telegram and the web history.
- Exercise unlinking and relinking, conflicting chat ownership, source revocation, and restarts with pending deliveries in a controlled validation environment.
- Verify operational reporting and handling of provider errors, uncertain sends and recovery beyond the six-hour window. Use simulated faults where intentionally triggering a provider limit would be inappropriate.

### Reliability and monitoring

- Set up a protected off-host copy of the database backups and verify restoration. Review representative web and worker load.
- Track intermittent timeouts at the SQLite concurrency test's process-start barrier.
- Increase HSTS gradually after observing stable HTTPS and certificate renewal.
- Integrate monitoring with Vigil.

## Future history enhancements

- Evaluate [authorized Telegram thumbnails](ops/HISTORY-MEDIA-PROPOSAL.md) for publications with eligible deliveries.

## Future polish and portfolio work

- Small interface refinements.
- Logo, Telegram bot avatar, institutional banner and Open Graph image.
- Publish the project on GitHub.
- Publish on LinkedIn.
