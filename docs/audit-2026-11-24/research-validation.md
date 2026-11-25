# Farm-wide synthesis: Osmanabadi meat herd, Nizamabad

*As of 24 November 2026.* This brings together six reviews of your husbandry research and of how Herdly implements it: reproduction, kid growth and meat output, nutrition, health, economics, and system design and KPIs. Together they cover 467 items.

Everything is judged against one objective:

> The most saleable live weight and margin per doe per year, for the least feed, labour and veterinary input, with low mortality and sustainable use of local resources.

The topic reviewers opened and verified the sources cited. For this synthesis I re-checked the key code paths, shown as file:line. Anything I add from general knowledge rather than from the reviews is marked *(general knowledge)*. The software-engineering audit (deployment, backups, security) is reported separately.

---

## 1. Verdict

**Partly sound. The foundation is excellent, but a handful of high-impact errors need fixing before the app drives feeding, breeding and selling.**

Your Osmanabadi numbers are right. Your control framework (quarantine, withdrawal periods, records) is stronger than most commercial farms have. The problems are in how the research was turned into rules. As built, the app would:

- **underfeed the animals that produce the meat**, because rations are sized on as-fed weight instead of dry matter;
- **let bucks mate at random all year**, so service dates, and every duty dated from them, are unreliable;
- **send help to newborn kids a day late**, and leave orphans without milk;
- **spend concentrate, vaccine and dewormer where they buy little**: on dry does, on adults that already have lasting immunity, and on blanket drenching;
- **chase the Bakrid premium with 9–11-month males**, which fail the one-full-year Qurbani rule, while a hard 8-month rule blocks early sale of fast finishers;
- **measure none of the outcomes your objective is about**: kg sold per doe, kids weaned per doe, feed cost per kg, margin per doe.

| Topic | Items | Aligned | Adjust | Wrong | Context-dependent | Unverifiable |
|---|---:|---:|---:|---:|---:|---:|
| Reproduction | 68 | 13 | 49 | 2 | 2 | 2 |
| Kid growth and meat output | 70 | 17 | 42 | 8 | 1 | 2 |
| Nutrition | 58 | 2 | 44 | 7 | 4 | 1 |
| Health | 93 | 17 | 61 | 6 | 8 | 1 |
| Economics | 96 | 26 | 50 | 2 | 11 | 7 |
| System design and KPIs | 82 | 21 | 46 | 4 | 6 | 5 |
| **Total** | **467** | **96 (21%)** | **292 (63%)** | **29 (6%)** | **32** | **18** |

Several reviewers often found the same fault, so the 29 "wrong" verdicts come down to about 19 distinct problems. Four were raised independently by three or more reviewers:

- the dry-matter error;
- uncontrolled bucks;
- Bakrid targeting;
- the 8-month sale block.

**What is excellent**
- **Breed biology.** 150-day gestation, litter size 1.6, and a 22 kg service weight (about 65–70% of a 33 kg doe). Weaning at 60 days with creep feed from day 14. A kidding interval of about 240 days (3 kiddings in 2 years), re-breeding around day 90, and 20% of does replaced each year with a 72-month age cap. Intact males, and milk left to the kids.
- **Controls.** A stage model with guarded transitions. The server enforces quarantine, withdrawal and disease-hold fences.
- **Records.** Good enough to select breeding stock from: dam, sire, birth type, birth weight, kidding facts and death causes.
- **Economics.** Honest, with verified policy facts, and the prices were not tuned to make the plan look viable.

**What is wrong** (each confirmed in code)
1. **Rations are sized as-fed, not as dry matter.** The ration percentages are dispensed as kg of as-fed TMR (`backend/app/models/feed_rules.py:156-174`, `backend/app/services/feeding.py:177-191`). Once a pen is weighed, it gets only about 1.7–2.6% of body weight as dry matter. Breeding does get about 75–90% of maintenance energy at mating. Twin-rearing does get about 65–75% of what they need. Males of 15–24 kg barely gain.
2. **Bucks are never separated from the does.** Bucks never leave BREEDING (`backend/app/models/lifecycle.py:34-68`; `docs/domain.md:26-34`). Quarantine releases every bought animal, bucks included, into the doeling pen (`backend/app/services/tasks.py:549-559`).
3. **Newborn support is a day late.** The colostrum/kid-support duty falls due the day after kidding, and only if a kid is marked rejected or given no colostrum (`backend/app/services/kidding.py:388-428`). Orphans go onto the pen ration with no milk.
4. **The Bakrid hold targets the wrong males.** The advisory counts males whose date of birth plus 9 months falls in the 2 months before the festival (`backend/app/services/dashboard.py:38-98`). Those males are 9–11 months old on the day. The simulation also adds +35% to every sale in the festival month.
5. **Males under 8 months cannot be sold.** The sale is refused outright (`backend/app/api/animals.py:1251-1261`).
6. **The finisher and creep risk urinary stones.** Their Ca:P is inverted, about 0.6–1.4:1 on the reviewers' book-value estimate, and they contain no salt or limestone (`backend/app/seed.py:132-146, 193-203`).
7. **Concentrate goes to the wrong animals** (`backend/app/models/feed_rules.py:115-136`).
   - The dry-doe ration is about 38% concentrate (dry-matter basis) all year.
   - The flush adds only about 60 g and stops at mating.
   - Doelings eat the lactating mix.
8. **The health calendar over-doses adults and under-serves kids.**
   - PPR and goat pox are given to the whole herd every year.
   - Two pre-kidding ET doses are given in every pregnancy.
   - Black Quarter and Johne's show as overdue.
   - Drenching is blanket, in January and June.
   - Kids get no duties triggered by their age.

**What is missing**
- Feeding and breeding decisions driven by body condition score (BCS).
- A day 40–55 pregnancy scan that counts fetuses, so feeding can follow litter size.
- Buck soundness checks and fertility tracked per sire.
- Culling criteria.
- A hospital pen.
- Targeted worm control.
- A summer heat and fodder-conservation protocol.
- KPIs for output and efficiency.

The planning model has the same gaps. It prices a diet with 5–20% concentrate while the farm's recipes feed 37–66%. It books 15% kid mortality as its base case. It cannot test the levers that move value most: labour productivity, crop-residue grazing and kid survival.

**What it adds up to.** At the model's defaults, each doe would wean about 1.81 kids and sell about 31–33 kg of young stock a year, with feed costing about ₹248–293 per kg sold. The targets in section 6 (at least 2.0 kids weaned, at least 40 kg sold, feed at or below ₹200 per kg) come mainly from fixing three things: feeding, kid survival and control of joining. Each 5-point cut in pre-weaning mortality adds about 0.1 kids weaned, or about 2.4 kg sold, per doe per year.

---

## 2. Research quality score: 55/100

| Area (weight for this objective) | Score | Reason |
|---|---:|---|
| Breed biology and parameters (15%) | 85 | Numbers match Indian Osmanabadi data; a few presets and comments need fixing |
| Nutrition and feeding (25%) | 45 | Stage logic matches NIANP, ICRISAT and MLA guidance; the dry-matter basis, concentrate allocation and minerals are wrong |
| Reproduction management (15%) | 55 | Weight/age gates and intervals right; no buck control, BCS, fetal count or joining windows |
| Kid rearing and survival (15%) | 50 | Creep, weaning age and records right; newborn timing, orphan care, kid rations and weaning by date wrong |
| Health and biosecurity (10%) | 60 | Strong quarantine and withdrawal framework; calendar over-doses adults, under-serves kids and drenches blanket |
| Economics and market (10%) | 60 | Policy facts verified; Bakrid scope, single price, cost bases and optimiser objective wrong |
| KPIs and measurement (10%) | 30 | Output and efficiency KPIs absent; existing ones mis-defined |
| **Weighted** | **55** | |

This score is my judgement, weighted toward what drives kg sold per doe and margin per rupee. On its own, the breed research would score in the 80s. The total is pulled down by implementation errors, and they sit in the highest-impact areas. With changes 1–5 in place I would expect roughly the mid-70s *(my estimate)*.

---

## 3. Do now (before mid-January 2027)

1. **Decide on NLM-EDP before any more building or stocking.** The scheme supports greenfield (new) projects only. The smallest unit is 100 does + 5 bucks, with a ₹10 lakh subsidy at 50% of capital cost. The grant halves the capital needed but does not make a loss-making unit profitable.
2. **Quarantine the animals arriving now properly** (change 9):
   - a vet-prescribed drench from several drug classes, at goat doses, with an egg-count check 14 days later;
   - ET+TT on arrival, or start concentrate only at least 2 weeks after ET, stepping it up over 7–10 days;
   - full two-dose ET and FMD courses inside quarantine;
   - a brucellosis test for breeding stock;
   - scan bought does and record any that arrive pregnant.
3. **Separate the bucks.** Do not release bought bucks into the doeling pen.
4. **Do not let weighing cut rations.** Until the dry-matter fix ships, offer roughage to appetite and feed the concentrate allowances in change 4 by hand.
5. **Add limestone and salt to the finisher and creep** (change 6), once the vet has confirmed the ammonium chloride dose.
6. **Give colostrum within the hour at every kidding**, including purchased does that kid in quarantine.
7. **For Bakrid on 17 May 2027, ignore the current dashboard hold count.** Only sound, intact males born on or before about 17 May 2026 (ideally January–April 2026) can qualify. Sell younger finished males at weight into the December–January peak, after Karthika masam ends (about 10 December 2026).
8. **Plan the first joinings.**
   - Does already on the farm and out of quarantine can still be served by about 6 December 2026. Their kids will be at least 12 months old at Bakrid 2028 (about 5 May 2028), though many will not yet show adult teeth.
   - Does bought now finish quarantine in January. They join in Window B (about 16 January–2 March 2027) and kid in June–July 2027, the monsoon batch. Prepare kid shelter and conserved fodder for it.
   - The first reliable Qurbani cohort comes from Window A in September–October 2027: kids in February–March 2028 for Bakrid on about 24 April 2029.
9. **Secure summer 2027 roughage.** Buy straw and stover at harvest prices (November–January) and plan 60–90 days of conserved roughage for April–June.
10. **Buy a platform scale** and start weighing kids at birth, day 60, day 90, 6 months and before sale.

---

## 4. Strengths to keep

- **Correct Osmanabadi biology.** Gestation 150 days (the breed range is 148–153), litter size 1.6, a 22 kg service weight, adult weights of 33 kg for does and 35 kg for bucks, a 0.5 sex ratio, and sensible caps for litter size and birth weight.
- **An achievable accelerated-kidding design.** Weaning at 60 days with creep from day 14, re-breeding around day 90 and a kidding interval of about 240 days. ICRISAT's Telangana Osmanabadi flock recorded a 195-day interval.
- **A guarded stage model.** Does move to the late-pregnancy pen at day 100 and to the kidding pen about 2 weeks before kidding. The birthing kit is checked 7 days before the expected kidding date. There is a kidding watch and a 30-minute dystocia rule.
- **Strong fences.** The server enforces a 45-day quarantine with an auditable release gate. Drug withdrawal blocks sale and cull. Disease holds need two people to clear.
- **Records good enough to select from.** Every kid is registered with dam, sire, birth type and birth weight. Kidding facts and death causes are coded, and there are exposure-based calibration estimators.
- **System choices that suit the market.** Males are kept intact, milk is left to the kids, 20% of does are replaced each year, there is an inbreeding fence, and does are flagged after two failed services.
- **The right feeding structure.** Feeding by stage, roughage first for new arrivals, a step-up at day 100 of gestation, a separate finisher, creep from day 14 and daily trough cleaning. Only the dry-matter basis and the amounts need fixing.
- **Sensible health choices.** No routine ORF vaccination on a clean property, a monthly weighing round, a FAMACHA round and a well-stocked birthing kit.
- **Honest economics with verified facts.** These include:
  - the Telangana Zone III wage of ₹14,000 from 1 June 2026;
  - the NLM January 2025 sheep and goat unit rules;
  - NLM insurance at a 4.5% premium, with the farmer paying 15%;
  - Bakrid on 28 May 2026 and 17 May 2027.
- **Ways to bring in local data.** Festival dates can be overridden with their provenance, the model can be calibrated from farm records, and there is an audited override path that only the owner can use.

---

## 5. The 15 highest-value changes

Changes are ranked by expected effect on kg of meat sold per doe per year and on margin per rupee of input. Change 9 and the NLM decision are urgent whatever their rank. Effort is given as S, M or L (small, medium, large).

| # | Change | Why | Expected effect | Impact | Effort |
|---:|---|---|---|---|---|
| 1 | Feed every class on dry matter: roughage to appetite plus a fixed concentrate allowance per head | Weighed pens get 1.7–2.6% of body weight as dry matter; males barely above maintenance | Males from 0–25 to 60–130 g/day; twin-rearing does from about 65% to 95–100% of need | High | M |
| 2 | Newborn protocol: colostrum within the hour, high-risk kids flagged, orphans kept on milk | Support is due the next day; misses light kids, triplets and low-milk dams | Pre-weaning loss from 15% to 8% or less, about +8% saleable output | High | M |
| 3 | Controlled joining: buck pen, 6-week windows, three-season calendar | Bucks run with does all year and in the doeling pen | Reliable dates; 2 of 3 kiddings in the best seasons; no forced third buck | High | L |
| 4 | Concentrate only in the windows that pay, set by BCS and scanned litter size | 38% concentrate in the dry-doe ration; tiny flush that ends at mating | Concentrate from 135–159 to 105–115 kg per doe-year; flush adds 10–20% to the kid crop | High | M |
| 5 | Kid health duties triggered by date of birth | ET first given at 4 months, yet kids are on 65% concentrate from day 91; coccidiosis peaks at 5–8 weeks | Fewer enterotoxaemia and coccidiosis losses for re-timing and cheap vaccines | High | L |
| 6 | Urinary-stone-safe, salt- and mineral-balanced rations | Finisher Ca:P about 0.8–1.4:1 with no salt or limestone | Ca:P about 2–2.5:1; protects intact males; cheaper protein | High | S |
| 7 | Bakrid by Qurbani eligibility: a planned cohort of 12–16-month males | Advisory holds 9–11-month males; +35% applied to every festival-month sale | About ₹3,000–5,000 or more net per eligible male; no feed spent on ineligible holds | High | M |
| 8 | Sell on weight and marginal cost of gain | Hard block on selling under 8 months; sales recorded as culls | Fewer feed days per kg; clean records; prices by channel | High | M |
| 9 | Rebuild the 45-day quarantine now | Single ET and FMD doses; grain before ET; drench never tested; no brucellosis test | A primed, worm-safe, disease-tested foundation herd | High | M |
| 10 | Measurement: fixed-age weighings, weaning by weight, refusals, feed cost per pen, KPIs | No figures for kg per doe, kids weaned per doe, feed cost per kg or margin per doe | Manage to target; catch poor doers early | High | L |
| 11 | Local feeds, fodder security, heat and water protocol | Protein is bought in; haulms unused; no summer reserve; 13:30 feed at 42–46 °C | Lower feed cost per kg; no summer shortfall; heat losses avoided | High | L |
| 12 | Targeted selective deworming | Blanket January/June rounds; FAMACHA not scored; 81–92% resistance in Indian flocks | Drenching from 100% to about 39% of animals; resistance slowed | High | M |
| 13 | Cull and replace using existing records | Only the 2-failed-services rule; random retention | Unproductive does out; best dams breed replacements | Medium | M |
| 14 | Rationalise the vaccine calendar into one versioned health plan | Yearly PPR and pox; double pre-kidding ET; BQ and Johne's shown overdue; herd rounds can be silently lost | About half the adult doses and handlings for the same protection | Medium | M |
| 15 | Price the planning model on what the farm actually does | Model prices 5–20% concentrate while the farm feeds 37–66%; uses 15% kid loss; cannot test low-input levers | Decision-grade NPV; labour, grazing and survival levers become visible | Medium | L |

### Change details

**1. Feed every class on dry matter.**
- Store dry matter, protein, energy, calcium and phosphorus for each ingredient, and compute each recipe's dry-matter %.
- Set daily dry-matter targets as % of body weight:

| Class | Dry matter, % of body weight |
|---|---|
| Dry and early-pregnant does | 2.3–2.5 |
| Does at joining | 2.8–3.0 |
| Late pregnancy | 2.5–3.0 |
| Lactation | 3.5–4.5, by litter size |
| Weaners up to 15 kg | about 4.0 |
| Growing males | about 3.5 |
| Doelings | 3.0–3.5 |
| Bucks | 2.3–2.6 |

- Give each pen two lines: roughage offered to appetite (5–15% left over) and concentrate in grams per head per day.
- The clamp may raise an allowance but never cut it below target.
- Use only weights taken in the last 35 days, per plan line.
- Measure Napier dry matter monthly (default 0.20).
- **Do not** simply scale up today's mixes; that would raise concentrate by 50–75%.

*Files:* `backend/app/models/feed_rules.py`, `backend/app/services/feeding.py`, `backend/app/models/feeding.py`, `backend/app/seed.py` plus an Alembic data migration, `backend/app/api/buckets.py`, `backend/app/simulation/{assumptions,feed,daily_ops}.py`, `docs/domain.md`. *Sources:* MLA Module 7; Feedipedia (elephant grass); ICAR-NIANP 2022; MLA B.GOA.1902.

**2. Newborn protocol.**
- Create the kid-support duty the moment a kidding is recorded, due within 1–2 hours, with an immediate alert to the person on kidding watch.
- Trigger it when any of these apply:
  - colostrum recorded as "no" or not recorded;
  - kid rejected, too little milk, or mastitis;
  - birth weight under 1.8 kg;
  - 3 or more kids;
  - twins from a first-time mother;
  - a weak or cold kid.
- The protocol:
  - first feed within 30–60 minutes;
  - colostrum of at least 10% of body weight within 24 hours, split into 3–4 feeds;
  - warm weak kids, then tube-feed them;
  - foster where possible;
  - recheck at 6–12 hours and daily to day 15;
  - check the dam at 8–12 hours.
- Keep frozen colostrum and a warming box.
- Orphans under 60 days stay on a foster doe or milk replacer, following the NIANP schedule, with creep from day 14.
- Route the kidding watch and dystocia escalation to a trained attendant, not the cleaner.

*Files:* `backend/app/services/kidding.py`, `backend/app/models/species.py`, `backend/app/schemas/kidding.py`, `backend/app/api/animals.py:1402-1445`, `backend/app/permissions.py`, `backend/app/services/notifications/service.py`, kidding page, i18n. *Sources:* ICAR-NIANP 2022; Singh et al. 2022; NC State Extension; Srivastava et al. 2025.

**3. Controlled joining.**
- **Buck pen.** Add a BUCKS pen with moves to and from BREEDING. Send released males there, and stop counting the doeling pen (FOUNDATION) as a sire pen.
- **Joining records.** Record each joining: window, sires, does, and the dates bucks go in and come out.
- **Buck effect.** Keep bucks out of the does' sight and smell for at least 3–4 weeks before each window.
- **Heat detection.** Use a teaser or a marking harness, with checks twice a day on days 17–25 and 38–46, and serve 12–16 hours after heat starts.
- **Buck load per joining:**
  - a mature buck takes about 25 does, or up to 30–35 in a 6-week batch;
  - a yearling takes 10–15;
  - keep at least 2 working bucks;
  - count the load per window, not pregnancies until kidding.
- **Soundness check** 7–8 weeks before each window, with an extra 250–400 g of concentrate.
- **Per-sire fertility.** Report conception per sire after each scan.
- **Buck rotation.** Replace a buck after 2–2.5 years in the herd, not at 36 months of age.
- **Planner.** It writes all of these duties.

*Files:* `backend/app/models/{enums,lifecycle,animals,constants}.py`, `backend/app/services/{tasks,breeding,cadence}.py`, `backend/app/models/feed_rules.py`, `backend/app/simulation/backward_planner.py`, `backend/app/api/planner.py`, `backend/app/seed.py`, migration, `docs/domain.md`. *Sources:* ICRISAT 2018; MLA B.GOA.1902; MLA Factsheet 7; Singh et al. 2022; ICAR-CIRG Tips; TNAU.

**4. Concentrate only in the windows that pay.** Use one table of allowances for both the farm plan and the model:

| Class or stage | Concentrate per head per day |
|---|---|
| Dry and early-pregnant does | 100–150 g, on roughage-based maintenance |
| Flush: does at BCS 3 or below, and all maidens | 300–350 g |
| Flush: does at BCS 3–3.5 | 150–200 g |
| Flush: does at BCS 3.5 or above | none |
| Last 45–50 days of pregnancy, singles | 300–350 g |
| Last 45–50 days of pregnancy, multiples | 400–500 g |
| Lactation, 1 / 2 / 3 kids | about 450 / 600 / 700 g |
| Doelings | 150–250 g, on a roughage or legume grower |
| Bucks | 100–150 g, plus 300–400 g before joining |

- Run the flush from at least 3 weeks before bucks go in until about 30 days after service, and keep it going in BREEDING.
- In RESTING, give 5–7 days of roughage-only dry-off, then at least 21 days of flush.
- Scan at day 40–55 and record each doe as empty, single, twin, or triplet or more.
- Score BCS in half points at five checkpoints.
- Doe service gate: at least 22 kg weighed within the last 30 days, plus BCS 2.5 or above. Maidens managed as a separate group may be served from 10 months.

*Files:* `backend/app/models/{feed_rules,species,animals}.py`, `backend/app/services/{feeding,animals,breeding}.py`, `backend/app/schemas/breeding.py`, `backend/app/seed.py`, `backend/app/simulation/{assumptions,feed}.py`, migration. *Sources:* ICRISAT 2018; MLA Factsheet 7; MLA B.GOA.1905; ICAR-NIANP 2022; Rathod & Dixit 2021; MSD (pregnancy determination).

**5. Kid health duties triggered by date of birth.**
- **ET(+TT)** at 6 and 10 weeks. If the dam was not vaccinated, give the first dose at 1–3 weeks and the second 4 weeks later.
- **Coccidiosis:**
  - hygiene first;
  - pen oocyst counts at about 4 and 7 weeks, and around weaning;
  - preventive treatment before the 5–8-week peak where justified, logged as a treatment with its withdrawal period.
- **PPR and goat pox** together at 4–5 months, in monthly batches so a PPR vial is used within 8 hours.
- **FMD** from 4 months, ideally in the NADCP round, plus a booster 28 days later.
- **First deworming** at least 15 days before the first vaccines; after that, based on tests.
- **Males held past 8 months** get an ET booster every 6 months.

*Files:* `backend/app/services/{cadence,health,kidding}.py`, `backend/app/seed.py`, `backend/app/models/species.py`, `backend/app/permissions.py`, i18n. *Sources:* NSW DPIRD (pulpy kidney); ICAR-CIRG health calendar; MSD (coccidiosis); Singh & Bandyopadhyay 2015; Zoetis label (commercial).

**6. Urinary-stone-safe, mineral-balanced rations.**

| Ration | Changes |
|---|---|
| Finisher | Limestone 1–1.5%, salt 0.5–1%, ammonium chloride about 0.5% of dry matter (vet sets the dose; target urine pH 6.0–6.5); DORB at most 3%; cut part of the DDGS; low-phosphorus trace-mineral premix; protein 14–16% of dry matter; concentrate at most 50% of dry matter |
| Creep | Soya about 22%, limestone 1.5%, salt 0.5–1% |
| Lactating | Limestone about 1%, salt 0.5–1% |
| Every concentrate | 2% area-specific mineral mixture plus 1% salt |

Also provide a free-choice mineral lick and cool water. Add UROLITHIASIS and BLOAT/ACIDOSIS as death codes. Lab-check every recipe.

*Files:* `backend/app/seed.py` plus a data migration, `backend/app/models/{enums,feed_rules}.py`, `backend/app/services/simulation_calibration.py`. *Sources:* MSD (urolithiasis); University of Maryland Extension; MLA Module 7; NDDB mineral specification; Langston University.

**7. Bakrid by Qurbani eligibility.**
- Flag sound, intact males that will be at least 12 months old on festival day. Prefer 13–16 months, two permanent incisors and about 28–30 kg or more.
- At weaning, tag a Qurbani stream from the best males born in February–March, and exempt them from SELL suggestions.
- Show the cost of holding each male against the expected premium, and sell 1–3 weeks before the festival.
- Younger males go to the weight-based sale.
- In the simulation:
  - apply the festival uplift only to eligible animals (sensitivity 25–60%);
  - cost holds at the real ration;
  - store festival dates and derive the months when the model runs;
  - the planner targets males of 12–15 months.

*Files:* `backend/app/services/dashboard.py`, `backend/app/api/dashboard.py`, `backend/app/simulation/{market,engine,assumptions,backward_planner,optimization}.py`, `backend/app/api/planner.py`, i18n, `docs/domain.md`. *Sources:* Darul Ifta Deoband; Matika et al. (FAO-hosted); Penn State Extension; Oklahoma State; Deccan Chronicle 2026.

**8. Sell on weight and marginal cost of gain.**
- Replace the hard 8-month block with a warning the owner can confirm. Keep the quarantine and withdrawal fences.
- A male is market-ready when either:
  - he reaches the buyer's target weight (default 24 kg, adjustable 22–28) from 6 months old; or
  - his gain over 4 weeks falls below breakeven, about 40–45 g/day at current prices.
- Raise an overdue alert above 9–10 months or 28 kg, unless the male is Qurbani-tagged.
- Suggest SELL for surplus doelings at 6–9 months and for cull does.
- Weigh every animal sold, and record the channel, buyer type and teeth class.
- Use one rule everywhere: the farm, the engine, the daily operations and the optimiser.

*Files:* `backend/app/api/animals.py`, `backend/app/models/constants.py`, `backend/app/services/dashboard.py`, `backend/app/schemas/animals.py`, `backend/app/simulation/{engine,daily_ops,optimization}.py`, `docs/domain.md`. *Sources:* ICAR-CIRG GMP; MLA Factsheet 2; MLA Module 7; Telangana Today 2026.

**9. Rebuild the 45-day quarantine.** This covers section 3, item 2, plus:

| Day | Action |
|---|---|
| 1 | Exam record and a baseline egg count |
| 1–3 | Rest; extend to 5–7 days after long or summer transport |
| 10 | PPR and goat pox together |
| about 17 | Egg-count reduction check (at least 95% means the drench works); ET+TT and FMD first doses |
| about 42 | ET+TT and FMD boosters |
| 40–44 | Vet sign-off before release |

- Release males to the buck pen.
- Record does that arrive pregnant.
- Drop the routine liver tonic.
- Offer a 30-day track for certified stock.
- Fill and empty the quarantine ward as a single batch.
- Keep quarantined animals out of herd rounds.

*Files:* `backend/app/models/helpers.py`, `backend/app/models/{feed_rules,purchases}.py`, `backend/app/services/{purchases,tasks,breeding}.py`, `backend/app/schemas/purchases.py`, `backend/app/permissions.py`, `backend/app/seed.py`, i18n. *Sources:* WormBoss quarantine drenches; Manikkavasagan et al. 2013; MSD (anthelmintic safety); NSW DPIRD; DAHD NADCP; ICAR 2020 vaccine compendium.

**10. Measurement.**
- Weigh at fixed ages.
- Wean on weight and record the weight.
- Track growth against target, using AICRP field means as alarm floors, and flag poor doers.
- Record feed refusals per pen and shift.
- Cost feed per pen and class.
- Build the KPI set in section 6, with targets.
- Report gross margin per doe, and mortality by stage, cause and season.
- Calibrate the model from the same data.

*Files:* `backend/app/services/{cadence,kidding,tasks,feeding,finance,simulation_calibration}.py`, `backend/app/models/feeding.py`, `backend/app/schemas/feeding.py`, `backend/app/api/{dashboard,owner}.py`, the dashboard, reports and owner pages. *Sources:* MLA Factsheets 1 and 7; MLA Module 7; University of Maryland Extension (weaning); NARI AR 2024-25.

**11. Local feeds, fodder security, heat and water.**
- **Local feeds.** Make any roughage dispensable and add local ingredients: groundnut haulms, red-gram and soybean straw, maize stover, urea-treated paddy straw, sugarcane tops, gram chuni, broken rice, jowar and local oilcakes.
- **Tree fodder.** Plant a 0.25–0.5-acre tree-fodder bank of subabul (at most 30% of diet dry matter), gliricidia and sesbania.
- **Recipes.** Make them farm-editable and versioned, with a composition table and least-cost suggestions within inclusion limits. Check DDGS and oilcakes for aflatoxin.
- **Fodder security.** Keep a 12-month fodder budget, ensile the monsoon surplus for 60–90 days of April–June feed, and buy straw at harvest.
- **Summer schedule.** Feed at about 06:00, 17:30 and 20:30. No concentrate between 11:00 and 16:00, and no handling between 10:00 and 16:00. Shade the troughs and check them 3–4 times a day.
- **Water.** Test it once a year.

*Files:* `backend/app/models/{feeding,constants,feed_rules}.py`, `backend/app/api/feeding.py`, `backend/app/services/{feeding,cadence}.py`, `backend/app/seed.py`, feeding pages, en/te i18n, `backend/app/simulation/{assumptions,engine}.py`. *Sources:* ICAR-NIANP 2022; Rathod & Dixit 2021; Feedipedia (leucaena, elephant grass); MLA Module 7; Sejian et al. 2021; Dairy News (Telangana fodder deficit).

**12. Targeted selective deworming.**
- Add fields for FAMACHA score, BCS, dag score and egg count. Trained stockpersons score at each weighing.
- Make decisions pre-monsoon (late May–June) and post-monsoon (September–October), based on pen egg counts.
- Treat FAMACHA 4–5 always, and 3 in vulnerable animals. Leave healthy adults untreated.
- Dose by weight at goat rates.
- Run a drench-resistance test in year 1, then every 2–3 years.
- Drop the January round.
- Flag animals that keep needing treatment for culling.

*Files:* `backend/app/models/health.py`, `backend/app/schemas/health.py`, `backend/app/services/{cadence,health_rounds,health}.py`, `backend/app/permissions.py`, `backend/app/api/tasks.py`, `backend/app/seed.py`. *Sources:* Thomas & Syamala 2015; Kaplan et al. 2004; ICAR-CIRG health calendar; Manikkavasagan et al. 2013; Singh R et al. 2017; WormBoss.

**13. Cull and replace using existing records.**
- Prompt a cull review at weaning and before each joining, using the criteria in section 6. Aim to cull 15–20% a year.
- Rank replacements within their birth batch on:
  - the dam's litter size;
  - weight at 60 days and 6 months;
  - the dam's milk and mothering.
- Keep about 0.25–0.35 doelings per doe per year and sell the rest by weight.
- Flag the top 1–2 twin-born males in each batch as "retain as sire".
- Bring in an unrelated recorded buck every other generation, and refuse matings with expected inbreeding of 12.5% or more.

*Files:* `backend/app/services/{breeding,kidding,dashboard}.py`, `backend/app/api/dashboard.py`, `backend/app/models/animals.py`, `backend/app/simulation/{engine,assumptions}.py`. *Sources:* ICAR-CIRG Tips; MLA B.GOA.1905; ICAR-CIRG GMP; NARI AR 2017-18; TNAU.

**14. Rationalise the vaccine calendar.** Keep one versioned health-plan table.

| Vaccine | Adult schedule |
|---|---|
| PPR | Every 3 years, November–February, on the AHD campaign |
| Goat pox | Every 2–3 years, or at the free AHD camp |
| FMD | Every 6 months, on the NADCP district dates |
| ET(+TT) | Booster in late May–first week of June, after the Bakrid lots leave; plus November for held males and bucks |
| Pre-kidding ET | One booster about 28 days before the expected kidding date, for does already vaccinated |
| Black Quarter, Johne's, standalone tetanus | Off |
| HS, CCPP, anthrax | Only on district advice |

- Exclude ineligible animals automatically.
- Deduplicate herd rounds by series, not by title text.
- Keep a cold-chain log.

*Files:* `backend/app/seed.py`, `backend/app/services/{cadence,breeding,health_rounds,health}.py`, migration, `docs/domain.md`. *Sources:* ICAR-CIRG health calendar; Singh & Bandyopadhyay 2015; ICAR 2020 vaccine compendium; Zoetis label; DAHD NADCP.

**15. Price the planning model on what the farm actually does.**
- Use one ration-policy table for farm and model, and make growth respond to energy intake.
- Mortality and escalation:
  - kid mortality 0.10 as base and 0.15 as the stress case;
  - one common 5% cost and price escalation.
- Prices: tier them by channel and animal class, with ₹320, ₹350 and ₹400 per kg cases until there are at least 5 of your own weighed sales.
- Costs:
  - insure adults at market value, with the NLM premium share and claims;
  - cost vet work per round;
  - add land rent;
  - cost sheds by floor space;
  - make labour depend on the system and equipment.
- Rebuild the semi-intensive option.
- Optimise on unlevered NPV and efficiency, with DSCR (debt-service cover) as a constraint.
- Calibrate growth from females only.
- Add an NLM-EDP 100 + 5 greenfield scenario.

*Files:* `backend/app/simulation/{assumptions,engine,feed,defaults,daily_ops,market,optimization,explain,subsidy}.py`, `backend/app/services/simulation_calibration.py`, `frontend/src/lib/simulation-field-help.ts`, i18n. *Sources:* MLA Factsheet 1; NLM January 2025 guidelines; KLDB NLM SOP; Deccan Chronicle 2025 (Nizamabad leases); Rathod & Dixit 2021.

---

## 6. KPI framework

### Headline outcomes (review monthly, rolling 12 months)
| KPI | Target | App today |
|---|---|---|
| Live weight sold per doe per year | at least 40 kg (stretch 45); the model default is about 31–33 kg | Not computed |
| Kids weaned per doe per year | at least 2.0 (stretch 2.2) | Not computed |
| Weaning % and turn-off % per doe joined | about 125–130% weaned per joining *(target derived here)* | Not computed (no joining record) |
| Feed cost per kg live weight sold | at most ₹200, i.e. 55% of a ₹370 price (stretch ₹160); the model default is about ₹248–293 | Not computed |
| Cost of production per kg, and gross margin per doe | Cost below the realised price (the default cash cost is about ₹393 against ₹370); margin positive and rising | Not computed (the per-animal P&L excludes feed) |

### Reproduction
| KPI | Target | App today |
|---|---|---|
| Kidding interval; kiddings per doe-year | 225–245 days; about 1.5 at maturity (plan about 1.3 for a new herd); flag does over 300 days | Not computed |
| Pregnancy (scan) % per joining | at least 90% | Partial: conception per service exists, with no joining denominator |
| Conception per service, by sire | about 75% planning value; check any buck more than 15 points below the herd mean | Herd level only |
| Litter size at birth; fetuses per pregnant doe | 1.6–1.8; about 45–50% multiples | **Wrong definition**: counts kids still alive (`backend/app/api/dashboard.py:667-709`) |
| Age at first kidding | about 14–15 months | Not computed |
| Pregnancy loss % | under 5%; investigate above 5%, or 2 or more abortions within 30 days | Not computed |

### Survival
| KPI | Target | App today |
|---|---|---|
| Stillbirth % | at most 3% | Computed |
| Pre-weaning mortality of live-born kids, split days 0–15 and 16–60 | at most 8% (stretch 5%); alert above 10% over 90 days, or above 15% in one batch | Partial: mixes in stillbirths; no split by stage, cause or season |
| Colostrum confirmed within 1 hour | at least 95% of kids | Data partly captured; no KPI |
| Mortality from weaning to sale; adult mortality | at most 3–4%; adults at most 3–5% a year | Not computed (deaths by month only) |

### Growth and sale
| KPI | Target | App today |
|---|---|---|
| Birth weight; weaning weight | Birth about 2.4–2.6 kg (under 1.5 kg is high-risk); weaning at least 7.5–8 kg, herd target 9–10 kg | Birth weight optional; weaning weight not recorded |
| Average daily gain by class | Pre-weaning about 90–110 g/day; males after weaning at least 70–100 g/day (alarm below 50); doelings about 40–50 g/day for 22 kg at 12 months, or 70–90 g/day for 22 kg at 9 months | Partial: one farm-wide average that includes adults |
| Sale weight and age, by stream | Meat stream: 22–25 kg at 6–9 months. Qurbani stream: at least 12 months on the day (13–16 preferred), about 28–30 kg or more | Hard 8-month block; no Qurbani stream |

### Input efficiency
| KPI | Target | App today |
|---|---|---|
| Feed cost per kg gained (finishers, per pen) | Marginal cost of gain below 70–80% of the net live price; breakeven gain about 40–45 g/day | **Wrong basis**: farm feed purchases divided by gain |
| Concentrate per doe-year | Doe alone about 105–115 kg (now 135–159); including progeny about 240 kg (now about 390) | Not computed |
| Dry matter offered against target; refusals | At least the class target; roughage refusals 5–15%, concentrate about 0% | Not captured |
| Labour | 50–60 does per attendant with manual work, 80–100 with labour-saving equipment *(target, no Indian source)* | Not computed |
| Parasite control | About 40% or fewer animals treated per round; drench efficacy at least 95% | Not computed |
| Health cost per kg sold | Track and reduce | Not computed |

### Condition and herd structure
| KPI | Target | App today |
|---|---|---|
| BCS at joining, scan, about day 100, kidding and weaning | Joining 2.75–3.5 (gate 2.5); pregnancy 3–3.5; never below 2 in lactation; bucks 3–3.5 | Field stored but unused |
| Culling and replacement | 15–20% culled a year on recorded criteria; about 0.25–0.35 replacement doelings per doe-year | Only the 2-failed-services rule exists |

**Cull-review criteria** (applied at weaning and before joining):
- weaned no kid in two kiddings;
- mastitis, a blind teat or a pendulous udder;
- a broken mouth or chronic lameness;
- a second difficult or caesarean kidding, or a prolapse;
- two abortions;
- three failed services after the sire has been checked;
- BCS below 2 for a long period, or FAMACHA 4–5 again and again;
- kidding interval over 300 days;
- age about 72 months.

---

## 7. Seasonal management calendar

### Joining and kidding windows
| Window | Buck check / bucks away from does | Flush from | Bucks in–out | Scan | Kidding | Weaning (by weight) | Role |
|---|---|---|---|---|---|---|---|
| **A** | late July / mid–late August | about 28 Aug | about 18 Sep–2 Nov | mid-December | 15 Feb–31 Mar | mid-April to May | **Qurbani cohort** for the Bakrid about 13–15 months later |
| **B** | late November / mid-December | late December | about 16 Jan–2 Mar | mid-April | 15 Jun–31 Jul | mid-August to September | Monsoon batch with the highest risk: protect it, or let thin does skip it |
| **C** | late March / late April | late April | about 18 May–2 Jul (June if the May heat is severe) | mid-August | 15 Oct–30 Nov | mid-December to January | Best-survival batch; its males reach weight in June–August |

On the 8-month cycle each doe rotates through all three windows. She joins in A, then C, then B, then A again. A doe that misses a window waits 4 months, not 8.

Bakrid moves about 11 days earlier each year. The app's embedded calendar gives 17 May 2027, 5 May 2028, 24 April 2029, 14 April 2030 and 3 April 2031; confirm each one locally. Re-check Window A every year: the last kid must be at least 12 months old on festival day. By about the 2030 joining, Window A must start earlier.

### Month by month
| Month | Breeding and kids | Health | Feed, heat and water | Market |
|---|---|---|---|---|
| **January** | B bucks in about 16 Jan; flush continues through joining; A does reach day 100, so feed them by litter size; wean C kids by weight; C kids' ET dose 2 | Monthly weighing, BCS and FAMACHA; no blanket drench unless egg counts justify it; adult PPR if the 3-year cycle is due | Buy straw and stover at harvest | Sankranti and post-Karthika high *(general knowledge)*; sell finished males; confirm Qurbani-eligible males |
| **February** | B joining runs to 2 Mar; A kidding starts about 15 Feb: same-hour colostrum, 15-day watch list; lactating does fed by litter size | Post-winter external-parasite check; clean pens between batches; C kids' PPR and pox (Feb–Apr) | Confirm 60–90 days of roughage stored for April–June | Plan sales of surplus stock before summer |
| **March** | B bucks out about 2 Mar; buck check and supplement for C; A kids: oocyst count and coccidiosis prevention, ET dose 1 at 6 weeks | FMD only if the NADCP round falls now | Summer feeding times on days of 38 °C or more; green fodder prices rise | Weigh and check teeth of Qurbani candidates (born on or before about 17 May 2026 for Bakrid 2027) |
| **April** | Scan B mid-April; B does reach day 100, so feed them by litter size from conserved feed; start the C flush; wean A kids by weight; A kids' ET dose 2 before the day-91 finisher | Avoid weaning-week stress | Full heat protocol: shade, troughs checked 3–4 times a day, up to twice the water, foggers | No handling or treatment of Qurbani lots for 3–4 weeks before Bakrid; check withdrawal periods. Bakrid falls in April from 2029 |
| **May** | C bucks in about 18 May (June if very hot); A males onto the finisher at least 2 weeks after ET dose 2 | After the Bakrid lots leave: ET(+TT) booster round; HS only if the DVO advises; pre-monsoon worm decision | Deepest feed gap: feed silage and hay, buy straw at harvest, carry no surplus stock | **Bakrid** (17 May 2027; about 5 May 2028): sell eligible males 1–3 weeks before; load in cool hours |
| **June** | C joining runs to 2 Jul; **B kidding (monsoon)**: dry raised bedding, warmth, checks twice a day to day 15 | Finish the ET round and worm decision by the first week of June; A kids' PPR and pox (Jun–Aug); footbath if foot scald appears | Introduce monsoon green gradually; avoid young sorghum regrowth (prussic acid) | Ashada Bonalu *(general knowledge)* |
| **July** | C bucks out about 2 Jul; buck check and supplement for A; B kids: oocyst counts, ET at 6 and 10 weeks | **Haemonchus peak**: FAMACHA every 2–3 weeks, pooled egg counts every 4–6 weeks, targeted treatment | Napier at peak (cut at 45–60 days): make silage or hay; dry roughage at its dearest | Shravana dip *(general knowledge)*: avoid selling |
| **August** | Scan C mid-August; bucks kept away from does, and A flush starts; wean B kids by weight with coccidiosis cover | Worm surveillance continues; hospital pen for pneumonia and scours | Keep making silage; check stored feed for mould and aflatoxin | C males reach weight in the price low: sell on weight, or hold briefly for Dasara only if gain still pays |
| **September** | **A bucks in about 18 Sep** (Qurbani cohort) | FMD if the NADCP round falls now; post-monsoon worm decision; drench-resistance test (year 1, then every 2–3 years) | Post-monsoon green flush; complete silage stocks | **Dasara** *(Sep–Oct, general knowledge)*: sell finished males; do not buy stock in festival windows |
| **October** | A joining runs to 2 Nov; **C kidding** (the best season) | External-parasite check before winter; B kids' PPR and pox (Oct–Dec); yearly brucellosis screen *(suggested month)* | Plentiful green fodder for C does with kids | Dasara |
| **November** | A bucks out about 2 Nov; buck check and supplement for B; C kids' ET dose 1 | ET booster for held males and bucks; adult goat pox every 2–3 years; adult PPR every 3 years | Buy paddy straw and stover at harvest | **Karthika masam** (10 Nov–10 Dec 2026): avoid selling |
| **December** | Scan A mid-December; bucks kept away from does, and B flush starts; wean C kids | Disinfect sheds; yearly herd-health plan review with the vet | Dry season: FAMACHA monthly | **December peak**: sell finished males; tag the Qurbani stream |

**Every month:**
- Weigh on schedule, and score BCS, FAMACHA and feet at each weighing.
- Check for lice, ticks and mange.
- Record feed refusals and feed cost per pen.
- Review KPIs against target.
- Clean troughs daily, and check water at least twice a day (3–4 times in April–June).
- Keep the hospital pen ready.
- Record every death with its cause and age.

---

## 8. Australian practice: what transfers and what does not

Osmanabadi does weigh about 33 kg; Boer does weigh 60–75 kg. Australian **principles** transfer; most Australian **numbers** do not.

| Australian or international practice | Use here? | How |
|---|---|---|
| Short, defined joinings, with bucks removed afterwards (MLA B.GOA.1902) | **Yes** | 6-week windows and a buck pen (change 3) |
| Scan about 6 weeks after bucks come out; group does by litter size (MLA Factsheet 7) | **Yes** | Day 40–55 scan; feed multiples more (change 4) |
| Condition score 3–3.5 in pregnancy, never below 2 in lactation; rising plane of nutrition at mating (MLA Factsheet 7) | **Yes** | Half-point BCS at five checkpoints |
| Ration and cost on dry matter; feed cost of gain as the key KPI (MLA Module 7) | **Yes** | Changes 1 and 10 |
| Pregnancy, kidding and weaning % per doe joined; turn-off % (MLA Factsheet 7) | **Yes** | KPI framework |
| Quarantine drench with several drug groups, then an egg count 14 days later (WormBoss) | **Yes** | Change 9 |
| Targeted treatment, leaving some worms untreated; test drenches every 2–3 years (WormBoss) | **Yes** | Change 12 |
| Hospital pens; a herd-health plan made with a vet (Australian goat welfare standards) | **Yes** | Hospital pen; yearly plan review |
| On entry: hay for 3–4 days, then starter and intermediate rations, with a 5-in-1 vaccine (MLA Module 7) | **Yes** | Stepwise concentrate and ET on arrival |
| Boer weights and growth of about 200 g/day | **No** | Osmanabadi: about 70–100 g/day for males after weaning; 33 kg does |
| Early weaning at about 10 kg | **The number, no** | Use at least 7.5–8 kg (at least 2.5 times birth weight) |
| Bucks at 1.5–2% of does (large bucks, intensive systems) | **The number, no** | About 1 mature buck per 25 does per joining (Indian sources) |
| Lot feeding for 35–42 days at most | **The principle, yes; the number, no** | An Osmanabadi trial found 50% concentrate for 90 days most profitable; let feed cost of gain decide |
| Scrotal circumference over 25 cm at 14 months | **The number, no** | Build a local reference |
| "85% equity or greater" | **No** | This is a long-run farm-business test; NLM needs only 10% margin money |

---

## 9. Confirm locally before relying on it

| What to confirm | Ask |
|---|---|
| 2027 dates for NADCP FMD and for the PPR, pox and deworming camps; whether yearly PPR camps are insisted on | DVO / AHD Nizamabad |
| Whether HS (and contact with cattle or buffalo), anthrax and CCPP are present locally, and whether a CCPP vaccine is available | DVO; PVNR TVU |
| Vaccine labels: ET+TT booster interval, whether goat pox needs a booster, PPR vial size and the 8-hour limit, cold chain | DVO; supplier |
| Which dewormer classes still work (egg-count reduction test), goat dose rates, an egg-count service, FAMACHA training | PVNR TVU parasitology; district lab |
| Brucellosis testing for purchased stock and yearly screening; Johne's screening | District lab; PVNR TVU |
| Registered coccidiostats and doses; withdrawal periods of every product, especially before Bakrid | DVO; DAHD treatment guidelines and labels |
| Ammonium chloride dose and urine-pH checks; a mineral mixture that meets the NDDB AP & Telangana specification | DVO or nutritionist; NDDB |
| **Lab analysis**: Napier dry matter at your cutting age; protein, calcium and phosphorus of the finisher, creep and lactating mixes; phosphorus in DORB and DDGS; aflatoxin | PVNR TVU animal nutrition; KVK Nizamabad |
| Local ingredient prices per kg of dry matter and per kg of protein | KVK; feed dealers |
| Napier variety and yield on your land; summer water; silage equipment; how to establish tree fodder | KVK Nizamabad |
| Water quality: TDS, sulfate, nitrate+nitrite and fluoride (fluoride is a known problem in parts of Telangana *(general knowledge)*) | District water lab |
| Live-goat prices by channel and weight class, and the real effect of Dasara, December, Karthika and Bakrid at farm gate | Traders; your own weighed sales |
| What Qurbani buyers require (age, two teeth, intact, weight, colour) and the exact date each year | Traders; mosque committees |
| When permanent incisors erupt in your own kids (the 14-month figure is from Zimbabwean goats) | Your own records |
| Whether the monsoon (B) kidding window can be protected on your site | KVK; DVO |
| Where to get recorded, unrelated Osmanabadi bucks or semen | NARI Phaltan (AICRP Osmanabadi unit) |
| Whether joining maidens from 10 months works here: pilot it first and watch first-kidding survival | Your records; the vet |
| Shed cost per sq ft at the space norms; predator-proofing against stray dogs | Local builders; KVK |
| NLM-EDP greenfield status and documents; whether NLM insurance runs in Telangana; AHIDF and KCC terms | NLM State Implementing Agency / DAHD; your bank |
| Your wage zone; does per attendant with equipment; local land lease rate | Labour Department; neighbouring farmers |
| Access to crop-residue grazing, herder availability and worm pressure | KVK Nizamabad |

---

## 10. Evidence notes and limits

- **Sources for each kind of finding.** Breed numbers come from Indian sources: ICAR-CIRG, ICAR-NIANP, ICRISAT Telangana, NARI, TNAU, and Rathod & Dixit. Management principles come from Australia and international guidance: MLA, WormBoss, the Australian welfare standards and the MSD Veterinary Manual. No Boer numbers were transferred.
- **Ration figures are estimates.** Ration composition, Ca:P and the energy balances are the reviewers' book-value estimates. Get a lab analysis before reformulating.
- **Local prices and costs are unverified.** There is no official Nizamabad series for live-goat prices, seasonal swings, labour norms, shed costs or drought frequency. ₹370/kg and the +35% Bakrid uplift are unverified for farm-gate sales. Calibrate them from your own weighed sales.
- **Mortality data are not Osmanabadi-specific.** No Osmanabadi kid-mortality series was found. The risk factors come from CIRG's 10,013-kid Barbari dataset. Incisor timing comes from Zimbabwean goats.
- **NPV changes are probes.** The NPV changes quoted are read-only probes of the model. They are targets to test, not facts.
- **What I added from general knowledge:**
  - the months of Dasara, Sankranti, Shravana and Ashada Bonalu;
  - the S/M/L effort scale;
  - the derived target of 125–130% weaned per joining;
  - the suggested month for brucellosis screening;
  - the fluoride note;
  - the mid-70s estimate for the score after changes 1–5.

### Key sources
- ICAR-CIRG (2019) Tips for Commercial Goat Farming. https://www.cirg.res.in/assets/downloads/training/Tips%20for%20goat%20farming.pdf
- ICAR-CIRG, Good Management Practices for Profitable Goat Farming. https://www.cirg.res.in/assets/downloads/Technology/extension/English_scientific%20goat%20farming.pdf
- ICAR-CIRG Annual Goat Health Calendar. https://www.cirg.res.in/assets/downloads/hcalender.pdf
- Singh MK et al. (2022) Indian J Anim Sci 92(9):1081-1087. https://doi.org/10.56093/ijans.v92i9.124839
- Rao SBN et al. (ICAR-NIANP) (2022) Indian Farming 72(03):35-37. https://epubs.icar.org.in/index.php/IndFarm/article/download/114097/47098/325729
- ICRISAT (2018) Goat management flyer. https://oar.icrisat.org/10988/1/Flyer%20Goat%20Management_Final.pdf
- Rathod P, Dixit S (2021) Indian J Anim Sci 91(6):499-504. https://doi.org/10.56093/ijans.v91i6.115455
- NARI Phaltan Annual Report 2024-25 (AICRP Osmanabadi). https://nariphaltan.org/AR2025.pdf
- TNAU Agritech: Goat rearing. https://agritech.tnau.ac.in/farm_enterprises/Farm%20enterprises_Goat%20rearing.html
- Srivastava A et al. (2025) Indian J Anim Res 59(8):1428-1432. https://arccjournals.com/journal/indian-journal-of-animal-research/B-4952
- Singh RP, Bandyopadhyay SK (2015) PPR vaccine. https://pmc.ncbi.nlm.nih.gov/articles/PMC4663708
- ICAR (2020) Vaccines for Livestock and Poultry. https://icar.org.in/sites/default/files/Circulars/Vaccines%20for%20Livestock%20and%20Poultry%20%281%29.pdf
- DAHD NADCP Operational Guidelines. https://www.dairyknowledge.in/sites/default/files/pdfs/Operational_Guidelines_NADCP.pdf
- DAHD NLM Operational Guidelines (January 2025). https://livestock.kerala.gov.in/wp-content/uploads/2025/03/COMPREHENSIVE-OPERATIONAL-GUIDELINES-FOR-NATIONAL-LIVESTOCK-MISSION-JAN-2025.pdf
- KLDB NLM SOP (greenfield only). https://kvasu.ac.in/files/1729745670_KLDB_NLM_GUIDELINE_AUG_2024.pdf
- NDDB area-specific mineral mixtures. https://www.nddb.org/sites/default/files/pdfs/Area_Specific_Mineral_Mixture_Formulations_India_2026.pdf
- Thomas M, Syamala K (2015) Targeted selective treatment in stall-fed goats. https://epubs.icar.org.in/index.php/IJVASR/article/download/173534/63677/500711
- Manikkavasagan et al. (2013) Anthelmintic resistance. https://pmc.ncbi.nlm.nih.gov/articles/PMC4456524
- Sejian V et al. (2021) Animals 11(4):1021. https://pmc.ncbi.nlm.nih.gov/articles/PMC8065958/
- MLA Going into Goats Factsheet 1. https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/fs01-profitability-in-goat-production-final.pdf
- MLA Factsheet 2. https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/fs02-marketing-goats-final.pdf
- MLA Factsheet 7. https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/fs07-production-from-a-breeding-doe-final.pdf
- MLA Module 7: Nutrition. https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/module7-nutrition-mar2019-web.pdf
- MLA B.GOA.1902 (2019). https://www.mla.com.au/globalassets/mla-corporate/research-and-development/final-reports/2019/b.goa.1902-final-report-1.pdf
- MLA B.GOA.1905 (2020). https://www.mla.com.au/globalassets/mla-corporate/research-and-development/final-reports/2020/b.goa.1905-final-report.pdf
- WormBoss: Quarantine drenches. https://tools.wormboss.com.au/sheep-goats/tests-tools/management-tools/drench-resistance/quarantine-drenches.php
- NSW DPIRD: Pulpy kidney. https://www.nsw.gov.au/regional-and-primary-industries/livestock/health-diseases/pulpy-kidney
- Australian Animal Welfare Standards and Guidelines for Goats. https://www.integritysystems.com.au/globalassets/isc/pdf-files/australian-industry-welfare-standards-guidelines-for-goats.pdf
- MSD Veterinary Manual: Urolithiasis. https://www.msdvetmanual.com/urinary-system/noninfectious-diseases-of-the-urinary-system-in-large-animals/urolithiasis-in-ruminants
- MSD Veterinary Manual: Coccidiosis of goats. https://www.msdvetmanual.com/digestive-system/coccidiosis/coccidiosis-of-goats
- MSD Veterinary Manual: Pregnancy determination in goats. https://www.msdvetmanual.com/management-and-nutrition/management-of-reproduction-goats/pregnancy-determination-in-goats
- NC State Extension: Nutrition of newborn kids. https://content.ces.ncsu.edu/nutrition-of-newborn-kids
- University of Maryland Extension: Urinary calculi. https://www.sheepandgoat.com/urincalc
- University of Maryland Extension: Weaning. https://www.sheepandgoat.com/weaning
- Kaplan RM et al. (2004) FAMACHA validation. https://doi.org/10.1016/j.vetpar.2004.06.005
- Feedipedia: Elephant grass. https://www.feedipedia.org/node/395
- Feedipedia: Leucaena. https://www.feedipedia.org/node/282
- Darul Ifta, Darul Uloom Deoband: Qurbani age (via IslamQA). https://islamqa.org/hanafi/darulifta-deoband/23009/what-are-the-criteria-for-determining-the-age-of-a-goat-for-qurbani/
- Matika O et al.: Eruption of permanent incisors (FAO-hosted). https://www.fao.org/4/x5520b/x5520b1e.htm
- Penn State Extension: Marketing lamb and goat for holidays. https://extension.psu.edu/marketing-lamb-and-goat-for-holidays
- Deccan Chronicle (2026): Hyderabad Bakrid prices. https://deccanchronicle.com/southern-states/telangana/hyderabad-goat-sheep-prices-soar-ahead-of-bakrid-traders-say-transportation-charges-fuel-hike-1959428
- Deccan Chronicle (2025): Nizamabad lease rates. https://www.deccanchronicle.com/southern-states/telangana/nizamabad-kamareddy-farmers-ready-for-kharif-agricultural-operations-1883586
