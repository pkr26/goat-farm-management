# Herdly audit, research validation and fix plan — 24 November 2026

This report covers four pieces of work done at the same time:

1. A full audit of the code: backend, frontend, shared API contract, operations and tests.
2. A check of the husbandry research built into the app, against Indian and international meat-goat best practice.
3. Lessons from how leading Australian and New Zealand meat sheep and goat farms operate.
4. A plan to fix everything that was found, written against the code. Its independent review pass is still to run; see §5.

Supporting documents in this folder:

- [fix-plan.md](fix-plan.md): every P0 fix in detail (why it matters, steps, data migration, tests, files), the full P1 table, and the P2/P3 summary.
- [research-validation.md](research-validation.md): the full research verdict, the 15 most valuable changes, KPI targets, the joining and kidding calendar, and what to confirm locally.
- [operations-playbook.md](operations-playbook.md): lessons from Australian and New Zealand operations, a now/next/later roadmap, and what not to copy.

Raw evidence stays on this machine only, under `audit_reports/2026-11-24/` (git ignores that folder):

- every finding, with its verifier reasoning;
- the complete fix plan, covering every planned cluster;
- item-by-item research tables, with sources.

---

## 1. Summary

**Bottom line.** Herdly is engineered to a high standard, in several places better than most commercial SaaS:

- tenant isolation;
- authentication;
- offline safety on the worker tablet;
- concurrency;
- supply chain;
- tests.

Two things stand between it and safe daily use on your farm:

1. **The farm logic.** Several rules built on your (mostly correct) research would underfeed animals, miss vaccinations, mis-time Bakrid, and stop you recording real events.
2. **The production server setup.** The documented production stack cannot start as written.

Nothing is critical, and nothing exposes one farm's data to another. There are 26 must-fix (P0) items: 25 have detailed plans, and one (the Telugu duty wording) has its fix steps but its full plan is still pending.

| Area | Verdict | What decides it |
|---|---|---|
| Tenant isolation and access control | 🟢 Strong | Two sweeps of every route found no cross-farm path |
| Code quality and tests | 🟢 Strong | About 8,450 backend and 5,650 frontend tests; strict types. Local failures come only from this Mac's setup |
| Offline worker tablet | 🟡 Good, with gaps | Saves are safe. Gaps: shared-tablet identity after an offline End shift, and some Telugu wording |
| Feeding, health and breeding logic | 🔴 Fix before relying on it | Weighed pens are underfed; urinary-stone-prone male rations; herd rounds can vanish; kids get no age-based duties; bought-pregnant does can't kid in the app |
| Planning and simulation | 🟠 Fix before showing it to a bank | Bakrid months are stuck on an August-2026 start, and the premium is applied to under-age males |
| Production deployment and backups | 🔴 Blocked | nginx config and config-guard stop start-up; database role grants are missing; nightly backups stall after a day or two |
| Your husbandry research | 🟡 55/100 | The breed biology is right (it alone would score in the 80s); mating control, dry-matter feeding, kid survival and KPIs need work |

**The most important fixes, in plain words** (all P0; details in §5.1):

1. **Feed on dry matter.** Weighing a pen currently cuts its feed to 50–70% of need. Also make editing a ration explicit, so one row can't rewrite the whole pen (feeding-01, feeding-02).
2. **Make male rations safe against urinary stones.** Add limestone, salt and ammonium chloride, and drop rice bran, after vet sign-off (feeding-03).
3. **Make herd vaccination and deworming rounds reliable.** No silent skips; keep quarantine stock out of them; add a full kid-health schedule (health-01 to health-04).
4. **Record reality.** Pregnancies from outside bucks or before purchase, goats you already own, and cleaning duties that recur on schedule (breeding-01, animals-01, duties-01).
5. **Fix the Telugu duty words workers act on.** For example, "udder" currently reads as "sorghum" (frontend-01).
6. **Get production to start and back itself up** (ops-01 to ops-04, platform-01).
7. **Close the account and tablet loopholes** (security-01 to security-07):
   - the break-glass reset leaves sessions alive;
   - an offline End shift doesn't sign the worker out;
   - a password alone can transfer the farm;
   - a public request flood can lock the tablet's sign-in screen.
8. **Bakrid logic.** Use the real Bakrid months, and apply the premium only to Qurbani-eligible animals of at least 12 months (planning-01, planning-02).
9. **Photo screening.** Never delete photos that haven't been screened (screening-01).

**Before you change code,** do the ten farm actions in §8. They protect the animals today: fix the premix with your vet, house the bucks separately, give colostrum within the hour, quarantine properly, and plan Bakrid 2027 around males born on or before 17 May 2026.

**Limits of this report.**

- **Fix plans not yet reviewed.** They were written against the code but did not get their planned second, independent review, because the account hit its usage limit.
- **Some plans pending.** The frontend-UX, Telugu and test-tooling clusters (35 of 260) don't have full plans yet. Their verified findings and the auditors' recommendations are included.
- **Not tested here.** Physical devices, live payment and SMS providers, and a real production deployment were not tested. Clinical doses, ration formulas and local prices must be confirmed with your vet, PVNR TVU and KVK Nizamabad.

---

## 2. What was checked, and how

| Workstream | Scope | Method |
|---|---|---|
| **Code audit** | 39 areas: 17 backend, 10 frontend, the shared API contract, 3 ops (containers and edge, CI and supply chain, backup and recovery), the test suite, 5 cross-cutting sweeps (tenant isolation ×2, concurrency, time/money/units, performance), a domain-expert review and a product review | One deep auditor per area. Every finding then went to an independent verifier told to disprove it. Every critical or high finding got a second independent verifier. Six follow-up auditors covered files the first pass had not fully read. Auditors and verifiers ran small probe tests against throwaway databases to confirm behaviour. |
| **Research validation** | 467 values and practices built into the code, in six topics: reproduction, kid growth and meat output, nutrition, health, economics, and system design and KPIs | For each topic: an inventory, then two independent web-research reviews (India-specific and international), then a judge. The judges spot-checked 105 citations against the real sources: 96 verified, 4 mismatched, 5 unreachable. |
| **Operations learning** | Six areas: identification and data, mating and birthing, feeding and finishing, health and biosecurity, labour and infrastructure, market and business | One researcher per area. Each checked what Herdly already does, then a playbook writer combined the findings. |
| **Fix plan** | All verified findings, grouped into 260 root-cause clusters across 13 workstreams | A planner designed each fix against the code (225 clusters). The planned second step, an independent review of each plan, did not run: the account hit its usage limit. The frontend-UX, Telugu and test-tooling plans (35 clusters) were also cut short. See §5. |

**Verification results**

- Of 366 reported findings, 351 were confirmed and 8 judged plausible. 7 were disproved and removed (for example, behaviour that is intentional, documented and covered by tests).
- Every serious finding was re-checked by a second verifier: 31 confirmed, 1 plausible, none disproved.
- No repository files were changed during the audit, and every temporary probe file was deleted.

---

## 3. Baseline health: tests, lint, types

| Check | Result | Notes |
|---|---|---|
| Backend `ruff format` and `ruff check` | ✅ Pass | 888 files |
| Backend `mypy --strict` (application and tests) | ✅ Pass | Locally, `make typecheck` fails only because the git-ignored `backend/mutation/campaigns/` folder (505 MB of old mutation snapshots) exists; see §9 |
| Backend `pytest` | ✅ 8,449 passed, 4 skipped, 2 failed | Both failures come from this Mac, not the code. Local PostgreSQL is **14.19**, but one test uses the PostgreSQL 16-only `ICU_RULES`. A harness test with a 5-second deadline timed out while 12 audit agents were loading the CPU. |
| Frontend ESLint and `tsc` | ✅ Pass | |
| Frontend Vitest | ✅ 5,646 passed, 8 failed | All 8 fail because this Mac runs **Node 26.7**, not the pinned Node 24. Node 26's built-in `localStorage` clashes with jsdom. `package.json` allows `node >=22`, so the range is too loose. |
| `pnpm verify:dependencies` | ❌ Fails locally | The local `node_modules` install is stale. pnpm 9 never re-applied the `braces` patch to an unchanged dependency chain. CI and Docker install from scratch and are not affected. Fix: reinstall (§9). |
| Contract freshness | ✅ | Regenerating `shared/openapi.json` and the Orval client reproduces the committed files byte for byte |

The engineering base is unusually strong for a project of this size: about 8,450 backend and 5,650 frontend tests, strict typing, mutation testing, and signed, digest-pinned builds.

---

## 4. What the audit found

### 4.1 Findings by area

| Area | High | Medium | Low | Disproved |
|---|---:|---:|---:|---:|
| Backend: authentication, security core, team and owner console | 1 | 8 | 19 | 0 |
| Backend: animals, breeding and kidding, health and cadence | 2 | 14 | 14 | 1 |
| Backend: duties, feeding and purchases, finance and dashboard | 3 | 7 | 10 | 1 |
| Backend: photo screening (API and pipeline) | 1 | 5 | 9 | 0 |
| Backend: simulation, planner, calibration | 3 | 10 | 12 | 0 |
| Backend: platform, background data, migrations | 2 | 7 | 11 | 0 |
| Frontend: session, auth pages, shared UI and accessibility | 0 | 5 | 23 | 0 |
| Frontend: worker tablet and offline | 1 | 6 | 4 | 1 |
| Frontend: domain pages | 4 | 18 | 33 | 1 |
| Frontend: Telugu and English localization | 0 | 6 | 16 | 0 |
| Shared API contract | 0 | 1 | 5 | 0 |
| Ops: containers, compose, edge | 2 | 1 | 4 | 0 |
| Ops: CI/CD and supply chain | 0 | 3 | 8 | 0 |
| Ops: backup, recovery, monitoring | 0 | 2 | 13 | 0 |
| Test suite and mutation harness | 0 | 4 | 4 | 1 |
| Cross-cutting: tenant isolation (2 sweeps) | 0 | 4 | 3 | 0 |
| Cross-cutting: concurrency, time/money/units, performance | 3 | 7 | 17 | 0 |
| Domain expert (Osmanabadi, Telangana) | 4 | 6 | 3 | 2 |
| Product and field usability | 0 | 6 | 5 | 0 |
| **Total** | **26** | **120** | **213** | **7** |

No finding is **critical**. The 26 high findings cluster in three places:

1. **Farm logic** (feeding, health calendar, breeding, Bakrid, duties). These cost real animals and money.
2. **Production deployment.** The documented production stack cannot start today.
3. **A few account-security edge cases** around break-glass and shared tablets.

### 4.2 What is strong (keep it)

- **Tenant isolation.** Two independent sweeps checked every API route. No cross-farm read or write path exists, and composite `(farm_id, id)` foreign keys block cross-farm links at the database level. The few issues found are inside one farm: field-level redaction, and an owner-only PIN reset that reaches too far.
- **Authentication.**
  - Tokens: RS256 with key IDs, refresh rotation with reuse detection, and token-version checks throughout.
  - Workers and passwords: tightly scoped PIN sessions, and Argon2 hashing kept off the event loop.
- **Concurrency.** Documented lock orders, row and advisory locks on stock, counter and budget updates, unique constraints behind every check-then-insert, and transactional idempotency claims.
- **Offline worker tablet.** Atomic writes to on-device storage (IndexedDB) scoped to actor and farm, stable `Idempotency-Key`s across retries, conflict (409) responses kept as review receipts, and a service worker that never caches API data.
- **Supply chain and CI.** Actions pinned to commit SHAs, images pinned to digests, hash-locked bootstraps, Trivy gates for each architecture, and keyless signing of the scanned bytes.
- **Backups.** Kernel `flock`, signed manifests bound to the exact archive, and single-transaction restore into an empty target with a revision floor.
- **Domain controls.** Quarantine, drug withdrawal and disease holds are enforced on the server, and kidding and pedigree records are good enough to select breeding stock from.

### 4.3 Where the risk concentrates

- **The farm rules are less mature than the engineering.** "Domain" and "correctness" are the two biggest finding categories (57 and 59). The research validation reached the same conclusion independently: the breed numbers are right, but several rules built on them are not.
- **Production deployment has never actually come up end to end.** CI checks the template text, not a live boot. The release pipeline also appears never to have run, since there are no `v*` tags.
- **Telugu quality on the worker tablet.** Several duty titles read like unreviewed machine translation. For example, "udder" became జొన్న (sorghum), "bedding" became గడ్డపార (crowbar) and "buckets" became పెంట (dung heap).
- **Scale limits for real herds.** Herd-wide vaccination and deworming rounds cannot be recorded in pens of more than 250 animals. API responses are never compressed, which hurts on rural mobile connections.

---

## 5. The fix plan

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

### 5.1 P0: do these before relying on the app on the farm, or deploying to production

| ID | What goes wrong today | The fix in one line | Effort | Wave |
|---|---|---|---|---|
| feeding-01 | Weighing animals cuts their planned feed to 50-70% of what they need | Size rations on dry matter (weight × intake % ÷ the recipe's dry-matter %) and show it on every line | M | 1 |
| feeding-02 | Editing one feeding row silently rewrites the pen's ration and can starve nursing does | Make the pen ration one explicit, attributed setting that creep and buck lines can't overwrite | M | 1 |
| feeding-03 | Male-kid rations risk urinary stones: calcium-phosphorus near 1:1, no limestone, salt or acidifier | Reformulate male, creep and lactation mixes with limestone and salt (plus ammonium chloride for males); CI check on Ca:P | M | 1 |
| health-01 | Whole-herd vaccine/deworming rounds silently skipped or re-issued, risking missed or double doses | Identify herd rounds by series key, not a year-in-title match; keep cadence history out of the purge | M | 2 |
| health-02 | Herd rounds claim quarantined arrivals, forcing double live-vaccine doses or overdue alerts | Keep quarantine animals out of herd rounds, credit recent doses, and never create a round that can't be completed | M | 2 |
| health-03 | Farm-born kids never get first vaccines, boosters or parasite checks scheduled | Monthly young-stock rounds: ET at 6 and 10 weeks, coccidiosis checks, PPR/pox/FMD courses with boosters | L | 2 |
| health-04 | Pressing Enter while excluding a goat permanently records it as vaccinated | Move the round editor out of the form so Enter can't submit, and block recording while an edit is pending | S | 2 |
| breeding-01 | Does bought pregnant or covered off-farm can't be recorded pregnant; kidding records then fail | Audited 'pregnancy from an unrecorded service' (estimated date, outside sire) that drives duties and kidding | L | 3 |
| animals-01 | Adding goats you already own forces them into quarantine, blocking breeding and sale | Explicit entry modes (new purchase / bought earlier / born here); no fresh quarantine for stock you already own | M | 3 |
| duties-01 | Daily pen cleaning drops to every other day or less, waiting on manager approval | Create the next occurrence on first completion or skip, dated from the work day; resume stalled series | M | 3 |
| frontend-01 | Telugu duty instructions mistranslate key husbandry words workers act on | Correct the Telugu husbandry words in te.ts after native-speaker review; add a glossary test (plan pending) | S | 2 |
| planning-01 | Bakrid price falls in the wrong months when a plan's start month changes | Track where the auto Bakrid list came from, and re-derive it whenever the start month changes | L | 6 |
| planning-02 | Bakrid premium and hold advice apply to goats too young for Qurbani | Apply the Bakrid premium and hold only to animals of 12 months or more; fix the dashboard advice | L | 6 |
| ops-01 | Production database logins cannot use tables that upgrades create | One privilege manifest, applied by every migration and checked when the API and worker start | M | 4 |
| ops-02 | The production install guide's own settings stop the stack from starting | Allowlist the edge image variables in config-guard; test the compose files and docs against it | S | 4 |
| ops-03 | The production web server rejects its own configuration, so every request fails | Quote the nginx map regex; run nginx -t and a smoke test on both templates in CI | S | 4 |
| ops-04 | Nightly backups stop after the first day or two | Rebuild the recovery inventory on every run and never skip the database dump | M | 4 |
| security-03 | The two-factor 'break-glass' reset leaves a thief's sessions alive | Break-glass revokes every refresh session, writes a security event and requires a ticket | S | 5 |
| security-07 | 'End shift' with no signal leaves the worker signed in on the shared tablet | Persist a pending sign-out that is retried before any refresh; cap tablet PIN sessions to one shift | M | 5 |
| security-04 | A stolen password alone can change your password, delete your account or transfer the farm | Require the authenticator or a recovery code for password change, account deletion and ownership transfer | M | 5 |
| security-01 | A former employer can keep signing a worker out of their own farm | Refuse PIN reset for inactive or owner targets; otherwise revoke only this farm's PIN sessions | M | 5 |
| security-02 | Anyone on the internet can lock your shed tablet's sign-in screen | Enrol tablets with a revocable device credential that bypasses the public roster limit, and cache the name list | L | 5 |
| security-05 | Any free account can make sign-in 'busy' for every farm by toggling 2FA | Hash recovery codes inside the per-account reservation, cap activation cycles, use a cheaper KDF profile | M | 5 |
| security-06 | Restricted roles can read death and sale notes the app hides everywhere else | Hide death and sale notes from roles without health or finance access; CI-classify every animal field | S | 5 |
| platform-01 | After about 1,000 saves in a week, an account cannot save anything for up to 7 days | Replace the 7-day quota with an hourly rate guard and a large backstop, answered with 429 + Retry-After | M | 4 |
| screening-01 | A busy photo day or a slow worker permanently deletes unscreened photos | Always ingest uploads before any budget check; mark 'never arrived' only when storage confirms it | L | 7 |

Each P0 item has a full write-up in **[fix-plan.md](fix-plan.md#p0-in-detail)**: why it matters, the fix steps in order, the data migration, the tests that prove it and the main files.

### 5.2 P1: fix in the next few weeks

**75 P1 items** (6 with plans still pending). Each has a one-line problem and fix in **[fix-plan.md](fix-plan.md#p1-fix-in-the-next-few-weeks)**.

| Workstream | P1 items | Most important |
|---|---:|---|
| Feeding and nutrition | 2 | Kid weights no longer halve the doe's ration on weaning day; reorder levels become editable |
| Health calendar and quarantine | 5 | Rounds in pens of more than 250 animals; combined ET+TT credit; Telugu disease names |
| Breeding and kidding | 4 | A buck's status judged at the service date; one heat counts as one cycle; scan corrections |
| Animal records and lifecycle | 3 | Duplicate ear tags (case or look-alike characters); identity corrections; purchase-stub defaults |
| Duties and worker operations | 11 | Date offline work by when it was done, not when it synced; let managers assign duties; stop a mistaken repeating duty; remove the tablet's bare 'Done' on vaccine, scan and kidding duties; send the weighing duty to a role that can weigh |
| Planning and Bakrid | 11 | Price held males at their sale-month weight; make the weaning and growth inputs take effect; price the projection on the real ration; no NLM grant for an undersized herd; calibration off the main loop |
| Photo screening | 7 | Recovery from an outage lockout; vet review not blocked by the worker; on-device photo shrinking |
| Auth, sessions and permissions | 8 | Durable 2FA failure counter; IPv6 /64 rate-limit keys; End shift without outbox access; slow-network refresh |
| Backend platform | 6 | Crash-safe API lease; retention cursor; log redaction; owner SMS alerts; OpenAPI gate holes |
| Finance and dashboard | 7 | Insurance lapse and date of loss; premiums in the ledger; owner console definitions |
| Deployment, backups and CI | 5 | CodeQL gate holes; backup key expiry; release signing; backup alarm |
| Frontend UX, a11y and Telugu | 4 (4 pending) | Actionable server error messages; consistent Telugu glossary; quarantine batch numbers; sidebar at large font sizes |
| Tests and tooling | 2 (2 pending) | Mutation gate misclassifies kills; a real backup-to-restore drill in CI |

### 5.3 P2 and P3: schedule normally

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

### 5.4 Suggested order of work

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

---

## 6. Is your research right? (meat focus: low input, high output)

**Verdict: partly sound. Research quality score 55/100.** The breed research on its own would score in the 80s. The total is pulled down because the rules built on it go wrong in the areas that matter most for output per rupee. The synthesis reviewer estimates the score would rise to roughly the mid-70s once the top five changes are in place.

| Topic | Items | Aligned | Adjust | Wrong |
|---|---:|---:|---:|---:|
| Reproduction | 68 | 13 | 49 | 2 |
| Kid growth and meat output | 70 | 17 | 42 | 8 |
| Nutrition | 58 | 2 | 44 | 7 |
| Health | 93 | 17 | 61 | 6 |
| Economics | 96 | 26 | 50 | 2 |
| System design and KPIs | 82 | 21 | 46 | 4 |
| **Total** | **467** | **96 (21%)** | **292 (63%)** | **29 (6%)**, about 19 distinct problems |

A further 32 items depend on local context and 18 could not be verified.

**What you got right.** Indian Osmanabadi data (ICAR-CIRG, ICAR-NIANP, ICRISAT Telangana, NARI) and Australian practice (MLA) both support these:

- 150-day gestation, a litter size of 1.6, and a 22 kg service weight (about 65–70% of a 33 kg doe).
- Weaning at 60 days, with creep feed from day 14.
- Re-breeding around day 90, giving about 240 days between kiddings (3 kiddings in 2 years).
- 20% of does replaced each year, with a 72-month age cap.
- Intact males, and milk left for the kids.
- Strong controls: server-enforced quarantine, withdrawal and disease holds.
- Records good enough to select breeding stock from.
- Honest economics, with verified policy facts:
  - Telangana Zone III wage of ₹14,000 from 1 June 2026;
  - the NLM January 2025 sheep and goat unit rules;
  - NLM insurance at a 4.5% premium, with the farmer paying 15%;
  - Bakrid dates.

**What is wrong.** Each of these was confirmed in the code. They overlap with the P0 items above.

| # | Problem | Effect on meat output and input |
|---|---|---|
| 1 | Rations are sized from dry-matter percentages but dispensed as wet, as-fed feed | Weighed pens get 1.7–2.6% of body weight as dry matter. Growing males barely gain, and does rearing twins get about 65–75% of their need. |
| 2 | Bucks live with the does all year; bought bucks are released into the doeling pen | Random mating and unreliable service dates. Every duty dated from the service is wrong, and doelings can be bred below the weight gate. |
| 3 | Newborn support is due the next day, and only for rejected or no-colostrum kids; orphans get no milk | Help arrives after the window when a kid can absorb colostrum. CIRG data put 52% of pre-weaning deaths in days 0–15. |
| 4 | Bakrid hold and premium target males that will be 9–11 months old | They fail the one-full-year Qurbani rule. Meanwhile the 8-month SELL rule sells the males who would qualify. |
| 5 | Hard block on selling males under 8 months | Stops weight-based selling and forces true sales to be recorded as culls. |
| 6 | The finisher and creep have an inverted Ca:P ratio (about 0.6–1.4:1) and no salt or limestone | Urinary-stone risk in the intact males the farm sells. |
| 7 | Concentrate goes to the wrong stages | 38% concentrate (dry-matter basis) for dry does all year, while the flush is tiny and stops at mating. |
| 8 | The health calendar over-doses adults and under-serves kids | Yearly PPR and goat pox for the whole herd, double pre-kidding ET, blanket deworming in January and June, and no age-based duties for kids. |

**The five changes worth the most**, ranked by kg of meat sold per doe per year and margin per rupee. Full details, with dry-matter and concentrate tables, are in [research-validation.md](research-validation.md#5-the-15-highest-value-changes).

1. **Feed every class on dry matter.** Offer roughage to appetite plus a fixed concentrate allowance per head. Males go from about 0–25 to 60–130 g/day, and twin-rearing does from about 65% to 95–100% of their need.
2. **Newborn protocol.**
   - Colostrum within the hour.
   - High-risk kids flagged: under 1.8 kg, triplets, low-milk dams.
   - Orphans kept on milk.

   Target: pre-weaning losses from 15% to 8% or less, about +8% saleable output.
3. **Controlled joining.** A buck pen, 6-week joining windows and a three-season calendar, so two of the three kiddings fall in the best seasons.
4. **Spend concentrate only where it pays.** Set it by body condition score (BCS) and the scanned litter size. Concentrate falls from about 135–159 to 105–115 kg per doe-year, and flushing adds 10–20% to the kid crop.
5. **Kid health duties triggered by date of birth.** ET at 6 and 10 weeks, coccidiosis checks at 4–8 weeks, then PPR and pox at 4–5 months and FMD from 4 months with a booster.

**Targets to manage by.** All are rolling 12 months, per doe. The app computes none of them today.

| KPI | Target | Model default today |
|---|---|---|
| Live weight sold per doe per year | at least 40 kg | about 31–33 kg |
| Kids weaned per doe per year | at least 2.0 | about 1.8 |
| Pre-weaning mortality | at most 8% | 15% |
| Feed cost per kg live weight sold | at most ₹200 | about ₹248–293 |
| Gross margin per doe | positive and rising | not computed |

**Joining calendar for Nizamabad.** On the 8-month cycle each doe rotates through all three windows; see the full calendar in [research-validation.md](research-validation.md#7-seasonal-management-calendar).

| Window | Bucks in | Kids born | Role |
|---|---|---|---|
| **A** | about 18 Sep – 2 Nov | Feb – Mar | Qurbani cohort: these males are 13–15 months old at the next Bakrid |
| **B** | about 16 Jan – 2 Mar | Jun – Jul | Monsoon batch with the highest kid mortality (CIRG: 15–20%). Protect it, or let thin does skip it. |
| **C** | about 18 May – 2 Jul | Oct – Nov | Best season for survival (CIRG: about 7%) |

---

## 7. What to learn from Australian and New Zealand operations

Australian and New Zealand farms are mostly extensive, temperate and stocked with much heavier breeds; an Osmanabadi doe weighs about 33 kg, a Boer doe 60–75 kg. Copy **how they operate**: their routines, records, decision rules and business discipline. Do not copy their numbers or their hardware. The full playbook is in [operations-playbook.md](operations-playbook.md).

| Lesson | What to copy | Herdly today |
|---|---|---|
| Two numbers run the business | kg of live weight sold per doe joined, and cost of production per kg, reviewed monthly | Neither figure is computed |
| Get identity right first | One permanent ID per animal; tag changes kept as history; Pashu Aadhaar recorded on the animal | Tags cannot be changed; purchase tags look like `B12-3f9a1c2b7d4e-0001` |
| Weigh in sessions | A checked scale, the whole pen weighed the same morning before feeding, with BCS and FAMACHA scored in the same pass | The weighing duty goes to a role that cannot record weights |
| Written decision rules | Sell by weight band and cost of gain; cull does on kg weaned; choose replacements from records | Only one rule: male, at least 8 months and 24 kg |
| Breed in batches | 42-day joinings, buck soundness checks 8 weeks before, one pregnancy scan per batch, multiples fed separately | Mating is recorded doe by doe, with each buck capped at 20 open services |
| Kid survival is won in 15 days | Kidding jugs, the 30-minute rule, colostrum, triage of light kids, a coded cause for every death | Good kidding form, but no triage, no birth time and too few death codes |
| Test before you treat for worms | Egg-count thresholds, FAMACHA scoring, leaving some animals untreated, drench efficacy tests | Blanket deworming rounds in January and June |
| Standard work | A timed daily run-sheet, pen walks, skill sign-offs, picture-based SOPs in Telugu | No time slots; the kidding watch goes to the cleaner role |

**What not to copy:**
- NLIS and vendor-declaration compliance; Telangana has no mandatory goat-movement reporting.
- Auto-drafters, walk-over weighing and UHF tags.
- Boer and Merino numeric targets.
- Hormonal synchronisation and timed AI.
- Fat-score carcase grids; goats here are traded live.
- Buying an ultrasound scanner. Ultrasound use is regulated under the PC&PNDT Act, so contract a registered vet instead.

---

## 8. Farm actions for the next few weeks (no code needed)

These come from the research and operations reviews. Confirm doses and dates with your vet.

1. **Fix the male ration premix this week.** Add feed-grade limestone, about 1% salt, and ammonium chloride at the vet's dose. Remove DORB (de-oiled rice bran) from male rations and cap DDGS at about 5%. Send the mixes to the PVNRTVU feed lab for a calcium and phosphorus test (about ₹400). Check urine pH weekly; the target is below 6.5.
2. **Don't let weighing cut feed** until the dry-matter fix ships. Offer roughage to appetite and hand-feed the concentrate allowances from research change 4.
3. **Separate the bucks.** Don't release bought bucks into the doeling pen.
4. **Colostrum within the hour** at every kidding, including purchased does that kid in quarantine.
5. **Quarantine new arrivals properly.**
   - A vet-prescribed drench from several drug classes, then an egg-count check 14 days later.
   - ET+TT on arrival, and grain only 2 or more weeks after it, stepped up over 7–10 days.
   - Two-dose ET and FMD courses.
   - A brucellosis test for breeding stock.
   - Scan does on arrival, and record any that are pregnant.
6. **Bakrid 17 May 2027: ignore the current dashboard hold count.** Only sound, intact males born on or before about 17 May 2026 qualify. Sell younger finished males on weight in the December–January price peak, after Karthika Masam ends on about 10 December.
7. **Buy a platform scale** (300 kg, with a crate and a check weight) and pre-numbered farm tags. Weigh at birth, day 60, day 90, 6 months and before sale.
8. **Secure summer 2027 roughage.** Buy straw and stover at harvest prices (November–January), and plan 60–90 days of conserved feed for April–June.
9. **Decide on NLM-EDP before more building or stocking.** It funds greenfield (new) projects only. The smallest unit is 100 does + 5 bucks, with a ₹10 lakh subsidy at 50% of capital cost. The grant halves the capital but does not turn a loss-making unit profitable.
10. **Replace the January all-animal deworming** with FAMACHA and BCS scoring plus pooled egg counts. Indian flocks are already 81–92% resistant to common dewormers.

---

## 9. Local environment fixes (this Mac)

None of these are code defects, but they make local results differ from CI.

| Issue | Fix |
|---|---|
| PostgreSQL 14.19 locally, but the project targets 16 | `brew install postgresql@16`, then run tests against it. One test needs PostgreSQL 16's `ICU_RULES`. |
| Node 26.7 locally, but the project pins 24 (`.nvmrc`) | `nvm use 24` (or fnm, or Volta). Also tighten `engines.node` in `frontend/package.json`, for example to `">=24 <25"`. |
| Stale pnpm install: `braces` is unpatched, so `verify:dependencies` fails | `rm -rf frontend/node_modules && pnpm --dir frontend install --frozen-lockfile && pnpm --dir frontend verify:dependencies` |
| 505 MB of old mutation snapshots break `make typecheck` | Delete `backend/mutation/campaigns/` (git-ignored). Then add `"(^|/)mutation/campaigns/"` to the `[tool.mypy] exclude` list (finding `ops-ci-supply-chain-9`). |
| Following the README's `cp backend/.env.example backend/.env` crashes the API and worker at import | Tracked as quality-06 (P2, plan pending). Until it is fixed, in the copied `backend/.env` set `GOATFARM_SCREENING_PROVIDER_ROTATION=[]` and delete the `GOATFARM_MIGRATION_WRITES_QUIESCED` line, which only the migration job reads. |

---

## 10. Where everything is

| File | Contents |
|---|---|
| `docs/audit-2026-11-24/README.md` | This report |
| `docs/audit-2026-11-24/fix-plan.md` | P0 fixes in detail, the full P1 table, P2/P3 summary and the order of work |
| `docs/audit-2026-11-24/research-validation.md` | Full research synthesis: verdict, the 15 changes, KPIs, calendars, local checks, sources |
| `docs/audit-2026-11-24/operations-playbook.md` | Australian and New Zealand operations playbook and roadmap |
| `audit_reports/2026-11-24/full-findings.md` | All 366 findings: description, failure scenario, evidence, recommendation, and both verifiers' reasoning |
| `audit_reports/2026-11-24/fix-plan-full.md` | All 225 planned fix clusters (files, approach, migrations, tests, risks), the research-driven changes the planners proposed, and the 35 clusters still awaiting a plan |
| `audit_reports/2026-11-24/research-detail.md` | Item-by-item research verdicts for all six topics, with sources and citation checks |
| `audit_reports/2026-11-24/operations-detail.md` | The playbook plus the full ranked 43-item app backlog |
| `audit_reports/2026-11-24/*.json` | Machine-readable findings, fix plan, research and operations data |
