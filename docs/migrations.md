# Database migrations

[Documentation index](README.md) · [Project overview](../README.md)

Every online Alembic invocation must set `GOATFARM_MIGRATION_DATABASE_URL` explicitly,
including development and tests; the writable localhost application default is never an
implicit migration target. Alembic prints only the sanitized host/port/database and
current→head revision set before it acquires its writer lock. Production releases must
set the URL to a separately privileged database identity used only by Alembic. The
long-running API should use a credential without schema/DDL privileges. Compose supplies
only that URL—not the API credential—to the migration job. Alembic uses a migration-only
settings projection, so `GOATFARM_ENVIRONMENT=production` refuses a missing migration
URL and every `GOATFARM_DB_SSLMODE` except `verify-full` before creating its engine,
without requiring unrelated cookie/JWT/HMAC settings. Libpq backup and restore jobs
enforce the same production mode. Modes such as `require` encrypt the wire but can leave
the server unauthenticated when no trusted root is configured. Migrations do **not**
inherit the request-path `GOATFARM_DB_STATEMENT_TIMEOUT_MS` budget: the Alembic
connection applies `GOATFARM_MIGRATION_STATEMENT_TIMEOUT_MS` instead, 900000 ms (15
minutes) by default. Raise that finite bound only after measuring a rehearsal. A fixed
10-second `lock_timeout` still applies, so DDL that cannot acquire its lock fails fast
instead of queueing behind live traffic.

Offline migration support boundary: `alembic --sql` rejects ranges crossing upgrades
`c3d4e5f6a7b1` / `cad1e2f3a4b5` or downgrades `d4e5f6a7b8c9` / `f3d4e5f6a7b8` before
emitting any SQL. Those immutable historical steps require live-data query preflights; a
full `base:head` export is therefore online-only. Rehearse these ranges on a disposable
restored PostgreSQL database and run them online in the maintenance window. Supported
narrow ranges still emit their complete fail-closed SQL guards. No historical preflight
is omitted or rewritten to make an offline export appear complete.

The `f3d4e5f6a7b8` release migration validates the legacy personal-task role invariant
and builds a transactional partial index on `tasks`. Its ordinary `CREATE INDEX` takes a
PostgreSQL `SHARE` lock that blocks task writes while the build runs. Schedule that
one-shot upgrade in a maintenance window, after the migration job has exclusive rollout
ownership, rather than during live task traffic. The later `a1b2c3d4e5f7` repairs the
personal-task rows that revision's PENDING-only backfill skipped:
`ck_tasks_user_assignment_has_role` also fires on an UPDATE that moves a row back *into*
`PENDING`, which is exactly what rejecting a completed cleaning duty does, so an
unrepaired row made that duty permanently un-rejectable.

Treat the first upgrade of any existing deployment to the current head as a maintenance
operation, not as an online rolling migration. The intervening history includes
feed-quantity table rewrites, potentially full-table data preflights and backfills,
constraint validation, session cleanup, and non-concurrent index creation. First
rehearse the complete upgrade against a current restored copy, record its runtime and
lock impact, take a verified backup, quiesce application writes, and give one migration
job exclusive ownership until `alembic check` passes. An upgrade crossing `f9a3b7c1d5e2`
or the screening privacy-state backfill `fd4e5f6a7b8c` on an existing database refuses
to run unless `GOATFARM_MIGRATION_WRITES_QUIESCED=true`; the preflight reports the
eligible legacy-review row count so the rehearsal and production facts can be recorded.
Resume the API and screening worker only after the migration succeeds.

## Runtime role grants

Every online upgrade or downgrade run with `GOATFARM_DB_API_ROLE`,
`GOATFARM_DB_WORKER_ROLE` and optionally `GOATFARM_DB_BACKUP_ROLE` also reconciles the
runtime logins' privileges (`backend/app/db_privileges.py`). Before the revisions it
refuses a role that does not exist or that is the migration login itself; after them, in
the same transaction, it grants each role exactly what it lacks on the tables the run
left in place, so a schema change and its grants commit or roll back together. A
production migration refuses to run without the API and worker names. `current`,
`check` and offline `--sql` output grant nothing: after applying offline SQL, run
`python scripts/db_privileges.py apply` as the migration login.

Granting needs ownership, so the migration must run as the login that owns every table
and sequence in `public`. If another login owns them (a restore made by a separate
login under the earlier runbook), the run stops with `Runtime role grants failed` and
rolls back. Hand the objects to the migration login once, as a superuser connected to
the application database, and migrate again:

```sql
REASSIGN OWNED BY restore_login TO goatfarm_migrate;
```

`REASSIGN OWNED` moves the objects of the database it runs in (and any database the
login owns); run it in each database the restore login restored into. See
[Deployment](deployment.md#database-roles-and-privileges) for the logins and what each
one gets.

## Rollout ownership and legacy preflights

Supported Alembic and restore jobs share a database advisory lock. Quiesce manual schema
changes and give one job exclusive rollout ownership until its final Alembic marker
check succeeds.

Migration `b7c8d9e0f1a2` fails if a legacy health event has an authority-notification or
isolation date without scheduled-disease suspicion. Preserve those dates, reconcile each
reported event by confirming `suspected_scheduled_disease=true` and a nonblank
`disease_target`, and retry. The error reports a count and sample event IDs.

The first application of security migration `f4e5f6a7b8c9` requires draining
password-bearing worker-create traffic and stopping every pre-HMAC API instance before
the purge. Start the new image only after migration succeeds. Otherwise an old process
can insert another unkeyed fingerprint after the purge. An older backup must be restored
and migrated in isolation before a post-HMAC service can accept traffic.

## Downgrades

Alembic downgrade walks below `f7d8c9b0a1e2` and `b6d8f0a2c4e6` drop the tenant-guard
composite foreign keys, so a rollback window on a live database loses DB-level
cross-farm guards until the walk completes — quiesce app writers for the whole walk (the
runbook protocol) and prefer stopping production rollbacks at the last tenant-guard
revision rather than downgrading to base.

## Festival-month provenance (`b8d0f2a4c6e1`)

A simulation document's `sales.festival_sale_months` counts months from its own
`meta.start_year_month`. The application now keeps `sales.festival_months_anchor`: the start
month an embedded-calendar (Bakrid) list was derived for, or null for a list the owner set.
Validation derives an anchored list again whenever the start month or the horizon moves, so a
plan started in November 2026 prices Bakrid in May 2027, May 2028 and April 2029, not in
August 2027, August 2028 and July 2029 (the preset's months, kept for its 2026-08 start).

Data revision `b8d0f2a4c6e1` tags the documents stored before the key existed, in
`simulation_scenarios.assumptions` and `planner_plans.assumptions`. A keyless list with no
confirmed festival dates gets an anchor only when it is exactly the whole embedded Bakrid chain
of one candidate start month, cut to the document's own horizon, that cut holds at least four
months, and the document's own start month is a real `YYYY-MM` no earlier than 2026-08; it gets
that candidate month as its anchor. Every list a preset, "Use farm records" or the auto-fill
stored was such a whole chain. The candidates are only the months a release before this one can
have worked a list out for: 2026-08 (the preset) to 2026-12 (calibration uses the farm's current
month). Each of their chains opens with May 2027, May 2028, April 2029 and April 2030 (12, 11
and 12 months apart), so a four-month match falls about 11 days earlier three years running. No
festival on the Hindu lunisolar calendar does that (an intercalary month comes within every three
years: Dasara falls in October 2026, October 2027, September 2028 and October 2029), and one typed
for the same month every year (Sankranti) never does. Three months were not enough: the owner's
own Dasara 2026-2028 in a three-year plan started in February to May 2026 is a whole 2026-09 to
2026-12 chain. A festival on the Hijri calendar steps exactly like Bakrid, so a document that
starts before 2026-08 (set back by hand; no release made a list for such a start) is left alone:
the owner's own Ramzan 2026-2030 in a five-year plan started in September 2025 is the 2026-11
chain. Later candidates are left out on purpose: the owner's own Dasara from a plan started in
August-October 2026 is the first three months of a 2027-03 to 2027-05 chain. The chains come from
a frozen copy of the India Bakrid months 2026-2046 inside the revision. The upgrade writes no key
into any other list: the owner's own lists, including annual ones such as Dasara or Sankranti,
empty lists, lists of up to three months (a horizon under about 45 months; the editor's shortest
preset is 60 and the Planner keeps the preset's 120), lists pruned by a horizon that was later
extended, and confirmed dates. If this release ships after December 2026, a list from a
calibration made in a later month and then moved is not tagged either.

The application reads every list that has no key (a row the upgrade left alone, or a document
from an older client) by its own rule, on every load, run and save. A non-empty list with no
confirmed dates is the embedded Bakrid calendar when its month numbers are exactly the first
months, one or more, of the Bakrid chain of the document's own start month or of 2026-08 (10, 22,
33, 45, ...: May 2027, May 2028, April 2029 and April 2030 counted from August 2026); it is then
worked out again for the document's own start month and horizon, so it holds every Bakrid inside
the horizon. Any other list without the key is the owner's own and is kept as written. So an
owner's own list whose numbers happen to be those is read as the Bakrid calendar, whatever it was
typed for: May 2027 alone, or May 2027 and May 2028, in a plan started in August 2026; Dasara
2026-2028 (months 10, 22 and 33) in a plan started in January 2026; Sankranti 2027-2028 (months
10 and 22) in a plan started in April 2026. The editor then shows such a list as the Bakrid
calendar, and Customize gives the owner an editable list again to set their own months; the first
save with this release stores the key, so the reading never changes after that. Where the rule
takes a list for the owner's own, the editor and the run warnings name the calendar months it
falls on, and Reset hands it back to the calendar.
Known limit: a list typed for another Hijri festival in place of the Bakrid calendar, in a plan
started 2026-08 or later, can have the months of a calibration list whose start month was moved
(for example by one month for Ashura, three for Milad-un-Nabi or eight for Shab-e-Barat, or into
2028 for Ramzan and Muharram), and is then tagged; the application's own reading of keyless lists
has the same limit for the preset's 2026-08 chain.

A row's `revision` goes up once only when its anchor is neither the document's own start month
nor 2026-08 (a "Use farm records" list whose start month was moved later): only then does the
tag change what the document means, and an editor tab opened before the upgrade gets a 409
instead of saving the stale list back. The upgrade logs how many lists it tagged per table and
names each row whose meaning changed, so the owner can check those plans.

Rolling back below this revision: run `alembic downgrade f6b8d0a2c4e9` **before** starting
the previous image. The previous release's models forbid unknown keys and would refuse every
document that carries `festival_months_anchor`; the downgrade removes it from every row and
leaves each list as this release saved it (already worked out for its own start month).

Release note for the owner: saved plans and scenarios whose start month is not August 2026
now price the Bakrid premium (and hold males for it) in the real Bakrid months, so their NPV,
DSCR, cash-flow months and gap-closing purchases change (simulation model 3.5.0). Download
again any DPR already shared with a bank. A festival list you typed yourself before this release
is read as the Bakrid calendar when its month numbers are those of the first Bakrids counted from
August 2026 (10, 22, 33, ...) or from the scenario's own start month (for example Dasara
2026-2028, months 10, 22 and 33, in a scenario started in January 2026): open the scenarios where
you typed your own festival months, and if the Simulation editor shows the Bakrid calendar
instead, press Customize and set your months again.

## Bakrid premium at Qurbani age (`e3a5c7e9b1d4`)

Simulation documents gain `sales.festival_min_age_months` (the youngest animal the Bakrid premium
is paid for, default 12: under the Hanafi rule most Telangana buyers follow, a Qurbani goat must
have completed a year) and `sales.festival_uplift_scope` (`males`, the default: young males of that
age and cull bucks; `all` adds surplus does and cull does). A document stored before them has no
such keys and reads the defaults on its next load, so revision `e3a5c7e9b1d4` rewrites nothing on
upgrade. Every document saved with this release carries both keys.

Rolling back below this revision: run `alembic downgrade b8d0f2a4c6e1` **before** starting the
previous image. The previous release's models forbid unknown keys and would refuse every scenario
and plan saved since; the downgrade removes the two keys from every row of
`simulation_scenarios.assumptions` and `planner_plans.assumptions` and touches nothing else (any
festival hold of 0-12 months is valid for the previous release too).

Release note for the owner (simulation model 3.8.0): the Bakrid premium (+35% by default) is now
paid only for animals a Qurbani buyer takes, at least 12 months old and males by default (cull
bucks sold in a Bakrid month now get it too). Before, every young animal sold in a Bakrid month got
it, including the 9-11-month males the dashboard told you to hold, which buyers turn away. The
festival hold now keeps a male only if he will be 12 months old by Bakrid, and its default rises from
2 to 5 months, so a 9-month finisher is held 3-5 months and sold at 12-14 months. Saved scenarios and
plans re-price on their next run: they all stored the old 2-month hold, which can no longer carry a
9-month finisher to 12, so they lose their young-stock Bakrid revenue (on the reference unit, NPV
-₹8.30 → -₹10.42 lakh) until you raise the hold (at the 5-month default, -₹9.16 lakh); the run's
warnings say so. Planner Bakrid targets now fill from the held males first and price the rest at the
ordinary price. Download again any DPR already shared with a bank. The dashboard's Bakrid advice
now appears only in the 5 months before Bakrid (the projection's festival hold; for Bakrid on 17
May 2027 it opens on 17 December 2026), so it never asks you to wait more than 5 months from
today, and a male who is ready earlier in the year simply stays on the sale suggestions. It counts
the males who will be 12-24 months old on Bakrid day (sell them in the 1-3 weeks before it) and,
separately, the males who finish before Bakrid but will be too young (sell them when ready, do not
hold them). While it is shown, a market-ready male of Qurbani age is listed both for sale and in
the Bakrid count, up to 23 months old on the day, though the projection at its default settings
never keeps a male that long. Before it opens, a market-ready male who will be of Qurbani age shows
only on the sale suggestions (one who will be 13-14 months old, whom the projection would keep for
Bakrid, for up to about two months): if he is meant for a Qurbani buyer, keep him. If your buyers
really pay a festival premium for 10-11-month males, lower the festival minimum age in the
scenario.


## Programme tiers and the register's template values (`a7c9e1b3d5f8`)

health-07. `vaccine_templates` gains `programme_tier` (CORE, CONDITIONAL, TRIGGERED, ADVISORY),
`max_age_months`, `event_type` (VACCINE, DEWORMING, TREATMENT), `precredit_rule` and
`juvenile_revaccination`, each set for the seeded programmes by name. The seeded schedule values
and timing notes are rewritten only on rows that still hold the earlier seeded values (FMD 3/3.5/6
to 4/4/6, PPR 3/-/12 to 4/-/36, Goat Pox 3/3.5/12 to 4/-/36, ET 4/3.5/12 to 2/4/12, HS
6/3.5/12 to 4/4/12, Deworming -/-/6 to 2/-/-); an owner's own values are left alone.
`ck_health_events_schedule_template_type` widens to TREATMENT so a treatment can cite the
anti-coccidial drench. The swap runs inside the release's transaction (ops-01: a schema change
and its runtime grants commit or roll back together, so no autocommit block) and holds ACCESS
EXCLUSIVE on `health_events` for its validation scan: about 80 ms per million health records,
measured on PostgreSQL 14.

Rolling back below this revision restores the earlier values on rows still at the new ones, drops
the five columns and unlinks every TREATMENT record that cites a programme (its
`schedule_template_name` keeps the name; the count is logged), so the previous release's
narrower constraint holds again.
## The dam's ET status at kidding and a litter's coccidiosis (`e5a7c9b1d3f6`)

kidding-litter-and-colostrum. `kidding_records` gains `dam_et_status` and `dam_tt_status`
(BOOSTED or NOT_BOOSTED, checked) and the litter's coccidiosis confirmation
(`coccidiosis_confirmed_on`, `coccidiosis_recorded_by_id`, `coccidiosis_recorded_at`, with
checks that it is on or after the kidding and recorded with its time); `kid_entries` gains
`colostral_et_protected` (NULL on a stillborn kid, checked). No backfill: a kidding recorded
before this release keeps NULL, and the schedule page and the kids' rounds read such a kid's
protection from its dam's doses as before. Rolling back drops the columns and constraints
(the counts of stored statuses, flags and confirmations are logged); the duties they put on
the board stay as they are.

## The medicine register (`d2f4a6c8e0b3`)

medicine-register. Three new tables: `medicine_products` (a farm's registered medicines and
vaccines, from their labels: route, composition, the label's goat and longest meat withdrawals,
a vaccine's programmes; one active product per name per farm, archived and never edited),
`medicine_product_substances` (each product's ticked active ingredients and their strength;
a refused drug cannot be stored) and `health_event_products` (the 1-4 products of one
handling linked to each goat's record, with `given` false for a goat left out of one).
`health_events` gains `substances`, `withdrawal_rule_until`, `withdrawal_rule`,
`withdrawal_authority`, `course_days`, `manure_heap_until`, `medicine_cautions`, `dosed_on` and
`no_medicine_given`, with checks: substances are the reference's codes; a refused substance is
stored only with the 730-day hold; a hold shorter than the rule's needs a vet's authority; a
dose day falls after the record's date and within 30 days of it; a no-medicine treatment stores
no rule and no substances. No backfill: the farm holds no records from before this release,
and an older row keeps `'[]'`, NULL and false. The runtime grants of the new tables come from
`app.db_privileges` in the same transaction. Rolling back logs the counts it loses (products,
links, rule dates, acknowledged cautions, dose days, banned drugs recorded as given) and drops
the tables and columns; `withdrawal_until` stays, so every hold the release set still blocks a
sale or cull.

## The double-dose medicine caution (`c7e9a1b3d5f0`)

medicine-register, round-5 repair. A goat's doses are counted per source: two of a record's
products, or two parts of its typed text, that give one drug are that drug twice, and
levamisole on a day the goat already had it is a second dose that day. Such a record raises
the DOUBLE_DOSE caution, and one saved with 'Given anyway' stores it in `medicine_cautions`,
so `ck_health_events_medicine_cautions` widens to it. The swap runs inside the release's
transaction (NOT VALID, then validated; it cannot fail, since the narrower constraint held
every row). Rolling back logs how many records carry the mark, removes it from them (each
record keeps its hold and its other marks) and restores the narrower list.

## Antibiotic stewardship, India's animal-use bans, dose basis and tick checks (`a1c3e5f7b9d2`)

medicine-fu-01 (principles audit pa-22 parts 1-4 and pa-27 parts 2 and 8; owner decisions
OD-7 and OD-16). The medicine reference gains 24 recordable codes (more antibiotics with their
EMA AMEG categories, the beta-lactamase inhibitors, fenvalerate, permethrin, fipronil and the
tick fever medicines buparvaquone, diminazene and imidocarb) and 15 refused ones (India's
animal-use bans: S.O. 4338(E) of 23 September 2025, and the vulture-safety NSAID bans), so the
vocabulary checks widen (NOT VALID, then validated: they cannot fail), and
`ck_health_events_medicine_cautions` widens to ACARICIDE_FAILED, IMIDOCARB_SAME_DAY,
TICK_FEVER_PREGNANCY and GOAT_FATAL. `health_events` gains `prescription_ref`,
`reserve_justification_kind`, `reserve_justification` and `prescription_state` with checks: a
row giving an antibiotic, an NSAID, a tick fever medicine or a refused drug carries a state
(PRESCRIBED, MISSING or SELLER) and no other row does; PRESCRIBED names the vet and the
prescription; a reserve (category B) antibiotic's justification is kept only on its rows and
required when prescribed; a category A combination is prescribed only on a culture result. A
guarded data step marks an older such row SELLER when it is dated before its animal's purchase
date and MISSING otherwise, logging the counts (the farm holds none). `health_event_products`
gains the dose basis (weight and its date, band, mg per kg, mg, ml, dilute). Three tables:
`tick_checks` (a pen's or batch's tick check of one acaricide treatment, with its recheck duty;
the duty's key is ON DELETE SET NULL, since the terminal-duty purge deletes duties, beside a
tenant key checked at commit), `tick_check_goats` (the marked goats, each tied to its own row
of the record) and `tick_check_audit` (voided recheck results, append-only while their check
exists). Grants come from `app.db_privileges` in the same transaction. Rolling back logs each
loss and drops the tables, the dose columns and the prescription columns, removes the four new
caution marks, deletes ingredient rows of the new codes and strips the new codes from records'
substances; every `withdrawal_until` stays, and a newly refused drug recorded as already given
keeps its PROHIBITED_GIVEN mark and 730-day hold.

## Vaccine deferrals, fitness marks, given-anyway reasons and exclusion kinds (`d4f6a8c0e2b5`)

herd-round-deferrals-and-spacing (the owner's research register of 18 December 2026: Q17,
CAL-GOAT-POX, CAL-FMD, CAL-BAKRID, Q2, Q14, H06-PARTIAL; principles audit pa-01 parts 1-2 and
pa-23 part 4). Two tables: `vaccine_fitness_marks` (a crew's 'Not fit today' mark of one goat:
its signs, the temperature, a note, who recorded it, on a vaccine duty or none; append-only but
for a single void, and a contract trigger keeps a duty's mark on that duty's own goats) and
`vaccine_deferrals` (one author-less row per vaccine list, goat and vaccine the one deferral rule
deferred: its reason, the day judged, the day the dose is owed from and the reason's detail;
append-only, and a contract trigger keeps a row on a herd round's declared component for one of
its targets, or on a seeded vaccine of a purchase batch's protocol duty for an animal of that
batch). Both leave with their duty (a mark also with its goat); the actor-attribution triggers
guard a mark's recorder and voider. `health_events` gains `deferral_reasons` (the reasons a dose
given anyway overrode, only on a goat's vaccine record) and `health_round_exclusions` gains
`exclusion_kind` (OTHER, the default and every existing exclusion; NOT_ELIGIBLE; NO_DOSE_OWED;
LEFT_THE_HERD). No data step (no farm holds goats yet). Grants come from `app.db_privileges` in
the same transaction. Rolling back logs the marks (and how many were voided), the rows by
reason, the given-anyway records and the exclusions by kind, then drops the triggers, the
tables and the two columns.

## Dated repeats: template timing notes and the second-dose season (`b9d1f3a5c7e2`)

dated-repeats-and-young-stock-guards (the owner's research register of 18 December 2026:
KNOWN-GAP, Q6, Q17, CAL-ET-HS). The Enterotoxaemia (ET), PPR and Goat Pox timing notes change
only where a row still holds health-07's seeded note (a note the owner edited stays): ET names
the farm protocol's dated repeats (meat males 3 months after the course, then every 4; young
females in the kid and foundation pens every 4) and an unprotected kid's dose at 2 months, PPR
and Goat Pox the second dose at 7 months after a first dose under 6 months, never June to
September. The deferral reason CHECKs (`vaccine_deferrals.reason`, `health_events.deferral_reasons`)
widen to JUVENILE_SECOND_DOSE_SEASON, the one deferral rule's row that keeps a kid's owed second
PPR or Goat Pox dose out of June to September; each is swapped NOT VALID and validated in the
run's transaction. No round or record is rewritten. Rolling back logs and deletes the deferral
rows of the new reason (the append-only trigger is set aside for that one DELETE), drops the
reason from every record's given-anyway reasons (the doses stay), restores the narrower CHECKs
and the earlier notes (only where the new note stands).

## Vaccine template notes: the needle rule and a wider note column (`c9e1a3b5d7f0`)

herd-vaccines-01-cadence (pa-23 part 1; the owner's research register of 18 December 2026:
Q5, Q17, CAL-ET-HS, CAL-GOAT-POX). `vaccine_templates.timing_note` widens from varchar(255) to
varchar(500) (`TIMING_NOTE_MAX_LENGTH`), so each note keeps its clinical content with the needle
rule; widening a varchar is a catalog-only change in PostgreSQL and no API schema carries the
length. The timing notes of Enterotoxaemia (ET), PPR, Goat Pox, Haemorrhagic Septicaemia (HS),
Anthrax, Tetanus (TT) and ET + TT pre-kidding change only where a row still holds its earlier
seeded note (a note the owner edited stays): each names 'a new needle for every goat', PPR and
Goat Pox the chilled diluent, ET the neck and the ET + TT vial, and HS the register's triggers.
The number of rows rewritten is logged. Rolling back restores the earlier notes (only where the
new note stands), then refuses, changing nothing, if a note is still longer than 255 characters
(one edited by hand since the upgrade: shorten it first; no note is truncated), and otherwise
narrows the column back to varchar(255). Offline (`--sql`) emits the same statements without
counts or the refusal check.

## Quarantine protocol v2, round A: the protocol anchor, seller doses and own ages (`e7a9c1d3f5b8`)

quarantine-v2, round A (the owner's research register of 18 December 2026: H08-QUARANTINE, Q7,
Q14, Q18, H06-PARTIAL, H08-GAP; OD-18). Protocol v2 (`QUARANTINE_STEPS` in
`backend/app/models/helpers.py`) replaces the v1 45-day table outright, so there is no
protocol-version column and no data step (no farm holds goats yet).
`purchase_batches.protocol_anchor_date` (day 4 and later count from it; null: the purchase date;
`ck_purchase_batches_protocol_anchor` keeps it from the purchase date to 3 days after it) and
`purchase_batches.hs_in_protocol` (HS on days 18 and 39, fixed at purchase) are added, with
`health_events.given_before_purchase` and `seller_card_seen` (a seller's dose and whether its card
was seen: `ck_health_events_given_before_purchase` keeps the flag on one animal's VACCINE or
DEWORMING record with no batch scope and no cost, `ck_health_events_seller_card_seen` keeps 'card
seen' on such a dose, and `trg_health_events_seller_dose_fixed` refuses an update that changes
either) and `animals.own_age_recorded_on` (the day a bought goat's own age was recorded). The
deferral reason CHECKs (`vaccine_deferrals.reason`, `health_events.deferral_reasons`) widen to
QUARANTINE_DRENCH_SPACING and RELEASED_TODAY; each is swapped NOT VALID and validated in the run's
transaction. Rolling back logs and deletes the deferral rows of the two reasons (the append-only
trigger is set aside for that one DELETE), drops them from every record's given-anyway reasons (the
doses stay), restores the narrower CHECKs, logs the seller doses and recorded ages that lose their
flag, and drops the trigger, the CHECKs and the five columns.

## Quarantine protocol v2, round B: test results, inspections, findings, bars and investigations (`f9b1d3e5a7c2`)

quarantine-v2, round B (the owner's research register of 18 December 2026: H08-QUARANTINE, Q14,
Q18; OD-9 per-goat worm counts; OD-19 the Johne's screen). `animals.source_flock` (the flock a
bought goat came from) is added and `ck_animals_mortality_cause_code` widens to PUT_DOWN and
CCPP_SUSPECTED (swapped NOT VALID and validated in the run's transaction). Seven append-only
tables are created with their tenant keys, CHECK vocabularies and indexes: `animal_test_samples`
(a sample, a pooled dung sample or 'no sample today', and the tests asked of it),
`animal_test_results` (one live result per sample and test), `quarantine_inspections` (the day-1
arrival check, one live per batch, and the day-30 vet visit) with their per-goat
`quarantine_goat_checks`, `quarantine_findings` (cleared once by the vet with a reference),
`animal_breeding_bars` (one live bar per goat and reason) and `brucellosis_investigations` (one
open per goat). One trigger function, `quarantine_v2_append_only()`, refuses every DELETE and every
UPDATE but a single void, clearance or close, and the terminal-duty purge nulling a sample's or an
inspection's duty link; every actor is a farm member (`enforce_farm_actor_attribution`). The
runtime grants come from `app.db_privileges` in the same transaction. Rolling back logs each
table's row count and drops the triggers, the function and the tables, records PUT_DOWN and
CCPP_SUSPECTED deaths as OTHER (their words kept in `mortality_cause` where it was empty), restores
the narrower CHECK, logs and drops the source flocks.

Amended in place by round B's repair (the revision had not shipped; quarantine-v2 round B,
repair 1). `animal_test_results.smear_organism` (varchar(12), the organism a positive blood smear
names: THEILERIA, BABESIA, ANAPLASMA or OTHER) carries `ck_animal_test_results_smear_organism`
(only a positive BLOOD_SMEAR result names one). `quarantine_goat_checks.weight_confirmed` (boolean,
not null, default false) records that a far-off arrival weight was weighed again and confirmed.
`weight_records` gains `quarantine_goat_check_id` (the arrival check a weight came from, so the
check's void removes it; `fk_weight_records_quarantine_goat_check` on (farm_id,
quarantine_goat_check_id), indexed by `ix_weight_records_farm_quarantine_goat_check`) and
`weight_confirmed`. A BEFORE INSERT trigger on `animal_test_samples`,
`trg_animal_test_samples_pool_members` (function `quarantine_v2_sample_pool_members()`), refuses
a pooled sample naming an animal of another farm or batch (SQLSTATE 23503). Rolling back logs the
linked weights' count and drops these columns, the trigger and the function first.

Amended in place again by round B's fifth repair (the revision still had not shipped).
`animal_test_samples.before_drench` (boolean, null: not asked) says whether a pooled dung sample taken
on the drench day was taken before the drench. `animal_test_results` gains `gestation_confirmed`
(boolean, not null, default false: 'is 35 days right?' answered yes) and `breeding_record_id`, the
pregnancy a PREGNANT scan recorded or re-dated (`fk_animal_test_results_breeding_record` on (farm_id,
breeding_record_id)); the append-only trigger admits its one fill, after the result.
`breeding_records.confirmed_by` (SELLER_WORD, VET or SCAN; null on older rows) says whose word an
estimated pregnancy rests on, and `ck_breeding_records_estimated_outcome` also admits UNASSESSED: an
estimate a corrected scan or the vet disproved closes as never assessed, with no loss.
`health_events.withheld_classes` (JSONB list of the four quarantine drug groups) keeps what the
medicine check told the crew to leave out when the drench was saved, and
`health_events.void_asks_again` the void dialog's answer.
`quarantine_goat_checks.own_age_recorded_before` lets a voided check give a goat back the age stamp
she had, and the finding kinds admit LATE_PREGNANT (the arrival look). Rolling back logs the count of
the estimated pregnancies closed UNASSESSED, clears their duties' link and deletes them with their
audit rows (the older CHECK refuses them), restores the older CHECK and drops these columns.

## Historical finance preflight

The first shipped form of revision `c8f1d3a5e709` (same id, since corrected in-repo)
rewrote non-finite money to `amount = 0` and nulled five optional price columns instead
of refusing; a database that migrated under that variant carries no marker of the
rewrite. Any database whose provenance spans August 2026 images should be probed during
the pre-migration health check — a nonzero count means ledger rows may have been
silently neutralized and must be reconciled against backups before the upgrade proceeds:

```sql
-- Rows a damaged c8f1d3a5e709 pass may have rewritten. NULLed optional
-- prices are legitimate on their own; the signal is their co-occurrence
-- with a zero amount on rows whose provenance implies a real booking.
SELECT count(*) AS suspect_neutralized_rows
  FROM transactions
 WHERE amount = 0
   AND type = 'EXPENSE'
   AND created_at < '2026-08-20';
```

A related invariant of the same program: applied Alembic revisions are immutable — CI
fails any change that edits, renames, or deletes an existing
`backend/alembic/versions/*.py` file instead of appending a new revision.

## Historical migration limitations

Applied revisions remain immutable. Account for these limitations when rehearsing an
upgrade or downgrade:

- Three CHECK swaps in older revisions (`b1c2d3e4f5a6`, `c1d2e3f4a5b6`, `bd201c1cdc1b`)
  take ACCESS EXCLUSIVE over a full-table scan. Adding `NOT VALID` then validating in
  the **same transaction** also retains that earlier ACCESS EXCLUSIVE lock until commit;
  the historical descriptions in `f1e2d3c4b5a6` and `f8a2c4e6b1d9` do not make those
  swaps nonblocking. Rehearse and quiesce traffic for these applied revisions. Future
  changes on hot tables must deliberately separate DDL and validation transactions,
  measure both phases and document their actual lock windows.
- `c4f6a8b0d2e5`'s jsonb preflight parses every row in Python before the DDL. Fine at
  current sizes; a future variant should bound the scan (keyset batches) or push the
  parse into SQL.
- `e1f2a3b4c5d6`'s premium backfill skips policies whose recorded horizon predates their
  start (zero-length periods); those policies show no historical premium rows.
- Legacy task rejection notes and malformed kidding-link references were rewritten by
  older cleanups without an archive table; the audit trail for those specific edits
  lives in the dated audit bundles only.
- No `naming_convention` is attached to the Alembic target metadata: early revisions
  create unnamed FK constraints that later revisions drop by their PostgreSQL default
  names, so a convention retrofit renames them at replay time and aborts the chain (see
  `backend/alembic/env.py`). It can only arrive with a chain-wide rename revision.

See [Deployment](deployment.md) for the rollout commands and
[Backup and recovery](backup-recovery.md) for restore acceptance checks.
