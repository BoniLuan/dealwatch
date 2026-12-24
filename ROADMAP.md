# Roadmap for the 0.7.0 cycle

DealWatch 0.6.1 is the current release line. Private price history per alert, personal source preferences and public channel requests are available. See the [release record](ops/RELEASE-0.6.1.md) and [product contract](SPEC.md) for the starting point.

The 0.7.0 feature scope is open. Agree on the milestone based on beta feedback and operational evidence before implementation.

## Beta observations

- Review whether direct links identify enough products for price history, whether condition labels are clear, and whether 20 visible points per series are sufficient. See the [0.6.0 release record](ops/RELEASE-0.6.0.md).
- Observe source request intake and verification during regular beta use.
- Keep cross-source equivalence in observational mode. Evaluate real observations against the [activation criteria](ops/RELEASE-0.5.0.md#observation-and-activation) and obtain explicit approval before enabling suppression.

## Operational follow-ups

- Review representative web and worker load, SQLite growth, and intermittent timeouts at the two-process test startup barrier. Exercise source revocation, link changes, uncertain sends and recovery beyond six hours in controlled tests.
- Confirm authorization separately for each new source and for links and media reuse. Prefer the owned lab for controlled live checks when automation cannot cover an indispensable behavior.
- Consider longer HSTS retention after observing renewal and HTTPS stability. Vigil integration is deferred.

## User-facing maintenance

- Update the [public guide source](templates/guide.html) when a release changes a user workflow. Keep **Novidades** concise and validate the published guide.

## Completed and deferred

- The MVP was completed on 2026-12-10. Discovery 2.0, private history and media, the public guide, Telegram onboarding, and offer quality are recorded in the [deployed release index](README.md#deployed-releases).
- The current Telegram bot avatar was configured and approved by the owner during the 0.4.0 cycle. Versioned design assets remain optional references for future design work.
- Broader media use, payment-method preferences, portfolio and publicity work remain deferred. Public Git hosting and any push require the owner's authorization.
