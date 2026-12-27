# Data retention

[Documentation index](README.md) · [Project overview](../README.md)

Production requires `GOATFARM_RETENTION_SWEEP_ENABLED=true`. Each pass is
farm-keyset-paged and transaction-bounded. Defaults retain screening image chains for
180 days, empty screening-batch anchors for 365 days, daily provider budgets/call
receipts for 90 days, completed notification outbox/log evidence for 400 days,
terminal tasks for 400 days, and herd vaccination/deworming rounds with their round
evidence for 1,200 days. Adjust these only against the deployment's retry, audit,
clinical, and privacy obligations; the two task horizons also have husbandry floors
(see [Terminal duties and the husbandry cadence](#terminal-duties-and-the-husbandry-cadence)).
The append-only security-event ledger and long-term weight/feeding facts are
deliberately outside this purge policy. Stored replay results of protected saves are
kept for seven days by their own purge (see [Idempotency replay
records](#idempotency-replay-records)).

## Terminal duties and the husbandry cadence

The cadence sweep (`backend/app/services/cadence.py`) has no separate ledger. It
decides whether a round already happened only from task rows, in any status:

| Series | What it reads | Longest lookback |
| --- | --- | --- |
| Calendar rounds: FMD (1 Mar, 1 Sep), ET (1 May), PPR and Goat Pox (15 Dec), worm checks (pre-kidding Feb; Jun, Aug, Oct), external-parasite check (Feb, Oct) | The herd-level row for the series' latest occurrence (a worm check and the external-parasite check: this month's only, never late) | One calendar year: 366 days across 29 February |
| A farm's first PPR and Goat Pox rounds | The farm's 15 December round of that programme (any status), the session's first round (any status), the goats its earlier first rounds hold (her latest first-round listing, on a round nobody skipped) and the "Not eligible" and "No dose owed" decisions about them on any vaccine list, with the lists that took them in since | Until the farm's first 15 December round |
| Kid-pen worm count | This month's count, and the latest worm check of any kind, due by the sweep's day, that listed a goat now in a kid pen | 75 days before the 15th |
| Buck rotation | Any rotation duty per buck | 365 days |
| Hoof trimming, disinfection, weighing | Any duty of the category | 182 days |
| FAMACHA | The latest FAMACHA duty, and the latest worm check not skipped (a worm check is that fortnight's scoring) | 28 days |

Terminal duties (DONE, SKIPPED, VERIFIED) are purged
`GOATFARM_RETENTION_TERMINAL_TASK_DAYS` after the transition that made them terminal.
If that is shorter than a series' lookback, the next sweep finds no history and issues
the round again. Workers following the board then vaccinate or deworm the herd twice,
and the duplicates inflate overdue alerts. The old 365-day default had a gap even
without any change: a span containing 29 February deleted a round completed on the 1st
of its month one day before its anniversary. For example, the September 2027 FMD round
completed at 10:00 IST on 1 September 2027 would have been deleted under the old 365-day
default by the sweep on 31 August 2028, and the cadence sweep that day would have
re-issued it, about 11 months overdue.

Two settings now protect this history. Both are validated at boot:

- **`GOATFARM_RETENTION_TERMINAL_TASK_DAYS`**: default 400, minimum 400. This covers
  the longest lookback (366 days) plus the leap day and the IST/UTC offset, with margin.
  A deployment that sets a lower value now **refuses to boot**. Release note: raise it
  to at least 400 before upgrading.
- **`GOATFARM_RETENTION_CADENCE_ROUND_DAYS`**: default 1,200, minimum 400, and never
  less than the terminal setting: a deployment that sets
  `GOATFARM_RETENTION_TERMINAL_TASK_DAYS` above 1,200 must raise this one to at least
  the same value, or it **refuses to boot**. Herd-level rows (no animal, no purchase
  batch) whose `title_key` is a herd round series are kept until this horizon. The
  series are `fmd_vaccination_round`, `et_hs_premonsoon_round`, `goat_pox_round`,
  `deworming_round` (the worm checks of 1 June, 1 August and 1 October),
  `prekidding_worm_check` (the 1 February pre-kidding check), `kid_pen_worm_count` (the
  kid-pen count), `ppr_vaccination_round` (the 15 December PPR round),
  `ppr_first_round` and `goat_pox_first_round` (a farm's first PPR and Goat Pox rounds,
  herd-vaccines-01-cadence: the record of which goats they listed and of the decisions
  recorded on them, so no later first round asks again a goat they hold), `ccpp_round`
  (the January CCPP round, which
  the cadence no longer issues since cadence-jan27: its rows are kept as history,
  `RETIRED_HERD_ROUND_KEYS` in `cadence.py`), the young-stock course's
  `young_stock_first_dose_round`, `young_stock_booster_round` (the booster and repeat
  round) and `young_stock_second_dose_round` (the kids' second PPR and Goat Pox dose,
  dated-repeats-and-young-stock-guards), and the
  `quarantine_release_catch_up_round` a purchase batch's release issues for the CCPP or
  HS the herd had while the batch was in quarantine, and the
  `health_record_void_catch_up_round` a voided health record issues for the vaccines its
  animals then owe (hfu-09), and the `owed_vaccine_dose_session` rounds the 1st and the
  15th issue for doses an earlier list left out (herd-round-deferrals-and-spacing)
  (`CADENCE_HERD_ROUND_KEYS` in `cadence.py`). A voided health
  record itself is never deleted: it stays in the log with its reason. A pen's tick check
  (`tick_checks`, its counted goats in `tick_check_goats` and every voided recheck in
  `tick_check_audit`, medicine-fu-01) is kept with the health records it counts: no sweep
  deletes it. Its recheck duty follows the ordinary terminal horizon; when a terminal
  recheck duty is purged, the check stays and its `task_id` becomes null. Health-round targets, coverage and attributed exclusions (with their
  kind: OTHER, NOT_ELIGIBLE, NO_DOSE_OWED or LEFT_THE_HERD) are deleted with their task by a
  foreign-key cascade, and so are a list's vaccine deferral rows (`vaccine_deferrals`) and
  the "Not fit today" marks recorded on it (`vaccine_fitness_marks`); a mark recorded with
  no duty (a one-goat form) stays with the animal. Both tables are append-only: a mark is
  voided, never deleted. Keeping the round therefore also keeps the
  record of which animals were dosed or excluded, and why, for more than three years.
  That is long enough for a 3-yearly PPR programme if the farm's veterinarian adopts
  one.

These rounds add 9 duties per farm per year: 9 calendar rounds. A farm's first PPR and
Goat Pox rounds come only before its first 15 December rounds. The
kid-pen count adds one only in a month whose kids' round gives a kid in a kid pen its
4-month vaccines while the kid pens have gone uncounted for 75 days. The external-parasite
check (twice a year) and the FAMACHA duties (about 20 a year) are plain duties on the
ordinary terminal horizon. The
young-stock course adds up to 5 a month (two first-vaccination rounds and three booster
rounds, only in months when some animal is due), so a farm that kids all year keeps
roughly 30 to 60 more round rows a year. A released purchase batch adds at most one
catch-up round, and only when a round the farm declared itself for HS or CCPP closed while
it was in quarantine. Each round adds one target row per animal it
covered, plus coverage and exclusion rows. They hold animal ids, vaccine or dewormer
components, linked health events, free-text exclusion reasons and the user id of
whoever recorded an exclusion. That attribution is
retained for farm integrity, as described under
[Account identity and retained attribution](#account-identity-and-retained-attribution).
Per-animal and per-batch duties, such as pre-kidding vaccines and quarantine steps,
keep the ordinary terminal horizon. So do legacy herd rows created before title keys
existed.

Before lowering either value, check it still covers the longest cadence cycle in use.
Never set the cadence horizon below the length of the longest programme interval the
farm's veterinarian has approved.

### Herd round identity and the pre-deploy diagnostic

A herd round is identified by its series, not by its title: the same category, a
herd-level row, the same `title_key`, and `title_args` naming the occurrence's year
and month, due inside that month. Any status counts, so a skipped round is not issued
again. Legacy herd-level rows without a `title_key` keep the old rule (same category,
due in the month, title contains the year).

The old rule matched any duty of the same category due that month whose title
contained the year. A doe's tag in a pre-kidding duty (`NZB-2026-014`), a quarantine
batch prefix (`[Batch #2026]`) or the herd's own PPR round could therefore silently
suppress a whole-herd FMD, ET+HS, Goat Pox, CCPP or deworming round. Rounds suppressed
this way that are still the latest occurrence of their series will be created by the
first sweep after this release: due today if their month is the current month,
otherwise overdue.

Before deploying, list them with the read-only diagnostic and tell the owner which
rounds will appear. Run it against a replica or restored copy where possible:

```sh
PGOPTIONS='-c default_transaction_read_only=on' \
  psql "<libpq connection URL>" -X -v ON_ERROR_STOP=1 \
  -f backend/scripts/diagnose_suppressed_herd_rounds.sql
```

For each listed round, the owner should record the doses already given off the app, or
exclude those animals with a reason, rather than dose them twice. Rounds that a short
retention setting already re-created look the same as genuine late rounds, so they are
not listed. Review overdue herd rounds by hand after the upgrade and skip any phantom
copy with a reason.

## Screening deletion protocol

Screening removal is a durable three-phase saga. First, PostgreSQL commits a per-image
tombstone containing the exact raw, normalized, and crop key manifest and updates the
image's same-row `retention_tombstoned_at` fence in the same transaction. Worker claims,
reviews, exports, owner totals, and presigning all exclude that fence, including a
request that began waiting on the image lock before the tombstone committed. Second,
retention idempotently removes every version/delete marker for each unshared key and
verifies both the current key and version listing are absent. Legacy derivative keys
still referenced anywhere in the bucket (including another farm's legacy row) are
recorded as preserved. New normalized and crop derivatives use
image/crop-identity-scoped `v2` keys, so a new chain cannot start referencing a legacy
key while it is being purged. Only after that outcome is durably acknowledged does a
separate transaction remove the relational chain and its tombstone. An object error
leaves a `PENDING` intent with attempt metadata; a crash after object success retries
the safe idempotent purge; a SQL/commit failure during finalization leaves an
`OBJECTS_DELETED` intent that finalizes later without calling S3 again. Do not manually
delete rows from `screening_retention_deletions`: its restrictive FK is the recovery
boundary. Operators should alert on repeated `OBJECT_STORE_DELETE_FAILED`,
`CONFIGURED_BUCKET_MISMATCH`, or `INVALID_MANIFEST` error codes and fix the cause; the
next enabled retention pass resumes them automatically. Failed intents use a durable
five-minute base, capped 24-hour exponential `next_attempt_at` backoff, never pin newer
ready intents solely by id, and per-farm unfinished manifests are capped at
`retention_delete_batch_size * retention_max_batches_per_farm`. Each dispatch purges at
most one object key and one 1,000-entry version page, commits that per-key cursor, and
keeps successful partial-page work immediately eligible inside the finite sweep budget
rather than misreporting it as a provider failure or delaying it until the next daily
pass.

## Object-store permissions

The API process uses the verified permanent-delete primitive for retention and
post-presign-expiry raw cleanup; the screening worker uses it for immediate raw cleanup
after a derivative is durable. While screening is enabled, the post-presign-expiry
cleanup waits for any upload the worker has not yet stored and sanitized (screening-01),
so a raw photo can outlive its form's expiry for as long as the worker is behind or
down; this evidence retention sweep is the ceiling. A bucket lifecycle rule on the raw
prefix must outlast the longest worker outage you expect, or it deletes photos before
they are screened (see [Photo screening](screening.md#registration-and-processing)). If
those processes have separate roles, both roles need these permissions:

- On the bucket ARN: `s3:GetBucketVersioning`; plus `s3:ListBucketVersions` and
  `s3:ListBucket` constrained with `s3:prefix` to both the configured raw namespace
  (`${GOATFARM_SCREENING_S3_PREFIX}/*`, default `raw/*`) and the fixed derivative
  namespace (`screening/*`). Include every historical raw prefix still referenced by
  database rows after a prefix change. `ListBucket` is required so HEAD of an absent key
  returns a verifiable not-found response instead of 403.
- On object ARNs for both namespaces (and any retained historical raw namespace), for
  example `arn:aws:s3:::BUCKET/raw/*` and `arn:aws:s3:::BUCKET/screening/*`:
  `s3:DeleteObject`, `s3:DeleteObjectVersion`, and `s3:GetObject` (the authorization
  used by HEAD).

Do not grant only current-object delete: that leaves recoverable historical versions and
prevents the database saga from truthfully acknowledging erasure.

## Monitoring and recovery

The retry queue is observable without exposing object keys:

```sql
SELECT status, COALESCE(last_error, 'NONE') AS last_error,
     count(*) AS intents, min(next_attempt_at) AS next_due,
     max(failure_count) AS max_consecutive_failures,
     min(updated_at) AS oldest_update
FROM screening_retention_deletions
GROUP BY status, COALESCE(last_error, 'NONE')
ORDER BY status, last_error;
```

Investigate any `PENDING` row whose `updated_at` remains older than two sweep intervals.
Restore bucket access/configuration or repair a demonstrably invalid manifest under an
audited maintenance procedure, then let the normal sweep retry it. Never manually
promote a row to `OBJECTS_DELETED` or remove it: that would bypass verified absence and
destroy the recovery boundary.

## Idempotency replay records

Every save sent with an `Idempotency-Key` stores one row in `idempotency_records`: the
account, the farm, the operation, a SHA-256 digest of the key (never the key itself), a
fingerprint of the request (keyed with the idempotency HMAC secret for bodies that carry a
password or PIN) and the full JSON response body that was returned. The body is a copy of
what the save returned, so it can hold the same farm data as the screen that sent it: an
animal's weights and status, a sale's price and buyer, a health record, a money entry or
a new worker's account details (never their password or PIN).

| Retained class | Kept for | Removed by |
| --- | --- | --- |
| Stored replay results (`idempotency_records.response_body` and its row) | `GOATFARM_IDEMPOTENCY_RETENTION_HOURS` after the save completed (168 hours, seven days, by default) | The idempotency purge of expired rows, every 10 minutes in batches (`GOATFARM_IDEMPOTENCY_CLEANUP_*`). An account tombstone does not remove them early: they expire on the same schedule |

The window exists so a response lost on the way to a phone or the worker tablet can be
replayed instead of saved twice; the tablet re-sends a saved duty for up to 72 hours. The
rows are not a quota: an account is refused fresh saves only by the hourly write limits
described in [Configuration](configuration.md#idempotency-retention-and-write-limits).
Backups copy these rows like any other table.

## Account identity and retained attribution

A departing worker's account identity is scrubbed (tombstone), but their *contributions*
to farm records (task attribution, transaction authorship, free-text they wrote) are
retained for farm integrity by design. `account/export` deliberately covers only account
identity + memberships, not farm-domain data. Document the legal purpose and retention
period for the deployment before operating with production identity data. Older backups
can retain identity data that has since been deleted. Follow the [Recovery
reconciliation requirements](backup-recovery.md#deletion-reconciliation) before
reopening a restored service.
