# Clinical sign-off

[Documentation index](README.md) · [Domain model](domain.md) ·
[Clinical decisions (December 2026)](clinical-decisions-2026-12.md)

The app turns a set of clinical and ration defaults into real duties: who is vaccinated or
drenched in which round, when kids get their first doses and boosters, and how much each
pen is fed. On 17 December 2026 the owner ruled that these questions are decided by
research for this farm rather than left to a vet, and every question on this page was
decided on 18 December 2026: the register, with its evidence, is
[Clinical decisions (December 2026)](clinical-decisions-2026-12.md). It also holds the
farm health calendar, quarantine protocol v2, the kid and pregnancy programmes, the
owner's setup and recurring actions and the build plan. Each decision below still states
what the code does today (the constant, template field or recipe, and its file), the
options that were open, the first round it affects and whom it was first put to (**Who
decides**). Its **Answer** line gives the decision as the register words it, the
register's key sources, the clusters that build it, the register's confidence and a link
to its section of the register. Until those clusters ship, the code still does what
**Current behaviour** says, and the checked tables below keep the code's values, not the
decided ones. Each cluster changes the code, updates the checked tables for the values it
changes and adds "built by" and its name (for example "built by health-07") to the Answer
lines it completes. In the answers, EKD is a doe's expected kidding date, and A, B and C
are the farm's three kidding windows: A from 15 February, B from 15 June and C from 15
October (their joinings start about 18 September, on 16 January and about 18 May).

The values in the twelve checked tables are compared with the code by
`backend/tests/test_clinical_signoff_doc.py` (the quarantine protocol's by
`backend/tests/test_quarantine_v2_docs.py`): when a constant, a seeded template value,
a round's age gate or pens, a worm check's pen limits, a pre-kidding duty's date, a seeded
ration's calcium:phosphorus, a bucket's intake figures, a medicine's goat withdrawal, dose
or weighing, a goat withdrawal floor, an antibiotic's category or a medicine's
prescription need, a vaccine deferral's vaccines, lists or owed-from day, or a quarantine
protocol step change, that test fails until this page says the same.

A deadline is the first round the decision changes. The cadence sweep that puts rounds on
the board (`_cadence_materialization_loop` in `backend/app/main.py`) runs every 300
seconds by default (the `cadence_materialization_interval_seconds` setting), so the first
one comes within minutes of a deployment. Each sweep issues the current month's kids'
first-dose and booster rounds that have not been issued yet and have someone to dose
(`_ensure_young_stock_rounds` in `backend/app/services/cadence.py`): due that day, with
the month's window counted from its 1st. The first sweep after the release carrying
health-03 (the young-stock course) is deployed therefore puts that month's kids' and
booster rounds on the board on the deployment day itself, whether that is before or after
1 December 2026: a release on 27 November issues November's rounds on 27 November, one on
15 December issues December's on 15 December. From then on each month's rounds come on
its 1st, or on the first later sweep that month that finds somebody due. A deadline given
as "the day the release is deployed" (Q2, Q3, Q4 and Q6) needs its answer before the
release goes out.

The whole-herd round dates (1 January 2027 onward) assume the release, with health-02
(herd-round credit), is running on the farm before that round is issued. PPR and Goat Pox
come once a year on 15 December (`_CALENDAR_ROUNDS` in `backend/app/services/cadence.py`,
from `WHOLE_HERD_SERIES` in `backend/app/services/herd_series.py`). Until a farm has its
first 15 December round, each 1st and 15th (the 15th in February, June, August and October)
brings a first PPR round and a first Goat Pox round for the goats the first rounds do not
hold (her latest first-round listing is on a round nobody skipped, or a person's "Not
eligible" or "No dose owed" about her dose still stands) and the reach rule does not cover
(`_ensure_first_rounds` in
`backend/app/services/cadence.py`), except from 17 November; a farm whose herd is recorded
gets them at the first 1st or 15th after the release is deployed: Q1 and Q17 then need
their answers before the release goes out.

| Decision | First affected round | Who decides | Answer |
| --- | --- | --- | --- |
| [Q1](#q1-herd-round-pre-credit-window) Herd-round pre-credit window | 1 Jan 2027 (CCPP, deworming), 1 Mar 2027 (FMD), 1 May 2027 (ET + HS); the farm's next annual PPR round | Vet | Decided 2026-12-18: only a dose whose due date reaches the next whole-herd round less 28 days is credited |
| [Q2](#q2-boosters-for-animals-whose-only-recorded-dose-is-their-first-in-the-app) Boosters after a first recorded dose | The day the release is deployed (its first sweep); 1 Apr 2027 | Vet, owner | Decided 2026-12-18: boost every unboosted FMD and ET course, at any age and from any source |
| [Q3](#q3-does-live-goat-pox-need-a-booster) Goat Pox booster | The day the release is deployed (its first sweep) | Vet | Decided 2026-12-18: no Goat Pox booster; one valid dose is the course, first given at 4 months |
| [Q4](#q4-does-et--tt-pre-kidding-count-as-an-et-dose) Pre-kidding ET + TT as an ET dose | The day the release is deployed (its first sweep): the monthly ET booster round lists a doe whose only ET dose is recent (a camp dose, or her quarantine day-20 ET + TT, recorded as ET) even after her pre-kidding doses; 1 May 2027 (ET + HS), then 1 June 2027 | Vet | Decided 2026-12-18: a planned ET + TT dose from EKD-44 (one for a primed doe), counted as ET and TT |
| [Q5](#q5-hs-and-ccpp-for-kids) HS and CCPP for kids | 1 Jan 2027 (CCPP), 1 May 2027 (HS) | Vet, with the DVO | Decided 2026-12-18: HS and CCPP off by default; no January CCPP round; the May round ET only |
| [Q6](#q6-course-ages-and-windows) Kid course ages and windows: a booster as early as 21 days after the first dose, first doses up to 7 days early, doses due after the 8th up to about 3 weeks late | The day the release is deployed (its first sweep) | Vet | Decided 2026-12-18: ET at 2 months + 28 days (day 7 for kids of an unprotected dam); FMD, PPR and Goat Pox at 4 months, FMD booster 28 days later; second PPR and Goat Pox at 7 months after a first dose under 6 months |
| [Q7](#q7-ccpp-and-hs-for-released-purchase-batches) CCPP and HS for released batches | 1 Jan 2027 (CCPP), 1 May 2027 (HS) | Vet, owner | Decided 2026-12-18: no CCPP or HS for released batches by default; FMD inside quarantine on days 11 and 40 |
| [Q8](#q8-herd-deworming-rounds-and-young-kids) Deworming rounds and young kids | 1 Jan 2027 | Vet | Decided 2026-12-18: no calendar drench from 1 Jan 2027; worm checks from 2 months |
| [Q9](#q9-female_kids-and-the-urine-acidifier) FEMALE_KIDS and the urine acidifier | No date: the next record | Vet | Decided 2026-12-18: the caution for every bucket except MALE_KIDS (FEMALE_KIDS added) |
| [Q10](#q10-a-fixed-ration-across-a-buckets-recipes) Fixed ration across recipes | No date: any fixed ration | Owner, nutritionist | Decided 2026-12-18: kg of the pen's main ration; other lines at equal dry matter |
| [Q11](#q11-limestone-for-the-maintenance-ration-maintenance_75_25) MAINTENANCE_75_25 limestone: the bucks' ration at about 1.2:1 Ca:P, with no floor | No date: the daily ration | Vet | Decided 2026-12-18: Ca:P 2.15 (mineral mix 0.5, limestone 1.0, maize 8.0) |
| [Q12](#q12-calcium-and-phosphorus-for-male-kids-from-weaning-to-day-90) Male kids from weaning (day 60, or earlier for an early-weaned kid) to day 90, and a moved-in male's first 14 days: their ration's Ca:P, about 1.8:1, against the 2.0:1 male floor | No date: the daily ration | Vet | Decided 2026-12-18: LACTATING_60_40 at Ca:P 2.11 (mineral mix 0.8, limestone 1.3, maize 14.1) |
| [Q13](#q13-dry-matter-intake-and-reference-weights) Dry-matter intake and reference weights behind every automatic ration | No date: every automatic ration | Nutritionist, owner | Decided 2026-12-18: PREGNANCY_EARLY 2.5% below day 100 for mature does (maidens 3.0%); growers by metabolic weight |
| [Q14](#q14-does-bought-in-kid-and-pregnancies-from-unrecorded-services) Does bought in kid: pre-kidding dose dates, the quarantine protocol's doses and ration for a pregnant arrival | The first doe recorded pregnant from an off-farm or unrecorded service | Vet, nutritionist | Decided 2026-12-18: no purchase in the last quarter of pregnancy (warning at day 113); protocol v2 doses and ration |
| [Q15](#q15-pregnancy-recheck-after-a-scan-that-could-not-tell) Pregnancy recheck: 14 days after a scan that could not tell, no later than day 60 | The first scan recorded "Not sure — check again" | Vet | Decided 2026-12-18: planned check at day 45 (pregnant from day 30); 'not sure' rechecked 21 days later, never after day 85 |
| [Q16](#q16-bought-males-step-up-into-male-kids) Bought males' step-up into Male kids: 60:40 for their first 14 days, then the finisher | The next male batch's release; for (c), the next female batch's release | Vet, nutritionist | Decided 2026-12-18: Flush 70:30 for 7 days, males 60:40 to day 21, the finisher after the ET gate |
| [Q17](#q17-ppr-repeat-interval) PPR repeat interval: every 12 months, from the farm's last PPR round | The farm's next annual PPR round; the day the release is deployed on a farm with no PPR round yet | Vet, with the DVO | Decided 2026-12-18: adults every 3 years; a 15 December round with Goat Pox |
| [Q18](#q18-quarantine-protocol-duties-and-doses-given-since-arrival-hfu-17) Quarantine protocol duties after a dose given since arrival: no day-4 combination drench after any single drench, a purchase-day dose counts, FMD and Goat Pox boosters after a round dose in quarantine | Day 4 of the next purchase batch | Vet | Decided 2026-12-18: the day-4 combination drench always given; purchase-day doses never exempt |
| [Known gap](#known-gap-a-vet-set-next-due-date-on-an-already-primed-animal) Vet date on a primed animal | The first such date | Owner, vet | Decided 2026-12-18: dated repeats join the booster-and-repeat round |

## Replaces items 5 and 6 of the health-03 hand-off

The sign-off list handed over with health-03 described, in its items 5 and 6, herd-round
age gates and an ET + HS exclusion that the code does not have. Do not sign those two
items. They are replaced by this one:

> Herd-round age gates: FMD, PPR and Goat Pox rounds leave out kids under 3 months, and
> the ET + HS round leaves out kids under 4 months (ET's age). CCPP and deworming rounds
> keep every age, so they still dose newborns. A kid under 4 months on 1 May gets ET from
> the kids' rounds but no HS until the next May. Decide whether health-07 adds HS, and
> CCPP with a minimum age, to the course.

Since health-07 a whole-herd round is age-gated by the first-dose age of each of its
programmes (`round_cohort_for_task` in `backend/app/services/health_rounds.py`): a course
programme's (FMD, PPR and Goat Pox 4 months, ET 2 months) and one outside the course by its
own template age (HS 4 months, deworming 2 months, a CCPP round the farm declares itself 3
months). Since herd-vaccines-01-cadence the May round asks ET only (its key,
`et_hs_premonsoon_round`, kept), so it is gated at ET's 2 months and, like the FMD, PPR and
Goat Pox rounds, leaves young kids to the kids' rounds (the checked gates table). Old item 6
therefore no longer applies. The decision itself
is [Q5](#q5-hs-and-ccpp-for-kids), decided on 18 December 2026: HS and CCPP become
conditional programmes, off by default (built by health-07: their tier is CONDITIONAL, so
neither joins the kids' course nor shows OVERDUE), the January CCPP round goes, and the May
round asks for ET only (built by herd-vaccines-01-cadence). Where HS is enabled it gets a course at 4 months with a booster 4
weeks later. cadence-jan27 has removed the January CCPP round and the January deworming
round; since health-08-worm-checks the worm checks (1 February, 1 June, 1 August and
1 October) list goats from 2 months, the age health-07 gave the Deworming template.

## Values the code holds today

These are the code's values until the clusters that build each decision ship; the
decided values are on the decisions' **Answer** lines and in the register.

**Constants.**

<!-- checked:constants -->
| Constant | Value | File | Used in |
| --- | --- | --- | --- |
| `PRECREDIT_REACH_TOLERANCE_DAYS` | `28` | `backend/app/services/health_rounds.py` | Q1 |
| `JUVENILE_DOSE_MAX_AGE_MONTHS` | `6` | `backend/app/services/young_stock.py` | Q1, Q17 |
| `JUVENILE_CREDIT_MAX_AGE_MONTHS` | `7` | `backend/app/services/health_rounds.py` | Q1, Q17 |
| `COHORT_LEAD_DAYS` | `7` | `backend/app/services/young_stock.py` | Q6 |
| `COHORT_CATCH_UP_DAYS` | `240` | `backend/app/services/young_stock.py` | Q2, Q6 |
| `NEAR_TERM_VACCINE_QUIET_DAYS` | `14` | `backend/app/services/young_stock.py` | Q2, Q4, Q14, Q17, H06-PARTIAL, CAL-GOAT-POX, CAL-FMD |
| `POSTPARTUM_VACCINE_DELAY_DAYS` | `14` | `backend/app/services/young_stock.py` | Q2, Q4, Q14, Q17, H06-PARTIAL, CAL-GOAT-POX, CAL-FMD |
| `VALID_DOSE_EARLY_DAYS` | `14` | `backend/app/services/vaccine_course.py` | Q2, Q6, H07-VALUES |
| `VALID_DOSE_EARLY_DAYS_LIVE` | `7` | `backend/app/services/vaccine_course.py` | Q6, H07-VALUES |
| `BOOSTER_COUNT_MIN_DAYS` | `14` | `backend/app/services/vaccine_course.py` | Q2, H07-VALUES |
| `BOOSTER_DATE_MAX_DAYS` | `42` | `backend/app/services/vaccine_course.py` | H07-VALUES |
| `NO_ALBENDAZOLE_BEFORE_GESTATION_DAY` | `45` | `backend/app/services/health_rounds.py` | Q14, H07-VALUES |
| `NEXT_DUE_SHORT_GAP_FLOOR_DAYS` | `14` | `backend/app/services/young_stock.py` | Q6 |
| `YOUNG_STOCK_COURSE_PROGRAMMES` | `FMD, PPR, Goat Pox, Enterotoxaemia (ET)` | `backend/app/services/young_stock.py` | Q5, Q6 |
| `PREGNANT_OR_LACTATING_DOE_BUCKETS` | `QUARANTINE, FOUNDATION, BREEDING, PREGNANCY_EARLY, PREGNANCY_LATE, DELIVERY, RECOVERY, RESTING` | `backend/app/models/feed_rules.py` | Q9 |
| `KID_COCCIDIOSIS_CHECK_DAY` | `28` | `backend/app/services/kidding.py` | Carried over |
| `KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS` | `21` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS` | `6` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `KID_OPG_RECHECK` | `5000` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `KID_OPG_RECOUNT_DAYS` | `7` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `KID_WEANING_EPG_TREAT_ALL` | `400` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `COCCIDIOSIS_PROBLEM_WINDOW_DAYS` | `46` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `TOLTRAZURIL_MAX_AGE_DAYS` | `42` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `TOLTRAZURIL_MAX_WEIGHT_KG` | `20` | `backend/app/services/kidding.py` | LITTER-CHECKS |
| `KID_ET_UNPROTECTED_DAM_DAY` | `7` | `backend/app/services/kidding.py` | Q6 |
| `KID_EARLY_ET_BOOSTER_DAYS` | `28` | `backend/app/services/kidding.py` | Q6 |
| `DRY_OFF_UDDER_CHECK_DAYS` | `14` | `backend/app/services/kidding.py` | Q14 |
| `PRE_KIDDING_WINDOW_START_LEAD_DAYS` | `44` | `backend/app/services/vaccine_course.py` | Q4 |
| `PRE_KIDDING_WINDOW_END_LEAD_DAYS` | `14` | `backend/app/services/vaccine_course.py` | Q4, H06-PARTIAL |
| `PRIMED_LAST_DOSE_MAX_AGE_DAYS` | `365` | `backend/app/services/vaccine_course.py` | Q4 |
| `MIN_CA_P_MALE_RATION` | `2.0` | `backend/app/models/feed_rules.py` | Q11, Q12 |
| `MIN_CA_P_RATION` | `1.5` | `backend/app/models/feed_rules.py` | Q11, Q12 |
| `RECHECK_DEFAULT_DAYS` | `14` | `backend/app/services/breeding.py` | Q15 |
| `RECHECK_LATEST_GESTATION_DAY` | `60` | `backend/app/services/breeding.py` | Q15 |
| `MALE_KIDS_STEP_UP_DAYS` | `14` | `backend/app/models/feed_rules.py` | Q16 |
| `ET_REPEAT_WINDOW_DAYS` | `14` | `backend/app/services/health.py` | Q4, Q14 |
| `ET_COURSE_BOOSTER_MIN_GAP_DAYS` | `10` | `backend/app/services/health.py` | Q14 |
| `BAKRID_NO_VACCINE_DAYS` | `28` | `backend/app/services/bakrid_guard.py` | CAL-BAKRID |
| `BAKRID_NO_FMD_DAYS` | `60` | `backend/app/services/bakrid_guard.py` | CAL-BAKRID |
| `BAKRID_LAST_ROUTINE_SCORING_DAYS` | `28` | `backend/app/services/bakrid_guard.py` | CAL-BAKRID |
| `BAKRID_CATCH_UP_DAYS` | `7` | `backend/app/services/bakrid_guard.py` | CAL-BAKRID |
| `DEWORM_VACCINE_WARN_DAYS` | `7` | `backend/app/services/health_rounds.py` | H08-GAP |
| `DEWORM_TO_VACCINE_PLAN_DAYS` | `15` | `backend/app/services/health_rounds.py` | H08-GAP |
| `DEWORM_GAP_PROGRAMMES` | `PPR, Goat Pox, FMD, Haemorrhagic Septicaemia (HS), CCPP` | `backend/app/services/health.py` | H08-GAP |
| `WORM_CHECK_DRENCH_BY_DAY` | `5` | `backend/app/services/health_rounds.py` | CAL-DEWORMING, H08-GAP |
| `KID_PEN_DRENCH_BY_DAY` | `3` | `backend/app/services/health_rounds.py` | CAL-DEWORMING, H08-GAP |
| `KID_PEN_COUNT_DAY` | `15` | `backend/app/services/cadence.py` | LITTER-CHECKS, Q6 |
| `KID_PEN_COUNT_MAX_AGE_DAYS` | `75` | `backend/app/services/cadence.py` | LITTER-CHECKS, Q6 |
| `FAMACHA_ROUND_DAYS` | `14` | `backend/app/services/cadence.py` | CAL-FAMACHA |
| `FAMACHA_ALL_PENS_DRY_SEASON_DAYS` | `28` | `backend/app/services/cadence.py` | CAL-FAMACHA |
| `DEFAULT_MEAT_WITHDRAWAL_DAYS` | `28` | `backend/app/models/medicine_reference.py` | CAL-BAKRID, CAL-DEWORMING |
| `OFF_LABEL_WITHDRAWAL_FACTOR` | `1.5` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `UNREGISTERED_MIN_WITHDRAWAL_DAYS` | `28` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS` | `116` | `backend/app/models/medicine_reference.py` | LITTER-CHECKS |
| `PROHIBITED_GIVEN_HOLD_DAYS` | `730` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `PROHIBITED_FOOD_ANIMAL_SUBSTANCES` | `nitrofuran, nitroimidazole, glycopeptide, chloramphenicol, colistin, streptomycin, dihydrostreptomycin, sulphamethoxazole, carbadox, ureidopenicillin, ceftaroline, carbapenem, monobactam, lipopeptide, oxazolidinone, fidaxomicin, plazomicin, glycylcycline, antiviral, nitazoxanide, diclofenac, aceclofenac, ketoprofen, nimesulide` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `FMD_BLEMISH_SALE_CAUTION_DAYS` | `60` | `backend/app/models/medicine_reference.py` | CAL-BAKRID, CAL-FMD |
| `SALICYLANILIDES` | `closantel, rafoxanide, oxyclozanide, niclosamide` | `backend/app/models/medicine_reference.py` | Q18, CAL-DEWORMING |
| `SALICYLANILIDE_REPEAT_MIN_DAYS` | `21` | `backend/app/models/medicine_reference.py` | Q18, CAL-DEWORMING |
| `CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR` | `3` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `CLOSANTEL_DOSE_WINDOW_DAYS` | `365` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `NO_ALBENDAZOLE_FEMALES_FROM_MONTHS` | `6` | `backend/app/models/medicine_reference.py` | H07-VALUES, Q14 |
| `NO_LEVAMISOLE_FROM_GESTATION_DAY` | `100` | `backend/app/models/medicine_reference.py` | Q14, Q18 |
| `NO_LEVAMISOLE_BUCKETS` | `PREGNANCY_LATE, DELIVERY` | `backend/app/models/medicine_reference.py` | Q14, CAL-DEWORMING |
| `TOLTRAZURIL_MANURE_SEPARATE_DAYS` | `42` | `backend/app/models/medicine_reference.py` | LITTER-CHECKS |
| `TOLTRAZURIL_MANURE_SAME_PLOT_YEARS` | `3` | `backend/app/models/medicine_reference.py` | LITTER-CHECKS |
| `DRENCH_WEIGHT_BAND_KG` | `5` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS` | `2` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `KID_MAX_AGE_MONTHS` | `6` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `ROUTINE_PAIR_SALE_WITHIN_DAYS` | `56` | `backend/app/models/medicine_reference.py` | CAL-DEWORMING |
| `TEST_DIP_MIN_GOATS` | `5` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TEST_DIP_MAX_GOATS` | `10` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `MAX_COURSE_DAYS` | `30` | `backend/app/models/medicine_reference.py` | CAL-BAKRID, LITTER-CHECKS |
| `DOSED_ON_MAX_LAG_DAYS` | `30` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `MAX_PRODUCTS_PER_RECORD` | `4` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `TICK_CHECK_GOATS` | `5` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_RECHECK_FROM_DAYS` | `5` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_RECHECK_TO_DAYS` | `7` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `ACARICIDE_MIN_EFFICACY_PERCENT` | `90` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_CHECK_MIN_TICKS_BEFORE` | `20` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_CHECK_RECENT_TREATMENT_DAYS` | `7` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_CHECK_SAME_TREATMENT_DAYS` | `1` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `SPOT_TREAT_ONLY_BUCKETS` | `PREGNANCY_LATE, DELIVERY` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `SPOT_TREAT_ONLY_FROM_GESTATION_DAY` | `100` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `TICK_COUNT_MAX` | `999` | `backend/app/models/medicine_reference.py` | CAL-ECTOPARASITE |
| `RESERVE_BAKRID_WINDOW_DAYS` | `42` | `backend/app/models/medicine_reference.py` | CAL-BAKRID |
| `POSSIBLE_PREGNANCY_MIN_AGE_MONTHS` | `6` | `backend/app/services/vaccine_deferrals.py` | Q17, CAL-GOAT-POX |
| `POSSIBLE_PREGNANCY_BUCKETS` | `BREEDING, PREGNANCY_EARLY, PREGNANCY_LATE, DELIVERY` | `backend/app/services/vaccine_deferrals.py` | Q17, CAL-GOAT-POX |
| `POSSIBLE_PREGNANCY_LIVE_PROGRAMMES` | `Goat Pox, Anthrax` | `backend/app/services/vaccine_deferrals.py` | CAL-GOAT-POX |
| `POSSIBLE_PREGNANCY_BOUND_DAYS` | `213` | `backend/app/services/vaccine_deferrals.py` | Q14, Q17, CAL-GOAT-POX |
| `PURCHASE_OPEN_SCAN_MIN_DAY` | `30` | `backend/app/services/vaccine_deferrals.py` | Q14, CAL-GOAT-POX |
| `HERD_VACCINE_EARLY_PREGNANCY_DAYS` | `42` | `backend/app/services/vaccine_deferrals.py` | Q17, CAL-FMD |
| `LIVE_VACCINE_LATEST_GESTATION_DAY` | `90` | `backend/app/services/vaccine_deferrals.py` | Q14, Q17 |
| `FMD_CLOSTRIDIAL_SPACING_DAYS` | `7` | `backend/app/services/vaccine_deferrals.py` | CAL-FMD |
| `FMD_CLOSTRIDIAL_PROGRAMMES` | `Enterotoxaemia (ET), ET + TT pre-kidding, Tetanus (TT), Black Quarter` | `backend/app/services/vaccine_deferrals.py` | CAL-FMD |
| `FEVER_THRESHOLD_C` | `40.0` | `backend/app/services/vaccine_deferrals.py` | Q17, CAL-FMD |
| `FITNESS_FAMACHA_MIN` | `4` | `backend/app/services/vaccine_deferrals.py` | Q17 |
| `FITNESS_BCS_MIN` | `2.0` | `backend/app/services/vaccine_deferrals.py` | Q17 |
| `FITNESS_RECHECK_MIN_DAYS` | `14` | `backend/app/services/vaccine_deferrals.py` | Q17 |
| `BATCH_FEVER_RECHECK_DAYS` | `7` | `backend/app/services/vaccine_deferrals.py` | Q14, Q17 |
| `FITNESS_MAX_RECHECKS` | `2` | `backend/app/services/vaccine_deferrals.py` | Q17 |
| `FITNESS_KILLED_PROGRAMMES` | `FMD, Enterotoxaemia (ET), ET + TT pre-kidding, Tetanus (TT), Haemorrhagic Septicaemia (HS), CCPP, Black Quarter, Johne's Disease` | `backend/app/services/vaccine_deferrals.py` | Q17, CAL-FMD |
| `MARKET_READY_FMD_OWED_AFTER_DAYS` | `60` | `backend/app/services/vaccine_deferrals.py` | CAL-FMD |
| `ET_FINISHER_FIRST_REPEAT_MONTHS` | `3` | `backend/app/services/health.py` | Known gap, Q6 |
| `ET_FINISHER_REPEAT_MONTHS` | `4` | `backend/app/services/health.py` | Known gap, Q6 |
| `ET_GROWER_REPEAT_MONTHS` | `4` | `backend/app/services/health.py` | Known gap, Q6 |
| `ET_EARLY_COURSE_RESTARTS_PROTOCOL` | `True` | `backend/app/services/health.py` | Known gap, Q6 |
| `DATED_REPEAT_MIN_DAYS` | `15` | `backend/app/services/health.py` | Known gap, Q2, CAL-ET-HS |
| `KIDS_ROUND_GIVE_FROM_DAY` | `10` | `backend/app/services/young_stock.py` | H08-GAP, Q6 |
| `KIDS_ROUND_GIVE_FROM_MONTHS` | `2, 6, 8, 10` | `backend/app/services/young_stock.py` | H08-GAP, Q6 |
| `JUVENILE_SECOND_DOSE_AGE_MONTHS` | `7` | `backend/app/services/young_stock.py` | Q17, CAL-GOAT-POX |
| `JUVENILE_SECOND_DOSE_BLOCKED_MONTHS` | `6, 7, 8, 9` | `backend/app/services/young_stock.py` | Q17, CAL-GOAT-POX |
| `JUVENILE_SECOND_DOSE_MIN_GAP_DAYS` | `28` | `backend/app/services/young_stock.py` | Q17, CAL-GOAT-POX |
| `KIDDING_LATEST_AFTER_EKD_DAYS` | `5` | `backend/app/services/young_stock.py` | Q2, Known gap |
<!-- /checked:constants -->

**Seeded vaccine templates** (`VACCINE_TEMPLATES` and `VACCINE_TEMPLATE_METADATA` in
`backend/app/seed.py`: the template fields `programme_tier`, `first_dose_age_months`,
`booster_weeks` and `repeat_months`; health-07 set the register's values, and migration
`a7c9e1b3d5f8` rewrote a database's rows that still held the earlier seeded ones). Only a
CORE programme is due by age and interval: the schedule page never shows a CONDITIONAL,
TRIGGERED or ADVISORY one OVERDUE (H07-TIERS), and only CORE programmes form the kids'
course. The booster is given that many days after the first dose (`_booster_interval` in
`backend/app/services/health.py` rounds the weeks half up: 4 weeks are 28 days).

"Herd-round credit" is the template's `precredit_rule`, how a whole-herd round credits an
earlier dose (`precredit_recent_coverage` in `backend/app/services/health_rounds.py`;
built by hfu-08, Q1). `reach`: a round on day S credits the animal's latest dose only
while its repeat date (the dose plus the repeat interval) reaches the programme's next
whole-herd round after S less `PRECREDIT_REACH_TOLERANCE_DAYS` (28 days). The next round
is read from the last column ("Whole-herd series", `WHOLE_HERD_SERIES` in
`backend/app/services/herd_series.py`): a programme with no series on the farm (HS, CCPP
and Anthrax until a farm enables them) looks one repeat interval ahead, so a round
credits only its doses from the 28 days before it. `none`: no earlier dose is credited,
only the round's own, a drench dated on the day the rule judges (Deworming: every worm
check lists its goats, and a drench given while it is open counts for it wherever it is
recorded; health-08-worm-checks). "no rule": no herd round asks for the programme. The
`fraction` rule (a dose within half the repeat interval) and its
`PRECREDIT_REPEAT_FRACTION` are deleted (health-08-worm-checks, Q1; migration
`c8e0a2b4d6f9`).

<!-- checked:templates -->
| Programme | Tier | First-dose age (months) | Booster (weeks) | Booster (days) | Repeat (months) | Herd-round credit | Whole-herd series |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FMD | CORE | 4 | 4 | 28 | 6 | reach | 1 March, 1 September |
| PPR | CORE | 4 | none | none | 36 | reach | 15 December |
| Goat Pox | CORE | 4 | none | none | 36 | reach | 15 December |
| Enterotoxaemia (ET) | CORE | 2 | 4 | 28 | 12 | reach | 1 May |
| ET + TT pre-kidding | CORE | none | none | none | none | no rule | none |
| Haemorrhagic Septicaemia (HS) | CONDITIONAL | 4 | 4 | 28 | 12 | reach | 1 May, where enabled |
| CCPP | CONDITIONAL | 3 | none | none | 12 | reach | 1 May, where enabled |
| Anthrax | CONDITIONAL | 6 | none | none | 12 | reach | 1 May, where enabled |
| Tetanus (TT) | TRIGGERED | 3 | none | none | 12 | no rule | none |
| Deworming | TRIGGERED | 2 | none | none | none | none | none |
| Anti-coccidial drench | TRIGGERED | 1 | none | none | none | no rule | none |
| Black Quarter | ADVISORY | 6 | none | none | 12 | no rule | none |
| Johne's Disease | ADVISORY | 6 | none | none | 12 | no rule | none |
<!-- /checked:templates -->

The Anti-coccidial drench is recorded as a TREATMENT (its template's `event_type`), and
its row stops applying after 6 months of age (`max_age_months`); Deworming is recorded
as a DEWORMING, every vaccine as a VACCINE (`validated_template` in
`backend/app/services/health.py`).

**Whole-herd rounds** (`_CALENDAR_ROUNDS` in `backend/app/services/cadence.py`, from
`WHOLE_HERD_SERIES` in `backend/app/services/herd_series.py` and the worm checks, plus a
farm's first PPR and Goat Pox rounds and the kid-pen count). The age gate leaves out animals with a known or
estimated birth date younger than that. "Pens" are the pens a round lists (`WORM_CHECK_PENS`
in `backend/app/services/health_rounds.py`), as they stand on the day it is declared.
"Leaves animals to the kids' rounds" means the round also leaves out an animal the
young-stock rounds will give that dose; see the [domain model](domain.md#young-stock-course).
"No" means every animal the gate admits is listed.

<!-- checked:gates -->
| Round | Title key | Programmes | Age gate (months) | Pens | Leaves animals to the kids' rounds |
| --- | --- | --- | --- | --- | --- |
| FMD vaccination round (1 March, 1 September) | `fmd_vaccination_round` | FMD | 4 | every pen | yes |
| ET pre-monsoon round (1 May) | `et_hs_premonsoon_round` | Enterotoxaemia (ET) | 2 | every pen | yes |
| PPR round (15 December) | `ppr_vaccination_round` | PPR | 4 | every pen | yes |
| Goat Pox round (15 December) | `goat_pox_round` | Goat Pox | 4 | every pen | yes |
| First PPR round (a farm's 1st and 15th before its first 15 December round) | `ppr_first_round` | PPR | 4 | every pen | yes |
| First Goat Pox round (a farm's 1st and 15th before its first 15 December round) | `goat_pox_first_round` | Goat Pox | 4 | every pen | yes |
| Pre-kidding worm check (February) | `prekidding_worm_check` | Deworming | 2 | PREGNANCY_LATE, DELIVERY, RECOVERY, MALE_KIDS, FEMALE_KIDS | no |
| Worm check (June, August, October) | `deworming_round` | Deworming | 2 | every pen | no |
| Kid-pen worm count (from the 15th, as needed) | `kid_pen_worm_count` | Deworming | 2 | MALE_KIDS, FEMALE_KIDS | no |
<!-- /checked:gates -->

No seasonal round comes in January. No round comes in November either: since
herd-vaccines-01-cadence the PPR and Goat Pox rounds come together on 15 December (from the
15th, never from 1 to 14 December), the May round asks ET only, and a farm's first PPR and
Goat Pox rounds list the goats the first rounds do not hold (a skipped one puts its goats
off to the next session, but never a goat a person left out as "Not eligible" or "No dose
owed"), and never once the farm holds its 15 December round of the vaccine. The CCPP round that came every January and the
January deworming round were removed by cadence-jan27
([CAL-CCPP](#cal-ccpp-the-january-ccpp-round) and
[CAL-DEWORMING](#cal-deworming-worm-checks-in-place-of-calendar-drenching)). The key of
the CCPP round, `ccpp_round`, stays a herd round series (`RETIRED_HERD_ROUND_KEYS` in
`backend/app/services/cadence.py`), so the rows a farm already holds are kept as history
([Data retention](data-retention.md#terminal-duties-and-the-husbandry-cadence)).

The three worm checks are worked as checks (health-08-worm-checks): FAMACHA and the Five
Point Check for every listed goat, one pooled dung sample per pen, and a drench only for the
goats and pens the rules pick (the pen limits are in the table below), kid pens by the 3rd
and every pen by the 5th. From June to October a check is also that fortnight's FAMACHA
scoring, so it scores every goat from 1 month, the young kids it does not list too (the list
and a pen drench stay at 2 months). A worm check is issued only in its own month, never late
for a month already past; a new farm gets the month's check on the day it records its first
goats. The kid-pen count comes from the 15th of a month whose next month's kids' round gives
a goat in a kid pen its 4-month vaccines, when the kid pens were last counted (a worm check,
due by the day of the sweep, that listed a goat now in a kid pen) more than 75 days before
that 15th. None credits an earlier drench (Q1). The FAMACHA round and the external-parasite
check are plain duties, not herd rounds: see [CAL-FAMACHA](#cal-famacha-famacha-scoring) and
[CAL-ECTOPARASITE](#cal-ectoparasite-external-parasites).

**Worm-check pen limits** (`WORM_CHECK_PEN_EPG_LIMITS` and `WORM_CHECK_REFUGIA_PENS` in
`backend/app/services/health_rounds.py`; the herd-round panel's worm-check guide states them
to the crew). A pen whose pooled count is at or over its limit is drenched; in the pens
marked "yes" its healthy adult does (18 months or older, not a buck, FAMACHA 1-2, body score
3 or more) are spared. The stored counts and the pen decision come with tst-scores.

<!-- checked:worm-checks -->
| Pen | Limit (eggs per gram) | Healthy adult does spared |
| --- | --- | --- |
| PREGNANCY_LATE | 200 | no |
| DELIVERY | 200 | no |
| RECOVERY | 200 | no |
| MALE_KIDS | 400 | no |
| FEMALE_KIDS | 400 | no |
| FOUNDATION | 400 | yes |
| BREEDING | 400 | yes |
| PREGNANCY_EARLY | 500 | yes |
| RESTING | 500 | yes |
<!-- /checked:worm-checks -->

**Pre-kidding duties** (`record_ultrasound_result` in `backend/app/services/breeding.py`).
Confirming a pregnancy puts both duties on the board for the doe, every pregnancy,
whatever her vaccination history. Each is recorded against the template in the last
column (Q4).

<!-- checked:pre-kidding -->
| Duty | Title key | Due (days before the expected kidding date) | Recorded against |
| --- | --- | --- | --- |
| Pre-kidding ET+TT vaccine | `pre_kidding_vaccine` | 40 | ET + TT pre-kidding |
| Pre-kidding ET+TT vaccine booster | `pre_kidding_vaccine_booster` | 25 | ET + TT pre-kidding |
<!-- /checked:pre-kidding -->

**Seeded rations' calcium:phosphorus** (`FEED_RECIPES` in `backend/app/seed.py`, valued by
`recipe_minerals` in `backend/app/models/feed_rules.py` with the conservative Ca 20 / P 12
mineral mix). Ca:P is given as the recipes page shows it: two decimals, never rounded up.
The floor is the recipe's entry in `RECIPE_MIN_CA_P` in `backend/app/models/feed_rules.py`,
which `backend/tests/test_feed_minerals.py` holds the seeded recipe to. "Fed to" is where
the plan (`recipe_for_context` in `backend/app/models/feed_rules.py`) puts it. These are
book values, to confirm with a feed-lab Ca + P test (Q11, Q12).

<!-- checked:ca-p -->
| Recipe | Ca:P | Floor | Limestone (kg per 100 kg as fed) | Fed to |
| --- | --- | --- | --- | --- |
| FATTENING_50_50 | 2.20 | 2.0 | 1.5 | MALE_KIDS from day 91 (or of unknown age), a male moved in over 90 days old from his 15th day there |
| LACTATING_60_40 | 1.82 | 1.5 | 1.0 | FOUNDATION, PREGNANCY_LATE, DELIVERY, RECOVERY (the does), FEMALE_KIDS, MALE_KIDS from weaning (day 60, or earlier for an early-weaned kid) to day 90 and a male moved in over 90 days old for his first 14 days there, QUARANTINE (a doe from gestation day 100, or nursing kids born there, after the dry-stover days 1–3) |
| MAINTENANCE_75_25 | 1.21 | none | none | BREEDING (the bucks, and the does), QUARANTINE after the dry-stover days 1–3, PREGNANCY_EARLY, RESTING until day 10 |
| FLUSH_70_30 | 1.51 | 1.5 | 0.5 | RESTING from day 10 |
| CREEP | 1.60 | 1.5 | 1.5 | RECOVERY (the kids with their dam), QUARANTINE (kids born there) |
<!-- /checked:ca-p -->

**Dry-matter intake and reference weights** (`BUCKET_DMI_PCT_BW`, `BUCKET_REFERENCE_WEIGHT_KG`
and `BUCKET_PRIMARY_RECIPE` in `backend/app/models/feed_rules.py`; Q13). The dry matter at
the reference weight is the weight times the intake. The default is that dry matter as fed
of the bucket's primary recipe, on the 0.05 kg grid (`GOAT_BUCKET_KG_PER_HEAD` in
`backend/app/models/feed_rules.py`; `BUCKET_DEFINITIONS` in `backend/app/seed.py` seeds the
same amounts).

<!-- checked:intake -->
| Bucket | Dry-matter intake (% of body weight) | Reference weight (kg) | Primary recipe | Dry matter at the reference weight (kg) | Default (kg as fed a head) |
| --- | --- | --- | --- | --- | --- |
| QUARANTINE | 3.0 | 25 | MAINTENANCE_75_25 | 0.75 | 1.25 |
| FOUNDATION | 3.5 | 20 | LACTATING_60_40 | 0.70 | 1.05 |
| BREEDING | 3.0 | 30 | MAINTENANCE_75_25 | 0.90 | 1.50 |
| PREGNANCY_EARLY | 3.0 | 32 | MAINTENANCE_75_25 | 0.96 | 1.60 |
| PREGNANCY_LATE | 3.5 | 34 | LACTATING_60_40 | 1.19 | 1.80 |
| DELIVERY | 3.5 | 35 | LACTATING_60_40 | 1.225 | 1.85 |
| RECOVERY | 4.0 | 31 | LACTATING_60_40 | 1.24 | 1.90 |
| RESTING | 3.0 | 30 | MAINTENANCE_75_25 | 0.90 | 1.50 |
| MALE_KIDS | 3.5 | 17 | FATTENING_50_50 | 0.595 | 0.85 |
| FEMALE_KIDS | 3.5 | 14 | LACTATING_60_40 | 0.49 | 0.75 |
<!-- /checked:intake -->

**Medicines** (`MEDICINE_MEAT_WITHDRAWAL_DAYS`, `GOAT_DRENCH_DOSE_MG_PER_KG`,
`COCCIDIOSTAT_DOSE_MG_PER_KG`, `DRENCH_BAND_SUBSTANCES` and `NEVER_ABOVE_SUBSTANCES` in
`backend/app/models/medicine_reference.py`; built by medicine-register). The goat table a
record's sale hold is read from: by the route class the record gives it (any form, by mouth,
by injection, on the skin), and the goat dose by mouth with how each goat is weighed for it.
A registered product holds for the longest of its label's goat value and its ingredients'
values here; with no goat value and an ingredient with no value for its route, the
off-label term (the constants above) is added. A substance listed only for another route
sets a floor of its longest value.

<!-- checked:medicines -->
| Substance | Classes | Route | Goat meat withdrawal (days) | Goat dose by mouth (mg/kg) | Weighed by |
| --- | --- | --- | --- | --- | --- |
| oxytetracycline | ANTIBIOTIC | any | 28 | none | none |
| meloxicam | NSAID | any | 28 | none | none |
| flunixin | NSAID | any | 28 | none | none |
| ceftiofur | ANTIBIOTIC | any | 28 | none | none |
| penicillin | ANTIBIOTIC | any | 28 | none | none |
| closantel | SALICYLANILIDE | any | 56 | 10 | own weight, never above |
| triclabendazole | BENZIMIDAZOLE | any | 84 | 12 | own weight |
| oxyclozanide | SALICYLANILIDE | any | 28 | 15 | own weight, never above |
| toltrazuril | COCCIDIOSTAT | any | 116 | 20 | own weight |
| amprolium | COCCIDIOSTAT | any | 28 | 50 | own weight |
| fenbendazole | BENZIMIDAZOLE | ORAL | 16 | 10 | 5-kg band, top weight |
| albendazole | BENZIMIDAZOLE | ORAL | 14 | 20 | own weight |
| levamisole | IMIDAZOTHIAZOLE | ORAL | 4 | 12 | own weight, never above |
| ivermectin | MACROCYCLIC_LACTONE | ORAL | 14 | 0.4 | 5-kg band, top weight |
| moxidectin | MACROCYCLIC_LACTONE | ORAL | 17 | 0.4 | own weight |
| ivermectin | MACROCYCLIC_LACTONE | INJECTION | 28 | none | none |
| tylosin | ANTIBIOTIC | INJECTION | 42 | none | none |
| enrofloxacin | ANTIBIOTIC | INJECTION | 14 | none | none |
| cypermethrin | PYRETHROID | TOPICAL | 3 | none | none |
<!-- /checked:medicines -->

**Goat withdrawal floors** (`GOAT_WITHDRAWAL_FLOOR_DAYS` and `FLOOR_BASIS` in
`backend/app/models/medicine_reference.py`; built by medicine-fu-01). A floor raises the hold
of a registered product or a typed name giving the drug by that route (any route where the
table says any) to at least its days; it never lowers a hold and never switches off the
off-label term, so a cattle-only label keeps its longer hold.

<!-- checked:withdrawal-floors -->
| Substance | Classes | Route | Floor days | Basis |
| --- | --- | --- | --- | --- |
| deltamethrin | PYRETHROID | TOPICAL | 20 | Butox Vet goat label 20 |
| amitraz | FORMAMIDINE | TOPICAL | 7 | Ashitraz goat label 7 (stricter than Extick 1) |
| buparvaquone | TICK_FEVER | INJECTION | 63 | Butalex cattle 42 x 1.5 |
| diminazene | TICK_FEVER | INJECTION | 21 | Diminacin RTU goat label 21 |
| imidocarb | TICK_FEVER | INJECTION | 320 | Imizol cattle 213 x 1.5 |
| aminoglycoside | ANTIBIOTIC | any | 548 | FARAD: gentamicin up to 18 months in cattle |
| tilmicosin | ANTIBIOTIC | INJECTION | 105 | Micotil cattle 70 x 1.5 |
<!-- /checked:withdrawal-floors -->

**Prescriptions** (`PAPERWORK_SUBSTANCES`, `importance_of` and `RESERVE_CODES` in
`backend/app/models/medicine_reference.py`; built by medicine-fu-01). Each antibiotic, pain
and fever medicine and tick fever medicine a farm may give, with an antibiotic's category in
the EMA's AMEG categorisation, and what a record giving it needs before it is saved as
prescribed. A third- or fourth-generation cephalosporin given with a beta-lactamase
inhibitor is category A, and a category A or B record for a male of a Bakrid's lot within
`RESERVE_BAKRID_WINDOW_DAYS` of it needs a culture result; the refused drugs are on the
constants table above.

<!-- checked:prescriptions -->
| Substance | Class | AMEG category | A record needs |
| --- | --- | --- | --- |
| oxytetracycline | ANTIBIOTIC | D | the vet and the prescription |
| tylosin | ANTIBIOTIC | C | the vet and the prescription |
| enrofloxacin | ANTIBIOTIC | B | the vet, the prescription and a culture result or the vet's written reason |
| ceftiofur | ANTIBIOTIC | B | the vet, the prescription and a culture result or the vet's written reason |
| penicillin | ANTIBIOTIC | D | the vet and the prescription |
| amoxicillin | ANTIBIOTIC | D | the vet and the prescription |
| ampicillin | ANTIBIOTIC | D | the vet and the prescription |
| cloxacillin | ANTIBIOTIC | D | the vet and the prescription |
| doxycycline | ANTIBIOTIC | D | the vet and the prescription |
| chlortetracycline | ANTIBIOTIC | D | the vet and the prescription |
| tetracycline | ANTIBIOTIC | D | the vet and the prescription |
| florfenicol | ANTIBIOTIC | C | the vet and the prescription |
| lincomycin | ANTIBIOTIC | C | the vet and the prescription |
| tilmicosin | ANTIBIOTIC | C | the vet and the prescription |
| tulathromycin | ANTIBIOTIC | C | the vet and the prescription |
| aminoglycoside | ANTIBIOTIC | C | the vet and the prescription |
| sulphonamide | ANTIBIOTIC | D | the vet and the prescription |
| quinolone | ANTIBIOTIC | B | the vet, the prescription and a culture result or the vet's written reason |
| cephalosporin | ANTIBIOTIC | B | the vet, the prescription and a culture result or the vet's written reason |
| cefalexin | ANTIBIOTIC | C | the vet and the prescription |
| meloxicam | NSAID | none | the vet and the prescription |
| flunixin | NSAID | none | the vet and the prescription |
| buparvaquone | TICK_FEVER | none | the vet and the prescription |
| diminazene | TICK_FEVER | none | the vet and the prescription |
| imidocarb | TICK_FEVER | none | the vet and the prescription |
<!-- /checked:prescriptions -->

**Vaccine deferrals** (`DEFERRAL_RULES` in `backend/app/services/vaccine_deferrals.py`, built
by herd-round-deferrals-and-spacing). One rule decides, on every vaccine list (the herd's,
the kids' and booster rounds, the owed-dose rounds, a purchase batch's protocol duties, a
goat's own duty and a one-goat or pen record), which goat waits for which vaccine today:
the first reason below that applies, in this order, leaves her out of that vaccine with a
deferral row (`vaccine_deferrals`), and the dose is owed from the day in the last column,
when the owed-dose round of the first 1st or 15th on or after it asks for it
(`_ensure_owed_dose_sessions` in `backend/app/services/cadence.py`; the Bakrid lot's on the
catch-up day). A record naming a goat the rule leaves out is refused unless it names her as
already vaccinated (`vaccine_deferral_given_ids`), and her record keeps the reasons it
overrode.

<!-- checked:deferrals -->
| Reason | Vaccines | Lists | Owed from |
| --- | --- | --- | --- |
| `DISEASE_HOLD` | every vaccine, an unnamed one included | every list | the first session on or after the hold is cleared |
| `QUIET_PERIOD` | every vaccine | every list except a triggered one | the first session on or after kidding + 14 (abortion + 14) |
| `BAKRID_FMD` | FMD and an unnamed vaccine | every list except a triggered one (a purchase batch's only when its day 45 is on or before Bakrid + 6) | the Bakrid catch-up day (Bakrid + 7) |
| `BAKRID_VACCINE` | every named vaccine but FMD | every list except a triggered one (a purchase batch's only when its day 45 is on or before Bakrid + 6) | the Bakrid catch-up day (Bakrid + 7) |
| `MARKET_READY_FMD` | FMD | the herd, kids', booster and owed lists | 60 days after the first list since his last FMD dose that left him out (with none, on an owed list: 60 days after he first became market-ready in the male kids pen) |
| `PPR_LATE_PREGNANCY` | PPR and an unnamed vaccine | every list except a triggered one | the first session on or after kidding + 14 |
| `PPR_POSSIBLE_PREGNANCY` | PPR and an unnamed vaccine | every list except a triggered one | kidding or abortion + 14, a not-pregnant scan, or a move out of the breeding and pregnancy pens |
| `LIVE_VACCINE_POSSIBLE_PREGNANCY` | Goat Pox, Anthrax and an unnamed vaccine | every list except a triggered one | kidding or abortion + 14, a not-pregnant scan, or a move out of the breeding and pregnancy pens |
| `PPR_PREGNANCY_DAY_UNKNOWN` | PPR and an unnamed vaccine | the herd, kids', booster, owed and record lists | her service, scan or kidding recorded |
| `EARLY_PREGNANCY` | every vaccine | the herd, kids', booster, owed and record lists | service + 42 |
| `FMD_CLOSTRIDIAL_SPACING` | FMD and an unnamed vaccine; for a Bakrid sale male in the week before his 60 days without FMD, also ET, ET + TT, tetanus and Black Quarter (a wound tetanus on a record excepted) | every list except a goat's own duty and a triggered one | 7 days after the ET, ET + TT, tetanus or Black Quarter dose (on the kids' and booster lists, once per FMD dose: one that month, or listed, holds FMD to next month's kids' round day, never past a Bakrid sale male's 60 days without FMD); for a Bakrid sale male's ET, ET + TT, tetanus or Black Quarter in that week, 7 days after his FMD dose or after the day his FMD is due |
| `QUARANTINE_DRENCH_SPACING` | PPR, Goat Pox, FMD, HS, CCPP and an unnamed vaccine, for a goat in batch quarantine | every list except a triggered one | 7 days after her drench (before a drench listing her in the next 6 days: 7 days after its due date; a fluke drench or re-drench whose day has passed: 7 days after today until it is given; while her quarantine drench is owed: once it is given) |
| `RELEASED_TODAY` | every vaccine, an unnamed one included | every list except a triggered one | the day after she left the quarantine pen |
| `FITNESS` | every vaccine (a killed one waits for a fever or illness only) | every list except a triggered one | 14 days after the mark (7 on a batch dose for a fever or illness, or after an earlier failed check of hers on a live batch dose) |
| `JUVENILE_SECOND_DOSE_SEASON` | PPR, Goat Pox and an unnamed vaccine, for a goat whose every valid dose of it was given under 6 months (her second dose) | the herd (not a round a person declared), kids', booster, owed and record lists | 10 October |
<!-- /checked:deferrals -->

**Quarantine protocol.** Built by quarantine-v2 (round A): every purchase batch's protocol
is one step table (`QUARANTINE_STEPS` in `backend/app/models/helpers.py`), in this order. A
scheduled step's day counts days 1 to 3 from the purchase date and day 4 on from the
batch's protocol anchor (day N due on that date plus N − 1 days); a conditional step is
created by a result and a goat-list step by the catch-up planner or the record route, for
the goats it names (day none). Scope says whom a step lists: the batch's goats in
QUARANTINE (BATCH), the goats it names (GOATS), the batch for the day-30 vet visit
(COHORT), every goat in the quarantine shed whatever its batch (WARD, the skin-parasite
treatment and its repeat), or the goats whose course is due that booster. Close
HEALTH_RECORD is a linked batch record; enabled_by HS is the farm's HS switch at purchase
(`hs_in_protocol`); only_for FEMALES_OR_SIRES is a batch holding females, or bought as
breeding sires. Built by quarantine-v2 (round B): ARRIVAL_FORM is the day-1 arrival check
(`POST /api/quarantine/batches/{id}/arrival-inspection`), SAMPLES_FORM the samples form
(`POST /api/health/test-results/samples`: a step closes once every goat it lists is sampled
or marked 'no sample today'), and TREATMENT_RECORD the duty's Done once a live farm treatment
of the step's evidence covers every goat it lists (repair 1, `TREATMENT_EVIDENCE` in
`backend/app/services/quarantine_treatments.py`): an acaricide or lousicide for the skin steps,
the vet's ivermectin injection for mange (a drench by mouth does not count), a tick-fever drug
(buparvaquone, diminazene, imidocarb or oxytetracycline) matched to the organism a positive
smear names; counted from the step's own start day (the finding or sample day), a repeat only
14 or more days after her own dose; or the goat was left out with a recorded reason (on a mange
or tick-fever step, the owner's only). The refusal names each goat's need. A footbath the arrival
check answers 'not done' is asked the next morning (`quarantine_footbath`, repair 5). Which goats
each step names, and until when, is read from the live evidence by one settle step (repair 5,
`backend/app/services/quarantine_settle.py`).

<!-- checked:quarantine-protocol -->
| Key | Day | Category | Kind | Scope | Close | Enabled by | Only for | Booster of |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `quarantine_arrival_inspection` | `1` | `QUARANTINE` | `SCHEDULED` | `BATCH` | `ARRIVAL_FORM` | none | none | none |
| `quarantine_dung_sample` | `1` | `QUARANTINE` | `SCHEDULED` | `BATCH` | `SAMPLES_FORM` | none | none | none |
| `quarantine_rest` | `1` | `QUARANTINE` | `SCHEDULED` | `BATCH` | `DONE` | none | none | none |
| `quarantine_deworm` | `4` | `DEWORMING` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_et_dose1` | `4` | `VACCINE` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_liver_tonic` | `5` | `QUARANTINE` | `SCHEDULED` | `BATCH` | `DONE` | none | none | none |
| `quarantine_ppr_vaccine` | `11` | `VACCINE` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_goat_pox_vaccine` | `11` | `VACCINE` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_fmd_vaccine` | `11` | `VACCINE` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_dung_counts` | `18` | `QUARANTINE` | `SCHEDULED` | `BATCH` | `SAMPLES_FORM` | none | none | none |
| `quarantine_hs_vaccine` | `18` | `VACCINE` | `SCHEDULED` | `BATCH` | `HEALTH_RECORD` | `HS` | none | none |
| `quarantine_et_booster` | `25` | `VACCINE` | `SCHEDULED` | `ET_BOOSTER_DUE` | `HEALTH_RECORD` | none | none | `Enterotoxaemia (ET)` |
| `quarantine_vet_visit` | `30` | `QUARANTINE` | `SCHEDULED` | `COHORT` | `SAMPLES_FORM` | none | `FEMALES_OR_SIRES` | none |
| `quarantine_fmd_booster` | `39` | `VACCINE` | `SCHEDULED` | `FMD_BOOSTER_DUE` | `HEALTH_RECORD` | none | none | `FMD` |
| `quarantine_hs_booster` | `39` | `VACCINE` | `SCHEDULED` | `HS_BOOSTER_DUE` | `HEALTH_RECORD` | `HS` | none | `Haemorrhagic Septicaemia (HS)` |
| `quarantine_release` | `45` | `BUCKET_MOVE` | `SCHEDULED` | `BATCH` | `DONE` | none | none | none |
| `quarantine_fluke_drench` | none | `DEWORMING` | `CONDITIONAL` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_redrench` | none | `DEWORMING` | `CONDITIONAL` | `BATCH` | `HEALTH_RECORD` | none | none | none |
| `quarantine_drench_catch_up` | none | `DEWORMING` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_catch_up_ppr` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_catch_up_goat_pox` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_catch_up_fmd` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_catch_up_fmd_booster` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | `FMD` |
| `quarantine_catch_up_et` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_catch_up_et_booster` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | `Enterotoxaemia (ET)` |
| `quarantine_catch_up_hs` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | `HS` | none | none |
| `quarantine_tt_follow_up` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_et_follow_up` | none | `VACCINE` | `GOAT_LIST` | `GOATS` | `HEALTH_RECORD` | none | none | none |
| `quarantine_skin_treatment` | none | `QUARANTINE` | `CONDITIONAL` | `WARD` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_skin_repeat` | none | `QUARANTINE` | `CONDITIONAL` | `WARD` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_skin_repeat_late` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_skin_scraping` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_mange_treatment` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_mange_repeat` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_blood_smear` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_tick_fever_treatment` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `TREATMENT_RECORD` | none | none | none |
| `quarantine_footbath` | none | `QUARANTINE` | `CONDITIONAL` | `BATCH` | `DONE` | none | none | none |
| `quarantine_redrench_counts` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_count_catch_up` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_resample` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_rescan` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_brucellosis_rbpt` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_brucellosis_confirm` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_brucellosis_reconfirm` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_brucellosis_retest` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
| `quarantine_johnes_retest` | none | `QUARANTINE` | `GOAT_LIST` | `GOATS` | `SAMPLES_FORM` | none | none | none |
<!-- /checked:quarantine-protocol -->

## Decisions

### Q1. Herd-round pre-credit window

**Current behaviour.** Since hfu-08 a whole-herd round credits an earlier dose by the
template's credit rule (`precredit_rule`, the "Herd-round credit" column of the checked
templates table; `precredit_recent_coverage` in `backend/app/services/health_rounds.py`).
For FMD, ET, PPR and Goat Pox (and HS, CCPP and Anthrax) it is the reach rule. When the
round is declared on day S, a target's latest dose of a programme, read with any dose less
than 14 days before it as one dose dated on the first (as its schedule page reads them),
is marked covered only while its repeat date (that dose plus the template's
`repeat_months`) reaches the programme's next whole-herd round after S less
`PRECREDIT_REACH_TOLERANCE_DAYS` in `backend/app/services/health_rounds.py` (28). The next
round comes from `WHOLE_HERD_SERIES` in `backend/app/services/herd_series.py`: FMD on
1 March and 1 September, ET on 1 May, PPR and Goat Pox on 15 December, and HS, CCPP and
Anthrax on 1 May only on a farm that enables them (until then they look one repeat
interval ahead, so a round credits only their doses from the 28 days before it). Three
refinements: a lone first dose of a booster programme (FMD, ET) counts only until its
booster date; a dated repeat (a vet-set or farm-protocol next-due date on the dose of a
completed course, or on a PPR or Goat Pox dose) counts once that date is more than 28 days
after S and, since no duty asks it on that date yet, reaches the programme's next
whole-herd round less 28 days (`dated_repeat_floor`), and a dose from the 28 days before
S whose own repeat date reaches that round counts while its date is more than 28 days
after S (`dated_repeat_credited`); and a PPR or Goat Pox dose given
under `JUVENILE_DOSE_MAX_AGE_MONTHS` (6 months of age) counts only while the animal is
under `JUVENILE_CREDIT_MAX_AGE_MONTHS` (7), and until then by that rule alone: a vet's
date on it (the 7-month second dose, say) counts while it is after S, never by the
dated-repeat floor, so no round gives the second live dose before 7 months unless the
vet's own date has passed. A dose dated on S itself is the round's own dose and counts
whatever its due date: a dose given while a round is open is judged as of its own day
(`credit_open_rounds`, and a void's re-credit), so it closes that round's ask whatever
booster or repeat date the vet wrote on it, and no round asks for a second dose days after
the first (it would count for nothing: doses less than 14 days apart are one dose). A
pre-kidding ET + TT dose is an ET dose here (Q4). Since herd-vaccines-01-cadence the
cadence's whole-herd rounds are the series table's own dates, and a farm's first PPR and
Goat Pox rounds credit by the same rule and are never a programme's next round (the
anniversary PPR round is deleted). Before hfu-08 every programme
credited a dose dated within half its repeat interval (the `fraction` rule and its
`PRECREDIT_REPEAT_FRACTION`, deleted by health-08-worm-checks with migration
`c8e0a2b4d6f9`), and the next ask came a full cycle later. So:

- ET: a dose on 2 November 2025 (the second dose of a course, or a yearly repeat) of an
  adult outside the farm protocol's ET groups (a doe in the does' pens, a buck in the
  breeding pen: the meat males and young females get the protocol's dated repeats, the
  [Known gap](#known-gap-a-vet-set-next-due-date-on-an-already-primed-animal)) is not
  credited by the round declared on 1 May 2026: its repeat date, 2 November 2026, falls
  short of 3 April 2027 (the 1 May 2027 round less 28 days), so the round gives the dose,
  and no ET gap runs past 12 months and 28 days. Its schedule page shows ET due on
  2 November 2026 and OVERDUE from 3 November 2026; before hfu-08 the half-interval
  window credited the dose, and nothing asked for ET until the 1 May 2027 round, 18
  months after it.
- FMD: a dose on 29 December 2026 that completes an animal's course is not credited by
  the 1 March 2027 round: its repeat date, 29 June 2027, falls short of 4 August 2027
  (1 September less 28 days); a dose from 4 February 2027 is. The schedule page shows FMD
  due on 29 June 2027 and OVERDUE from 30 June 2027; before hfu-08 the 1 March round
  credited the dose and the next ask was the September 2027 round, about 8 months after
  it.
- PPR and Goat Pox: a round declared on 15 December 2027 credits adult doses from
  17 November 2025 (their 36-month repeat date reaches 17 November 2028, the 15 December
  2028 round less 28 days), about the last two years and 28 days, so a government camp
  dose is not repeated within the 3-year cycle; a dose given under 6 months only while
  the animal is under 7 months, so its first round from that age gives the second dose.
- A dated repeat: a breeding buck whose ET course ended on 1 August 2025 with the vet's
  next-due date of 1 August 2026 is asked by the round declared on 1 May 2026, because
  1 August 2026 falls short of 3 April 2027 (the 1 May 2027 round less 28 days); the
  dose comes three months early instead of nine months late, since nothing else would
  ask him before the 1 May 2027 round. A dose of 20 April 2026 with the vet's 20 August
  2026 covers the 1 May 2026 round: it is from the 28 days before the round and its own
  repeat date reaches the next one. A camp slip's printed date is not a vet's date: a
  PPR-EP dose recorded with the slip's yearly date is given again on 15 December, so the
  field guide asks for the next-due date to be left empty.
- CCPP: no round asks for it. The January CCPP round was removed by cadence-jan27 (see
  the note under the checked gates table).
- Deworming: the herd rounds are worm checks (health-08-worm-checks): 1 February for the
  pre-kidding pens, and 1 June, 1 August and 1 October for every pen, with a kid-pen count
  before the kids' 4-month vaccines when the kid pens have not been counted for 75 days.
  Since health-07 the Deworming template has no repeat interval, and since hfu-08 its
  credit rule is `none`, so no earlier drench is credited: each check lists every goat 2
  months or older in its pens. A drench given while a check is open counts for it wherever it is recorded
  (through another open check that lists the goat, or on the goat alone), so a goat two open
  checks list is not drenched twice.

Before hfu-08 this was routine here: a purchase batch that completed its quarantine ET or
FMD course (the protocol dose plus its booster) inside the window before the May or March
round was credited there and asked a full cycle later. Under the reach rule it gets one
extra dose at that round, which puts it on the herd's cycle.

**Options.**

- Keep the half-interval window for every programme. No round repeats a completed course
  or a yearly or 6-monthly repeat within half an interval of it (a lone first dose is still
  boosted on its date (see Q6 for the 7-day lead), and a vet-set date still applies), but
  gaps reach 1.5 times the interval: up to 9 months for FMD and 18 months for the yearly
  programmes.
- Decide per programme. The conservative version keeps the half-interval window for PPR,
  Goat Pox and deworming. For the inactivated FMD, ET, HS and CCPP vaccines it credits a
  dose only when the dose plus `repeat_months` (or its vet-set next-due date) reaches the
  next round of that programme, less a tolerance the vet sets; otherwise the round asks
  now. No gap then runs past the repeat date plus the tolerance, at the cost of some doses
  earlier than the repeat interval.
- Another window per programme, as the vet sets it.

**Deadline.** 1 January 2027 (CCPP and deworming rounds), 1 March 2027 (FMD), 1 May 2027
(ET + HS), and the farm's next annual PPR round: 12 months after its last one or, on a
farm with no PPR round yet, the day the release is deployed (see the note above the
summary table).

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: Reach rule for programmes with a whole-herd series (FMD 1
Mar/1 Sep, ET 1 May, PPR + goat pox 15 Dec; HS/CCPP/Anthrax 1 May if enabled): a round on
day S credits the latest dose only if its due date (vet/protocol next-due, else dose +
repeat) reaches the next whole-herd round minus 28 days; lone first doses only until their
booster date; PPR/pox doses given under 6 months only while the animal is under 7 months;
dated repeats while over 28 days ahead; outbreak/programme-start rounds use fixed windows;
deferred animals are owed, never credited; worm checks get no credit. Until the
anniversary PPR round is deleted it credits against the coming 15 Dec. Sources: DAHD NADCP
guidelines
<https://www.dairyknowledge.in/sites/default/files/pdfs/Operational_Guidelines_NADCP.pdf>.
Building clusters: health-07, hfu-08, health-08-worm-checks, herd-vaccines-01-cadence;
recorded here by signoff-answers; built by hfu-08 (the series table, the reach rule with
its tolerance of 28 days in every credit path, lone first doses until their booster date,
dated repeats while over 28 days ahead and, while no duty asks on their date, only while
that date also reaches the programme's next series round less 28 days or the dose is from
the 28 days before the round, a round's own dose (dated on the day it judges) whatever its
date, the juvenile rule (a juvenile dose's own date while it is after the round), no credit
for worm checks, and the anniversary PPR round credited against the coming 15 December; the outbreak windows and the
deferrals come with their own clusters); `PRECREDIT_REPEAT_FRACTION` and the `fraction`
rule deleted, and a worm check's own drench (one given while it is open, wherever it is
recorded) counting for it, built by health-08-worm-checks; built by herd-vaccines-01-cadence
(the cadence's calendar read from the series table, the anniversary PPR round deleted, and a
farm's first PPR and Goat Pox rounds credited by the reach rule and never a next round).
Confidence: medium (rule); high (build order). Full record: [Clinical decisions,
Q1](clinical-decisions-2026-12.md#q1).

### Q2. Boosters for animals whose only recorded dose is their first in the app

**Current behaviour.** A young-stock booster round (FMD or ET; Goat Pox has no booster
since health-07) lists every round-eligible animal, of any age and from any source, whose
course of the programme is unboosted and whose booster date falls in the month's window:
the 1st less `COHORT_CATCH_UP_DAYS` (240 since hfu-08; 120 before) to the 1st plus
`COHORT_LEAD_DAYS` (7) (`_booster_due` in `backend/app/services/young_stock.py`). Since
hfu-08 a course is unboosted when its valid doses, doses less than 14 days apart merged
into the earliest, are one dose (`course_unboosted`; before, any second valid dose ended
the booster, however soon after the first), and its booster date counts from that first
dose: the dose plus 28 days, or the vet-set next-due date on its doses. A booster on a
vet's date is never asked before day 14 after the first dose, a computed one never before
day 21. Since herd-round-deferrals-and-spacing the round also lists a doe in her vaccine
quiet period, from `NEAR_TERM_VACCINE_QUIET_DAYS` (14) before her expected kidding date to
`POSTPARTUM_VACCINE_DELAY_DAYS` (14) after kidding: the one deferral rule (`deferral_for` in
`backend/app/services/vaccine_deferrals.py`) leaves her out with a QUIET_PERIOD row on the
day her quiet period reaches the round, and her booster is owed: the owed-dose round of the
first 1st or 15th from 14 days after kidding asks it, unless another open round or one of
her own duties already does (`_ensure_owed_dose_sessions` in
`backend/app/services/cadence.py`). Before, the round left her out over its first week and
a later month's round asked her. Since dated-repeats-and-young-stock-guards a doe whose
service is still open with no kidding or loss recorded is quiet through her expected
kidding date plus `KIDDING_LATEST_AFTER_EKD_DAYS` (5, her latest planned kidding) plus 13,
EKD + 18, and owed from EKD + 19 (it was service + 213); the Kidding page's overdue list
asks for her kidding or loss from her expected date, and her live vaccines keep the
possible-pregnancy rule to service + 213 (owner research item R27). A dose is valid when it
is given no earlier than
`VALID_DOSE_EARLY_DAYS` (14) before the first-dose age (`_valid_dose` in
`backend/app/services/young_stock.py`; 7 for a live vaccine since health-07). There is no
upper age, and for an animal with no birth date any dose counts. So an adult whose first
dose recorded in the app comes from a herd round or a camp is treated as unprimed and gets
a booster round, as the register decided (unknown history is a two-dose course):

- December 2026's booster rounds (issued on 1 December, or on the deployment day if the
  release lands later in December) list every animal whose only recorded FMD or ET dose
  was given between 8 March and 10 November 2026 (later ones are listed in January's
  round). A release deployed in late November issues November's booster rounds that day,
  for lone doses given 6 February to 11 October 2026.
- After the 1 March 2027 FMD round, every animal for which that was its first recorded FMD
  dose is listed in the April 2027 FMD booster round (doses given 1 to 11 March) or in
  May's (doses given 12 March to 10 April).

**Options.**

- Accept it: for unknown history the booster is the safe default. An extra inactivated FMD
  or ET dose costs vaccine and handling but does no harm. For live Goat Pox see Q3.
- Restrict the booster cohort, for example to lone doses given within a set number of
  months of the first-dose age (kids), or to quarantine-protocol doses (hfu-08).
- Rely on go-live backdating: before go-live, record each animal's previous dose of each
  programme with its real date. The first dose recorded in the app then follows an earlier
  one and completes the course. A single backdated dose dated more than 268 days (240 plus
  28; 148 before hfu-08) before a round's 1st is never listed by a booster round; a more
  recent one is a lone dose and is listed.

**Deadline.** The day the release is deployed: its first sweep issues that month's booster
rounds. Then 1 April 2027, after the March FMD round.

**Who decides.** The farm vet, with the owner (vaccine cost and handling).

**Answer.** Decided 2026-12-18: FMD and ET (HS if enabled) are boosted at every age and
from any source when the course is unboosted (one dose after merging doses under 14 days
apart): target 28 days, asked from day 21 (computed) or 14 (dated); unknown history =
two-dose course; no PPR or goat pox booster. Record documented doses (cards, camp slips,
Bharat Pashudhan) with real dates; undocumented claims are vaccinated, not excluded.
Booster rounds skip does EKD-14 to kidding + 14. hfu-08 also rewrites step 1 of the
[go-live checklist](field-workflows.md#going-live-with-health-records) to match. Sources:
IIL Raksha Trivalent
<https://cphi-online.com/46/resourcefile/09/72/85/IIL%20Animal%20Health%20Brochure.pdf>.
Building clusters: health-07, hfu-08, herd-round-deferrals-and-spacing,
dated-repeats-and-young-stock-guards; built by hfu-08 (the cohort of unboosted courses,
doses under 14 days apart merged, a computed booster asked from day 21 and a dated one
from day 14, course rounds that look back 240 days, the booster rounds' quiet period
around kidding, and step 1 of the checklist for going live); built by
herd-round-deferrals-and-spacing (a booster round's doe in her quiet period left out with a
deferral row, her booster owed at the first 1st or 15th from kidding + 14); the booster
round's dated repeats of a boosted course, asked from day 15, built by
dated-repeats-and-young-stock-guards. Confidence: high. A booster asked late (a computed
one due after the 8th waits for the next month's round, up to 23 days; in a worm-check
month the round comes on the 10th) costs no protection: longer intervals between doses
typically do not reduce the final antibody concentrations (CDC, General Best Practice
Guidelines for Immunization, timing and spacing), and one FMD dose held antibody to about
day 60 in sheep and goats (Kumar and others, 2020); this closes research item R24. Full
record: [Clinical decisions, Q2](clinical-decisions-2026-12.md#q2).

### Q3. Does live Goat Pox need a booster?

**Current behaviour.** Since health-07 the Goat Pox template has no `booster_weeks`
(`VACCINE_TEMPLATES` in `backend/app/seed.py`; migration `a7c9e1b3d5f8` cleared the 3.5
weeks it had), so `course_steps` in `backend/app/services/young_stock.py` adds no Goat Pox
booster round: one valid dose is the course, first given at 4 months with PPR. A
whole-herd round credits a lone Goat Pox dose for the whole credit window, and the
schedule page (`vaccination_schedule_for_animal` in `backend/app/services/health.py`)
shows no booster and the next dose 36 months on. A dose counts from 3 months 23 days (the
live vaccines' 7-day tolerance, `VALID_DOSE_EARLY_DAYS_LIVE`). Before health-07 a monthly
Goat Pox booster round listed farm-born kids after their 3-month dose, released purchases
after their quarantine dose (then on day 30, about day 55), and the adults of Q2, 25 days
after each lone dose. Since quarantine-v2 (round A) a bought goat's one Goat Pox dose comes
on day 11 of her batch's protocol, with PPR (`QUARANTINE_STEPS` in
`backend/app/models/helpers.py`), or on a catch-up on a later handling day; a doe that is
or may be in kid waits (CAL-GOAT-POX), and no step boosts it.

**Options.**

- Keep two doses 25 days apart.
- Clear the Goat Pox template's `booster_weeks` (a data migration, hfu-08). No Goat Pox
  booster rounds appear, and the schedule page and the rounds both count one dose as
  complete.

Related, but not asked here: the research reviewed for this app gives adult Goat Pox every
2 to 3 years, or at the free camp; since health-07 the template repeats it every 36
months (12 before).

**Deadline.** The day the release is deployed: before health-07 its first sweep issued
that month's Goat Pox booster round, and one came every later month in which a lone Goat
Pox dose was due its booster.

**Who decides.** The farm vet (vaccine label, or the district veterinary officer).

**Answer.** Decided 2026-12-18: No goat pox booster: only the live Uttarkashi-strain
vaccine is bought and one valid dose (from 3 months 23 days) is the primary course; first
dose at 4 months with PPR; the migration closes open Goat Pox booster rounds; never buy an
inactivated product. Interval and pregnancy: CAL-GOAT-POX. Sources: IVRI Bengaluru 2025
<https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf>. Building clusters:
health-07; recorded here by signoff-answers; built by health-07 (no booster, first dose at
4 months, a live dose counted from 3 months 23 days; the farm had no goats, so no open Goat
Pox booster round needed closing). Confidence: high. Full record: [Clinical decisions,
Q3](clinical-decisions-2026-12.md#q3).

### Q4. Does 'ET + TT pre-kidding' count as an ET dose?

**Current behaviour.** Confirming a pregnancy puts two pre-kidding duties on the board for
the doe (`record_ultrasound_result` in `backend/app/services/breeding.py`): "Pre-kidding
ET+TT vaccine" 40 days before the expected kidding date and "Pre-kidding ET+TT vaccine
booster" 25 days before it, the seeded "two doses 15 days apart". The second falls about
3.5 weeks before kidding, later than the template note's "4–6 weeks before kidding". Both
doses are recorded against their own template, "ET + TT pre-kidding"
(`template_names_for_task` in `backend/app/services/health.py`), which has no first-dose
age, booster or repeat. Since hfu-08 a pre-kidding dose counts as an ET and a Tetanus (TT)
dose everywhere (`record_programme_names` and `dose_template_names` in
`backend/app/services/health.py`): on the doe's schedule page, in the herd rounds' credit
(`precredit_recent_coverage` in `backend/app/services/health_rounds.py`) and in the kid
course and its booster rounds (`_valid_dose` in `backend/app/services/young_stock.py`), as
the quarantine ET + TT doses (dose 1 on day 4 and the booster on day 25), recorded as ET,
always did. Before hfu-08 the herd
rounds and the kid course counted only the Enterotoxaemia (ET) template.

Example: a doe expected to kid on 20 May 2027 gets her two pre-kidding doses on 10 and
25 April. The 1 May 2027 ET round credits her ET from the 25 April dose (it completes a
course, 15 days after the first, and reaches the next May round), so it asks her nothing,
and no ET booster round lists her afterwards: two ET-containing doses. A doe whose second
pre-kidding dose falls just after 1 May (doses on 17 April and 2 May, due on 27 May) is
credited by the round from the first, whose booster date is still ahead, so she too gets
her two pre-kidding doses only. Before hfu-08 the round still asked her for ET, and if
that May dose was her only recorded ET dose the 1 June ET booster round asked for its
booster: four ET-containing doses in about seven weeks, three in the last six weeks of
pregnancy and one about two weeks after kidding; the doe whose second dose fell just after
1 May also got four, over about six weeks. Since health-fu-03 a dose
giving ET within 14 days of another ET-giving dose, before or after it, is saved only with
"The vet ordered another ET dose" or "Already given, not on the vet's order" ticked (the
second gives the vet a check duty) (`ET_REPEAT_WINDOW_DAYS` in
`backend/app/services/health.py`), and a round's review names such a doe before anyone
doses (since hfu-08 a round credits a linked ET or pre-kidding dose from the 28 days
before it, so this is a dose recorded after the round was declared, or one recorded
without its vaccine's template). Leaving her out of the round instead leaves her out of
every vaccine in it
(`HealthRoundExclusion` in `backend/app/models/health.py` has no component), so where the
vet says no second ET the round's HS is recorded for her pen first and she is left out
before its ET is recorded.

The monthly ET booster round (`_booster_due` in `backend/app/services/young_stock.py`)
counts the pre-kidding doses too since hfu-08. `round_eligibility_clause` in
`backend/app/services/health_rounds.py` has no pregnancy rule: since
herd-round-deferrals-and-spacing a booster round lists a doe in her vaccine quiet period
(from 14 days before her expected kidding date to 14 days after kidding), and the one
deferral rule leaves her out with a QUIET_PERIOD row from the day her quiet period starts,
her booster owed at the first 1st or 15th from kidding + 14. So a doe due to kid on
20 December 2026 whose only ET dose is a camp dose on 1 November gets her pre-kidding doses
on 10 and 25 November, which complete her course (the 25 November dose comes 24 days after
the camp dose), and the 1 December 2026 ET booster round does not list her; her quiet
period starts on 7 December, and had the round listed her, a deferral row would leave her
out from that day. Before hfu-08 that round listed her: four ET-containing doses in 30
days, the last 19 days before kidding.

An ET-only dose given in place of her pre-kidding ET + TT cannot be recorded through her
pre-kidding duty, which closes only with both vaccines (health-06). The [field
guide](field-workflows.md#kids-vaccinations-and-parasite-checks) has the manager ask the
vet first, then record it on its own with Enterotoxaemia (ET) chosen. It is then an ET
dose like the camp dose above: if it is her only recorded ET dose, her ET row asks for a
booster 28 days later, close to kidding, and the monthly ET booster round lists her for it;
inside her quiet period the one deferral rule leaves her out and her booster is owed at the
first 1st or 15th from 14 days after kidding (unless one of her own duties asks for it),
while her pre-kidding duty stays on the board.

Since kidding-litter-and-colostrum a kidding stores the dam's ET status, BOOSTED or
NOT_BOOSTED (`dam_boosted` in `backend/app/services/vaccine_course.py`): BOOSTED when a dose
in her pre-kidding window, from 44 to 14 days before her expected kidding date
(`PRE_KIDDING_WINDOW_START_LEAD_DAYS`, `PRE_KIDDING_WINDOW_END_LEAD_DAYS`) or 14 to 56 days
before the actual kidding, came at least 14 days after an earlier ET dose given no more than
365 days before EKD-44 (`PRIMED_LAST_DOSE_MAX_AGE_DAYS`): a primed doe's booster or the dose
that completed her course. A lone dose, or one after a lapsed record, primes her again and
leaves her NOT_BOOSTED. Her tetanus status follows the same rule over her tetanus doses. A
dam whose ET course is not complete at kidding (`course_complete_at_kidding`: not primed on
EKD-44 and no course of two doses 14 days apart completed since) owes one ET + TT dose ("ET
+ TT after kidding") at the first 1st or 15th of a month on or after kidding + 14
(`next_vaccination_session`); a dam still in her purchase quarantine gets it instead from
her batch's ET + TT step (dose 1 on day 4, the day-25 booster or a catch-up) when one will
still dose her: it lists her and the one deferral rule leaves her on it, on its dose day
(`steps_listing` in `backend/app/services/quarantine_steps.py`). A primed doe that missed her
window dose owes nothing: her next ET + TT comes with the herd's rounds.

**Options.**

- Count pre-kidding ET + TT as an ET dose in both rules (hfu-08). The research reviewed
  for this app treats it as a booster for does already vaccinated, given about 28 days
  before kidding.
- Keep it separate.

Related, but not asked here: whether every pregnancy keeps both pre-kidding doses. The
research reviewed for this app gives a doe already vaccinated one booster about 28 days
before kidding. The backlog's history-aware pre-kidding booster would keep two doses
only for an unvaccinated doe or one of unknown history; it is not in this run.

**Deadline.** The day the release is deployed (its first sweep): the monthly ET booster
round lists a doe whose only ET dose is recent (a camp dose, or her quarantine day-20
ET + TT, recorded as ET) even after her pre-kidding doses; 1 May 2027 (ET + HS), then
1 June 2027 (the ET booster round after it).

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: One planner per pregnancy: ET+TT at the first 1st/15th
session on or after the later of EKD-44 and last ET + 21 days (lands EKD-44..-28); one
dose for a primed doe (two doses 14+ days apart, latest within 365 days of EKD-44), which
is also her yearly ET and TT; unprimed does get dose 1 on finding (BREEDING entry test at
entry + 106) and owe dose 2 at kidding + 14 if not by EKD-14. The pre-kidding dose counts
as ET and TT everywhere; the May round skips does whose window opens within 60 days; no
vaccine EKD-14 to kidding + 14. Day-100 move onto Flush 70:30 until 14 days after the dose
(min 7 days, cap day 130). Dam BOOSTED if a boosting dose fell in EKD-44..-14 or 14-56
days before kidding. Sources: Zoetis Glanvac 6 for Goats
<https://www.zoetis.com.au/product-class/glanvac-6-for-goats.aspx>; NSA/MSD Heptavac guide
<https://nationalsheep.org.uk/assets/documents/heptavac-p-out-of-stock-guide.pdf>.
Building clusters: hfu-08, pregnancy-et-planner, ration-steps-and-et-gates,
kidding-litter-and-colostrum; recorded here by signoff-answers; built by hfu-08 (the
dose before kidding counted as ET and TT everywhere, and the booster rounds leaving out a
doe from EKD-14 to kidding + 14; the planner and the rest come with the other clusters);
the dam's BOOSTED status stored at kidding, and an unprimed doe's dose owed at the first
1st/15th session from kidding + 14, built by kidding-litter-and-colostrum.
Confidence: medium. Full record: [Clinical decisions, Q4](clinical-decisions-2026-12.md#q4).

### Q5. HS and CCPP for kids

**Current behaviour.** The kid course is the CORE programmes with a first-dose age:
FMD, PPR, Goat Pox and ET (`YOUNG_STOCK_COURSE_PROGRAMMES` and `load_course` in
`backend/app/services/young_stock.py`). Since health-07 HS and CCPP are CONDITIONAL (their
template's `programme_tier`): neither joins the kids' course, and an animal's schedule
page shows them "not needed" (NOT_APPLICABLE) unless a dose is recorded, never OVERDUE.
Every whole-herd round is age-gated by the first-dose age of each of its programmes
(`round_cohort_for_task` in `backend/app/services/health_rounds.py`):

- No round asks for HS: since herd-vaccines-01-cadence the 1 May round asks ET only (its
  key, `et_hs_premonsoon_round`, kept), gated at ET's 2 months, and leaves young kids to the
  kids' rounds. HS has no round until herd-vaccines-02-conditional adds the farm's switch; an
  HS round the farm declares itself is gated at HS's 4 months (health-07).
- HS's booster (4 weeks since health-07) never reaches the duty board: no round asks for
  it on its date, and the schedule page shows it only as the next date of a recorded dose.
- No round asks for CCPP: the January CCPP round, which had no age gate and listed every
  animal, newborns included, was removed by cadence-jan27. A CCPP round the farm declares
  itself is gated at CCPP's placeholder age of 3 months since health-07.
- Before health-07 HS's seeded first-dose age was 6 months (the comment on the seeded HS
  template gave maternal antibodies as the reason) while the round listed kids from ET's
  4 months, and its 3.5-week booster showed OVERDUE on the schedule page after a first
  dose.

**Options.**

- health-07 adds HS (with its first-dose age and booster) and CCPP with a minimum age to
  the course, through programme tiers.
- A minimum age on the HS and CCPP herd rounds only: younger kids wait for the next
  year's round.
- Keep it, and give HS and CCPP only on district advice, as the research reviewed for this
  app suggests.

**Deadline.** 1 January 2027 (the CCPP round lists newborns), 1 May 2027 (ET + HS).

**Who decides.** The farm vet, with the district veterinary officer's advice on whether HS
and CCPP occur locally.

**Answer.** Decided 2026-12-18: HS and CCPP become CONDITIONAL, off by default: January
CCPP round removed, May round ET-only, every round gated at its course age. HS turns on
with cattle/buffalo/sheep-flock contact, the AHD's HS village list, a lab-confirmed type
B/E P. multocida case in Nizamabad or a neighbouring district, or a farm post-mortem; then
4 months + 4-week booster and a May round. CCPP only with a PCR-confirmed species and a
matching licensed vaccine. DAHD's yearly-HS advice recorded as contrary evidence. Sources:
DAHD SVTG 3.15
<https://cdnbbsr.s3waas.gov.in/s369dafe8b58066478aea48f3d0f384820/uploads/2025/10/20251023603218404.pdf>;
WOAH HS card <https://www.woah.org/app/uploads/2021/09/haemorrhagic-septicemia.pdf>.
Building clusters: cadence-jan27, health-07, herd-vaccines-01-cadence,
herd-vaccines-02-conditional; the January CCPP round's removal built by cadence-jan27; HS
and CCPP as CONDITIONAL programmes (no kids' course, never OVERDUE), HS at 4 months with its
booster 4 weeks later and every round gated at each programme's age built by health-07;
the May round ET only, gated at 2 months, built by herd-vaccines-01-cadence.
Confidence: low (HS default-off); high (CCPP removal, age gates). Full record: [Clinical
decisions, Q5](clinical-decisions-2026-12.md#q5).

### Q6. Course ages and windows

**Current behaviour.**

- First-dose ages (the template field `first_dose_age_months`, `VACCINE_TEMPLATES` in
  `backend/app/seed.py`, since health-07): ET at 2 months; FMD, PPR and Goat Pox at 4
  months in one round, two of them live vaccines. Boosters for FMD and ET 28 days after
  the first dose; PPR and Goat Pox have none.
- `COHORT_LEAD_DAYS` in `backend/app/services/young_stock.py` (7): a month's round takes
  animals due up to the 8th, also when it is declared later in the month (on the
  deployment day). Its window runs from the 1st less 240 days (hfu-08; 120 before) to the
  1st plus 7 days (`cohort_window` in `backend/app/services/young_stock.py`), and the
  first-dose rounds and the booster rounds (`_booster_due` in
  `backend/app/services/young_stock.py`) share it. So:
  - A booster comes as early as 21 days after the first dose: the 28-day booster
    interval less the 7-day lead. A first FMD dose on 10 November 2026 has its booster
    date on 8 December, the last day of December's window, so the 1 December booster
    round asks for it on 1 December, 21 days after the first dose, while the animal's
    schedule page (`vaccination_schedule_for_animal` in `backend/app/services/health.py`)
    shows the booster due on 8 December. The app then counts that dose as the booster
    and the course as complete. ET boosters work the same way.
  - A vet-set next-due date gets the same lead, but since hfu-08 a booster on a vet's
    date is never asked before `BOOSTER_COUNT_MIN_DAYS` (14) after the first dose: a dose
    on 17 November with the vet's date of 8 December is listed on 1 December, 7 days
    before the vet's date and 14 days after the dose, and one on 24 November with the
    same date waits for January's round. A dose given less than 14 days after the first
    is no booster (doses less than 14 days apart are one dose), on the schedule page
    since health-07 and in the booster rounds since hfu-08: the booster stays due.
  - A first dose comes up to 7 days before the first-dose age. A kid reaching 4 months
    on 8 December (born 8 August 2026) is in the 1 December first-dose round, so it
    gets FMD, PPR and Goat Pox 7 days before its first-dose age, and those doses count as
    its first doses (`VALID_DOSE_EARLY_DAYS`, below). The 2-month ET round works the same
    way.
  - A first dose or booster due after the 8th waits for next month's round, up to about
    3 weeks late: one due on 9 December is first asked on 1 January 2027, 23 days late.
  - An animal registered, or a lone dose recorded, after the month's round was declared
    waits for next month's round, up to about a month late, unless someone adds it to the
    open round by hand: a round keeps the list it was declared with, and no kids' or
    booster round asks for a dose whose due date next month's window no longer reaches
    (see the domain model's [Young-stock course](domain.md#young-stock-course)). A kid
    reaching 4 months on 2 December and entered on 5 December, after the 1 December
    round, is first asked on 1 January 2027, 30 days late.
- `COHORT_CATCH_UP_DAYS` in `backend/app/services/young_stock.py` (240): since hfu-08
  (120 before) an animal up to 240 days past its due date is still taken by the kids'
  rounds; an older one waits for the next whole-herd round. ET is chased to about 10
  months of age, past the 8-9-month sale, and the 4-month vaccines to about 12 months.
- `VALID_DOSE_EARLY_DAYS` in `backend/app/services/vaccine_course.py` (14): a dose counts
  for the course only if it is given no earlier than 14 days before the first-dose age,
  so a 2-month FMD dose is not a first dose; since health-07 a live vaccine (PPR, Goat
  Pox) counts only from 7 days before it (`VALID_DOSE_EARLY_DAYS_LIVE`), in the kids'
  rounds and on the schedule page alike. Since hfu-08 the kids' rounds also count an
  early course as the schedule page does: an FMD or ET dose below the window with a dated
  booster 14 to 42 days later (for ET only for a kid whose dam did not protect it, or is
  not recorded), and its later doses. They count it exactly when the kid's schedule page
  does (`with_early_courses` in `backend/app/services/young_stock.py` loads the
  schedule's own counting, `counted_schedule_doses` in `backend/app/services/health.py`):
  the dam's protection is read from every record the schedule reads as ET (an "ET + TT"
  vial under Tetanus, an "ET + HS" under HS, a pre-kidding dose; not an unlinked record
  whose text names no programme), and a kid's own "ET + TT" vial under Tetanus is its ET
  dose.
- The vet's next-due date on a dose (hfu-16): a vaccine or deworming next-due date fewer
  days after the dose than the programme's booster interval less `COHORT_LEAD_DAYS` (21
  days for FMD, ET and HS as seeded) is saved only with the health form's "The
  vet set this date" ticked (`next_due_short_acknowledged`; otherwise 409), so a slip such
  as 30 November typed for 30 December does not list a kid for its booster days after its
  first dose (`next_due_short_gap_days` in `backend/app/services/young_stock.py`). A
  programme with no booster interval (PPR, Goat Pox, CCPP, deworming and the pre-kidding
  ET + TT, as seeded) takes `NEXT_DUE_SHORT_GAP_FLOOR_DAYS` (14), which is also the least
  the threshold ever is; `NEXT_DUE_SHORT_GAP_FLOOR_DAYS` in
  `frontend/src/app/(app)/health/page.tsx` is its twin, which the health form uses when
  the programme list carries no threshold. The threshold is the earliest a booster round
  asks for a computed booster, so it follows the booster lead the vet chooses below.
- Since kidding-litter-and-colostrum each live-born kid's colostral ET protection is stored
  at kidding (`colostral_et_protected` on its kid entry): protected when its dam was
  BOOSTED (Q4), it had colostrum within 2 hours (recorded yes, never "not recorded") and she
  did not reject it. A kid without it gets ET at 7 days old from a duty of its own
  (`KID_ET_UNPROTECTED_DAM_DAY` in `backend/app/services/kidding.py`), and its first ET
  dose below ET's valid window, or a copy of it less than 14 days later, is dated a booster
  28 days later (`KID_EARLY_ET_BOOSTER_DAYS`, with the authority "Farm protocol: dam not
  protected") on any path: through its duty, from its own page, in a pen record, after a
  skip or a void, or as an "ET + TT" vial filed under Tetanus (`kid_early_et_first_doses`
  in `backend/app/services/kidding.py`; `starts_early_course` in
  `backend/app/services/vaccine_course.py`). Only a single-animal record's own next-due
  date, or a record's next-due date 14 to 42 days after the dose, is kept instead; the
  same first dose entered twice or re-entered with a corrected date is dated like the
  first, so a void of either copy keeps the course. The two doses are its early course:
  the kid's schedule page and the kids' rounds read its stored flag (`et_dam_protection`
  in `backend/app/services/health.py`), so the 2-month ET round leaves it out and the
  monthly booster round asks for the booster on its date, or, while the kid is still in
  its dam's purchase quarantine on that date, a second duty of its own does (never once
  its booster is on record). A dose of ET recorded any other way closes the kid's duty.
  Built by kidding-litter-and-colostrum (verification round 1 repair: every path).

Since the repair 1 of dated-repeats-and-young-stock-guards the second-dose step lists a kid
only 28 days or more after its latest live dose, PPR or goat pox, either one
(`_second_dose_gap_clear` in `backend/app/services/young_stock.py`), so both are given in
one handling, and a component's own dose under 28 days old is credited, never asked again;
PPR and goat pox given on different days less than 4 weeks apart are warned, never refused
(`live_doses_near`; owner research item R38). The season is judged by the dose on its dose
day (`juvenile_second_dose` in `backend/app/services/vaccine_deferrals.py`: a PPR, goat pox
or unnamed dose to a goat whose every valid dose of it was given under 6 months) on the
herd, kids', booster, owed and record lists, never on a round a person declares (the
outbreak tool until herd-vaccines-02); and a male ready for market whose dose the season
holds is asked it at the October owed session (R44). The IIL Raksha PPR label asks for
vaccination 'at least one month prior to monsoons', so a second dose given from 25 to 31
May is within a month of Nizamabad's June rains: the register blocks June to September
only (owner item R42).

**Options.**

For the booster lead (the 21-day gap above), one of:

- (i) Keep the 7-day lead: boosters from 21 days after the first dose, first doses from
  7 days before their age, and doses due after the 8th up to about 3 weeks late.
- (ii) Boosters use lead 0: a booster round lists a lone dose only when its booster date
  (or the vet's date) is on or before the round's 1st. No booster is then asked before
  its date, so, for a dose without a vet's date, the gap is at least 28 days (a vet's
  date gives the vet's own gap), but a booster can be up to about 30 days late: a
  booster date of 2 December is asked on 1 January 2027, and the 10 November dose is
  boosted from 1 January, 52 days after it. First doses keep their 7-day lead.
- (iii) A second, mid-month booster round, so no booster waits more than about two
  weeks. With the 7-day lead a booster can still come 18 days after the first dose; with
  lead 0 none comes before its date. The crew gets a second booster duty each month.
- (iv) A minimum booster gap in days that the vet sets: a booster round lists a lone
  dose only when the round's day is at least that many days after it, whatever its
  booster date or the vet's date; a dose not yet that old waits for next month's round.
  On a round declared on the 1st, a gap of 28 days works like (ii) for a dose without a
  vet's date.

For the ages and the other windows:

- Keep them.
- Change the ages through a vet-approved template data migration (health-07). The research
  reviewed for this app recommends ET (+TT) at 6 and 10 weeks, PPR and Goat Pox together
  at 4 to 5 months, and FMD from 4 months with a booster 28 days later.
- Change the first-dose lead, the 240-day catch-up or the 14-day valid-dose tolerance.

**Deadline.** The day the release is deployed: its first sweep issues that month's kids'
first-dose and booster rounds, with the 7-day lead. The deadline is thus the first monthly
booster round after this page reaches the vet: the deployment day's, or the next month's
if the release is already running by then.

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: ET at 2 months (protected dams) + booster 28 days; day-7
ET for kids of unprotected dams. FMD, PPR, goat pox together at 4 months, FMD booster 28
days later; second PPR + pox at 7 months for a first dose under 6 months, never
June-September. ET steps on the 1st; FMD/PPR/pox steps from the 10th in Feb, Jun, Aug,
Oct; A kids keep their July-August PPR/pox dose (explicit override of the label's monsoon
line). Lead 7, catch-up 240, tolerance 14 (inactivated) / 7 (live); FMD a month after an
ET step; market-ready males skip FMD steps and the second dose. Sources: IIL Raksha PPR
<https://cphi-online.com/46/resourcefile/09/72/85/IIL%20Animal%20Health%20Brochure.pdf>.
Building clusters: health-07, hfu-08, dated-repeats-and-young-stock-guards,
health-08-worm-checks, kidding-litter-and-colostrum; the template ages and boosters (ET 2
months, FMD, PPR and Goat Pox 4 months, FMD and ET boosters 28 days, none for PPR and Goat
Pox) and the tolerance (14 days, 7 for a live vaccine) built by health-07; course rounds
that look back 240 days, a computed booster from day 21 and a dated one from day 14, and
the early ET course of a kid of an unprotected dam in the kids' rounds built by hfu-08; the
ET at 7 days old of a kid without colostral protection, from a duty of its own with its
booster dated 28 days later (a second duty while the kid is still in quarantine on that
date), built by kidding-litter-and-colostrum; the second PPR and Goat Pox dose at 7 months
for a first dose under 6 months (never June to September, a male ready for market left out
unless held for Bakrid), the FMD, PPR and Goat Pox steps from the 10th of February, June,
August and October (ET steps on the 1st), and a kid's FMD a month after an ET step built
by dated-repeats-and-young-stock-guards; its repair 1 lists a kid for the second dose only
28 days or more after its latest live dose of either vaccine, and judges the season by the
dose on its dose day (owner items R38, R39, R42 and R44 under the known gap).
Confidence: medium. Full record:
[Clinical decisions, Q6](clinical-decisions-2026-12.md#q6).

### Q7. CCPP and HS for released purchase batches

**Current behaviour.** Built by quarantine-v2 (round A). A purchase batch's animals still
in QUARANTINE are left out of every herd round (`round_eligibility_clause` in
`backend/app/services/health_rounds.py`). Their 45-day protocol (`QUARANTINE_STEPS` in
`backend/app/models/helpers.py`) gives the drench and ET + TT dose 1 (day 4), PPR, Goat Pox
and FMD dose 1 (day 11), the ET + TT booster (day 25) and the FMD booster (day 39), and HS
on days 18 and 39 only to a batch bought with the farm's HS switch on (`hs_in_protocol`),
but no CCPP. Release on day 45 (`complete_task` in `backend/app/services/tasks.py`, which
calls `add_released_animals_to_open_rounds` in `backend/app/services/health_rounds.py`)
adds the animals to every open whole-herd round its rule admits them to. No vaccine is
given on the release day: the one deferral rule leaves a goat out of every list that day
(RELEASED_TODAY, judged when a list is read and never stored), so the rounds she joins ask
her from the next day. For a whole-herd round that ran while they were on the farm and
closed DONE before the release, it puts one catch-up round on the board on release day for
what the batch's protocol did not give (CCPP, and HS for a batch bought without it:
`quarantine_protocol_programmes` in `backend/app/services/health_rounds.py`), listing only
the batch's animals past that round's age gate (hfu-02, the first option below); it too
asks them from the next day. Ran while they were on the farm means declared (farm-local snapshot date) on or
after their arrival, or declared earlier and still open on the arrival day, closing on or
after it (hfu-13). Closed means the day the round's last dose was recorded in the app (or
the last animal it still asked was excluded), so a round dosed before the arrival but
recorded after it counts as open on the arrival day: an early ask, never a missed one. A
round declared and closed before they arrived gives them nothing: they wait for its next
cycle, like any later purchase. If an open whole-herd round (for example last year's,
still open) also lists the batch, both duties ask, and a dose recorded in either counts for
both. The cadence issues no CCPP or HS round (cadence-jan27 removed the January CCPP
round, and since herd-vaccines-01-cadence the 1 May round asks ET only, which the protocol
gives), so no cadence round leaves a released batch a catch-up: only a round the farm
declares itself for HS or CCPP does. Example: the farm declares an HS round on 1 May; a
batch bought on 20 April sits it out (bought with the farm's HS switch off, its protocol
gives no HS); if that round is still open on 3 June (day 45) the release lists the batch in
it, and if it closed on 10 May the release puts an
HS catch-up round on the board on 3 June, which asks the batch from 4 June, 7 days after
the day-39 FMD booster (28 May). Worked example for a batch bought while the round is
open: the farm's HS round is declared on 1 May 2027, a batch is bought on 5 May, the
herd's last dose closes the round on 10 May, and the batch is released on 19 June: the
release puts an HS catch-up round on the board on 19 June, and it doses the batch from
20 June. Rounds B to E of quarantine-v2 add the protocol's results and their chains, the
release, ward and batch holds, the pre-purchase checks and the Q14 gate, and the abortion
and crew items; they leave these joins and catch-ups as they are.

**Options.**

- hfu-02, the current default: release adds the animals to every open herd round and, for a
  CCPP or ET + HS round that closed during their quarantine, puts a catch-up round for the
  missed vaccine on the board on release day (day 45), 5 days after the day-40 FMD dose.
- Add CCPP and HS to the quarantine protocol on a day the vet chooses.
- Keep it: they wait for the next cycle.

**Deadline.** 1 January 2027 (the CCPP round, for any batch then in quarantine), 1 May 2027
(HS).

**Who decides.** The farm vet and the owner.

**Answer.** Decided 2026-12-18: Released batches get no CCPP or HS by default (no such
rounds run; hfu-02 issues nothing). Where HS is enabled the quarantine gives it on days 18
and 40. FMD is given inside quarantine (days 11 and 40). Sources: WOAH CCPP card
<https://www.woah.org/app/uploads/2021/03/contagious-caprine-pleuro.pdf>. Building
clusters: herd-vaccines-02-conditional, quarantine-v2; recorded here by signoff-answers.
Confidence: medium. Full record: [Clinical decisions,
Q7](clinical-decisions-2026-12.md#q7).

Amended 22 December 2026 (OD-18, section 3.2): day 40 becomes day 39 for the routine FMD
booster and for HS dose 2 where HS is enabled; the protocol has no day 40.

### Q8. Herd deworming rounds and young kids

**Current behaviour.** Since health-08-worm-checks the herd deworming rounds are worm
checks (`_CALENDAR_ROUNDS` in `backend/app/services/cadence.py`): on 1 June, 1 August and
1 October every pen (`deworming_round`), and on 1 February the late-pregnant, kidding,
nursing and kid pens only (`prekidding_worm_check`), each due in its own month only. Each
lists goats from 2 months (the Deworming template's first-dose age since health-07, through
`round_cohort_for_task` in `backend/app/services/health_rounds.py`), leaves younger kids
out, credits no earlier drench, and asks for FAMACHA and the Five Point Check, one pooled
dung sample per pen and a drench only for the goats and pens the rules pick, kid pens by
the 3rd and every pen by the 5th; the herd-round panel shows the worm-check guide (the pen
limits, the healthy adult does a pen drench spares, the eyelid rules, the drug pairs and how
the round closes). Deworming is a TRIGGERED programme: an animal's schedule page shows it
"not needed" until a drench is recorded, then done with no next date, never OVERDUE. There
is no January deworming round: cadence-jan27 removed it, so no goat is drenched in January
because the date has come. A round closes only when each listed animal is drenched or
excluded with a reason. Besides the worm checks, each litter has its 4-week coccidiosis
check and its weaning-day parasite check, and the kid pens get a kid-pen count before the
kids' 4-month vaccines when they have not been counted for 75 days (`KID_PEN_COUNT_MAX_AGE_DAYS`
in `backend/app/services/cadence.py`).

**Options.**

- health-07: deworming starts at 2 months, and younger kids are left out.
- health-08: from 2027, replace the January and June rounds with April and October
  decision rounds guided by egg counts and FAMACHA, and warn when a vaccination follows a
  drench by less than 15 days.
- Keep it.

**Deadline.** 1 January 2027 (the deworming round).

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: No calendar drenching from 1 Jan 2027: worm checks
(FAMACHA + Five Point Check, one pooled count per pen, drench only by score rules and pen
limits) on 1 Jun, 1 Aug, 1 Oct for every pen and 1 Feb for late-pregnant, kidding, nursing
and kid pens; from 2 months of age; AHD blanket camps declined; drench-vaccine spacing per
H08-GAP. Sources: Agrawal 2015 <https://pmc.ncbi.nlm.nih.gov/articles/PMC4777808/>.
Building clusters: cadence-jan27, health-07, health-08-worm-checks, tst-scores; the
January drench round's removal built by cadence-jan27; the age gate at 2 months and no
calendar repeat built by health-07; the worm checks on 1 February (the five pens), 1 June,
1 August and 1 October, each in its own month, with no credit, and the spacing warning
built by health-08-worm-checks (the stored scores and counts and the pen decision are
tst-scores'). Confidence: medium. Full record: [Clinical decisions,
Q8](clinical-decisions-2026-12.md#q8).

### Q9. FEMALE_KIDS and the urine acidifier

**Current behaviour.** Recording a recipe that carries ammonium chloride (the male finisher,
FATTENING_50_50) as fed to a bucket in `PREGNANT_OR_LACTATING_DOE_BUCKETS` in
`backend/app/models/feed_rules.py` needs an explicit tick (`acidifier_acknowledgement_required`
in `backend/app/models/feed_rules.py`; the API refuses the record without it). FEMALE_KIDS
is not in that set: it holds weaned doelings that were never served (a service first moves
a doe to BREEDING), so the code treats none of them as pregnant or in milk. Its own ration,
LACTATING_60_40, has no acidifier, so the finisher reaches FEMALE_KIDS only when a feeder
records it as hand-fed there, and then no tick is asked.

**Options.**

- Add FEMALE_KIDS. The dispense dialog then lists the finisher last for that pen, with a
  warning, and asks for the tick each time it is recorded there; the warning then needs its
  own doeling wording (en and te), because the shared one tells feeders the pen "can hold
  pregnant or nursing does".
- Keep it.

**Deadline.** None on the calendar. It applies from the next time the finisher is recorded
as fed to FEMALE_KIDS.

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: ACIDIFIER_CAUTION_BUCKETS = every bucket except MALE_KIDS
(FEMALE_KIDS added, own warning). Ammonium chloride only in the male finisher, continuous,
per-farm step 0.5 / 0.75 (default) / 0.9 kg per 100 kg; urine pH (target median 6.0-6.5)
weekly while calibrating, then monthly, on 5 males eating the finisher 7+ days; two
medians 7.0+ step up, two under 6.0 step down; a bunk-leftover brake steps down after poor
intake. Sources: Senthilkumar 2001
<https://epubs.icar.org.in/index.php/IJAnS/article/view/36889>; Mavangira 2010
<https://pubmed.ncbi.nlm.nih.gov/21118016/>. Building clusters: minerals-recipes,
minerals-finisher-steps. Confidence: medium (high for FEMALE_KIDS). Full record: [Clinical
decisions, Q9](clinical-decisions-2026-12.md#q9).

### Q10. A fixed ration across a bucket's recipes

**Current behaviour.** A ration the farm fixes for a bucket (the bucket card's "Daily
ration" dialog) is kept as kg as fed per head and applied unchanged to every non-creep
line of the bucket (the BREEDING bucks get it plus their 0.5 kg breeding-season
supplement), whatever recipe the line is on (`feeding_plan_with_rations` in
`backend/app/services/feeding.py`). The automatic ration instead keeps the dry matter equal
across a bucket's recipes. Where a bucket is fed two recipes, the same kg carries
different dry matter:

- QUARANTINE fixed at 1.25 kg: the days 1–3 dry stover line gets 1.25 kg (1.10 kg dry
  matter) instead of the automatic 0.85 kg, while the MAINTENANCE_75_25 line carries
  0.75 kg dry matter, so the stover days get about 46% more dry matter.
- RESTING fixed at 1.50 kg: MAINTENANCE_75_25 carries 0.90 kg dry matter and FLUSH_70_30
  0.93 kg (the automatic flush is 1.45 kg).
- MALE_KIDS fixed at 0.85 kg: FATTENING_50_50 carries 0.60 kg dry matter and the
  61–90-day LACTATING_60_40 0.56 kg (the automatic amount there is 0.90 kg).

The dialog's preview shows each line's kg, and a fixed line that supplies under 85% of its
dry-matter need is flagged. In QUARANTINE, the lines of does nursing or late in pregnancy
follow the RECOVERY, PREGNANCY_LATE or DELIVERY ration instead (Q14), and those pens'
dialogs list them.

**Options.**

- Keep one kg as fed for every line: simple to weigh out, and exactly what the owner typed.
- Treat the fixed amount as kg of the bucket's primary recipe and convert the other lines
  to equal dry matter, as the automatic ration does.

**Deadline.** None on the calendar. It applies to any bucket with a fixed ration.

**Who decides.** The owner, with a nutritionist.

**Answer.** Decided 2026-12-18: Equal dry matter: a fixed ration is kg of the pen's main
ration and other lines are converted at equal DM; the quarantine stover line never falls
below its automatic amount; the sire line keeps its own intake. Sources: MLA Module 7
<https://www.mla.com.au/globalassets/mla-corporate/generic/extension-training-and-tools/gig-nutrition.pdf>.
Building clusters: rations-amounts. Confidence: high. Full record: [Clinical decisions,
Q10](clinical-decisions-2026-12.md#q10).

### Q11. Limestone for the maintenance ration (MAINTENANCE_75_25)

**Current behaviour.** MAINTENANCE_75_25 carries salt but no limestone (`FEED_RECIPES` in
`backend/app/seed.py`), and it has no Ca:P floor in `RECIPE_MIN_CA_P` in
`backend/app/models/feed_rules.py`, the floor a test holds every other seeded recipe to:
2.0:1 for the male finisher, 1.5:1 for the rest. Its book-value calcium:phosphorus is about
1.2:1 (the recipes page shows 1.21) with the conservative Ca 20 / P 12 mineral mix, and
about 2.3:1 with a high-calcium Ca 32 / P 6 mix (`recipe_minerals` in
`backend/app/models/feed_rules.py`). The plan (`recipe_for_context` in
`backend/app/models/feed_rules.py`) feeds it to:

- BREEDING: the bucks, intact males that live there for their whole working life, eat it
  and nothing else: 1.50 kg a head unweighed plus the 0.5 kg breeding-season supplement of
  the same ration (2.00 kg). The does waiting there to be served or scanned eat it too.
- QUARANTINE after the dry-stover days 1–3, a purchased buck included.
- PREGNANCY_EARLY.
- RESTING until the flush at day 10.

**Options.**

- Add limestone so MAINTENANCE_75_25 reaches at least 1.5:1, or 2.0:1 because the bucks eat
  it, and give it that floor in `RECIPE_MIN_CA_P`. On book values, 0.4 kg of limestone per
  100 kg as fed, in place of the same weight of crushed maize, brings it to about 1.53:1,
  and 1.1 kg to about 2.07:1. A feeding follow-up changes the seeded recipe, with a guarded
  data migration for existing farms.
- Give the bucks their own ration at 2.0:1 or more, and bring MAINTENANCE_75_25 to at least
  1.5:1 for the does and the quarantine stock.
- Keep it at about 1.2:1, and confirm it with a feed-lab Ca + P test.

**Deadline.** None on the calendar. It is the daily ration: the bucks and the other animals
above eat it every day.

**Who decides.** The farm vet, with a feed-lab Ca + P test of the mix.

**Answer.** Decided 2026-12-18: Every ration an intact male eats after weaning is held to
Ca:P 2.0-2.5 with less phosphorus: Maintenance 2.15 (mix 0.5, limestone 1.0, maize 8.0),
Creep 2.09, Flush 2.17 (mix 0.6, limestone 1.1, maize 10.2), finisher 2.09; ceiling 2.5
tested at a Ca 30/P 11 mix; buy the NDDB AP & Telangana mixture (else BIS Type II), never
Ca 32/P 6; feed limestone stored apart from shed lime. Sources: MSD urolithiasis
<https://www.msdvetmanual.com/urinary-system/noninfectious-diseases-of-the-urinary-system-in-large-animals/urolithiasis-in-ruminants>.
Building clusters: minerals-recipes, minerals-lab-and-water. Confidence: high. Full
record: [Clinical decisions, Q11](clinical-decisions-2026-12.md#q11).

### Q12. Calcium and phosphorus for male kids from weaning to day 90

**Current behaviour.** Weaned male kids in MALE_KIDS eat LACTATING_60_40, the
frame-builder ration, from weaning (day 60, or earlier for an early-weaned kid) to day 90
and FATTENING_50_50 from day 91 (`recipe_for_context` in
`backend/app/models/feed_rules.py`). A male over 90 days old moved into MALE_KIDS also eats
it for his first 14 days there (Q16). LACTATING_60_40's book-value Ca:P is about 1.8:1 (the
recipes page shows 1.82), above its own floor of 1.5:1 in `RECIPE_MIN_CA_P`, but below the
2.0:1 the code asks of a ration fed to intact males on concentrate (`MIN_CA_P_MALE_RATION`
in `backend/app/models/feed_rules.py`), which only the finisher is held to: the finisher is
2.2:1 (floor 2.0:1). It carries salt and 1.0 kg of limestone per 100 kg but no urine
acidifier, because does eat it too: it is also the ration of FOUNDATION (released
females), PREGNANCY_LATE, DELIVERY, RECOVERY (the does), FEMALE_KIDS and, in QUARANTINE,
a doe late in pregnancy or nursing kids born there (Q14).

**Options.**

- Raise LACTATING_60_40 to 2.0:1: on book values, raising its limestone from 1.0 to 1.3 kg
  per 100 kg as fed, in place of crushed maize, brings it to about 2.07:1. Every bucket
  above then gets it, the late-pregnant and nursing does included (weigh the higher
  pre-kidding calcium against the risk of milk fever around kidding).
- Give the male kids their own grower ration from weaning to day 90, at 2.0:1 or more (a
  new recipe and its allocation rule).
- Keep it: the male kids spend about 30 days at about 1.8:1, and a moved-in male his first
  14 days, before the finisher's 2.2:1 (floor 2.0:1).

**Deadline.** None on the calendar. It applies every day to the male kids from weaning to
day 90, and to a moved-in male's first 14 days in MALE_KIDS.

**Who decides.** The farm vet, with a feed-lab Ca + P test of the mix.

**Answer.** Decided 2026-12-18: Lactating 60:40 to Ca:P 2.11 (mix 0.8, limestone 1.3,
maize 14.1), floor 2.0; no separate male grower ration; does unaffected. Sources: MSD
parturient paresis
<https://www.msdvetmanual.com/metabolic-disorders/disorders-of-calcium-metabolism/parturient-paresis-in-sheep-and-goats>.
Building clusters: minerals-recipes. Confidence: high. Full record: [Clinical decisions,
Q12](clinical-decisions-2026-12.md#q12).

### Q13. Dry-matter intake and reference weights

**Current behaviour.** Every automatic ration of a weaned animal, adults and growers alike
(not the kids' creep ramp; the bucks' supplement is added on top), comes from two tables
the code marks as awaiting a nutritionist's sign-off (their values are in the intake table
above):

- `BUCKET_DMI_PCT_BW` in `backend/app/models/feed_rules.py`: the dry matter a bucket's
  animals eat a day, as a percentage of body weight (maintenance 3.0, growers and late
  pregnancy 3.5, lactation 4.0; DELIVERY takes the late-pregnancy figure).
- `BUCKET_REFERENCE_WEIGHT_KG` in `backend/app/models/feed_rules.py`: the body weight each
  bucket's seeded default ration is sized for. It is not read when the plan is made; the
  defaults sized from it are (`GOAT_BUCKET_KG_PER_HEAD`, and each bucket's seeded
  definition).

A plan line with a recorded weight gets its mean recorded weight times the intake as kg of
dry matter, converted to kg as fed with its recipe's dry matter and clamped to 0.5–2× the
seeded default only to catch an implausible weight (`dm_scaled_as_fed_kg` in
`backend/app/models/feed_rules.py`). An unweighed line gets the seeded default, and another
recipe the bucket is fed gets the same dry matter. So the intake percentage sets every
weighed pen's ration, and the intake and the reference weight together set every unweighed
pen's. A ration the farm fixes for a bucket (Q10) replaces the automatic amount. The kids'
creep ramp does not use these tables, and the bucks' 0.5 kg supplement is added on top.

Related, but not asked here: the recipes' dry matter. Fresh Super Napier is taken at 25%
(`INGREDIENT_CATEGORY_DM_FRACTION` in `backend/app/models/feed_rules.py`); field-cut Napier
is often 15–20%, which would make the true as-fed need higher.

**Options.**

- Confirm the values.
- Change them: a feeding follow-up changes `BUCKET_DMI_PCT_BW` (every weighed pen's ration
  changes on the next plan) and re-sizes the seeded defaults, with a guarded data migration
  of the bucket definitions. A new reference weight changes nothing until the defaults are
  re-sized from it.
- Fix a ration for the buckets the farm knows better than the defaults (Q10's "Daily
  ration" dialog), and keep the values for the rest.

**Deadline.** None on the calendar. The values set every automatic ration, every day.

**Who decides.** A nutritionist, with the owner.

**Answer.** Decided 2026-12-18: DM intake: PREGNANCY_EARLY 2.5% for mature does below day
100 (maidens 3.0; does held at day 100+ 3.0); PREGNANCY_LATE 3.5% (scanned mature single
3.0%); bucks 2.5%; others unchanged; growers by metabolic weight (MALE_KIDS 71,
FEMALE_KIDS and FOUNDATION 64 g DM/kg BW^0.75); FEMALE_KIDS reference 16 kg; defaults
FOUNDATION 0.90, PREGNANCY_EARLY 1.35 kg; day-100 Flush step capped at day 130. Sources:
MLA Module 7 T7.10-2/T7.11-3
<https://www.mla.com.au/globalassets/mla-corporate/generic/extension-training-and-tools/gig-nutrition.pdf>;
Rathod & Dixit 2021
<https://epubs.icar.org.in/index.php/IJAnS/article/download/115455/44979/340009>. Building
clusters: rations-amounts, ration-steps-and-et-gates. Confidence: medium. Full record:
[Clinical decisions, Q13](clinical-decisions-2026-12.md#q13).

### Q14. Does bought in kid and pregnancies from unrecorded services

**Current behaviour.** A doe bought already pregnant, or covered by the seller's or a
neighbour's buck, is recorded as a confirmed pregnancy from an estimated service date
(`record_unrecorded_service_pregnancy` in `backend/app/services/breeding.py`, breeding-01).
She gets the scan path's pre-kidding duties (`_schedule_pregnancy_duties` in
`backend/app/services/breeding.py`), but none is dated before the day she is recorded:

- The first ET + TT dose is due 40 days before the expected kidding, or on the day she is
  recorded if that is later.
- The booster is due 25 days before the expected kidding, but no sooner than 15 days after
  the first dose (`PRE_KIDDING_BOOSTER_GAP_DAYS` in `backend/app/services/breeding.py`). It
  is dropped when that leaves it inside the last 14 days before the expected kidding
  (`PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS` in `backend/app/services/breeding.py`). A doe
  recorded at gestation day 122 or later gets one dose, due that day.
- The birthing-kit check moves up to the day she is recorded; only the kidding-watch days
  still ahead are created. The kidding due date is never moved.
- A confirmation must come at least 25 days after the estimated service
  (`MIN_CONFIRMATION_GESTATION_DAYS` in `backend/app/services/breeding.py`).

Built by quarantine-v2 (round A). A doe still in quarantine also follows her purchase
batch's 45-day protocol (`QUARANTINE_STEPS` in `backend/app/models/helpers.py`): the day-4
drench (fenbendazole, levamisole, ivermectin by mouth and closantel, never albendazole),
ET + TT dose 1 on day 4 and its booster on day 25, and the day-11 PPR and Goat Pox live
vaccines with FMD dose 1. The day-4 ET + TT dose can fall within days of her pre-kidding
ET + TT (recorded on arrival at about gestation day 93 to 133; later, her quiet period
holds the day-4 dose). Since herd-round-deferrals-and-spacing a batch duty leaves out the
goats the one deferral rule defers on its dose day (`deferral_for` in
`backend/app/services/vaccine_deferrals.py`, `batch_duty_deferrals` in
`backend/app/services/health_rounds.py`), and its review lists them with the reason and the
day the dose is owed: a doe recorded pregnant gets no goat pox, no PPR from gestation day 90
and no vaccine from EKD-14 to kidding + 14, and a doe bought at 3 months or older (or of
unknown age) may be in kid for 213 days after her purchase unless a scan from quarantine day
30 finds her open, so she gets no goat pox either. Those doses are owed after her release,
on an owed-dose round. Since quarantine-v2 round B a day-30 OPEN scan certifies her open when
it is taken from quarantine day 30 (repair 1: an earlier OPEN scan certifies nothing), it is
transrectal (or transabdominal 45 days or more after her purchase), the sexes were kept
apart at arrival and at the vet visit, and no scan in her batch implies a conception after the
purchase (`certifying_open_scans` in `backend/app/services/test_results.py`): that ends the
purchase clause, and her goat pox is caught up in quarantine on a later handling day. For the rest the duty's review marks her (health-fu-03,
`pregnancy_notes` in `backend/app/services/health_rounds.py`), and the vet decides:

- On the day-4 drench, its catch-up and the re-drench, and on every herd deworming round,
  a doe below gestation day 45 on the dose day is marked "no albendazole for this doe:
  fenbendazole in its place, with the farm's second dewormer"
  (`NO_ALBENDAZOLE_BEFORE_GESTATION_DAY`); the fluke drench (triclabendazole) carries no
  such mark; since health-07 a herd deworming round marks every female of 6 months or older
  in BREEDING the same way.
- On the day-11 PPR and Goat Pox no mark is shown any more: the deferral rule above leaves
  her out of the live vaccine instead, and the review lists why.
- On the day-4 ET + TT dose 1 and the day-25 booster, a doe whose pre-kidding ET + TT is
  pending and due within 14 days of the dose day, or overdue, is marked with its date: give
  one ET dose and record it once. A herd round's ET (the May ET round, an ET booster and repeat round) marks her the same way.
  Her pre-kidding duty names an ET dose she had within 14 days of the day it can next be
  given, or else the date of a batch ET + TT step that will dose her (one that lists her
  and that the one deferral rule leaves her on, on its dose day: `steps_listing` in
  `backend/app/services/quarantine_steps.py`) when the two fall within 14 days of each other
  (`_pre_kidding_et_overlap` in `backend/app/services/breeding.py`). The clause is written
  when the duty is scheduled and again whenever an ET dose is recorded for her
  (`refresh_pre_kidding_et_clauses`), so a herd round's or the batch's ET dose given since
  is named on the board before her pre-kidding dose, and a batch dose already given no longer
  reads "give one dose". A pre-kidding dose she already had is marked on the batch review
  with its date.
- A second ET dose (the herd's ET, or the pre-kidding ET + TT) within 14 days of another,
  before or after it (`ET_REPEAT_WINDOW_DAYS` in `backend/app/services/health.py`), is saved
  only with one of two boxes ticked: "The vet ordered another ET dose", or "Already given,
  not on the vet's order", which saves the dose as given and gives the vet a check duty for
  the animal (`add_et_repeat_vet_check` in `backend/app/services/breeding.py`). A one-animal
  record shows the dose and the boxes before it is saved; a batch duty's record covers every
  animal its review lists, so the box covers them.
- The pre-kidding booster recorded from its duty is her course's second dose, not a repeat:
  its date does not move when the first dose is given late, so it is saved without the box
  when the only ET dose of her course came at least 10 days before it
  (`ET_COURSE_BOOSTER_MIN_GAP_DAYS` in `backend/app/services/health.py`). That is a first
  dose given up to 5 days late, or the batch's day-4 ET + TT given in place of the first
  dose. A booster closer than that, or one that would be her third ET dose, still needs the
  box. The quarantine ET + TT booster (day 25, or its catch-up) is read the same way since
  quarantine-v2 (round A): it is the second dose of her batch course, saved without the box
  when her course's only ET dose came at least 10 days before it.

In quarantine, a doe from gestation day 100, or nursing kids born there, is fed
LACTATING_60_40 after the dry-stover days 1–3, and a kid born there gets the creep ramp
(`recipe_for_context` in `backend/app/models/feed_rules.py`).

The quarantine LACTATING_60_40 lines use the RECOVERY, PREGNANCY_LATE or DELIVERY amount
(feeding-fu-05, `amount_class_for` in `backend/app/models/feed_rules.py`), each on a plan
line of its own:

- a doe nursing kids born there: the RECOVERY amount, 1.9 kg (4.0% of body weight when
  weighed);
- a doe from gestation day 135 of her open pregnancy: the DELIVERY amount, 1.85 kg (3.5%);
- a doe from gestation day 100: the PREGNANCY_LATE amount, 1.8 kg (3.5%).

Each line follows that pen's fixed farm ration, never the quarantine pen's. The quarantine
amount they replaced was 1.25 kg of MAINTENANCE_75_25 (3.0%), about 1.15 kg of
LACTATING_60_40 at equal dry matter. A doe at gestation day 100 or more on arrival still
gets dry stover only on days 1–3, at the quarantine pen's 0.85 kg: the feeding plan's
stover line counts her, and her batch's arrival-rest duty names her when she is recorded
pregnant while it is still open (`note_late_pregnant_arrival` in
`backend/app/services/breeding.py`).

Since kidding-litter-and-colostrum a dam left with no live kid, at her kidding or when her
last kid dies, gets one udder check a day for 14 days (`DRY_OFF_UDDER_CHECK_DAYS` in
`backend/app/services/kidding.py`), from the day after her recovery starts: warmth,
hardness or swelling of either half, or clots, are told to the vet that day. Her ration is unchanged: in RECOVERY she stays on LACTATING_60_40 until her move to RESTING.

Since medicine-register a pregnant arrival's drench is cautioned on her row: albendazole for
any female in quarantine (`ALBENDAZOLE_FEMALE`), and levamisole on any dose day from gestation
day `NO_LEVAMISOLE_FROM_GESTATION_DAY` of an open pregnancy, an estimated service included, or
in the pens of `NO_LEVAMISOLE_BUCKETS` (`LEVAMISOLE_LATE_PREGNANCY`): a course recorded once
with 'Days given' is judged on its last dose day. The batch record leaves
that drug out for her (her row then holds only by what she got), or records her on her own
first. Levamisole and closantel doses are shown only on a weight from the dose day; a
quarantined goat's weight from its purchase date counts.

**Options.**

- Confirm these dates, doses and amounts.
- Change the pre-kidding rule for a late arrival: for example, give no first dose in the
  last 14 days, or count the quarantine's day-20 ET + Tetanus dose as the first pre-kidding
  dose (a follow-up then skips the duplicate).
- Leave a doe recorded pregnant out of the quarantine's albendazole and live-vaccine doses,
  or give them on the vet's word only.
- The pre-kidding booster after a late first dose: confirm that 10 days after the first dose
  is still a course, or move the booster to 15 days after a late first dose instead. Confirm
  too that the batch's day-20 ET + Tetanus given in place of her first pre-kidding dose
  counts as that first dose for the booster.
- Feed a pregnant or nursing doe in quarantine as before feeding-fu-05: go back to the
  quarantine amount (about 1.15 kg of LACTATING_60_40, 3.0% of body weight when weighed).
- A doe at gestation day 100 or more on arrival gets dry stover only on days 1-3, at
  QUARANTINE's 0.85 kg: give her concentrate during the rest days?
- From day 4 a doe on one of these lines gets her class's whole amount at once:
  0.72–0.76 kg of concentrate a day (40% of the 60:40 as fed), where the quarantine amount
  gave 0.46 kg, after three days without grain. Step her up over a few days instead?
- Also to confirm (P2): a quarantined dam whose kids were all stillborn or died is fed the
  quarantine maintenance ration (she is not nursing), while RECOVERY would keep her on
  60:40: confirm.

**Deadline.** The first doe recorded pregnant from an off-farm or unrecorded service.

**Who decides.** The farm vet (the doses), with a nutritionist (the quarantine ration).

**Answer.** Decided 2026-12-18: No last-quarter purchases (warning at day 113). Rest-day
concentrate for late-pregnant/nursing arrivals with an eating watch and propylene glycol
first aid; no albendazole for females, no levamisole from day 100; ET dose 1 on day 4 and
day 25 as dose 2; PPR to day 89 only for does without an adult dose; goat pox only after
an open day-30 scan with male separation; day-30 scan + RBPT; late-pregnant 75:25 step to
day 120; post-partum RBPT before release; dry-off udder check. Sources: ICAR-CIRG Tips
<https://www.cirg.res.in/assets/downloads/training/Tips%20for%20goat%20farming.pdf>.
Building clusters: quarantine-v2, pregnancy-et-planner, ration-steps-and-et-gates,
herd-round-deferrals-and-spacing, kidding-litter-and-colostrum, medicine-register; the daily udder checks for 14 days of a dam left with no live kid built by
kidding-litter-and-colostrum; the cautions against albendazole for females and levamisole
from day 100 built by medicine-register; the batch duties leaving out a doe that is or may
be in kid (no goat pox, no PPR from day 90, no vaccine from EKD-14 to kidding + 14), her dose
owed after release, built by herd-round-deferrals-and-spacing. Confidence: medium. Full record: [Clinical decisions,
Q14](clinical-decisions-2026-12.md#q14).

### Q15. Pregnancy recheck after a scan that could not tell

**Current behaviour.** A pregnancy check now has three answers: Pregnant, Not pregnant,
or Not sure — check again (breeding-04). Nothing is pre-selected. "Not sure" leaves the
service open: nothing counts as a failed service, the doe stays where she is, and her
return-to-heat watch stays open. The current pregnancy-check duty closes, and a new one is
due `RECHECK_DEFAULT_DAYS` (14) days after the scan, but never later than gestation day
`RECHECK_LATEST_GESTATION_DAY` (60) (`schedule_recheck` in
`backend/app/services/breeding.py`). The planned check date moves to the new day, but a
pregnant result is still accepted from the first planned check (day 32), so a pregnancy seen
before the recheck day is recorded on the day it was seen. "Not sure" is accepted only from
the first planned check (day 32): before it no scan can see a pregnancy, and that check is
itself the next look. From day 60 "Not sure" is refused: by then a scan is expected to answer
pregnant or not. A doe can be rechecked more than once until then.

The evidence behind the numbers: transabdominal scanning is about 87.5% accurate at days
25–28 and close to 100% at days 35–38 (Mali et al. 2019), and most accurate after day 45
(Merck Veterinary Manual). The planned first check stays at day 32
(`planned_ultrasound_date` in `backend/app/models/helpers.py`).

**Options.**

- Confirm 14 days and day 60.
- A recheck on a fixed gestation day instead (for example day 45, as the finding
  recommends), whatever the date of the scan that could not tell.
- Move the planned first check to day 35–45 for a transabdominal scan, keeping day 30–32
  for a transrectal probe.

**Deadline.** The first scan recorded "Not sure — check again".

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: Planned check at day 45 (positive accepted from day 30);
two scan visits per joining at start + 69 and + 90 days; 'not sure' day 45-59, recheck 21
days later, cap day 85; counts at day 45-85 feed the single line; hydrometra protocol with
prostaglandin under the vet and a cull rule. Sources: MSD pregnancy determination
<https://www.msdvetmanual.com/management-and-nutrition/management-of-reproduction-goats/pregnancy-determination-in-goats>.
Building clusters: q15-scan-day45. Confidence: medium. Full record: [Clinical decisions,
Q15](clinical-decisions-2026-12.md#q15).

### Q16. Bought males' step-up into Male kids

**Current behaviour.** Since animals-01 the day-45 release sends a bought male to MALE_KIDS
(`quarantine_release_bucket` in `backend/app/models/helpers.py`). A male over 90 days old
moved into MALE_KIDS (that release, the move out of FOUNDATION for a male released there
before release by sex, a late weaning or an orphan weaning) eats LACTATING_60_40 for his
first 14 days there (`MALE_KIDS_STEP_UP_DAYS` and `male_kids_step_up` in
`backend/app/models/feed_rules.py`), then FATTENING_50_50, the finisher that carries the
ammonium chloride. The plan shows the moved-in males on a line of their own (segment
STEP_UP), sized on their own mean weight. A grower entered straight into MALE_KIDS (an
import at go-live) is on the finisher from his first day. For a 25 kg male, concentrate goes
from about 0.31 kg a head (the quarantine 75:25 at 3.0% dry-matter intake) to about 0.53 kg
(60:40 at 3.5%) on release day, and to about 0.62 kg (50:50 at 3.5%) on his 15th day in
the pen (worked from the dry matter, before the plan rounds each ration to 0.05 kg).
Weigh each male at release, so his ration and his fattening record start from a real
weight.

**Options.** Questions for the vet and the nutritionist:

- (a) Is 14 days right, and should the finisher wait until his ET course is complete? The
  planner row "Gradual ration step-ups, held until the ET course is complete" would replace
  this with blended lines.
- (b) A male kept for breeding eats the finisher, with ammonium chloride, from day 15 until
  he moves to Breeding at 12 months. Keep that, or give him 60:40 while he is kept?
- (c) A female released to Foundation goes from 75:25 at 3.0% to 60:40 at 3.5% overnight,
  about 0.31 to 0.53 kg of concentrate for a 25 kg doe. Does she need a step too?

**Deadline.** The next male batch's release; for (c), the next female batch's release.

**Who decides.** The farm vet, with a nutritionist.

**Answer.** Decided 2026-12-18: Quarantine releases into MALE_KIDS, FOUNDATION,
FEMALE_KIDS eat Flush 70:30 for 7 days; males then 60:40 to day 21; finisher from the
later of day 91 and move + 21 only when the ET course qualifies (two doses 14+ days apart
within 365 days, latest 14-120 days old; sticky), else an ET-hold line and an ET duty;
retained sires on their own finisher line at 64 g DM/kg BW^0.75; steps can be held 5 days.
Sources: MLA Module 7
<https://www.mla.com.au/globalassets/mla-corporate/extensions-training-and-tools/documents/module7-nutrition-mar2019-web.pdf>.
Building clusters: ration-steps-and-et-gates, minerals-recipes. Confidence: medium. Full
record: [Clinical decisions, Q16](clinical-decisions-2026-12.md#q16).

### Q17. PPR repeat interval

**Current behaviour.** The PPR template's `repeat_months` is 36 (`VACCINE_TEMPLATES` in
`backend/app/seed.py`, since health-07), noted "Live vaccine. Kids at 4 months with Goat
Pox (other side of the neck); again at 7 months if the first was under 6 months, never
June-September. Adults every 3 years. 1 ml under the skin; mix with its chilled diluent on
site, keep on ice, use within 1 hour; a new needle for every goat. Record every camp dose."
Migration `a7c9e1b3d5f8` rewrote the 12 noted "Core vaccine; annual revaccination
(department camp schedule)", which followed the department camps' yearly schedule,
migration `b9d1f3a5c7e2` (dated-repeats-and-young-stock-guards) rewrote health-07's note
where it still stood, naming the kids' second dose, and migration `c9e1a3b5d7f0`
(herd-vaccines-01-cadence) added the chilled diluent and the needle rule. The template sets two things: the schedule page's
next PPR date, 36 months after the last dose (`vaccination_schedule_for_animal` in
`backend/app/services/health.py`), and, through Q1's reach rule (hfu-08), how far back a
round credits an adult dose: while its 36-month repeat date reaches the coming 15 December
less 28 days, about the last two years and 28 days. The PPR round comes once a year on
15 December, with the Goat Pox round (`_CALENDAR_ROUNDS` in
`backend/app/services/cadence.py`, from `WHOLE_HERD_SERIES` in
`backend/app/services/herd_series.py`; herd-vaccines-01-cadence deleted the anniversary
round), and until a farm has its first 15 December round its first PPR rounds come at its
1st and 15th sessions (`_ensure_first_rounds`), each listing the goats the first rounds do
not hold (a skipped one puts its goats off to the next session, but never a goat a person
left out as "Not eligible" or "No dose owed"). Each round leaves out kids under 4 months and kids the kids' rounds will dose
(the checked gates table), and credits a PPR dose inside Q1's credit window (the reach rule since hfu-08):
the day-11 dose of the quarantine protocol, or a camp dose recorded on the animal (a dose
given under 6 months only while the animal is under 7 months). PPR is a live vaccine with
no booster; the kids' course gives the first dose at 4 months (Q6). Before health-07 the domain model's
list of core vaccines called the annual round the app default, to be confirmed with the
local veterinary and public-health programme before deployment: this is that decision. It
now gives PPR every 3 years on the template, and the yearly 15 December round asks only the
adults whose dose no longer reaches it (about 3 years apart), the kids it does not leave to
the kids' rounds and the goats no earlier round dosed.

Since herd-round-deferrals-and-spacing the one deferral rule (`deferral_for` in
`backend/app/services/vaccine_deferrals.py`) leaves out of a PPR list a doe from gestation
day `LIVE_VACCINE_LATEST_GESTATION_DAY` (90), a doe that may be in kid (6 months or older in
the breeding or pregnancy pens, with a recorded service still open, or bought at 3 months
or older, or of unknown age, within 213 days) who already had an adult PPR dose, and, on the herd, kids', booster, owed and record
lists, a doe that may be in kid with no service on record; no vaccine is given from EKD-14 to
kidding + 14, nor within `HERD_VACCINE_EARLY_PREGNANCY_DAYS` (42) of a service on those
lists. A goat the crew marks "Not fit today" (eyelid score 4-5, bottle jaw, body score under
2, a rectal temperature of 40.0 °C or more, or dull and sick: `add_fitness_marks` in
`backend/app/services/health_rounds.py`) waits `FITNESS_RECHECK_MIN_DAYS` (14) for the live
vaccines, and for a killed one only with a fever or illness; a second failure gives the vet
a duty to examine her. Each such dose is owed and asked again by the owed-dose round of the
first 1st or 15th once its reason has passed.

**Options.**

- Keep annual: every animal gets a live PPR dose each year, as the department camps give
  it, at the cost of a dose and a handling per animal a year.
- Every 3 years, per the vaccine label or the national PPR programme. The ICAR-CIRG goat
  health calendar gives PPR every 3 years, and the research reviewed for this app found
  that the live vaccine's immunity lasts longer than that. In the app this is a template
  data migration (`repeat_months` 36) and `_ensure_ppr_round` reading the template, which
  holds its own 12 months today (health-07 made the migration). With Q1's half-interval window a 36-month repeat would
  credit a dose up to 18 months back, and a gap could reach 54 months, so Q1's answer
  matters for PPR too. Herd rounds are kept for 1200 days (`retention_cadence_round_days`),
  long enough for the sweep to find the last round of a 3-year cycle.
- Follow the state's PPR camps and record their doses, with Q1's credit: record each camp
  dose on the animals it reached (per animal, or for the pen), and the app's round credits
  a dose within Q1's window (about two years and 28 days since hfu-08; 18 months as seeded
  by health-07 before) and asks only the rest. The round still comes 12 months after the
  farm's last one, whatever the camp's date.

**Deadline.** The farm's next annual PPR round: 12 months after the due date of its last one
or, on a farm with no PPR round yet, the day the release is deployed (see the note above
the summary table).

**Who decides.** The farm vet, with the district veterinary officer (the state's PPR camps
and the national programme's schedule).

**Answer.** Decided 2026-12-18: PPR every 3 years for adults; kids at 4 months, second
dose at 7 months (never June-September); 15 December round with goat pox replaces the
anniversary round; camp doses credited. Pregnancy: previously vaccinated does deferred
while possibly pregnant; never-vaccinated does day 42-89 only; never from day 90 or EKD-14
to kidding + 14. One fitness rule (FAMACHA 4-5, bottle jaw, BCS under 2, 40.0 °C+, ill) on
every live-vaccine list; outbreak round for PPR in the mandal; none on the farm; vials
used within 1 hour. Sources: ICAR <https://icar.org.in/node/3855>; Hester PPR Sungri/96
<https://www.hester.in/service-product/ppr-vaccine-sungri-96-97>. Building clusters:
health-07, hfu-08, herd-round-deferrals-and-spacing, dated-repeats-and-young-stock-guards,
herd-vaccines-01-cadence, herd-vaccines-02-conditional, tst-scores; the 4 / none / 36 PPR
template built by health-07; the pregnancy deferrals (previously vaccinated does while
possibly pregnant, none from day 90 or EKD-14 to kidding + 14) and the one fitness rule on
every vaccine list, each dose owed at the 1st or 15th, built by
herd-round-deferrals-and-spacing; the kids' second dose at 7 months for a first dose under
6 months, never June to September, built by dated-repeats-and-young-stock-guards (its
repair 1: never June to September judged by the dose on its dose day, on every list of the
herd, the kids' rounds, the owed rounds and the records but a round a person declares,
owed from 10 October; owner research item R39 under the known gap); the 15 December round
with goat pox in place of the anniversary round (deleted), a farm's first PPR rounds at its
1st and 15th sessions until its first 15 December round, and the note's chilled diluent and
new needle for every goat built by herd-vaccines-01-cadence.
Confidence: medium. Full record: [Clinical decisions,
Q17](clinical-decisions-2026-12.md#q17).

### Q18. Quarantine protocol duties and doses given since arrival (hfu-17)

**Current behaviour.** Built by quarantine-v2 (round A), as answered below. A purchase
batch's 45-day protocol (`QUARANTINE_STEPS` in `backend/app/models/helpers.py`; days 1 to 3
count from the purchase date and day 4 on from the batch's protocol anchor, day N due on
that date plus N − 1 days) lists each step's goats by one rule, the review and the writer
alike, judged on the record's dose day (`batch_duty_list` in
`backend/app/services/quarantine_steps.py`); the review names every goat of the batch it
leaves out and why (`not_listed`).

- (1) The day-4 quarantine drench keeps an animal with an earlier single or partial drench
  since arrival listed and marks her with that drench's product and date: albendazole given
  to a sick arrival on day 2 no longer keeps her from the protocol's combination. Only a
  live farm drench that gave every class the duty gives leaves her out (`FULL_COMBINATION`),
  and that record counts as her protocol drench.
- (2) The purchase day. A seller's dose is recorded with "Given before this animal was
  bought" on or before the purchase date (`given_before_purchase`, written once and never
  changed). It never counts toward a protocol step or the release, so it leaves no animal
  out of a step; a farm dose that day counts as the farm's own.
- (3) Boosters after a herd-round dose early in quarantine. A step's vaccine given since
  arrival leaves an animal out of that step (`ALREADY_DOSED`), except the day-4 ET + TT dose
  1, which keeps and marks her. The day-25 ET + TT and day-39 FMD booster steps list her
  once her first dose, from any list, is old enough (14 days for ET, 21 for FMD) and mark a
  dose from another list, so a round dose on day 5 is boosted in quarantine, on the booster
  step or a catch-up on a later handling day. No vaccine but ET + TT is given within 7 days
  either side of her quarantine drench, or while it is owed (`QUARANTINE_DRENCH_SPACING`),
  and a herd-round addition of hers then is refused. Goat Pox has no booster since health-07
  (Q3): one valid dose, the day-11 step's or a dose since arrival, is her course.

Since medicine-register a salicylanilide (`SALICYLANILIDES`) less than
`SALICYLANILIDE_REPEAT_MIN_DAYS` from another on the same goat, a seller's dose included,
is cautioned on her row of the day-4 batch record (`SALICYLANILIDE_REPEAT`), and so is one
given on more than one day of a course recorded once with 'Days given': the record
leaves closantel out for her (`omitted_products`: her row links it with given false and
holds only by what she got), or the caution is
answered 'Given anyway'. On a quarantine batch duty she is never recorded on her own first: the
marked drug is left out on her row, and she counts as drenched (repair 5). A goat left out of one medicine keeps the record's dewormer (on the
anti-coccidial drench, its coccidiosis medicine), and a vaccination never leaves a vaccine
out for one goat.

The record route, the review and the release read the same lists. A goat not drinking on
day 4 is ticked off the drench and listed on the next day's drench catch-up. A step whose
list is empty on its dose day (every goat left out, or deferred by the one deferral rule)
closes with an empty linked record that saves no dose (`closes_without_dose` in
`backend/app/services/quarantine_steps.py`), and a goat-list step closes itself once every
goat it names has left the quarantine pen or had its dose since (`settle_goat_list_steps`
in `backend/app/services/quarantine_steps.py`).

**Options.**

For (1), one of:

- Keep it: any drench since arrival leaves the animal out of the day-4 duty.
- Always give it: the day-4 duty keeps an animal with an earlier drench listed and marks it
  with that drench's date, as the ET + Tetanus duty does. The duty is recorded for every
  animal it lists, so the vet chooses the drug for a marked animal (albendazole rather than
  closantel within days of a closantel dose, say). A later cluster then makes
  `batch_duty_programmes` treat the day-4 duty (title key `quarantine_deworm`) like the
  ET + Tetanus duty.

For (2): keep counting a dose dated on the purchase day, or count only doses after it (the
protocol then gives its own dose after a seller's or the farm's purchase-day dose).

For (3): keep it (the booster rounds after the release give the booster, about 40 to 70
days after a day-5 round dose), or keep and mark such an animal on the day-40 FMD and
day-30 Goat Pox duties, as the ET + Tetanus duty does, so that duty gives her second dose.

**Deadline.** Day 4 of the next purchase batch: its deworming duty is the first this rule
decides.

**Who decides.** The farm vet.

**Answer.** Decided 2026-12-18: The quarantine combination drench is always given (earlier
drenches marked, closantel left out after any salicylanilide within 21 days, levamisole
out from day 100); purchase-day doses never exempt; seller doses entered as before
purchase; day-40 FMD kept after a herd-round dose 21+ days earlier. Sources: Hennessy 1993
<https://pubmed.ncbi.nlm.nih.gov/8230396/>. Building clusters: quarantine-v2, medicine-register; the salicylanilide spacing
caution and leaving one drug out for one goat built by medicine-register. Confidence:
medium. Full record: [Clinical decisions,
Q18](clinical-decisions-2026-12.md#q18).

Amended 22 December 2026 (OD-18, section 3.2): day 40 becomes day 39 for the routine FMD
booster and for HS dose 2 where HS is enabled; the protocol has no day 40.

### Known gap. A vet-set next-due date on an already primed animal

**Current behaviour.** Since dated-repeats-and-young-stock-guards the monthly booster
round is the booster-and-repeat round (its key `young_stock_booster_round` kept;
`booster_or_repeat_due` in `backend/app/services/young_stock.py`): besides an unboosted
course's booster it lists a boosted FMD or ET course's dated repeat (`dated_repeat_of` in
`backend/app/services/health.py`, the date the schedule page shows). That is the vet's
date on the course's latest dose (a date by the 8th is that month's round, a later one the
next month's), else, for ET only, the farm protocol's date (`et_protocol_due`): for a meat
male (a male not in the breeding pen who has never served)
`ET_FINISHER_FIRST_REPEAT_MONTHS` (3) months after the dose that completes the course,
then every `ET_FINISHER_REPEAT_MONTHS` (4); for a young female (the kid or foundation pen
with no open service, or a kid with her dam in the recovery or quarantine pen) every
`ET_GROWER_REPEAT_MONTHS` (4). A protocol date is the 1st of the month those months fall
in, never before the first 1st at least `DATED_REPEAT_MIN_DAYS` (15) days after the
latest dose, and no round asks a dated repeat sooner than that day 15. With
`ET_EARLY_COURSE_RESTARTS_PROTOCOL` an early course (a kid of an unprotected dam dosed at 7
and 35 days) does not start the clock: the date is the 1st of the month the kid turns 2
months. The record route stamps the protocol date on the dose that sets it (next-due
authority "Farm protocol: finisher ET" or "Farm protocol: grower ET", the group read when
it is saved); the vet's date always wins, and a pre-kidding ET + TT dose gets none. Example:
a breeding buck given ET in the May round with the vet's next-due date 6 months later is
listed by November's booster-and-repeat round. A whole-herd FMD or ET round credits a
boosted course's vet date, or a stamped protocol date, while it is more than 28 days after
the round's day (the booster-and-repeat round of its month asks it); a Qurbani-lot male's
FMD date inside the 60-day FMD hold keeps hfu-08's reach floor
(`dated_repeat_floor`, Q1), so the last whole-herd FMD round before the hold gives it.
A Qurbani-lot male's ET repeat or booster whose month's round week falls in the 28-day hold
is pulled into the last kids' round before it, from 15 days after his latest dose
(`et_pull_forward`: April 2027, March 2028); FMD is never pulled forward. A lot male whose
only ET dose is less than 15 days before that round (25 March 2027 against the 1 April
round) has no ask before the hold, and June's round lists him: a named gap (owner item
R32 below).

**Options.**

- Accept it, and give such doses from the schedule page.
- Add a duty for vet-set dates on primed animals. No change is planned for it yet.

**Deadline.** The first time the vet sets a next-due date on a primed animal's dose.

**Who decides.** The owner, with the vet.

**Answer.** Decided 2026-12-18: Dated repeats join the renamed booster-and-repeat round
(FMD/ET boosted courses, 14+ days after the dose). Protocol dates: meat males 3 months
after the course then every 4; FEMALE_KIDS and FOUNDATION every 4 months until BREEDING.
Bakrid guard on kids' rounds (28-day window, ET pulled forward, FMD 60 days); does skipped
EKD-14 to kidding + 14. Sources: MSD enterotoxemias
<https://www.msdvetmanual.com/generalized-conditions/clostridial-diseases/enterotoxemias-in-animals>.
Building clusters: dated-repeats-and-young-stock-guards; the booster and repeat round with
the vet's and the farm protocol's dated repeats, the protocol's dates stamped on the dose
and shown on the schedule page, the herd rounds' credit of a dated repeat and the Qurbani
lot's ET pulled forward built by dated-repeats-and-young-stock-guards. Confidence: medium.
Owner sign-off items it records: R29, a protocol date is asked in its own month, on the 1st
(the 3 and 4 months are the sources' upper ends; about one more toxoid dose a year for a
growing animal); R30, an early course does not start the protocol's clock
(`ET_EARLY_COURSE_RESTARTS_PROTOCOL`; False reads the day 7 row literally); R31, a lot
male's ET booster is pulled forward from day 15 after the first dose, under Q2's aim of day
21; R2, the kids' rounds read the one deferral rule's Bakrid holds on the round's day and
again on every sweep's day (no FMD from Bakrid - 60, no other vaccine from Bakrid - 28,
each held dose owed on the catch-up day, Bakrid + 7), and the ET pull-forward goes into the
last round whose first week is clear of the 28 day hold, built (repair 1: the 2028 lot
keeps its 1-5 March FMD, its pulled-forward ET a week later and before the 28-day hold);
R27, an open pregnancy with no kidding recorded is quiet through EKD + 18, not service +
213; R32, the named gap above (follow-up: an owed ET dose at the 15th before the hold).
Repair 1 adds owner items R37 to R44:

- R37 (decided by research, reported; builds R2). For a Bakrid sale male, FMD goes before
  an ET, ET + TT or Black Quarter dose only in the 7 days before his 60 days without FMD
  (Bakrid - 67 to Bakrid - 61). His clostridial dose then waits 7 days after his FMD dose,
  or after the day his FMD is still due and possible before the hold. A lot-only 'Owed
  FMD doses' list on each day before the 60 days (from the day after the last regular FMD
  session; in worm-check months from the 10th unless the hold opens by then) asks his owed
  FMD, so the 2027 lot gets FMD by 17 March and the 2028 lot keeps its 1-5 March FMD, and
  everyone else keeps ET first. Evidence: Wang 2026 (Front Cell Infect Microbiol) measured
  harm from giving FMD and a clostridial vaccine the same day, not from their order; the
  NADCP and CDC rules are separations either way. The register's 7 days are shorter than
  the Telangana V&AH guide's ambiguous '14 days between two subsequent vaccinations'; the
  design fits 14 days if the owner adopts it.
- R38 (decided, the conservative reading of R35; research follow-up). The kids'
  second-dose round lists a kid only 28 days or more after its latest live PPR or goat pox
  dose, either one, so both are given in one handling; given on different days less than
  4 weeks apart they are warned, never refused. Questions: should such a dose count, given
  CDC's 'not counted, repeat it'; should it become a hold; should four-week spacing reach
  the 4-month catch-ups, the herd rounds, quarantine and anthrax? The evidence supports
  the register's one handling: a combined PPR + sheep pox vaccine protected against both
  (Fakri et al. 2015); ICAR 2020 finds no interference either way; a 2021 sheep study saw
  concurrent use dampen goat pox titres, which recovered by day 28; an Ethiopian trial saw
  no seroconversion even to the pox vaccine given alone, so it says nothing on giving them
  together. Revisit only on a monitoring trigger, such as post-vaccination serology.
- R39 (decided, register Q6 and Q17 wording). The second-dose season is judged on the dose
  day by what the dose is: a PPR, goat pox or unnamed dose to a goat whose valid doses of
  it were all given under 6 months, on the kids', booster, owed, record and cadence herd
  lists, owed from 10 October. It never holds a first dose, a round a person declares (the
  farm's outbreak response until herd-vaccines-02), or batch, outbreak or own-duty lists.
  On a record list a camp or outbreak team's dose already given is saved with 'Vaccinated
  anyway'. Follow-up: a bought adult whose only PPR is a juvenile seller dose given years
  ago is held June to September too; is that wanted?
- R40 (built; R33's hardening stays a research follow-up). The FMD-clostridial warning uses
  the rule's whole clostridial set (ET, ET + TT, tetanus, Black Quarter) in both orders: a
  clostridial record shows FMD within 6 days either side, and an FMD record a clostridial
  dose up to 6 days after it. It is judged on the record's dose day, never refuses, and is
  hidden beside a refusal for the same pair.
- R41 (owner decision; built behaviour is the register's values). See H08-GAP.
- R42 (owner decision; built behaviour is the register's June to September block). The IIL
  Raksha PPR label says 'Vaccination should be completed at least one month prior to
  monsoons'; Nizamabad's rains start in June, so a second dose given on 25-31 May is within
  a month of the monsoon. Option: add May to `JUVENILE_SECOND_DOSE_BLOCKED_MONTHS`, at the
  cost of a few May catch-up kids waiting for October.
- R43 (the named residuals of R37, for sign-off). Each still costs a lot male his last
  pre-hold FMD, or delays his ET: (a) an ET, ET + TT or Black Quarter dose actually given in
  his FMD-first week before any list asks his FMD (2028: 28-29 February; 2030: 6-9
  February), given off the lists, or with 'Vaccinated anyway', still holds his FMD (CAL-FMD
  (3) stays a hard rule; the field guide's kids' item 10 says none in that week before his
  FMD); (b) his own ET duty in the week yields his FMD (hand-off to
  ration-steps-and-et-gates); (c) a wound tetanus in the 7 days before his last FMD day
  holds it; (d) a lot male whose ET date falls in that week while his FMD is due gets the
  ET at the first session after FMD + 7: in 2028, 15 March for a 1 March date, 4.5 months
  after a 1 November dose.
- R44 (owner sign-off). A male whose second dose a season row owes, and who is market-ready
  by October, is asked it at the October owed session: the kids' step's market-ready skip
  applies only to its own cohort. The cost is one PPR and one goat pox dose that would not
  have been given; it is never a missed dose.

Full record: [Clinical decisions, KNOWN-GAP](clinical-decisions-2026-12.md#known-gap).

## Further decisions of 18 December 2026

The register also settled questions this page never asked: the litter checks the health-03
hand-off left to the vet (see [Carried over from the earlier
hand-offs](#carried-over-from-the-earlier-hand-offs)), a dose of only one vaccine on a
combined ET + TT duty (health-06), the programme tiers and dose-counting values health-07
planned, the quarantine protocol and the drench-to-vaccine gap health-08 planned, and the
farm's health calendar. Each is recorded here as the decisions above are: what the code
does today, and the answer. The calendar month by month, quarantine protocol v2, the kid
programme and the pregnancy programme are in the register.

| Decision | First affected | Answer |
| --- | --- | --- |
| [LITTER-CHECKS](#litter-checks-kids-litter-checks) | A litters from 15 Mar 2027 | Decided 2026-12-18: fixed rules for the day-28 and weaning checks; toltrazuril withdrawal 116 days |
| [H06-PARTIAL](#h06-partial-one-vaccine-of-a-combined-et-and-tt-dose) | First vaccine shortage | Decided 2026-12-18: give and record the one vaccine in stock; the other becomes a follow-up |
| [H07-TIERS](#h07-tiers-programme-tiers) | health-07 deployment (before 1 Feb 2027) | Decided 2026-12-18: CORE, CONDITIONAL, TRIGGERED and ADVISORY tiers |
| [H07-VALUES](#h07-values-dose-counting-values) | health-07 deployment (before 1 Feb 2027) | Decided 2026-12-18: tolerance 14 days (inactivated) or 7 (live); doses under 14 days apart merge |
| [H08-QUARANTINE](#h08-quarantine-the-quarantine-protocol) | Next purchase batch (target 15 Mar 2027) | Decided 2026-12-18: protocol v2 for new batches, with brucellosis screening and a batch hold |
| [H08-GAP](#h08-gap-drench-to-vaccine-spacing) | 1 Feb 2027 worm check; kids' steps from 10 Feb | Decided 2026-12-18: a soft warning under 7 days either way; 15 days for planning only |
| [CAL-FMD](#cal-fmd-fmd-rounds) | 1 Mar 2027 | Decided 2026-12-18: 1 March and 1 September, template 4/4/6, from 4 months, with deferrals |
| [CAL-ET-HS](#cal-et-hs-the-may-et-round-and-hs) | 1 May 2027; catch-up 24 May 2027 | Decided 2026-12-18: an ET-only round on 1 May from 2 months; HS only where enabled |
| [CAL-GOAT-POX](#cal-goat-pox-goat-pox) | 1 Jan 2027 boosters gone; 15 Dec 2027 | Decided 2026-12-18: adults every 3 years on 15 December; none in any possible pregnancy |
| [CAL-CCPP](#cal-ccpp-the-january-ccpp-round) | 1 Jan 2027 | Decided 2026-12-18: the January CCPP round is removed |
| [CAL-DEWORMING](#cal-deworming-worm-checks-in-place-of-calendar-drenching) | 1 Jan 2027; 1 Feb 2027; drench test 1 Aug 2027 | Decided 2026-12-18: worm checks on 1 February (five pens), 1 June, 1 August and 1 October |
| [CAL-FAMACHA](#cal-famacha-famacha-scoring) | Feb 2027 (14-day pens); 1 Jun 2027 season | Decided 2026-12-18: FAMACHA and the Five Point Check every 14 days, by season and pen |
| [CAL-ECTOPARASITE](#cal-ectoparasite-external-parasites) | 1 Feb 2027 if built; else the interval round continues | Decided 2026-12-18: checks on 1 February and 1 October; treat only infested goats and their pen-mates |
| [CAL-BAKRID](#cal-bakrid-the-bakrid-guard-and-meat-withdrawals) | 1 Mar, 22 Mar, 19 Apr, 24 May 2027 | Decided 2026-12-18: one guard: no vaccine 28 days and no FMD 60 days before Bakrid |

### LITTER-CHECKS. Kids' litter checks

**Current behaviour.** Each kidding puts two litter checks on the board: at 4 weeks a
coccidiosis check (`KID_COCCIDIOSIS_CHECK_DAY` in `backend/app/services/kidding.py`, 28
days) and on weaning day a parasite check. Since kidding-litter-and-colostrum their titles
state the decided rules: at 4 weeks, one pooled sample of the kids' droppings for oocysts, a
kid with watery or bloody scours gets the coccidiosis drug and fluids the same day, and
5,000 or more oocysts per gram without scours (`KID_OPG_RECHECK`) means new bedding and a
recount in 7 days (`KID_OPG_RECOUNT_DAYS`), no drug; at weaning, FAMACHA for every kid and a
pooled sample for worm eggs and coccidia, every kid dewormed at 400 eggs per gram or more
(`KID_WEANING_EPG_TREAT_ALL`), otherwise only the kids at FAMACHA 3 or more. A litter's
confirmed coccidiosis (scours with oocysts in a lab sample, or a post-mortem) is recorded on
its kidding record by a health.manage user (`POST /api/kidding/{id}/coccidiosis`, the
Kidding page's "Coccidiosis confirmed…"), and every kid of 3 weeks to 6 months in its pen
is treated then by the scours rule. Every 4-week check still to come of another litter
kidded within 46 days of it (`COCCIDIOSIS_PROBLEM_WINDOW_DAYS`, the farm's longest kidding
window; the app keeps no window calendar), or within 46 days of the same day a year later,
then gives toltrazuril 20 mg/kg once, without waiting for the sample, to each kid up to 6
weeks and 20 kg not yet given a coccidiosis drug, and names amprolium for a scouring kid
given no toltrazuril (`coccidiosis_check_title`). A litter more than 42 days old on the day
its check is judged (`TOLTRAZURIL_MAX_AGE_DAYS`; `TOLTRAZURIL_MAX_WEIGHT_KG` is the title's
weight limit) keeps the sample rule. The confirmed litter's own check keeps the sample rule
too, unless its kids were under 3 weeks old on the date of the finding
(`KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS`, the pen treatment's floor): then it gives the
toltrazuril as well (`in_coccidiosis_problem_window`, `refresh_coccidiosis_problem_window`).
Since medicine-register a coccidiosis treatment holds the kids by the checked medicines
table (toltrazuril 116 days, amprolium 28 after its 5-day course, recorded once on its
first day), and a record giving toltrazuril, or a coccidiosis treatment naming no
coccidiosis medicine (held `ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS`, as it may have been
toltrazuril), keeps the kids' dung on a marked heap until `TOLTRAZURIL_MANURE_SEPARATE_DAYS`
after the last dose (`manure_heap_until`). A coccidiosis treatment (any spelling holding
coccid, Eimeria or the Telugu word, in the target or the schedule name), or one filed under
any treatment programme, is never saved as 'No medicine was given'. On the anti-coccidial
drench every kid keeps a coccidiosis medicine: a pen record of toltrazuril and amprolium
leaves each kid out of the one she did not get. Both litter checks carry a 'Record a
treatment' link to the health record. Since health-08-worm-checks the kid
pens get a kid-pen count (`kid_pen_worm_count`): from the 15th (`KID_PEN_COUNT_DAY` in
`backend/app/services/cadence.py`) of a month whose next month's kids' round gives a goat
in a kid pen its 4-month vaccines, when the kid pens were last counted more than 75 days
before that 15th, one pooled dung sample per kid pen, and a pen at 400 eggs per gram or more
drenched at least 7 days before the vaccines. There is no per-litter day-100 check.

**Answer.** Decided 2026-12-18: Day-28 coccidiosis and day-60 weaning checks kept with
fixed rules: scours from 3 weeks = coccidiostat at once (toltrazuril to 6 weeks/20 kg,
else amprolium) + fluids, pen treatment on confirmation or 2+ cases; 5,000 OPG without
scours = recount; weaning 400 epg = drench the litter. Toltrazuril withdrawal 116 days;
its manure kept apart 42 days and spread on a plot at most every 3 years. Kid-pen counts
replace the day-100 litter check. Sources: Toltranil label
<https://www.vmd.defra.gov.uk/productinformationDatabase/files/QRD_Documents/QRD-Auth_837433.PDF>.
Building clusters: kidding-litter-and-colostrum, medicine-register, health-08-worm-checks;
the counts of the kid pens built by health-08-worm-checks; the rules of the checks at 4
weeks and at weaning and the problem window's toltrazuril at 4 weeks for each kid of the
window's other litters (the case litter's own check only when its kids were under 3 weeks
old on the finding; none past 6 weeks old) built by kidding-litter-and-colostrum ; the toltrazuril and amprolium withdrawals and the manure note built by
medicine-register. Confidence: medium (low for the 42-day manure horizon). Full record: [Clinical decisions,
LITTER-CHECKS](clinical-decisions-2026-12.md#litter-checks).

### H06-PARTIAL. One vaccine of a combined ET and TT dose

**Current behaviour.** Built by quarantine-v2 (round A). The pre-kidding ET + TT duties
close only with a dose of both vaccines: a record linked to one of them with only one
vaccine ticked is refused (`confirmed_schedule_components` in
`backend/app/services/health.py`). A dose of one vaccine is recorded on its own, unlinked,
and the duty stays open (the field guide's "Only one of the two vaccines was given"). A
quarantine ET + TT step (dose 1 on day 4, the day-25 booster and their catch-ups) takes a
record of one of the two: the record confirms that one alone, closes the step, and lists
the goats it recorded on a follow-up for the other from the next day
(`quarantine_tt_follow_up` or `quarantine_et_follow_up`). It counts for that vaccine and no
other: a record of one vaccine whose product gives or names the other (the combined
ET + TT vial) or whose disease target names it is refused before any write
(`one_vaccine_record_refusal` in `backend/app/services/health.py`), so a tetanus-only dose
never counts as ET dose 1 and never closes the ET follow-up. A follow-up closes itself once
every goat it lists has had its vaccine since, or has left the quarantine pen
(`settle_goat_list_steps` in `backend/app/services/quarantine_steps.py`), and the release
closes a tetanus follow-up still open. The ET follow-up is the only duty for the ET dose
the record left out, her dose 1 or, once her first ET dose since arrival is 14 or more
days old, her booster (`et_follow_up_item` in `backend/app/services/quarantine_plan.py`):
no ET + TT catch-up lists her for it, so a tetanus-only booster is never followed by a
second tetanus dose. FMD waits 7 days after an ET, ET + TT, tetanus or
Black Quarter dose, and for an ET-containing dose listed for her (an ET follow-up, or an
ET + TT step still owed), but never for a tetanus follow-up (`FMD_SPACING_EXEMPT_STEP_KEYS`
in `backend/app/models/helpers.py`): with tetanus out of stock the batch still gets FMD
dose 1 on day 11. While an ET-containing dose of hers is overdue no FMD catch-up is
booked; when her quiet period or the Bakrid guard comes before any day her FMD could be
given in quarantine, her FMD is owed after release.
Since kidding-litter-and-colostrum a kidding stores the dam's ET and tetanus status
(`dam_vaccine_facts` in `backend/app/services/kidding.py`), and when a pre-kidding ET + TT
duty was still open at kidding while an ET-only dose boosted her ET in her window but no
tetanus was given there, she owes a tetanus dose ("Tetanus (TT) after kidding") at the first
1st/15th session from kidding + 14; a dose of the vaccine recorded any other way closes it.
An ET dose without tetanus recorded for her any other way (unlinked: the duty's own form
refuses a dose of one vaccine) that answers her "ET + TT after kidding" closes it and
leaves her the same tetanus duty at the session on or after the later of the duty's date
and the dose's (`close_answered_kidding_doses`), unless her tetanus was BOOSTED at the
kidding (`dam_tt_status`; a lone in-window tetanus dose is a course still owing its second
dose) or she has had a tetanus-containing dose since the kidding. Since
herd-round-deferrals-and-spacing no list gives her a vaccine from EKD-14 to kidding + 14:
the one deferral rule leaves her out (QUIET_PERIOD) and the dose is owed at the first 1st or
15th from kidding + 14.

**Answer.** Decided 2026-12-18: With one vaccine of ET+TT in stock, give and record that
one; the missing one becomes a follow-up (TT open to EKD-14, then kidding + 14). No
generic ET booster; no vaccine EKD-14 to kidding + 14; quarantine release needs ET only.
Farm policy: ET+TT vial for every ET dose. Sources: NSA/MSD Heptavac guide
<https://nationalsheep.org.uk/assets/documents/heptavac-p-out-of-stock-guide.pdf>.
Building clusters: pregnancy-et-planner, quarantine-v2, herd-round-deferrals-and-spacing,
kidding-litter-and-colostrum; at kidding, the dam's ET and tetanus status and the tetanus
owed after kidding when her dose before kidding gave ET only built by
kidding-litter-and-colostrum, and the tetanus she owes after an ET-only answer to her
"ET + TT after kidding", with its BOOSTED exemption, built by kidding-litter-and-colostrum;
no vaccine from EKD-14 to kidding + 14 on any list built by herd-round-deferrals-and-spacing.
Confidence: medium. Full record: [Clinical decisions,
H06-PARTIAL](clinical-decisions-2026-12.md#h06-partial).

### H07-TIERS. Programme tiers

**Current behaviour.** Since health-07 every seeded programme has a tier (the
template's `programme_tier`, the checked templates table): CORE ones are due by age and
interval, and only they show OVERDUE on an animal's schedule page
(`schedule_standing` in `backend/app/services/health.py`); a CONDITIONAL, TRIGGERED or
ADVISORY one shows "not needed" (NOT_APPLICABLE) until a dose is recorded, then done, or
upcoming once its next date has passed. The kids' course is the CORE programmes with a
first-dose age (FMD, PPR, Goat Pox and ET), as `load_course` in
`backend/app/services/young_stock.py` builds it. No farm switch turns a CONDITIONAL
programme on yet: the worm checks and the May ET round come on every farm, and no round
asks for HS (the checked gates table); and no duty asks for tetanus after a wound, surgery or a hard kidding
(herd-vaccines-02-conditional builds both).

**Answer.** Decided 2026-12-18: CORE: FMD, PPR, ET, Goat Pox, ET + TT pre-kidding.
CONDITIONAL: HS, CCPP, Anthrax (AHD list or confirmed case within 5 km). TRIGGERED:
Tetanus (after wounds, surgery or hard kidding if the last dose is over 6 months old),
Deworming, coccidiostat. ADVISORY: Black Quarter, Johne's. Sources: DAHD Annual Report
2025-26 Annex XI
<https://www.dahd.gov.in/static/uploads/2026/04/29232c53442fadce97015a62fd715e74.pdf>.
Building clusters: health-07, herd-vaccines-02-conditional; the four tiers on the
templates and the schedule page built by health-07. Confidence: medium. Full record:
[Clinical decisions, H07-TIERS](clinical-decisions-2026-12.md#h07-tiers).

### H07-VALUES. Dose-counting values

**Current behaviour.** Since health-07 one counting rule (`backend/app/services/vaccine_course.py`)
decides an animal's schedule page: a dose counts from `VALID_DOSE_EARLY_DAYS` (14) days
before the programme's first-dose age, 7 for a live vaccine (`VALID_DOSE_EARLY_DAYS_LIVE`);
below that only an early course's primary counts (an inactivated programme with a booster,
a dated booster 14 to 42 days later, `BOOSTER_DATE_MAX_DAYS`; for ET only for a kid whose
dam was not protected or is not recorded), with the later doses of that course; doses less
than `BOOSTER_COUNT_MIN_DAYS` (14) apart are one dose, the earliest, and a dose 14 or more
days after the earliest completes the course. A dose given too young that does not count
is flagged on its row. Since hfu-08 the kids' course and its booster rounds (`_valid_dose`
and `course_unboosted` in `backend/app/services/young_stock.py`) and the herd rounds'
credit (`_recent_dose_conditions` in `backend/app/services/health_rounds.py`) read the same
rule: the 14 / 7-day window, the early course with its dam condition, doses less than 14
days apart as one dose, and a dose 14 or more days after the first as the booster. The
kids' course counts a dose below the window exactly when the schedule page counts it
(`with_early_courses`, over the schedule's own `counted_schedule_doses`), so the rounds and
the page never disagree about an early course. Before,
they treated any second dose as the booster, however soon after the first. The Deworming
template starts at 2 months with no repeat; HS's booster is 4 weeks;
the Anti-coccidial drench is a TREATMENT for 1 to 6 months (`max_age_months` 6); and the
no-albendazole mark (`NO_ALBENDAZOLE_BEFORE_GESTATION_DAY` in
`backend/app/services/health_rounds.py`, 45) goes on a doe below that gestation day and
on every female of 6 months or older in BREEDING, naming fenbendazole with the farm's
second dewormer in its place. Since medicine-register the farm rule itself is enforced: an
albendazole dose for a female of `NO_ALBENDAZOLE_FEMALES_FROM_MONTHS` or older, of unknown
age, pregnant or in quarantine is cautioned (`ALBENDAZOLE_FEMALE`) until it is left out for
her or answered 'Given anyway'; the mark stays as its backstop.

**Answer.** Decided 2026-12-18: Shared counting helper: tolerance 14 (inactivated) / 7
(live); doses under 14 days apart merge; a second dose 14+ days later completes the
course; below-window doses count only for inactivated courses with a 14-42-day dated
booster (ET only for unprotected-dam kids). Drench TREATMENT 1-6 months; Deworming from 2
months, no repeat; HS booster 4 weeks; NO_ALBENDAZOLE_BEFORE_GESTATION_DAY 45 also on
BREEDING females. Sources: IVRI 2025
<https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf>. Building clusters:
health-07, hfu-08, medicine-register; the shared counting rule on the schedule page, the
live tolerance in the kids' course, the template values and the mark against albendazole
on BREEDING females built by health-07; the same rule in the kids' and booster rounds and the herd rounds' credit built by hfu-08;
the farm rule of no albendazole for females built by medicine-register. Confidence: medium. Full record: [Clinical decisions,
H07-VALUES](clinical-decisions-2026-12.md#h07-values).

### H08-QUARANTINE. The quarantine protocol

**Current behaviour.** Built by quarantine-v2 (round A). Every purchase batch follows
one 45-day protocol, v2 (`QUARANTINE_STEPS` in `backend/app/models/helpers.py`, the checked
quarantine-protocol table above): an arrival check of every goat, one pooled dung sample
and three rest days on stover on day 1; the four-drug drench by mouth (fenbendazole,
levamisole, ivermectin and closantel, one after another) and ET + TT dose 1 on day 4; liver
tonic on days 5 to 9; PPR, Goat Pox and FMD dose 1 on day 11; each drenched goat's own dung
count on day 18; the ET + TT booster on day 25; a vet visit on day 30 for a batch holding
females or bought as breeding sires; the FMD booster on day 39; HS on days 18 and 39 only
for a batch bought with the farm's HS switch on; and the release of the whole batch on day
45, after a footbath. Days 1 to 3 count from the purchase date and day 4 on from the batch's
protocol anchor (`protocol_anchor_date`, up to 3 days later for a late load). A goat a step
leaves out (not drinking, not fit, too young, or deferred by the one deferral rule) is
booked on a catch-up step on a later handling day (`QUARANTINE_HANDLING_DAYS` in
`backend/app/models/helpers.py`: days 11, 18, 25, 30, 32, 39 and 53, then every 7 days) by
`ensure_catch_ups` in `backend/app/services/quarantine_plan.py`, and a dose no handling day
can give is put to the vet. A movement restriction or disease hold on an animal still in
quarantine, or a step still open, blocks the release (`_guard_quarantine_release` in
`backend/app/services/tasks.py`); the batch as a whole has no hold yet. Rounds B to E of
quarantine-v2 add the results and their chains (the arrival, dung and count results, the
fluke drench and re-drench, the day-30 brucellosis test and scan), the release, ward and
batch holds, the pre-purchase checks and the Q14 gate, and the abortion and crew items.

Round B's repair (quarantine-v2 round B, repair 1) built these readings; each is for the
owner's sign-off, and none is a value the app invented:

- Oxyclozanide, an owner decision (a register conflict). Built per the register: when a
  pre-drench pooled count found amphistome eggs, the re-drench and its catch-ups give
  oxyclozanide 15 mg/kg in place of closantel, never both (two salicylanilides at once is the
  toxicity the 21-day salicylanilide spacing prevents), and the worker card says only that.
  Against it: Swan 1999 finds oxyclozanide 'poorly active against Haemonchus spp.' while
  closantel is 'highly effective against both immature and mature stages of Haemonchus
  contortus', so the swap gives no cover against barber's pole worm; DAHD SVTG calls adult
  amphistomes 'almost non-pathogenic' and doses oxyclozanide at 20 mg/kg. Options: (a) keep
  closantel on every strongyle re-drench and leave amphistomes to the heap rule; (b) the
  register's swap (built); (c) the dose, 15 mg/kg (EMA/VMD sheep) or 20 mg/kg (DAHD).
- The presumptive fluke drench (conservative reading). A batch drenched with no live pooled
  baseline taken before its first drench gets the fluke drench (triclabendazole, day 18 or
  later) anyway; the owner may skip it with a reason. The register is silent on a missed
  baseline. The pooled sample counts only until the first drench.
- Orchitis (the stricter reading, adopted). A hard, swollen or uneven testicle (males only)
  opens a brucellosis suspect case that closes negative only on two negative serum tests 30 or
  more days apart, the later one an iELISA or CFT (R43's 'confirm'; WOAH 3.1.4), and the vet's
  referenced clearance of the finding is needed before the release. The second test falls on
  day 31 or later, one more blood draw.
- Brucellosis readings (conservative). An INCONCLUSIVE RBPT counts as a reactor, and an
  INCONCLUSIVE confirmation restarts the negative pair; on one serum the iELISA or CFT decides
  over the RBPT (the release text: 'RBPT+ with iELISA negative twice 30+ days apart'); a goat
  already cleared as a false-positive reactor needs one negative confirmation for a later
  reactor RBPT, where the release text would ask none.
- Weights. A quarantine goat's weight 3 times or a third of her reference is refused until she
  is weighed again and it is confirmed (`WEIGHT_PLAUSIBILITY_FACTOR` in
  `backend/app/models/species.py`, 3: MSD's lowest day-4 safety index, flukicides 3 to 6). Her
  reference is her earlier weight, else the batch average, else the ILRI Osmanabadi
  weight-for-age (`OSMANABADI_WEIGHT_FOR_AGE_KG`: 1.84 kg at birth, 7.69 kg at 3 months,
  14.08 kg at 6 months, 18.62 kg at 12 months; adults 32 kg female and 34 kg male at 24
  months). A wrong weight within 3 times (20 for 14 kg) still passes, and herd goats keep the
  150 kg cap alone (a follow-up).
- Lawful slaughter (PCA (Slaughter House) Rules 2001 r. 3(2)). A slaughter-only or meat-only
  goat never leaves for slaughter pregnant, with a kid under 3 months, or under 3 months old;
  a doe nursing at arrival counts as having a kid under 3 months until 3 months after the
  arrival check (her recorded kids count by their own birth dates as well); a possibly
  pregnant or unknown-age goat leaves for slaughter,
  or is sold for meat, only with the vet's certificate reference (r. 3(2)(iv)).
- Treatment evidence. Mange takes the vet's ivermectin injection only (R59; DAHD SVTG 4.14's
  moxidectin 2.5 mg/kg SC twice 4 weeks apart and MSD's two doses 7 days apart are owner
  options); the skin repeat comes 14 or more days after the dose it repeats (R58 (2); labels
  allow 10 to 14 days for permethrin, 1 to 2 weeks for amitraz: the owner's leave-out covers a
  vet who used the label day); tick fever accepts oxytetracycline (DAHD SVTG 4.2) and must
  match the organism a smear names (Anaplasma: oxytetracycline or imidocarb; Babesia:
  diminazene or imidocarb; Theileria: buparvaquone). The ivermectin injection's withdrawal
  (28 days in the register, 56 days in Langston University's meat-goat table for extra-label
  Ivomec 1% at 0.3 mg/kg SC) is a medicine-register follow-up.
- Late after-re-drench counts (research follow-up, not built). A positive count 18 or more
  days after her re-drench still places the lifetime meat-only bar; SDSU puts the
  post-treatment count at 14 to 17 days.

Round B's second repair built these readings, for the owner's sign-off in the same way:

- Brucellosis exits (conservative reading of R40 (1) to (4)). A goat whose brucellosis case is
  open (a reactor or a suspect awaiting her confirmation), in quarantine or in the herd pens, is
  never sold live; while it is open she leaves as a confirmed positive does, to a licensed
  slaughterhouse with the DVO's or slaughterhouse's reference, or put down. A meat-only goat's
  sale out of quarantine (R35) also waits for her own brucellosis result at the lab, any
  brucellosis test still asked of her (the day-30 visit, a confirmation, the cohort retest 30
  days after a reactor left), and, while she is in the brucellosis cohort, a case open on a goat
  of her arrival group ('until then the cohort's females 6m+ and breeding males stay held').
- The arrival re-take (R2 (1) read strictly). Only a goat at 40.0 °C or more whose only sign is
  fast breathing is taken again once cool; a feverish goat with no sign, or another sign, keeps
  her fever (the vet within 24 hours and a blood smear), and a re-take sent for her is refused.

Round B's third repair built these readings, for the owner's sign-off in the same way:

- Pale for the smear (R61, pa-02 (6)). An arrival scored FAMACHA 4 or 5 (`PALE_FAMACHA_MIN` in
  `backend/app/models/quarantine_results.py`, 4: the card's anaemic scores, the register's own
  fitness band) gets the blood smear for tick fever whether or not the pale-eyelids box is
  ticked; FAMACHA 3 alone does not.
- The fluke baseline (R4, R16 (2), conservative reading). The day-1 pooled sample counts as the
  batch's liver fluke baseline only when its sedimentation counted the Fasciola eggs (0 when none
  were seen). A pooled count without sedimentation, or with the Fasciola eggs left blank, says
  nothing about fluke, so the drenched batch gets the presumptive fluke drench as when no
  baseline was taken (owner-skippable); amphistome eggs on the sedimentation still swap
  oxyclozanide for closantel.
- The cohort and a confirmed positive (R40 (2) and (4)). A confirmed brucellosis positive still
  in the quarantine pen holds the meat-only sale of her arrival group's cohort, as an open case
  does; once she has left, the cohort retest 30 or more days later holds it until negative.
- The movement-restriction fence (I15). Only a slaughter-only goat's referenced cull to a
  licensed slaughterhouse passes a movement restriction or a recorded scheduled-disease
  suspicion; a goat whose brucellosis case is only open stays on the farm until the authorised
  clearance, or is put down on the vet's order.
- Kids of a Johne's positive (R45 (4)). Kids born in the quarantine ward to a Johne's positive
  dam are meat only from birth, whether they are born before or after her result.

Round B's fourth repair built these readings, for the owner's sign-off in the same way:

- Kids beside a Johne's positive (OD-19 parts 5 and 6, R34 (4), R45 (4), read to the letter).
  Every kid born in the quarantine ward before a confirmed Johne's positive left it is meat only,
  a pen-mate's kid too, not only her own; so are an unconfirmed reactor's own kids, wherever they
  are born since her purchase, and the ward-born kids of any other slaughter-only dam. The kids of
  a reactor's pen-mates are not barred. The narrower option is her own kids only.
- A Johne's test still open (OD-19 parts 2, 3 and 5). No goat is sold, out of quarantine or from
  the herd, while a Johne's result of hers is at the lab, the owner's pool that names her
  included, or a Johne's retest asks her. The register is silent on a positive ELISA when the
  day-1 dung was kept frozen ('test not available'): built on the conservative reading, her
  stored sample is tested and she stays in quarantine until it is read. A negative owner's pool
  counts as each of its goats' negative PCR, so a positive ELISA then takes both tests again.
- Seen late in pregnancy at arrival (Q14, days 4 and 11, P2 (8)). A doe the vet marks visibly
  late pregnant, with no pregnancy recorded, counts as day 100 or later: levamisole and the
  tick-fever drugs are marked for her, PPR leaves her out and only spot treatment is given for
  ticks, until a pregnancy record, an empty scan, a kidding or a loss settles it, and never for
  more than 113 days after the check (the longest pregnancy and its 13 quiet days, less the 100).
  The vet is asked to record her as bought in kid.
- Mange and the shed (R58, pa-02 (3), OD-3). The signs of mange (itchy, crusted skin) at the
  arrival check give the whole shed its skin treatment and repeat, before the scraping is read; a
  negative scraping does not withdraw them. A first positive scraping asks for them too, unless
  the shed was already treated for her signs. Her own ivermectin course goes on beside it.
- The shed's treatment and the release (R57, R58 (3)). While the shed's skin treatment or its
  repeat is open no batch in the shed is released, one with no parasite of its own included, since
  every goat there from the first treatment day needs both.
- The missed fluke baseline (R4, R16 (2)). A day-1 pooled sample nobody answered counts as missed
  from 14 days after the batch's first drench (`BASELINE_DECIDED_AFTER_DAYS` in
  `backend/app/services/quarantine_drench_chains.py`), and the presumptive fluke drench is then
  due. The owner's skip of a fluke drench covers only the cause that drench named: fluke eggs the
  lab reports later book it again, whatever date the slip carries.
- A re-drench on the day of the count (R8 (2), R18 (2)). The four drugs given on the failing
  count's own day are that goat's re-drench when she had her quarantine drench before; the record
  does not say which came first that day, the dung or the drench.
- A cleared sire (the day-45 row, R44). A bought male kept as a sire may be bred on a reactor's
  case closed by two negative iELISA or CFT results 30 or more days apart, with no negative RBPT.

Round B's fifth repair built these readings, for the owner's sign-off in the same way. The first
two differ from the register:

- A reactor beside a confirmed case (a register contradiction; built). The register clears any
  RBPT reactor on two negative iELISAs 30 or more days apart. WOAH Manual 3.1.4, Table 1 note (c):
  'In infected herds/flocks, a positive result to any serological test may be considered as
  confirmation of a clinical case' (the link is beside the switch in the code). So a
  reactor that shared the quarantine shed with a goat the LABORATORY confirmed positive (iELISA, CFT
  or culture) is treated as positive and lost for breeding; every other reactor keeps the register's
  rule, and a goat that reacts after her own clean retest is judged alone. One switch turns it off
  (`REACTOR_BESIDE_A_CONFIRMED_CASE_IS_POSITIVE` in `backend/app/services/brucellosis_case.py`).
- Later rounds after a confirmed case (a register contradiction; not built). WOAH Code 8.4.10 asks
  for two clean rounds of the sexually mature herd, the first 3 months or more after the last case
  left, the second 6 to 12 months later; the register asks for one test. Follow-up cluster
  'brucellosis-herd-rounds'.
- Tested before breeding (wider than R44). Every goat of a purchase batch, does included, is bred
  only after a negative brucellosis test since the purchase (DAHD SVTG 3.16: 'the breeding stock
  including breeding males for Brucella-negativity for use in natural service'). A goat entered as
  'already on the farm' stays outside. The owner alone may record a mating that already happened with
  an untested goat: it changes no bar, and both are then tested.
- Exposure (narrows and widens R40). Who waits for whom, and who is retested, follows the days two
  goats shared the shed, not the purchase date: another load's goats that shared it count, and a goat
  of the same load that left before does not. This replaces 'arrival group' in the exits of the
  repairs above.
- Young goats beside a confirmed case (R40 (4) is silent). A kid born in the shed, or a herd kid
  isolated there, that shared it with a confirmed brucellosis goat is too young for the retest 30 days
  later. It is bled at 6 months, wherever it is then, and is neither bred nor sold alive from that day
  until the test is negative. Sold for meat before 6 months, it waits for nothing.
- An unreadable CFT or iELISA is no result (WOAH Manual 3.1.4: the test needs its anti-complementary
  control; the register is silent). It is taken again.
- Repeat treatments (R58, R59). The 14 days between two skin or mange treatments run from the last
  dose that worked, with no tolerance (DAHD SVTG 4.14: 'repeated after 14-day interval for 2-4
  occasions'). A dose whose tick recheck failed never counts. On a repeat the test dip is done on
  the due day and the rest the next day, since a dip the day before falls on day 13. MSD allows
  permethrin for mange from day 10; not built.
- A second load found with parasites. Its goats are treated at once; goats already in the shed get
  two more treatments after it came, never within 14 days of an earlier one.
- The re-drench (R18, Q18). It waits until 21 days after the last closantel or oxyclozanide, so a
  batch drenched on day 6 is re-drenched on day 27. A goat whose first four drugs are under 14 days
  old is left out of the group's re-drench, and her own count decides: narrower than the register's
  'the batch'.
- The presumptive fluke drench and Bakrid (CAL-BAKRID). With no fluke eggs on record a Bakrid male is
  left out of the drench given to be safe (triclabendazole's 84-day hold would cost him Bakrid); with
  eggs found he is treated and misses it.
- Her stage in pregnancy (Q14). A scan in quarantine replaces a seller's or an estimated date. A
  difference of 8 days or less is measurement error (`SCAN_TOLERANCE` in
  `backend/app/services/quarantine_pregnancy.py`; fetal ageing in 14 does, PMC13808480: error 4.4 to
  7.7 days) and moves nothing; a
  scan more than 8 days earlier changes nothing until it is confirmed. The 8 days are the one new
  number of this repair.
- Seen late in pregnancy at arrival (replaces the fourth repair's reading). The vet's look counts
  whatever stage the seller gave, until an empty scan, a kidding or a loss since, a stage the vet or a
  scan gave, or the vet's own cleared look ends it. A Done or the seller's word never does.
- Culls. A goat whose sale is refused can be culled only to a licensed slaughterhouse with its
  reference, or recorded dead or put down, whether or not a price is typed.
- Who may skip (narrows R38 (2)). A brucellosis or Johne's test, a clearance, the home-herd test and
  the reports to the veterinary officer are never skipped, by anyone. The home-herd test blocks no
  sale; a sample at the laboratory does.
- A scouring bought goat of unknown age is shown to the vet as well, because the register's rule
  (kids of 3 weeks to 6 months) depends on her age.
- A missed day-1 footbath is asked for the next morning. The register gives no day.
- A Johne's suspect (OD-19 part 3). A goat with a positive ELISA whose PCR and both repeats were
  negative is shown as a suspect and has both tests again 6 months after her release.
- Not built here, for the owner: a Done after a single short-acting oxytetracycline dose is accepted
  (the record cannot say 'long-acting'; the duty now says one long-acting dose, or one dose daily for 3
  to 5 days); scours, ticks, orf or mange found after the arrival check have no form of their own yet.

Round B's sixth repair built these readings, for the owner's sign-off in the same way. The one new
number is the week in the first:

- One repeat for the shed (R58 (2)). Goats first treated for ticks, lice or mange within a week of
  each other are one round (`ROUND_SPREAD` in `backend/app/services/quarantine_wants.py`, 7 days):
  they are treated again together, 14 days after the last of them, so each goat's second is due 14 to
  21 days after her first. A goat first treated later (left out of the first treatment, put off, or
  treated again after a corrected record) has her second 14 days after her own first, and never moves
  the others'. The register gives 14 or more days and no upper bound. Sources for lice (the links are
  beside the constant in the code): Oklahoma State University Extension, 'a second treatment must be
  made 2 to 3 weeks afterward to kill the newly emerging nymphs'; MSD, 'Treating again 2 weeks after
  initial treatment is often necessary'.
- A goat left out of the shed's first treatment (R58 (3), every goat twice). The leave-out answers that
  treatment only. The repeat asks about her again, says when and why she was left out, and its form
  starts without her tick; whoever still wants her left out says so there too. The other option is to
  leave her out of the whole course after one word, which loses a kid that has grown past the label's
  age by then.
- A drench whose day has passed (R11, I5: 'while a drench is owed'). A fluke drench or a re-drench not
  given yet holds PPR, goat pox, FMD, HS and CCPP until 7 days after it is given, however late it is,
  and so does the fluke drench given only to be safe; the owner's skip of that duty ends the wait. A
  goat only her last closantel keeps off the shed's re-drench waits for the day of her own (21 days
  after that dose). A failing count read after a vaccine was given still asks its drench at once.

Round B's seventh repair built these readings, for the owner's sign-off in the same way. It brings no
new number:

- The dip the ticks survived, in quarantine (R60, and the re-treat of medicine-fu-01). When a recheck
  finds that the drug failed, the shed's own skin treatment is asked again that day, with the farm's next
  drug, by that one duty. The failed dose never counts, so a first treatment is followed by a second 14
  days after the one that worked; a treatment is never asked again within 14 days of a dose that worked.
- What one recheck speaks for. The five goats counted stand for the whole treatment: the goats test-dipped the
  day before and a second set dipped the next day are treated again with them, unless a recheck of their own
  judged them (one day apart, the register of tick checks' own rule: `TICK_CHECK_SAME_TREATMENT_DAYS` in
  `backend/app/models/medicine_reference.py`). A goat dipped on another day keeps her own days.
- Who is treated again. The goats of the failed treatment, and those that came into the shed since and had
  none. A goat left out of it stays out, and the shed's repeat asks about her with the reason. Goats that left
  the shed since are treated again in their pen; when all of them are in a late-pregnant or kidding pen
  (spot treatment only), by their batch.
- A new load's parasites and a goat left out. While the shed has not been dipped yet, the new load
  joins that dip and she stays out of it; once it has been, the new finding asks about her at once and says she was
  left out. A goat put off to a day (fever, a weak day) is not asked before that day by any finding.
- A leave-out put right. Whoever may leave a goat out may take her back, from today at the earliest: the
  shed's skin treatment by a manager, mange and tick fever by the owner. A goat given the mange injection
  although she was left out has begun her course, and her second is asked 14 days later: one injection
  leaves the eggs.
- A mange injection still to come (H08-GAP: 'ivermectin injections count'). An ivermectin injection holds
  PPR, goat pox, FMD, HS and CCPP for 7 days after it is given, as a drench does. One that is only due does
  not hold them: the day-11 vaccines go first, 4 days before a mange goat's day-15 injection, since waiting
  would leave her without PPR until day 25. The form then shows the soft warning, which never blocks.
- The second blood of a swollen testicle (R43). The RBPT and an iELISA or CFT on the same serum: one of
  the two is required, not offered. An RBPT read beside the pen may be saved alone, and the case then
  asks the iELISA or CFT the same day.

**Answer.** Decided 2026-12-18: Protocol v2 for new batches (day list in
quarantine_protocol): day-30 RBPT for females 6 months+ and breeding males with iELISA
confirmation, test-and-remove, retest after 30 days; abortion = suspected brucellosis; a
batch hold (PPR 42, pox 45, CCPP 45, FMD 28, undiagnosed 42, other 14 days after the last
case) that survives the cases' death and per-goat release, cleared by two people; no
vaccine during a hold. Sources: DAHD SVTG
<https://cdnbbsr.s3waas.gov.in/s369dafe8b58066478aea48f3d0f384820/uploads/2025/10/20251023603218404.pdf>;
WOAH Code PPR
<https://www.woah.org/fileadmin/Home/eng/Health_standards/tahc/current/en_chapitre_ppr.htm>.
Building clusters: quarantine-v2, herd-vaccines-02-conditional. Confidence: medium (high
for screening and the batch hold; medium for hold lengths). Full record: [Clinical
decisions, H08-QUARANTINE](clinical-decisions-2026-12.md#h08-quarantine).

### H08-GAP. Drench to vaccine spacing

**Current behaviour.** Built by quarantine-v2 (round A) for the quarantine pen (below).
Since health-08-worm-checks a review warns, and never refuses, when
a drench and a PPR, Goat Pox, FMD, HS or CCPP dose of the same goat are less than
`DEWORM_VACCINE_WARN_DAYS` (7) days apart, in either order (`drench_vaccine_gaps` in
`backend/app/services/health_rounds.py`): a herd round's, a batch duty's or a pen-set
review marks each listed goat with the nearest record of the other kind, before or after
its date, and a one-animal record asks `GET /api/health/events/drench-gap-check` before it
is saved. A drench is any DEWORMING record and a record of any type whose product names
ivermectin, doramectin or moxidectin (a mange injection); ET, TT and the pre-kidding
ET + TT are not spaced. The worm checks are drenched by the 5th (kid pens by the 3rd), at
least `DEWORM_TO_VACCINE_PLAN_DAYS` (15) before the next whole-herd round of those
vaccines. In batch quarantine the 7 days are a rule, not a warning: the one deferral rule
leaves a goat out of PPR, Goat Pox, FMD, HS and CCPP within 7 days either side of her
quarantine drench, or while it is owed (QUARANTINE_DRENCH_SPACING: owed 7 days after the
drench, before a drench that lists her in the next 6 days 7 days after its due date, or
after the day it is given when that day has passed, and while it is owed once it is given), so the day-11 vaccines come 7 days after the day-4
drench and a goat drenched late is vaccinated on a later handling day. Since
dated-repeats-and-young-stock-guards the kids' rounds of FMD, PPR and Goat Pox (the 4-month,
booster-and-repeat and second-dose steps) come on `KIDS_ROUND_GIVE_FROM_DAY` (the 10th) of
a worm-check month (`KIDS_ROUND_GIVE_FROM_MONTHS`: February, June, August and October)
and ask what is due by the 8th (the window stays counted from the 1st); the ET steps stay
on the 1st (`give_from_day` in `backend/app/services/young_stock.py`). The 10th is 7 days
after the kid pens' drench (the 3rd), which meets the 7-day soft rule for them, but 5 days
after the other pens' (the 5th): an older goat on such a list drenched on the 4th or 5th
shows the soft warning (owner item R41 below; the Telangana V&AH guide allows the 4th to
28th day after deworming, ICAR-IVRI 7 to 14 days and ICAR-CIRG 15 or more).
`DEWORM_TO_VACCINE_PLAN_DAYS` (15) is for planning the whole-herd rounds.

**Owner item R41 (repair 1, built behaviour = the register's values, the recommended
option).** The kids' FMD, PPR and goat pox steps on the 10th of February, June, August and
October are 7 days after the kid pens' drench but 5 days after the other pens': an older
goat on that list drenched on the 4th or 5th shows the soft warning. Options from the
register's own numbers: drench a pen by the 3rd when it holds a goat on that month's 10th
list, or give the members outside the kid pens from the 12th.

**Answer.** Decided 2026-12-18: Plan 15 days from drench to PPR, pox, FMD, HS or CCPP
where it costs no protection (worm-check drenches by the 5th; kids' live/FMD steps from
the 10th); quarantine keeps 7 days; soft warning under 7 days in either order (ivermectin
injections count); no warning for clostridial toxoids; never a block. Sources: ICAR-CIRG
calendar <https://www.cirg.res.in/assets/downloads/hcalender.pdf>. Building clusters:
health-08-worm-checks, dated-repeats-and-young-stock-guards. Confidence: medium. Full
record: [Clinical decisions, H08-GAP](clinical-decisions-2026-12.md#h08-gap). The soft
warning in either order and the worm checks' drench-by days built by health-08-worm-checks;
the kids' FMD, PPR and Goat Pox steps from the 10th built by
dated-repeats-and-young-stock-guards.

### CAL-FMD. FMD rounds

**Current behaviour.** FMD rounds come on 1 March and 1 September (`_CALENDAR_ROUNDS` in
`backend/app/services/cadence.py`, read since herd-vaccines-01-cadence from
`WHOLE_HERD_SERIES` in `backend/app/services/herd_series.py`, each round declaring FMD as
its one component) for animals from 4 months, and the FMD template is 4 /
4 / 6 since health-07 (the checked tables). Since herd-round-deferrals-and-spacing the one
deferral rule (`deferral_for` in `backend/app/services/vaccine_deferrals.py`) leaves out of
every FMD list a goat within `FMD_CLOSTRIDIAL_SPACING_DAYS` (7) of an ET, ET + TT, tetanus or
Black Quarter dose or of a list still asking her for one, a doe in early pregnancy (the herd
lists) or in her quiet period, a goat marked not fit with a fever or illness, a male ready
for sale (`fmd_sale_stock_clause` in `backend/app/services/dashboard.py`: MALE_KIDS, 8 months
or older, 24 kg or more, not kept as a sire), for 60 days after the first list since his
last FMD dose that left him out, on every herd, kids', booster and owed list, and the
Bakrid lot from 60 days before Bakrid; each dose is owed and asked again by the owed-dose
round of the first 1st or 15th once its reason has passed. A weigh-in under 24 kg or a
withdrawal does not end the sale male's hold, unless the withdrawal runs 59 or more days
past the day, so no sale can fall within the 60 days. Since medicine-register a meat sale or cull within
`FMD_BLEMISH_SALE_CAUTION_DAYS` of a live FMD dose (a seller's dose and a registered FMD
vaccine included) shows a carcass-blemish caution in the status dialog and starts the
sale's notes with it; the sale goes ahead. On a vaccination the dose day moves only the sale
hold, the Bakrid caution, the carcass-blemish caution and the day its deferrals are judged:
its dose counts, its round credit and its next due date read the record's date. Since
dated-repeats-and-young-stock-guards, on the kids' and booster lists an ET or tetanus dose
given that month, or one listed for the kid, holds its FMD to next month's kids' round day
(register Q6), once per FMD dose; and the other order is a warning only: an ET, tetanus or
Black Quarter record shows, before it is saved, a goat's FMD dose less than 7 days from its
dose day, either side, and an FMD record a clostridial dose 1 to 6 days after it
(`spacing_doses_near` in `backend/app/services/health_rounds.py`: `fmd_doses_near` and
`clostridial_doses_after`, read from the record's own programmes by the evidence rule on its
dose day; never refused, owner research items R33 and R40, the register's 7 days read either
way round). Since its repair 1 (owner research item R37, building R2) a Bakrid sale male
turns the order round only in the week before his 60 days without FMD (from
`fmd_first_from`, Bakrid - 67, to Bakrid - 61): his FMD goes first, and his ET, ET + TT,
tetanus or Black Quarter dose waits 7 days after his FMD dose or after the day his FMD is
still due and possible before the hold (`clostridial_first_reaches` and `fmd_first_holds`
in `backend/app/services/vaccine_deferrals.py`, one pair of predicates for both sides); a
month-later spacing never pushes his FMD past the hold; and a lot-only 'Owed FMD doses'
list on each pre-hold day (`_pre_hold_fmd_festival` in `backend/app/services/cadence.py`:
from the day after the last regular FMD session before the hold up to Bakrid - 61; in a
worm-check month from the 10th, unless the hold opens by then) asks an owed FMD dose whose
day falls after the last regular FMD session before the hold. The 7 days are the register's; the
Telangana V&AH guide's '14 days between two subsequent vaccinations' is ambiguous (the
same slides give a booster at 14 days), and the design fits 14 days if the owner adopts it
(owner item R37 below).

**Answer.** Decided 2026-12-18: FMD every 6 months on 1 Mar and 1 Sep, 1 ml deep IM,
goat-labelled oil vaccine, template 4/4/6; left out with owed doses: early pregnancy,
peri-partum, ET within 7 days, fever/illness, market-ready males, Qurbani lot within 60
days; 60-day blemish caution at sale. Sources: NADCP guidelines
<https://www.dairyknowledge.in/sites/default/files/pdfs/Operational_Guidelines_NADCP.pdf>.
Building clusters: health-07, hfu-08, herd-round-deferrals-and-spacing,
herd-vaccines-01-cadence, medicine-register; the 4 / 4 / 6 template and the round gate at
4 months built by health-07; the blemish caution at sale built by medicine-register; the
doses left out and owed (early pregnancy, the weeks around kidding, ET within 7 days, fever
or illness, males ready for sale, the Qurbani lot within 60 days) built by
herd-round-deferrals-and-spacing; built by herd-vaccines-01-cadence (the rounds read from
the series table, FMD their one component, set by the server). Confidence: medium. Full record:
[Clinical decisions, CAL-FMD](clinical-decisions-2026-12.md#cal-fmd).

### CAL-ET-HS. The May ET round, and HS

**Current behaviour.** The May round comes on 1 May and, since herd-vaccines-01-cadence,
asks ET only: its key, `et_hs_premonsoon_round`, is kept, its one component is
Enterotoxaemia (ET), it lists
animals from ET's 2 months and leaves young kids to the kids' rounds (the checked gates
table), and its title says to finish by 31 May. No round asks for HS. Its ET note (the
template's, shown beside the round panel once ET is picked) gives the dose: 2 ml under the
skin of the neck, from the ET + TT vial. The one deferral rule leaves out the Qurbani lot
in the 28 days before Bakrid (caught up on Bakrid + 7, [CAL-BAKRID](#cal-bakrid-the-bakrid-guard-and-meat-withdrawals))
and a doe in her quiet period; a pregnant doe otherwise stays on its list whatever her
pre-kidding duties (Q4), and the B does whose kidding is near are not left out yet
(pregnancy-et-planner). Since dated-repeats-and-young-stock-guards the
growing stock's dated ET repeats (meat males 3 months after the course, then every 4;
young females every 4) come in the kids' booster-and-repeat round of their month, and the
May round credits a stamped protocol date more than 28 days after its day (Known gap).

**Answer.** Decided 2026-12-18: 1 May ET-only round (ET+TT vial, 2 ml SC, gate 2 months),
finished by 31 May; skips B does (window within 60 days), the Qurbani lot (catch-up after
Bakrid) and quiet-period does; growing stock get dated ET repeats (males 3 then 4 months,
females 4 months); HS round only where enabled. Sources: IVRI 2025
<https://ivri.nic.in/Extension/Download/Literature_2025_10.pdf>. Building clusters:
herd-vaccines-01-cadence, dated-repeats-and-young-stock-guards,
herd-round-deferrals-and-spacing, pregnancy-et-planner; the growing stock's dated ET
repeats (males 3 then 4 months, females 4 months) built by
dated-repeats-and-young-stock-guards; the 1 May round ET only, gated at 2 months, its title
'finish by 31 May', the Qurbani lot left out and caught up after Bakrid, and no HS round,
built by herd-vaccines-01-cadence. Confidence: medium. Full record:
[Clinical decisions, CAL-ET-HS](clinical-decisions-2026-12.md#cal-et-hs).

### CAL-GOAT-POX. Goat Pox

**Current behaviour.** Built by quarantine-v2 (round A) for bought goats. Since
herd-vaccines-01-cadence the Goat Pox round comes on
15 December, with the PPR round (from the 15th; there is no November round), for animals
from 4 months; until a farm has its first 15 December round its first Goat Pox rounds come
at its 1st and 15th sessions (`_ensure_first_rounds` in `backend/app/services/cadence.py`);
the template is 4 / none / 36 since health-07 (a first dose at 4 months, no booster, then
every 3 years), and the quarantine protocol gives Goat Pox on day 11, with PPR, to every
bought goat the one deferral rule leaves on its list: males, and females bought under 3
months (`QUARANTINE_STEPS` in `backend/app/models/helpers.py`).
Since herd-round-deferrals-and-spacing no round or duty doses a doe that may be in kid: the
one deferral rule (`deferral_for` in `backend/app/services/vaccine_deferrals.py`) leaves her
out (LIVE_VACCINE_POSSIBLE_PREGNANCY) while she is 6 months or older, or of unknown age, and
in the breeding or pregnancy pens, has a recorded service still open, or was bought at 3
months or older, or of unknown age, within `POSSIBLE_PREGNANCY_BOUND_DAYS` (213) days with
no not-pregnant scan from quarantine day 30. Her
dose is owed after kidding or abortion + 14, a not-pregnant scan or a move out of those
pens. Since dated-repeats-and-young-stock-guards a kid whose first Goat Pox (or PPR) dose
was given under `JUVENILE_DOSE_MAX_AGE_MONTHS` (6) months is asked again at
`JUVENILE_SECOND_DOSE_AGE_MONTHS` (7) by the kids' second-dose round, never in June to
September (`JUVENILE_SECOND_DOSE_BLOCKED_MONTHS`: judged by the dose on its dose day on the
herd, kids', booster, owed and record lists, never on a round a person declares; the dose
is owed from 10 October), at least `JUVENILE_SECOND_DOSE_MIN_GAP_DAYS` (28) days after its
latest live dose, PPR or goat pox, either one, so both are given in one handling; PPR and
goat pox given on different days less than 4 weeks apart are warned, never refused (owner
research item R38).

**Answer.** Decided 2026-12-18: Adults every 3 years (explicitly off-label); kids at 4
months + second dose at 7 months; 15 December round with PPR; no goat pox in any possible
pregnancy (owed after kidding + 14, an open scan or a move to RESTING/FOUNDATION);
quarantine split (day 11 males and young females, day 40 open-scanned females); outbreak
round with a 36-month credit for pregnant does. Sources: Hester goat pox
<https://www.hester.in/service-product/goat-pox-vaccine-2>; EFSA 2026
<https://pmc.ncbi.nlm.nih.gov/articles/PMC12936713/>. Building clusters: health-07,
herd-round-deferrals-and-spacing, dated-repeats-and-young-stock-guards, quarantine-v2,
herd-vaccines-01-cadence, herd-vaccines-02-conditional; the 4 / none / 36 template built
by health-07; no goat pox in any possible pregnancy, owed after kidding + 14, an open scan or
a move out of the breeding and pregnancy pens, built by herd-round-deferrals-and-spacing;
the kids' second dose at 7 months built by dated-repeats-and-young-stock-guards; the
15 December round with PPR (no November round) and a farm's first Goat Pox rounds built by
herd-vaccines-01-cadence.
Confidence: medium (low for the 36-month interval). Full record: [Clinical
decisions, CAL-GOAT-POX](clinical-decisions-2026-12.md#cal-goat-pox).

### CAL-CCPP. The January CCPP round

**Current behaviour.** No CCPP round comes. cadence-jan27 removed the one that came every
1 January for every animal, newborns included (see the note under the checked gates
table). Its key,
`ccpp_round`, stays a herd round series (`RETIRED_HERD_ROUND_KEYS` in
`backend/app/services/cadence.py`), so the CCPP rounds a farm already holds are kept as
history. The seeded CCPP template is unchanged, so each animal's schedule page still lists
CCPP.

**Answer.** Decided 2026-12-18: January CCPP round removed (no licensed vaccine in India;
it listed newborns); key kept for history; a May round only if CCPP is ever enabled.
Sources: WOAH CCPP card
<https://www.woah.org/app/uploads/2021/03/contagious-caprine-pleuro.pdf>. Building
clusters: cadence-jan27; built by cadence-jan27. Confidence: high. Full record: [Clinical
decisions, CAL-CCPP](clinical-decisions-2026-12.md#cal-ccpp).

### CAL-DEWORMING. Worm checks in place of calendar drenching

**Current behaviour.** Worm checks come on 1 February for the late-pregnant, kidding,
nursing and kid pens and on 1 June, 1 August and 1 October for every pen, each listing its
goats from 2 months with no earlier drench credited, and each issued in its own month only
(Q8; the checked gates and worm-check tables). From June to October a check is also that
fortnight's FAMACHA scoring, so it also scores the kids from 1 month it does not list; a kid
under 2 months is drenched only at FAMACHA 4-5 or with bottle jaw, on its own, with
fenbendazole then levamisole by its own weight, and the drug pairs are for goats 2 months
and older. A check closes only when each listed goat is drenched or excluded with a reason
('Checked — no drench needed'). Its pooled count per pen is read against the pen limits in
the worm-check table, as the herd-round panel's guide states them with the sample, the
eyelid rules, the young kid's rule, the scouring kid, the drug pairs, the nose rule and the
Bakrid lot's hold (from 4 weeks before Bakrid until a week after it, the owner excluding
those males with the reason 'Bakrid lot: no routine check'). The goats checked and not
drenched are excluded before their pen is recorded, because a pen's record through the round
writes a drench for every goat its review still lists, and only once their pen's egg count
is back from the lab: an exclusion cannot be undone and a check closes once every listed
goat is drenched or excluded, so a goat excluded on the check day could not be drenched
when its pen's count came back at or over the limit. A goat drenched at once on the check
day is recorded on the goat alone, and counts for the check. The guide's closing line, the
round panel's explainer and its note beside Exclude, the scope hint under 'Apply to' and
the pen review's note say so. From June to October the round panel also tells the crew to
score the young kids and the goats in purchase-batch quarantine that the check does not
list, the quarantine pen last, after all the other pens, with that pen's own boots and tools
(the batch's arrival duty: quarantine animals are handled last), and never to drench a batch
goat from the round; the app does not yet store the counts or decide the pen (tst-scores),
and no DrenchCheck or drench-test duty is issued yet (tst-scores). There is no January
round: cadence-jan27 removed it. Since medicine-register a drench record holds the goats by
the checked medicines table, and the record form's medicine check shows each goat's dose
before anyone doses (`GOAT_DRENCH_DOSE_MG_PER_KG`): fenbendazole and ivermectin by the
`DRENCH_WEIGHT_BAND_KG` band at its top weight, levamisole and closantel by the goat's own
weight from the dose day (a goat in quarantine: its weighed arrival weight), never above,
and the one exception to the band rule, a kid under `YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS`
months gets every drug by its own weight; levamisole is diluted for a kid. Each dose in ml
is worked out from the product's strength in mg per ml (`strength_contradiction` in
`backend/app/models/medicine_reference.py`): the farm's list refuses a strength that matches
none of the figures the product's composition states for that drug, or its name when the
composition states none (a label's % w/v times `PERCENT_W_V_MG_PER_ML`, never the percentage
itself, or written as a word; salt and base figures both, but for levamisole and the
closantel-type drugs only the higher, so the ml shown is never above either reading; an
excipient's or an unknown co-ingredient's figure never), a dose line never uses a
strength they contradict, and the record form names the strength each ml comes from, for the
crew to check against the bottle. It names each
goat's routine pair: fenbendazole then levamisole for a kid under 2 months, a kid whose
weaning check is pending, a goat in MALE_KIDS, a male in RECOVERY or a male of the Bakrid
lot within `ROUTINE_PAIR_SALE_WITHIN_DAYS` of Bakrid; fenbendazole then closantel for every
other goat, none for a goat in quarantine. Closantel within `SALICYLANILIDE_REPEAT_MIN_DAYS`
of another salicylanilide, a fourth closantel in `CLOSANTEL_DOSE_WINDOW_DAYS`, albendazole
for a female and levamisole late in pregnancy are cautioned on each goat's row, answered by
leaving that drug out for her, leaving her out of the record, or 'Given anyway'. A course
recorded once with 'Days given' is a dose of each of its medicines on each of its days, and
each day is judged: a closantel-type drug given on more than one day is itself a repeat, each
day of a closantel course counts toward the limit, and albendazole's age and levamisole's
gestation are read on the course's last dose day. A goat's doses are counted per source: two
of a record's medicines, or two parts of its typed text, that give one drug are that drug
twice, never one dose (`doubled_drugs`). The record form doses it once and marks the other
medicine 'no dose'; the same closantel-type drug from two medicines is cautioned as a repeat;
any other drug given twice (levamisole with tetramisole is levamisole twice,
`SAME_DRUG_GROUPS`) is cautioned as a double dose (`DOUBLE_DOSE`), and so is levamisole on a
day the goat already had it on another record. A bolus, tablet, capsule, powder, granules or
paste takes no strength in mg per ml (`solid_dose_form`): the farm's list refuses one, and its
doses show in mg. Doses are shown only for a record given by mouth. A typed
product naming alternatives ('albendazole or closantel') is saved only once the record says
which was given.

**Answer.** Decided 2026-12-18: Worm checks 1 Feb (five pens), 1 Jun, 1 Aug, 1 Oct; pen
limits 200/400/500 epg with refugia adults spared; DrenchCheck 14 days after a pen drench;
drench test in August 2027 then every 2-3 years; fenbendazole + levamisole (kids, sale
stock) or + closantel (others) at goat doses by weight, never mixed; withdrawals from the
medicine table; dung composted or stored 3 months; Napier cut at 10 cm+. Sources: WormBoss
goat decision guide
<https://tools.wormboss.com.au/sheep-goats/tests-tools/drench-decision-guide/goats/qldcs-nswnw.php>.
Building clusters: cadence-jan27, health-08-worm-checks, tst-scores, medicine-register;
the January round's removal built by cadence-jan27; the calendar of worm checks, the pen filters and the limits in the titles and the round's
guide built by health-08-worm-checks; the withdrawals from the medicine table, the goat
doses by weight and the drench pairs by goat built by medicine-register. Confidence:
medium. Full record:
[Clinical decisions, CAL-DEWORMING](clinical-decisions-2026-12.md#cal-deworming).

### CAL-FAMACHA. FAMACHA scoring

**Current behaviour.** Since health-08-worm-checks a FAMACHA and Five Point Check duty comes
every `FAMACHA_ROUND_DAYS` (14) days (`_ensure_famacha_rounds` in
`backend/app/services/cadence.py`): from 1 June to 31 October for every goat from 1 month;
from 1 November to 31 May for every goat from 2 months every
`FAMACHA_ALL_PENS_DRY_SEASON_DAYS` (28) days, and in between for the late-pregnant, kidding
and nursing pens while a goat stands in one. A worm check that was not skipped counts as
that fortnight's scoring; from June to October it scores every goat from 1 month, as its
title says. Its title gives the drench rule: 4-5, bottle jaw or body score under 2; 3 only
under 18 months, a buck, a doe near kidding or nursing, thin or scouring; a kid under
2 months only at 4-5 or bottle jaw; the does' pens' title adds no levamisole near kidding.
Each FAMACHA title also ends with the nose rule: a runny nose with fever means isolate the
goat and report it (possible PPR). The app stores no scores yet, and the weekly rescore of a
pen with more than 10% at 4-5, the cull list and the Bakrid males' last routine scoring
28 days before Bakrid wait for tst-scores.

**Answer.** Decided 2026-12-18: FAMACHA + Five Point Check every 14 days (every goat
June-October; late-pregnant, kidding and nursing pens all year; others 28 days Nov-May);
drench 4-5, bottle jaw or BCS under 2, and 3 only in vulnerable classes; weekly rescore
over 10% at 4-5; repeat cases to the cull list; scores stored. Sources: WormX
<https://www.wormx.info/dosdonts>. Building clusters: health-08-worm-checks, tst-scores;
the round every 14 days by season and pen, with its scoring ages, drench rule and nose
rule, built by health-08-worm-checks. Confidence: high. Full record: [Clinical decisions,
CAL-FAMACHA](clinical-decisions-2026-12.md#cal-famacha).

### CAL-ECTOPARASITE. External parasites

**Current behaviour.** Since health-08-worm-checks an external-parasite check comes on
1 February and 1 October (`_CALENDAR_CHECKS` in `backend/app/services/cadence.py`), in its
own month only, in place of the 182-day spray round of the whole herd: look every goat over
for ticks, lice and mange, and treat only the infested goats and their pen-mates with a
pyrethroid on a dry, mild morning between 9 and 11, never on a sick or thirsty goat; a
late-pregnant doe is spot-treated only. Since medicine-register a treatment naming or
picking an acaricide shows the acaricide steps (a pen's record also the test dip of 5 to 10
goats the day before), an organophosphate or amitraz is cautioned (`ORGANOPHOSPHATE`,
`NON_PYRETHROID_ACARICIDE`), and its withdrawal comes from the medicine register
(cypermethrin on the skin from the checked medicines table, the others by their label). The
check's duty carries a 'Record a treatment' link to the health record. Since medicine-fu-01
a pen's or batch's acaricide treatment asks the tick question (`tick_check_ask` in
`backend/app/services/tick_checks.py`): the live adult ticks on `TICK_CHECK_GOATS` goats
counted before treating (never a late-pregnant or kidding doe, nor a goat given another
acaricide within `TICK_CHECK_RECENT_TREATMENT_DAYS`), counted again between
`TICK_RECHECK_FROM_DAYS` and `TICK_RECHECK_TO_DAYS` after it by the vet's recheck duty. A
fall below `ACARICIDE_MIN_EFFICACY_PERCENT`, from at least `TICK_CHECK_MIN_TICKS_BEFORE`
ticks and once the counts and the label application are confirmed, records the drug's
class as failed (`tick_verdict`), gives the pen a duty to be treated again now, and moves
the farm's tick drug from a pyrethroid to amitraz, then to the drug the vet names
(`farm_tick_drug`): the cautions (`ACARICIDE_FAILED`, `NON_PYRETHROID_ACARICIDE`) and the
check's title follow it, and an organophosphate stays cautioned in every state. A
late-pregnant or kidding pen (`SPOT_TREAT_ONLY_BUCKETS`) is spot-treated and asks no count.
Deltamethrin and amitraz on the skin hold at least their goat floors (the checked
withdrawal-floors table). Cypermethrin's goat table value of 3 days on the skin, from a
spray label, also holds a pour-on whose sheep label says 8 days: this contradiction is kept
as the register states it and is put to the register's next review.

**Answer.** Decided 2026-12-18: External-parasite checks on 1 Feb and 1 Oct replace the
182-day spray: treat only infested goats and pen-mates with a pyrethroid in mild weather;
spot-treat late-pregnant does; no organophosphates. Sources: ICAR-CIRG calendar
<https://www.cirg.res.in/assets/downloads/hcalender.pdf>. Building clusters:
health-08-worm-checks, medicine-register; the February and October checks built by
health-08-worm-checks; the acaricide's class, caution and withdrawal built by
medicine-register. Confidence: low. Full record: [Clinical
decisions, CAL-ECTOPARASITE](clinical-decisions-2026-12.md#cal-ectoparasite).

### CAL-BAKRID. The Bakrid guard and meat withdrawals

**Current behaviour.** The guard's rules are one module,
`backend/app/services/bakrid_guard.py`: its four constants (in the checked constants table
above); its lot, `qurbani_cohort`, the males the advice counts as of Qurbani age, built from
the advice's own clauses in `backend/app/services/dashboard.py`; and the day each hold
opens, a product's withdrawal cut-off and the catch-up day, all counted from
`next_bakrid_date` in the same file. A hold, once open, lasts through Bakrid day and the six
days after it, to the catch-up day: the register gives the catch-up but not the end of the
hold, and the guard takes the cautious reading. Since medicine-register the medicine
register reads it (`backend/app/services/medicines.py`): a record whose withdrawal still
runs on Bakrid day is cautioned for a male of the lot (`BAKRID_WITHDRAWAL`), and once he is
dosed he leaves the lot: the lot and the dashboard's Qurbani count share one clause,
`withdrawal_clear_on`. The caution judges every record that gives something, whatever names
its hold, from the first dose day against each Bakrid the hold reaches; a seller's dose, a
banned drug already given and an exam are not cautioned. Treatment is never
withheld. Every treatment, deworming or vitamin record, and a footbath naming a recognised
drug, gets a server-filled `withdrawal_until`: the last dose day (the record's dose day, or
the later day the doses were given, plus a course's days) plus the longest of the label's
goat value and the goat table (the checked medicines table above); only when the label
gives no goat value and an ingredient has no value for the route, the off-label term
(`OFF_LABEL_WITHDRAWAL_FACTOR` times the label's longest value for any species, rounded up,
at least `DEFAULT_MEAT_WITHDRAWAL_DAYS`); closantel is never multiplied. A medicine recorded
as given by another route than the one it is registered with holds for the longer of its own
hold and that route's: the goat table's value for the route given, or the off-label term where
the table has none (its label's goat value is the registered route's). A typed name not on
the farm's list holds at least `UNREGISTERED_MIN_WITHDRAWAL_DAYS`, and a dosing record
naming no medicine holds `DEFAULT_MEAT_WITHDRAWAL_DAYS` unless a treatment says no medicine
was given. A typed date may raise the hold; an earlier one needs the vet's authority
(`withdrawal_authority`), and a database check refuses a shorter hold without it on every
write. A drug banned for food animals (`PROHIBITED_FOOD_ANIMAL_SUBSTANCES`) is refused on
every record but an exam; one already given is saved only with a
`PROHIBITED_GIVEN_HOLD_DAYS` hold. Since medicine-fu-01 that list also holds every drug
India bans for animal use (`INDIA_ANIMAL_USE_BANS`: the human-reserve antimicrobials and
antivirals and the banned pain medicines), refused the same way. An antibiotic, a pain and
fever medicine or a tick fever medicine is saved as prescribed only with the vet's name and
the prescription's reference, and a reserve antibiotic only with a culture result or the
vet's written reason (the checked prescriptions table; `prescription_needs` in
`backend/app/services/medicines.py`); without them it is refused unless it was already
given, when it is saved as missing its prescription with a duty for the vet. The Bakrid
caution words an antibiotic, a drench and any other medicine apart
(`bakrid_medicine_kind`): it advises a shorter hold only for a drench. Each banned class is refused whole: a nitrofuran,
nitroimidazole or glycopeptide the reference does not list by name is read by its class's
name stem (nidazol, nifur or nitrofur anywhere in a written word, or a word ending vancin or
planin). A vaccine holds only by a registered vaccine's label, or
an archived one's when its exact name is typed. For
`FMD_BLEMISH_SALE_CAUTION_DAYS` after a live FMD dose a meat sale shows a carcass-blemish
caution, written first in the sale's notes; it never blocks the sale. Since
herd-round-deferrals-and-spacing every vaccine list reads the guard (`deferral_for` in
`backend/app/services/vaccine_deferrals.py`): a male of the lot is left out of FMD from
`BAKRID_NO_FMD_DAYS` (60) before Bakrid and of every other vaccine from
`BAKRID_NO_VACCINE_DAYS` (28) before it, and his doses are owed on the catch-up day, when an
owed-dose round asks them (`_ensure_owed_dose_sessions` in `backend/app/services/cadence.py`).
Outside the lot's festival hold a male ready for sale (`fmd_sale_stock_clause`) waits for
FMD 60 days after the first list that left him out, on every list; a weigh-in dip or a
withdrawal does not end that hold, unless the withdrawal rules out any sale within the 60
days. Since dated-repeats-and-young-stock-guards the kids' rounds read the guard too
(`backend/app/services/young_stock.py`): a lot male's ET repeat or booster whose month's
round week falls in the 28-day hold (`vaccine_hold_bakrid`) is pulled into the last kids'
round before it (`et_pull_forward`), from 15 days after his latest dose, and the kids'
second-dose round leaves out a male ready for market unless he is in the lot the festival
hold keeps for Bakrid (`festival_hold_bakrid`); on the dose day each open list's deferral
refresh leaves a lot male out once his hold has opened. FMD is never pulled forward. Since
its repair 1 (owner research item R37, building R2) the lot's last FMD dose before the
60-day hold is kept: in the week before the hold (Bakrid - 67 to Bakrid - 61) a lot male's
FMD goes first and his ET, ET + TT, tetanus or Black Quarter dose waits 7 days after it
(`fmd_first_holds`; his own ET duty and a wound tetanus are never held), and on each day
after the last regular FMD session before the hold a lot-only 'Owed FMD doses' list asks his
owed FMD (`_pre_hold_fmd_festival`), so the 2027 lot gets its FMD by 17 March and the 2028
lot keeps its 1-5 March FMD, with its pulled-forward ET a week later and before the 28-day
hold. Since herd-vaccines-01-cadence the 1 May ET round, the 15 December PPR and Goat Pox
rounds and a farm's first PPR and Goat Pox rounds are such lists: a lot male each would ask
is left out with a BAKRID_VACCINE or BAKRID_FMD row of the one rule, and the catch-up day's
owed-dose round asks every held dose (Bakrid + 7, whatever the month: on the May round's own
day in a year when Bakrid falls on 24 April, and a week after a December Bakrid). The sweep's refresh writes
the same row on an open kids', booster or owed list when the hold opens mid-round; no
reason text is read. A dose the kids' rounds never listed because a hold covered their week
comes in the next month's kids' round.

**Answer.** Decided 2026-12-18: One guard module: no vaccine 28 days and no FMD 60 days
before Bakrid, no product whose withdrawal ends after it (closantel 56: none from 22 Mar
2027), last routine FAMACHA 28 days before, catch-up at Bakrid + 7. Every product-named
record gets a server-filled withdrawal (label goat value, the goat table, or max(28, 1.5 x
longest label)); FSSAI-prohibited drugs refused; vaccines zero unless labelled; 60-day FMD
blemish caution. Sources: Regulation (EU) 2019/6 Art. 115
<https://www.legislation.gov.uk/eur/2019/6/article/115/adopted>; FSSAI 2024 amendment
(Down To Earth)
<https://www.downtoearth.org.in/food/fssai-bans-use-of-antibiotics-in-production-of-food-animals-heres-what-it-means>.
Building clusters: bakrid-guard-core, medicine-register, herd-round-deferrals-and-spacing,
dated-repeats-and-young-stock-guards, herd-vaccines-01-cadence; the withdrawal the server fills, the refused drugs, the vaccine labels, the FMD
blemish caution and the Bakrid lot's withdrawal caution built by medicine-register; the guard module and its
constants built by bakrid-guard-core. The holds on every vaccine list (no FMD for 60 days
and no vaccine for 28 days before Bakrid for the lot) and the owed round on the day after
the holds end built by herd-round-deferrals-and-spacing. The Qurbani lot's ET pulled
forward into the last kids' round before the 28 day hold, and the kids' second dose for a
male ready for market only while he is held for Bakrid, built by
dated-repeats-and-young-stock-guards. The lot's FMD first in the week before its 60 days
without FMD, and the lists that ask an owed FMD dose on the days before that hold, built by
dated-repeats-and-young-stock-guards repair 1 (owner items R2, R37, R43). The May ET
round's, the 15 December rounds' and a farm's first rounds' lot males held by the one rule
and asked on Bakrid + 7, built by herd-vaccines-01-cadence.
Confidence: medium (high for the 28-day default and prohibited list). Full record: [Clinical decisions,
CAL-BAKRID](clinical-decisions-2026-12.md#cal-bakrid).

## Carried over from the earlier hand-offs

The clinical and owner items of the health-02 and health-03 hand-off lists now live here:

- The half-interval credit window is Q1. Pre-kidding ET + TT is Q4. CCPP and HS for
  animals in quarantine during a round is Q7.
- The kid course ages, the valid-dose rule and the window constants are Q6. The Goat Pox
  booster is Q3.
- The herd-round age gates (old items 5 and 6) are replaced as stated above, and the
  decision is Q5.
- The litter checks: a coccidiosis check at kidding plus
  `KID_COCCIDIOSIS_CHECK_DAY` in `backend/app/services/kidding.py` (28 days) and a
  parasite check on the weaning date. They were decided on 18 December 2026, with fixed
  rules for both checks, and since kidding-litter-and-colostrum their titles state them
  (a coccidiosis drug the same day only for a scouring kid, a recount at 5,000 oocysts per
  gram without scours, every kid dewormed at 400 eggs per gram at weaning, and at 4 weeks
  in a problem window toltrazuril once for each kid of the window's other litters up to 6
  weeks and 20 kg not yet treated, amprolium for a scouring kid given none; the case
  litter's own check only when its kids were under 3 weeks old on the finding; no litter
  past 6 weeks old): see
  [LITTER-CHECKS](#litter-checks-kids-litter-checks). There is no kid-specific calendar
  coccidiostat or deworming dose; the worm checks list kids from 2 months (Q8), and the kid
  pens get a kid-pen count before the 4-month vaccines.
- Owner, not clinical: a round whose every target is already covered closes as done with
  no one's name on it; and `backend/scripts/repair_round_quarantine_targets.py --apply`
  needs the owner's consent before it runs on the farm's data, because every exclusion,
  skip and completion it records is attributed to the owner. The repair settles each
  pre-fix round with the rules the code holds on the day it runs: Q1's credit window,
  credit_open_rounds' rule for each dose given on or after a round's due date, and the Q5
  and Q6 age gates; open rounds also get the fixed code's title. A later answer does not
  reopen a round the repair settled.
