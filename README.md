# DealWatch

DealWatch monitors authorized Telegram channels and sends personalized deal alerts. **0.6.1 is the current release line.** Production is at [dealwatch.boniluan.com](https://dealwatch.boniluan.com/). The [public guide](https://dealwatch.boniluan.com/guia/) explains how to use the application in Brazilian Portuguese. The deployed application revision, image and rollback are in the [0.6.1 release record](ops/RELEASE-0.6.1.md). The production runbook records the subsequent

Start with [AGENTS.md](AGENTS.md) for working agreements, [SPEC.md](SPEC.md) for the product contract, [ARCHITECTURE.md](ARCHITECTURE.md) for system behavior, and [ROADMAP.md](ROADMAP.md) for the 0.7.0 handoff.

## Repository map

| Path | Responsibility |
| --- | --- |
| `config/` | Django settings and routes, Discovery Admin, WSGI and health checks |
| `alerts/` | User-owned alerts, rule forms, alert tester and matching mode |
| `monitoring/` | Telegram collection, linking and delivery, price and product interpretation, private history and images, and deduplication |
| `templates/`, app templates, `static/` | Django templates, public guide, Discovery styles, vanilla JavaScript and local assets |
| `design/` | Versioned Discovery design assets |
| `ops/` | Production runbook, release records, maintenance and synthetic validation tools |
| `Dockerfile`, `compose*.yaml` | Pinned image, isolated development and validation, production and its edge and media overlays |

## Automated tests

Run from the repository root. Each validation uses a disposable SQLite path and simulated Telegram clients.

The Django suite covers user and staff isolation, worker recovery, parser regressions and SQLite concurrency. Use targeted Django tests during development and the full suite for relevant release changes. For browser checks use a synthetic database and loopback. The owner evaluates changes during normal beta use.

## Deployed releases

| Version | Deployed change and evidence |
| --- | --- |
| 0.6.1 | [Price history navigation, personal sources and channel requests](ops/RELEASE-0.6.1.md) |
| 0.6.0 | [Private price history per alert](ops/RELEASE-0.6.0.md) |
| 0.5.0 | [Product headings, commercial-link authorization and observational deduplication](ops/RELEASE-0.5.0.md) |
| 0.4.0 | [Telegram onboarding, portal connection tests and administrative console](ops/RELEASE-0.4.0.md) |
| 0.3.4 | [Public guide and beta release workflow](ops/RELEASE-0.3.4.md) |
| 0.3.3 | [Installment totals, coupon combinations and offer boundaries](ops/RELEASE-0.3.3.md) |
| 0.3.2 | [Monetary text fixes, Telegram formatting and thumbnails](ops/RELEASE-0.3.2.md) |
| 0.3.1 | [Media queue hotfix and worker resumption](ops/RELEASE-0.3.1.md) |
| 0.3.0 | [Contextual prices, flexible matching, private media and history removal](ops/RELEASE-0.3.0.md) |
| 0.2.0 | [Discovery 2.0 rollout](ops/RELEASE-0.2.0.md) |

 Release records describe their rollout dates. Use

Use the development settings and a disposable SQLite directory for native Django tests.
