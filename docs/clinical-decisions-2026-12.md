# Clinical decisions (December 2026)

[Documentation index](README.md) · [Clinical sign-off](clinical-signoff.md)

The research-backed clinical and husbandry decisions for an Osmanabadi meat-goat farm in Nizamabad, Telangana.

Decided 18 December 2026 by research, on the owner's instruction of 17 December 2026: decide clinical questions from Indian and international evidence for this farm, not by deferring to a vet.
Method: six topic researchers (herd vaccines, kid course, pregnancy, parasites, minerals, rations), two independent skeptics per topic (source check; local fit and animal safety), a revision per topic, an integration, a completeness critic (11 gaps), a gap-fill and a final integration.

## Summary

Vaccines. Every goat keeps FMD twice a year (1 March and 1 September) and one ET (with tetanus) injection before the rains (1 May). PPR and goat pox move to one cool-season handling on 15 December, and adults repeat them only every 3 years, since one dose lasts years; government camp doses count. Kids get ET at 2 months plus a booster, then FMD, PPR and goat pox together at 4 months, an FMD booster a month later and one more PPR and pox dose from 7 months. Growing stock on concentrate get an ET booster every 3 to 4 months. CCPP and HS injections stop: no CCPP vaccine is licensed in India, and HS here is a cattle disease. They return only if local tests find them.

Pregnant does. One ET+tetanus injection 4 to 6 weeks before kidding protects the doe and, through her first milk, her kids; her richer late-pregnancy feed waits until it works. No goat pox while a doe may be pregnant, no PPR for already-vaccinated does until after kidding, and no injection in the 2 weeks either side of kidding.

Worms. No calendar drenching. Eyelid checks every 2 weeks in the rains and around kidding, pooled dung counts in February, June, August and October, and drenches only for goats and pens over set limits; the app fills in goat doses and meat withdrawal days.

Bought animals. 45 days apart: a four-drug drench checked by a dung test, two-dose ET and FMD courses, PPR, and on day 30 a brucellosis test and pregnancy scan.

Feed. Mineral and urine-pH changes protect males from bladder stones; ration changes come in gentler steps.

Before 1 January: skip the CCPP round, work any January drench round as a check, and follow the December goat pox list.

## Decisions

### Q1

- Confidence: medium (rule); high (build order)
- First affected: 1 Jan 2027 worm round (no credit); next anniversary PPR round; 1 Mar 2027 FMD. Doc: 1 Jan/1 Mar/1 May 2027 + next PPR round.

Reach rule for programmes with a whole-herd series (FMD 1 Mar/1 Sep, ET 1 May, PPR + goat pox 15 Dec; HS/CCPP/Anthrax 1 May if enabled): a round on day S credits the latest dose only if its due date (vet/protocol next-due, else dose + repeat) reaches the next whole-herd round minus 28 days; lone first doses only until their booster date; PPR/pox doses given under 6 months only while the animal is under 7 months; dated repeats while over 28 days ahead; outbreak/programme-start rounds use fixed windows; deferred animals are owed, never credited; worm checks get no credit. Until the anniversary PPR round is deleted it credits against the coming 15 Dec.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| PRECREDIT_REPEAT_FRACTION | services/health_rounds.py | 0.5 for every programme | no credit for Deworming once its repeat is none (health-07); deleted by health-08-worm-checks |  |

Key sources:
- DAHD NADCP guidelines https://www.dairyknowledge.in/sites/default/files/pdfs/Operational_Guidelines_NADCP.pdf

Build:
- health-07
- hfu-08
- health-08-worm-checks
- herd-vaccines-01-cadence
- signoff-answers

### Q2

- Confidence: high
- First affected: Jan 2027 booster rounds; 1 Apr 2027 FMD boosters. Doc: deployment day; 1 Apr 2027.

FMD and ET (HS if enabled) are boosted at every age and from any source when the course is unboosted (one dose after merging doses under 14 days apart): target 28 days, asked from day 21 (computed) or 14 (dated); unknown history = two-dose course; no PPR or goat pox booster. Record documented doses (cards, camp slips, Bharat Pashudhan) with real dates; undocumented claims are vaccinated, not excluded. Booster rounds skip does EKD-14 to kidding + 14.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Booster cohort (_booster_due) | services/young_stock.py | exactly one valid dose; any later dose at any gap ends it | unboosted course via shared course_boosted() (BOOSTER_COUNT_MIN_DAYS 14, merge under 14 days); FMD, ET, HS if enabled |  |

Key sources:
- IIL Raksha Trivalent https://cphi-online.com/46/resourcefile/09/72/85/IIL%20Animal%20Health%20Brochure.pdf

Build:
- health-07
- hfu-08
- herd-round-deferrals-and-spacing
- dated-repeats-and-young-stock-guards

### Q3

- Confidence: high
- First affected: 1 Jan 2027 Goat Pox booster round. Doc: deployment day.

No goat pox booster: only the live Uttarkashi-strain vaccine is bought and one valid dose (from 3 months 23 days) is the primary course; first dose at 4 months with PPR; the migration closes open Goat Pox booster rounds; never buy an inactivated product. Interval and pregnancy: CAL-GOAT-POX.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Goat Pox booster_weeks / first_dose_age_months | seed.py + health-07 migration | 3.5 / 3 | None / 4 |  |

Key sources:
- IVRI Bengaluru 2025 https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf

Build:
- health-07
- signoff-answers

### Q4

- Confidence: medium
- First affected: A does at day 100 from 27 Dec 2026 (interim); B priming 16 Jan 2027; planner by 26 Apr 2027. Doc: deployment day; 1 May 2027.

One planner per pregnancy: ET+TT at the first 1st/15th session on or after the later of EKD-44 and last ET + 21 days (lands EKD-44..-28); one dose for a primed doe (two doses 14+ days apart, latest within 365 days of EKD-44), which is also her yearly ET and TT; unprimed does get dose 1 on finding (BREEDING entry test at entry + 106) and owe dose 2 at kidding + 14 if not by EKD-14. The pre-kidding dose counts as ET and TT everywhere; the May round skips does whose window opens within 60 days; no vaccine EKD-14 to kidding + 14. Day-100 move onto Flush 70:30 until 14 days after the dose (min 7 days, cap day 130). Dam BOOSTED if a boosting dose fell in EKD-44..-14 or 14-56 days before kidding.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| PRE_KIDDING_VACCINE_LEAD_DAYS / PRE_KIDDING_BOOSTER_LEAD_DAYS | services/breeding.py | 40 / 25, both doses every pregnancy | removed; planner with PRE_KIDDING_WINDOW_START_LEAD_DAYS 44, VACCINATION_SESSION_DAYS (1, 15), window end 14 |  |

Key sources:
- Zoetis Glanvac 6 for Goats https://www.zoetis.com.au/product-class/glanvac-6-for-goats.aspx
- NSA/MSD Heptavac guide https://nationalsheep.org.uk/assets/documents/heptavac-p-out-of-stock-guide.pdf

Build:
- hfu-08
- pregnancy-et-planner
- ration-steps-and-et-gates
- kidding-litter-and-colostrum
- signoff-answers

### Q5

- Confidence: low (HS default-off); high (CCPP removal, age gates)
- First affected: 1 Jan 2027 (CCPP); 1 May 2027 (ET-only). Doc: same.

HS and CCPP become CONDITIONAL, off by default: January CCPP round removed, May round ET-only, every round gated at its course age. HS turns on with cattle/buffalo/sheep-flock contact, the AHD's HS village list, a lab-confirmed type B/E P. multocida case in Nizamabad or a neighbouring district, or a farm post-mortem; then 4 months + 4-week booster and a May round. CCPP only with a PCR-confirmed species and a matching licensed vaccine. DAHD's yearly-HS advice recorded as contrary evidence.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| _CALENDAR_ROUNDS ccpp_round | services/cadence.py | month 1, all ages | removed; key kept in CADENCE_HERD_ROUND_KEYS; month 5 only if enabled |  |

Key sources:
- DAHD SVTG 3.15 https://cdnbbsr.s3waas.gov.in/s369dafe8b58066478aea48f3d0f384820/uploads/2025/10/20251023603218404.pdf
- WOAH HS card https://www.woah.org/app/uploads/2021/09/haemorrhagic-septicemia.pdf

Build:
- cadence-jan27
- health-07
- herd-vaccines-01-cadence
- herd-vaccines-02-conditional

### Q6

- Confidence: medium
- First affected: 1 Feb 2027 kids' round (C kids would get 3-month doses). Doc: deployment day.

ET at 2 months (protected dams) + booster 28 days; day-7 ET for kids of unprotected dams. FMD, PPR, goat pox together at 4 months, FMD booster 28 days later; second PPR + pox at 7 months for a first dose under 6 months, never June-September. ET steps on the 1st; FMD/PPR/pox steps from the 10th in Feb, Jun, Aug, Oct; A kids keep their July-August PPR/pox dose (explicit override of the label's monsoon line). Lead 7, catch-up 240, tolerance 14 (inactivated) / 7 (live); FMD a month after an ET step; market-ready males skip FMD steps and the second dose.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Templates (first age / booster weeks / repeat) | seed.py + health-07 migration | FMD 3/3.5/6; PPR 3/-/12; Goat Pox 3/3.5/12; ET 4/3.5/12 | FMD 4/4/6; PPR 4/-/36; Goat Pox 4/-/36; ET 2/4/12 |  |

Key sources:
- IIL Raksha PPR https://cphi-online.com/46/resourcefile/09/72/85/IIL%20Animal%20Health%20Brochure.pdf

Build:
- health-07
- hfu-08
- dated-repeats-and-young-stock-guards
- health-08-worm-checks
- kidding-litter-and-colostrum

### Q7

- Confidence: medium
- First affected: 1 Jan 2027; 1 May 2027. Doc: same.

Released batches get no CCPP or HS by default (no such rounds run; hfu-02 issues nothing). Where HS is enabled the quarantine gives it on days 18 and 40. FMD is given inside quarantine (days 11 and 40).

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| quarantine_hs_vaccine (new, conditional) | models/helpers.py; protocol builder | none | v2 days 18 and 40 where HS is enabled |  |

Key sources:
- WOAH CCPP card https://www.woah.org/app/uploads/2021/03/contagious-caprine-pleuro.pdf

Build:
- herd-vaccines-02-conditional
- quarantine-v2
- signoff-answers

### Q8

- Confidence: medium
- First affected: 1 Jan 2027 (no drench); 1 Feb 2027 first worm check. Doc: 1 Jan 2027.

No calendar drenching from 1 Jan 2027: worm checks (FAMACHA + Five Point Check, one pooled count per pen, drench only by score rules and pen limits) on 1 Jun, 1 Aug, 1 Oct for every pen and 1 Feb for late-pregnant, kidding, nursing and kid pens; from 2 months of age; AHD blanket camps declined; drench-vaccine spacing per H08-GAP.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Deworming round age gate | health_rounds.round_cohort_for_task | none (newborns listed) | 2 months via the Deworming template |  |

Key sources:
- Agrawal 2015 https://pmc.ncbi.nlm.nih.gov/articles/PMC4777808/

Build:
- cadence-jan27
- health-07
- health-08-worm-checks
- tst-scores

### Q9

- Confidence: medium (high for FEMALE_KIDS)
- First affected: Next finisher batch; calibration with A males from ~25 May 2027. Doc: none.

ACIDIFIER_CAUTION_BUCKETS = every bucket except MALE_KIDS (FEMALE_KIDS added, own warning). Ammonium chloride only in the male finisher, continuous, per-farm step 0.5 / 0.75 (default) / 0.9 kg per 100 kg; urine pH (target median 6.0-6.5) weekly while calibrating, then monthly, on 5 males eating the finisher 7+ days; two medians 7.0+ step up, two under 6.0 step down; a bunk-leftover brake steps down after poor intake.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| ACIDIFIER_CAUTION_BUCKETS | models/feed_rules.py; services/feeding.py; server-error-phrases.ts; en/te | 8 buckets (no FEMALE_KIDS) | every Bucket except MALE_KIDS |  |

Key sources:
- Senthilkumar 2001 https://epubs.icar.org.in/index.php/IJAnS/article/view/36889
- Mavangira 2010 https://pubmed.ncbi.nlm.nih.gov/21118016/

Build:
- minerals-recipes
- minerals-finisher-steps

### Q10

- Confidence: high
- First affected: Next plan of a pen with a fixed ration. Doc: none.

Equal dry matter: a fixed ration is kg of the pen's main ration and other lines are converted at equal DM; the quarantine stover line never falls below its automatic amount; the sire line keeps its own intake.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Fixed-ration meaning | services/feeding.py feeding_plan_with_rations | same kg as fed on every non-creep line | kg of the main ration; other lines at equal dry matter |  |

Key sources:
- MLA Module 7 https://www.mla.com.au/globalassets/mla-corporate/generic/extension-training-and-tools/gig-nutrition.pdf

Build:
- rations-amounts

### Q11

- Confidence: high
- First affected: Next mixed batch (target 15 Apr 2027). Doc: none.

Every ration an intact male eats after weaning is held to Ca:P 2.0-2.5 with less phosphorus: Maintenance 2.15 (mix 0.5, limestone 1.0, maize 8.0), Creep 2.09, Flush 2.17 (mix 0.6, limestone 1.1, maize 10.2), finisher 2.09; ceiling 2.5 tested at a Ca 30/P 11 mix; buy the NDDB AP & Telangana mixture (else BIS Type II), never Ca 32/P 6; feed limestone stored apart from shed lime.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| MAINTENANCE_75_25 mineral mix / limestone / maize | seed.py + guarded migration | 2.0 / none / 7.5 | 0.5 / 1.0 / 8.0 (Ca:P 2.15) |  |

Key sources:
- MSD urolithiasis https://www.msdvetmanual.com/urinary-system/noninfectious-diseases-of-the-urinary-system-in-large-animals/urolithiasis-in-ruminants

Build:
- minerals-recipes
- minerals-lab-and-water

### Q12

- Confidence: high
- First affected: Next Lactating batch. Doc: none.

Lactating 60:40 to Ca:P 2.11 (mix 0.8, limestone 1.3, maize 14.1), floor 2.0; no separate male grower ration; does unaffected.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| LACTATING_60_40 mineral mix / limestone / maize | seed.py + guarded migration; RECIPE_MIN_CA_P | 1.2 / 1.0 / 14 (1.82) | 0.8 / 1.3 / 14.1 (2.11) |  |

Key sources:
- MSD parturient paresis https://www.msdvetmanual.com/metabolic-disorders/disorders-of-calcium-metabolism/parturient-paresis-in-sheep-and-goats

Build:
- minerals-recipes

### Q13

- Confidence: medium
- First affected: Every automatic ration (after 24 Feb 2027); Flush step 26 Apr 2027. Doc: none.

DM intake: PREGNANCY_EARLY 2.5% for mature does below day 100 (maidens 3.0; does held at day 100+ 3.0); PREGNANCY_LATE 3.5% (scanned mature single 3.0%); bucks 2.5%; others unchanged; growers by metabolic weight (MALE_KIDS 71, FEMALE_KIDS and FOUNDATION 64 g DM/kg BW^0.75); FEMALE_KIDS reference 16 kg; defaults FOUNDATION 0.90, PREGNANCY_EARLY 1.35 kg; day-100 Flush step capped at day 130.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| BUCKET_DMI_PCT_BW[PREGNANCY_EARLY]; MAIDEN_DMI_PCT_BW (MAIDEN_MAX_AGE_DAYS 540) | models/feed_rules.py | 3.0; none | 2.5 below day 100; 3.0 |  |

Key sources:
- MLA Module 7 T7.10-2/T7.11-3 https://www.mla.com.au/globalassets/mla-corporate/generic/extension-training-and-tools/gig-nutrition.pdf
- Rathod & Dixit 2021 https://epubs.icar.org.in/index.php/IJAnS/article/download/115455/44979/340009

Build:
- rations-amounts
- ration-steps-and-et-gates

### Q14

- Confidence: medium
- First affected: Next pregnant purchase (by hand until built). Doc: first such doe.

No last-quarter purchases (warning at day 113). Rest-day concentrate for late-pregnant/nursing arrivals with an eating watch and propylene glycol first aid; no albendazole for females, no levamisole from day 100; ET dose 1 on day 4 and day 25 as dose 2; PPR to day 89 only for does without an adult dose; goat pox only after an open day-30 scan with male separation; day-30 scan + RBPT; late-pregnant 75:25 step to day 120; post-partum RBPT before release; dry-off udder check.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| LATE_PREGNANCY_PURCHASE_WARNING_GESTATION_DAY | breeding.record_unrecorded_service_pregnancy | none | 113 |  |

Key sources:
- ICAR-CIRG Tips https://www.cirg.res.in/assets/downloads/training/Tips%20for%20goat%20farming.pdf

Build:
- quarantine-v2
- pregnancy-et-planner
- ration-steps-and-et-gates
- herd-round-deferrals-and-spacing
- kidding-litter-and-colostrum
- medicine-register

### Q15

- Confidence: medium
- First affected: B services from 16 Jan 2027; visits ~26 Mar and ~16 Apr 2027. Doc: first 'not sure' scan.

Planned check at day 45 (positive accepted from day 30); two scan visits per joining at start + 69 and + 90 days; 'not sure' day 45-59, recheck 21 days later, cap day 85; counts at day 45-85 feed the single line; hydrometra protocol with prostaglandin under the vet and a cull rule.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| pregnancy_check_after_service_days; EARLIEST_POSITIVE_SCAN_GESTATION_DAY | models/species.py; breeding.py; frontend pregnancy-recheck.ts | 32; the planned check | 45; 30 |  |

Key sources:
- MSD pregnancy determination https://www.msdvetmanual.com/management-and-nutrition/management-of-reproduction-goats/pregnancy-determination-in-goats

Build:
- q15-scan-day45

### Q16

- Confidence: medium
- First affected: Next batch release; A 2027 males from ~25 May 2027. Doc: next male release.

Quarantine releases into MALE_KIDS, FOUNDATION, FEMALE_KIDS eat Flush 70:30 for 7 days; males then 60:40 to day 21; finisher from the later of day 91 and move + 21 only when the ET course qualifies (two doses 14+ days apart within 365 days, latest 14-120 days old; sticky), else an ET-hold line and an ET duty; retained sires on their own finisher line at 64 g DM/kg BW^0.75; steps can be held 5 days.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| MALE_KIDS_STEP_UP_DAYS; FIRST_STEP_DAYS / RECIPE | models/feed_rules.py + SQL twin | 14; none | 21; 7 days of FLUSH_70_30 after quarantine release |  |

Key sources:
- MLA Module 7 https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/module7-nutrition-mar2019-web.pdf

Build:
- ration-steps-and-et-gates
- minerals-recipes

### Q17

- Confidence: medium
- First affected: Dec 2026 owner list; next anniversary PPR round; 15 Dec 2027. Doc: next PPR round.

PPR every 3 years for adults; kids at 4 months, second dose at 7 months (never June-September); 15 December round with goat pox replaces the anniversary round; camp doses credited. Pregnancy: previously vaccinated does deferred while possibly pregnant; never-vaccinated does day 42-89 only; never from day 90 or EKD-14 to kidding + 14. One fitness rule (FAMACHA 4-5, bottle jaw, BCS under 2, 40.0 °C+, ill) on every live-vaccine list; outbreak round for PPR in the mandal; none on the farm; vials used within 1 hour.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| PPR repeat / first age | seed.py + health-07 migration | 12 / 3 | 36 / 4 |  |

Key sources:
- ICAR https://icar.org.in/node/3855
- Hester PPR Sungri/96 https://www.hester.in/service-product/ppr-vaccine-sungri-96-97

Build:
- health-07
- hfu-08
- herd-round-deferrals-and-spacing
- dated-repeats-and-young-stock-guards
- herd-vaccines-01-cadence
- herd-vaccines-02-conditional
- tst-scores

### Q18

- Confidence: medium
- First affected: Day 4 of the next batch. Doc: same.

The quarantine combination drench is always given (earlier drenches marked, closantel left out after any salicylanilide within 21 days, levamisole out from day 100); purchase-day doses never exempt; seller doses entered as before purchase; day-40 FMD kept after a herd-round dose 21+ days earlier.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Quarantine drench duty after an earlier drench | health_rounds.batch_duty_programmes / batch_duty_doses | goat left out | kept and marked |  |

Key sources:
- Hennessy 1993 https://pubmed.ncbi.nlm.nih.gov/8230396/

Build:
- quarantine-v2
- medicine-register

### KNOWN-GAP

- Confidence: medium
- First affected: 2027 Bakrid lot before 19 Apr 2027; first dated repeat. Doc: first such date.

Dated repeats join the renamed booster-and-repeat round (FMD/ET boosted courses, 14+ days after the dose). Protocol dates: meat males 3 months after the course then every 4; FEMALE_KIDS and FOUNDATION every 4 months until BREEDING. Bakrid guard on kids' rounds (28-day window, ET pulled forward, FMD 60 days); does skipped EKD-14 to kidding + 14.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| ET_FINISHER_FIRST_REPEAT_MONTHS / ET_FINISHER_REPEAT_MONTHS / ET_GROWER_REPEAT_MONTHS | services/health.py record prefill; young_stock.py | none | 3 / 4 / 4 |  |

Key sources:
- MSD enterotoxemias https://www.msdvetmanual.com/generalized-conditions/clostridial-diseases/enterotoxemias-in-animals

Build:
- dated-repeats-and-young-stock-guards

### LITTER-CHECKS

- Confidence: medium (low for the 42-day manure horizon)
- First affected: A litters from 15 Mar 2027. Doc: none.

Day-28 coccidiosis and day-60 weaning checks kept with fixed rules: scours from 3 weeks = coccidiostat at once (toltrazuril to 6 weeks/20 kg, else amprolium) + fluids, pen treatment on confirmation or 2+ cases; 5,000 OPG without scours = recount; weaning 400 epg = drench the litter. Toltrazuril withdrawal 116 days; its manure kept apart 42 days and spread on a plot at most every 3 years. Kid-pen counts replace the day-100 litter check.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| KID_COCCIDIOSIS_CHECK_DAY; scours age; KID_OPG_RECHECK; KID_WEANING_EPG_TREAT_ALL | services/kidding.py | 28; none; none; none | 28; 21 days-6 months; 5000; 400 |  |

Key sources:
- Toltranil label https://www.vmd.defra.gov.uk/productinformationDatabase/files/QRD_Documents/QRD-Auth_837433.PDF

Build:
- kidding-litter-and-colostrum
- medicine-register
- health-08-worm-checks

### H06-PARTIAL

- Confidence: medium
- First affected: First vaccine shortage; A pre-kidding doses Jan-Feb 2027 by hand.

With one vaccine of ET+TT in stock, give and record that one; the missing one becomes a follow-up (TT open to EKD-14, then kidding + 14). No generic ET booster; no vaccine EKD-14 to kidding + 14; quarantine release needs ET only. Farm policy: ET+TT vial for every ET dose.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Partial record on a combined duty | api/health.py; services/health.py | refused (422) | accepted with one component + follow-up duty |  |

Key sources:
- NSA/MSD Heptavac guide https://nationalsheep.org.uk/assets/documents/heptavac-p-out-of-stock-guide.pdf

Build:
- pregnancy-et-planner
- quarantine-v2
- herd-round-deferrals-and-spacing
- kidding-litter-and-colostrum

### H07-TIERS

- Confidence: medium
- First affected: health-07 deployment (before 1 Feb 2027).

CORE: FMD, PPR, ET, Goat Pox, ET + TT pre-kidding. CONDITIONAL: HS, CCPP, Anthrax (AHD list or confirmed case within 5 km). TRIGGERED: Tetanus (after wounds, surgery or hard kidding if the last dose is over 6 months old), Deworming, coccidiostat. ADVISORY: Black Quarter, Johne's.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| ProgrammeTier | models/health.py; schemas ScheduleRowOut (waiver) | planned CORE/CONDITIONAL/ADVISORY (HS, CCPP, Deworming CORE) | CORE/CONDITIONAL/TRIGGERED/ADVISORY as listed |  |

Key sources:
- DAHD Annual Report 2025-26 Annex XI https://www.dahd.gov.in/static/uploads/2026/04/29232c53442fadce97015a62fd715e74.pdf

Build:
- health-07
- herd-vaccines-02-conditional

### H07-VALUES

- Confidence: medium
- First affected: health-07 deployment (before 1 Feb 2027).

Shared counting helper: tolerance 14 (inactivated) / 7 (live); doses under 14 days apart merge; a second dose 14+ days later completes the course; below-window doses count only for inactivated courses with a 14-42-day dated booster (ET only for unprotected-dam kids). Drench TREATMENT 1-6 months; Deworming from 2 months, no repeat; HS booster 4 weeks; NO_ALBENDAZOLE_BEFORE_GESTATION_DAY 45 also on BREEDING females.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| VALID_DOSE_EARLY_DAYS / _LIVE; BOOSTER_COUNT_MIN_DAYS | young_stock.py; health.schedule_standing; repair_round_quarantine_targets.py | 14 for all; any second dose | 14 / 7; 14 (near-duplicates merged) |  |

Key sources:
- IVRI 2025 https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf

Build:
- health-07
- hfu-08
- medicine-register

### H08-QUARANTINE

- Confidence: medium (high for screening and the batch hold; medium for hold lengths)
- First affected: Next purchase batch (by hand until built, target 15 Mar 2027).

Protocol v2 for new batches (day list in quarantine_protocol): day-30 RBPT for females 6 months+ and breeding males with iELISA confirmation, test-and-remove, retest after 30 days; abortion = suspected brucellosis; a batch hold (PPR 42, pox 45, CCPP 45, FMD 28, undiagnosed 42, other 14 days after the last case) that survives the cases' death and per-goat release, cleared by two people; no vaccine during a hold.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| purchase_batches.quarantine_protocol_version | models/purchases.py + migration | none | 2 for new batches; existing 1 |  |

Key sources:
- DAHD SVTG https://cdnbbsr.s3waas.gov.in/s369dafe8b58066478aea48f3d0f384820/uploads/2025/10/20251023603218404.pdf
- WOAH Code PPR https://www.woah.org/fileadmin/Home/eng/Health_standards/tahc/current/en_chapitre_ppr.htm

Build:
- quarantine-v2
- herd-vaccines-02-conditional

### H08-GAP

- Confidence: medium
- First affected: 1 Feb 2027 worm check; kids' steps from 10 Feb.

Plan 15 days from drench to PPR, pox, FMD, HS or CCPP where it costs no protection (worm-check drenches by the 5th; kids' live/FMD steps from the 10th); quarantine keeps 7 days; soft warning under 7 days in either order (ivermectin injections count); no warning for clostridial toxoids; never a block.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| DEWORM_VACCINE_WARN_DAYS; DEWORM_TO_VACCINE_PLAN_DAYS | health_rounds.py; api/health.py _bulk_target_snapshot; health page dialog | none (health-08 proposed 15, one direction) | 7 either order; 15 for planning only |  |

Key sources:
- ICAR-CIRG calendar https://www.cirg.res.in/assets/downloads/hcalender.pdf

Build:
- health-08-worm-checks
- dated-repeats-and-young-stock-guards

### CAL-FMD

- Confidence: medium
- First affected: 1 Mar 2027 (manual exclusion list if needed).

FMD every 6 months on 1 Mar and 1 Sep, 1 ml deep IM, goat-labelled oil vaccine, template 4/4/6; left out with owed doses: early pregnancy, peri-partum, ET within 7 days, fever/illness, market-ready males, Qurbani lot within 60 days; 60-day blemish caution at sale.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| FMD rounds; template; age gate | cadence.py; seed.py; round_cohort_for_task | 3 and 9 on the 1st; 3/3.5/6; 3 months | 3 and 9 on the 1st via WHOLE_HERD_SERIES; 4/4/6; 4 months |  |

Key sources:
- NADCP guidelines https://www.dairyknowledge.in/sites/default/files/pdfs/Operational_Guidelines_NADCP.pdf

Build:
- health-07
- hfu-08
- herd-round-deferrals-and-spacing
- herd-vaccines-01-cadence
- medicine-register

### CAL-ET-HS

- Confidence: medium
- First affected: 1 May 2027; catch-up 24 May 2027.

1 May ET-only round (ET+TT vial, 2 ml SC, gate 2 months), finished by 31 May; skips B does (window within 60 days), the Qurbani lot (catch-up after Bakrid) and quiet-period does; growing stock get dated ET repeats (males 3 then 4 months, females 4 months); HS round only where enabled.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| May round | cadence.py; health.py | ET + HS, gate 4 months | ET only, gate 2 months, new title |  |

Key sources:
- IVRI 2025 https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf

Build:
- herd-vaccines-01-cadence
- dated-repeats-and-young-stock-guards
- herd-round-deferrals-and-spacing
- pregnancy-et-planner

### CAL-GOAT-POX

- Confidence: medium (low for the 36-month interval)
- First affected: Dec 2026 owner list; 1 Jan 2027 boosters gone; 15 Dec 2027.

Adults every 3 years (explicitly off-label); kids at 4 months + second dose at 7 months; 15 December round with PPR; no goat pox in any possible pregnancy (owed after kidding + 14, an open scan or a move to RESTING/FOUNDATION); quarantine split (day 11 males and young females, day 40 open-scanned females); outbreak round with a 36-month credit for pregnant does.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| Goat Pox repeat / first age / booster | seed.py + health-07 migration | 12 / 3 / 3.5 | 36 / 4 / none |  |

Key sources:
- Hester goat pox https://www.hester.in/service-product/goat-pox-vaccine-2
- EFSA 2026 https://pmc.ncbi.nlm.nih.gov/articles/PMC12936713/

Build:
- health-07
- herd-round-deferrals-and-spacing
- dated-repeats-and-young-stock-guards
- quarantine-v2
- herd-vaccines-01-cadence
- herd-vaccines-02-conditional

### CAL-CCPP

- Confidence: high
- First affected: 1 Jan 2027.

January CCPP round removed (no licensed vaccine in India; it listed newborns); key kept for history; a May round only if CCPP is ever enabled.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| ccpp_round | services/cadence.py | month 1, all ages | removed; 'ccpp_round' added to CADENCE_HERD_ROUND_KEYS explicitly |  |

Key sources:
- WOAH CCPP card https://www.woah.org/app/uploads/2021/03/contagious-caprine-pleuro.pdf

Build:
- cadence-jan27

### CAL-DEWORMING

- Confidence: medium
- First affected: 1 Jan 2027; 1 Feb 2027; drench test 1 Aug 2027.

Worm checks 1 Feb (five pens), 1 Jun, 1 Aug, 1 Oct; pen limits 200/400/500 epg with refugia adults spared; DrenchCheck 14 days after a pen drench; drench test in August 2027 then every 2-3 years; fenbendazole + levamisole (kids, sale stock) or + closantel (others) at goat doses by weight, never mixed; withdrawals from the medicine table; dung composted or stored 3 months; Napier cut at 10 cm+.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| deworming_round months; prekidding_worm_check | cadence.py; round_cohort_for_task | 1, 6; none | 6, 8, 10; month 2 with the five pens |  |

Key sources:
- WormBoss goat decision guide https://tools.wormboss.com.au/sheep-goats/tests-tools/drench-decision-guide/goats/qldcs-nswnw.php

Build:
- cadence-jan27
- health-08-worm-checks
- tst-scores
- medicine-register

### CAL-FAMACHA

- Confidence: high
- First affected: Feb 2027 (14-day pens); 1 Jun 2027 season.

FAMACHA + Five Point Check every 14 days (every goat June-October; late-pregnant, kidding and nursing pens all year; others 28 days Nov-May); drench 4-5, bottle jaw or BCS under 2, and 3 only in vulnerable classes; weekly rescore over 10% at 4-5; repeat cases to the cull list; scores stored.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| famacha_round | cadence.py _INTERVAL_ROUNDS; tst-scores | 30-day lookback, all goats, 'treat 4-5' | 14-day lookback with seasonal pen targets, age gate 1/2 months, new drench rule |  |

Key sources:
- WormX https://www.wormx.info/dosdonts

Build:
- health-08-worm-checks
- tst-scores

### CAL-ECTOPARASITE

- Confidence: low
- First affected: 1 Feb 2027 if built; else the interval round continues.

External-parasite checks on 1 Feb and 1 Oct replace the 182-day spray: treat only infested goats and pen-mates with a pyrethroid in mild weather; spot-treat late-pregnant does; no organophosphates.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| ectoparasite round | cadence.py | 182-day interval | calendar months 2 and 10, effective 2027-01-01, new title |  |

Key sources:
- ICAR-CIRG calendar https://www.cirg.res.in/assets/downloads/hcalender.pdf

Build:
- health-08-worm-checks
- medicine-register

### CAL-BAKRID

- Confidence: medium (high for the 28-day default and prohibited list)
- First affected: 1 Mar, 22 Mar, 19 Apr, 24 May 2027.

One guard module: no vaccine 28 days and no FMD 60 days before Bakrid, no product whose withdrawal ends after it (closantel 56: none from 22 Mar 2027), last routine FAMACHA 28 days before, catch-up at Bakrid + 7. Every product-named record gets a server-filled withdrawal (label goat value, the goat table, or max(28, 1.5 x longest label)); FSSAI-prohibited drugs refused; vaccines zero unless labelled; 60-day FMD blemish caution.

| Value | Where | Current | Decided | Note |
|---|---|---|---|---|
| BAKRID_NO_VACCINE_DAYS / _NO_FMD_DAYS / _LAST_ROUTINE_SCORING_DAYS / _CATCH_UP_DAYS | services/bakrid_guard.py | none | 28 / 60 / 28 / 7 |  |

Key sources:
- Regulation (EU) 2019/6 Art. 115 https://www.legislation.gov.uk/eur/2019/6/article/115/adopted
- FSSAI 2024 amendment (Down To Earth) https://www.downtoearth.org.in/food/fssai-bans-use-of-antibiotics-in-production-of-food-animals-heres-what-it-means

Build:
- bakrid-guard-core
- medicine-register
- herd-round-deferrals-and-spacing
- dated-repeats-and-young-stock-guards
- herd-vaccines-01-cadence

## Farm health calendar

**January**
- 1 Jan: no CCPP round, no calendar drench (if either appears: skip CCPP; work the drench round as a check).
- Kids: ET dose 1 for C kids born by 8 Nov (ET steps on the 1st); late B kids' FMD booster.
- A does: day-100 moves 27 Dec-9 Feb onto Flush 70:30; pre-kidding ET+TT at 1st/15th sessions from EKD-44 (2027 interim: EKD-56..-50, move held 14 days, max day 114).
- B joining 16 Jan-2 Mar: ET+TT priming at BREEDING entry; no goat pox for does in BREEDING.
- 2027 Qurbani lot: ET+TT by 15 Jan (two doses if none recorded).
- FAMACHA 14-day for late-pregnant, kidding, nursing pens; 28-day others; owed doses on the 1st/15th.

**February**
- 1 Feb: pre-kidding worm check (late-pregnant, kidding, nursing and kid pens): FAMACHA + pooled counts; drench pens at 200/400 epg (kid pens by the 3rd, others by the 5th).
- 1 Feb: external-parasite check; treat only infested goats; spot-treat late-pregnant does.
- Kids: ET on the 1st (late C ET dose 1, early C booster); from the 10th early B kids' second PPR + goat pox.
- A kidding from 15 Feb: quiet period EKD-14 to kidding + 14; colostrum; day-7 ET for kids of unprotected dams.

**March**
- 1 Mar: FMD round (4 months+, 1 ml deep IM); B does served under 42 days, A does around kidding, goats with ET in 7 days, the ill and market-ready males owed later; 2027 Qurbani lot FMD only today.
- 15 Mar-15 Apr sessions: owed FMD; A does from kidding + 14 get their owed goat pox and PPR if due.
- Kids: early C 4-month FMD + PPR + goat pox; late C ET booster; late B second PPR + goat pox.
- A litters' day-28 checks; 2027: no closantel to the Qurbani lot from 22 Mar; B scan visit ~26 Mar.

**April**
- Kids: late C 4-month vaccines; early C FMD booster.
- B scan visit ~16 Apr; A weaning checks; B does' day-100 moves from 26 Apr onto Flush.
- 2027 Qurbani lot: no vaccine and no routine FAMACHA from 19 Apr; ET repeats pulled forward.
- Heat: vaccinate before 9-10 am, vials on ice.

**May**
- 1 May: ET round (ET+TT 2 ml SC, 2 months+), skipping B does, the Qurbani lot and quiet-period does; done by 31 May.
- B pre-kidding ET+TT at sessions from EKD-44 (15 May-1 Jul).
- Kids: early A ET dose 1; late C FMD booster.
- Bakrid (17 May 2027): catch-up round 24 May; C joining from ~18 May (priming test); A males' finisher gate and urine-pH calibration from ~25 May.

**June**
- 1 Jun: worm check every pen (limits 200/400/500 epg, refugia adults spared); drench by the 5th.
- FAMACHA every 14 days for every goat 1 Jun-31 Oct (from 1 month of age).
- Kids: ET on the 1st (late A ET dose 1, early A booster); no second PPR/pox June-September.
- B kidding 15 Jun-31 Jul: dry bedding, quiet period, day-7 ET duty; ask the DVO about the HS list.

**July**
- Kids: early A 4-month FMD + PPR + goat pox (kept despite the label's monsoon line); late A ET booster.
- B litters' day-28 checks; C scan visit ~26 Jul; FAMACHA every 14 days.

**August**
- 1 Aug: worm check every pen; drench test (FECRT) at the first August check with enough goats (2027).
- Kids from the 10th: late A 4-month vaccines; early A FMD booster.
- C scan visit ~16 Aug; C day-100 moves from ~26 Aug onto Flush; B weaning checks.

**September**
- 1 Sep: FMD round; C does given ET+TT that day get FMD on 15 Sep; market-ready males owed later.
- C pre-kidding ET+TT from EKD-44 (1 Sep-16 Oct).
- Kids: late A FMD booster; early B ET dose 1.
- A joining from ~18 Sep (priming test); district pox camp: only non-pregnant, fit animals.

**October**
- 1 Oct: worm check every pen with sedimentation; drench by the 5th.
- 1 Oct: external-parasite check.
- Kids: ET on the 1st (late B ET dose 1, early B booster); from the 10th second PPR + goat pox for A kids born by 8 Mar and last year's C kids.
- C kidding 15 Oct-30 Nov: quiet period, day-7 ET duty; PPR-EP camp ~20 Oct-5 Nov: eligible animals only, record doses.

**November**
- No goat pox round (moved to 15 Dec).
- Kids: early B 4-month vaccines; late B ET booster; late A second PPR + goat pox.
- FAMACHA back to 14 days for late-pregnant, kidding, nursing pens, 28 for others; A scan visit ~26 Nov; decline blanket December camp drench.

**December**
- 15 Dec: PPR + goat pox in one handling (opposite sides of the neck, vials within 1 hour): no adult dose, adults at about 3 years, missed juveniles; A-pregnant does get no goat pox and PPR only if never vaccinated (day 42-89). First calendar run 15 Dec 2027.
- A scan visit ~17 Dec in the same handling.
- Kids: late B 4-month vaccines; early B FMD booster; C weaning checks; yearly trigger review.
- December 2026 only: finish the open November 2026 goat pox round (and any PPR round) by the amended list by 31 Dec.

## Quarantine protocol (v2, new batches)

| Day | Action | Change from today |
|---|---|---|
| Before purchase | Buy no doe in the last quarter of pregnancy (warning at estimated gestation day 113+); collect dated seller cards (21-day FMD proof for animals from another state); a divided pen so intact males 4 months+ never meet females 6 months+. | New. |
| 1 | Arrival inspection with temperature; weigh, FAMACHA and BCS every goat; seller doses entered as 'Given before this animal was bought'; pregnancy estimate; pooled dung sample from 10 goats before any drench (EPG, sedimentation, OPG); quarantine dung to its own heap (compost above 55 °C for 15 days with 5 turnings, or store 3 months Mar-Oct / 6 months Nov-Feb); males 4 months+ kept apart from females 6 months+. | v1: inspection only. |
| 1-3 | Rest: stover to appetite, electrolyte/jaggery water. Late-pregnant (day 100+) or nursing does also 0.2 kg concentrate (0.35 kg if BCS under 2.5) and a morning/evening eating watch; first missed feed: propylene glycol 60 ml every 12 h for 3 days and the vet the same day. | v1: zero grain for every goat. |
| 4 | Four-group oral drench by each goat's weighed weight, one after another, never mixed, no fasting: fenbendazole 10 mg/kg (no albendazole for any female), levamisole 12 mg/kg (not for a doe at day 100+ or with a filling udder), oral ivermectin 0.4 mg/kg, closantel 10 mg/kg (not within 21 days of any salicylanilide). A goat not drinking is drenched once it drinks; its live vaccines move to 7+ days after. Same handling: ET+TT dose 1, 2 ml SC (pregnant doe: planner dose 1 if unprimed). A goat with an earlier drench stays listed and marked. | v1: albendazole/closantel + ivermectin SC; no ET until day 20. |
| 4-6 | Ration step: half stover, half Maintenance 75:25 on dry matter, then 75:25 from day 7. Late-pregnant or nursing does: 75:25 at class dry matter from day 4; class 60:40 only after 14 days on it and 14 days after the completing or boosting ET dose, never past day 120. | v1: 75:25 at once; late-pregnant does straight to 60:40. |
| 5-9 | Liver tonic in water and vitamin AD3E injection. | Unchanged. |
| 11 | Fitness check first (FAMACHA 4-5, bottle jaw, BCS under 2, 40.0 °C+ or ill = not today). PPR 1 ml SC for every goat 3 months 23 days+, except a doe at day 90+, a doe EKD-14 to kidding + 14, and a possibly pregnant female whose card shows an adult PPR dose. Goat pox 1 ml SC (other side) only for males and females under 6 months. FMD dose 1, 1 ml deep IM. Vials on ice, used within 1 hour. No vaccine during a batch hold. | v1: PPR alone on day 10, goat pox for all on day 30, one FMD dose on day 40. |
| 18 | Post-drench pooled count from the same 10 goats (pass = no worm eggs). Fasciola eggs on day 1: triclabendazole 12 mg/kg. Goats deferred on day 11 for fever or illness re-checked; if fit, PPR + goat pox today. HS dose 1 if HS is enabled. | v1: unquantified exam on day 13. |
| 25 | ET+TT booster 2 ml SC. Failed day-18 count: re-drench the batch with four groups (oral moxidectin for ivermectin when obtainable; oxyclozanide 15 mg/kg for closantel if amphistomes). Goats deferred for FAMACHA 4-5, bottle jaw or BCS under 2 re-checked; if fit and not re-drenched, PPR + goat pox today, otherwise day 40. | v1: one ET+TT dose on day 20; no re-drench path. |
| 30 | Vet visit if the batch holds a female 6 months+ or a breeding male: RBPT (3 serum : 1 antigen) for every female 6 months+ and intact breeding male; transabdominal scan of every female 6 months+ (pregnant/open, gestation, kid count); FAMACHA/BCS review. A reactor is isolated at once and confirmed by iELISA or CFT; the batch's females and breeding males are held. | v1: goat pox for all and a fecal recheck; no brucellosis test or scan. |
| 39 | Only after a failed day-18 count: individual count of every batch goat. | New. |
| 40 | FMD booster 1 ml deep IM. Goat pox for females scanned open on day 30 and kept apart from intact males. Goats moved from day 25: PPR, goat pox if eligible and FMD dose 1 (FMD booster after release). HS dose 2 if enabled. | v1: single FMD dose only. |
| 45 | Zinc sulphate footbath; release per goat only with: ET course complete (or a planner/quiet-period exclusion); brucellosis negative (or RBPT+ with iELISA negative twice 30+ days apart); no batch hold; a doe that kidded or aborted in quarantine RBPT-negative 30+ days after it. Eggs still on day 39: kept isolated, never bred, sold for meat after withdrawal. After release Flush 70:30 for 7 days; males then 60:40 to day 21 and the finisher after the ET gate. | v1: whole-batch release; straight onto the pen ration. |
| Any day | Batch hold on a suspected scheduled disease, fever 40.0 °C+ with respiratory, mouth, gut or pox signs, or an unexplained death: vet within 24 h, DVO the same day, no release or vaccine until hold_until (last case's death, removal or recovery + PPR 42, pox 45, CCPP 45, FMD 28, undiagnosed 42, other 14 days) and a second person's referenced clearance; survives the cases' death and per-goat release. Abortion = suspected brucellosis: gloves and mask, fetus to the lab, remains burnt or buried with lime, doe isolated, RBPT now and 30+ days later. | v1: per-animal flags only; a dead case stopped blocking the batch. |
| Every dose day | Bakrid guard for Qurbani-age males and the Q18 keep-and-mark rules. | New. |

## Kid programme

| Age | Action |
|---|---|
| Birth | Colostrum within the hour; record each kid's colostral ET protection (dam BOOSTED + colostrum within 2 h + not rejected). |
| Day 7 (dam unprotected) | ET (ET+TT vial) from a litter duty, dated booster 28 days later (a second litter duty at day 35 if still in quarantine); skips the 2-month ET step. Farm protocol, extra-label age. |
| 3 weeks-6 months | Watery or bloody scours: coccidiostat at once (toltrazuril 20 mg/kg once up to 6 weeks and 20 kg, else amprolium 50 mg/kg daily for 5 days) plus fluids and a same-day sample; whole pen if oocysts confirmed or 2+ kids scour within 7 days; treated kids' dung to the marked heap for 42 days. |
| Day 28 | Litter coccidiosis check, pooled kid sample; 5,000 OPG without scours = new bedding and recount in 7 days; a window with a confirmed case gets toltrazuril at day 28 for its remaining litters and next year. |
| 1 month (June-October) | FAMACHA scoring starts; drench before 2 months only at FAMACHA 4-5 or bottle jaw, fenbendazole + levamisole at own weight. |
| 2 months (weaning) | Weaning check: FAMACHA + pooled sample; 400 epg+ drench the litter (fenbendazole + levamisole by weight), else FAMACHA 3+ only. ET dose 1 (kids of protected dams) in the kids' round on the 1st. Worm checks from now. |
| 2 months + 28 days | ET booster (asked from day 21; a dose 14+ days after dose 1 completes the course). |
| Before the 4-month round | Kid-pen count on the 15th if the last count is over 75 days old; drench by result 7+ days before the round. |
| 4 months | FMD + PPR + goat pox: PPR and goat pox 1 ml SC on opposite sides of the neck, FMD 1 ml deep IM neck; from the 10th in Feb, Jun, Aug, Oct; FMD a month later if an ET step lists the kid; fitness rule; live doses count from 3 months 23 days; A kids get them in July-August; market-ready males skip FMD. |
| 4 months + 28 days | FMD booster. |
| Day 91 (males) | Finisher switch day = later of day 91 and day 21 after a move into MALE_KIDS; Fattening 50:50 only when the ET course qualifies (two ET doses 14+ days apart within 365 days, latest 14-120 days old), else 60:40 ET-hold line and an ET duty. Retained sires: own SIRE line on the finisher at 64 g DM/kg BW^0.75. |
| Course + 3 months, then every 4 | Dated ET+TT repeats on the booster-and-repeat round: meat males 3 months after the course then every 4; FEMALE_KIDS and FOUNDATION every 4 months until BREEDING; Qurbani males' repeats pulled before Bakrid's 28-day window. |
| 7 months | Second PPR + goat pox if the first was given under 6 months; never June-September (then October from the 10th); market-ready males skip unless held for Bakrid (15 Dec round lists them). |
| 8 months+, 24 kg+ (males) | Market-ready: out of FMD rounds and boosters (owed after 60 days) unless in a Bakrid cohort within 5 months; 60-day blemish caution after FMD at any meat sale; withdrawals must end before sale. |
| 12-24 months on Bakrid day | Qurbani lot: no vaccine 28 days and no FMD 60 days before Bakrid; last routine FAMACHA 28 days before; catch-up 7 days after. |
| 12 months+, 22 kg+ (females) | BREEDING entry: ET+TT priming if not primed at entry + 106 days; from now no live goat pox while possibly pregnant; PPR by the pregnancy rule. |

## Pregnancy programme

| When | Action |
|---|---|
| BREEDING entry (joining) | Priming test: not primed at entry + 106 days (two ET doses 14+ days apart, latest within 365 days of EKD-44) = ET+TT dose 1 now. Possible-pregnancy rules start: no goat pox; PPR by vaccination history. |
| Service to day 41 | No herd- or booster-round vaccine (FMD, ET, PPR); owed from day 42. Batch and outbreak duties exempt. |
| Day 30-44 | A pregnant scan accepted from day 30: provisional count, confirmation look at the day-100 move. |
| Day 42-89 | Herd FMD and ET rounds dose her. PPR only if she has no adult PPR dose on record; otherwise owed after kidding. |
| Day 45-69 (visits at joining start + 69 and + 90) | Planned check: transabdominal scan and kid count (counts at day 45-85 feed the single line); 'not sure' only day 45-59, recheck 21 days later, never after day 85; hydrometra: not pregnant, prostaglandin protocol under the vet. |
| Whole pregnancy | No albendazole ever for a female 6 months+ (mark below day 45 as backstop); fenbendazole + closantel; worm-check limits 500 epg in PREGNANCY_EARLY, 200 from PREGNANCY_LATE. |
| Day 90 | No PPR from now. |
| Day 100 (EKD-50) | PREGNANCY_LATE on Flush 70:30 at 3.5% DM (mature scanned single 3.0%) until 14 days after the pre-kidding dose, at least 7 days, never past day 130; then 60:40 at 3.5%. No levamisole from day 100. FAMACHA every 14 days to weaning. |
| Day 106 (EKD-44) to EKD-14 | Pre-kidding ET+TT 2 ml SC at the first 1st/15th session on or after the later of EKD-44 and last ET + 21 days (lands EKD-44..-28); counts as yearly ET and TT. Unprimed: dose 1 on finding, this dose 14+ days later; if not by EKD-14, owed at kidding + 14. Left out of the May round if her window opens within 60 days. |
| Day 113 | Never buy a doe this far on (purchase warning). |
| Day 135 (EKD-15) | DELIVERY pen on 60:40 at 3.5%. |
| EKD-14 to kidding + 14 | No vaccine of any kind (duty, round, batch or camp); score-based drenches and AD3E still allowed. |
| Kidding | Colostrum within the hour; record dam ET status (BOOSTED if a course-completing or boosting ET dose fell in EKD-44..-14 or 14-56 days before the actual kidding), TT status and kids' flags. Assisted, difficult or caesarean kidding with last tetanus dose over 6 months old: TT duty (antitoxin if none on record). |
| Kidding + 14 | Owed doses at the next 1st/15th session: goat pox, PPR if due, FMD, ET dose 2 or TT follow-up. |
| Abortion | Suspected brucellosis protocol; deferrals end at abortion + 14; abortion within 30 days of a vaccine recorded as a suspected reaction. |
| Lactation to weaning | RECOVERY 4.0% DM; worm limit 200 epg; weaning to RESTING (Flush from day 10) then BREEDING; a dam with no live kid gets the drying-off ration and a 14-day udder check. |

## Cross-topic conflicts and how they were resolved

- **Deworm-to-vaccine gap vs round months (CIRG 15+ days, IVRI 7-14; worm checks and kids' rounds on the 1st).** — Worm-check drenching by the 5th (kid pens by the 3rd), 24+ days before FMD and 15+ before the PPR camp; kids' FMD/PPR/pox steps from the 10th in worm months (ET stays on the 1st); soft warning under 7 days either way; quarantine keeps 7 days; AHD December blanket drench declined.
- **Deworming in early pregnancy while joinings run (bucks never separated in the app).** — No albendazole for any female 6 months+; day-45 mark kept as backstop on BREEDING and pregnant does; fenbendazole + closantel; no levamisole from day 100.
- **Live vaccines for pregnant does in a herd round (herd-vaccines day 42-99, pregnancy cluster to day 89, gapfill stricter).** — Gapfill: no goat pox in any possible pregnancy; PPR deferred for previously vaccinated does, day 42-89 only for never-vaccinated; owed doses at kidding + 14 (A does: 1 Mar-15 Apr sessions).
- **Withdrawal before Bakrid: three sets of guard constants and two withdrawal tables.** — One bakrid_guard.py (28/60/28/+7); closantel cut-off from the general withdrawal rule (22 Mar 2027); one medicine table with gapfill values and the 1.5x off-label rule (closantel exempt).
- **Pre-kidding dose vs the yearly ET round.** — May round skips does whose window opens within 60 days (all B does); the pre-kidding dose is the yearly ET and TT; one ET dose before kidding instead of up to four.
- **Quarantine doses vs herd rounds.** — Quarantine goats stay out of herd rounds; v2 gives full FMD and ET courses; release joins open rounds with reach credit (one extra dose accepted to align a batch); Q18 keep-and-mark for a herd-round FMD dose.
- **Deworming pre-credit 0.5 (herd-vaccines) vs none (gapfill).** — None; the fraction is deleted.
- **Juvenile second PPR/pox dose: 15 Dec round vs kids' round at 7 months.** — Kids' round at 7 months, never June-September; 15 Dec lists only missed juveniles.
- **PPR first dose 5 months (NIVEDI) vs 4.** — 4 months (IVRI maternal-antibody data, label); the 7-month dose covers early doses.
- **Pre-kidding window EKD-42..-14 with a 0.55 kg ration condition vs EKD-44..-14 by sessions.** — Sessions from EKD-44 (lands EKD-44..-28); the ration condition becomes the dose-gated Flush step capped at day 130.
- **Count gap for a second ET dose: 14, 15 or 21 days.** — 14 everywhere through one course_boosted() helper; rounds aim at 21-28 days.
- **Finisher ET gate: simple (kid-course) vs full (rations).** — Rations' sticky gate with the 14-day count gap and a 21-day step-up; v2 bought males qualify on day 39 and switch on day 66; home-bred males at day 99-128.
- **Growing females' ET repeat: 6 months (kid-course) vs 4 (herd-vaccines).** — 4 months: they eat ~54% concentrate and goat sources say 3-4 months (MSD; Uzal day 98); one cheap extra toxoid dose.
- **Deworming and coccidiostat tier: CONDITIONAL vs TRIGGERED.** — TRIGGERED: never OVERDUE, never behind a default-off switch, never gating a round.
- **Flush 70:30 Ca:P: 1.5 floor for does (minerals) vs limestone 1.0 at 2.03 (rations).** — Mix 0.6, limestone 1.1, maize 10.2: book 2.17, low side 2.10, 2.40 at Ca 30/P 11; rations' version fell to 1.97 on the low side.
- **Quarantine v2 offsets: health-08 plan, parasites, gapfill.** — Gapfill table with the parasites' drench rules, dung heap, failed-count path and Q18 marks.
- **HS 'on the ET+TT day' vs v2 day 4 being the drench day.** — Enabled HS on days 18 and 40.
- **Fitness re-check 'day 18 or 25' vs the 14-day re-check rule.** — Fever/illness day 18; anaemia, bottle jaw, BCS day 25; re-drenched batch day 40 (FMD dose 1 then too).
- **Day-100 ration: fixed 7-day Flush (rations) vs dose-gated Flush (gapfill).** — Dose-gated, min 7 days, cap 130; quarantine step keeps cap 120.
- **PREGNANCY_EARLY 2.5% vs the 2027 interim hold to day 114 at 3.0%.** — 2.5% only below day 100, or rations-amounts after 24 Feb 2027.
- **Kids' ET from the 10th vs the 1st.** — Always the 1st (toxoids exempt; a 10 Feb dose pushed its booster to April).
- **PPR label 'one month before the monsoon' vs A kids' July-August dose.** — First dose kept (IVRI window of susceptibility, Qurbani cohort, fitness rule); second dose never June-September.
- **Early-pregnancy deferral: every herd round vs FMD/PPR only.** — 42 days on every herd and booster vaccine round; batch, outbreak and planner duties exempt.
- **ET+TT for every ET dose vs Tetanus TRIGGERED.** — Both: one vial type; TT duty still after wounds or hard kidding when the last dose is over 6 months old.
- **FMD for bought animals: day 40 single vs on arrival vs day 11 + 40.** — Day 11 + day 40.
- **Brucellosis test day 1 vs day 30.** — Day 30 (seroconversion time; same visit as the scan).
- **Default 28-day vaccine withdrawal vs labels.** — Label value (clostridial nil); 60-day FMD blemish caution; hard 60-day FMD rule for the Qurbani lot.
- **Market-ready males and FMD vs herd cover and the Bakrid lot.** — Left out with an owed dose after 60 days; Bakrid-cohort males follow the guard.
- **Labels (goat pox yearly, Raksha-Ovac yearly, Raksha-ET from 4 months) and DAHD's yearly HS.** — Explicit farm protocols (36 months, 6-monthly FMD with a 4-week booster, ET at 2 months, HS default-off), each with a revert trigger.

## Owner actions (setup and recurring)

The farm had no goats when these decisions were made (December 2026), so the interim steps for a farm already holding goats were dropped: where this register still mentions one (the summary's last line, the calendar's 'December 2026 only' and '2027 interim' notes, an owner's list or a step by hand until a cluster ships), it does not apply.

- **Each January and June** — From the District Veterinary Officer: the PPR, goat pox, deworming and NADCP FMD camp dates and whether goats are included; the HS and anthrax village lists; any Bharat Pashudhan dose records. *(Why: Local dates and lists cannot be researched.)*
- **Before the first day-30 quarantine visit** — Find the lab for RBPT and iELISA, pooled McMaster and sedimentation counts, and capA/capB and Mycoplasma PCR (ADDL Nizamabad, VBRI Hyderabad, PVNR TVU), with turnaround and cost. *(Why: Lab capacity is local.)*
- **Each joining** — Book two transabdominal scan visits at joining start + 69 and + 90 days; record kid counts. *(Why: Counts drive the single-kid ration.)*
- **Before the first monsoon with goats** — FAMACHA cards and training for one worker given the VET preset. *(Why: Cards go only to trained users.)*
- **At the August worm check of the first year with goats** — A drench test (FECRT), then every 2-3 years. *(Why: Only a farm test shows which drugs work here.)*
- **With the first batches** — Feed-lab Ca and P of the five recipes, Napier dry matter and aflatoxin; each mineral-mix label; a test of each water source (Mg, hardness, TDS, fluoride). *(Why: Book values need local confirmation.)*
- **For each product bought** — Enter its leaflet (pregnancy wording, withdrawal, opened-vial life; the stricter label wins); stock ET + TT before January, May and September and goat FMD vaccine before March and September. *(Why: Real labels override defaults; shortages cause partial doses.)*
- **Each year** — Confirm the local Bakrid date; check CDSCO for a licensed CCPP vaccine; choose the toltrazuril-manure plots; have a Telugu speaker review new strings. *(Why: Dates, licences and wording change.)*

## Build plan

### signoff-answers — Record decisions on the sign-off page

- Priority: P0; solo: False; depends on: none; existing work: new
- Covers: Q1-Q18, KNOWN-GAP, LITTER-CHECKS, H06-PARTIAL, H07-TIERS, H07-VALUES, H08-QUARANTINE, H08-GAP, CAL-*
- Scope: docs/clinical-signoff.md: every Answer line 'Decided 2026-12-18: decision, sources (URLs), building cluster' and the summary table; checked tables keep today's values until each build ships. Update test_clinical_signoff_doc.py assertions that pin 'Open'. docs/field-workflows.md: interim owner actions. docs/domain.md open-decisions sentence.
- Notes: Doc and test only; ship before 1 Jan 2027. Full-length decision texts with quotes are in the research record kept with the fix run.

### cadence-jan27 — Remove January CCPP and drench rounds

- Priority: P0; solo: True; depends on: none; existing work: health-08
- Covers: CAL-CCPP, Q5, Q8, CAL-DEWORMING, Q7
- Scope: cadence.py: delete the month-1 ccpp_round and deworming_round entries; add 'ccpp_round' explicitly to CADENCE_HERD_ROUND_KEYS; tests; checked gates table; domain.md, data-retention.md.
- Notes: First affected 1 Jan 2027.

### health-07 — Tiers, template values, valid-dose rules

- Priority: P0; solo: True; depends on: cadence-jan27; existing work: health-07
- Covers: H07-TIERS, H07-VALUES, Q2, Q3, Q5, Q6, Q17, CAL-GOAT-POX, CAL-FMD, Q1
- Scope: Planned health-07 (tiers incl. TRIGGERED, max_age, event_type, status rules, ScheduleRowOut waiver) with the decided template values (FMD 4/4/6, PPR 4/-/36, Goat Pox 4/-/36, ET 2/4/12, HS 4/4/12, Deworming 2/-/-, drench TREATMENT max 6), precredit_rule and juvenile_revaccination columns, shared course_boosted() and valid-dose rules, closing open Goat Pox booster rounds, NO_ALBENDAZOLE rename; checked templates table; en/te.
- Notes: Deploy just before a month's 1st; before 1 Feb 2027, ideally 1 Jan.

### health-08-worm-checks — Worm checks, gap warning, FAMACHA and parasite rounds

- Priority: P0; solo: True; depends on: health-07; existing work: health-08
- Covers: Q8, CAL-DEWORMING, H08-GAP, CAL-FAMACHA, CAL-ECTOPARASITE, Q1, LITTER-CHECKS
- Scope: Series effective dates; worm-check months 6, 8, 10 and prekidding_worm_check (month 2, five pens) from 2027-01-01; gate 2 months; no credit; delete PRECREDIT_REPEAT_FRACTION; 7-day either-order drench-vaccine warning; kid-pen count duty; 14-day seasonal FAMACHA round; ectoparasite round to months 2 and 10; en/te; checked tables.
- Notes: First affected 1 Feb 2027.

### kidding-litter-and-colostrum — Dam ET status, day-7 kid ET, litter rules

- Priority: P0; solo: True; depends on: health-07; existing work: new
- Covers: LITTER-CHECKS, Q6, Q4, H06-PARTIAL, Q14
- Scope: kidding.py: dam ET/TT status and kid colostral flag; day-7 ET litter duty with dated booster (day-35 duty in quarantine); litter-check rules and problem-window toltrazuril; dry-off udder check; post-kidding owed doses at the next 1st/15th session; TT follow-up; record prefill; en/te.
- Notes: First affected A kidding from 15 Feb 2027.

### bakrid-guard-core — One Bakrid guard module

- Priority: P0; solo: True; depends on: none; existing work: new
- Covers: CAL-BAKRID
- Scope: New services/bakrid_guard.py: constants 28/60/28/7, Qurbani-cohort clause from dashboard, window and withdrawal helpers on next_bakrid_date; tests for 2027 and an April Bakrid; no consumer.
- Notes: Prerequisite of the 1 Mar 2027 consumers.

### hfu-08 — Reach-rule credit and series table

- Priority: P0; solo: True; depends on: health-07; existing work: hfu-08
- Covers: Q1, Q2, Q4, Q6, H07-VALUES
- Scope: WHOLE_HERD_SERIES and next_whole_herd_round_date; reach rule (tolerance 28, juvenile 6/7, dated repeats, outbreak windows) in every credit path incl. health_void and release; interim anniversary-PPR credit; course_boosted() in the cohort SQL; catch-up 240; pre-kidding dose counted as ET and TT; repair-script mirror; field-workflows step 1; checked templates credit column.
- Notes: First affected 1 Mar 2027 or an earlier anniversary PPR round (owner rule meanwhile).

### herd-round-deferrals-and-spacing — Pregnancy, fitness, spacing and sale exclusions

- Priority: P0; solo: True; depends on: bakrid-guard-core, hfu-08; existing work: new
- Covers: Q17, CAL-GOAT-POX, CAL-FMD, CAL-BAKRID, Q2, Q14, H06-PARTIAL
- Scope: deferral_for() on every vaccine list: goat pox possible-pregnancy, PPR history rule (day 90), early pregnancy 42 days on herd/booster rounds, quiet period 14/14, FMD-clostridial 7 days, fitness rule (checkboxes until tst-scores), market-ready FMD, Bakrid exclusions; owed-dose duties at the 1st/15th sessions; vet review after two fitness failures.
- Notes: First affected 1 Mar 2027 (owner's manual list if late).

### quarantine-v2 — Quarantine v2, brucellosis, batch hold

- Priority: P0; solo: True; depends on: bakrid-guard-core, health-07, herd-round-deferrals-and-spacing; existing work: health-08
- Covers: H08-QUARANTINE, Q14, Q18, Q7, H06-PARTIAL
- Scope: Protocol version column and v2 table (helpers.py, quarantine_schedule); conditional duties (fluke, re-drench, day-39 counts, day-40 goat pox, HS 18/40); test-result fields; batch hold in _guard_quarantine_release and per-goat release; brucellosis and post-partum release conditions; abortion duty; Q18 keep-and-mark; before-purchase box on the purchase date; ET-only release; en/te; docs/domain.md.
- Notes: Batches bought after release; owner by hand until then; target 15 Mar 2027.

### medicine-register — Medicine register: withdrawals, doses, bans

- Priority: P0; solo: True; depends on: bakrid-guard-core; existing work: new
- Covers: CAL-BAKRID, CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES, CAL-ECTOPARASITE, Q14
- Scope: medicine_products with class tags and HealthEvent.product_id; withdrawal table, off-label 1.5x rule, 28-day default, server-filled withdrawal_until; prohibited-drug refusal; vaccines zero unless labelled; FMD blemish caution at sale; drench doses and pairs; cautions (salicylanilide 21 days, closantel 3 a year, no albendazole for females, no levamisole from day 100); toltrazuril manure note.
- Notes: First affected 22 Mar 2027 (closantel cut-off for the Qurbani lot).

### q15-scan-day45 — Day-45 scan, rechecks, hydrometra

- Priority: P1; solo: True; depends on: none; existing work: new
- Covers: Q15
- Scope: Check at day 45 (species.py and mirrors); positives from day 30 with provisional count; not-sure 60, recheck 21, cap 85 (breeding.py + pregnancy-recheck.ts parity); HYDROMETRA reason and duties; PENDING services keep day 32.
- Notes: First affected B scan visits ~26 Mar 2027.

### minerals-recipes — Male Ca:P floor, acidifier default, caution set

- Priority: P0; solo: True; depends on: none; existing work: new
- Covers: Q9, Q11, Q12, Q16
- Scope: Guarded recipe migration + seed.py (Maintenance, Lactating, Fattening 0.75 kg AC, Creep, Flush lines as decided); male floor for all five; MAX_CA_P_RATION 2.5 and low-side tests; ACIDIFIER_CAUTION_BUCKETS and strings; Telugu ingredient names; checked ca-p and constants tables.
- Notes: Bucks eat Maintenance daily; target 15 Apr 2027, before ration-steps.

### dated-repeats-and-young-stock-guards — Dated repeats, juvenile dose, kids' round days

- Priority: P0; solo: True; depends on: bakrid-guard-core, hfu-08; existing work: new
- Covers: KNOWN-GAP, Q6, Q17, CAL-ET-HS, CAL-BAKRID, Q2, H08-GAP
- Scope: young_stock.py: booster-and-repeat round with protocol dates (males 3 then 4 months, growers 4) and prefill; Bakrid guard on kids' rounds; quiet window; juvenile second-dose step (7 months, months 6-9 to October); per-step give-from day; FMD-ET spacing; market-ready skip; round title en/te.
- Notes: First affected 19 Apr 2027 (2027 Bakrid window).

### pregnancy-et-planner — Pre-kidding ET+TT planner

- Priority: P1; solo: True; depends on: hfu-08, herd-round-deferrals-and-spacing; existing work: new
- Covers: Q4, Q14, H06-PARTIAL
- Scope: breeding.py planner replacing the EKD-40/-25 pair (window 44..14, sessions 1/15, primed test, BREEDING-entry priming, re-plan on dose record/void, late recordings from quarantine day 4); record fence from EKD-44; May-round lookahead 60; purchase warning day 113; partial ET/TT records; seeded note; checked pre-kidding table.
- Notes: Before 26 Apr 2027 (B day-100 moves).

### rations-amounts — Intake values and equal-DM fixed rations

- Priority: P1; solo: False; depends on: none; existing work: new
- Covers: Q13, Q10
- Scope: feed_rules.py intake values (PREGNANCY_EARLY 2.5 below day 100, maiden 3.0, single 3.0, buck 2.5, growers 71/64/64 g per kg BW^0.75), FEMALE_KIDS reference 16, defaults 0.90/1.35 with guarded migration; feeding.py maiden, single and buck lines; Q10 equal-DM fixed ration with the stover floor; checked intake table.
- Notes: Not before 24 Feb 2027 unless the 2.5% line excludes day 100+.

### ration-steps-and-et-gates — Ration steps held for ET immunity

- Priority: P1; solo: True; depends on: minerals-recipes, rations-amounts, pregnancy-et-planner; existing work: new
- Covers: Q16, Q13, Q4, Q14
- Scope: recipe_for_context and SQL twin: 7-day Flush first step after quarantine release; dose-gated day-100 Flush step (cap 130); step-up 21 days; sticky finisher ET gate with ET-hold line and ET duty; sire line; quarantine late-pregnant rest concentrate and 75:25 step (cap 120); half-stover days 4-6; 5-day step hold.
- Notes: Before 26 Apr 2027 (B day-100) and ~25 May 2027 (A males' finisher).

### herd-vaccines-01-cadence — 15 Dec PPR + pox, ET-only May, Bakrid catch-up

- Priority: P0; solo: True; depends on: bakrid-guard-core, hfu-08, herd-round-deferrals-and-spacing; existing work: new
- Covers: CAL-ET-HS, Q5, Q17, CAL-GOAT-POX, CAL-BAKRID, Q1
- Scope: _CALENDAR_ROUNDS from WHOLE_HERD_SERIES with day-of-month and per-year dedupe; 15 Dec PPR + goat pox rounds and first-sweep rounds; delete _ensure_ppr_round; ET-only May round; Bakrid catch-up round; round texts; checked gates table.
- Notes: Before 1 May 2027; the 15 Dec part before 1 Nov 2027.

### minerals-finisher-steps — Acidifier steps, urine pH, intake brake

- Priority: P1; solo: True; depends on: minerals-recipes; existing work: new
- Covers: Q9
- Scope: Seeded LOW_AC and HIGH_AC finishers; per-farm step setting with history; finisher_code in recipe_for_context; URINE_PH duty (VET), readings table, step rule and manager proposal; bunk-leftover brake.
- Notes: Before ~25 May 2027 (A males' first finisher weeks).

### herd-vaccines-02-conditional — Conditional programmes, outbreak rounds, tetanus trigger

- Priority: P1; solo: True; depends on: health-07, hfu-08, herd-vaccines-01-cadence; existing work: new
- Covers: Q5, Q7, H07-TIERS, Q17, CAL-GOAT-POX
- Scope: farm_health_programmes switch read by the course, cadence and quarantine (HS 18/40); programme-start round; owner-declared outbreak round with credit windows; tetanus trigger on wound/surgery treatments and hard kidding.
- Notes: Before 1 Jun 2027.

### tst-scores — Stored scores, pen limits, drench tests

- Priority: P1; solo: True; depends on: bakrid-guard-core, health-08-worm-checks; existing work: new
- Covers: CAL-FAMACHA, CAL-DEWORMING, Q8, Q17
- Scope: Stored FAMACHA, BCS, bottle jaw, scours, nasal discharge, temperature; numeric EPG/OPG; pen limits and refugia rule; DrenchCheck and drench-test duties; weekly pen rescore; chronic list; fitness rule reads scores.
- Notes: Before 1 Jun 2027; drench test 1 Aug 2027.

### minerals-lab-and-water — Label, lab and water checks

- Priority: P2; solo: False; depends on: minerals-recipes; existing work: new
- Covers: Q11, Q9
- Scope: Mineral-mix label Ca/P per farm, feed_lab_results, recipes-page Ca:P flags outside 2.0-2.5, one-off water-test duty.
- Notes: No calendar date.
