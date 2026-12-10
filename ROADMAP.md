# Roadmap

1. **Foundation and offline proof of concept — complete.** Local Git, Django, SQLite, development Compose definition and Telegram management command. All 27 automated tests passed with synthetic input and mocked Telegram calls.
2. **Live proof of concept — complete.** The operator validated authentication, startup, baseline, filtering, live delivery, downtime recovery, restart without duplicates, and SQLite persistence. The final result was four sent and four ignored. See the [validation record](README.md#proof-of-concept-validation). Permission checks for additional sources remain pending.
3. **MVP-A, web and alert management — complete.** Public introduction, Django-managed accounts, private alert CRUD and dashboard, and administrative source catalog. The operator approved Discovery and verified the recorded [browser flows](README.md#mvp-a-validation).
4. **MVP-B, worker integration — complete.** The operator validated the main flow with the authorized DealWatch Lab and received the four expected notifications. Automated tests cover independent checkpoints, user isolation and restart deduplication. See the [validation record](README.md#mvp-b-validation).
5. **MVP-C1, production preparation — complete.** The release image, isolated Compose validation, simulated worker and database restore are documented in
6. **MVP-C2, internal production deployment — complete.** The `dealwatch` Compose project runs web only. See
8. **Production worker activation — pending approval.** Complete the remaining controlled checks before enabling production Telegram collection and delivery.

## Pre-worker-activation validation

- Test two authorized sources running together and two accounts linked to distinct chats. Confirm independent cursors and verify isolation in both Telegram and the web history.
- Exercise unlinking and relinking, conflicting chat ownership, source revocation, and restarts with pending deliveries in a controlled validation environment.
- Verify operational reporting and handling of provider errors, uncertain sends and recovery beyond the six-hour window. Use simulated faults where intentionally triggering a provider limit would be inappropriate.
- Repeat the tested backup and restore procedure with the approved release image and a protected off-host backup, and review representative web and worker load.

## Future polish and portfolio work

- Small interface refinements.
- Telegram bot avatar.
- Institutional banner and Open Graph image.
- LinkedIn materials.
- GitHub profile README update.
