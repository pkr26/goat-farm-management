# Documentation

[Project overview and quick start](../README.md)

These guides describe the current application and supported deployment. Settings,
lockfiles and workflow configuration remain the source of truth for exact defaults and
dependency versions. Historical plans and review evidence are indexed in [the
archive](archive/README.md).

## Developing the application

| Guide | Purpose |
| --- | --- |
| [Development](development.md) | Local setup, isolated testing, generated code and CI checks |
| [Architecture](architecture.md) | Repository structure and module responsibilities |
| [Domain model](domain.md) | Production stages, business rules and husbandry defaults |
| [Clinical sign-off](clinical-signoff.md) | The clinical and ration decisions: what the code does today, the answer decided on 18 December 2026 and the clusters that build it |
| [Clinical decisions (December 2026)](clinical-decisions-2026-12.md) | The owner's research-backed clinical and husbandry decisions for this farm, with their sources, the farm health calendar, the quarantine, kid and pregnancy programmes, the owner's setup and recurring actions and the build plan |
| [Telugu review packet](i18n/telugu-review-packet.md) | Every Telugu string a worker acts on, with its English source and the suspects flagged, for the native-speaker review (generated from the catalogs) |
| [Authentication and tenancy](authentication.md) | Session lifecycle, permissions and idempotent requests |
| [Field workflows](field-workflows.md) | Tablet setup, offline action handling, notifications and the [go-live checklist](field-workflows.md#going-live-with-health-records) for health records |
| [Photo screening](screening.md) | Image processing, provider calls and veterinary review |

## Operating a deployment

| Runbook | Purpose |
| --- | --- |
| [Configuration](configuration.md) | Environment variables and production safeguards |
| [Deployment](deployment.md) | Single-host topology, secrets, proxies and rollout |
| [Database migrations](migrations.md) | Upgrade and downgrade boundaries, locking and preflights |
| [Backup and recovery](backup-recovery.md) | Signed recovery sets, verification and restore drills |
| [Security operations](security-operations.md) | Operator recovery and secret rotation |
| [Data retention](data-retention.md) | Verified object erasure, retry recovery and identity retention |
| [Operations baseline](../ops/README.md) | systemd timers, Prometheus inputs and alert acceptance |
| [Live screening contract](../ops/SCREENING_LIVE_CONTRACT.md) | Sandbox verification of external providers and object storage |

[Contributing](../CONTRIBUTING.md) · [Security reporting](../SECURITY.md) ·
[License](../LICENSE)
