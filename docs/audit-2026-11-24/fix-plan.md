# Herdly fix plan — 24 November 2026

This is the detailed companion to the [audit report](README.md#5-the-fix-plan). Each entry was condensed from the full cluster plan. Every planned cluster, with the exact file-level changes, is in `audit_reports/2026-11-24/fix-plan-full.md` (kept on this machine only).

## How the plan was built

The 356 verified findings available at planning time were merged into **260 root-cause clusters** across 13 workstreams. Three more test-quality findings were verified after clustering; they are in `full-findings.md` (tests-integrity-G1, -G2 and -G4). For **225** of them, a planner read the findings and the code and wrote a concrete fix: files, approach, data migration, tests, risks and effort.

> **Two limits on this plan.**
> 1. **No independent review yet.** The planned review pass, where a second agent checks each plan against the code, did not run: the account hit its 5-hour usage limit partway through. The plans are detailed and grounded in the code, but treat them as first drafts. Each fix should still be checked against the code, and its tests run, when it is implemented. Re-running the review pass is the first step in the order of work.
> 2. **Frontend and test-tooling plans pending.** For the 35 frontend-UX, Telugu and test-tooling clusters, the planning agents stopped at the same limit. Those clusters appear below with their suggested priority (1 P0, 6 P1, 16 P2, 12 P3) and the auditors' verified recommendations, but without a full plan.

| Priority | Meaning | Planned clusters | Effort (S / M / L) | Plan pending |
|---|---|---:|---|---:|
| **P0** | Before you rely on the app for real feeding, health, breeding or sale decisions, or deploy to production | 25 | 5 / 14 / 6 | 1 |
| **P1** | Real bugs under plausible conditions; fix in the next few weeks | 69 | 20 / 40 / 9 | 6 |
| **P2** | Quality, UX and robustness; schedule normally | 90 | 66 / 23 / 1 | 16 |
| **P3** | Minor or cosmetic | 41 | 38 / 3 / 0 | 12 |

Effort sizes: **S** is under half a day, **M** is 1–3 days and **L** is more than 3 days. Rules that apply to every fix:

- A change to the API contract must regenerate `shared/openapi.json` and the Orval client, then pass the compatibility gate.
- A new UI string must be added to both `en.ts` and `te.ts`.
- A new Alembic revision must chain onto the current single head (`ff6a7b8c9d01`).

The full plan for every cluster is in `audit_reports/2026-11-24/fix-plan-full.md`.

## P0 in detail

Do these before you rely on the app for real feeding, health, breeding or sale decisions, or deploy it to production. They are listed in the suggested order of work.

#### feeding-01 · Weighing animals cuts their planned feed to 50-70% of what they need
*Effort M · findings be-feeding-purchases-1, be-platform-1, domain-osmanabadi-telangana-2*

**Why it matters.** Weights are recorded automatically for every purchase batch and every doe entering Breeding. Once any animal in a pen is weighed, the plan applies a dry-matter rule of thumb (3-4% of body weight as water-free feed) straight to the wet mixed ration, which is 30-45% fresh Napier. A weighed 30 kg Breeding doe is planned 0.9 kg/day of the 75:25 mix, only about 0.54 kg of dry matter against about 0.9 kg needed; feeders give exactly the kg on screen, and the Edit box cannot correct a weighed pen.

**How we'll fix it:**
- In feed_rules.py add DM fractions (wet roughage 0.25, dry 0.88, concentrate 0.90), recipe_dm_fraction() and dm_scaled_as_fed_kg(): DM = weight x DMI% (dry-matter intake), as-fed = DM / recipe DM.
- Rename BUCKET_CLASS_PCT to BUCKET_DMI_PCT_BW with ICAR values (DELIVERY 4.0→3.5, FOUNDATION and kids 3.25→3.5), then re-derive seeded defaults as reference weight x DMI% / recipe DM (BREEDING 1.50 kg).
- In feeding_plan, load recipe DM in one query, compute per-line mean weight in the grouped statement, and clamp weighed lines' DM-scaled amount to 0.5-2x the seeded default, not an override.
- Unweighed lines get the seeded default converted to the line's own recipe at equal DM (quarantine days 1-3: 0.85 kg dry stover); every line gains dm_kg_per_head, recipe_dm_pct, dmi_target_kg_per_head.
- Update seed.py defaults with a guarded Alembic update of the 10 global rows, fix misleading seed/simulation comments and docs/domain.md, and bump DAILY_OPS_MODEL_VERSION 1.1.0 → 1.2.0.
- Show 'approx. 0.90 kg dry matter, 3.0% of body weight' on each plan line in English and Telugu, regenerate the API contract and client, and release together with feeding-02.
- *Data / migration:* A new reversible Alembic revision updates the 10 global bucket_definitions.daily_kg_per_head rows, but only where they still hold the old seeded values (1.1-1.5 kg), so hand-tuned rows are kept. Farm overrides are handled by feeding-02's migration, and feeding records are not backfilled.
- *Proof:* Re-baseline the pinned feeding arithmetic (a 30 kg BREEDING doe now gets 1.50 kg) and add a test that every bucket and recipe meets its DMI target, pure dry-matter rule tests, a guarded-migration round-trip, an unchanged query-count test and English/Telugu tests for the dry-matter note.
- *Main files:* `backend/app/models/feed_rules.py`, `backend/app/services/feeding.py`, `backend/app/seed.py`, `backend/app/schemas/feeding.py`, `frontend/src/app/(app)/feeding/page.tsx`

#### feeding-02 · Editing one feeding row silently rewrites the pen's ration and can starve nursing does
*Effort M · findings be-feeding-purchases-2, fe-operations-1* · depends on feeding-01

**Why it matters.** Every row on the feeding page has an Edit button, but saving it sets the whole pen's base ration from that row's own number. If a manager sets the Recovery kids' creep-feed row to 0.25 kg, every lactating doe in Recovery drops to 0.25 kg/day (at most 0.5 kg if weighed) instead of 1.2-1.5 kg, while the app says 'Saved' and the creep stays at 0.2 kg. Saving the bucks' row unchanged adds their +0.5 kg to every doe in unweighed pens; a Feeder login can do all of this, and nobody can see who changed a ration or when.

**How we'll fix it:**
- Make a farm setting a fixed per-head amount for adult lines (ALL/FEMALE): buck line = setting + supplement, creep lines ignore it, and the clamp bounds only automatic amounts.
- Add PlanLineOut fields editable, setting_source, setting_kg_per_head, automatic_kg_per_head, supplement_kg and setting_updated_at, keeping basis 'weight'/'flat' so the contract stays additive.
- Record updated_by_id/updated_at on POST /api/feeding/settings, write a history row only on a real change, and add DELETE /api/feeding/settings/{bucket} to reset to automatic.
- Migration: add the attribution columns and bucket_feed_setting_history table, then archive every existing override as LEGACY_RESET and delete it; the new dialog offers one-tap restore.
- Frontend: replace per-row Edit with one 'Daily ration' dialog per bucket card, pre-filled from the setting or adult amount, previewing heads x delta, with 'Reset to automatic'.
- Show a 'Fixed by farm' badge, warn when a fixed amount gives under 85% of the dry-matter need, label creep rows 'follows the age ramp', all in English and Telugu.
- *Data / migration:* A new Alembic revision, chained after feeding-01's, adds updated_by_id/updated_at and the bucket_feed_setting_history table with the actor-attribution trigger. It then archives every existing override as LEGACY_RESET and deletes it, and the downgrade restores them. As an alternative, the owner may choose to keep the rows and archive only implausible values.
- *Proof:* Backend tests check that an override fixes adult lines but never creep (doe 1.8 kg, creep stays 0.1/0.2/0.3), that the buck line adds the supplement once (1.6 → 2.1), attribution, history, reset and the migration archive; frontend tests cover the bucket dialog, no Edit on creep/buck rows, the badge, the warning and the Telugu copy.
- *Main files:* `backend/app/services/feeding.py`, `backend/app/api/feeding.py`, `backend/app/schemas/feeding.py`, `backend/app/models/animals.py`, `frontend/src/app/(app)/feeding/page.tsx`

#### feeding-03 · Male-kid rations risk urinary stones: calcium-phosphorus near 1:1, no limestone, salt or acidifier
*Effort M · findings domain-osmanabadi-telangana-5*

**Why it matters.** Every male kid eats LACTATING_60_40 from day 61 to 90 and FATTENING_50_50 from day 91 until sale. Both are maize, DDGS, mustard cake and rice bran mixes, rich in phosphorus, with no limestone, salt or ammonium chloride (a urine acidifier). Calcium-to-phosphorus works out to roughly 0.9-1.4:1 against the 2-2.5:1 needed to prevent stones, so intact males in the April-June heat can block and die or need surgery; recipes cannot be edited and the missing additives do not exist as ingredients.

**How we'll fix it:**
- Reformulate FATTENING_50_50 (pending vet sign-off): DDGS 10→5, drop de-oiled rice bran (DORB), add limestone 1.5, salt 1.0, ammonium chloride 0.5 per 100 kg; Ca:P about 2.3:1.
- Add limestone and salt to LACTATING_60_40, FLUSH_70_30 and CREEP, trimming DORB/maize/DDGS, for Ca:P about 1.6-2.6; LACTATING gets no ammonium chloride because late-pregnant and lactating does eat it.
- Add 'Limestone (feed-grade calcite)' and 'Ammonium chloride (feed grade)' to FARM_INGREDIENTS as CONCENTRATE; existing farms get them through the legacy repair, starting at 0 kg.
- Add a guarded, reversible Alembic migration replacing each of the four recipes' lines only if they still equal the old seeded set; otherwise skip it with a notice.
- Add INGREDIENT_BOOK_VALUES and recipe_minerals() to feed_rules.py with CI thresholds (male Ca:P ≥ 2.0, others ≥ 1.5, salt ≥ 0.5 kg/100 kg) so a regressed ration fails tests.
- Expose dm_pct, ca_p_ratio and salt_pct on FeedRecipeOut and show them on the recipes page, labelled 'book values - confirm with a feed test', in English and Telugu.
- *Data / migration:* A guarded, reversible Alembic revision rewrites the four global recipes only where their lines still match the old seeded set; any other recipe is skipped with a notice. The two new ingredients reach existing farms through the legacy repair at 0 kg, so mixing refuses until limestone and ammonium chloride are bought.
- *Proof:* New pure test_feed_minerals.py (salt ≥ 0.5 kg/100 kg in every TMR, FATTENING Ca:P ≥ 2.0 and others ≥ 1.5, no DORB, totals of 100, ingredients exist), updated recipe and inventory counts (now 12 ingredients), a guarded-migration round-trip and a recipes-page test in English and Telugu.
- *Main files:* `backend/app/seed.py`, `backend/app/models/feed_rules.py`, `backend/app/api/feeding.py`, `backend/app/schemas/feeding.py`, `frontend/src/app/(app)/feeding/recipes/page.tsx`

#### health-01 · Whole-herd vaccine/deworming rounds silently skipped or re-issued, risking missed or double doses
*Effort M · findings be-health-cadence-3, x-time-money-units-2, domain-osmanabadi-telangana-1, be-health-cadence-6, be-background-data-1, x-time-money-units-8*

**Why it matters.** The app treats a herd round as already scheduled if any vaccine or deworming duty that month has the year in its title, so a pre-kidding duty for doe NZB-2026-014, a quarantine 'Batch #2026' duty or the herd's own PPR round can silently stop the whole herd's 6-monthly FMD round from ever appearing. Separately, finished duties are purged after a configurable number of days (default 365, minimum 30), so in a leap year or with a shorter setting, completed rounds come back as overdue and the annual PPR round reappears months early, prompting workers to dose the herd twice. The purge also deletes each round's record of which animals were excluded and why.

**How we'll fix it:**
- Replace the year-in-title check in cadence.py with an identity match: same category, herd-level only, same title_key (machine-readable duty type), stored year and month, due inside that month.
- A round in any status, even skipped, blocks a duplicate; keep the old year-in-title rule only for legacy herd-level rows lacking title_key, so tag, batch, PPR duties never match.
- In config.py raise retention_terminal_task_days to default 400 with a 400 minimum, covering the 366-day calendar cycle plus leap-day and India-time margin; update docker-compose and .env.example.
- Export CADENCE_HERD_ROUND_KEYS (five calendar rounds plus PPR) and exempt those herd-level rows from the purge until a new retention_cadence_round_days (default 1200, at least 400 and the terminal setting).
- Pass that cadence cutoff into retention.py's _terminal_task_clause at both call sites, document the coupling in docs/data-retention.md, and fold in health-11's farm-local backfill dates.
- *Data / migration:* No schema change (an optional identity index is built CONCURRENTLY); before deploy run a diagnostic SQL listing suppressed rounds that will reappear as overdue, ship with or after health-02's pre-credit, skip leftover phantom rounds by hand, and release-note that retention settings below 400 now fail at boot.
- *Proof:* New test_cadence cases prove tag, batch and PPR titles no longer hide the September FMD or June deworming round and skipped rounds still dedupe; a leap-year coupling test proves completed rounds and PPR are not re-issued after the purge.
- *Main files:* `backend/app/services/cadence.py`, `backend/app/services/retention.py`, `backend/app/core/config.py`, `docker-compose.production.yml`, `docs/data-retention.md`

#### health-02 · Herd rounds claim quarantined arrivals, forcing double live-vaccine doses or overdue alerts
*Effort M · findings be-health-cadence-1* · depends on health-01

**Why it matters.** Within about 5 minutes of recording the first purchase batch, the app puts a PPR round and the November Goat Pox round 'due today' on the board for every new arrival, although those animals are on day 0-1 of quarantine and their protocol already schedules PPR on day 10 and Goat Pox on day 30. Clearing the rounds means vaccinating stressed arrivals twice with live vaccines or excluding each animal one by one; otherwise the rounds sit overdue and trigger the overdue SMS. Later batches get the same double schedule: a late-February batch gets the March FMD round on top of its own day-40 FMD.

**How we'll fix it:**
- In health_rounds.py, build each round's target list (snapshot) only from ACTIVE animals outside QUARANTINE, locked in id order (health-13), for cadence, manual start and health-03 cohorts.
- Pre-credit doses: mark a target covered when its latest recorded dose falls within half the repeat interval (FMD, deworming 3 months; PPR, ET, HS, Goat Pox, CCPP 6).
- In cadence.py, probe once per sweep for eligible animals; if none, create no round and defer, letting late backfill and the next PPR sweep pick it up after release.
- After snapshot and pre-credit, auto-close a fully covered round with complete_task(db, task, None), so it anchors its occurrence and the PPR anniversary without appearing on the board.
- Make _round_out count available additions with the same rule and return a new quarantine_animals count; the round panel shows each target's bucket, a quarantine note and 'covered earlier' marker.
- Phase B (P1, about +1 day): when the day-45 quarantine release completes, add released animals to open herd rounds as attributed targets and pre-credit their protocol doses.
- *Data / migration:* No schema change; ship a dry-run-first script, backend/scripts/repair_round_quarantine_targets.py, run with the owner's consent, that skips all-quarantine PENDING rounds ('covered by quarantine protocol') and records owner-attributed exclusions for quarantine targets in mixed rounds.
- *Proof:* test_cadence proves a first purchase batch creates no herd round until release, after which the PPR and Goat Pox rounds close DONE from pre-credited protocol doses; a snapshot test gives 3 targets with 1 pre-covered.
- *Main files:* `backend/app/services/health_rounds.py`, `backend/app/services/cadence.py`, `backend/app/api/health.py`, `backend/app/services/tasks.py`, `frontend/src/components/health-round-progress.tsx`

#### health-03 · Farm-born kids never get first vaccines, boosters or parasite checks scheduled
*Effort L · findings domain-osmanabadi-telangana-3* · depends on health-01, health-02

**Why it matters.** Kids born on the farm only get whatever whole-herd round falls next, so a July-born kid gets FMD at 2 months (too young, no booster) and its first ET (enterotoxaemia) dose the next May at about 10 months, after months on the fattening ration where ET is the biggest killer. A male sold at 8-9 months can leave the farm never vaccinated against ET or PPR, and purchased animals never get the booster their single quarantine FMD and ET doses need. The seeded vaccine templates already hold these ages and boosters, but they only feed a read-only schedule page; nothing turns them into duties.

**How we'll fix it:**
- Add young_stock.py with _ensure_young_stock_rounds, called from ensure_cadence_tasks for the current month only, building course steps for PPR, Goat Pox, FMD, ET (fixed list until health-07) from VaccineTemplate rows.
- Create monthly herd-level VACCINE cohort (age-group) rounds: first-dose rounds for eligible animals reaching the template age (7-day tolerance, 120-day catch-up), and booster rounds for animals with exactly one valid dose.
- Give each round title_key young_stock_first_dose_round or young_stock_booster_round with server-owned title_args, dedupe on key, components, year and month, and register both keys in CADENCE_HERD_ROUND_KEYS.
- Let ensure_round_snapshot accept a cohort filter with health-02 pre-credit, and add programme_components_for_task so multi-component cohort rounds accept one component per event while ET+TT still needs both.
- Age-gate herd calendar and PPR rounds: exclude animals with a known birth date younger than the round's largest first-dose age, leaving them to the young-stock course.
- At kidding, create two HEALTH_CHECK duties per litter linked to the breeding record: kid_coccidiosis_check at +28 days and kid_weaning_parasite_check (FAMACHA eyelid score, pooled faecal egg count) at weaning.
- *Data / migration:* None required (cohorts live in title_args and round targets); the first sweep after deploy creates current-month rounds with a 120-day catch-up, picking up growers up to about 7 months old with no recorded first doses, and template ages stay at seeded defaults until vet sign-off.
- *Proof:* New test_young_stock_course.py proves a kid born 2026-08-26 gets a 2026-12-01 [FMD, PPR, Goat Pox] round, then January boosters and a 4-month ET round, with no repeat in the same month and age-gated herd rounds.
- *Main files:* `backend/app/services/young_stock.py`, `backend/app/services/cadence.py`, `backend/app/services/health_rounds.py`, `backend/app/services/health.py`, `backend/app/services/kidding.py`

#### health-04 · Pressing Enter while excluding a goat permanently records it as vaccinated
*Effort S · findings fe-health-screening-1*

**Why it matters.** On the health form with a herd round linked and targets reviewed, ticking a sick or too-young goat for exclusion and pressing Enter (or Go on an iPad keyboard) in the reason box records the vaccination for every reviewed animal, including that goat, because the round panel sits inside the form and Enter submits it. Health records cannot be edited or deleted, so the goat shows as vaccinated, counts toward round coverage and has its next dose scheduled from a dose it never received; without a prior review, two Enters do the same.

**How we'll fix it:**
- Move HealthRoundProgress out of the health-event <form> (Enter there triggers implicit submit) to a sibling above it in DialogContent; pass disabled={recordMutation.isPending} to replace the fieldset disabling.
- Add onKeyDown to the reason input: Enter calls preventDefault and runs add or exclude only when exactly one of them is valid.
- Report any pending cohort edit (selected target, arrival or non-empty reason) through a new onPendingChange callback from HealthRoundProgress.
- In health/page.tsx, clear the reviewed preview (bulkPreview) on every cohort edit and disable the record button with a finishPendingChange hint (en and te) while an edit is pending.
- Add data-testid hooks (round-target-{id}, round-reason, round-add, round-exclude) and update page tests that expect the panel inside the form's fieldset.
- *Data / migration:* None; animals already wrongly recorded through this path cannot be corrected until an append-only void for health events exists (separate health-event correction change).
- *Proof:* A new page.round-cohort test links a round, reviews it, ticks G-004, types a reason and presses Enter, asserting no POST /api/health/events, a cleared preview and a disabled record button; the two-Enter path is also covered.
- *Main files:* `frontend/src/app/(app)/health/page.tsx`, `frontend/src/components/health-round-progress.tsx`, `frontend/src/lib/i18n/en.ts`, `frontend/src/lib/i18n/te.ts`, `frontend/src/components/health-round-progress.test.tsx`

#### breeding-01 · Does bought pregnant or covered off-farm can't be recorded pregnant; kidding records then fail
*Effort L · findings be-breeding-kidding-1, domain-osmanabadi-telangana-4* · depends on breeding-09, breeding-02, fe-livestock-1, be-animals-1

**Why it matters.** Herdly cannot record a doe bought already pregnant at the shandy, or covered by the seller's or a neighbour's buck, because the breeding form only accepts a service by one of your own active bucks dated after purchase. She then gets no pre-kidding ET+TT (enterotoxaemia and tetanus) vaccines, birthing-kit check or kidding watch, and she keeps showing 'ready to breed' on the wrong ration. Her kidding form cannot be saved, with no workaround at all if she kids during the 45-day quarantine; inventing a service by one of your bucks makes every date about a month late and writes the wrong father into the kids' records.

**How we'll fix it:**
- Migrate breeding_records: add service_origin (HERD/EXTERNAL), service_date_estimated, external_sire_note and external_sire_breed; EXTERNAL rows carry no buck_id, and estimated rows can never be PENDING.
- Extract the scan duty block into _schedule_pregnancy_duties(as_of, defer_pen_moves), with identical output for normal scans; the new path clamps vaccine/kit dates, keeps only future watch/pen-move duties, skips ultrasound and heat-watch.
- Add POST /api/breeding/unrecorded-service creating a confirmed pregnancy from an estimated service date, without herd-buck gates, placing non-quarantined does by gestation day; managers may record pregnant arrivals, otherwise owner-only.
- Quarantine release places pregnant does by gestation day, kidded dams with their kids in RECOVERY, orphans in kid pens; estimated pregnancies may kid inside quarantine, within 200 days after confirmation.
- Exclude EXTERNAL and estimated rows from conception KPIs, cull streak, heat-cycle number, buck service count, simulation calibration and purchase-date chronology; kiddings, parity and litters still count.
- Feed unweaned quarantined kids CREEP and nursing or day-100+ pregnant quarantined does LACTATING_60_40; add a breeding-page dialog with an estimate helper (seller's 'months pregnant', scan age), estimated-date badge, kidding window.
- *Data / migration:* A new Alembic revision on head ff6a7b8c9d01 adds service_origin, service_date_estimated and the external-sire columns with CHECKs. Existing rows default to HERD/not estimated, so no backfill is needed, and the downgrade fails closed. Before go-live the owner closes any workaround herd-buck services on purchased does with breeding-04's correction and re-enters them.
- *Proof:* New test_breeding_unrecorded_service.py covers a pregnant arrival (201, clamped duties, no pen move in quarantine), release placement, kidding in quarantine, the estimate window, permissions and KPI exclusions, plus feeding and frontend tests; the pinned pregnancy-duty calendar, AI-refusal and purchase-date tests must stay unchanged.
- *Main files:* `backend/app/services/breeding.py`, `backend/app/api/breeding.py`, `backend/app/services/kidding.py`, `backend/app/services/tasks.py`, `frontend/src/app/(app)/breeding/page.tsx`

#### animals-01 · Adding goats you already own forces them into quarantine, blocking breeding and sale
*Effort M · findings fe-livestock-4, product-ux-gaps-4*

**Why it matters.** When you enter goats you already have, a kid born on your farm goes into the quarantine pen by default. There it gets the quarantine ration and can never be sold, and a male can never move to the male-kids (fattening/sale) pen. Goats bought months or years ago can only be entered as fresh purchases, so each gets a one-goat batch and 11 quarantine duties dated from the old purchase date, which flood the Overdue board and the overdue SMS and lock the herd out of breeding and sale.

**How we'll fix it:**
- Replace the Source select with three modes: New purchase (quarantine, as today), and owner-only 'already on the farm' modes for bought-earlier (PURCHASED + historical_import_reason) and born-here (BORN + reason).
- In both existing modes, start the bucket select empty ('Choose a bucket'), exclude QUARANTINE, filter by sex, and clear it when the mode changes or the sex no longer fits.
- Run the bucket-sex, workflow-bucket, BREEDING-gate and reason checks for both existing modes, and require a purchase date with any historical price, mirroring the backend.
- Add hints (a price books an ANIMAL_PURCHASE expense; goats bought within 45 days use New purchase) and 'Save and add another', which keeps mode, bucket, reason, seller and date.
- Point the owner's dashboard welcome card to /animals/new?mode=existing ('Add the goats you already own (no quarantine)'), preselecting bought-earlier; non-owners ignore the parameter.
- Backend: return 422 for a BORN historical import into QUARANTINE, and add manual QUARANTINE→MALE_KIDS/FEMALE_KIDS edges, usable only by no-batch animals, to free goats already stranded.
- *Data / migration:* No schema, Alembic or OpenAPI change. After deploy, list ACTIVE no-batch animals sitting in QUARANTINE and have the owner move each one by hand through the new edges (the right pen cannot be inferred). Goats already forced into one-head, past-dated batches need be-animals-1 or a batch void, or can be re-created while the data is still pre-production.
- *Proof:* Backend tests cover the BORN-into-QUARANTINE 422, priced and unpriced 'bought earlier' imports (chosen bucket, no batch, no duties, an expense only when priced) and the updated manual-move matrix; frontend tests cover the modes, the empty bucket, owner-only options, ?mode=existing and 'Save and add another'.
- *Main files:* `frontend/src/app/(app)/animals/page.tsx`, `backend/app/api/animals.py`, `backend/app/models/lifecycle.py`, `frontend/src/app/(app)/dashboard/page.tsx`, `frontend/src/lib/i18n/en.ts`

#### duties-01 · Daily pen cleaning drops to every other day or less, waiting on manager approval
*Effort M · findings be-tasks-1, fe-operations-2*

**Why it matters.** A repeating cleaning duty such as 'Daily kidding-pen scrub' only gets its next occurrence when a manager approves the previous one, and the next date counts from the approval day. On the missed days the cleaner's tablet shows nothing, nothing turns red and no overdue SMS goes out. Modelled over 30 days, a daily scrub happens 15 times with next-morning approval, 10 times with a 2-day delay and 4 times with weekly approval, and kid survival depends on kidding-pen hygiene.

**How we'll fix it:**
- Make spawn_next_occurrence insert nothing if the series already has a later row (no split series), else schedule max(due, anchor or farm today) + recur_days; narrow find_live_recurring_successor to later PENDING rows.
- complete_task spawns for every recurring category, dated from the completion work day (cleaning still awaits verification); skip_task anchors on the skip day; reject_task never spawns.
- verify_task spawns only for legacy rows lacking a successor, anchored on the completion day; the verify route checks manual-duty capacity only when recurring_successor_needed() says a row will be inserted.
- Add a data-only Alembic revision that inserts one PENDING successor for each stalled cleaning series, never due before the farm's today.
- Frontend recurring confirm: show rework copy when task.rejected_at is set, and a 'supervisor still checks this cleaning' note for CLEANING; add both strings in English and Telugu.
- Fix docs/domain.md and code comments: completing or skipping schedules the next duty, verification never delays it, and a rejected occurrence creates no extra one.
- *Data / migration:* A data-only Alembic revision (no DDL, no contract change) inserts one PENDING successor for each recurring series whose latest row is a DONE cleaning awaiting verification, with no later row and an active (or no) linked animal. Each new row is due no earlier than the farm's today, so there is no burst of overdue SMS. Cleanings already missed cannot be recreated.
- *Proof:* New test_tasks_bugs.py cases (next-day verification keeps a daily cadence, a successor exists while awaiting verification, a rejected occurrence neither blocks nor forks, a legacy row resumes from its completion day), about eight reversed tests updated with their rationale, a migration test and frontend copy tests; the rules already passed 20,000 random interleavings in a model.
- *Main files:* `backend/app/services/tasks.py`, `backend/app/api/tasks.py`, `frontend/src/components/task-row-actions.tsx`, `frontend/src/lib/i18n/en.ts`, `docs/domain.md`

#### frontend-01 · Telugu duty instructions mistranslate key husbandry words workers act on
*Effort S · findings fe-i18n-telugu-2, fe-i18n-telugu-4, fe-i18n-telugu-9, be-breeding-kidding-4*

**Why it matters.** Workers read the duty board in Telugu. Kidding duties call the udder జొన్న (sorghum) and the tail తొక (peel); hygiene duties call bedding గడ్డపార (crowbar) and feed bunks దుబ్బులు (clumps); the quarantine 'zero grain' instruction became an invented term, and 'handle quarantine animals last' became 'walk them last'.

**How we'll fix it:**
- Correct the strings in frontend/src/lib/i18n/te.ts: పొదుగు (udder), తోక (tail), గడ్డి పరుపు/పక్క (bedding), దాణా తొట్లు (feed bunks), బరువు తూచే జోలె (weigh sling), జున్ను పాలు (colostrum), మాయ (placenta).
- Quarantine: 'ఎండు మేత మాత్రమే — దాణా/ధాన్యం అస్సలు పెట్టకండి', and 'క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి'.
- Have a native Telangana Telugu speaker review every taskGen.* string, starting with these.
- Add a glossary test asserting that core livestock terms use the catalog's canonical Telugu word.
- *Data / migration:* None. Generated duty titles render from title keys, so existing duties show the corrected text.
- *Proof:* A glossary unit test plus updated i18n snapshot tests.
- *Main files:* `frontend/src/lib/i18n/te.ts`, `frontend/src/lib/i18n/english-literal-baseline.json`
- *Reviewer:* Detailed plan pending: the planning agent stopped at the usage limit. Steps above follow the verified auditor recommendations (findings fe-i18n-telugu-2, -4, -9, be-breeding-kidding-4).

#### planning-01 · Bakrid price falls in the wrong months when a plan's start month changes
*Effort L · findings be-simulation-economics-1, be-simulation-planning-1, be-simulation-api-1, fe-simulation-planner-1, x-time-money-units-1, fe-simulation-planner-5* · depends on planning-15

**Why it matters.** Festival months are stored as plan-month numbers worked out once (for the preset's August-2026 start) and never re-derived when the start month moves, so a November-2026 plan books the +35% Bakrid price in August 2027 and August 2028, the monsoon price trough, while the real Bakrid months (May 2027, May 2028) get none. Bakrid-month sale targets are then valued 26-31% too low (₹8,092 instead of ₹10,924 a head for May 2027), gap-closing can recommend 17 does instead of 7, and saved plans and the bank DPR (detailed project report) show NPV −₹8.73 lakh instead of −₹8.52 lakh. Picking '5 yr' in the editor also disables Run and Save with a festival-month error the user cannot sensibly fix.

**How we'll fix it:**
- Add SalesAssumptions.festival_months_anchor (YYYY-MM or null): the start month the auto Bakrid list was derived for; null means the user set the list.
- Rewrite _festival_months_within_horizon: re-derive a list that is a prefix of its origin month's Bakrid sequence (anchor, or inferred for old documents); user lists, empty lists, date overrides behave as today.
- Drop the explicit festival list in defaults.py and the manual re-anchor in simulation_calibration.py, so the validator alone fills the list and its anchor.
- In planner.py's _assumptions_json_at_anchor, shift a user-set list by the start-month change, set the new start month, then model_validate; map validation errors to a clean 422.
- Editor: show auto lists as a read-only 'Auto - Bakrid calendar' chip with Customize; give user lists Reset, shift them when start month moves, drop past-horizon months without erroring.
- Show Bakrid months as calendar labels ('May 2027 (month 7)') in the narrative, run warnings and a new Planner festival_year_months line; regenerate openapi.json and add the data revision.
- *Data / migration:* No schema change (stored plans are corrected whenever they are re-validated on load); add an Alembic data revision that tags stale preset and calibration lists with their anchor, plus a downgrade that strips the key, and tell the owner to re-download any DPR shared with a bank.
- *Proof:* test_simulation_planner and test_planner_api prove a preset re-anchored to 2026-11 gets that month's Bakrid list, PATCH re-derives auto lists and shifts user lists, and the DPR uses corrected months; a migration test checks upgrade and downgrade.
- *Main files:* `backend/app/simulation/assumptions.py`, `backend/app/api/planner.py`, `backend/app/simulation/defaults.py`, `backend/app/services/simulation_calibration.py`, `frontend/src/app/(app)/simulation/page.tsx`

#### planning-02 · Bakrid premium and hold advice apply to goats too young for Qurbani
*Effort L · findings domain-osmanabadi-telangana-9* · depends on planning-01, planning-04, planning-17

**Why it matters.** Under the Hanafi rule most Telangana buyers follow, a Qurbani goat must have completed one year, yet the dashboard tells you to hold males finishing within 2 months of Bakrid (only 9-11 months old on the day) and the projection books the +35% Bakrid price on them and on surplus females, while adult cull bucks, which do qualify, get no premium. A read-only probe of the reference unit shows this overstates 10-year meat revenue by about ₹4.4 lakh and NPV by about ₹1.9 lakh, and understates the working-capital need by about ₹1.8 lakh.

**How we'll fix it:**
- Add SalesAssumptions festival_min_age_months (default 12; 0 restores old behaviour) and festival_uplift_scope ('males' = eligible young males plus cull bucks; 'all' adds surplus females and cull does).
- Give meat_price_for_month an apply_festival flag; per head, price held males at sale-month age (planning-04), graduating males only if old enough; females and culls follow scope, purchases the same rule.
- Hold a male only if sale_age plus months until the festival reaches festival_min_age_months; in festival months, ordered male_grower sales (Planner Bakrid targets) draw eligible held males first.
- Record festival_sales_head and base_meat_price_per_kg monthly; warn if no eligible animal sells in any festival month; bump MODEL_VERSION; narrative counts only eligible head.
- Change bakrid_hold_advisory to count intact meat-pen males (BREEDING sires excluded) aged 12-24 months on Bakrid day, and reword the dashboard advice to sell 1-3 weeks before the festival.
- Set festival_hold_months 2→5 (a 9-month finisher is 12-14 months at Bakrid) and hold radius 1→2; confirm by re-running the probe after planning-11 and planning-17.
- *Data / migration:* No DB migration; saved scenarios and plans re-price under the age gate on their next run (say so in the release notes), and the planning-01 downgrade, or a no-op revision's downgrade, must strip the new keys for rollback.
- *Proof:* New test_simulation_engine cases prove a 9-month graduate in a festival month gets the base price, a male held to 12 months gets the festival price, and min age 0 with scope 'all' reproduces old prices; advisory tests cover the 12-month rule.
- *Main files:* `backend/app/simulation/assumptions.py`, `backend/app/simulation/engine.py`, `backend/app/simulation/market.py`, `backend/app/services/dashboard.py`, `frontend/src/lib/i18n/en.ts`

#### ops-01 · Production database logins cannot use tables that upgrades create
*Effort M · findings be-migrations-1, ops-backup-recovery-11*

**Why it matters.** In production the API, the screening worker and backups each use their own database login, but nothing grants them access to tables a migration creates. On first install the app crash-loops until someone grants permissions by hand. After any upgrade that adds a table, PIN sign-in, farm creation, password changes and the nightly backup fail.

**How we'll fix it:**
- Add backend/app/db_privileges.py: one manifest of required privileges per role (API, a worker allowlist, a read-only backup role).
- Apply missing grants in alembic/env.py, in the same transaction as each upgrade or downgrade.
- Check privileges when the API and worker start, and refuse to serve with a clear message if any are missing.
- Give restores a defined owner, document the role setup, and add a CI job that runs the app under the split roles.
- *Data / migration:* No revision. Existing databases are repaired by the next 'alembic upgrade head' with the role variables set; it grants only what is missing.
- *Proof:* New backend/tests/test_db_privileges.py: manifest and identifier checks, and a full screening cycle under the worker role. Production settings refuse missing role names.
- *Main files:* `backend/app/db_privileges.py`, `backend/alembic/env.py`, `backend/app/main.py`, `backend/app/worker/__init__.py`, `.github/workflows/ci.yml`

#### ops-02 · The production install guide's own settings stop the stack from starting
*Effort S · findings ops-containers-edge-1*

**Why it matters.** The config-guard preflight rejects GOATFARM_EDGE_IMAGE_REPOSITORY and GOATFARM_EDGE_IMAGE_DIGEST, which docker-compose.production.yml requires and docs/deployment.md tells you to set. Nothing starts: no website, no tablets, no API. Removing the two lines makes Docker refuse to start instead.

**How we'll fix it:**
- Add the two edge image variables to the guard's allowlist (NON_APP_ENV_VARS).
- Add tests that every ${GOATFARM_*} name in both compose files is known to the guard, and that the docs' dotenv block and the root .env.example pass it.
- In CI, run the built image's guard and 'docker compose config' against the rendered docs block.
- Ship it in a new signed backend image; until then, export the two names in the shell instead of the env file.
- *Proof:* test_compose_interpolations_are_known_to_the_guard, test_deployment_doc_dotenv_block_passes_config_guard, test_root_env_example_production_lines_pass_config_guard.
- *Main files:* `backend/app/core/config.py`, `backend/tests/test_deployment_artifacts.py`, `backend/tests/test_production_operations.py`, `.github/workflows/ci.yml`, `docs/deployment.md`

#### ops-03 · The production web server rejects its own configuration, so every request fails
*Effort S · findings ops-containers-edge-2*

**Why it matters.** The production nginx template contains an unquoted regex with spaces, so nginx refuses the configuration and the edge (the only public entry point) restarts in a loop. Every phone and browser gets a 502, and tablets can only queue work offline. CI checks only the template text.

**How we'll fix it:**
- Quote the regex key in the auth-flood map; matching is unchanged.
- Add a GOATFARM_EDGE_CONFIG_TEST mode to the entrypoint that renders the template and runs nginx -t.
- In CI, run nginx -t for both templates in the built edge image with production flags, then smoke-test /edge-healthz and the login-flood limit (429 with Retry-After, keyed on the rightmost X-Forwarded-For).
- Add a quick unit test that every map entry has exactly two arguments.
- *Data / migration:* None. Operators get the fix by updating the deployment checkout; the edge image is unchanged.
- *Proof:* A map-tokenizer unit test (fails on today's template); CI nginx -t for the dev and production templates; a runtime smoke test.
- *Main files:* `docker/edge-proxy.production.conf.template`, `docker/edge-entrypoint.sh`, `backend/tests/test_deployment_artifacts.py`, `.github/workflows/ci.yml`

#### ops-04 · Nightly backups stop after the first day or two
*Effort M · findings ops-backup-recovery-4*

**Why it matters.** The production backup insists on a fresh 'recovery inventory' file that nothing refreshes, so from the second or third night no new database copy is made at all, not even locally, until someone regenerates the file by hand. A farm that does not use photo screening cannot produce that file truthfully.

**How we'll fix it:**
- Add 'recovery_inventory.py capture-auto' to rebuild the inventory on every run: an object-version manifest when screening is configured, an explicit not-configured mode when it is not.
- Run it as a failure-tolerant ExecStartPre in goatfarm-backup.service.
- Never skip pg_dump: if the inventory is missing or stale, still dump, encrypt and sign a '-dbonly' backup, publish it, and exit 4 so monitoring alerts.
- Teach the freshness check and restore about -dbonly sets, and update the runbooks.
- *Data / migration:* None. Operators create /etc/goatfarm/recovery-inventory.toml once, reinstall the unit files and run one manual backup.
- *Proof:* test_infra_recovery_hardening.py: capture-auto with stubbed S3 writes the manifest atomically; backup.sh with a stale or missing inventory still produces a -dbonly dump; the freshness check handles -dbonly sets.
- *Main files:* `backend/scripts/recovery_inventory.py`, `backend/scripts/backup.sh`, `ops/systemd/goatfarm-backup.service`, `backend/scripts/check_backup_freshness.py`, `docs/backup-recovery.md`

#### security-03 · The two-factor 'break-glass' reset leaves a thief's sessions alive
*Effort S · findings be-auth-api-1, ops-backup-recovery-5*

**Why it matters.** The documented script for a lost authenticator says it signs out every session, but it only bumps a token version that the refresh endpoint never checks. A stolen, signed-in phone keeps full owner access indefinitely, now on an account with no second factor, and nothing records that the reset happened.

**How we'll fix it:**
- In the same transaction that removes the factor, revoke every live refresh session for the user and print the count.
- Write a durable auth.totp.breakglass_reset security event (user, sessions revoked, recovery codes deleted, ticket).
- Require --ticket with --apply (a short reference, never free text); exit 2 without it.
- Move shared helpers into backend/scripts/_breakglass_common.py and fix the runbook: verify identity out of band, change the password, re-enrol TOTP.
- *Data / migration:* None. If break-glass was ever run on a real deployment, have that owner change their password, which revokes every session.
- *Proof:* backend/tests/test_totp.py: a refresh cookie captured before --apply stops working; --apply without --ticket refuses and changes nothing.
- *Main files:* `backend/scripts/totp_breakglass.py`, `backend/scripts/_breakglass_common.py`, `docs/security-operations.md`, `docs/authentication.md`

#### security-07 · 'End shift' with no signal leaves the worker signed in on the shared tablet
*Effort M · findings fe-worker-offline-1*

**Why it matters.** If a worker taps 'End shift' while the tablet is offline, their 14-day refresh cookie is never revoked. The next time the tablet is online, Herdly silently signs that worker back in, so whoever picks it up is credited as them and can confirm their saved offline actions.

**How we'll fix it:**
- Store a 'pending revocation' marker before every sign-out (new lib/pending-revocation.ts); clear it only on a definitive server answer.
- At start-up with a marker, never refresh: when online, revoke the cookie with a cookie-only logout and stay signed out either way; retry on 'online' and on tab focus.
- Every sign-in handler first settles a pending revocation; after an offline End shift the tablet shows 'Sign-out will finish when the tablet is back online'.
- Server: cap PIN refresh sessions at one shift (for example 12 hours) instead of 14 days.
- *Data / migration:* Optional idempotent data revision that caps existing live PIN sessions at 12 hours.
- *Proof:* auth-context teardown tests for the marker lifecycle; a worker-layout test for the pending notice and the relaunch; a backend test for PIN session lifetime.
- *Main files:* `frontend/src/lib/pending-revocation.ts`, `frontend/src/lib/auth-context.tsx`, `frontend/src/lib/api-client.ts`, `frontend/src/app/worker/layout.tsx`, `backend/app/api/auth.py`

#### security-04 · A stolen password alone can change your password, delete your account or transfer the farm
*Effort M · findings be-auth-api-2*

**Why it matters.** On two-factor accounts, password change, account deletion and ownership transfer accept only the password. Someone who phished your password and gets a few minutes on a signed-in office PC can lock you out or take the farm without your authenticator code.

**How we'll fix it:**
- Add an optional second-factor code (TOTP or recovery code) to the three request schemas.
- When TOTP is active, a shared helper requires and verifies it (400 'Enter the code from your authenticator app.' if missing), charging the same attempt budget as disabling TOTP.
- Verify TOTP with replay protection under the row lock; verify recovery codes inside the existing password reservation; record which factor was used in the security events.
- Show the code field in the account and ownership-transfer dialogs when 2FA is on (English and Telugu); regenerate the contract and client.
- *Proof:* New backend/tests/test_totp_step_up.py over all three routes (bearer plus password alone now gets 400); frontend account-dialog TOTP tests.
- *Main files:* `backend/app/api/auth.py`, `backend/app/schemas/auth.py`, `frontend/src/components/account-dialog.tsx`, `frontend/src/app/(app)/team/components/ownership-transfer-dialog.tsx`, `frontend/src/lib/server-error-phrases.ts`

#### security-01 · A former employer can keep signing a worker out of their own farm
*Effort M · findings be-team-owner-1, x-tenancy-platform-1*

**Why it matters.** The owner-only 'reset tablet PIN' works on inactive memberships and on accounts that own or work on other farms, and every reset signs that person out of all their sessions everywhere. Repeating it keeps a former worker who now runs a rival Herdly farm permanently signed out.

**How we'll fix it:**
- Refuse a PIN reset (400) for inactive memberships and for the farm owner, and check again under the user-row lock.
- Sign out account-wide only when this farm provisioned the account and it has no other affiliation; otherwise revoke only this membership's PIN sessions with a new deps.revoke_membership_pin_sessions().
- Remove the now-unreachable exclusive-actor special case; update the docs and the English and Telugu messages.
- *Proof:* New tests in backend/tests/test_security_hardening.py: an affiliated account loses only this membership's PIN sessions; reset refused on an inactive membership; reset refused for the owner.
- *Main files:* `backend/app/api/team.py`, `backend/app/deps.py`, `docs/authentication.md`, `frontend/src/lib/i18n/en.ts`, `frontend/src/lib/i18n/te.ts`

#### security-02 · Anyone on the internet can lock your shed tablet's sign-in screen
*Effort L · findings be-auth-api-5, x-tenancy-platform-2*

**Why it matters.** The tablet's 'tap your name' list is public and throttled per farm, so about 30 requests every 5 minutes from anywhere make it fail. Workers then see only 'Something went wrong' and cannot record feeding, health events or duties.

**How we'll fix it:**
- Add a revocable tablet device credential: a tablet_devices table and POST/GET/DELETE /api/team/tablets (owner or team.manage, password session only) that sets a long-lived httpOnly cookie.
- A tablet presenting a live device cookie skips the anonymous roster limits and gets its own per-device budget; everyone else keeps today's anonymous path.
- Save the last good name list on the tablet and show it (with a 'saved list' notice) on 429, server errors or no network, so the PIN pad stays usable.
- Enrol the tablet inside 'Set up this tablet', and add a tablet list with revoke to the Team page.
- *Data / migration:* New Alembic revision creating tablet_devices; no backfill. After upgrading, run 'Set up this tablet' once on each tablet.
- *Proof:* backend/tests/test_worker_pin_auth.py: an enrolled tablet bypasses a saturated roster budget; a revoked or foreign cookie falls back; enrolment requires owner/team.manage with a password session. Frontend saved-roster tests.
- *Main files:* `backend/alembic/versions/<new>_tablet_devices.py`, `backend/app/api/auth.py`, `backend/app/api/team.py`, `backend/app/models/core.py`, `frontend/src/app/worker/login/page.tsx`

#### security-05 · Any free account can make sign-in 'busy' for every farm by toggling 2FA
*Effort M · findings be-auth-api-3, x-concurrency-G3*

**Why it matters.** Switching two-factor on and off in a loop triggers expensive recovery-code hashing outside the per-account reservation. While the loop runs, owners and workers get 'Password service is busy' at login and on tablet PINs.

**How we'll fix it:**
- Take the per-account password reservation before any hashing in TOTP confirm and recovery-code regeneration, so a duplicate gets an immediate 429.
- Cap successful activation cycles per account (for example 3 an hour).
- Stop recovery-code minting from filling the Argon2 pool: always leave a slot for logins.
- Hash recovery codes with a cheaper Argon2id profile (the OWASP minimum); existing hashes keep verifying.
- *Proof:* backend/tests/test_totp.py: concurrent confirms hash one batch; regeneration holds one reservation; minting leaves an Argon2 slot for logins.
- *Main files:* `backend/app/api/auth.py`, `backend/app/security.py`, `backend/app/core/config.py`

#### security-06 · Restricted roles can read death and sale notes the app hides everywhere else
*Effort S · findings be-animals-4, be-platform-7, x-tenancy-livestock-1*

**Why it matters.** The free-text note typed when recording a death or sale (for example 'Vet suspects PPR; carcass buried' or 'Sold to Ramesh for ₹15,000 cash') reaches roles that are denied the cause of death, the price and the buyer everywhere else: Animal Mover, Procurement Officer and Accountant.

**How we'll fix it:**
- In animal_out, hide status_notes unless the caller holds health.view (DEAD), finance.view (SOLD), both (CULLED), or health.view for anything else (fail closed).
- Add a classification test: every AnimalOut field must be listed as operational or masked, so a new field fails CI until someone classifies it.
- *Proof:* Extend the redaction tests in test_animals_extended.py and test_kidding_gaps.py; new test_animal_field_classification.py.
- *Main files:* `backend/app/api/_shared.py`, `backend/tests/test_animal_field_classification.py`, `backend/tests/test_animals_extended.py`

#### platform-01 · After about 1,000 saves in a week, an account cannot save anything for up to 7 days
*Effort M · findings x-performance-G1*

**Why it matters.** The store that prevents double saves also acts as a per-account quota: after about 1,000 saves in 7 days on a farm, every further save (weights, sales, kiddings, health, feed, duties) is refused, and the message offers nothing to clear. One monthly weighing of a 1,000-goat herd hits it, and the production compose file does not pass the setting needed to raise it.

**How we'll fix it:**
- Keep the 7-day replay retention, but stop using it as a quota.
- Add an hourly rate guard on new claims only (default 2,000 an hour), and raise the open-record backstop from 1,000 to 50,000.
- Answer both limits with 429 plus Retry-After, so the web app says 'wait a few minutes' and the tablet keeps duties pending and backs off.
- Count with one bounded query on a new (farm_id, actor_id, created_at) index, and forward the settings in docker-compose.production.yml.
- *Data / migration:* One Alembic revision that only builds the index CONCURRENTLY; no backfill.
- *Proof:* New backend/tests/test_idempotency_throughput.py: 2,500 records still allow saves; the hourly cap returns 429 with Retry-After; the backstop returns 429.
- *Main files:* `backend/app/services/idempotency.py`, `backend/app/models/idempotency.py`, `backend/app/core/config.py`, `backend/alembic/versions/<new>_idempotency_actor_claim_index.py`, `docker-compose.production.yml`

#### screening-01 · A busy photo day or a slow worker permanently deletes unscreened photos
*Effort L · findings be-screening-pipeline-1*

**Why it matters.** If the farm takes more photos in a day than the AI budget covers (about 57 pen photos at default settings), or the screening worker falls more than about 75 minutes behind, the waiting photos are deleted from storage and labelled 'upload never arrived'. Those goats are never screened, and nobody is told.

**How we'll fix it:**
- Always ingest uploads (check, normalise, store the derivative, delete the raw file) whatever the farm's AI budget; the budget applies only at the first AI call.
- When the budget runs out before any screening ran, put the photo back to PENDING until the farm's next local day and refund the attempt.
- Delete the age-only 'never arrived' sweep; mark a photo 'never arrived' only when storage confirms the object is missing.
- Keep uploaded PENDING photos claimable at any age, and work through each farm's backlog in order.
- *Data / migration:* No schema change. Photos already purged cannot be recovered; ship a read-only ops query listing past 'never arrived' rows so the owner knows which goats to re-photograph.
- *Proof:* New cases in backend/tests/test_screening.py: an over-budget upload is ingested and waits for the next local day; a backlogged upload older than the form horizon is still screened; 'never arrived' only after a storage miss.
- *Main files:* `backend/app/services/screening/pipeline.py`, `backend/app/services/screening/raw_cleanup.py`, `backend/app/worker/__init__.py`, `backend/app/core/config.py`, `docs/screening.md`

## P1: fix in the next few weeks

| ID | Problem | Fix | Effort |
|---|---|---|---|
| feeding-04 | On weaning day (day 60), kids' weights get averaged into the doe's ration, nearly halving it at peak demand (1.6 to 0.85 kg/day). Late-weaned kids get lactating-doe feed, not creep. | Ship with feeding-01: average weights per feeding-plan line using the same rule that classifies animals, so creep kids never set the doe's ration. Kids still with their dam in Recovery stay on creep ('61+ d', 0.3 kg, 'weaning overdue' note). | S |
| feeding-05 | Every ingredient has an uneditable 100 kg reorder level: new farms get daily 'Reorder Groundnut haulms' duties and SMS for an unused ingredient; other alerts are noise or too late. | Add a PATCH endpoint and inventory-page action to edit or turn off each reorder level. Seed defaults: no alert for green fodder or unused ingredients, 10 kg minerals/salt, else 100 kg; migrate still-seeded rows; page uses backend's low-stock flag. | M |
| health-05 | Pens where over 250 animals still need a round's dose cannot be recorded, so FMD, PPR, ET+HS or deworming rounds stay overdue forever or get skipped, losing coverage records. | Herd-round previews opting in ('allow_partial') return the first 250 uncovered animals, a 'more remain' flag and count, not an error. Recorded animals drop out, so the dialog stays open for the next chunk. Non-round events keep the 250 cap. | M |
| health-06 | Combined vaccines are mis-credited: quarantine ET+Tetanus leaves Tetanus falsely OVERDUE on bought goats, and a Telugu or dash disease name closes pre-kidding ET+TT after only ET, skipping the tetanus prompt. | New append-only table records each vaccine component an event covers (backfilled); schedules read it. Unrecognized disease text (e.g. Telugu) covers only the chosen component and is rejected on combined ET+TT duties. Add per-component form checkboxes; ship with health-12. | L |
| health-07 | Goat schedules show false OVERDUE rows (kid-only drench, Johne's, Anthrax, Black Quarter on adults; deworming on newborns), teaching owners to ignore OVERDUE, while duplicate or underage doses hide real gaps. | Via a vet-approved migration, give vaccine templates a tier (core/conditional/advisory), maximum age and event type (drench = treatment); deworming starts at 2 months. Conditional/advisory rows never go OVERDUE; too-early, too-close or duplicate doses don't complete courses; add NOT_APPLICABLE status. | L |
| health-08 | January/June deworming misses the post-monsoon worm peak, speeds drug resistance in the dry season and means May vaccinations hit wormy goats; quarantine PPR comes 6 days after deworming (CIRG: 15+). | With vet sign-off, move herd deworming to April and October decision rounds (FEC/FAMACHA-guided) from 2027, without backfilling. Warn (not block) when vaccination follows deworming by under 15 days. New batches get quarantine v2: deworm day 2, PPR day 17. | M |
| health-09 | An owner history correction moving a bought goat out of quarantine strands its quarantine duties: they can't be completed or skipped and stay overdue until the goat leaves the farm. | Count only active animals in quarantine as occupancy; when none remain, auto-skip the batch's pending duties (system reason) and reopen them on re-entry. Manual skips use the same test under a batch lock. A dry-run-first command repairs stranded batches. | M |
| breeding-02 | Late-entered services by a buck since sold, culled or dead are refused and he's hidden from the picker, so pregnancies go unrecorded or get the wrong sire, misleading inbreeding checks. | Judge a buck's herd status on the service date: active, or left strictly after it (sale-day services stay refused); departed bucks are blocked only by holds placed by then. Pickers take an as_of date and label departed bucks. | M |
| breeding-03 | A same-heat re-cover counts as a second failed heat, so one missed heat flags a doe for culling, blocks managers from serving her, and makes conception rates look worse. | Treat services under 18 days apart as one heat: a helper groups them for cycle numbering and the cull flag (recomputed both ways); conception KPIs drop the superseded failed cover. A data migration repairs cycle numbers and clears wrong flags. | M |
| breeding-04 | Wrong scan results are permanent: a doe wrongly called empty gets no pre-kidding vaccines or kidding watch and edges toward culling; a false pregnancy leaves her stuck in pregnancy pens. | Owner-only 'Correct result' action (pregnant, not pregnant, entered in error) with reason and evidence date: re-pens the doe, updates duties and the cull flag, and writes an append-only audit row. Scans gain 'Inconclusive, recheck' and require an explicit choice. | L |
| breeding-05 | For a pregnancy past 200 days, the loss and scan forms default to today, always rejected with a vague error; the doe stays in pregnancy pens and can't be rebred. | Both dialogs default to, and cap at, the earlier of today and breeding + 200 days, with inline errors naming the limit and a hint sending false pregnancies to breeding-04's correction. A test keeps frontend and backend limits in sync. | S |
| animals-02 | One goat can be registered twice when tags differ only in capitals ('osm-12'/'OSM-12') or a hidden pasted character; weights, treatments, withdrawal periods or sales can land on the wrong record. | Phase A: normalise tags on entry and in search, reject invisible characters (Telugu/Urdu joiners still allowed), compare tags case-insensitively in every duplicate check. Phase B, after animals-03: a migration that refuses to run while clashes remain adds case-insensitive unique indexes. | M |
| animals-03 | Tags and birth dates can never be corrected: records stay keyed to temporary codes like G-7KP2D, not the real ear tag, and birth-date typos permanently skew breeding and sale timing. | Add a 'Correct identity' action for tag, name, breed and birth date, logging old/new value, reason and actor in an append-only history. Birth dates: owner-only, checked against recorded events. Generated tags get a 'Temporary tag' badge; search finds former tags. | L |
| animals-04 | A clerk with a purchases-only custom role finds 'Create animal stubs' pre-ticked, so every save fails with a generic denial and they conclude purchases can't be recorded at all. | Default the checkbox on only for users who can create animals; otherwise disable it with an explanatory hint and force create_animals=false. Map the backend's exact permission-denied message (pinned by a test) to a specific English/Telugu sentence. | S |
| duties-02 | Offline tablet work is dated the day it syncs, so weaning moves, re-breed reminders, quarantine releases and repeat-duty dates shift late, and managers see wrong completion times. | The tablet sends performed_at (time recorded) with complete and skip. The server accepts it within 7 days and not before the due date, else falls back to now, and dates completion, movement, re-breed and next-repeat from it. Backend ships first. | M |
| duties-03 | Managers can create duties but not assign them, so each one silently becomes an owner-only to-do: it vanishes from their list and no worker sees it unless you reassign it. | Add GET /api/tasks/assignees for duty creators (names and roles, no emails) so the New-duty form always shows role/worker pickers, preselecting the category's role. Non-owners must assign someone who can complete duties; a data migration returns hidden duties to their creators. | M |
| duties-04 | A mistaken repeating duty can never be stopped: completing or skipping spawns the next one, ignoring it sends a paid overdue SMS daily, and it blocks deleting its role. | Phase A: an 'End series…' action (POST /api/tasks/{id}/end-series, reason required) marks every pending occurrence of a manual repeating duty skipped and spawns none. Phase B, shippable separately: PATCH to edit title, due date, assignee or interval (recurrence can't be toggled). | L |
| duties-05 | Tablet vaccination, deworming, scan and kidding duties offer a 'Done' the server always refuses, showing 'Saved' offline; no health record or withdrawal period exists, so animals could be sold mid-withdrawal. | Add a requires_form flag, computed by the server's completion rule. On the tablet those duties show 'Open form' as the main button, or a 'form unavailable' hint, with no Done or Skip; completions are refused before reaching the offline queue. | M |
| duties-06 | Scan or kidding duties opened from the tablet leave the vet stuck in the manager app with no way back; Logout opens email login, which PIN-only workers can't use. | Breeding and kidding pages honour the returnTo parameter (checked with permittedAppPath, as the health page does), returning after saving or dismissing the record the duty opened, with a back link meanwhile. On a pinned tablet, Logout goes to /worker/login. | M |
| duties-07 | A job sent back by the verifier ('Trough still dirty') returns to the cleaner's tablet looking new, with no reason shown, so they tap Done again without fixing it. | Tablet duty cards show a prominent warning callout with the verifier's note and a 'Sent back' badge on rejected pending duties; the offline snapshot stores the note and the offline page displays it. Uses the existing verification_note; no API change. | S |
| duties-08 | The monthly weighing duty goes to the Animal Mover, who can't record weights, so it's ticked done with none saved, leaving breeding readiness, sale suggestions and daily gain blank. | Grant animals.weight to the Animal Mover preset and, via a data migration, to every active Mover role, customised ones included; declare it WEIGHING's required permission so the existing invariant test enforces it. Ship before the December weigh day. | S |
| duties-09 | After reconnecting, duties finished offline can reappear as to-do; re-tapping one shows a red 'Task is not pending' error, files a 'needs review' receipt, and may duplicate the work. | Reload the board after the offline queue finishes sending, never before (disable refetch-on-reconnect), and after a definitive server refusal. Each card shows its queue state ('Saved on tablet', 'Needs review', or sent, shown as done) with actions disabled. | M |
| duties-10 | The tablet's 'Saved duties' panel shows only the latest 20 entries, hiding older unconfirmed drafts and rejected actions; drafts never send, and those duties stay overdue and locked. | List every pending and needs-review record first, with its action buttons, then the newest 20 accepted receipts plus a 'Show all accepted' toggle. Open the panel automatically while review items exist. Ship with duties-11 (same file). | S |
| duties-11 | Workers must confirm offline drafts before sending, but the list only says 'Duty 4821' (no name, due date, done/skipped), so they confirm blind and may sign for someone else's skip. | Store a device-only label (title, due date, done/skipped, animal tag) and origin (board or offline draft) with each saved action. Receipts show 'Completed/Skipped: <title>', due date, recorded time, and a 'Recorded without sign-in' badge for offline drafts. Depends on duties-12. | M |
| duties-12 | After updates, the tablet's offline sign-in and saved-shift pages keep running the setup-day version: offline fixes never arrive, and Telugu text changes can break them ('Language could not load'). | Register the service worker (offline engine) as /sw.js?build=<id>, so each deployment's new URL forces a reinstall that re-caches all /worker pages. Backup: a navigation to a new build also refreshes the sibling worker pages. Ship before other tablet fixes. | M |
| planning-03 | Farm-record calibration treats pre-2026 Bakrid prices as ordinary, inflating the base meat price (e.g. ₹470 vs ₹400/kg); projections add the premium again, overstating loan-file NPV/DSCR (~₹1 lakh in testing). | Add observed India Bakrid dates for 2019-2025 behind one date lookup, so calibration strips the festival premium from those sales. Warn and skip the seasonal fit for uncovered years; after planning-02, strip it only from festival-eligible animals. | S |
| planning-04 | Males held for Bakrid eat an extra month's ration but sell at last month's weight, understating the default 2-month hold's benefit by ~24% (₹26k NPV), steering the optimizer against holding. | In the engine, age held males before the festival-month sale, so they are priced at their sale-month age, the same rule graduation uses. Step-0 event sales keep the start-of-month convention. Bump MODEL_VERSION; update affected golden test values. | S |
| planning-05 | Blank NLM unit fields make optimization runs fail outright. Declaring a 100-doe unit while modelling 50 does still books the ₹10 lakh grant: −₹8.56 lakh NPV shows as +₹0.38 lakh. | The optimizer fills blank unit fields from the baseline herd. Grant instalments due before modelled does and bucks reach the unit are not booked; warn 'unit not established' and mark optimizer candidates infeasible. Invalid candidates are skipped and counted. | M |
| planning-06 | When targets draw on the same kids, the Planner's gap-closing buys does for each separately: 240 instead of ~134 (~₹10 lakh of unneeded stock), plus useless does for unfillable targets. | Tag each round's doe purchases with the target that requested them; roll back those whose target didn't improve. After converging, binary-search each month's count down, earliest first, keeping met targets met; cap passes and charge them to the run budget. | M |
| planning-07 | The backward plan's to-do list gets dates wrong, e.g. 'buy by Oct 2027' (Feb 2028 still works) and 'breed in Feb 2028' for does already pregnant since November. | Show a purchase window ('buy between X and Y') instead of the unfillable claim; date breeding and births from the purchased cohort or engine-projected births; flag a missed deadline only for unfilled, genuinely late targets. Actions gain end dates. | M |
| planning-08 | In the Simulation editor, choosing 90-day weaning or semi-intensive growth changes nothing, so projections are ₹3.4-6.7 lakh more optimistic than the chosen policy, and saved scenarios record mismatched settings. | Make each select update what it drives: weaning sets lactation months (60→2, 90→3) unless customised; growth regime swaps in that regime's scaled weight curve (served by the breeds endpoint), confirming before overwriting calibrated or hand-edited tables. Backend warns on mismatches. | M |
| planning-09 | After 'Use current herd', a 120-doe farm's projection silently sells every replacement doeling until about 48 does remain (preset cap: 50), and Planner targets are judged against a shrinking herd. | Both 'Use current herd' buttons raise the breeding-doe cap to at least the real doe count, leaving an unlimited (0) cap alone. Runs and backward plans warn when the cap is below the starting flock; the Planner shows the cap. | S |
| planning-10 | Ops Simulation treats a starting Recovery doe with kids as kid-less: she is served around day 40 while nursing, so service, kidding, pen and feed dates run ~6 weeks early. | Add a validated 'Dam' select for starting kids. A linked dam's kidding date comes from her days in Recovery, so day-60 weaning and re-breeding apply; only dams with no linked kids get the 14-day postpartum clock. Warn on unlinked kids. | M |
| planning-11 | The projection's ration has about a third of the feeding plan's concentrate (₹6.4 vs ₹13.8/day per growing male), so feed bill, break-even, fodder acres and the DPR misstate real feeding. | Move feed recipes into one ORM-free catalogue shared by seeding and simulation; map each engine class to its feeding-plan recipe to derive concentrate and green-fodder shares (saved scenarios unchanged). Add a ±10% reconciliation test; re-baseline (reference NPV falls). | L |
| planning-12 | 'Calibrate from farm' runs heavy work on the server's main loop, stalling every farm's dashboards, worker-tablet sync and logins (0.1-0.4 s per call); about ten calls a second saturate it. | Split calibration into an upfront database fetch (plain tuples) and a pure calculation. The endpoint fetches, ends its transaction, then runs the calculation off the main loop under the same admission limits and CPU budget as simulation runs. | M |
| planning-13 | The optimization table hides Bakrid hold and repeat-breeder cull settings and drops alternatives differing only in them (3 of 4 missing), so copying visible settings won't give the shown NPV. | Add both settings to the key that tells candidates apart, so alternatives aren't hidden as duplicates or mislabelled baseline. Add 'Bakrid hold (months)' and 'Repeat-breeder cull (services)' columns highlighting changes from baseline; state both in the recommendation text. | S |
| frontend-02 | Server refusals become a generic 'refresh and try again', hiding actionable reasons such as 'sale blocked: medicine withdrawal until {date}'. (Plan pending.) | Show the server's detail with the localized message; add specific codes and keys for withdrawal, movement and quarantine holds and for blocked owner deletion (English and Telugu). | — |
| frontend-03 | Core Telugu terms are wrong or inconsistent: bucket as పెంట (dung heap), herd as మందం (thickness), heat as a non-word, withdrawal as an English loanword. (Plan pending.) | Adopt one glossary (దొడ్డి for pen, మంద for herd, ఎద for heat, 'మందు అవశేష కాలం' for withdrawal), apply it across te.ts and the enum labels, and pin it with tests. | — |
| frontend-04 | Translated quarantine duty titles drop the batch number in both languages, so workers cannot tell batches apart. (Plan pending.) | Add [Batch #{batch_id}] to all 11 quarantine templates in en and te (or render a batch chip), and extend task-title tests. | — |
| frontend-05 | The whole sidebar disappears for users with a larger default font size, because the mobile check uses px while Tailwind uses rem. (Plan pending.) | Write useIsMobile's query in rem (width < 48rem) to match Tailwind's md breakpoint, and add a real-browser regression at a 20px default font. | — |
| ops-05 | The CodeQL security gate can find a serious problem and still pass, because it reads rule severities only from the driver, not CodeQL's rule packs. | Resolve rules as SARIF 2.1.0 defines (driver plus extensions via toolComponent index) and fail closed when a rule cannot be resolved. | M |
| ops-06 | When the backup signing key expires, every backup ever made becomes unrestorable and the backup monitor turns red. | Judge signatures by when they were made (an expired key is not an expired signature) in one shared helper; warn before the key expires; document key rotation. | M |
| ops-07 | Anyone with push access (for example a stolen token) can tag any commit and publish a release that passes the documented signature check. | Move build, scan, publish and sign into a reusable workflow on main that the tag workflow calls, and make tag and branch rulesets mandatory. | M |
| ops-08 | During a release, scanners downloaded at build time run next to the publish and signing credentials. | Split the release into jobs by privilege (preflight, build, scan, publish, sign) that pass only image digests between them. | M |
| ops-19 | With current node_exporter the 'no recent backup' alarm is permanently on, so owners learn to mute it and miss a real failure. | Publish a backup-freshness heartbeat gauge and alert on it, keep a label-agnostic file-age backstop, and split the rule so a heartbeat fault cannot mask the RPO alert. | S |
| security-08 | Someone with your password can keep guessing your 6-digit authenticator code at 5 tries per 5 minutes, about a 1-in-8 chance a month, with no warning. | Add a durable consecutive-failure counter with backoff, a hard cap and a lockout security event on every route that checks a code. | M |
| security-09 | On IPv6 (common on VPS hosts and Indian mobile networks) one attacker looks like millions of addresses and bypasses every per-IP sign-in limit. | Key every per-IP limit and the edge flood limit on the IPv6 /64 (configurable), and map IPv4-mapped addresses to IPv4. | M |
| security-10 | If the tablet's storage has a problem, 'End shift' shows a confusing error and does not sign the worker out. | Never make End shift depend on reading the outbox: show an 'unknown count' confirmation, then sign out. | S |
| security-11 | A brief network drop right after sign-in or reload logs out other tabs, discards the double-save protection keys and deletes the worker's offline shift. | Treat a transient farm-list failure as 'signed in, farms unavailable' and retry, instead of tearing the session down. | M |
| security-12 | On slow rural connections, a session renewal over 10 seconds soon logs the user out of every tab, deletes the offline duty list and raises a false 'stolen session' alarm. | Keep the renewal alive under the cookie lock for up to 20 seconds, re-present once inside a 30-second server grace window, and never lose a late Set-Cookie. | M |
| security-13 | Deactivating workers does not revoke their tablet PIN sessions, so a stolen tablet starts working again under their names after reactivation. | On deactivation, revoke that membership's PIN sessions (with security-01's helper) and record it in the audit event. | S |
| security-14 | An accountant who cannot see health records can still read which animal got which medicine, or which disease was suspected, in ledger notes. | Hide the notes on health-sourced ledger rows from users without health.view; keep amount, date, category and tag. | S |
| security-15 | If the owner forgets their password, the login screen says to contact the operator, but the operator has no safe, supported way to reset it. | Ship a dry-run-by-default password break-glass script (ticket required, strong temporary password, every session revoked, security event) with a runbook, and update the login text. | M |
| screening-02 | After a few hours of AI or storage outage, failed photos count as 'in progress' forever; once about 250 pile up, the farm can never upload photos again. | Count only claimable work toward the 250 cap through one shared rule, add an operator recovery path, and alert after an outage. | S |
| screening-03 | Opening a photo, or saving a vet review, while the AI is processing it spins for a minute, then errors and loses the vet's decision. | Read with FOR KEY SHARE so detail, review and history no longer wait behind the worker's processing lock. | S |
| screening-04 | An empty or refused AI answer (for example on a graphic lesion photo) fails the whole photo and discards earlier findings, including a flagged disease. | Treat empty, refused or list-shaped replies as ordinary provider errors so the fallback providers run. | S |
| screening-05 | If the follow-up AI check confirms only one of two problems, the other disappears from the vet's list; plural body-part words go to the wrong specialist. | A specialist may refine but never erase a first-pass observation; unconfirmed ones stay for vet review; route synonyms such as eyes, feet and teats correctly. | M |
| screening-06 | A photo taken in one pen but uploaded after opening another pen is filed under the wrong pen, sending the vet to the wrong animals. | Bind each pending photo to the pen it was taken in, and block leaving the pen until the photo is uploaded or discarded. | S |
| screening-07 | Every walkthrough failure shows the same 'Could not start the walkthrough' message, and a dead walkthrough blocks further photos. | Give each failure its own message, and recover automatically by retrying once in a fresh walkthrough. | M |
| screening-08 | On weak shed signal, full-size 4–6 MB photos miss the 60-second upload limit, and every retry uses one of the walkthrough's 100 photo slots. | Shrink photos on the device (JPEG, longest edge 2048 px or less, which also strips GPS data), size the timeout to the file, and retry on the same upload form. | M |
| platform-02 | After a hard crash or power cut, the restarted API refuses to start for up to about two hours because the old single-instance lease is still held. | Hold the lease on a dedicated keep-alive connection (TCP timeouts drop a dead holder in about a minute), retry with diagnostics, allow guarded stale-holder takeover, and add a runbook. | M |
| platform-03 | The nightly retention sweep restarts from the first farm after every API restart, so on larger deployments some farms are never cleaned up. | Persist the sweep cursor in maintenance_progress, run pages until a full pass completes, and alert when a pass is overdue. | M |
| platform-04 | Unhandled database errors write the values being saved into logs: worker notes, phone numbers, clinical text, even password hashes. | Set hide_parameters=True on every engine and add a redaction filter for database error detail on the root and uvicorn log handlers. | S |
| platform-05 | The farm owner can never receive an SMS: not for suspected PPR, confirmed screening findings, a full kidding pen, feed running out, or the morning digest. | Allow owner rows in notification_recipients, use one deliverable-recipient rule for every send path, and add a 'My SMS alerts' form. | L |
| platform-06 | 'Duties overdue' and 'order feed' SMS can repeat hourly (about 40 a day with three supervisors), burning the SMS quota. | Send them at most once per recipient per farm-local day, and give clinical alerts their own daily cap. | S |
| platform-07 | Several breaking API changes pass the CI compatibility gate, risking cached tablets replaying writes against a newer backend. | Treat a missing type or enum as unconstrained, and compare plain schemas against anyOf/oneOf branches by type. | M |
| finance-01 | Insurance policies you do not renew stay 'Active' forever, show '200d overdue' on every dashboard load, and cannot be closed. | Add an audited lapse action (reason, effective date), gap-aware late renewal, claim checks against paid cover, and renewal duties that close themselves when the register changes. | L |
| finance-02 | A claim recorded after the renewal date (for example when the post-mortem report arrives) is rejected, with no field to fix. | Make the claim date the date of loss: a required 'Date of loss' field bounded by the cover period, validated by the server against the cover rather than today. | M |
| finance-03 | Insurance premiums count in expenses but never appear in the ledger, so a month's ledger does not add up and premiums get entered twice. | Book each premium as a source-linked INSURANCE ledger row, with audited premium correction and policy void through the existing correction flow. | L |
| finance-04 | The dashboard's 'Recent weights' query scans other farms' weight history, so it slows as the platform grows (up to several seconds). | Filter by farm_id and add a tenant-prefixed (farm_id, date, id) index built CONCURRENTLY. | M |
| finance-05 | Choosing 'Animal sale' or 'Purchase' in New transaction is always rejected with a generic error; nothing says sales belong on the animal record. | Publish the manual-entry categories in the contract, offer only those in the form, and point users to the sale and purchase workflows. | M |
| finance-06 | Correcting a system-generated ledger row (for example a health treatment) lets you edit fields the server will refuse, then fails with 'refresh and try again'. | Return each row's locked_fields from the server's correction policy and disable those fields in the dialog. | M |
| finance-07 | The owner console disagrees with each farm's dashboard: verified duties vanish from 'Today', dead animals count as 'on hold', routine photo reviews count as flags. | Move the shared definitions (held animals, actionable duties, completed statuses, screening flags) into one service used by both screens. | M |
| quality-01 | The frontend mutation gate counts only errors named AssertionError, so mutants killed by jest-dom or Testing Library checks fail CI as infrastructure errors. (Plan pending.) | Record a per-error assertion flag in vitest_receipt.mjs (AssertionError, Vitest matcher context, TestingLibraryElementError) and classify on it in both report checkers. | — |
| quality-02 | Backup to restore is only tested against mock pg_dump/pg_restore/psql; CI never restores a real archive. (Plan pending.) | Add a CI step: migrate a throwaway database, seed representative rows, back up with the real tools, restore into an empty database and compare. | — |

## P2 and P3: schedule normally

| Workstream | P2 | P3 | Examples |
|---|---:|---:|---|
| Feeding and nutrition | 2 | 1 | Feed mixes, unpriced restocks and ration-setting changes leave no record, so feed stock cannot be reconciled…; Feeding inventory, recipes and dispensing logs show raw codes (ROUGHAGE_WET, LACTATING_60_40) instead of name… |
| Health calendar and quarantine | 7 | 1 | Shorten the hoof-care interval for stall-fed goats and add a monsoon foot check; Compute the cadence backfill floor in the farm's local calendar; Accept parasite names as the target of a Deworming-programme event |
| Breeding and kidding | 4 | 0 | Derive a kid's breed from both parents; Reserve typed kid tags before generating automatic tags; Base the inbreeding check on computed relatedness and document it |
| Animal records and lifecycle | 10 | 2 | Sale safety checks can be bypassed: backdating a sale into an already-cleared hold, 'culling' with a buyer an…; Any male under 8 months is refused as SOLD, forcing breeding-stock and weaner sales to be recorded as culls w…; Sold and dead animals keep 'ageing': age and days-in-pen are counted to today instead of the exit date |
| Duties and worker operations | 3 | 1 | Store only the worker and farm scope in offline drafts, not the whole shift snapshot; Ask the browser to protect the tablet's saved work from storage eviction, and warn when it doesn't; Make tablet Skip a deliberate two-step action with picture reason chips |
| Planning and Bakrid | 12 | 13 | Charge simulation and planner CPU for fixed per-pass work; Stop flagging fresh ad-hoc results as stale when the server tidies the inputs; Start the Monte Carlo yearly price process from its long-run spread |
| Photo screening | 9 | 6 | Show the bucket (pen) on every screened photo and add the documented bucket filter; Strip comment text from the sanitised derivative and per-goat crops; Send the alert only when a finding moves into its alert state, and add an explicit 'Save note' |
| Auth, sessions and permissions | 14 | 3 | Record every successful password, 2FA and registration sign-in in the security ledger; Limit account-data exports per user so their permanent audit rows cannot be looped; Answer cookieless /refresh with a plain 401 that never touches the throttle ledgers |
| Backend platform | 6 | 4 | Take SMS fan-out off the clinical request path: wake the outbox loop instead of awaiting provider I/O, and gi…; Make digest readiness and alert delivery tolerant of an unrecognised farm timezone; Pass digest duty titles through sms_safe_text (moved to a neutral module) |
| Finance and dashboard | 5 | 2 | Value mixed (ready) feed in the feed-stock memo; Count unvalued deaths and give the right reason in the mortality memo; Show 'requires access' instead of 0 or blank for withheld dashboard and report figures |
| Deployment, backups and CI | 18 | 8 | Compress API JSON at the nginx edge, except auth responses; Alert for each backup timer, including when both are stopped; Add baseline alerts for disk, memory, TLS expiry, 5xx, auth abuse, worker and exporter health, plus a dead-ma… |
| Frontend UX, a11y and Telugu *(plans pending)* | 11 | 11 | Error and success toasts look the same because the toast library's CSS overrides the status colours; Form-control borders are too faint (1.3-1.6:1 contrast), so unchecked checkboxes are nearly invisible; Telugu text has grammar and spelling errors: non-words, human grammar for animals, 'insurance' misspelled, wr… |
| Tests and tooling *(plans pending)* | 5 | 1 | The backend mutation gate never targets the changed code (always the first 25 sites of the alphabetically fir…; The farm-switch guard on write continuations is untested at 24 call sites in 7 modules; Two adversarial tests labelled DEFENDED cannot fail |

## Order of work

The order below suits one developer: you, possibly with Claude doing the implementation and you reviewing. It puts farm safety first, then the production launch. Waves 4 and 5 can run alongside waves 1–3 if you plan to go live on a server soon.

At the planners' estimates (S ≈ 0.5 day, M ≈ 2 days, L ≈ 5 days), the 26 P0 items add up to about **60 developer-days**. That is less if Claude writes the code and the tests and you review each change.

| Wave | Goal | Clusters | Rough effort | Exit check before moving on |
|---|---|---|---|---|
| **0 · This week (no code)** | Protect the animals while the fixes are built | Farm actions in §8: ration premix with the vet, buck pen, colostrum within the hour, proper quarantine, platform scale | — | Vet has signed off the male premix; bucks are housed separately |
| **1 · Safe to feed** | The feeding plan gives each class what it needs | feeding-01 → feeding-02 and feeding-04 (P1; ships with feeding-01); feeding-03 | ~6–7 days | Plan lines show dry matter (DM) as % of body weight; weighing never lowers a ration below need; male recipes test at Ca:P of at least 2:1; lab result received |
| **2 · A health calendar you can trust** | No herd round silently skipped; kids protected | health-01 → health-02 → health-03; health-04; health-05 (P1, the 250-animal cap); frontend-01 and frontend-04 (Telugu duty wording and batch numbers) | ~12–13 days | A doe tagged "NZB-2026-…" no longer suppresses FMD; quarantine arrivals stay out of herd rounds; a July-born kid gets ET at 6 and 10 weeks; a native speaker has signed off the Telugu |
| **3 · Records that match reality** | Bought-pregnant does, imported herds and cleaning schedules work | breeding-02 (P1) and breeding-09 (P2) → breeding-01; animals-01; duties-01 | ~11–12 days | A doe bought pregnant can kid in the app; importing your existing goats creates no fresh quarantine; a daily scrub happens daily |
| **4 · Production starts and stays up** | The documented server install works, and backups keep running | ops-02, ops-03, ops-01, ops-04, platform-01; then ops-06, ops-19, platform-02 (P1); quality-02 (real restore drill) | ~12 days | CI boots the production stack (`nginx -t` plus a smoke test); a CI job passes under the split database roles; a real backup restores into an empty database |
| **5 · Account and tablet security** | No session survives break-glass or an offline End shift; tablets can't be locked out | security-03, security-07, security-04, security-01 → security-13 (P1), security-02, security-05, security-06; then security-08 (needs security-03 and -04) and security-09 (P1) | ~18 days | Probe tests from the audit now fail as expected: a stolen cookie after break-glass is dead, a relaunch after an offline End shift stays signed out, a password alone cannot transfer the farm |
| **6 · Planning numbers you can take to a bank** | Bakrid and the premium apply to the right months and the right animals | planning-15 (P2) → planning-01; planning-04 (P1) and planning-17 (P2) → planning-02; then research change 15 (price the model on what the farm actually does) | ~12 days, plus research change 15 | A November-2026 plan prices Bakrid in May 2027, May 2028 and April 2029, and only for males at least 12 months old; regenerate the DPR |
| **7 · Photo screening, if you use it** | No uploaded photo is lost | screening-01 → screening-02; screening-04 → screening-05; screening-06 → screening-07 and screening-08; screening-03 | ~13 days | A 100-photo morning on the default budget loses nothing; a 4 MB photo uploads on a weak signal |

**Then:** work through the remaining P1 items over the next month, and schedule P2/P3 alongside the research-driven features. The highest-value features are:

- the KPI layer (kg sold per doe, kids weaned, feed ₹ per kg);
- weigh-and-score sessions on the tablet;
- 6-week joining batches with a buck pen;
- targeted deworming;
- age-triggered kid duties;
- a Qurbani cohort;
- weight-based selling in place of the hard 8-month sale block.

**Before starting wave 1:** re-run the independent review pass on the fix plans. It did not run because of the usage limit (§5). It costs about 25 agent runs and about an hour. Alternatively, review each plan as its wave is implemented: Claude re-reads the code, writes failing tests first, then fixes.
