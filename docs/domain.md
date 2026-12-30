# Domain model

[Documentation index](README.md) · [Project overview](../README.md)

Herdly's workflows model commercial Osmanabadi meat-goat herds in Telangana. The rules
below describe application behavior and seeded defaults. The clinical and ration
decisions behind them were settled on 18 December 2026 by research for this farm
([Clinical decisions (December 2026)](clinical-decisions-2026-12.md)), and
[Clinical sign-off](clinical-signoff.md) lists each one with the default the code still
applies, its answer and the clusters that build it. Until a cluster ships, the rules below
describe the code as it is. The decisions were made for a farm in Nizamabad district: a
deployment elsewhere should check them against its local veterinary programme.

## Buckets and production stages

Every animal lives in exactly one **bucket** (pen/stage), and every move is recorded
with a timestamp and reason. Buckets mirror the production cycle:

`QUARANTINE → FOUNDATION → BREEDING → PREGNANCY_EARLY → PREGNANCY_LATE → DELIVERY →
RECOVERY → RESTING → BREEDING …`

Kids branch off at weaning (day 60) into `MALE_KIDS` (sold at 8–9 months, 24–28 kg) and
`FEMALE_KIDS` (grown to breeding-ready). Bakrid buyers are the exception to the 8–9-month
sale: a Qurbani goat must have completed a year (the Hanafi rule most Telangana buyers
follow; they check for two permanent teeth), so only a male at least 12 months old on Bakrid
day earns the festival price. The dashboard's Bakrid advice appears only in the 5 months before
Bakrid (the projection's default festival hold), so it never asks you to wait more than 5 months
from today; earlier in the year it says nothing and the ordinary sale suggestions stand alone. In
those 5 months it counts the meat-pen males (not in `BREEDING`, not kept as sires) who will be
12–24 months old on that Bakrid, to sell in the 1–3 weeks before it, and apart the ones that
reach 9 months before Bakrid but will still be under 12, to sell when ready rather than hold.
The count includes males that have been market ready for a long time, up to 23 months old on
the day (the projection at its default settings never keeps a male that long), so a male in
`MALE_KIDS` of 8 months or more and 24 kg or more can be listed both as market ready and in the
Bakrid count for the whole 5 months. Before the advice opens, a market-ready male who will be of
Qurbani age on Bakrid shows only on the sale suggestions (one who will be 13–14 months old, whom
the projection would keep for Bakrid, for up to about two months): if he is meant for a Qurbani
buyer, keep him. The projection pays the Bakrid premium on the same age rule (planning-02). New
purchases sit in `QUARANTINE` for a 45-day
protocol (quarantine-v2, `QUARANTINE_STEPS` in `models/helpers.py`: day 1 arrival check,
pooled dung sample and rest → day 4 four-drug drench and ET + TT dose 1 → days 5–9 tonic →
day 11 PPR, goat pox for males and young females, and FMD dose 1 → day 18 dung counts →
day 25 ET + TT booster → day 30 vet visit for a batch of females or breeding sires → day 39
FMD booster → day 45 footbath; HS on days 18 and 39 only for a batch bought with the
farm's HS switch on, which no farm has yet) before the day-45 release moves them **by sex**: a bought
female joins `FOUNDATION` (the purchased-doeling pen) and a bought male `MALE_KIDS` (the
fattening pen), never the doelings' pen, since Osmanabadi bucks reach puberty at about
6.5 months (UI decision 7). A bought male kept as a sire goes on from `MALE_KIDS` to
`BREEDING` by hand once he meets the sire gate. A doe recorded pregnant, a dam that kidded
in quarantine and her kids, and orphaned kids born there are placed elsewhere: see
[Pregnant arrivals and unrecorded services](#pregnant-arrivals-and-unrecorded-services).
The release duty names its pens from the batch's goats still in quarantine when it is
read ("females to the Foundation pen, males to the Male kids pen" for a mixed batch), and
keeps the pens it used once done. Every goat it places outside those pens (a doe in kid by
gestation day, a dam that kidded in quarantine and her kids, an orphaned kid) is named by
ear tag after them ("; except: B12-02 → Delivery"; animals-fu-01): the release and every
read of its duty, the SMS digest included, share one plan
(`services.tasks.plan_quarantine_release`), so the text never disagrees with the moves. `FOUNDATION` is the doelings' pen: no male newly enters it, by the release,
an import, a hand move or the owner's history override ("Only female animals may enter
FOUNDATION"). A male released into `FOUNDATION` before this rule stays until the owner moves
him to `MALE_KIDS` (`FOUNDATION → MALE_KIDS`, males only) or `BREEDING`; once those have
gone, the `ck_animals_bucket_sex` constraint can carry the rule too.

**Arrival check, results and bars (quarantine-v2 round B).** The day-1 arrival check
(`POST /api/quarantine/batches/{batch_id}/arrival-inspection`, the form at
`/health/quarantine/{batch_id}/arrival`) records every goat of the batch once: temperature
(40.0 °C or more counts as fever; only a hot goat breathing fast with no other sign is taken
again once cool, and only her re-take of 40.0 °C or more keeps the fever: a re-take sent for any
other goat is refused, 422, so her first reading stands), FAMACHA, body condition,
weight, the goat's own age (which sets her estimated birth date) and the findings. The findings
start their follow-ups: ticks, lice or the signs of mange (itchy crusted skin) give the
quarantine shed a skin treatment and its repeat 14 days later; itchy crusted skin gives a skin
scraping too, and a positive one her own mange treatment; fever or pale eyes (the pale-eyelids
finding, or a FAMACHA score of 4 or 5, the card's anaemic scores) give a blood smear, and a
positive one the tick-fever treatment; fever gives a
vet duty; orf, an abscess, lameness, foot rot or itchy crusted skin need the vet's clearance
before the release; orchitis opens a brucellosis investigation. A bought goat of 3 weeks to 6
months that scours gives the vet a visit the same day (`quarantine_kid_scours_vet`; one of unknown
age is asked her age first); a footbath answered 'not done' is asked the next morning
(`quarantine_footbath`); a 'no' to males apart asks for each intact male of 4 months or more to be
penned apart while a female of 3 months or more is in the shed. A doe marked visibly late
pregnant is treated as late pregnant (levamisole and the tick-fever drugs marked, no PPR, spot
treatment only for ticks) whatever stage the seller gave, until evidence ends the look: an empty
scan, a kidding or a loss since, a stage the vet or a scan gave, or the vet's own clearance of the
look (a `LATE_PREGNANT` finding, which never holds the release). While her recorded stage is under
day 100 the vet has a duty to say how far on she is. A treatment
step is done only once a recorded treatment of its drug class covers every goat it lists (409
`TREATMENT_RECORD_REQUIRED`), or a goat is left out with a reason: until a day, or of that treatment (the
shed's repeat asks about her again, with the reason). A step whose every goat is left out closes at once;
the batch page lists who is left out of what, and takes a wrong one back. Samples and results
(`/api/health/test-results`, the form at `/health/samples`) record the dung counts, the
day-30 serum and the pregnancy scans, and each result starts its own chain. A day-30 OPEN scan
certifies a bought female open (transrectal, or transabdominal 45 days or more after her purchase,
with the sexes kept apart at arrival and at the vet visit, and no conception after the purchase in
her batch): her goat pox, held for a possible pregnancy, is then caught up in quarantine; a NOT
SURE scan books a re-scan 14 days later. Every sample still at the laboratory can be reached at
`/health/samples` ("Waiting for the lab"), whatever became of its duty, its goat or its batch. A positive or
inconclusive RBPT opens a brucellosis investigation (the goat kept apart, the iELISA or CFT to
confirm; two negative iELISA or CFT results 30 or more days apart close it, never two RBPTs); a
confirmed positive gets a slaughter-only bar, a DVO report duty and a home-herd test, and every
goat of the brucellosis cohort that shared the shed with her is retested 30 days after the last day they shared it. A Johne's positive gets the same kind of bar and report (each positive sample its own), and the other goats of
her source flock are listed for the owner. Kids are meat only (`MEAT_ONLY_LITTER`) from birth,
whether they are born before or after the result: a Johne's positive's or unconfirmed reactor's
own kids, born anywhere since her purchase; every kid born in the quarantine ward before a
confirmed Johne's positive left it, a pen-mate's too; and a ward-born kid of any other
slaughter-only dam. The pens on the kid's own birth day decide where it was born, so a kidding
entered late, or a dam's corrected pen move, changes nothing. Eggs still on the count after the
re-drench give a meat-only bar: she is never released, and may be sold for meat out of
quarantine after day 45 when slaughter is lawful. A voided result skips what it alone asked for
and voids its bars and investigations. A bar or an open investigation refuses a service, a
joining or a move into
`BREEDING` (409 `BREEDING_BARRED`), and a goat of a purchase batch, male or female, waits until she
or he is brucellosis negative since the purchase: a negative RBPT, or a reactor's case closed by its two
negative iELISA or CFT results. A slaughter-only goat is never sold live: she leaves as CULLED to a licensed
slaughterhouse with the DVO's or slaughterhouse's reference, or DEAD (`PUT_DOWN`), never while
pregnant or with a kid under 3 months unless the vet or veterinary officer orders it (409
`SLAUGHTER_ONLY`). A goat whose brucellosis case is open (a reactor or a suspect awaiting her
confirmation), in quarantine or in the herd pens, leaves by the same rule while it is open: her
live sale is refused (problem `INVESTIGATION_OPEN`). Only a slaughter-only goat's referenced cull
passes a movement restriction or a recorded scheduled-disease suspicion: an open case never
does, so a goat with an open case under such a restriction stays on the farm until its authorised
clearance, or is put down (409 `MOVEMENT_RESTRICTED`). A meat-only goat's sale out of quarantine
also waits for the brucellosis tests (problem `BRUCELLOSIS_PENDING`): a result of hers still at
the lab, a test still asked of her (the day-30 visit, a confirmation, the cohort retest), or,
while she is in the brucellosis cohort, a goat she shared the shed with that has an open case, a
confirmed one while still in the shed, or brucellosis blood not read yet. No goat, in quarantine or in the herd pens, is sold while a
Johne's result of hers is still at the lab (her own sample, or the owner's pool that names her)
or a Johne's retest asks her (problem `JOHNES_PENDING`). Which exit each of these stops is one
table, below. A positive Johne's ELISA with a negative
PCR, her own or the owner's pool that named her, is retested with both; with no PCR read yet it
asks her PCR, from the stored sample when that was kept frozen, and she waits for it. A goat whose
ELISA was positive and whose PCR and both repeats were negative is a Johne's suspect: her page and
the batch page say so, and both tests are asked again 6 months after her release. Until the
per-goat release is built, a pending result, an open investigation, a release-forbidding bar or
an uncleared finding holds the whole batch's release.

**One settle step (quarantine-v2 round B, repair 5).** Nothing in round B is a one-shot effect of
the first write. Every record, result, void, correction, move, departure, skip and leave-out only
stores its facts; then `settle_quarantine` (`services/quarantine_settle`) reads the live evidence
again, works out what each goat still needs (`services/quarantine_wants`, from the facts
`services/quarantine_facts` loads) and makes the open duties say exactly that. The 5-minute sweep
runs it once per farm that has anything in quarantine. The same facts give the same duties whatever order they were typed in and
however often they were corrected; run twice it changes nothing.

- *A duty's goats.* A duty lists every cause that asks for it (`title_args.sources`) and is judged
  goat by goat, and test by test for a sample. A goat it no longer needs is taken off; one nobody
  needs closes, DONE when it was answered (naming only the goats that were), else skipped by the
  system with the reason ("The record or result that asked for it was corrected"). A treatment
  whose goats are all treated waits for the crew's Done, and the first sweep of the next day closes it: a
  tablet's Done that arrives after that is accepted. Until then its words and its form name only the goats
  still to be treated (`title_args.treated_ids`: those that were). One whose goats were all left out closes at
  once, in the words of whoever left them out (`closure` `left_out`). A duty a manager sent back is never closed.
  No duty is linked to a goat that is not ACTIVE. An overdue duty is never moved by a sweep.
- *What a person decided.* A skip with a reason, a leave-out and a vet duty's Done answer the
  FACTS the duty named, never a row: the same result entered again asks nothing, another outcome
  or a new finding does. A leave-out may put a goat off to a day (`again_on`); she is then asked
  on it, alone or with the shed while its own treatment is still open, and may be put off again, to a
  later or an earlier day, or left out: the last word about her stands. Once the shed had the treatment, a manager
  may leave out the last goat put off from it. Unticking "Ask for this again" in the void dialog is such a decision too.
- *A leave-out holds from the moment it is saved* (repair 7, `services/leave_outs`). No duty, title, list or form asks
  for her from then on, whichever duty or form it is: the pen's or batch's own form starts without her tick, and the
  medicine check says who was left out of the treatment a record gives (note `LEFT_OUT`). A dose given after the
  word overtakes it, as does one of the same day when it is the treatment she was left out of; a goat may be left out
  of the repeat on the day of her first. Parasites a new load brings before the shed was dipped join the same dip,
  and she stays out of it; a goat put off waits for her day whatever is found meanwhile. The
  leave-out route takes a leave-out back when it is sent again with a day, today at the earliest, on a closed duty
  too; who had left her out, when and why stays on the duty (`taken_back`).
- *A sample that gave no answer* (missed, unreadable, voided) leaves its ask unanswered: it is
  asked again once, the next day, and goes when the ask itself goes (the finding cleared, the goat
  out of the shed, a kidding, her own age under 6 months).
- *Goats that left.* The samples form and the arrival check take the goats that were in the shed
  on the day of the work; one that left since may be entered, never must be. A sample duty of
  several goats keeps the ones that left (`title_args.gone_ids`), and one the app closed because its
  goats left still takes a sample taken by the day they left (`late_until`); "Waiting for the lab"
  lists those duties for a month. A check that is
  voided and entered again keeps what was seen on a goat that left and is not on the new form.
- *Locks.* Each quarantine write of a farm takes the farm's ward lock (`lock_quarantine`) after its
  goats and before any batch or duty row (a tick recheck of the quarantine pen or of a batch: before the check);
  the sweep only tries it. The settle step never waits for
  a row it does not hold, a goat's, a duty's or a breeding record's: a duty, case, bar or pregnancy it
  could not write is written by the next one.

**The chains it reads.**

- *Brucellosis case* (`services/brucellosis_case`). Each goat's case is replayed in date order
  from her live serum results, her live orchitis findings and her departure. An RBPT positive or
  inconclusive (or an inconclusive iELISA or CFT) makes her a test reactor; on one serum the
  iELISA or CFT decides over the RBPT; an unreadable test is no result. A reactor's case closes NEGATIVE on two negative iELISA or
  CFT results 30 or more days apart, both on or after her first reactor result and after any
  inconclusive confirmation; a later RBPT positive never restarts the count. A reactor that shared
  the shed with a goat the LABORATORY confirmed positive is not cleared so: her case closes
  POSITIVE (one named switch, `REACTOR_BESIDE_A_CONFIRMED_CASE_IS_POSITIVE`; a register contradiction, see
  [Clinical sign-off](clinical-signoff.md)). An orchitis case
  (a hard, swollen or uneven testicle, male only) is a suspect: it closes on two negative serum
  tests 30 or more days apart, the later one an iELISA or CFT, and the vet's clearance of the
  finding is still needed. A positive confirmation closes it POSITIVE and ends the replay; a goat that leaves with it
  open closes it LEFT_HERD. A known false-positive reactor's next case closes on one negative
  confirmation. The case asks one test at a time (RBPT now for a suspect, the confirmation on or
  after the trigger, the second one 30 days after the first), her keep-apart duty, and for a
  positive the DVO report and home-herd test, once per positive sample. A suspect's second blood names
  the RBPT and, on the same serum, one of iELISA and CFT (422 without either; an RBPT read with its row
  may stand alone, and the case then asks the confirmation). Blood of hers from that day on that is still at the
  laboratory is waited for, whichever duty took it. `is_reactor_case` is the only reactor test
  (the batch page's label, never the investigation's kind).
- *Cohort and home herd.* A goat confirmed positive, or that left the herd with her case open, has
  every goat of the cohort that shared the shed with her retested, 30 or more days after the last
  day they shared it, whichever load each came with, in the shed or released since (her duty is
  then her own, `herd_test_sample`). A kid born in the shed, or a herd goat isolated there, too young
  on that day is bled at 6 months: no purchase asks its first test, and it may not be bred before
  it. The home-herd test (`services/home_herd`) lists on the sampling
  day the active females of 6 months or more (or of unknown age) and breeding males of the herd
  pens; there is at most one open per farm, a doe that kidded or lost her kids within 30 days is
  asked on her own day 30, and on a farm with nobody to bleed the next sweep closes it for every
  positive it names, and no sweep makes another.
- *Worm-count story* (`services/quarantine_counts`). The story reads every batch the farm bought
  on the same day, whether or not a goat of it is still in the ward (repair 2): a batch that
  emptied keeps its goats' counts, so its failing count still re-drenches the others and a goat's
  count after the re-drench still decides her bar. A count is valid 14 days or more after her
  latest count-moving drench (a flukicide-only drench moves no floor); a sample before that floor
  is refused (422 `SAMPLE_NOT_DUE` with the day it is due). A valid positive count fails only a
  goat that had her four-drug quarantine drench before it: one never drenched is owed that drench,
  not a re-drench. Her re-drench is her first such drench on or after the failing sample's day, never
  her first four drugs whenever they were given (the re-drench step's list reads the same rule); her
  first valid count 14 days after it, if positive, makes her meat only
  (`EGGS_AFTER_REDRENCH`), also when it is resulted or corrected after she left the ward. Every
  goat owed a count has exactly one count ask
  (the after-re-drench count, else a catch-up, or the day-18 step while it is open), moved when a
  later drench moves her floor; the day-18 step itself falls on the first day a goat of the batch can be counted. A goat marked 'no
  sample today' is asked again the next day on an ask of her own, also while the first one waits
  for the others. Only a person's skip of a count ask stands in for her count (never for one whose
  pot was taken through it), and a
  bare Done of the day-18 step with no row ever saved through it decides the first counts of the
  goats due by the day it was tapped
  (never the counts after a re-drench); a Done after part of the form, or the form's own close, is
  no decision about a goat with no sample through it.
- *Drench chains* (`services/quarantine_drench_chains`). The fluke drench (triclabendazole only)
  stands while a pre-drench pooled baseline found Fasciola eggs, or as a presumptive fluke drench
  when no pooled sample from before the first drench has its liver fluke count: none was taken,
  it was spoiled, or it was resulted without the sedimentation's Fasciola eggs per gram, since a
  strongyle count alone says nothing about fluke (owner-skippable; the pooled sample is accepted
  only until the first drench, 422 `SAMPLE_TOO_LATE` after it; on the drench day the form asks
  whether the dung was taken before it, 422 `POOL_BEFORE_DRENCH_REQUIRED`). A Bakrid sale male is left out of the
  presumptive drench and owed it once eggs are found. A pooled re-sample still open
  never holds that drench back; a day-1 duty nobody has answered counts as missed 14 days after
  the first drench (day 18), when a pooled re-sample still open is closed. The re-drench falls on
  the latest of day 25, the result's day and the first day a goat of the batch that is still owed it is
  21 days past her last closantel or oxyclozanide; a goat whose first four drugs are under 14 days old
  is left out of it (`FIRST_DRENCH_RECENT`) and her own count decides. Once every goat it could list had
  the drench on her own page, the batch's duty closes by itself ("Given since", on the day of the last of
  those doses) or is never made, and a goat only her last closantel kept off it gets a duty of her own on
  the day she is clear. Amphistome eggs on the
  baseline swap closantel for
  oxyclozanide on the re-drench (never both). A goat still owed one of these once the batch's duty is done (not
  drinking, voided, a failing count of her own) is on one catch-up per drench and day, never on
  the other conditional drench's day.
- *Drugs a mark keeps from a goat* (`services/drench_exclusions`). A drug left out for a mark of the
  app counts as given, so she is not asked the drench again. The marks are the medicine check's own
  (`services/medicines`): there is no second list. The groups withheld are stored on the record
  (`health_events.withheld_classes`), so a later scan or a corrected age never takes a correct
  drench back.
- *Treatment evidence* (`services/quarantine_treatments`). A treatment step's Done needs, for
  every goat it lists, a live farm record of its evidence: an
  acaricide or lousicide for the skin steps, the vet's ivermectin injection for mange (a drench
  by mouth does not count; a record with no route is voided and recorded again), a tick-fever
  drug matching the smear's organism; a repeat counts only a dose 14 or more days after her own
  last one that worked. The refusal names each goat's need. Only the owner leaves a goat out of a mange or
  tick-fever step. The same kind of drug again within 14 days is refused until the vet's order is
  ticked (409 `RECENT_DOSE`, with the next good day).
- *The shed's skin treatment* (`WARD_STEP_KEYS`). Each goat's course is her own: every goat that
  shared the shed with the parasites is treated twice, 14 or more days apart, counted from her own
  live doses; a dose whose tick recheck FAILED never counts. Goats first treated within a week of each
  other are one round and have their second together, 14 days after the last of them; one treated later
  is a round of her own and never moves theirs. A leave-out answers one treatment: a goat left out of the
  first is asked about again at the shed's repeat. The duty names her (`title_args.left_out_before`, with
  the day and the reason), her form starts without her tick, and Done waits until she is treated or left out there
  too (need `LEFT_OUT_BEFORE`), which ends her course. A duty for every goat in the shed says whom to leave out. One open duty for
  the whole shed names them, linked to a batch with goats there; a second load found with parasites
  is treated at once while the goats already treated wait for their own 14 days, and a kid born in
  the shed joins the next round. While it or its repeat is
  open no batch is released, and it shows on every batch's page. A herd goat isolated in the shed is
  treated with it, on a duty of her own when she is the only one left. A cause the vet cleared, or that was
  corrected, asks nothing more.
- *A treatment the ticks survived* (repair 7). A FAILED recheck of the quarantine pen or of a batch has the shed's own
  duty ask that treatment again: one dip owed is one duty. It names the goats of the failed treatment (the test dip of
  the day before and a second set of the next day included, when no recheck of their own judges them), those that
  came since and had none, and never one left out of it. It is due the day the ticks were found alive, never
  within 14 days of a dose that worked, and says which drug failed and which to use (`title_args` `failed`,
  `failed_on`, `next`, `retreat`; the shed's other skin duties name the next drug too). Where no skin course reaches
  those goats (the arrival check found no parasite, or its finding was voided), one `tick_retreat` duty asks the shed
  (`services/shed_retreat`), carries the leave-outs on, and gives way to the shed's own duty.
- *Her pregnancy* (`services/quarantine_pregnancy`). A scan in quarantine replaces a seller's or an
  estimated date of the same pregnancy (a difference of 8 days or less moves nothing), and its void
  gives back what a person had recorded. One that puts her more than 8 days EARLIER than the record,
  the arrival look or another scan changes no date until it is confirmed ("Is 35 days right?"); two
  scans that disagree, or a date her records refuse, go to the vet. The vet corrects an estimate, or
  closes it as wrong with no loss recorded, from the batch page
  (`POST /api/breeding/{record_id}/correct-estimate`). Her pre-kidding duties and pen follow the
  date.
- *Weights* (`services/weights`). No writer stores a weight over 150 kg. A quarantine goat's
  weight 3 times or a third of her reference (her earlier weight, the batch average, else the
  Osmanabadi weight for her age) is refused until she is weighed again and it is confirmed (422
  `WEIGHT_CONFIRM_REQUIRED`); every dose line names where its weight came from.
- *Floors and windows.* A day-30 OPEN scan certifies only from quarantine day 30; a meat-only
  goat's slaughter or meat sale follows the PCA (Slaughter House) Rules 2001 r. 3(2) by her known
  facts (never pregnant, with a kid under 3 months or under 3 months old) and needs the vet's
  certificate where her age or pregnancy is unknown (409 `SLAUGHTER_ONLY`).

**One exit rule** (`services/exits`). Every path that releases, sells, culls, breeds or suggests a
goat reads one table, by the days two goats shared the shed, never by the purchase date:

| Code | Meaning | Release | Leaves alive for money | Bred |
| --- | --- | --- | --- | --- |
| a bar's own reason | a live breeding bar | as the bar says | slaughter-only refused; meat-only when slaughter is lawful | refused |
| `INVESTIGATION_OPEN` | her own brucellosis case is open | refused | refused | refused |
| `BRUCELLOSIS_PENDING` | her blood is at the laboratory, or a test is asked of her for a finding, a case, a shed mate or a failed sample | refused | refused | refused |
| `GROUP_BRUCELLOSIS` | a goat of the cohort that shared the shed with one whose case is open or confirmed, or whose brucellosis blood is unread | refused while that goat is in the shed, or left with her blood unread | refused from the shed | refused until that goat is cleared, or her own test 30 or more days after the last shared day is negative |
| `JOHNES_PENDING` | a Johne's result at the laboratory, or a Johne's retest asked | refused | refused | refused |
| `SIRE_RBPT_REQUIRED` | a goat of a purchase batch, male or female, with no negative brucellosis test since the purchase | allowed | allowed | refused |

A cull is no way round a refused sale: a goat the table refuses, with a price typed or not, leaves
only to a licensed slaughterhouse with its reference, or is recorded dead or put down (409
`SLAUGHTER_ONLY`, problem `DESTINATION_REQUIRED`). A plain cull stays possible for a goat only the
45-day fence holds, and no price can be put on it afterwards (409 `CULL_NOT_PRICED`). A refused
service says what to do: test first, then enter a mating that already happened with its real date. The
owner alone records one with a goat nobody will test (`already_happened`): it changes no bar, and
both goats are then asked their blood test. A doe refused for breeding gets no re-breeding prompt until
the refusal ends.

**Who may skip a quarantine duty** (`services/tasks.skip_rule`, mirrored in
`frontend/src/lib/task-action-access.ts`). Nobody skips a scheduled step while the batch has a goat
in quarantine, a brucellosis or Johne's test (the herd goat's own and the home herd's included), the
vet's look a release waits for, or a report to the veterinary officer (409 `SKIP_NEVER`, saying what
to do instead). Every other step the arrival check, the counts or the laboratory made is the
owner's to skip, with a reason (409 `SKIP_OWNER_ONLY` for anyone else).

**Three ways in.** The Add animal dialog has three entry modes:

- **New purchase (arrives into quarantine)**: a goat bought now. It gets a one-head
  purchase batch, the 45-day protocol from its purchase date and, when priced, an
  `ANIMAL_PURCHASE` expense; it starts in `QUARANTINE`. A goat bought in the last 45 days
  belongs here with its real purchase date, so its quarantine is tracked. A male bought to breed
  with is marked so here: his brucellosis and Johne's tests then start with his quarantine.
- **Already on the farm – bought earlier** (owner only): an owner-attested historical
  import, `PURCHASED` with a required reason, into the production bucket the owner
  chooses. No batch and no quarantine protocol; an optional price books an
  `ANIMAL_PURCHASE` expense on the purchase date (which a price requires), so it lands in
  that past month's accounts.
- **Already on the farm – born here** (owner only): `BORN` with a required reason, into its
  production bucket. A born-on-farm animal never enters purchase quarantine: the server
  refuses `QUARANTINE` for it (422).

In both "already on the farm" modes the bucket starts empty and must be chosen; the choice
excludes `QUARANTINE` and follows the animal's sex (`FOUNDATION` takes females only). An
animal left in `QUARANTINE` with no purchase batch (an older import) can be moved by hand to
the kid pen of its sex (`QUARANTINE → MALE_KIDS` / `FEMALE_KIDS`) or, a female, to
`FOUNDATION`; a batch animal still leaves only through its batch's day-45 duty.

**An owner's correction out of quarantine** (`history_override`, owner only) can take a
batch animal out of `QUARANTINE` only while none of its batch's protocol duties has been
worked; otherwise it is refused, and the day-45 duty stays the only way out. A batch's
protocol doses reach only its animals in quarantine, so once none of them is left there
(taken out by such a correction, or dead or sold), its pending duties close at once,
skipped by the system rather than a user (health-09): "No batch animals remain in
quarantine (owner history correction)" when nothing had been worked, with "; its protocol
had started" when something had, and the departure reasons when the batch has no animal
left in the herd. Kids born in quarantine keep the day-45 release pending: it still moves
them on. The mirror correction, moving one of the batch's animals back into `QUARANTINE`,
reopens the duties closed while nothing had been worked, in the same request; a duty
closed after work had started, or skipped by a user, keeps the animal out. A scheduled batch duty
can be skipped by hand only once nobody of the batch is left in quarantine. Batches
stranded by a correction before this rule are closed once by
`backend/scripts/close_stranded_quarantine_protocols.py` (see
[Deployment](deployment.md#quarantine-duties-left-open-by-an-owners-correction-health-09)).

The app auto-generates dated
tasks for every transition: ultrasounds, return-to-heat watch, pre-kidding vaccines, the
day-100 PREGNANCY_LATE move, birthing-kit check, the kidding-watch window, bucket moves,
weaning, post-kidding dam care and stall disinfection, each litter's coccidiosis and
weaning parasite checks, the kids' first vaccinations and boosters (see
[Young-stock course](#young-stock-course)), and the whole quarantine schedule.

**Sires are terminal residents of `BREEDING`.** A retained buck is promoted from
`MALE_KIDS` into `BREEDING` (12+ months, 25+ kg) and lives there for his whole working
life. "Retained" is a recorded fact (`animals.retain_as_sire`, decision-7-extras): set on
every animal of a male purchase batch bought as `BREEDING_SIRE`, or by hand from a male's
page ("Keep for breeding"). A kept male is never suggested for sale nor counted in the
Bakrid advice, and at 12 months and 25 kg the dashboard suggests the `MALE_KIDS → BREEDING`
move (breeding.view holders only); the flag stays with him after he moves. In
`BREEDING` the graph deliberately offers no bucket exit, because does cycle through the
pens while the buck stays with them. "Buck rotation" is a *herd* decision, not a move: rotate
a sire out by selling/culling him and restocking (exactly what the planning engine's
`buck_rotation_years` models); the owner-only history override exists for audited
corrections, and an inbreeding fence refuses parent-offspring and full-sibling pairings.
Leaving the herd does not erase what a sire did before it: a buck's herd status is judged
on the service date, so services dated **before** the day he was sold, culled or died stay
recordable when they are entered late, with their true dates (the breeding form lists him
for such a date, labelled with the day he left, and his kids still carry him as sire). A
service dated on or after that day is refused with that date; the form takes him off when
the date reaches his exit and puts him back if it moves back before it (breeding-fu-02).
The lists follow the date only within the 200 days the candidates can be judged on: for an
older date they show today's animals and the form says so, and with no doe breeding-ready
today the form stays open so an earlier date can be chosen. A hold he still carries
blocks such a service only if it began on or before the service date (the day the hold was
placed, or the date of the health event that recorded the suspicion, whichever is earlier).
The hold runs from the first suspicion after its last clearance: a later suspicion recorded
while he was already held, including one ticked on his death record, does not restart it,
and a hold with an undated episode blocks every such service. A buck still in the herd stays
blocked by any current hold, as before. A doe must still be in the herd to be served.
Seasonal buck separation is not modeled — a farm that needs it should record the
separation in the buck's notes.

**Sick animals never change buckets.** Each bucket building has its own vet area;
treatment is a health event, and a suspected scheduled disease instead freezes the
animal in place with a **movement restriction** (move, breeding, sale and cull all
refuse, fail-closed) until a vet records a referenced clearance. The dashboard's
*Movement restrictions* card is the farm-wide list of currently held animals.

### Pregnant arrivals and unrecorded services

A doe bought already in kid at the market, or covered by the seller's or a neighbour's
buck, never had a service the farm could record (breeding-01). `POST
/api/breeding/unrecorded-service` records her pregnancy directly as `CONFIRMED_PREGNANT`
from an **estimated service date** (the breeding page's "Bought pregnant / off-farm buck"
dialog, or the doe's profile, turns the service date, the seller's "months pregnant", an
expected kidding date or a scan's foetal age into that date). The record keeps `method`
NATURAL with `service_origin` EXTERNAL and no herd buck (an optional note and breed say
what is known of a buck the app has no record of: an off-farm buck, or a farm buck sold
before go-live; the register shows a named one as "Buck not in records: <note>",
breeding-fu-02), or, owner only, HERD with a herd buck of any status
when an existing herd is onboarded; `service_date_estimated` is true either way. The
expected kidding is the estimate + 150 days and the confirmation day is its scan date.
The owner names the herd sire from every male of the farm born before the estimate and in
the herd on it (ACTIVE, or sold, culled or dead strictly after it), in any pen and with no
age, weight or hold gate, each listed with his status and departure date
(`kind=herd_sire_of_record`, breeding-fu-01), because an onboarded buck's only weight is
dated at the import and the mating picker hid him; the record refuses (409) a buck who was
not in the herd on the estimate, with no purchase-date fence (a doe can be bought with the
buck that covered her). The dialog asks the owner to check the doe and the estimate when
she would have been under about 5 months old on it, and its POST carries an
Idempotency-Key, so a retry replays the first record instead of a 409.

- **Who may record it.** A manager (`breeding.manage`) only for a doe bought in kid: an
  estimate before her recorded purchase date, with no herd buck named. Any other case (a
  service after her purchase, a doe with no purchase date, a named herd buck) is the
  owner's decision and is logged. The herd-sire gates, the 1:20 buck cap, the inbreeding
  fence and the purchase-date fence on the service date do not apply; the doe must be
  ACTIVE, have no open service or pregnancy, be in QUARANTINE (of a purchase batch),
  FOUNDATION, FEMALE_KIDS, RESTING or BREEDING, and the estimate must follow her birth,
  her latest reproductive event and its voluntary waiting period, lie at least 25 days
  before the confirmation and no more than 200 days ago; the confirmation cannot predate
  her purchase. A doe in QUARANTINE with no batch release pending (one without a batch,
  say a home-bred doe the owner isolated there) is moved out first, and one that kidded
  in quarantine is recorded again only after her batch's release (409 with the reason
  `AWAITS_QUARANTINE_RELEASE`, breeding-fu-02). The animal profile offers the link for a
  doe in QUARANTINE only while her batch's release is pending (`awaits_batch_release` on
  `GET /api/animals/{id}`). When her expected kidding has already passed, the dialog's
  preview says her kidding-due duty opens overdue.
- **Placement.** Outside quarantine she moves at once to the pen of her gestation day:
  `PREGNANCY_EARLY` before day 100, `PREGNANCY_LATE` to day 134, `DELIVERY` from day 135.
  In quarantine she stays until her batch's day-45 release, which places her the same way
  on the release day.
- **Duties.** The scan path's pre-kidding set, but none is dated before the day she is
  recorded: the first ET+TT dose and the birthing-kit check move up to that day, the
  booster keeps 15 days after the first dose and is dropped inside the last 14 days, only
  the kidding-watch days still ahead are created, and no ultrasound or return-to-heat duty.
  The day-100 and DELIVERY pen moves are created only while still ahead, and in quarantine
  only at the release. The dates were decided on 18 December 2026 (Q14 in
  [Clinical sign-off](clinical-signoff.md)); quarantine-v2 and pregnancy-et-planner change
  them.
- **Kidding.** Her kidding window runs from the confirmation day to 200 days after it, not
  from the estimate, and so does her loss window (`mark_aborted` and
  `ck_breeding_loss_within_max_gestation`, breeding-fu-01): a loss is accepted for as long
  as a kidding is, and the Record loss dialog caps her date at the earlier of today and
  the confirmation + 200. The kidding dialog gives that same last day and refuses a later
  one in those terms (breeding-fu-02). A dam in her purchase quarantine, its release still pending, kids
  there: she stays, her kids are born into
  `QUARANTINE` (with her as dam, no sire unless an owner named a herd buck, and no purchase
  batch, so the batch's protocol doses never reach them), and the batch release moves her
  and them to `RECOVERY`, where her weaning or postpartum duty takes over (neither can be
  completed or skipped while she still waits for the release: 409 with the reason
  `AWAITS_QUARANTINE_RELEASE`, which the board and the tablet read as "complete the
  release first", breeding-fu-02). A dam in the quarantine pen
  with no release pending (a home-bred doe the owner isolated there) is not such a dam:
  she is moved out before she kids, and her weaning and postpartum duties keep the
  ordinary rules (the weaning moves her `RECOVERY` kids to their pens and leaves her
  where she is; `awaits_batch_release` in `backend/app/services/animals.py`). The kidding
  dialog says where the kids go (`doe_current_bucket` on the kidding board) and links the
  sire only when a herd buck is recorded. Kids whose dam died are released
  to `MALE_KIDS` or `FEMALE_KIDS`. A kid born in quarantine cannot be moved out by hand,
  and the release cannot be skipped while such kids remain; if their dam was the batch's
  last bought animal, its protocol doses close (nobody is left to dose) and the release
  still runs at day 45. The same holds when the owner's correction takes her out of
  quarantine: the release then moves her kids to her if she is in `RECOVERY`, otherwise to
  their kid pens. A loss recorded in quarantine leaves her there with her
  re-breeding prompt. An owner's override takes a doe recorded pregnant out of quarantine
  only to the pen of her gestation day (never to BREEDING, which only a PENDING service
  keeps), and schedules the pen moves still ahead, as the release would (breeding-fu-01).
- **Feeding in quarantine.** A kid born there that has never left is on the creep ramp; a
  doe from gestation day 100, or nursing kids born there, gets `LACTATING_60_40` after the
  dry-stover days 1–3, at the RECOVERY amount when nursing, the DELIVERY amount from
  gestation day 135 and the PREGNANCY_LATE amount otherwise (feeding-fu-05, Q14). A
  late-pregnant arrival still eats the dry stover on days 1–3; the plan's stover line counts
  her and her batch's arrival-rest duty names her. A farm-born animal put in the
  quarantine pen later (an owner's override, say to isolate a coughing grower) is no such
  kid: it gets the quarantine ration and can be moved out by hand, even when its dam was
  bought (`born_in_quarantine_clause` in `backend/app/services/animals.py`).
- **Counting.** Estimated and off-farm rows stay out of the conception and first-cycle
  rates (dashboard reports, owner benchmarks), the buck's open-service count, the
  simulation's conception and gestation-length calibration (which needs five observed
  herd services of its own, breeding-fu-02) and the purchase-date chronology (an estimate before her purchase does not freeze a purchase-date
  correction). Her kidding, parity and litter count as usual, and a confirmed off-farm
  pregnancy ends a run of failed herd services like any conception. The register marks
  the date "Estimated date".

### Pregnancy checks

A pregnancy check has three answers, and the scan dialog pre-selects none of them
(breeding-04, UI-024): **Pregnant** (with the kid count, 1–4, also unselected),
**Not pregnant**, or **Not sure — check again**. Saving without an answer saves nothing.
`POST /api/breeding/{id}/ultrasound` takes `result` (`PREGNANT`, `NOT_PREGNANT` or
`INCONCLUSIVE`); the older `pregnant` boolean is still accepted, and a request that sends
both must make them agree (422 otherwise).

- **Pregnant / Not pregnant** close the service as before: `CONFIRMED_PREGNANT` with the
  pre-kidding duties, or `FAILED` with the cull check. Neither can be changed afterwards
  (the owner's audited correction is planned as breeding-04 phase B).
- **Not sure** (or `POST /api/breeding/{id}/recheck`, `breeding.manage`) keeps the service
  `PENDING`: nothing counts as a failed service, the doe stays in her pen and her
  return-to-heat watch stays open. The current pregnancy-check duty closes (done, by whoever
  recorded the scan), a new one ("Pregnancy check again") is due on `recheck_on`, by default
  14 days after the scan and never later than day 60 after the service, and the record's
  planned check date moves to it. A pregnant result is still accepted from the first planned
  check (day 32), so a pregnancy seen before the recheck day is recorded on the day it was
  seen. "Not sure" is accepted only from the first planned check: before it no scan can see a
  pregnancy and that check is itself the next look, so an earlier "Not sure" is refused (422)
  and never closes the day-32 check unperformed (a doe back in heat is still recorded as not
  pregnant on the day seen). From day 60 "Not sure" is refused, since a scan can tell by
  then. A scan dated on or before the last "Not sure" is refused as a replay. The numbers
  were decided on 18 December 2026 (Q15 in [Clinical sign-off](clinical-signoff.md): a
  planned check at day 45, a pregnant result from day 30, a recheck 21 days after "Not
  sure" and never after day 85); q15-scan-day45 changes them.
- **Audit trail.** Each recheck writes a `RECHECK_SCHEDULED` row to `breeding_record_audit`:
  the scan date, the new check date, the planned date it replaced, the duties it closed, an
  optional reason and who recorded it. The table is append-only (a trigger refuses every
  update, and every delete while the record a row describes still exists), so the history
  leaves only with its breeding record when a farm's data is purged. `RESULT_CORRECTED`
  rows are reserved for the owner's correction (phase B).

The kidding and health forms pre-fill nothing a worker might save unread either: the
kidding dialog opens with as many kid rows as the scan saw (one when it gave no count), and
each kid's sex (male/female) and status (alive, stillborn, died) and the ease of the birth
are chosen, never pre-selected. A health record's type starts empty; only a linked
vaccination or deworming duty chooses it.

## Duties & verification

- Auto-generated tasks (ultrasound, vaccine, bucket move, weaning, …) are assigned to
  the matching preset role automatically; owners and duty creators can also create safe
  manual FEED/CLEANING/OTHER duties assigned to a role or a specific worker, with optional
  recurrence (`repeats every N days`). A creator who is not the owner must assign a role
  or a worker, and the assignee's role must be able to see and complete duties
  (duties-03); the New-duty dialog preselects the role the category routes to (Feed →
  Feeder, Cleaning → Cleaner). An unassigned duty is the owner's own to-do: only the
  owner sees it and it reaches no tablet. Completing or skipping an occurrence schedules
  the next one, N days after the later of its due date and the farm day it was
  completed or skipped on; only the latest occurrence continues a series (duties-01).
  Outstanding manual duties are capped per farm (5,000 by default) so a compromised task
  creator cannot grow the queue without bound; completed/skipped history and generated
  workflow duties do not count.
- **Cadence rounds**: the background maintenance worker materializes the farm's
  recurring husbandry calendar; task-board reads do not create duties. The calendar
  includes the whole-herd vaccination rounds (FMD 1 March and 1 September, ET 1 May, PPR
  and Goat Pox 15 December, all from `WHOLE_HERD_SERIES` in
  `backend/app/services/herd_series.py`; a farm's first PPR and Goat Pox rounds at its 1st
  and 15th sessions until its first 15 December round, herd-vaccines-01-cadence),
  worm checks (health-08-worm-checks: a pre-kidding check of the late-pregnant, kidding,
  nursing and kid pens on 1 February, and every pen on 1 June, 1 August and 1 October,
  each issued in its own month only; June to October a check also scores every goat from
  1 month), a kid-pen count from the 15th before the kids'
  4-month vaccines when the kid pens have not been counted for 75 days, the
  external-parasite check (1 February and 1 October), FAMACHA and the Five Point Check
  every 14 days (every goat from 1 month in June to October; from 2 months in November to
  May, every pen every 28 days and the late-pregnant, kidding and nursing pens every 14),
  hoof trimming (6-monthly), shed disinfection (quarterly), the monthly weighing round, the
  daily morning water/bunk routine, the feed-reorder reminder (below), and buck-rotation
  reminders at 36 months.
  The seasonal calendar has no January round: cadence-jan27 removed the CCPP round that
  came every January and the January deworming round (Q5, Q8, CAL-CCPP and CAL-DEWORMING
  in [Clinical sign-off](clinical-signoff.md)), since no CCPP vaccine is licensed in India
  and no goat is drenched because a date has come. The CCPP round's key stays a herd round
  series, so the CCPP rounds a farm already holds are kept as history. Each herd round is
  identified by its programme, month and year, never by title text, so a per-animal duty
  naming a doe's tag or a quarantine batch number cannot stand in for the whole herd's
  round, and a skipped round is not issued again. Herd round history outlives the
  terminal-task purge (see
  [Data retention](data-retention.md#terminal-duties-and-the-husbandry-cadence)).
  Herd-level VACCINE/DEWORMING rounds declare their target animals and required
  components. Recording a health event starts a round; completion requires, for every
  required animal/component, coverage, a deferral (the one deferral rule left her out of
  that vaccine: see [Vaccine deferrals and owed doses](#vaccine-deferrals-and-owed-doses))
  or an attributed exclusion. One bucket or one vaccine
  cannot close an incomplete multi-bucket round. One reviewed bulk record carries at most
  250 animals of a bucket. A round's review (`POST /api/health/events/preview` with
  `allow_partial`) therefore returns a bucket's animals still needing the component in
  sets of 250 in animal-id order, with `has_more` and the number still needing it
  (`matching_count`, counted up to 10,000), instead of refusing the bucket; each recorded
  set drops out of the next review. An unlinked pen review that names its event's type,
  date and product (`repeat_check`, hfu-10) is reviewed the same way in sets of 250: the
  animals already recorded with that product (same type, same date) are left out and
  counted (`already_recorded_count`), and the writer refuses a set that would record it
  twice the same day unless `same_day_repeat_acknowledged` (a vet-ordered second dose,
  reviewed as one whole set of at most 250). Since a set is tracked by its date, such a
  review also flags, for the animals it lists, the latest dose of the same type and
  product within 7 days of its date, before or after it (`recent_doses`: a set continued
  another day, or a review dated back behind a dose already recorded) and the other
  products of that type recorded on its date (`same_day_other_products`: set 2 typed
  another way); the writer refuses a recent dose without `recent_dose_acknowledged` (the
  vet ordered the repeat, or the next dose of a course), while another product is only
  reported (health-fu-02). The window looks both ways because the client's "Use <date>"
  moves the review back to a flagged dose's date: a review that looked only back from
  there would list the animals dosed after it as not yet recorded. The client names only
  the latest flagged date for the same reason. The 7 days are a warning window, not a
  clinical repeat interval.
  An unlinked review without a product, and an unlinked batch review, stays one exact
  whole-scope snapshot. A batch protocol duty's review is the batch's whole quarantine
  set less the animals that already had a single-programme duty's vaccine since arrival
  (`already_dosed`, each one listed as left out; a batch every animal of which had it
  reviews as an empty set, which closes the duty with no new record), and the ET +
  Tetanus duty keeps them listed and marked for its tetanus (hfu-17). The monthly
  weighing round has no target list, but it completes
  only once the farm holds a weight dated from 7 days before its due date up to today;
  until then `POST /api/tasks/{id}/complete` answers 409, and skipping it with a reason
  stays open (duties-fu-01). The same holds for a manual herd-level `WEIGHING` duty (no
  animal, no purchase batch); a one-off one closed before its due date takes a weight dated
  from 7 days before today, since its due date's window would still be empty. A weighing
  duty linked to one animal still closes with a bare Done (duties-fu-03). The worker tablet,
  which has no animal pages, answers that 409 with its own sentence: give the weigh sheet to
  the manager, then tap Done again. That second
  Done retries the refused Done's review receipt with its original `Idempotency-Key`
  (`retryWorkerReviewReceiptFor`); every other review receipt still refuses a fresh action.
- **Combined vaccines and disease targets the app cannot read** (health-06). A disease
  target with no recognised word (no run of letters a-z or digits: a dash, or a vaccine's
  name typed in Telugu) is blank everywhere (`target_is_blank`): it names no programme, so
  it never matches or covers one by its text. Before, it matched every component of a
  round: an HS record typed '-' or 'గొంతువాపు' covered ET too and closed the ET + HS
  round. Now a round record with such a target covers only the vaccine chosen for it (its
  schedule template, or `schedule_components`); on a round of several vaccines it is
  refused (422) unless the record says which (an empty target keeps its old meaning there:
  the round's first vaccine). A combined-product duty, a quarantine ET + TT step (dose 1
  on day 4, the booster on day 25 and their catch-ups) and the pre-kidding ET + TT duties,
  is one dose of ET and Tetanus (TT): its
  record names both, leaves the target empty (the whole dose is recorded), or, with a
  target the app cannot read, confirms both in `schedule_components`; a target the app can
  read must name both, confirmed or not. ET alone, or a target the app cannot read without
  that confirmation, is refused (422), so a Telugu 'ET' no longer closes the pre-kidding
  duty without its tetanus. A pre-kidding duty has no partial close: a dose of one vaccine
  is recorded without the duty, with that vaccine as its schedule template, and the duty
  stays open. A quarantine ET + TT step takes a record of one of its two vaccines
  (H06-PARTIAL, quarantine-v2): the record confirms that one alone in
  `schedule_components`, is linked to it, and closes the step. It counts for that vaccine
  and no other, so its product and target may give or name no other vaccine: a record with
  the combined ET + TT vial (a registered vaccine declaring the other vaccine, or a product
  name naming it) or with a target naming both is refused (422) before any write
  (`one_vaccine_record_refusal`, quarantine-v2 round A, repair 3); the product is never
  rewritten to fit the ticks. The goats it recorded are
  listed the next day on a follow-up for the other (`quarantine_tt_follow_up`,
  `quarantine_et_follow_up`), and the release closes a TT follow-up still open (her next ET
  dose is given as ET + TT). The ET follow-up gives each goat the ET dose the record left
  out: her dose 1, or her booster once her first ET dose since arrival is 14 or more days
  old (`quarantine_plan.et_follow_up_item`), and it is that dose's only duty: no ET + TT
  catch-up lists her for it, so a tetanus-only booster never leads to a second tetanus
  dose (quarantine-v2 round A, repair 2). A linked record whose target the app cannot read stores the
  duty's canonical target instead ("Enterotoxaemia (ET) + Tetanus (TT)" on the combined
  duties; on a round, its one vaccine or the one confirmed or chosen for it, or both
  halves of a confirmed combined ET + Tetanus vial), so every evidence reader counts it as
  the duty's own dose; its notes keep the text as entered ("Target as entered: …"), and a
  movement restriction it places keeps those words. Which programmes that dose counts for
  is `record_programme_names` (`programmes_given_by_task`), not the vaccines the duty asks
  for (`combined_product_components`): a quarantine ET + TT dose, linked to ET, shows ET and Tetanus
  given on the goat's schedule; a pre-kidding dose, linked to the pre-kidding course,
  counts for that course and, since hfu-08, for ET and Tetanus too (Q4: one vial of both,
  and her yearly ET and Tetanus dose), so her ET and Tetanus rows show it given, and the ET
  repeat guard (`dose_gives_et`) reads it as an ET dose. `HealthEventIn.schedule_components`
  (optional; exact programme names; only with a linked duty) carries the health form's
  ticks: the duty's vaccines only; both for a combined-product duty (on a pre-kidding duty
  too: Enterotoxaemia (ET) and Tetanus (TT), never the course name 'ET + TT pre-kidding');
  one vaccine for a herd round, or both halves of a combined ET + Tetanus vial the round
  asks for (linked to ET). It never confirms ET and HS in one record: a record is linked
  to one programme, and a round's credit of an earlier dose reads that link. An API record
  whose target text names both ('ET + HS') still covers both in the round and on the
  schedule, as before health-06; a later round's credit reads only its ET link.
- **Feed reorder reminder** (feeding-05): an ingredient is *low* while an alert level is
  set and its stock is strictly below it (`FeedInventory.below_reorder_level`; the stock
  page, the duty and the `FEED_REORDER` SMS share this one rule). New ingredients carry
  no level (NULL never alerts): the manager sets or clears one per ingredient on the
  stock page (`PATCH /api/feeding/inventory/{item_id}`, `feeding.rations`). The farm then
  has at most one pending `FEED_REORDER` duty, "Buy feed: N items below their alert
  level", routed to the Farm Manager (never the Feeder). Receiving stock, mixing, dry
  roughage dispensing or its cancel, a feed-purchase quantity correction and a changed
  level update its count in the same transaction; when nothing is low it closes itself
  (DONE with no completing user) and records why (`title_args.closure`): `stock` ("nothing
  is below its alert level") or `alert_level` (an alert level was changed or turned off, so
  the manager checks the stock before he stops buying). Neither says the stock is fine: an
  ingredient whose alert was just turned off may be at 0 kg. A reminder the manager marks
  Done or Skipped is not issued again that farm day; the next day it is, if stock is still
  low. Its "Open stock" link shows only the low items (`/feeding/inventory?low=1`).
- **Who a herd round targets**: every ACTIVE animal except a purchase batch's animals
  still in QUARANTINE. Those follow their batch's 45-day protocol (the day-4 drench and
  ET + TT dose 1, the day-11 PPR, goat pox and FMD dose 1, the day-25 ET + TT and day-39
  FMD boosters), so a round never asks for a second live-vaccine or deworming course on
  top of it. An animal imported straight into
  QUARANTINE without a batch has no protocol and stays a round member. Targets are
  KEY SHARE-locked in animal-id order, the same order every lifecycle writer uses. The
  round panel shows each target's bucket and how many batch animals were left to their
  protocol; an operator can still add any active animal with a reason, and the added
  animal gets the same credit for recent doses as the original cohort. Adding a batch
  animal still in quarantine also needs the box "The vet ordered this dose during
  quarantine" (`quarantine_acknowledged`; without it the addition is refused with 409):
  its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD, so a dose
  added by hand is a second one within days unless the vet orders one the schedule
  does not give. A goat within 7 days either side of her quarantine drench, or whose
  quarantine drench is still owed, is never added to a vaccine round (409
  `QUARANTINE_ADDITION_NEAR_DRENCH`, quarantine-v2 R11), whatever the vet ordered: her
  protocol gives the vaccine after the drench. An animal entered straight into QUARANTINE without a batch is added
  like any other. Once added, its row names its batch's pending protocol duty for each
  vaccine both ask (`also_asked_by` kind `batch`, `batch_duties_asking`, hfu-17), and a
  dose recorded through the round (or any dose of the duty's template dated from the
  batch's arrival) leaves the animal out of that duty's review and record
  (`batch_duty_doses`: `already_dosed`, `left_out` true); a duty every animal already had
  closes with an empty record. The day-4 ET + TT dose-1 step keeps the exact batch set:
  the herd's ET dose gave no tetanus, so it lists the animal marked (`left_out` false)
  for the vet to decide. quarantine-v2: every step's list is one rule
  (`services/quarantine_steps.batch_duty_list`, the review and the writer alike) judged on
  the record's dose day, and the review names every goat of the batch it leaves out and
  why (`not_listed`: an age not yet reached, a full quarantine drench already given, a dose
  already given, a booster not yet due, a course complete). quarantine-v2 round A, repair 1:
  a step whose list is empty on its dose day (every goat not listed, or deferred by the
  one deferral rule) closes with an empty linked record that saves no dose (one predicate,
  `quarantine_steps.closes_without_dose`, which the review returns as
  `closes_without_dose`), and the health page says why: "Duty closed: no goat on its list
  needed this dose today.", or, when goats were deferred, "Duty closed with no dose today:
  the goats left out get it later (on their catch-up day, or after release)."; a drench
  record whose every goat was ticked "Not drinking: drench later" saves no dose and says
  "Saved with no drench today: … not drinking — on tomorrow's drench catch-up.". A
  goat-list step (a catch-up or a follow-up) settles itself (`settle_goat_list_steps`, on a
  departure, at every sweep and before the release): it is system-skipped once nobody it
  names is left in the quarantine pen, closed DONE ("Given since: every goat it listed has
  had this dose") once every goat it names has had its dose since, and a goat who left is
  trimmed from it while it stays open. The catch-up planner (`services/quarantine_plan`)
  books a goat left out of a step on the first handling day the one deferral rule allows
  her, judged on the facts that day will have (a pending drench or ET-containing ask, a
  hold, her age). The planner and every record form read a goat's coming drench from one
  place (`coming_drenches` in `services/quarantine_steps`): a fluke drench or a re-drench whose
  day has passed still counts, as due today, until it is given or the owner skips it, and a goat only her last
  closantel keeps off the shed's re-drench counts the day of her own. An owed drench (a goat not drinking) is booked for the next day, and
  that booking keeps its day (due on it, shown overdue once missed, never moved on by a
  later sweep, repair 2), and
  when the owner skips that catch-up the vet gets a duty to decide her doses ("Vet: … owes
  … decide her doses"; its Done, or the owner's skip of it, answers for those programmes once and
  for all) and no drench is booked for her again; one row has one owner, so a
  goat ticked "Not drinking" twice running reaches the vet. FMD waits 7 days after an ET,
  ET + TT, tetanus or Black Quarter dose, and for an ET-containing dose listed for her (an
  ET follow-up, an ET + TT step still owed), but never for a tetanus follow-up
  (`FMD_SPACING_EXEMPT_STEP_KEYS`): with tetanus out of stock the batch still gets FMD
  dose 1 on day 11. While an ET-containing dose of hers is overdue no FMD catch-up is
  booked; when a guard (her quiet period, the Bakrid guard) stands before any day her FMD
  could be given, it is owed after her release instead (repair 2). A VACCINE record of batch scope must be linked to the batch's step
  while the batch has goats in QUARANTINE, as a pen record of the quarantine pen (422):
  their vaccines come from their steps, one goat at a time outside them. The drench steps
  tell the crew to leave out levamisole for a doe whose udder is filling; the fluke drench
  (triclabendazole) carries no "no albendazole" mark. The batch's
  release gives its animals back to the herd's rounds (`add_released_animals_to_open_rounds`
  in `health_rounds.py`, called by `complete_task` after the moves). Every open
  whole-herd round lists each released animal its own rule admits that day, with the
  reason "Released from quarantine (batch #N)", attributed to the releasing user, and
  credits it exactly like a hand addition: the protocol's PPR and deworming doses count,
  a lone FMD, ET+TT or Goat Pox dose counts while its booster date is still ahead, and
  CCPP stays asked, and HS unless the batch's protocol gave it. A round every member of
  which is then covered closes at once. No vaccine is given on the release day: the one
  deferral rule leaves each released goat off every list that day (RELEASED_TODAY, judged
  when a list is read and never stored), so a round she joins, and the catch-up round
  below, ask her from the next day (quarantine-v2 round A, repair 1, amendment A1, which
  rounds B to E keep).
  For a whole-herd round that ran while the batch was on the farm and closed DONE before
  the release, the herd had a dose the batch never got. Ran while the batch was on the
  farm means declared (its snapshot date, farm time) on or after the batch's arrival, or
  declared earlier but still open on the arrival day and closed (farm time) on or after
  it (hfu-13): how fast the herd was dosed must not decide whether the batch gets the
  dose. Closed means the day the round's last dose was recorded in the app (or the last
  animal it still asked was excluded), so a round dosed before the arrival but recorded
  after it counts as open on the arrival day: an early ask, never a missed one. The
  release then puts one catch-up round on the duty board, due that day
  (`quarantine_release_catch_up_round`, "Catch-up after quarantine (batch #N)"). It asks
  only for what the batch's protocol did not give (CCPP, and HS for a batch bought without
  it), and only the batch's
  animals that round did not list, past that round's age gate (HS: 4 months). No
  cadence round asks a vaccine the protocol does not give (cadence-jan27 removed the CCPP
  round, and since herd-vaccines-01-cadence the May round asks ET only), so a catch-up
  comes only after a round the farm declared itself for HS or CCPP. Example: the farm's HS
  round is declared on 1 May, a batch is bought on 5 May, the herd's last dose closes the
  round on 10 May, and the batch is released on 19 June: the release puts an HS catch-up
  round on the board on 19 June. If an open whole-herd round
  (for example last year's HS round, still open for one animal never dosed, which
  the release joins) also lists the batch, both duties ask, and a dose recorded in
  either counts for both (`credit_open_rounds`); each round's row
  names the other (also asked by), so give it once. The catch-up round is issued all the
  same (health-fu-01): skipping that overdue round must not leave the batch unasked until
  the next cycle. A batch gets at most one such round, and a replayed release adds nothing.
  Nothing is caught up for a SKIPPED round (the herd skipped it too), for a round
  declared and closed before the batch arrived (they wait for the next cycle, like any
  later purchase), or for a young-stock course round (the next month's course round
  takes released stock). So do not add batch animals to a round by hand before release.
  The round panel's note says which case applies (`quarantine_joins_on_release` on the
  progress read): an open whole-herd round takes them on release (those old enough for
  it), or, if it closes first, the release puts a catch-up round on the board; a DONE or
  VERIFIED one points to the catch-up round, for those old enough, and counts the
  batches bought by the day it closed; a SKIPPED, young-stock or catch-up round leaves them to a later round. Their
  protocol completes the FMD and ET + TT courses in quarantine (FMD on days 11 and 39,
  ET + TT on days 4 and 25; its Goat Pox dose is the whole course, with no booster since
  health-07), so no booster round lists a released goat for those boosters
  (quarantine-v2 round A). A goat whose booster her protocol left out (a deferral) is owed
  it after the release, as any deferred dose: on the owed-dose round of the first 1st or
  15th once her reason has passed (see [Young-stock course](#young-stock-course) for the
  booster rounds).
- **Departures leave open rounds**: an animal marked dead, sold or culled
  (`POST /api/animals/{id}/status`) leaves every PENDING herd vaccination or deworming
  round that still asks it for a dose (`leave_open_rounds` in `health_rounds.py`). The
  status change records an exclusion with the reason "Left the herd: dead on
  2026-03-14" (the status and the departure date), attributed to whoever recorded the
  departure, and a round with nothing left to record closes DONE under that person's
  name, as an exclusion on the round panel closes it. So a 1-kid FMD booster round
  closes when the kid dies, instead of staying overdue and feeding the overdue alerts
  for good. A round the animal had every dose of before it left keeps it as a dosed
  member, and DONE or SKIPPED rounds are not touched. The round panel says "Left the
  herd: Dead" (Sold, Culled) on the row of any target that is no longer active. The
  round task locks come after the animal's row lock and before its purchase batch, and
  the departure waits for a round another request is recording rather than skipping
  it. Leaving a manager's own recurring herd duty (started as a round) can close it and
  spawn its next occurrence, so that departure first takes the farm's manual-duty queue
  mutex, like every other transition that adds a duty. No route returns an animal
  to ACTIVE, so nothing re-adds one. Rounds a departure left open before this rule are
  settled by the repair in "Rounds opened before these rules" below.
- **Credit for recent doses** (hfu-08, [Clinical sign-off](clinical-signoff.md) Q1): when a
  round's cohort is declared on day S, each target whose latest dose of a required
  component still covers it until the programme's next whole-herd round is marked covered
  by that dose, by the template's credit rule (`precredit_rule`). For FMD, ET, PPR and Goat
  Pox (and HS, CCPP and Anthrax) it is the reach rule: the dose, read with any dose less
  than 14 days before it as one dose dated on the first, counts while its repeat date (the
  dose plus the template's repeat interval) reaches the programme's next whole-herd round
  after S less 28 days (`PRECREDIT_REACH_TOLERANCE_DAYS`). The whole-herd series is
  `WHOLE_HERD_SERIES` in `backend/app/services/herd_series.py`: FMD on 1 March and
  1 September, ET on 1 May, PPR and Goat Pox on 15 December, and HS, CCPP and Anthrax on
  1 May only on a farm that enables them (until then they look one repeat interval ahead,
  so only doses from the 28 days before the round count). Kids', booster, catch-up and
  outbreak rounds never count as the next round. So FMD and ET rounds credit only doses
  from about the 28 days before them (no adult goes more than one interval and 28 days
  between doses: FMD 6 months, ET 12 months), and a PPR or Goat Pox round credits an adult
  dose from about the last two years and 28 days (the 3-year cycle), so a government camp
  dose is not repeated. A farm's first PPR and Goat Pox rounds credit by the same rule
  and are never a next round. Deworming has no repeat since health-07 and its
  rule is `none`: a worm check credits no earlier drench, only its own (a drench given
  while it is open, wherever it is recorded, so a goat two open checks list is not
  drenched twice). A programme with no rule (the pre-kidding course, Tetanus, the drench,
  Black Quarter, Johne's) is asked by no herd round. Before hfu-08 every programme
  credited a dose dated within half its repeat interval (the `fraction` rule, deleted by
  health-08-worm-checks with `PRECREDIT_REPEAT_FRACTION`), and the next ask came a full
  cycle later: 18 months between ET doses, about 9 months between FMD doses.
  The dose may be a quarantine protocol dose, a department-camp dose or an earlier
  off-round dose. The coverage points at the real health event, and the panel marks it
  "covered by an earlier dose". A programme with a booster interval (FMD, ET and HS as
  seeded) needs two doses at least 14 days apart to be primed, the second on the booster
  date the animal's schedule page shows (first dose plus the booster interval). A lone
  first dose (a quarantine protocol's single ET+TT or FMD dose, a first camp dose, or two
  doses entered less than 14 days apart) is credited only while its booster date is still
  ahead of the day the cohort is declared, and its repeat date reaches the next round: the
  animal owes nothing before that date, and a second dose days after the first is no
  booster. From the booster date on, the lone dose is not credited and the round's dose
  is the booster, on its date or overdue (the schedule page then shows OVERDUE). So a
  round never asks for a booster programme's dose before the animal's booster date. PPR
  and Goat Pox have no booster. A PPR or Goat Pox dose given before 6 months of age
  (`JUVENILE_DOSE_MAX_AGE_MONTHS`; the known or estimated birth date) is credited only
  while the animal is under 7 months (`JUVENILE_CREDIT_MAX_AGE_MONTHS`): maternal antibody
  can blunt a young dose, so its first round from 7 months gives the second dose. Until
  then a vet's next-due date on that young dose (the 7-month second dose, say) keeps it
  credited while the date is after S: the dated-repeat floor below does not apply to it,
  so no round gives the second live dose before 7 months unless the vet's own date has
  passed. An animal with no birth date counts as an adult. Only the animal's latest dose
  of the programme counts, as on its schedule page. When the farm vet set a next-due date on that
  dose (the health form's "Next-due authority"), the vet's date decides, as it does on the
  schedule page: on a lone first dose it replaces the booster date, here and in the
  young-stock booster rounds (see [Young-stock course](#young-stock-course)); on a dose of
  a completed course, or of PPR or Goat Pox (no booster), it is a dated repeat. No duty
  asks a dated repeat on its date yet, so the round that asks it is the programme's next
  whole-herd round: the round credits it only once the date is more than 28 days after S
  and reaches that next round less 28 days (`dated_repeat_floor`), and otherwise asks for
  the dose now, early rather than months late. A breeding buck whose ET course ended on
  1 August 2024 with the vet's 1 August 2025 is asked by the 1 May 2025 round: 1 August
  2025 falls short of 3 April 2026 (the 1 May 2026 round less 28 days). The exception is a
  dose from the 28 days before S whose own repeat date reaches that round: it keeps its
  credit while the vet's date is more than 28 days ahead. A dose of 20 April 2025 with the
  vet's 20 August 2025 covers the 1 May 2025 round; its 20 August date then has no duty
  ([Clinical sign-off](clinical-signoff.md#known-gap-a-vet-set-next-due-date-on-an-already-primed-animal),
  known gap). An earlier dose never stands in for the vet-ordered one. A dose dated on
  the day the round judges is the round's own dose and counts whatever date the vet wrote
  on it: a dose given while a round is open is judged as of its own day
  (`credit_open_rounds`, and a void's re-credit), and one given on the morning the round
  is declared counts at its snapshot. So a breeding buck whose lapsed FMD course the farm
  vet restarts on 5 March 2025, with the booster date 21 days later, is covered by the
  open 1 March 2025 round, which never asks for a second dose days after the first (it
  would count for nothing: doses less than 14 days apart are one dose); his booster date
  then has no duty either (the same known gap), and his schedule page shows it. Leave the next-due
  date empty for a dose copied from a department camp slip, a seller's card or a
  certificate unless the farm vet sets one for that animal: a printed date shorter than
  the farm's repeat (PPR and Goat Pox 3 years, FMD 6 months, ET 12 months) can make the
  next round give the dose again (a PPR-EP camp dose recorded with the slip's yearly date
  is given again on 15 December). A pre-kidding ET + TT dose counts as an ET dose here
  (Q4), and an ET + TT dose can only credit ET, and the May ET round asks ET only. A round
  whose every target is already covered closes at once without anyone's name on it, so it
  still counts for its occurrence. Both
  clinical defaults here were decided on 18 December 2026
  ([Clinical sign-off](clinical-signoff.md) Q1 and Q3) and are built: the reach rule
  replaced the half-interval window (hfu-08),
  and live Goat Pox needs no booster, so health-07 cleared
  the Goat Pox template's booster interval; the schedule page and the rounds both credit
  a single Goat Pox dose.
- **Deferral while only quarantine stock exists**: if a farm's only animals are a purchase
  batch in quarantine, the sweep creates no vaccination or deworming round, because such
  a round could never be completed. After release, the next sweep creates the farm's
  first PPR and Goat Pox rounds at its next 1st or 15th session (or the 15 December
  rounds) and any missed round of the current cycle (due at its month end). Each is
  credited with the protocol doses that complete a course (PPR, deworming), and with a
  single FMD, ET+TT or Goat Pox protocol dose whose booster date is still ahead (a round
  every released animal is credited for closes at once). A round declared on or after
  that booster date gives the booster instead. A first purchase batch is therefore never
  asked for PPR or Goat Pox on arrival day, nor for a booster days after its protocol
  dose. On a farm with an established herd the rounds are not deferred: the release
  lists the batch in those still open and catches up the CCPP or HS of those that closed
  during the quarantine (see "Who a herd round targets" above). Rounds opened before
  this rule are settled by the repair in the next item.
- **Rounds opened before these rules**: a round declared before this rule and the
  young-stock age gate keeps its old snapshot (every animal that was ACTIVE that day),
  because a round is never re-declared, and nothing credited the doses recorded before
  the upgrade. It may ask a batch released after its protocol PPR dose for a second live
  dose, list kids too young for its live vaccine (the kids' course then doses them again
  at the first-dose age), list arrivals still in quarantine, and stay open for a target
  that has died or been sold. Its title may still say "— all animals", which the SMS
  digest shows. With the owner's consent, settle every open one with the dry-run-first
  `backend/scripts/repair_round_quarantine_targets.py` (`--farm-id N`, or `--all-farms`,
  then `--apply`; `--verbose` names the animals; see
  [Deployment](deployment.md#herd-rounds-opened-before-the-upgrade)). In one transaction
  per round it:
  1. excludes a target that has left the herd (dead, sold or culled) and still lacks a
     dose; a dose recorded before it left stays recorded;
  2. credits the doses already recorded, by the round's own rule on today's date, as an
     added animal is credited: a released batch's protocol PPR and deworming doses, and
     a lone FMD, ET+TT or Goat Pox dose while its booster date is still ahead (from that
     date the round's dose is the booster). A whole-herd round then credits each dose
     given on or after the round's due date as a dose recorded after the upgrade is
     credited: it is the round's dose even when today's window no longer reaches it (a
     primed doe's repeat FMD three months ago is not asked again). A dose from before the
     due date counts only when today's window reaches it; otherwise the round asks for it
     now, because that dose's repeat can fall before the next round and crediting it
     could leave the animal overdue with no duty asking. Only the animal's latest dose of the
     programme counts, and only while its schedule does not show the programme due again
     today: the round keeps asking when that dose's vet-set next-due date, its repeat
     date (the dose plus the repeat interval) or, for a lone FMD, ET, HS or Goat Pox
     dose, its booster date has come (the round's dose is then that overdue dose). A
     kids' course dose (FMD, PPR, Goat Pox, ET) given more than 14 days before the
     first-dose age, by a known or estimated birth date, is no valid dose and is not
     credited, by today's window or since the due date, nor does it prime a later lone
     dose whose booster date has come;
  3. settles batch quarantine arrivals. Exclusions are permanent, so it acts only on a
     round the protocol fully settles (PPR, Goat Pox or deworming, none boosted since
     health-07): owner-attributed exclusions for the arrivals still in quarantine, or a
     skip when the round's whole cohort is in quarantine. Every other round (CCPP, ET+HS,
     FMD) keeps them and is
     reported as `manual` for the owner. Do not exclude the arrivals from a round whose
     `not_settled_by_protocol` lists CCPP or HS (the CCPP and ET + HS rounds): an
     exclusion is permanent, because the release never re-adds an excluded animal and no
     catch-up round follows for a round that listed it. Leave them listed and dose them
     through the round after release. (Since herd-round-deferrals-and-spacing an exclusion
     of kind OTHER, the repair's and the round panel's default, leaves the dose owed: an
     owed-dose round asks it at a 1st or 15th unless a dose of the programme settles it, as
     the protocol's doses do for the rounds this step settles.) From a round that asks them only for FMD or ET,
     excluding the arrivals is safe: their protocol gives the priming dose and
     the young-stock booster rounds ask for the booster after release. Dosing them
     through the round after release, on or after the booster date on the animal's
     vaccination schedule, is also fine;
  4. excludes kids with a known or estimated birth date below the round's first-dose age
     (FMD, PPR and Goat Pox 4 months, ET + HS 4 months, a CCPP round 3 months, as the
     fixed snapshot leaves them out). The kids' first-dose round of that age lists them.
     A deworming round keeps its members here. A quarantine arrival it excludes no longer
     counts in the `manual` report;
  5. completes a round with nothing left to record;
  6. gives a round still open the title the fixed code gives it: a cadence round its
     current title ("FMD vaccination round (September 2026) — listed animals only (young
     kids get it in the kids' rounds); …"), and a round from before title keys whose
     vaccine gates by age "— listed animals only (young kids get it in the kids' rounds)"
     in place of "— all animals", keeping its year. An ET + HS round from before title
     keys gets "— listed animals only (kids too young for ET get it in the kids'
     rounds)", as the keyed ET + HS title said before herd-vaccines-01-cadence made the
     May round ET only: the kids' rounds give ET, not HS. A keyed ET + HS round from
     before then gets the same words in place of "— all animals", not the May round's
     ET-only title (a repaired title never names other vaccines). A
     CCPP, HS or deworming round from before title keys keeps its words: the kids' rounds
     do not give those.

  Every exclusion, skip and completion is attributed to the owner. A target added with a
  reason (by hand or at a batch release) is never excluded; one that has since left the
  herd is reported so the owner can exclude it on the round panel. A round not due yet is
  left unchanged: run the repair again on or after its due date. Closed rounds stay
  history, and a second run changes nothing; a run that stops part-way keeps the rounds it
  already applied.
- **Young-stock course and the herd-round age gate**: see
  [Young-stock course](#young-stock-course). In short, a whole-herd round leaves out kids
  younger than its programmes' first-dose age and kids the course takes care of
  for every programme of the round, an animal is never left out of a round for a
  programme nobody else asks it for, and a dose recorded for an animal counts in every
  open round that lists it. A whole-herd round whose cohort is empty for these reasons
  is not created yet (the late backfill issues it once someone can join it, crediting
  the doses the course gave).
- **Restart-safe maintenance**: cadence and hourly alert scans advance bounded keyset
  pages using PostgreSQL checkpoints. A separate transaction excludes concurrent
  schedulers while farm work commits independently. Only a finished page advances the
  cursor; crashes repeat idempotent work. An hourly scan is marked complete only after
  exhausting its farm rotation.
- Workers see only duties assigned to their role or to them; completing a duty stamps
  `completed_by`/`completed_at` — who did what is recorded, and when the work was done:
  the worker tablet sends the moment of the tap or offline draft (`performed_at`,
  duties-02), which the server takes within the last 7 days and at most 5 minutes ahead,
  never before a scheduled duty's due date nor before the duty existed or was sent back;
  otherwise the time the request arrives. A skip's `skipped_at` follows the same rule, and
  that time's farm day dates the duty's animal moves (never before the animals' last
  recorded move, nor inside a movement restriction cleared after the work, nor before a
  record dated after the work that the move depends on: for a quarantine release, a
  kidding, pregnancy confirmation or loss of a doe it releases, a goat of the batch or a
  kid born in its quarantine leaving quarantine, a released kid's dam leaving the herd, or
  any health record for the whole batch; for a weaning, a kid of the litter leaving
  Recovery or the herd there, and, when the dam rests, any other offspring still suckling
  on the work day doing so), the re-breed prompt and the series' next occurrence. The Farm
  Manager (`tasks.view_all`, duties-03) sees the whole team's open, overdue and finished
  duties on the duty board and the dashboard, and may complete or skip one for the crew
  (recorded as theirs); their tablet board still shows only their own.
- **Cleaning verification loop**: CLEANING duties marked done wait in the *Awaiting
  verification* tab until a `tasks.verify` holder **verifies** them (→ VERIFIED,
  attributed) or **rejects** them with a note, which sends them back to the worker's
  list. Someone other than the completer must verify (the farm owner is exempt).
  Verification checks the work without delaying the schedule: a recurring cleaning's
  next occurrence already exists from its completion, so a daily scrub verified the
  next morning stays daily. A rejected occurrence returns to the worker with the
  verifier's note, next to the series' next occurrence, and creates no extra one:
  redoing or skipping it adds no date (duties-01).
- Form-linked duties (ultrasound, kidding, vaccination, deworming) can only be completed
  through their record forms, not the task list's complete button:
  `POST /api/tasks/{id}/complete` answers 409 "Use the linked form to complete this
  duty". Every duty the API returns says so in `requires_form` (duties-05), computed by
  the same rule the route refuses by (`api/_shared.py::task_requires_form`): a duty with
  a form link (`action_url`), or a generated duty in one of those categories whose link
  is gone. The worker tablet shows such a duty no Done and no Skip, only a Record button
  named for the job; the duty board shows its form link, or a hint, instead of Complete.
- Key records (bucket moves, health events, feeding, weights, breedings, kiddings,
  transactions) carry `created_by_id` for attribution.

### Medicines and withdrawals

A farm registers each medicine and vaccine it buys from the label (the Medicines page,
`/api/health/medicines`: route, composition, ticked active ingredients and their
strengths, the label's meat withdrawals, a vaccine's programmes); a strength in mg per ml
that matches none of the figures the product's composition states for that drug (its name's,
when the composition states none) is refused, so a label's percentage typed as it stands
never scales a dose, and a bolus, tablet, capsule, powder, granules or paste takes no
strength in mg per ml at all; a product is never edited, only archived. A health record links the products of one handling
(`health_event_products`, with `given` false for a goat left out of one) and stores the
substances that goat was given. A goat may be left out of one product of a pen record
(never on a vaccination; each goat keeps the record's dewormer, or on the anti-coccidial
drench its coccidiosis medicine; a vaccination counts only for the diseases its registered
vaccines protect against and is never a coccidiosis treatment). The server fills every dosing record's sale hold from the
medicine register's rule (`backend/app/models/medicine_reference.py`): the label's goat
value, the goat table or the off-label term, counted from the last dose day, raised freely
and lowered only on a vet's authority (a medicine recorded as given by another route than its
registered one holds for the longer of the two routes); a record naming no medicine holds by
default unless a treatment says none was given. A drug banned for food animals is refused, or held long when
it was already given. Each goat's cautions (salicylanilide spacing, the closantel limit,
albendazole for females, levamisole late in pregnancy or with an organophosphate,
non-pyrethroid acaricides, one drug given twice, the Bakrid lot) are answered before the
write by leaving the drug out for that goat, leaving her out, or 'Given anyway'; a course
recorded once is a dose of each of its medicines on each of its days, and the cautions about
a drug judge every one of those days. A goat's doses are counted per source: two of a
record's medicines that give one drug are that drug twice, so the doses show it once, and
levamisole on a day the goat already had it is a second dose that day. The record form's medicine check shows the hold, the doses by weight, the
drench pairs and the procedures before anyone doses; a sale shows an FMD dose's
carcass-blemish caution. An antibiotic, a pain and fever medicine or a tick fever medicine
is recorded with the prescribing vet and the prescription's reference; a reserve antibiotic
(the EMA's AMEG categories) also needs a culture result or the vet's written reason, and
only a culture result where the register says so. A record without that paperwork is saved
only as already given, and the vet gets a duty to review it; a seller's dose carries the
seller's prescription. Every drug India bans for animal use is refused like the drugs
banned for food animals, and goat withdrawal floors raise holds, never lower them. A pen's
tick treatment records the goats counted before it (`tick_checks`); their recheck decides
whether the drug worked, and a failure moves the farm to its next tick drug and re-treats the
pen. A quarantine batch's tick treatment is checked the same way. Its tick duties name the
batch but are not duties of its quarantine protocol, so they never hold its release as the
protocol's own duties do, nor the owner's correction out of quarantine, and the manager can
skip a recheck whose days have passed; whether ticks hold a batch's release is the quarantine
protocol's own rule. A failure of the quarantine pen's or a batch's treatment re-treats its goats where they
are: in the quarantine shed by the shed's own skin treatment, which holds the release like any other
(see 'A treatment the ticks survived' above), and the pens they are in once they have left it by those pens'
own re-treat duties, which name who was left out of the failed treatment, never a late-pregnant or kidding
pen, whose does are spot-treated (with all of them in such pens, the duty names their batch, never the
quarantine pen another load may stand in by then); a batch re-treat still open when the batch leaves quarantine
is done on the pens its goats went to. Each goat's dose basis is stored with the product it
came from. The values are the checked tables of [Clinical sign-off](clinical-signoff.md).

### Voiding a wrong health record

A health record is append-only: a wrong one is voided
(`POST /api/health/events/{event_id}/void`, hfu-09), never edited or deleted. The record
keeps its row with `voided_at`, `voided_by_id` and `void_reason`; the health log, the
animal's health list and their counts keep showing it, struck through. Every dose,
withdrawal, schedule, round and chronology reader ignores it (`live_health_event`;
`tests/test_health_void_readers.py` checks each statement that reads health records).
`entry_id` names the first record of the submission each record was entered with, so a
whole pen entry can be voided at once.

- **Who.** `health.manage`, and then the farm owner (any record, any day) or the record's
  creator on the farm day it was entered, for a record with no withdrawal through today
  and no suspected scheduled disease. A withdrawal through today or later needs
  `lift_withdrawal_acknowledged`. A replay of the same `Idempotency-Key` returns the first
  answer. `POST /void-preview` runs the void and rolls it back: the dialog shows exactly
  what the void will do.
- **Which programmes a record is a dose of** (`record_programme_names`, the one definition
  the schedule page, the void, its catch-up and the quarantine sets share). A record linked
  to a schedule programme counts for it and for every schedule programme its product or
  target names: a quarantine ET + TT step's "Enterotoxaemia (ET) + Tetanus (TT)" record, linked
  to ET, is the yearly Tetanus dose too, and a TT-linked "ET + TT" is an ET dose. A record
  linked to the pre-kidding ET + TT course counts for that course and, since hfu-08, for ET
  and Tetanus as well (Q4). A record linked to none counts for every programme its text
  names. The per-animal schedule page
  reads these doses (`load_dose_evidence`), so it shows TT given for a bought goat's
  quarantine ET + TT dose. The quarantine protocol is read the same way: its steps give
  deworming, PPR, ET, TT, Goat Pox and FMD, and HS for a batch bought with HS in its
  protocol (`quarantine_protocol_programmes`). quarantine-v2 (R9): a seller's vaccine
  record (`given_before_purchase`) with no certificate number and no `seller_card_seen`
  is history only: it counts for no programme (`seller_unverified`, and
  `counted_dose_clause` for the readers that join templates).
- **Rounds.** Coverage citing a voided record is removed; so is an open round's credit of a
  live dose that a voided record primed (a pen entered twice, the older copy voided: the
  newer copy may now be a lone dose past its booster date), re-checked by the round's own
  rule. An open round then re-credits the goat by its own rule and from a live same-day twin
  of the voided record (a duplicate entry): for the round's own dose however that twin was
  typed; for a dose it credited from before she joined, when its own rule, counting the twin
  as that dose, still admits it (so a pen entered twice as "PPR" and as "PPR + Goat Pox" stays
  covered, while a copy left as a lone dose past its booster date is asked again).
  A DONE or VERIFIED round stays closed, as history.
- **Asking again.** For each active goat and each programme (or vaccine on no programme)
  the voided records gave, in this order: a programme that never repeats (the pre-kidding
  course, the anti-coccidial drench) or a vaccine on no programme (Rabies) is covered by a
  live same-day twin, else reported; an open round or a pending quarantine duty of her
  batch that will dose her asks it (nothing more); her schedule shows its first dose not
  due yet: reported (age); she does not owe it: nothing; else she owes it. A goat a round
  excluded for that vaccine (the vet's hold), a quarantine arrival whose batch schedule
  never gives it (HS, CCPP: not before the release unless the vet says so), and any
  deworming are reported, never asked. Otherwise, with ask-again ticked, she goes on a
  herd-level catch-up round due today (`health_record_void_catch_up_round`, "Catch-up
  after a voided record"), one per distinct set of what its goats owe, at most 1,000 goats
  each; with it unticked she is reported. Every report names its reason (`unasked`).
- **The two rules and the anchor.** "Owes it" is decided by one function
  (`catch_up_pair_standing`) the void decides with and the catch-up credits with. By her
  own schedule (the schedule rule): the schedule row is overdue, unknown, or due today or
  earlier. A dose a CLOSED herd round lost (and no open round lost) is also judged as that
  round judged her on the day it took her in (the herd rule, anchored on that day, stored
  in the catch-up's `herd_anchors`): owed when that round would not have counted any of her
  live doses then nor any she had since, or her schedule asks it. The catch-up credits a
  goat by exactly her rule and anchor, so a right dose recorded after the void, with its
  true earlier date and however it is typed, closes her ask exactly when it would have
  stopped the void from asking. The one exception: a vet-set next-due date on her latest
  dose can make a dose recorded later turn the programme due.
- **Combined vial.** A round asking both ET and TT (in practice a void's catch-up) takes
  "Enterotoxaemia (ET) + Tetanus (TT)" as one pen review and one record, linked to ET,
  which covers both. ET + HS stay two separate records.
- **ET vet checks.** A pending vet check about two close ET doses, one of which no longer
  stands, is closed (skipped by the voiding user, "One of the two ET doses this check
  names was voided"), and the goat's pending pre-kidding duties' ET clause is refreshed.
- **Withdrawal, restriction, ledger.** The sale and cull guards and the dashboard stop
  seeing a voided withdrawal. A voided suspicion's movement restriction and its PLACED
  action stay until cleared (`POST /api/health/restrictions/{id}/clear`); for the
  breeding hold that episode dates from when it was keyed in. The entry's expense is
  voided and re-booked for its live records when they still add up to it; otherwise it is
  left as booked (`ledger_adjusted` false).
- **Downgrade.** The older release has no void: the downgrade deletes the voided records
  (except a voided suspicion an immutable restriction action cites), skips pending void
  catch-up rounds, and loses the void reasons and entry grouping.

## Vaccine deferrals and owed doses

One rule decides who waits for which vaccine, on every vaccine list
(`backend/app/services/vaccine_deferrals.py`, built by herd-round-deferrals-and-spacing):
the herd rounds, the kids' and booster rounds, the owed-dose rounds, a purchase batch's
protocol duties, a goat's own vaccine duty and a one-goat or pen record. It reads no
database: `load_deferral_facts` in `backend/app/services/health_rounds.py` loads each
goat's dated facts (her pen moves, services and their outcomes, kiddings, scans, doses,
open asks, disease holds, "Not fit today" marks and the Bakrid lot), and `deferral_for`
returns the first reason of `DEFERRAL_RULES` that applies on the day judged, with the day
the dose is owed from (always after that day). The reasons, their vaccines, their lists
and their owed days are the deferrals table of the
[Clinical sign-off](clinical-signoff.md); the crew's procedure, and the only list of the
reasons in words, is [Before you vaccinate](field-workflows.md#before-you-vaccinate).

- **Rows.** A list that leaves a goat out writes an append-only row in `vaccine_deferrals`
  (one per list, goat and vaccine: its reason, the day, the day the dose is owed from and
  the facts behind it). On a round the row settles that unit: the round no longer asks
  it, counts it apart ("left out of a vaccine for now"), and closes when every unit is
  covered, deferred or excluded, attributed to nobody when the last unit is deferred.
  The cadence sweep refreshes every open round's unsettled targets each run
  (`refresh_round_deferrals`), so a quiet period, a service or a hold that starts after
  the round was declared still leaves the goat out on its day.
- **Records.** A record dosing a goat the rule leaves out on its dose day is refused
  (409 VACCINE_DEFERRED, with her tag and reason) unless it names her in
  `vaccine_deferral_given_ids` (the "Vaccinated anyway" tick for a dose already given),
  and her record keeps the reasons it overrode (`deferral_reasons`). A purchase batch's
  duty leaves deferred goats out of its exact set; `POST
  /api/health/events/vaccine-deferral-check` answers the one-goat form.
- **Owed doses.** A deferral row of any list but an owed one, and an exclusion of kind
  OTHER from a VACCINE herd round, leave the dose owed (`owed_doses`); the latest such
  source is the anchor. A list skipped by a person, or holding an ending exclusion of the
  goat, owes none of the doses it left out; a dose an earlier list left out still stands
  (a skip is about the list: the herd skips that round's dose). It is settled by a dose of
  the programme on or after the day it was deferred (or one the list's own credit admits,
  entered late), or by a waiver: a NOT_ELIGIBLE or NO_DOSE_OWED exclusion of the goat on
  any VACCINE herd round, owed or not, for a vaccine of that round she has no coverage of
  there, recorded on or after that day. A waiver is about the goat, so it settles every
  source of that vaccine dated up to it and the anchor never falls back past it; a list
  that leaves her out later owes its own dose again. On the 1st and the 15th of a month
  the sweep issues the owed-dose rounds (`_ensure_owed_dose_sessions` in
  `backend/app/services/cadence.py`, title key `owed_vaccine_dose_session`, a cadence
  herd series), judging each owed dose again that day: clostridial vaccines first, then
  the others, then FMD a week after an ET dose or ask; one round per vaccine group, an
  animal owing ET and tetanus getting one ET + TT; never a goat in purchase-batch
  quarantine, and never a dose another open round or her own duty already asks. In
  February, June, August and October the drench-spaced vaccines (PPR, Goat Pox, FMD, HS,
  CCPP) wait for the 15th; the Bakrid lot's doses come on the catch-up day. An owed round
  lists exactly the goats it was issued for: nobody can be added.
- **Sale males and FMD.** A male ready for sale (`fmd_sale_stock_clause` in
  `backend/app/services/dashboard.py`: MALE_KIDS, 8 months or older, 24 kg or more, not
  kept as a sire) gets no FMD for 60 days after the first list since his last FMD dose
  that left him out: one hold per FMD chain, binding the herd, kids', booster and owed
  lists alike, so a monthly young-stock list never pushes it out (`market_holds`, read as
  of the day judged). A weigh-in under 24 kg or a withdrawal does not end it, unless the
  withdrawal still runs 59 or more days past the day (no sale can fall within the 60
  days); keeping him as a sire or moving him out of MALE_KIDS does. A list a person
  skipped holds nothing, as it owes nothing.
- **Exclusion kinds.** A round's exclusion has a kind (`exclusion_kind`): OTHER (the
  default: the dose stays owed), NOT_ELIGIBLE (the vet's decision, or too young: owed no
  more), NO_DOSE_OWED (the owner only) and LEFT_THE_HERD (written by a death, sale or cull,
  never by hand). A worm check takes OTHER only. NOT_ELIGIBLE and NO_DOSE_OWED are taken
  on whichever VACCINE herd round they are recorded, owed or not, and end the goat's ask
  for each of that round's vaccines she has no coverage of there on every other open
  herd-level round that took her in before the decision (`ended_by_decision_clause` in
  `backend/app/services/health_rounds.py`, read wherever a round's unit is settled): that
  round's other vaccines stay asked (a combined ET + TT owed round given an ET decision
  still asks her tetanus), its panel says why (`ended_elsewhere`), and a round whose last
  unit it ends closes, attributed to the person who decided. A round that takes her in
  after the decision asks again. An OTHER exclusion recorded afterwards on a round whose
  ask the decision had already ended (the crew's 'not found') owes nothing for the
  vaccines it ended, only for that round's others (`_exclusions_on_ended_asks` in
  `backend/app/services/health_rounds.py`), as such an ask gets no deferral row.
- **Not fit today.** `POST /api/health/fitness-marks` stores the crew's marks
  (`vaccine_fitness_marks`: eyelid score 4-5, bottle jaw, body score under 2, a fever of
  40.0 °C or more with the temperature taken, or dull and sick), on a vaccine duty or
  none. A mark keeps the goat off the vaccines its signs stop (a killed vaccine only for a
  fever or illness) for 14 days (7 for a fever or illness on a batch's dose day), and a
  second failure gives the vet a duty to examine her (`add_fitness_vet_reviews`). The
  owner, or whoever recorded a mark on its own day, can void it
  (`POST /api/health/fitness-marks/{id}/void`); every Not-fit panel lists its goats' open
  marks of the last 14 days (`GET /api/health/fitness-marks`, each with `can_void`). The
  void requires an `Idempotency-Key` (a request without one is refused before any work)
  and the mark accepts one; the app's transport sends both, so a retry after a lost
  answer replays the first answer instead of being judged again.

## Young-stock course

The seeded vaccine templates carry each programme's tier, first-dose age and booster
interval. The cadence sweep turns the core kid programmes into herd-level VACCINE
rounds on the duty board, once per calendar month (the current month only; a month
without a sweep is not backfilled). The course is the CORE programmes with a first-dose
age (health-07): FMD, PPR, Goat Pox and ET; a CONDITIONAL programme (HS, CCPP) never
joins it. The ages are the seeded template values. On 18 December 2026 they were decided as
ET at 2 months with a booster 28 days later (for a kid of an unprotected dam, at 7 days old
and 28 days later instead), and FMD, PPR and Goat Pox together at 4 months with an FMD
booster 28 days later, plus a second PPR and Goat Pox dose at 7 months when the first came
under 6 months ([Clinical sign-off](clinical-signoff.md) Q6). health-07 seeded those ages
and boosters, kidding-litter-and-colostrum built the day-7 ET duty of a kid without
colostral protection (see "Colostral ET protection" below), and
dated-repeats-and-young-stock-guards built the second dose and the steps' give-from day,
the last of the clusters that build what changes them.

| Round | Programmes (seeded) | Who it targets |
|---|---|---|
| First vaccinations at 2 months | ET | Animals whose birth date plus 2 months falls no later than the 1st + 7 days and at most 240 days before the 1st (120 before hfu-08), still missing ET |
| First vaccinations at 4 months | FMD, PPR, Goat Pox | The same window at 4 months, still missing one of the three |
| Booster and repeat round | FMD or ET (one round each) | Animals of any age whose course is unboosted (one dose once doses less than 14 days apart merge into the earliest) and whose booster date falls in the same window: the vet-set next-due date on the course's doses when one has it, otherwise the first dose + 4 weeks (the schedule page shows it as next due and booster due either way); a booster on a vet's date is never asked before day 14. A doe in her vaccine quiet period (14 days before her expected kidding date to 14 days after kidding; with no kidding or loss recorded, to 18 days after her expected date) is listed, and a deferral row leaves her out from the day her quiet period starts: her booster is owed at the first 1st or 15th after it. PPR and Goat Pox, live vaccines, have no booster. Since dated-repeats-and-young-stock-guards it also lists a boosted course's dated repeat in the same window (see "Dated repeats" below) |
| Second PPR and Goat Pox at 7 months | PPR, Goat Pox | Kids whose birth date plus 7 months falls in the same window, with a valid dose of either given under 6 months and none since, and no PPR or Goat Pox dose, either one, in the 28 days before the round's day (so both are given in one handling); no round from June to September; a male ready for market (8 months, 24 kg) is left out unless the festival hold keeps him for Bakrid. A kid missing one of the two is asked its first dose of it on the same list |

- **Timing.** A round declared on the 1st takes animals due up to a week ahead, so a
  first dose can be given up to 7 days before its age and a booster up to 7 days early
  (21 days after a dose rather than 28, or up to 7 days before the vet's date, though
  never before day 14 after the dose). An animal due after the 8th waits for the next
  month's round, up to about 3 weeks late. The 240-day catch-up (hfu-08, register Q6)
  picks up kids already past their age, ET to about 10 months and the 4-month vaccines to
  about 12; older animals without a valid dose fall to the next whole-herd round. A round
  keeps the list it was declared with: an animal registered, or a lone dose recorded,
  after the month's round was declared is not on it, and no kids' or booster round asks
  for that dose when next month's window does not reach it. At go-live,
  `backend/scripts/report_vaccination_gaps.py` lists four things: first doses no round
  will ask; first doses due this or next month, with the round that asks; boosters due,
  with the round that asks; and lone doses past the booster rounds. It offers a round to
  add an animal to only for a grower or kid not excluded on purpose, and names a round's
  deliberate exclusion on any line it bears on (see
  [Field workflows](field-workflows.md#going-live-with-health-records)).
- **Give-from day.** In a worm-check month (February, June, August and October, whose
  checks drench the kid pens by the 3rd and every other pen by the 5th) a round asking
  FMD, PPR or Goat Pox comes on the 10th and asks what is due by the 8th (the window stays
  counted from the 1st; `give_from_day` in `backend/app/services/young_stock.py`); the ET
  rounds stay on the 1st. The 10th is 7 days after the kid pens' drench and 5 days after
  the other pens': an older goat on such a list drenched on the 4th or 5th shows the
  drench-vaccine soft warning (owner item R41 in the
  [Clinical sign-off](clinical-signoff.md)).
- **Dated repeats.** The booster and repeat round asks a boosted FMD or ET course again
  on its dated repeat: the vet's date on the course's latest dose (a date by the 8th in
  that month's round, a later one in the next month's), else, for ET, the farm protocol's
  date. The protocol gives a meat male (a male not in the breeding pen who has never served)
  ET 3 months after the dose that completes his course and then every 4, and a young
  female (the kid or foundation pen with no open service, or a kid with her dam in the
  recovery or quarantine pen) ET every 4 months. A farm-protocol date is always the 1st of
  a month, never before the first 1st at least 15 days after the latest dose, and no round
  asks a dated repeat sooner than 15 days after that dose. The vet's date always wins. An
  early course (a kid of an unprotected dam dosed at 7 and 35 days) does not start the
  protocol's clock: the kid is asked again in the month it turns 2 months. The record route
  writes the protocol's date on the dose that sets it (next-due authority "Farm protocol:
  finisher ET" or "Farm protocol: grower ET"), so the schedule page shows it; a pre-kidding
  ET + TT dose gets none. A whole-herd FMD or ET round credits a boosted course's vet date,
  or a written protocol date, while it is more than 28 days after the round's day.
- **Bakrid.** A Qurbani-lot male's ET repeat or booster whose month's round week falls in
  the 28-day hold before Bakrid is pulled into the last kids' round before the hold, from
  15 days after his latest dose; FMD is never pulled forward, and his doses held by the
  guard are owed on the catch-up day. A lot male whose only ET dose is less than 15 days
  before that round has no ask before the hold (a named gap: the round after the hold lists
  him). On the dose day each open list's deferral refresh leaves out a lot male whose hold
  has opened. In the week before his 60 days without FMD (Bakrid - 67 to Bakrid - 61) a
  lot male's FMD goes first: his ET, ET + TT, tetanus or Black Quarter dose waits 7 days
  after his FMD dose, or after the day his FMD is still due and possible before the hold
  (his own ET duty and a wound tetanus excepted), and on each day after the last regular
  FMD session before the hold a lot-only "Owed FMD doses" round asks the FMD he still owes
  (`_pre_hold_fmd_festival` in `backend/app/services/cadence.py`). A clostridial dose
  actually given in that week before any list asks his FMD still costs it (the named
  residual R43).
- **FMD after an ET step.** On a kids' or booster list, an ET, ET + TT, tetanus or Black
  Quarter dose given that month, or one an open list asks, holds the kid's FMD to next
  month's kids' round day, once per FMD dose; until that day no list gives it. On every
  other list FMD waits 7 days after the clostridial dose. For a Bakrid lot male the
  month-later hold never pushes his FMD past his 60 days without FMD: the 7-day spacing
  applies instead.
- **Second dose.** The second-dose round's floor reads both live vaccines: no PPR or Goat
  Pox dose, either one, in the 28 days before its day, and a dose of a component under 28
  days old is credited, never asked again; PPR and Goat Pox given on different days less
  than 4 weeks apart are warned (`live_doses_near`), never refused. The June to September
  block is judged by the dose on its dose day (`juvenile_second_dose` in
  `backend/app/services/vaccine_deferrals.py`): a PPR, Goat Pox or unnamed dose to a goat
  whose every valid dose of it was given under 6 months waits on the herd, kids', booster,
  owed and record lists, owed from 10 October; a round a person declares (no title key)
  is never held, nor a first dose.
- **Valid dose.** A dose counts for the course only if it was given no earlier than 14
  days before the programme's first-dose age (7 for the live PPR and Goat Pox vaccines,
  so a camp's PPR dose at 3.5 months is repeated at the 4-month round); a 2-month FMD dose
  is not a first dose. An animal with no recorded birth date has no age to check, so any
  dose counts. The schedule page applies the same window and, since health-07, the rest
  of the one counting rule (`backend/app/services/vaccine_course.py`): doses less than
  14 days apart are one dose, a dose 14 or more days after the earliest completes the
  course, and below the window an early course's dated primary counts (an inactivated
  vaccine with a booster dated 14 to 42 days later; for ET only for a kid whose dam was
  not protected); a dose given too young that does not count is flagged on its row.
  Since hfu-08 the kids' and booster rounds apply the same rule (`_valid_dose` and
  `course_unboosted` in `backend/app/services/young_stock.py`), and they count a dose
  below the window exactly when the kid's schedule page counts it: `with_early_courses`
  loads the schedule's own counting (`counted_schedule_doses`) for every animal with a
  dose below the window that carries a dated booster. For ET the dam's protection (an
  ET-containing dose 14 to 56 days before kidding that followed an earlier one by 14
  days) is read from every record the schedule reads as ET: an "ET + TT" vial recorded
  under Tetanus, an "ET + HS" under HS and a pre-kidding dose count; an unlinked record
  whose text names no programme ("Covexin 8", a Telugu-only name) does not, so record a
  vaccine that contains ET toxoid with "ET" in the disease target or under Enterotoxaemia
  (ET). A kid's own "ET + TT" vial recorded under Tetanus counts as its ET dose. A second
  dose given days after the first leaves the booster due. A pre-kidding ET + TT dose is
  an ET dose (Q4).
- **Credit.** A first-vaccinations round credits each programme the animal already has a
  valid dose of (a department-camp PPR dose, say) and asks only for the rest; the
  booster is the booster round's job. A booster round credits an animal already
  boosted (a dose at least 14 days after an earlier valid dose) unless the round asks its
  dated repeat (its latest dose 15 or more days old), and an unboosted course
  whose booster date (the vet's date when set) is more than a week after the day it is
  credited, or whose first dose is less than 14 days old: an animal added to the round by
  hand (a released arrival a few days after its quarantine dose) is then not asked for
  its booster weeks early, and the booster round of a later month asks for it. A booster
  round thus asks for a booster from a week before its date, never before day 14,
  whether the animal is in its cohort or added by hand. Coverage points at the real
  health event.
- **Recording.** Each programme is recorded on its own, per pen, as for any round of two vaccines:
  pick the component in the round panel, review the pen, record. The vaccines of one
  round can be given on separate visits if the vet wants them spaced; the round closes
  when every target has every programme, a deferral or an attributed exclusion.
- **Purchased stock.** A dose the seller gave before the purchase (from the seller's
  card) is recorded on the animal with the health form's "Given before this animal was
  bought" (`given_before_purchase`): one bought animal's unlinked vaccine or deworming
  record with no cost, dated on or before its purchase date (quarantine-v2 R9: the
  purchase day too) but not before its birth date. The record route refuses the flag for
  an animal with no purchase date (born on the farm) and for a dose dated after the
  purchase date, which is the farm's own, and the form offers the box only where it
  applies. The flag and the 'card seen' tick (`seller_card_seen`) are set when the record
  is written and never change. The record's meat withdrawal is set from the seller's dose date by the farm's rule; a
  later date on the seller's card raises it, and an earlier one needs the vet's authority.
  One that runs past the purchase holds the sale and cull like any other withdrawal, and
  one that ended before the purchase matches no sale date. A seller's vaccine with its
  certificate number or the card seen counts as any other dose, in the course, the herd
  rounds' credit and the schedule page; one with neither is history only (quarantine-v2
  R9 (3)); a seller's dose never counts for a quarantine step or its release. A
  purchase-date correction keeps a flagged record on or before the purchase date: it is
  refused when the new date would fall before one. The quarantine protocol gives one
  ET+TT, Goat Pox and FMD dose each, and the ET + TT and FMD boosters. After release, a lone
  dose (a booster the quarantine could not give) gets its booster round in the month its booster
  date falls if that is by the 8th, otherwise the next month. Released animals added by
  hand to an open booster round are asked for the booster only from a week before its
  date (see Credit).
- **The vet's date.** When the farm vet set a next-due date on an animal's only valid
  dose (see Valid dose; the health form's "Next-due authority"), that date is its
  booster date on the duty board, as on the schedule page (Next due and Booster due):
  the booster round of the month it falls in (by the 8th, otherwise the next month,
  and never before day 14 after the dose) lists the animal, and the herd rounds credit
  the lone dose until that date (while its repeat date reaches their next round, see
  "Credit for recent doses"). A kid's first FMD dose on 5 November with the vet's date of
  3 December is in December's FMD booster round; with 20 December, in January's. Before
  hfu-03 no booster round listed such a dose, and the first ask was the next whole-herd
  round after the vet's date (the March FMD round for that kid). The other rules apply
  unchanged: the deferral between rounds below, and a booster and repeat round asking
  from a week before the date. A vaccine or deworming next-due date closer to its dose than the
  programme's booster interval less that week (21 days for FMD, ET and HS as seeded; 14
  days for a programme with no booster interval, and never less) is saved only once the health
  form's "The vet set this date" is ticked (`next_due_short_acknowledged`; otherwise
  409), so a slip such as 30 Nov typed for 30 Dec does not list a kid for its booster
  days after its first dose. Since dated-repeats-and-young-stock-guards a vet's date on a
  boosted FMD or ET course (two or more doses) is a dated repeat (see "Dated repeats"
  above): The booster and repeat round of that date's month lists the animal (the next
  month's round if the date is after the 8th), never sooner than two weeks after the dose.
  A farm-protocol date is always the 1st of a month. The herd rounds credit such a vet's
  date, or a stored protocol date, while it is more than 28 days after the round's day; a
  vet's date on PPR or Goat Pox still gets no duty of its own, so the herd rounds credit
  it only once it reaches the programme's next whole-herd round less 28 days (see "Credit
  for recent doses"; [Clinical sign-off](clinical-signoff.md#known-gap-a-vet-set-next-due-date-on-an-already-primed-animal),
  known gap).
- **Age gate.** A whole-herd round leaves out an animal with a known or estimated birth
  date (the estimated one when no date of birth is recorded) that is younger than the
  largest first-dose age among the round's programmes (health-07): the FMD, PPR and Goat
  Pox rounds at 4 months, the May ET round at 2 months (ET's age), the worm
  checks at 2 months (the pre-kidding check and the kid-pen count only in their pens),
  and a CCPP round the farm declares itself at CCPP's placeholder 3 months (the cadence
  issues none since cadence-jan27).
  The round panel says how many kids a round leaves out for their age: for the FMD, PPR
  and Goat Pox rounds the kids' rounds give them the dose; for a worm check they are
  simply too young for it.
- **One ask per dose, never none.** The sweep declares the whole-herd rounds first,
  then the young-stock rounds. A round leaves an animal out only when every dose it
  would ask for is already taken care of elsewhere, and only while next month's
  young-stock round could still take the animal for that dose (its first-dose or
  booster date falls in next month's window). The round it was left to can be skipped,
  or the animal excluded from it, after the snapshot; next month's round then asks
  instead. An animal in the last month of its catch-up has no such second chance, so
  every round that would ask for the dose lists it, and the dose recorded in one
  counts in the others (see "Doses count everywhere"). An animal a round would ask for
  even one dose nobody else asks for joins it, so a round never costs an animal its
  other programmes:
  - an FMD, PPR or Goat Pox round leaves out a kid still missing that first dose when
    its first-dose date falls in next month's young-stock window (this month's round,
    declared after the herd rounds, or an open one asks it first). So a kid gets all
    three 4-month vaccines in one round, and a kid that reaches 4 months just after a
    mid-month PPR round waits for next month's 4-month round rather than being split
    between the two. A kid near the end of its 240-day catch-up (an unvaccinated
    11-12-month grower after deploy, say) is on the herd round's list as well as the
    kids' round's: before verification round 3 the herd round left it out, and a
    manager skipping the kids' round left it without PPR for a year;
  - for a booster, a whole-herd round defers only to this or last month's open booster
    round (due on or after the 1st of the month before), and only while next month's
    booster round could still take the animal. An older open round is an overdue duty,
    not the course giving the dose: a May FMD booster round nobody worked does not keep
    the kid off September's FMD pen list, and a May 4-month round still short of Goat
    Pox does not keep it off December's Goat Pox round;
  - a young-stock round leaves out an animal another open round, of any age, already
    asks for every dose this round would, while next month's round could take it: the
    animal already has that duty on the board, and re-issuing the same course step
    would only list the same dose again. A kid due its ET booster on 1 May that no open
    booster round asks gets it in the May ET round and is left out of May's booster and
    repeat round (one ask).
- **Who the herd round is for.** The FMD, PPR, Goat Pox and ET duties read "listed animals
  only (young kids get it in the kids' rounds)", and the round panel says how many
  animals the round leaves to the kids' and booster rounds: dose only the animals on
  the round's list, never a whole kids' pen.
- **Doses count everywhere.** A dose recorded for an animal, through any round, per
  animal (a department camp) or as a batch protocol dose, is credited to every other
  open round that lists the animal, by that round's own rule (the course's rule for a
  young-stock round, the recent-dose rule for a whole-herd round), as of the later of
  the dose date and the round's due date. The coverage points at the real event. So
  where two open rounds do list one animal for the same vaccine (an animal still in an
  open April ET booster round when the May ET round is declared), recording it in
  either round removes it from the other's pen review, and a round whose last dose is
  given this way closes itself, attributed to nobody. A dose dated long before the
  round (entered late) counts only as the round's own snapshot would have counted it.
  Until one of them records it, both rounds ask: the round panel's target row and each
  row of the pen review name the other round ("Also on … for PPR: give it once, record
  it in either round"; `also_asked_by` on the progress read,
  `target_animal_also_asked_by` on a herd-round review). So a dose given from one
  round's list in the morning and entered at night is not given again from the other
  round's pen review in the afternoon.
- **Known gaps.** HS and CCPP are CONDITIONAL programmes since health-07, off by default
  (register Q5), so neither is in the kid course, and no round asks for HS: since
  herd-vaccines-01-cadence the May round asks ET only, and HS waits for
  herd-vaccines-02-conditional's farm switch. No round asks for CCPP: cadence-jan27 removed the January CCPP
  round, which gave a kid of any age its dose, even one too young for it to work well. A
  farm switch that turns a conditional programme on, and with it its course and its May
  round, is herd-vaccines-02-conditional's to build.
- **Volume.** On a farm that kids all year, expect 2 to 5 young-stock rounds a month.
  They are form-linked VACCINE duties: close them through the health form.

**Litter parasite checks.** Every kidding with a live kid also adds two plain
HEALTH_CHECK duties for the litter, linked to the pregnancy rather than the dam, so an
orphaned litter keeps them when its dam dies or is sold. Their titles state the register's
rules (kidding-litter-and-colostrum, [Clinical sign-off](clinical-signoff.md)
LITTER-CHECKS):

- a coccidiosis check at 4 weeks (kidding + 28 days): one pooled sample of the kids'
  droppings for oocysts; a kid from 3 weeks to 6 months old with watery or bloody scours
  gets the coccidiosis drug (toltrazuril 20 mg/kg once up to 6 weeks and 20 kg, otherwise
  amprolium 50 mg/kg daily for 5 days) and fluids the same day; 5,000 or more oocysts per
  gram without scours means new bedding and a recount in 7 days, no drug;
- a weaning parasite check on the weaning date (day 60): FAMACHA for every kid and a pooled
  sample for worm eggs and coccidia; at 400 eggs per gram or more every kid is dewormed,
  otherwise only the kids at FAMACHA 3 or more.

Both are skipped automatically once no kid of the litter is left in the herd. A litter's
confirmed coccidiosis (scours with oocysts in a lab sample, or a post-mortem) is recorded
on its kidding record (`POST /api/kidding/{id}/coccidiosis`, health.manage) with the date of
the finding, and every kid of 3 weeks to 6 months in its pen is treated then by the scours
rule. The 4-week check of every other litter of that kidding window still to come, and of
the same window a year later, then gives toltrazuril 20 mg/kg once, without waiting for the
sample, to each kid up to 6 weeks and 20 kg not yet given a coccidiosis drug; at that check
a scouring kid given no toltrazuril gets amprolium 50 mg/kg daily for 5 days plus fluids,
and one that already had toltrazuril gets fluids and a same-day sample. The confirmed
litter's own check keeps the sample rule, unless its kids were under 3 weeks old on the
date of the finding (below the pen treatment's floor): then it gives the toltrazuril too. A
litter more than 6 weeks old on the day its check is judged (its kidding is recorded, or a
confirmation is recorded or withdrawn) keeps the sample rule. The app keeps no
kidding-window calendar, so a window is the litters kidded within 46 days of the confirmed
one (the farm's longest window), this year or a year later. Withdrawing the confirmation
(entered by mistake) re-judges those checks the same way.

**Colostral ET protection and the kid's day-7 ET.** A kidding stores the dam's ET and
tetanus status (BOOSTED when a dose in her pre-kidding window, 44 to 14 days before her
expected kidding date or 14 to 56 days before the actual kidding, boosted or completed her
course; NOT_BOOSTED otherwise) and each live-born kid's colostral ET protection: its dam was
BOOSTED, it had colostrum within 2 hours (a colostrum answer not recorded counts as no) and
she did not reject it. A kid without that protection gets ET at 7 days old from a duty of
its own. Its first ET dose below ET's valid window (2 months less 14 days), or a copy of it
less than 14 days later, is stored with a booster dated 28 days later (the farm protocol)
however it is recorded: through its duty, from the kid's own page, or in a pen record.
Only a single-animal record's own next-due date, or a record's next-due date 14 to 42 days
after the dose, is kept instead. So the two doses are its early course: the kid skips the
2-month ET round and the monthly booster round asks for the booster on its date, or, while
the kid is still in its dam's purchase quarantine on that date, a second duty does (never
once its booster is on record). An ET dose of the kid recorded any other way closes the
duty. A void of the kid's only early dose skips its quarantine booster duty and, with "ask
again", gives the kid its 7-day ET duty back; a void of one copy of the first dose moves
the booster duty to the surviving copy.

**After the kidding: the dam.** A dam whose ET course is not complete at kidding (not
primed 44 days before her expected kidding date, and no course of two doses 14 days apart
completed since) owes one ET + TT dose at the first 1st or 15th of a month on or after
kidding + 14 (no vaccine before then); a dam still in her purchase quarantine whose batch's
ET + Tetanus is still to come gets it from that duty. One whose dose before kidding was ET
only (her pre-kidding ET + TT duty still open) owes a tetanus dose on the same day. An ET
dose without tetanus that answers her ET + TT after kidding leaves her that tetanus dose at
the next 1st or 15th (register H06-PARTIAL), unless her tetanus was BOOSTED at kidding or
she has had a tetanus-containing dose since. A dam left with no live kid, at the kidding or
when her last kid dies, gets an udder check every day for 14 days while she dries off.

## Application husbandry defaults

- Gestation **150 days** (kidding window 145–155); ultrasound scan at breeding + 32
  days, a scan that could not tell checked again 14 days later (no later than day 60);
  heat cycle 21 days. Kidding records are accepted only within 100–200 days of the
  breeding date. A pregnancy check result or a pregnancy loss can be dated no later than
  200 days after the breeding date (the longest goat gestation), except that the loss of a
  pregnancy recorded from an estimated service date counts from its confirmation, like its
  kidding (breeding-fu-01); once a pregnancy has run past that day, the Ultrasound result
  and Record loss dialogs open on it, cap their date there and say why (breeding-05).
  Past that day she can no longer be carrying, so a Pregnant
  answer is an old scan entered late: the dialog takes it only up to her expected kidding
  day (breeding + 150), never on the day-200 date it opened on, because her kidding cannot
  be recorded before the confirmation.
- Breeding-ready doe: female, ≥12 months, ≥22 kg, not pregnant, in FOUNDATION /
  FEMALE_KIDS / RESTING. Two consecutive failed cycles → cull candidate.
- Weaning at day 60 (doe → RESTING; kids → MALE_KIDS / FEMALE_KIDS by sex). A doe must
  complete the 10-day RESTING dry-off/flush window before re-entering BREEDING (enforced
  on both the manual move and the service); her re-breed prompt arrives 30 days after
  weaning.
- Kidding care: the kidding form records colostrum-within-2 h, navel-dip and
  dam-rejection per kid, plus placenta passage, mastitis suspicion and derived parity;
  kidding spawns next-day post-kidding dam-check and stall-disinfection duties (and a
  bottle/colostrum-support duty when a kid missed colostrum or was rejected), plus the
  litter's 4-week coccidiosis check and weaning-day parasite check. It stores the dam's ET
  and tetanus status and each kid's colostral ET protection, puts a day-7 ET duty on the
  board for each kid without it, a dose owed after kidding for a dam whose ET course is not
  complete, and 14 daily udder checks for a dam with no live kid (see
  [Young-stock course](#young-stock-course)).
- Arrivals: purchase batches capture origin market, transport hours and the seller's
  health history, and accept per-head arrival weights and the goats' ear tags (`ear_tags`,
  one per goat in the weights' order: exactly `count` of them, trimmed, none blank, none
  entered twice or already on the farm letter case aside, each refusal a 422 naming the
  tag). Without ear tags the goats are numbered `B{batch id}-{NN}` (B12-01 …), zero-padded
  to at least two digits and to the digits of the largest number used (normally the
  count); a number a legacy row already holds is skipped. The batch detail lists the goats
  in the order they were entered (typed ear tags as typed, OSM-9 before OSM-10; generated
  tags by number). Batch ids are predictable, so the `B<number>-<number>` shape is
  reserved: a typed tag of that shape, in any case, is refused with 422 "Tags like B12-01
  are reserved for purchase batches" on `POST /api/animals`, a kid's tag at kidding and a
  batch's ear tags (this replaced the 12-hex nonce in `B{id}-{hex}-{NNNN}`, which existing
  goats keep: their tags are referenced by duty titles and history). Deaths carry a coded cause,
  disposal method and necropsy findings; sales capture weight-at-sale, ₹/kg (price
  derivable from weight × rate) and buyer.
- Feeding: TMR per bucket, 3 shifts split **40% (6:30 AM, sweep bunks) / 20% (1:30 PM) /
  40% (7:30 PM)**. Per-head amounts are planned on a **dry-matter** basis and dispensed
  as fed: each plan line's own mean recorded weight (over its animals at least 60 days
  old or of unknown age — an orphan kid, or one whose dam has left RECOVERY, eats from
  an adult line and counts as a head there but never prices it) × the bucket's
  dry-matter intake (3.0–4% of body weight by class: maintenance 3.0, growers and late
  pregnancy 3.5, lactation 4.0) gives kg of dry matter, converted to kg as fed with the
  recipe's DM content (green fodder 25%, dry fodder 88%, concentrate 90%, so the TMRs
  are 60–70% DM).
  The intake percentages and the reference weights were decided on 18 December 2026
  ([Clinical sign-off](clinical-signoff.md) Q13); rations-amounts changes them.
  The result is clamped to 0.5–2× the seeded default only to catch implausible weights.
  Unweighed lines use the seeded default (sized the same way at a reference weight, e.g.
  1.50 kg of 75:25 for a 30 kg breeding doe), carrying equal dry matter on a bucket's
  other recipe (quarantine days 1–3: 0.85 kg dry stover). Every plan line shows the dry
  matter it carries; breeding bucks carry a +0.5 kg supplement line. RESTING switches
  MAINTENANCE_75_25 → FLUSH_70_30 at day 10; MALE_KIDS switch LACTATING_60_40 →
  FATTENING_50_50 at day 91, except that a male over 90 days moved into MALE_KIDS (the
  day-45 quarantine release, a move out of FOUNDATION, a late or orphan weaning) eats
  LACTATING_60_40 for his first 14 days there (`MALE_KIDS_STEP_UP_DAYS`), on a plan line of
  his own (segment STEP_UP), before the finisher; a grower imported straight into MALE_KIDS
  is on the finisher from day one ([Clinical sign-off](clinical-signoff.md) Q16); creep
  feed ramps 0.1/0.2/0.3 kg by age band from day 14.
  In QUARANTINE a doe on `LACTATING_60_40` (nursing kids born there, or at gestation day
  100 or more) is fed on a plan line of her own (segment AMOUNT_CLASS) at the RECOVERY,
  PREGNANCY_LATE (day 100–134) or DELIVERY (day 135 on) amount and dry-matter intake,
  following that pen's fixed farm ration and never QUARANTINE's
  ([Clinical sign-off](clinical-signoff.md) Q14).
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
  recipe whose lines carry it (under any spelling: case, spaces and punctuation are
  ignored, and "NH4Cl" counts) cannot be recorded as dispensed to a bucket that may hold
  a pregnant or lactating doe — QUARANTINE and FOUNDATION (does bought in kid),
  BREEDING (served, not yet scanned), PREGNANCY_EARLY/LATE, DELIVERY, RECOVERY and
  RESTING (drying off) — unless the feeder ticks an explicit confirmation that it was
  really fed (`acidifier_acknowledged`; the API refuses it with 422 otherwise). The
  dispense dialog lists such recipes last for those buckets, with a warning; when the
  recipe list failed to load, the API's 422 brings the warning and the confirmation up.
  Only MALE_KIDS and FEMALE_KIDS take it without that confirmation. Book-value
  calcium:phosphorus, with a conservative Ca 20 / P 12 mineral mixture: FATTENING about
  2.2:1 (CI floor 2.0), LACTATING 1.8, FLUSH 1.5, CREEP 1.6 (floor 1.5);
  MAINTENANCE_75_25 is about 1.2, and the 61–90-day male grower ration (LACTATING, about
  1.8:1) is below the male floor; both were decided on 18 December 2026 (Ca:P 2.15 and
  2.11 with less phosphorus, [Clinical sign-off](clinical-signoff.md) Q11 and Q12), and
  minerals-recipes changes them. The recipes
  page shows each recipe's dry matter, Ca:P (to two decimals, never rounded up by the API
  or the page, so 1.95 or 1.999 does not read as 2:1) and salt as book values to confirm
  with a feed test. Farms get the limestone and ammonium chloride inventory rows at
  0 kg, and mixing a recipe that needs them refuses until they are bought.
- Farm ration: a manager can fix one per-head amount (kg as fed) per bucket from the
  bucket card's "Daily ration" dialog. That needs the `feeding.rations` permission (Farm
  Manager preset and owner). The Feeder's `feeding.manage` does not include it, so the
  crew sees the "Fixed by farm" badge but neither the dialog nor the empty-bucket list
  below. It replaces the automatic amount on every line of
  that bucket that is not creep feed, weighed or not (in MALE_KIDS and FEMALE_KIDS that is
  every weaned kid), the same kg on each of the bucket's recipes, and on the QUARANTINE
  amount-class lines of its class (a fixed QUARANTINE ration does not reach those does; the
  class pen's dialog lists them); breeding bucks get it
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
  (or only bucks) is still listed on the feeding page with the dialog, for
  `feeding.rations` holders, so it can be reset or restored.
- Feed deliveries: the crew (`feeding.manage`) receives stock by quantity. A per-kg
  price books a FEED expense, so only the owner or a `finance.manage` holder (the
  Accountant preset) can enter one. The crew's Add stock dialog has no price field and
  tells them to hand the bill to the owner or accountant.
- Core vaccines (CORE programmes since health-07, register H07-TIERS): FMD (6-monthly,
  Sep/Mar), PPR (every 3 years on the template; the PPR herd round comes once a year on
  15 December, with Goat Pox, and asks only the goats whose dose no longer reaches it), ET
  (annual, the 1 May round, ET only from 2 months), Goat Pox (every 3 years, no booster),
  plus pre-kidding ET+TT 4–6 weeks before due date. Only these are due by age and
  interval, and only they show OVERDUE on an animal's schedule page. HS, CCPP and anthrax
  are conditional, off by default: HS (first dose 4 months) only on a farm that enables
  it: no round asks for HS by default (see
  [Clinical sign-off](clinical-signoff.md#q5-hs-and-ccpp-for-kids) Q5). Tetanus, deworming and the
  coccidiosis drench (a TREATMENT, for kids of 1 to 6 months) are triggered by a wound, a
  check or a sign, never by the calendar; black quarter and Johne's are advisory.
  Deworming: worm checks, never a calendar drench (health-08-worm-checks): on 1 February
  for the late-pregnant, kidding, nursing and kid pens, and on 1 June, 1 August and
  1 October for every pen, listing goats from 2 months with no earlier drench credited;
  FAMACHA and the Five Point Check for every listed goat (June to October every goat from
  1 month), one pooled dung sample per pen
  (a pen limit of 200 eggs/g for the late-pregnant, kidding and nursing pens, 400 for the
  kid, Foundation and Breeding pens, 500 for the early-pregnant and resting pens), and a
  drench only for the goats and pens the rules pick. A drench and a PPR, Goat Pox, FMD, HS
  or CCPP dose of the same goat less than 7 days apart, in either order, are flagged on the
  review and the one-animal record, never refused. These are the app's values
  today: the decisions of 18 December 2026 replace the rest as their clusters ship
  ([Clinical sign-off](clinical-signoff.md)). Finance tracks a per-animal insurance
  register (renewal duties spawn 30 days ahead), a lifetime per-animal P&L, and a
  feed-stock memo value.

## Farm-local dates

Domain instants are stored as naive UTC datetimes; scheduler checkpoints use
timezone-aware PostgreSQL timestamps. Date-only business rules use the active farm's
IANA timezone (default `Asia/Kolkata`), so dashboards, due dates, feeding plans, and
daily records change day at the farm's midnight. Existing date validation retains one
day of clock-skew headroom for clients; genuinely future dates are still rejected.
