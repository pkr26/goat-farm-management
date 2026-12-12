# Operations reference

The [Deployment guide](../docs/deployment.md) defines the supported topology. This
directory supplies an executable baseline for the supported single-host production
topology. It does not install or publish anything by itself.

The host needs systemd, a PostgreSQL client compatible with the server (`pg_dump`,
`pg_restore`, and `psql`), GnuPG, standard GNU userland tools, and the AWS CLI when
off-site S3 publication is enabled. The deployed backend virtual environment supplies
the Python dependencies used by the inventory capture and backup helpers. Pin these host
packages through the operating system's normal patch-management policy.

## Backup and freshness timers

Install the four unit files from [ops/systemd/](systemd/) under `/etc/systemd/system/`,
create a locked-down `goatfarm-backup` account, and make only `/var/backups/goatfarm`,
its systemd-managed state directory, and the node-exporter textfile directory writable
by it. Deploy the backend virtual environment under `/opt/goatfarm/backend/.venv` so the
scripts use the frozen Python dependencies. Import the encryption and signing keys into
`/var/lib/goatfarm-backup/gnupg` (owned by the backup account, mode `0700`); the unit
sets that writable path as `GNUPGHOME` because GnuPG needs to create lock and trust
state while its home directories are deliberately hidden. Keep only non-secret public
configuration in the unit itself. `/etc/goatfarm/backup.env` must contain the production
database/TLS/GPG/S3 settings in the [Backup and recovery
runbook](../docs/backup-recovery.md). Its `GOATFARM_DATABASE_URL` is the read-only backup
login's URL (`goatfarm_backup`, from [`ops/db/provision_roles.sql`](db/provision_roles.sql)),
never the API's or the migration login's; every migration grants that login `SELECT` on
the tables it creates.

### The recovery inventory, rebuilt before every backup

A production backup binds a whole-system recovery inventory to the archive: identities
and escrow receipts for the six key rings, and the screening-photo recovery point. It may
be at most 26 hours old, so the backup unit rebuilds it before every dump. Its
`ExecStartPre=` runs `recovery_inventory.py capture-auto`, which writes
`/var/lib/goatfarm-backup/recovery-unbound.json` from the stable inputs in
`/etc/goatfarm/recovery-inventory.toml`, and the unit points
`GOATFARM_RECOVERY_INVENTORY_FILE` at that file. Set it up once:

1. Copy [recovery-inventory.example.toml](recovery-inventory.example.toml) to
   `/etc/goatfarm/recovery-inventory.toml` (owner root, group `goatfarm-backup`, mode
   `0640`) and replace every placeholder: one `[key_material.<name>]` table per key ring
   with its version identity and escrow receipt, and the `[screening_objects]` table.
2. With photo screening in use, name the versioned bucket and its `raw/` and `screening/`
   prefixes. Capture checks that versioning is `Enabled` and lists the current version of
   every object into a manifest in `/var/lib/goatfarm-backup/screening-manifests/`; the
   listing time is the object recovery point. Give it a read-only credential in
   `backup.env` (`GOATFARM_S3_ACCESS_KEY_ID` and `GOATFARM_S3_SECRET_ACCESS_KEY`, plus
   `GOATFARM_S3_ENDPOINT_URL`/`GOATFARM_S3_REGION` when needed) allowed only
   `s3:GetBucketVersioning` and `s3:ListBucketVersions` on that bucket.
3. A farm without photo screening (`GOATFARM_SCREENING_ENABLED=false`, the production
   default) sets `configured = false` instead. The inventory then says so explicitly,
   and every backup checks that the database holds no screening photos before binding it.
4. Leave `GOATFARM_RECOVERY_INVENTORY_FILE` out of `backup.env`: a value there overrides
   the unit's and points the backup at a file nothing refreshes.

The capture can never stop the backup. The leading `-` on `ExecStartPre=` ignores its
failure, and `timeout` ends it after 20 minutes. It removes the previous inventory before
it starts, so a failed capture leaves none and that night's backup is database-only
(below) instead of binding an inventory nobody checked.

Enable both timers after a manual successful run:

```sh
sudo systemctl daemon-reload
sudo systemctl start goatfarm-backup.service   # must succeed, not fail with status 4
systemctl status goatfarm-backup.service
sudo systemctl start goatfarm-backup-freshness.service
sudo systemctl enable --now goatfarm-backup.timer goatfarm-backup-freshness.timer
systemctl list-timers 'goatfarm-backup*'
```

### Status 4: a database-only backup

A missing, stale or invalid inventory never skips the dump. When the inventory is
unusable, when it says screening is not configured but the database holds screening
photos, or when binding it fails, `backup.sh` still dumps, encrypts and signs the
database, publishes `goatfarm-<timestamp>-<suffix>-dbonly.dump.gpg` and its `.sha256`
(no `.recovery.json`) locally and to S3, and exits 4 with a `DATABASE-ONLY BACKUP` line
naming the reason. The unit fails, so `GoatFarmBackupUnitFailed` fires while a fresh
database copy exists. The freshness check never counts a database-only set (it exports
`goatfarm_backup_database_only_sets` instead), so `GoatFarmBackupMissingOrStale` follows
once the newest complete set is older than 26 hours. Pruning keeps the newest complete
set however many database-only sets follow it.

When it fires: read the reason with `journalctl -u goatfarm-backup.service --since
today` (a failed capture logs its own error just before), fix it (the config file, the
screening credential or bucket versioning, or configure the bucket when screening photos
exist), then run `sudo systemctl start goatfarm-backup.service` until it succeeds. A
production restore of a database-only archive needs `GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=true`
([Database-only backups](../docs/backup-recovery.md#database-only-backups)).

Restore refuses a production archive without its bound `.recovery.json` sidecar. The
hourly freshness service hashes the newest candidate, verifies its exact checksum and
bound inventory, and continues past a broken newest set only to identify the latest
usable recovery point; it emits freshness, rejected-set and database-only-set metrics.
The alert rules calculate age from the verified recovery timestamp and also require the
node-exporter textfile to have been refreshed within two hours, so a stopped freshness
timer cannot leave a stale green metric behind. They also alert when either backup timer
is inactive or either oneshot service fails.

## Monitoring and alert delivery

[Prometheus scrape configuration](prometheus/prometheus.scrape.example.yml) and [alert
rules](prometheus/goatfarm.rules.yml) are runnable Prometheus inputs. Replace the
example targets, enable node_exporter's systemd and textfile collectors, provide
cAdvisor and blackbox exporter, and route `critical`/`warning` labels to an
independently hosted Alertmanager receiver. Keep metrics bearer material in the
referenced file, never in the Prometheus YAML.

Acceptance testing is operational, not a configuration review: stop the API, make
`/readyz` fail, stop the screening worker, mask each backup timer/service, age the
freshness textfile beyond two hours, age a copy of the newest backup beyond 26 hours, and
make one backup run database-only (for example, rename the capture config for that run).
Record the alert receiver timestamp for each signal, then restore the services.
Perform the whole database + object + key-material recovery drill quarterly and verify
representative screening objects by the exact manifest/version recovery point recorded
in the sidecar.

Ship Docker JSON logs off-host before the local three-file rotation window. The log
collector must preserve timestamp, service/container, request ID, and the append-only
security-event signal; the repository intentionally does not embed an
environment-specific log vendor or receiver credential.

### Authenticated recovery metadata and worker scrapes

The freshness service reads `/etc/goatfarm/backup-freshness.env` (root owned, mode 0600). Set `GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT` to the full independently verified signer fingerprint and `GNUPGHOME=/etc/goatfarm/backup-public-keyring`. Import only the signing public key into that keyring; make it readable by `goatfarm-backup`. No private key is required for freshness checks. Schema-v2 recovery manifests include a detached signature over all metadata and explicit database/object recovery times. Follow `docs/backup-recovery.md` when transitioning historical unsigned inventories.

Screening counters are served from the worker process at `screening-worker:9101/metrics`, exclusively over the private Compose network. Provision the same purpose-specific metrics token in the worker's own secret directory when using `GOATFARM_METRICS_BEARER_TOKEN_FILE` (the file path is relative to that service's isolated mount), and give Prometheus the matching token. Do not mount the API secret directory into the worker. The supplied scrape example includes both API and worker jobs. Without a token, or with metrics disabled, the worker opens no metrics listener. Counters reset on worker restart; use Prometheus counter/rate semantics rather than treating them as a billing ledger.
