# DealWatch

DealWatch turns posts from authorized Telegram deal channels into personal alerts. A person can watch for a product and its price conditions without reading every channel or receiving every offer. The web interface and [user guide](https://dealwatch.boniluan.com/guia/) are in Brazilian Portuguese.

[Public application](https://dealwatch.boniluan.com/) · [Installation](docs/INSTALL.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md)

## What it does

- Create alerts with required, alternative and excluded terms, a maximum price, and precise or flexible matching. Preview the result against pasted text before enabling an alert.
- Extract product and price evidence from the matching block. Keep installment totals, coupons and payment conditions tied to that offer.
- Send an alert to the linked private Telegram chat. Browse, filter or hide previously delivered notifications in the web app.
- Track prices per alert using visible, confirmed notifications and comparable purchase conditions. The history reflects observed posts over up to 90 days.
- Mute individual sources and request public channels. Staff verify and activate sources separately. Restricted channels require explicit account grants.
- Apply separate source controls for publication links, commercial links, photo storage, web display and bot delivery. Potential cross-source equivalents are recorded in observational mode.

## Architecture and security

Python 3.14 and Django 5.2 power the monolith. Django templates, CSS and vanilla JavaScript render the web interface. The production profile uses Gunicorn and WhiteNoise. Telethon reads authorized broadcasts, the Telegram Bot API delivers notifications, Pillow handles eligible photos, and SQLite stores application and worker state.

~~~mermaid
flowchart LR
    Browser["Browser"] --> Web["Django web"]
    Web --> DB[("SQLite")]
    Channels["Authorized Telegram channels"] -->|Telethon| Worker["Telegram worker"]
    Worker --> DB
    Worker -->|Telegram Bot API| Chat["Linked private chat"]
    Worker --> Media["Private photo storage"]
    Web -->|Read-only mount| Media
~~~

Django session authentication and CSRF protect account actions. Queries and media views enforce account ownership and source grants. The worker checks permissions and the chat binding again before sending, reserves deliveries before network I/O and records uncertainty without automatically resending. Web delivery records, Telegram credentials and private media stay outside public static assets. See the [architecture](ARCHITECTURE.md) for checkpoints, source verification and delivery recovery.

## Run locally

Use Python 3.14 with venv and pip. A local web instance runs with an empty SQLite database and a local account. Telegram is optional.

~~~bash
python3.14 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-build.txt
.venv/bin/python -m pip install --no-build-isolation --require-hashes -r requirements.txt

umask 077
mkdir -p .local/data
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
DEALWATCH_DEBUG=1 .venv/bin/python manage.py runserver 127.0.0.1:8000
~~~

Open [localhost port 8000](http://127.0.0.1:8000/) and sign in with the account you created. You can create and test an alert without Telegram. The [installation guide](docs/INSTALL.md) lists the environment variables, shows how to configure a separate bot and collection session, and documents the generic Docker deployment.

## Tests

~~~bash
.venv/bin/python manage.py test
.venv/bin/python manage.py makemigrations --check --dry-run
node --test ops/test-alert-editor.mjs
~~~

The Django suite exercises account and staff isolation, source grants, delivery and checkpoint recovery, simulated Telegram clients, matching and price regressions, and concurrent SQLite writes. Node tests cover alert-editor parsing and validation. Browser test drivers and synthetic data seeders are under [ops](ops/).

## Releases

This repository carries the public version of the project history. The annotated tags identify the corresponding source releases in this repository.

| Version | Product changes |
| --- | --- |
| [0.6.1](ops/RELEASE-0.6.1.md) | Price-history navigation, personal source preferences and public channel requests |
| [0.6.0](ops/RELEASE-0.6.0.md) | Private price history per alert |
| [0.5.0](ops/RELEASE-0.5.0.md) | Product identification, commercial-link grants and observational comparison |
| [0.4.0](ops/RELEASE-0.4.0.md) | Telegram onboarding, connection tests and administrative tools |
| [0.3.4](ops/RELEASE-0.3.4.md) | Public user guide |
| [0.3.3](ops/RELEASE-0.3.3.md), [0.3.2](ops/RELEASE-0.3.2.md) | Price parsing and notification presentation fixes |
| [0.3.1](ops/RELEASE-0.3.1.md), [0.3.0](ops/RELEASE-0.3.0.md) | Contextual matching, private media, history removal and media queue fix |
| [0.2.0](ops/RELEASE-0.2.0.md) | Discovery 2.0 interface and alert tester |

The [roadmap](ROADMAP.md) covers price-history evidence, source workflows and worker recovery. For a portfolio walkthrough, the public landing page, an alert preview with pasted synthetic text and an account-isolated history screen with seeded data make useful screenshots. The diagram above can accompany those screenshots without exposing deployment or user details.
