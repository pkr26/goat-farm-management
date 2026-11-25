# Domain model

[Documentation index](README.md) · [Project overview](../README.md)

Herdly's workflows model commercial Osmanabadi meat-goat herds in Telangana. The rules
below describe application behavior and seeded defaults. Veterinary teams should confirm
clinical schedules for the deployment's local program.

## Buckets and production stages

Every animal lives in exactly one **bucket** (pen/stage), and every move is recorded
with a timestamp and reason. Buckets mirror the production cycle:

`QUARANTINE → FOUNDATION → BREEDING → PREGNANCY_EARLY → PREGNANCY_LATE → DELIVERY →
RECOVERY → RESTING → BREEDING …`

Kids branch off at weaning (day 60) into `MALE_KIDS` (sold at 8–9 months, 24–28 kg) and
`FEMALE_KIDS` (grown to breeding-ready). New purchases sit in `QUARANTINE` for a 45-day
protocol (arrival inspection & rest/electrolytes → deworm → PPR → ET+TT → Goat Pox →
fecal exams → FMD → footbath) before joining `FOUNDATION`. The app auto-generates dated
tasks for every transition: ultrasounds, return-to-heat watch, pre-kidding vaccines, the
day-100 PREGNANCY_LATE move, birthing-kit check, the kidding-watch window, bucket moves,
weaning, post-kidding dam care and stall disinfection, and the whole quarantine
schedule.

**Sires are terminal residents of `BREEDING`.** A retained buck is promoted from
`MALE_KIDS` into `BREEDING` (12+ months, 25+ kg) and lives there for his whole working
life — the graph deliberately offers no bucket exit, because does cycle through the pens
while the buck stays with them. "Buck rotation" is a *herd* decision, not a move: rotate
a sire out by selling/culling him and restocking (exactly what the planning engine's
`buck_rotation_years` models); the owner-only history override exists for audited
corrections, and an inbreeding fence refuses parent-offspring and full-sibling pairings.
Seasonal buck separation is not modeled — a farm that needs it should record the
separation in the buck's notes.

**Sick animals never change buckets.** Each bucket building has its own vet area;
treatment is a health event, and a suspected scheduled disease instead freezes the
animal in place with a **movement restriction** (move, breeding, sale and cull all
refuse, fail-closed) until a vet records a referenced clearance. The dashboard's
*Movement restrictions* card is the farm-wide list of currently held animals.

## Duties & verification

- Auto-generated tasks (ultrasound, vaccine, bucket move, weaning, …) are assigned to
  the matching preset role automatically; owners can also create safe manual
  FEED/CLEANING/OTHER duties assigned to a role or a specific worker, with optional
  recurrence (`repeats every N days` — completing one schedules the next). Outstanding
  manual duties are capped per farm (5,000 by default) so a compromised task creator
  cannot grow the queue without bound; completed/skipped history and generated workflow
  duties do not count.
- **Cadence rounds**: the background maintenance worker materializes the farm's
  recurring husbandry calendar; task-board reads do not create duties. The calendar
  includes vaccination rounds by season (FMD Sep/Mar, ET+HS pre-monsoon, Goat Pox Nov,
  CCPP Jan), deworming rounds (Jun/Jan), hoof trimming and ectoparasite spraying
  (6-monthly), shed disinfection (quarterly), the monthly weighing round, the daily
  morning water/bunk routine, feed-reorder alerts when stock drops under an ingredient's
  reorder level, and buck-rotation reminders at 36 months. Each herd round is identified
  by its programme, month and year, never by title text, so a per-animal duty naming a
  doe's tag or a quarantine batch number cannot stand in for the whole herd's round, and
  a skipped round is not issued again. Herd round history outlives the terminal-task
  purge (see [Data retention](data-retention.md#terminal-duties-and-the-husbandry-cadence)).
  Herd-level VACCINE/DEWORMING rounds declare their target animals and required
  components. Recording a health event starts a round; completion requires coverage for
  every required animal/component or an attributed exclusion. One bucket or one vaccine cannot close an incomplete
  multi-bucket round.
- **Who a herd round targets**: every ACTIVE animal except a purchase batch's animals
  still in QUARANTINE. Those follow their batch's 45-day protocol (day-4 deworming,
  day-10 PPR, day-20 ET+TT, day-30 Goat Pox, day-40 FMD), so a round never asks for a
  second live-vaccine or deworming course on top of it. An animal imported straight into
  QUARANTINE without a batch has no protocol and stays a round member. Targets are
  KEY SHARE-locked in animal-id order, the same order every lifecycle writer uses. The
  round panel shows each target's bucket and how many batch animals were left to their
  protocol; an operator can still add any active animal with a reason, and the added
  animal gets the same credit for recent doses as the original cohort. Animals released
  while a round is open are not added to it automatically (planned). Until then, add them
  by hand while the round is still open when they need a vaccine their protocol does not
  give (CCPP, HS); once the round is done they wait for the next cycle. Their protocol's
  single FMD, ET+TT or Goat Pox dose needs a booster on the date the animal's schedule
  page shows (the dose plus the template's booster interval, 3.5 weeks as seeded: about
  day 45 of quarantine for ET+TT, day 55 for Goat Pox, day 65 for FMD). Until that date
  a round counts the quarantine dose and asks nothing for that programme, so never give
  the booster earlier. A round only gives the booster to an animal that joins it on or
  after that date; otherwise give it on its date and record it on the animal (planned:
  health-03's booster rounds put it on the duty board).
- **Credit for recent doses**: when a round's cohort is declared, each target that already
  has a dose of a required component dated within half that programme's repeat interval
  is marked covered by that dose: 3 months for FMD and deworming, 6 months for PPR, ET,
  HS, Goat Pox and CCPP. The dose may be a quarantine protocol dose, a department-camp
  dose or an earlier off-round dose. The coverage points at the real health event, and
  the panel marks it "covered by an earlier dose". A programme with a booster interval
  (FMD, ET, HS and Goat Pox as seeded) needs two doses to be primed, the second on the
  booster date the animal's schedule page shows (first dose plus the booster interval).
  A dose that follows an earlier dose of the same programme completes the course and is
  credited. A lone first dose, such as the quarantine protocol's single ET+TT, Goat Pox
  or FMD dose or a first camp dose, is credited only while its booster date is still
  ahead of the day the cohort is declared: the animal owes nothing before that date, and
  a second dose days after the first is no booster, yet the schedule would then count
  the course complete and never ask for the real one. From the booster date on, the lone
  dose is not credited and the round's dose is the booster, on its date or overdue (the
  schedule page then shows OVERDUE). So a round never asks for a booster programme's
  dose before the animal's booster date. PPR, CCPP and deworming have no booster, and one
  recent dose is credited, so a released batch is never asked for a second live PPR
  dose. Only the animal's latest dose of the programme counts, as on its schedule page.
  When the farm vet set a next-due date on that dose (the health form's "Next-due
  authority"), the vet's date decides, as it does on the schedule page: the dose is
  credited only while that date is still ahead, and from that date on the round asks for
  the dose (for example a 6-month ET booster for males held for Bakrid, or a repeat drench
  3 to 6 weeks after a heavy worm burden). On a lone first dose the vet's date replaces
  the booster date. An earlier dose never stands in for the vet-ordered one, and a vet's
  date never extends the credit past the half-interval window. An ET+TT
  dose can only credit ET, so the pre-monsoon ET+HS round always asks for HS. A
  pre-kidding ET+TT course is a separate programme and is not credited. A round whose
  every target is already covered closes at once without anyone's name on it, so it still
  counts for its month and for the PPR anniversary. Two clinical defaults await the farm
  vet's confirmation: the half-interval window, and whether live Goat Pox needs a booster
  at all. If the vet says it does not, clear the Goat Pox template's booster interval;
  the schedule page and the rounds then both credit a single Goat Pox dose.
- **Deferral while only quarantine stock exists**: if a farm's only animals are a purchase
  batch in quarantine, the sweep creates no vaccination or deworming round, because such
  a round could never be completed. After release, the next sweep creates the deferred
  PPR round and any missed round of the current cycle (due at its month end). Each is
  credited with the protocol doses that complete a course (PPR, deworming), and with a
  single FMD, ET+TT or Goat Pox protocol dose whose booster date is still ahead (a round
  every released animal is credited for closes at once). A round declared on or after
  that booster date gives the booster instead. A first purchase batch is therefore never
  asked for PPR or Goat Pox on arrival day, nor for a booster days after its protocol
  dose. Rounds opened before this rule may still list quarantine arrivals. With the
  owner's consent, settle them with the
  dry-run-first `backend/scripts/repair_round_quarantine_targets.py` (`--farm-id N`, or
  `--all-farms`, then `--apply`). Exclusions are permanent, so it acts only on a round
  the protocol fully settles (PPR or deworming): it records owner-attributed exclusions
  for the arrivals the snapshot listed, or skips a round whose whole cohort is in
  quarantine. Arrivals an operator added by hand are never touched. Every other round
  (CCPP, ET+HS, FMD, Goat Pox) is left unchanged and reported as `manual`: the owner
  either excludes those arrivals by hand with a reason, or doses them through the round
  after release (an FMD, ET or Goat Pox booster only on or after the booster date on the
  animal's schedule page: such a round was declared before the protocol dose existed, so
  it credits nothing for those arrivals).
- **Restart-safe maintenance**: cadence and hourly alert scans advance bounded keyset
  pages using PostgreSQL checkpoints. A separate transaction excludes concurrent
  schedulers while farm work commits independently. Only a finished page advances the
  cursor; crashes repeat idempotent work. An hourly scan is marked complete only after
  exhausting its farm rotation.
- Workers see only duties assigned to their role or to them; completing a duty stamps
  `completed_by`/`completed_at` — who did what is recorded.
- **Cleaning verification loop**: CLEANING duties marked done wait in the *Awaiting
  verification* tab until a `tasks.verify` holder **verifies** them (→ VERIFIED,
  attributed) or **rejects** them with a note, which sends them back to the worker's
  list. Someone other than the completer must verify (the farm owner is exempt).
- Form-linked duties (ultrasound, kidding, vaccines) can only be completed through their
  record forms, not the task list's complete button.
- Key records (bucket moves, health events, feeding, weights, breedings, kiddings,
  transactions) carry `created_by_id` for attribution.

## Application husbandry defaults

- Gestation **150 days** (kidding window 145–155); ultrasound scan at breeding + 32
  days; heat cycle 21 days. Kidding records are accepted only within 100–200 days of the
  breeding date.
- Breeding-ready doe: female, ≥12 months, ≥22 kg, not pregnant, in FOUNDATION /
  FEMALE_KIDS / RESTING. Two consecutive failed cycles → cull candidate.
- Weaning at day 60 (doe → RESTING; kids → MALE_KIDS / FEMALE_KIDS by sex). A doe must
  complete the 10-day RESTING dry-off/flush window before re-entering BREEDING (enforced
  on both the manual move and the service); her re-breed prompt arrives 30 days after
  weaning.
- Kidding care: the kidding form records colostrum-within-2 h, navel-dip and
  dam-rejection per kid, plus placenta passage, mastitis suspicion and derived parity;
  kidding spawns next-day post-kidding dam-check and stall-disinfection duties (and a
  bottle/colostrum-support duty when a kid missed colostrum or was rejected).
- Arrivals: purchase batches capture origin market, transport hours and the seller's
  health history, and accept per-head arrival weights; deaths carry a coded cause,
  disposal method and necropsy findings; sales capture weight-at-sale, ₹/kg (price
  derivable from weight × rate) and buyer.
- Feeding: TMR per bucket, 3 shifts split **40% (6:30 AM, sweep bunks) / 20% (1:30 PM) /
  40% (7:30 PM)**. Per-head amounts are planned on a **dry-matter** basis and dispensed
  as fed: each plan line's own mean recorded weight (over its animals at least 60 days
  old or of unknown age — an orphan kid, or one whose dam has left RECOVERY, eats from
  an adult line and counts as a head there but never prices it) × the bucket's
  dry-matter intake (2.5–4% of body weight by class: maintenance 3.0, growers and late
  pregnancy 3.5, lactation 4.0) gives kg of dry matter, converted to kg as fed with the
  recipe's DM content (green fodder 25%, dry fodder 88%, concentrate 90%, so the TMRs
  are 60–70% DM).
  The result is clamped to 0.5–2× the seeded default only to catch implausible weights.
  Unweighed lines use the seeded default (sized the same way at a reference weight, e.g.
  1.50 kg of 75:25 for a 30 kg breeding doe), carrying equal dry matter on a bucket's
  other recipe (quarantine days 1–3: 0.85 kg dry stover). Every plan line shows the dry
  matter it carries; breeding bucks carry a +0.5 kg supplement line. RESTING switches
  MAINTENANCE_75_25 → FLUSH_70_30 at day 10; MALE_KIDS switch LACTATING_60_40 →
  FATTENING_50_50 at day 91; creep feed ramps 0.1/0.2/0.3 kg by age band from day 14.
  Kids with their dam in RECOVERY are creep-fed until they actually leave RECOVERY
  (bounded at the 12-month first-service age, so a young mother is never read as a
  kid): past day 60 (weaning duty late, or weak kids held back) they stay on the 0.3 kg
  "61+ d" band, flagged "weaning overdue", never on the doe's lactating TMR, and a kid's
  weight never enters the doe line's mean (that line is priced on the does alone).
- Rations and urinary stones: intact male kids eat LACTATING_60_40 (day 61–90) and
  FATTENING_50_50 (day 91 to sale), whose maize, DDGS, mustard cake and rice bran are
  phosphorus-rich. Every TMR therefore carries salt (at least 0.5 kg per 100 kg; 1 kg in
  the adult TMRs, 0.5 kg in creep); FATTENING_50_50, LACTATING_60_40, FLUSH_70_30 and
  the creep feed also carry feed-grade limestone (MAINTENANCE_75_25 has none yet), and
  the male finisher also carries 0.5 kg ammonium chloride (a urine acidifier, about
  250 mg/kg body weight a day) with no rice bran and DDGS cut to 5 kg. Ammonium chloride
  is never in a ration a pregnant or nursing doe eats (LACTATING_60_40 has none), and a
  recipe whose lines carry it cannot be recorded as dispensed to a bucket that may hold
  a pregnant or lactating doe — QUARANTINE and FOUNDATION (does bought in kid),
  BREEDING (served, not yet scanned), PREGNANCY_EARLY/LATE, DELIVERY, RECOVERY and
  RESTING (drying off) — unless the feeder ticks an explicit confirmation that it was
  really fed (`acidifier_acknowledged`; the API refuses it with 422 otherwise). The
  dispense dialog lists such recipes last for those buckets, with a warning. Only
  MALE_KIDS and FEMALE_KIDS take it without that confirmation. Book-value
  calcium:phosphorus, with a conservative Ca 20 / P 12 mineral mixture: FATTENING about
  2.2:1 (CI floor 2.0), LACTATING 1.8, FLUSH 1.5, CREEP 1.6 (floor 1.5);
  MAINTENANCE_75_25 is about 1.2 and awaits the vet's call on limestone; the 61–90-day male grower ration (LACTATING, about
  1.8:1) awaits the vet's decision too. The recipes page shows each recipe's dry matter,
  Ca:P (to two decimals, never rounded up on the page, so 1.95 does not read as 2:1) and
  salt as book values to confirm with a feed test. Farms get the limestone and ammonium
  chloride inventory rows at 0 kg, and mixing a recipe that needs them refuses until
  they are bought.
- Farm ration: a manager can fix one per-head amount (kg as fed) per bucket from the
  bucket card's "Daily ration" dialog. It replaces the automatic amount on every line of
  that bucket that is not creep feed, weighed or not (in MALE_KIDS and FEMALE_KIDS that is
  every weaned kid), the same kg on each of the bucket's recipes; breeding bucks get it
  plus their +0.5 kg supplement (once); kid creep lines never change — they follow the
  age ramp. Plan lines are not editable one by one. A fixed line is badged "Fixed by farm" and warned when it
  supplies under 85% of its dry-matter need (the weighed line's intake target, else the
  automatic amount's dry matter). Every real change is attributed and kept in
  bucket_feed_setting_history (SET / RESET); "Reset to automatic" deletes the setting.
  Settings saved before this release (through the old per-line Edit, which could post a
  creep allowance or the buck line's base + supplement as the bucket rate) were archived
  as LEGACY_RESET and cleared; the dialog offers the archived value back. The dialog only
  saves once the amount is changed (or the archived value is chosen), so opening it and
  pressing Save never fixes an automatic bucket by accident, and its preview marks which
  lines change. A bucket with a fixed or archived ration but no animals on today's plan
  (or only bucks) is still listed on the feeding page with the dialog, so it can be reset
  or restored.
- Core vaccines: FMD (6-monthly, Sep/Mar), PPR (annual app default; confirm the local
  veterinary/public-health programme before deployment), ET (annual, pre-monsoon), HS
  (first dose 6 months), Goat Pox, TT, plus pre-kidding ET+TT 4–6 weeks before due date.
  Deworming every 6 months (June/January). Finance tracks a per-animal insurance
  register (renewal duties spawn 30 days ahead), a lifetime per-animal P&L, and a
  feed-stock memo value.

## Farm-local dates

Domain instants are stored as naive UTC datetimes; scheduler checkpoints use
timezone-aware PostgreSQL timestamps. Date-only business rules use the active farm's
IANA timezone (default `Asia/Kolkata`), so dashboards, due dates, feeding plans, and
daily records change day at the farm's midnight. Existing date validation retains one
day of clock-skew headroom for clients; genuinely future dates are still rejected.
