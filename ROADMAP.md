# Roadmap

1. **Foundation and offline proof of concept — complete.** Local Git, Django, SQLite, development Compose definition and Telegram management command. All 27 automated tests passed with synthetic input and mocked Telegram calls.
2. **Live proof of concept — complete.** The operator validated authentication, startup, baseline, filtering, live delivery, downtime recovery, restart without duplicates, and SQLite persistence. The final result was four sent and four ignored. See the [validation record](README.md#proof-of-concept-validation). Permission checks for additional sources remain pending.
3. **Private MVP — planned.** Add Django auth and administration, user-owned alerts and history, bot linking, a portfolio page and operational health. Measure contention between web and worker.
