# DealWatch development

Read [README](README.md), [SPEC](SPEC.md), [ARCHITECTURE](ARCHITECTURE.md), and [ROADMAP](ROADMAP.md) for project context. Use English for code and technical documentation and Brazilian Portuguese for user-facing application text.

Run native Django tests with synthetic data and simulated Telegram clients. Keep user data, source configuration, runtime credentials, and recovery materials outside Git. Preserve account isolation, source grants, delivery state and checkpoints. Use short SQLite transactions and keep Telegram calls outside them. Keep price history independent of delivery decisions, and keep cross-source comparison in observational mode until explicitly approved.
