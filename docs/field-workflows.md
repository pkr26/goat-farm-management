# Field workflows

[Documentation index](README.md) · [Project overview](../README.md)

## Notifications

`GOATFARM_NOTIFICATIONS_ENABLED=true` turns on the minute-tick dispatcher in the API
process: a per-farm morning digest (each opted-in recipient gets their task-scope duties
for the day) plus same-day alerts — vet-confirmed screening findings (hooked into the
review endpoint), the kidding-watch head count, duties overdue by at least three days and feed items
below their alert level (the same rule as the stock page and the Farm Manager's "Buy feed" duty; an
ingredient with no level never alerts). Provider adapters: `console` (default, logs) and `msg91` (SMS;
production refuses to boot enabled without its auth key). Every delivery passes
day-dedupe (one attempt per farm/recipient/class/payload/local-day, recorded in the
append-only `notification_log`), quiet hours (21:00–06:00 farm-local) and a per-farm
daily cap. Clinical screening and movement alerts enter a durable outbox in the same
transaction as their domain change. Quiet hours and caps defer these events; cross-day
recipient dedupe prevents a deferred event becoming a new paid attempt. A crashed
dispatcher has a five-minute lease before recovery. Outbox, digest and periodic-alert
schedules run independently so a slow class cannot block the others. Provider work is
bounded by `GOATFARM_NOTIFICATIONS_DELIVERY_CONCURRENCY` globally and
`GOATFARM_NOTIFICATIONS_PER_FARM_DELIVERY_CONCURRENCY` per farm; database claim
transactions end before network I/O and settlements use fresh short transactions.
SENDING and FAILED attempts with possible provider acceptance remain settled for
operator review; unknown SMS outcomes are not automatically sent again. External
delivery is not guaranteed exactly once. Recipient phones and per-class opt-ins are
managed by the farm owner via `GET/PUT /api/team/workers/{id}/notifications` —
notifications are never an account-recovery channel.

## Before you vaccinate

Work every vaccination this way: a herd round, a kids' or booster round, an "Owed
doses" list, a purchase batch's vaccine duty, a goat's own vaccine duty, or a dose
recorded for one goat or a pen. The health page shows these steps above every vaccine
record, and this is the only list of the reasons the app leaves a goat out (each
reason's vaccines, lists and owed day are in the deferrals table of the
[Clinical sign-off](clinical-signoff.md)). Under its title the page always shows the
reminder: "A new needle for every goat; watch the goats for 1 hour after the last
injection." The steps are in the order of work: look at the goats, vaccinate (step 5,
with its handling rules), leave out every goat you did not vaccinate (step 6), then
record while you watch them (step 7).

1. Open the list from its duty. The goats the app leaves out today are shown under it, each with the reason and the day her dose is owed. Never give one of them a dose:
   - a goat under a disease hold (no vaccine at all until it is cleared);
   - a doe that may be in kid (no goat pox, and PPR only when the list shows her);
   - any doe from 2 weeks before kidding to 2 weeks after (no vaccine at all);
   - a doe served less than 42 days ago;
   - the Bakrid lot in the weeks before Bakrid;
   - FMD within a week of an ET, tetanus or Black Quarter dose (a kid given or listed for ET this month: FMD in next month's kids' round; a Bakrid sale male in the week before his 60 days without FMD: his FMD first, his ET a week later);
   - in quarantine, PPR, goat pox, FMD, HS or CCPP within a week before or after a drench, or while her quarantine drench is still owed;
   - a goat leaving quarantine today (no vaccine on her release day);
   - males ready for sale (no FMD);
   - a second PPR or goat pox dose after a first one under 6 months, from June to September (given from 10 October);
   - a goat marked not fit in the last 2 weeks (in quarantine 1 week: after a fever or illness on a batch dose, or after an earlier failed check on a live one).
2. Pen the listed goats in the shade, in the cool of the morning (before 9-10 am in the hot months), with the vaccines in the cold box (step 5). Look at each one: eyelid colour 4 or 5 on the FAMACHA card (scored by the trained scorer), swelling under the jaw, very thin (body score under 2), dull or sick. Take the temperature of any goat that is dull, off feed, coughing, has a runny nose or eyes, or is scouring, after she has rested in the shade: 40.0 °C or more is a fever.
3. PPR and goat pox are live vaccines: any of these signs means no vaccine today. FMD, ET, ET + TT and other killed vaccines: only a fever or a sick goat waits.
4. Tick each such goat and tap 'Not fit today' with the signs you saw, before you record. The app keeps her off every vaccine those signs stop for 2 weeks, asks for her again at the first 1st or 15th after that, and asks the vet to examine her if she fails a second time. A goat in quarantine is asked for again on a catch-up list on a handling day instead (days 11 → 25 → 32 → 39). The same day:
   - eyelid 4-5, bottle jaw or very thin: deworm her now on her own record, by the Five Point Check (a goat in the quarantine pen: tell the owner, and do not deworm her from the list);
   - a fever with a runny nose, mouth sores, scours, a cough or pox spots may be PPR or goat pox: keep her apart, tell the owner at once, and give her pen no vaccine today;
   - any other sick goat: tell the owner or the vet the same day.
5. Never vaccinate a sick goat. While a disease hold is open, give her pen no vaccine (leave its list unrecorded until the hold is cleared), and vaccinate other pens only if the AHD vet agrees. Vaccinate the other listed goats:
   - before you open a vial, check its expiry date and that it was kept cold; a dried PPR or goat pox vial must still pull its diluent in (if it does not, do not use it); keep FMD and ET + TT bottles cold but never frozen, with a cloth or card between them and the ice packs, and throw away a bottle that froze;
   - PPR and goat pox: chill the diluent in the ice box first; mix a vial with its own diluent only once the listed goats are in the pen, keep it on ice in the shade, use it within 1 hour (never after 2 hours) and throw away what is left; never put spirit or disinfectant in the syringe, on the needle or on the skin; in quarantine, give them only under the registered vet's supervision;
   - one person holds the goat while the other injects; a new needle for every goat, and a new or boiled syringe for each vaccine (never two vaccines in one syringe); never push a used needle back into a bottle or put its cap back on by hand;
   - in the neck only, through clean dry skin: under the skin high on the side of the neck; FMD deep into the neck muscle in front of the shoulder, a hand's width from any other injection; a goat on both the PPR and the goat pox list gets both in one handling, on opposite sides of the neck, and a goat on one list gets only that vaccine (a doe in kid may be on the PPR list, never on the goat pox list); a vaccine only the AHD team or the vet gives (anthrax) goes where its label says;
   - the label's dose once, never doubled: FMD or ET + TT that spilled or leaked out is given again in full; PPR or goat pox is given again only if none of it went in (it sprayed out before the needle was under the skin, or the goat pulled free before you pressed), and once any went under the skin never inject her a second time: record her once and tell the vet;
   - each used needle straight into the sharps box (a closed hard box), never onto the floor, into the straw or the bin; empty vials and leftover mixed vaccine go in a closed bag, never onto the ground; take the full box and the bag to the vet hospital;
   - a needle prick on yourself: wash it at once with soap and water; after an oil vaccine (the FMD oil vaccine, or any label that says oil) stop work and go to a doctor at once, even for a tiny prick, with the vaccine's label, and go back if the pain lasts more than 12 hours.
6. Before you record, leave out, with the reason, every listed goat you did not vaccinate (not found, tag unreadable, ran off before her dose): the app asks for her at the next 1st or 15th (a goat in quarantine: on a catch-up list on the batch's next handling day).
7. Record the list, with the vaccine you used (for ET, the ET + TT vaccine), its batch number and expiry date, while you watch the goats: keep the vaccinated goats in the shade, with water, where you can see them for 1 hour after the last injection. A goat that falls down, gasps for breath, swells at the face or froths at the mouth: use the vet's reaction kit at once, as the vet showed you, then phone the vet. In the days after, a mild fever after PPR is expected; tell the owner the same day about a hot or spreading swelling, a goat off her feed, or a doe that aborts within 30 days of a vaccine.
8. Goats left out come back on an 'Owed doses' list on the 1st or 15th once their reason has passed (in quarantine, on the batch's catch-up list on a handling day: 11, 18, 25, 30, 32, 39 or 53, then every 7 days): work it the same way. At a government camp, open the review for that vaccine and present only the goats it lists, give the team the farm's own new needles, one for every goat, and watch those goats for 1 hour too. If a goat the app left out was vaccinated anyway (by a camp team, on the vet's order, or before the app left her out), tick 'Vaccinated anyway' beside her name when you record, so her dose is saved.

## Working an Owed doses list

On the 1st and the 15th of a month, and on the day the Bakrid lot's catch-up comes (a
week after Bakrid), the board may show "Owed … doses (…) — listed animals only". It
lists the goats an earlier list left out whose reason has passed: a goat that was not
fit, a doe after kidding, the Bakrid lot after Bakrid. Nobody can be added to it.

1. Open it from its duty on the 1st or 15th, or on the Bakrid catch-up day. In February,
   June, August and October, owed PPR, goat pox, FMD, HS and CCPP doses come on the 15th,
   after the worm check's drench, so a drench and a vaccine stay a week apart. FMD comes
   on its own list a week after the goat's ET or tetanus dose. In the last days before the
   Bakrid lot's 60 days without FMD (from the day after the last 1st or 15th before them),
   an "Owed FMD doses" list may come on any day: it lists only Bakrid sale males whose FMD
   is owed, so each gets it before the hold. Give it that day.
2. Work it with [Before you vaccinate](#before-you-vaccinate), steps 2 to 7.
3. To stop asking for one goat's owed dose, leave her out with "Not eligible" (the vet's
   decision, or too young) or, for the owner only, "No dose owed", on whichever list you
   are working. Either one ends every dose of that list's vaccines she was owed until that
   day, whichever list left her out, and every other open list that asks her for one of
   those vaccines stops asking her for it (each says so beside her tag); its other
   vaccines are still asked. A list that takes her in later asks, or owes, its own dose
   again; a farm's first PPR and goat pox rounds do not take her in again (the
   15 December round does, and so does an open round the owner adds her to by hand). A
   doe that may be in kid is not "Not eligible": have her pregnancy recorded (from an
   estimated service date), so the app leaves her out and owes her doses after kidding.
   If she was already left out as "Not eligible", record her pregnancy. Then, if a first
   round of that vaccine is open and does not list her, add her to it by hand: it judges
   her as a doe in kid, leaving her out of a dose she may not have now and owing it from
   kidding + 14. When none is open, nothing in the app owes her that dose (no first round
   comes for her alone, and no vaccine round can be made by hand): the vet gives it on her
   own record when its form allows, usually from 14 days after she kids. Open the vaccine
   form on her record before the dose; if it says "The app leaves this goat out of this
   vaccine today", do not give it (the form names the reason, such as a new pregnancy,
   and when her dose is owed). The next whole-herd round of that vaccine (for PPR and goat
   pox, the 15 December round) asks her for any dose she still lacks. A goat younger than
   her record says: correct her birth date, so the kids' rounds ask her at the right age.
   "No dose owed" is never for a dose with no card, camp slip or Bharat Pashudhan record:
   give the dose, or record the documented dose with its real date so the rounds credit
   it. Leaving her out for any other reason keeps her dose owed, and she is listed again
   at the next 1st or 15th.
4. To put off a whole list (no vaccine in stock, a disease on the farm), leave it open.
   Skipping an "Owed doses" list keeps its goats owed: they are listed again at the next
   1st or 15th. Skipping a farm's first PPR or goat pox round (before its first
   15 December round) puts it off: the next 1st or 15th lists its goats again. That is
   the 15th in February, June, August and October, and the 15 December round for a round
   skipped on 15 November; a goat added to it by hand is put off with it. A goat a person
   left out as "Not eligible" or "No dose owed", on it or on another list, stays off the
   later first rounds, and the 15 December round asks her again. To dose her sooner, add
   her by hand to an open first round of that vaccine (it then asks her, and skipping it
   puts her off in turn); when none is open, the vet gives the dose on her own record, as
   in step 3. Skipping any other vaccine round means the herd does not get that dose this
   time, so the goats it left out are not asked again for it.
5. A goat in the quarantine pen (a kid born there) is worked last, with that pen's own
   boots and tools.

## When the vet is asked to examine a goat

A goat marked "Not fit today" a second time, at her re-check, gives the vet the duty
"Vet: examine … — failed the vaccination fitness check … times".

1. Examine the goat that failed the vaccination check twice.
2. Use the duty's "Record a treatment" link, which opens her own record (a deworming when
   she was marked for her eyelid colour, bottle jaw or thinness; a treatment for a fever
   or illness), so the withdrawal is set. Or keep her waiting, or mark her a cull
   candidate.
3. Her owed vaccines stay on the "Owed doses" lists until she is fit (the crew checks her
   there by [Before you vaccinate](#before-you-vaccinate) again), or until they are
   stopped as in [Working an Owed doses list](#working-an-owed-doses-list) step 3.
4. Tap Done.

A goat with a fever and a runny nose, mouth sores, scours, a cough or pox spots is kept
apart and the owner told at once; only the owner places the suspected-disease hold.

## Kids' vaccinations and parasite checks

This section describes the rounds as the app issues them today. The clinical decisions of
18 December 2026 change several of them as their clusters ship
([Clinical sign-off](clinical-signoff.md)).

Farm-born kids get their own duties; they no longer wait for the next whole-herd round
(the rules are in [Domain model](domain.md#young-stock-course)).

**Kids' vaccinations through the year** (dated-repeats-and-young-stock-guards, in the
register's order of work; [Before you vaccinate](#before-you-vaccinate) applies to every
list):

1. Kid of an unprotected dam: its day-7 ET comes from the litter duty. Its booster comes from a second litter duty at day 35 while the kid is still in its dam's purchase quarantine; otherwise the ET "Booster and repeat round" lists it. In the month it turns 2 months old, the ET "Booster and repeat round" lists it again: doses in its first weeks may not take while its mother's antibodies last.
2. At 2 months: "Kids' first vaccinations at 2 months" (ET) comes on the 1st. Dose only the listed kids.
3. About a month later: the ET "Booster and repeat round" on the 1st lists the kids due their second ET dose.
4. Before the 4-month round: the kid-pen worm count on the 15th, and any drench it calls for.
5. At 4 months: "Kids' first vaccinations at 4 months" (FMD, PPR, goat pox) comes on the 1st; in February, June, August and October on the 10th, a week after the kid pens' drench. Give PPR and goat pox in one handling, and FMD deep into the neck muscle, at the sites [Before you vaccinate](#before-you-vaccinate) step 5 gives. A kid whose FMD must wait (an ET or tetanus dose this month or one listed for it, a sale soon, or the Bakrid hold) stays on the list for PPR and goat pox, and the list shows it left out of FMD with the day its FMD is owed: next month's round or an "Owed doses" list gives it. Never give FMD within a week after an ET or tetanus dose. The one exception is a Bakrid sale male in the week before his 60 days without FMD: his FMD goes first, and his ET a week later (item 10).
6. About a month later: the FMD "Booster and repeat round" (from the 10th in those four months).
7. Dated repeats: the ET or FMD "Booster and repeat round" also lists animals with a next dose date. That is the vet's date, or the farm's: meat males 3 months after their ET course, then every 4 months; young females in the kid and foundation pens every 4 months while they stay there and are not in kid. A farm-protocol date is always the 1st of a month. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose. Dose only the listed animals.
8. At 7 months: "Kids' second PPR and goat pox at 7 months", for kids first dosed young. Never June to September; October's round comes on the 10th. The round lists a kid at least 4 weeks after its last PPR or goat pox dose, either one, so give both in one handling ([Before you vaccinate](#before-you-vaccinate), step 5); given on different days, keep them at least 4 weeks apart (the form warns you). A kid that never had one of the two gets its first dose of it there.
9. Market-ready males (male kids' pen, 8 months or older, 24 kg or more, not kept as sires) get no FMD for 60 days from the first list that leaves them out, and no second PPR or goat pox dose, unless they are kept for Bakrid. If one is still on the farm 60 days later, an "Owed doses" list asks for his FMD.
10. Bakrid males (12 to 24 months on Bakrid day, in any pen but breeding, not kept as sires): every list leaves them out of FMD from 60 days before Bakrid and of every other vaccine from 28 days before, until a week after Bakrid, when an "Owed doses" list asks for what they missed. In the week before their 60 days without FMD (from 67 days before Bakrid) give a Bakrid male no ET, ET + TT or Black Quarter vaccine before his FMD: his FMD goes first, and his ET comes a week after it. A wound or castration tetanus is never held. On the days just before the 60 days, an "Owed FMD doses" list asks for the FMD a Bakrid male still owes. Their ET repeat, or a missing ET booster, comes early, in the last kids' round before the 28 days: give that ET under the skin high on the neck, as the label says. A round issued earlier may still list them: from the hold day the list shows them left out ("Bakrid") and a record for them is refused unless you tick "Vaccinated anyway". If buyers or the vet report injection lumps on Bakrid males, tell the owner: the register's answer is to start the no-vaccine weeks earlier.
11. Does from 14 days before kidding to 14 days after are left out (with no kidding recorded, to 18 days after her expected date); an "Owed doses" list asks for their dose.
12. A listed animal that cannot be vaccinated today: mark it "Not fit today", or leave it out with a reason. Next month's round lists it again while it is inside the catch-up window.
13. Record an ET + TT vial under ET, with a target naming both.

**Recording a kids' or repeat dose and its next date:**

1. Open the round from its duty, pick one vaccine, review the listed animals, and record from the round panel.
2. Leave "Next due" empty unless the vet wrote a date. The app dates each meat male's and young female's next ET dose by the farm protocol, on the 1st of a month, and the form shows that date.
3. If the vet wrote a date, enter it with who set it. A date less than 21 days after an FMD, ET or HS dose (14 days for other vaccines and deworming) saves only after ticking "The vet set this date": a slip (30 Nov typed for 30 Dec) would put the kid in the booster round days after its first dose. A date typed for a pen becomes the next date of every animal on the list; on a kids' first-vaccinations round it is every kid's next date, so leave it empty unless the vet set it for all of them.
4. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose.
5. Before saving, the form shows the goats the lists leave out today (a Bakrid sale male in his no-vaccine weeks, or in the week before his 60 days without FMD an ET, ET + TT or Black Quarter dose before his FMD; FMD within a week after an ET or tetanus dose; and the other reasons in [Before you vaccinate](#before-you-vaccinate)) and refuses a record for one of them unless you tick "Vaccinated anyway" beside her. For any other goat an ET, tetanus or Black Quarter dose less than a week from her FMD dose, either way round, is a warning only, and so are PPR and goat pox given on different days less than 4 weeks apart: keep the week, or the 4 weeks, unless the vet says otherwise.

The duties and pages, in short:

- **Every month** the board may show "Kids' first vaccinations at 2 months" (ET), "… at
  4 months" (FMD, PPR, Goat Pox), one "Booster and repeat round" per vaccine (FMD, ET; PPR
  and Goat Pox are live vaccines with no booster) for animals that have had only one dose,
  including bought animals after quarantine, and for animals whose dated repeat is due,
  and "Kids' second PPR and goat pox at 7 months" for kids first given them under 6 months
  (the year's order is in the numbered list above). Each lists exactly the animals due, and
  its duty says so ("listed kids only", "listed animals only"): the kids' round and the
  booster and repeat rounds of a month share the kids' pens, so a kid dosed by the kids'
  round this week has had one dose but is not due its booster for about 4 weeks. Dose only
  the animals on the round's list, never the whole pen. A booster and repeat round asks for
  a booster from a week before its date; an animal added to it by hand whose date is
  further off is shown "covered by an earlier dose", and a later month's round asks for it.
  When the vet wrote a next-due date on an animal's only valid dose, that date is its
  booster date, not 4 weeks after the dose, and its schedule page shows that date under
  Next due and Booster due; recording it is the numbered list above. Open a round from its
  duty, pick one vaccine, review the pen, record; do the next vaccine the same way. The vaccines may be given on different days if the vet wants them spaced. A
  kid that is not fit today (sick, too weak) is marked "Not fit today", as [Before you
  vaccinate](#before-you-vaccinate) says: her dose is owed, and an "Owed doses" list asks
  for her on a 1st or 15th once she has waited.
- **An animal's schedule page** (Health › Vaccination schedule) shows only the core
  vaccines (FMD, PPR, ET, Goat Pox) as Overdue. HS, CCPP and anthrax (conditional),
  tetanus, deworming and the coccidiosis drench (given after a check, a wound or a sign)
  and black quarter and Johne's (information only) read "Not needed" until one is given,
  with a line under the name saying when it is given. A dose given too young (more than 14
  days before the vaccine's first-dose age, 7 for PPR and Goat Pox) is marked "does not
  count", and the first dose is still asked for. Two doses of one vaccine less than 14
  days apart count as one: the booster is still due. Record the coccidiosis drench as a
  Treatment, with "Anti-coccidial drench" in Schedule/template name.
- **Whole-herd rounds** (FMD, PPR, Goat Pox, ET) leave out kids too young for them
  and kids the kids' rounds are giving those vaccines this month or next. Their duties
  say "listed animals only", and the round panel says how many animals were left to the
  kids' and booster rounds: dose only the animals on the round's list, even when they
  share a pen with others. A kid near the end of its catch-up is on both lists, so
  skipping a kids' round never leaves it unvaccinated; give it once and record it in
  either round. A kids' round left open past last month no longer keeps a kid off the
  herd round's pen list. The worm checks take every goat from 2 months in their pens:
  give the younger kids nothing from them. If a kid-pen worm count is on the board on the
  same day as a PPR or goat pox list, take its dung samples that day and give any drench
  it calls for at least 7 days after those vaccines.
- **A dose counts in every round.** If one animal is listed in two open rounds for the
  same vaccine (an old booster round still open when the May ET round comes), give
  it once and record it in either round: the other round drops it from its pen list and
  closes itself if that was its last dose. A camp dose recorded on the animal counts the
  same way, and so does a dose the vet gives while the round is open, whatever next-due
  date the vet writes on it. Never give a second dose because a round still shows the
  animal; check the pen list first.
- **Worm checks, not calendar drenches.** On 1 June, 1 August and 1 October every pen, and
  on 1 February the late-pregnant, kidding, nursing and kid pens, get a worm check: score
  every listed goat's eyelid with the FAMACHA card and do the Five Point Check, and put a
  thumb-sized fresh dropping from 10 goats of each pen into one labelled bag, kept cool,
  never frozen, at the Nizamabad lab the same day. Drench a pen's listed goats (2 months and
  older) only when its egg count is at or over its limit (the round's "How to work this worm
  check" lists them), and even then leave the best adult does (eyelid 1-2, body score 3 or
  more) undrenched, except in the kid, late-pregnant, kidding and nursing pens; a kid under
  2 months is drenched only at eyelid score 4-5 or with bottle jaw, on its own, with
  fenbendazole then levamisole by its own weight, and recorded on the kid alone. From June
  to October the check is also that fortnight's scoring: also score the kids from 1 month
  and the goats in purchase-batch quarantine that the list leaves out. Score the quarantine
  pen last, after all the other pens, with that pen's own boots and tools, then wash your
  hands with soap (the batch's arrival duty: quarantine animals are handled last); tell the
  owner at once about a quarantine goat at eyelid score 4-5 or with bottle jaw, and do not
  drench it from the round. Below the limit drench only the goats the eyelid rules pick. A
  kid from 3 weeks to 6 months with watery or bloody scours gets the coccidiosis medicine
  and oral fluids the same day, its droppings go to the lab and the owner is told. Males of
  the Bakrid lot get no routine scoring and no pen drench from 4 weeks before Bakrid until a
  week after it: the owner names them and excludes them from the round with the reason
  "Bakrid lot: no routine check". An ill one is still treated on its own with fenbendazole
  then levamisole (closantel only on the owner's word, and then it misses Bakrid). Kid pens
  by the 3rd, every pen by the 5th. Give each by mouth by the goat's weight, one after the
  other, never mixed, and never starve goats before drenching. On the check day,
  record each goat drenched at once on the goat alone, and leave the pen's other goats on
  the check until its egg count is back from the lab: an exclusion cannot be undone, and the
  check closes once every listed goat is drenched or excluded, so a goat excluded before the
  count could not be drenched when the pen's count comes back at or over its limit. When a
  pen's count is back, work it in this order. First exclude each listed goat you checked
  and will not drench, with the reason "Checked — no drench needed", and only then record
  each pen's drench on the round: a pen's record writes a drench for every goat its review
  still lists. A drench recorded in any open worm check, or on the goat alone, counts in
  every open check that lists it. When the kid pens have not been counted for 75 days before
  the kids' 4-month vaccines, a kid-pen worm count comes on the 15th: a sample from each kid
  pen, and a drench of a pen at 400 eggs per gram at least 7 days before the vaccines.
- **FAMACHA and the Five Point Check** come every 2 weeks: every goat from 1 month from June
  to October; from November to May the late-pregnant, kidding and nursing does every 2 weeks
  and every pen every 4 weeks, from 2 months. Drench any goat scoring 4 or 5, with bottle
  jaw or very thin (body score under 2; not a kid under 2 months for thinness alone; a kid
  under 2 months on its own, with fenbendazole then levamisole by its own weight); drench a
  goat scoring 3 only if it is under 18 months, a buck, a late-pregnant, kidding or nursing
  doe, thin, or scouring. A goat with a runny nose and fever: isolate it and tell the owner
  at once (possible PPR). A worm check that was not skipped counts as that fortnight's
  scoring. A doe near kidding gets no levamisole (the does' pens' duty says so). Score the
  goats in the quarantine pen last, after all the other pens, with that pen's own boots and
  tools, then wash your hands with soap.
- **External parasites.** In early February and early October, and whenever a goat has them:
  Look over every goat for ticks, lice and mange (itching, crusts, hair loss). Treat only
  the goats that have them and their pen-mates. Use the farm's tick drug from the farm's
  list: a pyrethroid (deltamethrin, cypermethrin or flumethrin) until a tick recheck shows
  ticks survived one here; then amitraz by its label, with its gloves, apron and face
  shield; if ticks survive amitraz too, the drug the vet names. Never an organophosphate,
  and never an ivermectin injection for ticks (it counts as a drench). Before you dip or
  spray a whole pen, dip 5 to 10 of its goats the day before and watch them; record them
  that day on the pen's record, answering the tick question 'Test dip'. On the quarantine
  shed's second treatment, dip those 5 to 10 goats on the duty's own day and the rest the next
  day, never the day before: it counts only from 14 days after the last treatment. A goat of the
  shed that may not have the drug (a kid under the label's age, the vet's word) is left out on
  the batch's quarantine page, with the reason: until a day you give, or of this treatment. The
  second treatment then asks about her again and shows the reason; leave her out there too if she
  still may not have it. From the moment you save it no duty or form asks for her; a duty with nobody
  else left closes by itself. Left out by mistake? On the same page, under "Left out of a
  treatment", press "Take back in" and give the day, today at the earliest. Ticks: on the
  treatment day, before you treat, pick the 5 goats with the most ticks (all of them if you
  treat fewer), never one dipped the day before and never a late-pregnant or kidding doe.
  Note their ear tags and count the live adult ticks on each: ears, neck, inside the legs,
  udder or scrotum, belly and under the tail. Wear gloves, and never crush a tick. Enter the
  counts on the pen's record before you treat. Mix the drug fresh at the label's dilution
  and wet each goat to the skin, its ears, neck, belly, inside the legs, udder or scrotum
  and under the tail included. Treat on a dry, mild morning between 9 and 11, never on a
  cold, cloudy, rainy or hot day, and never a sick, weak, exhausted or thirsty goat. Never
  dip or fully spray a late-pregnant or kidding doe: spot-treat her instead. Look over the
  quarantine pen last, after all the other pens, with that pen's own boots and tools, then
  wash your hands with soap; count its goats' ticks last too. Record a pen's treatment on
  the pen, and a goat treated alone on its own record, as a Treatment with the product. 5 to
  7 days after a pen's treatment, do its tick recheck duty (see 'The tick recheck').
- **Keep a week between a drench and a vaccine.** A drench (an ivermectin injection for
  mange counts) and a PPR, Goat Pox, FMD, HS or CCPP vaccine are kept at least a week apart,
  either way round, and never given on the same day. The review and the one-animal form
  mark the goats with the other one less than a week away; it is only a warning. At a
  government camp, the goats the app lists are vaccinated without waiting. Never vaccinate
  a sick goat, or its pen while a disease hold is open; vaccinate other pens only if the
  AHD vet agrees. Drench a goat with eyelid score 4-5 or bottle jaw at once. ET and tetanus
  shots, pre-kidding doses included, go ahead on their dates.
- **A quarantine animal the vet orders into a round.** A bought animal still in
  quarantine joins a herd round only when you tick "The vet ordered this dose during
  quarantine"; the warning above the box says which of the round's vaccines its batch
  schedule also gives. Its row in the round names its batch's own duty for that vaccine ("Its batch's
  duty … also gives Goat Pox: give it once"). Give it once. A dose recorded through the
  round leaves the animal out of the batch duty for that vaccine: the duty's review says
  "B9-01 already had Goat Pox on …: left out of this record", and you record the duty
  for the rest of the batch. If every animal of the batch had it through the round, the
  review lists nobody; tap "Close this duty" (leave the cost empty) and the duty closes
  without a new record. ET + Tetanus is the exception: the herd's ET dose gave no tetanus,
  so the batch's day-4 ET + TT dose-1 step still lists the animal, marked "this duty also
  gives Tetanus". Ask the vet before dosing it: the duty's record covers every animal its
  review lists. A goat within a week either side of her quarantine drench, or whose
  quarantine drench is still owed, cannot be added to a vaccine round at all: her
  quarantine steps give the vaccine after the drench.
- **After each kidding** the vet's list gets two litter checks. Both close themselves if no
  kid of the litter is left.
  - At 4 weeks, the coccidiosis check: look at every kid and send one pooled sample of the
    kids' droppings to the lab for coccidia. Any kid from 3 weeks to 6 months old with
    watery or bloody scours (at the check or any other day) gets the coccidiosis medicine
    and oral fluids (ORS) the same day, and its droppings go to the lab that day:
    toltrazuril 20 mg/kg once for a kid up to 6 weeks old and 20 kg, otherwise amprolium
    50 mg/kg by mouth daily for 5 days. Treat every kid of the pen when the lab finds
    coccidia in a scouring kid, or when 2 or more kids of the pen scour within a week. 5,000
    or more coccidia per gram without scours: no medicine; change the bedding that day and
    send a new sample in 7 days. Record the medicine as a Treatment with "Anti-coccidial
    drench" in Schedule/template name. Sweep the dung and bedding of a pen whose kids had
    toltrazuril onto the marked toltrazuril heap, not the main pit, for 6 weeks; the owner
    decides which field gets that heap.
  - On weaning day, the parasite check: FAMACHA for every kid and one pooled sample for
    worm eggs and coccidia. At 400 eggs per gram or more, deworm every kid of the litter
    (fenbendazole, then levamisole, each by the kid's own weight); below that, deworm only
    the kids at FAMACHA 3 or more. Coccidia as at 4 weeks.
  - When the lab finds coccidia in a scouring kid, or a post-mortem finds coccidiosis, the
    vet or the owner opens the litter's row on the Kidding page and taps "Coccidiosis
    confirmed…" with the date of the finding. Treat every kid 3 weeks to 6 months old in
    that litter's pen now, by the scours rule above. From then on the 4-week check of every
    other litter of that kidding window still to come, and of the same window next year,
    says to give toltrazuril 20 mg/kg once at the check, without waiting for the sample, to
    each kid up to 6 weeks old and 20 kg not yet given a coccidiosis medicine. The
    confirmed litter's own check keeps the usual sample rule (its kids were treated with the
    pen), unless its kids were under 3 weeks old on the day of the finding: then its check
    gives the toltrazuril too. A litter already past 6 weeks old on the day it is judged
    keeps the usual check. At such a check, a scouring kid that is given no toltrazuril
    (older or heavier, or a check done late) gets amprolium 50 mg/kg by mouth daily for 5
    days plus fluids; a kid that already had toltrazuril and scours gets fluids and a
    same-day sample. Withdraw the confirmation there only if it was entered by mistake.
- **Colostrum decides a kid's first ET.** On the kidding form answer "Colostrum within 2 h"
  for every live kid: a kid that had colostrum within 2 hours from a dam boosted before
  kidding (her ET dose 6 to 2 weeks before her due date, after an earlier dose) is
  protected against ET. Any other kid, one whose colostrum is "Not recorded" or one its dam
  rejected, gets a duty "Early ET for a kid without colostral protection" at 7 days old:
  ET under the skin, 2 ml (the farm's ET + TT vial when in stock; then write "ET + TT" as
  the disease target, so the kid's tetanus row shows it). Leave "Next due date" empty
  however the dose is recorded (through its duty, from the kid's own page, or in a pen
  record): the booster is dated 28 days after the dose, and the monthly booster round asks
  for it then. In a pen record, the pen's own next-due date is replaced for such a kid
  unless it is 14 to 42 days after the dose. The same first dose entered twice, or
  re-entered with a corrected date, is dated like the first, so voiding either copy keeps
  the course. A dose given once the kid is in its 2-month ET window (from 14 days before 2
  months old) is stored as entered, as a first dose. A kid still in its dam's purchase
  quarantine on the booster date gets its own booster duty instead. These kids are not on
  the 2-month ET round. The Kidding page's recent kiddings show the dam's status and each
  kid's protection.
- **The dam after kidding.** No vaccine is given in the 14 days after kidding. A dam whose
  ET course is not complete (no ET on record, one dose only, or a record over a year old)
  gets "ET + TT after kidding" on the first 1st or 15th of a month from 14 days after the
  kidding: one ET + TT dose, 2 ml under the skin. A dam whose dose before kidding was ET
  only gets "Tetanus (TT) after kidding" on the same day: tetanus toxoid if the farm has
  it; otherwise skip it with that reason, and her next ET + TT gives it. Either duty closes
  itself when the vaccine is recorded for her any other way (a round, a camp). An ET-only
  dose that answers her "ET + TT after kidding" leaves "Tetanus (TT) after kidding" for the
  next 1st or 15th, unless her tetanus was boosted before kidding or she has had tetanus
  since. With only an ET vial in stock, a manager or the vet records the ET dose from her
  health page without linking the duty: the tablet's duty form needs both vaccines. A dam with
  no live kid (all stillborn, or her last kid died) gets "Drying-off udder check" every day
  for 14 days: feel both halves of her udder for warmth, hardness or swelling and look for
  clots in her milk; tell the vet the same day if you find any.
- Vaccine rounds close only through the health form. On the worker tablet, ask a manager
  to record them; do not tap Complete.
- **The quarantine ET + TT steps and the pre-kidding ET + TT duties are one dose of both
  vaccines.** The quarantine steps are a batch's day-4 dose 1, its day-25 booster and
  their catch-ups. Linking one of these duties to the health form shows "Vaccines given in
  this dose" with ET and Tetanus (TT) both ticked. Untick one only if that vaccine was not
  given (see the next point): a pre-kidding duty then waits, because it closes only when
  both were given. With both ticked, the disease target may be left empty or written in Telugu
  letters only: the record carries the duty's own vaccine names, and the log keeps what
  was typed in its notes ("Disease target as entered: …"). A disease target with an
  English letter or a 0-9 digit in it is read as written: it must name both ET and TT (for
  example ET + TT), or the app refuses the record. After a quarantine ET + TT dose the goat's
  schedule shows both ET and Tetanus given. A pre-kidding dose (the first dose or the
  booster) closes its duty, is in the doe's health list and the health log, and her
  schedule shows it as ET and Tetanus given: it is her yearly ET and Tetanus dose
  ([Clinical sign-off](clinical-signoff.md) Q4), so a herd round or an ET booster round
  counts it as her ET dose. It is an ET dose for the two-week check too ("A second ET
  dose within two weeks is not saved", under [A pregnant doe in
  quarantine](#a-pregnant-doe-in-quarantine)). A disease target the app cannot read never
  counts as a vaccine by itself: in a herd round, pick the vaccine in the round panel.
- **Only one of the two vaccines was given** (only an ET vial, or only tetanus, at hand).
  On a quarantine ET + TT step, untick the vaccine that was not given and save: the step
  closes for the vaccine given, and the next day the board lists the same goats on a
  follow-up for the other ("Tetanus (TT) follow-up in quarantine" or "ET follow-up in
  quarantine"). Choose the vial of the vaccine given: a record of one vaccine with the
  combined ET + TT vial chosen (it gives both: if it was given, tick both), or with a disease
  target naming both vaccines, is not saved. A follow-up closes by itself once every goat it
  lists has had that vaccine. A tetanus follow-up still open at the release is closed by it: her next ET
  dose is given as ET + TT. The ET follow-up is the only duty for the ET she missed (her
  first dose, or her booster after a tetanus-only booster day): no ET + TT catch-up lists
  her for it, so she never gets a second tetanus dose that day. FMD never waits for a tetanus follow-up. A pre-kidding duty cannot record one vaccine: ask the vet
  first. Then unlink the duty (choose "— none —" in "Linked duty") and record the vaccine
  given on its own. Unlinking empties the type and the disease target the duty filled in:
  choose the type "Vaccination" again. Under
  "Advanced traceability & compliance", choose that vaccine in "Schedule/template name":
  "Enterotoxaemia (ET)" or "Tetanus (TT)", never "ET + TT pre-kidding". That name records
  both vaccines: a tetanus dose recorded under it counts as an ET dose for the two-week
  check and on her ET row, though she had no ET. Leave the disease target empty or write
  only that vaccine: a target naming both counts for both. Without the template, a record
  whose disease target is empty or typed in Telugu may count for no vaccine on the goat's
  schedule, and the two-week check cannot see it. What follows on the pre-kidding duty:
  it stays open, and closes only with a dose of both vaccines recorded through it, if the
  vet orders one (within two weeks of the first ET dose, tick "The vet ordered another ET
  dose"). Never close a duty by ticking both vaccines for a dose that gave only one: the
  record would say both were given that day, and each goat's schedule would show a
  vaccine that was not (after two weeks the app saves it without asking). On a
  pre-kidding duty, an ET dose recorded this way counts for the doe's yearly ET row, not
  for her pre-kidding course: if it is her only recorded ET dose, that row then asks for
  an ET booster 28 days later, close to kidding, and the monthly ET booster round lists
  her for it; inside her quiet period (14 days either side of kidding) the app leaves her
  out and her dose is owed: the next 1st or 15th after it lists her on an owed-dose round,
  unless one of her own duties asks for it ([Clinical sign-off](clinical-signoff.md) Q4).
  The two-week check still holds
  a second ET dose. A tetanus dose counts for her yearly Tetanus row. Her pre-kidding duty
  stays on the board, as it too closes only with both vaccines: skip it with the vet's
  reason when the vet says so. If it is still open at her kidding and her ET dose came in
  her last 6 to 2 weeks before kidding, the kidding closes it and puts "Tetanus (TT) after
  kidding" on the board (see "The dam after kidding" above).
- **Leaving a goat out of a round**: a sick or unfit goat is marked "Not fit today"
  instead ([Before you vaccinate](#before-you-vaccinate)), so her dose stays owed and the
  vet is asked if she fails again. For any other reason tick it in the round panel and
  choose why: "Not found, tag unreadable or other" (she is asked again at the next 1st or
  15th), "Not eligible (the vet's decision, or too young)" or, for the owner only, "No
  dose owed"; on a worm check only the first. "Not eligible" and "No dose owed" end every
  dose of the round's vaccines she was owed until that day, from this list or an earlier
  one, and every other open list (an "Owed doses" list too) stops asking her for those
  vaccines ([Working an Owed doses list](#working-an-owed-doses-list) step 3). A doe that
  may be in kid, or a goat younger than her record says, is not "Not eligible": record her
  pregnancy or correct her birth date instead (the same step 3). Type the
  reason and tap "Exclude selected targets" (Enter in the reason box does the same when
  only one action fits). A goat that
  dies or is sold leaves every round as "Left the herd". The record button waits while a ticked goat, a chosen
  arrival or a typed reason is not saved: save it, or clear it (untick, delete the
  reason, set the arrival to none), then review the pen again. Check the list before
  recording: a recorded dose is never edited.
- **A wrong health record is voided, not edited** (hfu-09). On the health log, or on
  the animal's health list, tap "Void record" on its row. The farm owner may void any
  record on any day; the person who entered a record may void it on the farm day they
  entered it, unless it holds a medicine withdrawal or a scheduled-disease suspicion
  (ask the owner). Write why the record is wrong. When the record was entered with other
  animals in one pen or batch entry, choose "Only <tag>" or "The whole entry". Before you
  confirm, the dialog shows what the void will do: whether a catch-up duty will ask for a
  vaccine again (the "Ask for ... again on the duty board" box, ticked; untick it only if
  the goat never needed that vaccine, for example the record was on the wrong goat), each
  dose no duty will ask for and why (a quarantine arrival's vaccine her batch schedule
  never gives, a kid still too young, a goat the vet kept out of the round, a deworming,
  the pre-kidding course), a vet check about two close ET doses that it closes, a
  movement restriction that stays until it is cleared, and an expense left as booked. A
  record still holding a medicine withdrawal needs the box "I confirm this medicine was
  not given to <tag>": the void lets the animal be sold before that date. The voided
  record stays in the log, struck through, with its reason; no round, schedule, sale
  check or report counts it. To correct it, record the right one (before or after the
  void). If the voided record was a round's record and the dose really was given, record
  it again through the round, or with its vaccine chosen in "Schedule/template name": an
  open herd round counts a dose recorded from the goat's page only with its vaccine
  chosen. For an "ET + TT" catch-up, give one combined vial and pick "ET + TT" in the
  round panel: one record covers both. A kid without colostral protection whose only
  early ET dose is voided: its quarantine booster duty is skipped; with "Ask for ... again"
  ticked the kid gets its 7-day ET duty back (on the duty board, not listed in the dialog);
  unticked, the dialog lists the kid's ET as not asked. Voiding one copy of a first dose
  entered twice moves the booster duty to the other copy.
- **A pen with more than 250 animals still needing the dose** (300 does in Foundation,
  400 male kids) is recorded in sets. The review lists the first 250 of them, in the
  order they were entered, and says how many still need it ("Reviewing 250 of the 310
  animals on this round's list in Foundation that still need PPR"). Record the set
  once the listed animals are dosed; the dialog stays open with the same details, and
  the next review lists the animals still left. The cost box is emptied after each
  set, because each record books its own expense: enter only that set's cost. After
  the pen's last set the dialog closes as usual.
- **A pen treatment without a round** (the vet orders oxytetracycline LA for 400 male
  kids) is recorded in sets the same way. Type the product name before reviewing: the
  sets are tracked by the event's type, date and product, and a pen of more than 250
  animals without a product name is refused with "Enter the product name". The review
  lists the first 250 animals of the pen not yet recorded with that product for that
  date ("Reviewing 250 of the 400 animals in Male kids not yet recorded for
  Oxytetracycline LA on 29 Nov 2026") and says how many it left out because they
  already have it recorded. Record the set once the listed animals are dosed; the
  dialog stays open with the same details and an empty cost box, and the next review
  lists the animals still left. If the dialog was closed after a set, open it again
  with the same pen, type, date and product: the animals already recorded drop out, so
  check the left-out count before dosing. Finish the pen's sets on the same date: on
  another date nobody drops out, because a dose on another day is another treatment.
  The review warns you when that happens. A dialog reopened the next day shows that
  day's date, so if animals the review lists already have the product recorded within
  7 days of its date (before or after it), a red warning above the list says how many
  and when ("250 of these animals already have Oxytetracycline LA recorded on 29 Nov
  2026"), each of them is marked in the list with its own date, and Confirm stays
  disabled. When the marked dates differ, the warning names the latest one. To finish
  that treatment, press "Use 29 Nov 2026": the date box takes that date, and the next
  review leaves out the animals already recorded for it and warns about any animal
  dosed in the days after it (a sick kid treated on its own). The set is then saved under that date, and the form then asks when the
  doses were given, so its withdrawal counts from the day you actually dosed it. Tick
  "The vet ordered this repeat (or the next dose of a course)" only when the vet
  ordered those animals dosed again; a save without it is refused ("Not saved: some of
  these animals already have this medicine recorded in the last 7 days"). If the listed
  animals have another product
  name of the same type recorded for the date ("Oxytet LA" for "Oxytetracycline LA"),
  the review says so: if it is the same medicine, type that name so they drop out. A
  pen whose animals all have the product recorded for the date says "Nothing left to
  record" and cannot be confirmed. For a clinical exam or a dung check the box is named
  "Product or check name". Tick "Include them: this is a second dose the same day"
  only when the vet ordered a real second dose that day; it lists every animal of the
  pen again, so it covers at most 250 animals at once. If another tablet recorded some
  of the listed animals after the review, the save is refused and nothing is written
  ("Some of these animals already have this product recorded for this date"): review
  the pen again.

## Medicines and meat withdrawals

Every medicine record keeps the goats from sale for as long as the farm's rule says, and
the record form shows it, with each goat's dose and any mark, before you dose. The rules and
their values are on [Clinical sign-off](clinical-signoff.md) (CAL-BAKRID, CAL-DEWORMING and
the checked medicines table).

**Adding a medicine to the farm's list** (the owner, the Farm Manager or the vet, when a
product is bought):

1. When you buy a medicine or vaccine, open Medicines and tap Add medicine.
2. Type its name as on the pack, choose medicine or vaccine, and choose how it is given (by
   mouth, injection, pour-on or spray). For a vaccine, choose the disease it protects
   against.
3. Copy the composition line from the label. For a medicine, tick each active ingredient and
   enter its strength in mg per ml, so the app can show each goat's dose: a label's % w/v
   times 10 (3% w/v is 30 mg per ml). The app refuses a strength that is not the composition
   line's figure for the ingredient, or the name's when the composition gives none. For a
   bolus, tablet, capsule, powder, granules or paste, leave the strength empty: the app then
   shows each goat's dose in mg.
4. Enter the label's meat withdrawal for goats in days. Enter 0 only when the label says nil
   for goats, and tick 'The label says nil for goats'; leave it empty when the label gives
   none for goats. Also enter the longest meat withdrawal the label gives for any animal.
5. Save. The app refuses an ingredient banned for food animals and shows the sale hold it
   will use. If the label holds other animals longer, ask the vet whether goats need
   longer.
6. A wrong entry is never edited: archive it and add it again. Records already saved keep
   their dates.

**Giving and recording a medicine** (a drench, an injection, a spray or dip, a vitamin, a
coccidiosis medicine):

1. Before you dose, open the record form: from the duty's Record button, from 'Record a
   treatment' on a FAMACHA, external-parasite or litter check, or from Record health event.
   Choose the type and pick each medicine you will give from the farm's list. If it is not
   on the list, type its name: the app then keeps the goats from sale for at least 28 days
   and cannot check its marks or doses. Ask the owner or the vet to add it on the Medicines
   page.
2. An antibiotic, a pain and fever medicine or a tick fever medicine is given only on the
   vet's prescription: write the vet's name in 'Vet' (with the registration number if the
   prescription shows it), the prescription's number or date in 'Prescription number or
   date', the illness in 'Disease target' and the ml given in 'Dose'. A seller's antibiotic
   from the arrival card: record it as a Treatment dated the purchase day, with the seller's
   prescription if the card shows one.
3. A reserve antibiotic (the form names it) also needs a lab culture result or the vet's
   written reason, and only a culture result for a male in the Bakrid lot within 6 weeks of
   Bakrid. If any of this paperwork is missing because the medicine was already given, tick
   'Already given without this paperwork': the record is saved and the vet gets a duty to
   review it.
4. A treatment that gave no medicine (a wound cleaned, a hoof trimmed): tick 'No medicine
   was given'. Any other record that names no medicine keeps the goats from sale.
5. A course given on several days: record it once, on its first day, with the number of days
   in 'Days given'. If you record each day on its own, enter 1 each time. A medicine given
   every 2 or 3 days (a tick fever medicine): record each dose on the day you give it.
6. Review the pen, or open the goat, and read each goat's mark before you dose (see 'A goat
   with a mark').
7. Weigh each goat that gets levamisole or closantel on the day you dose it (a bought goat
   in quarantine: its arrival weight). Give each goat the dose the app shows: levamisole and
   closantel by its own weight, never more than shown; fenbendazole and ivermectin by the
   5-kg band shown; a kid under 2 months, every drug by its own weight. Dilute levamisole
   for kids so you can measure the dose.
8. Give each by mouth by the goat's weight, one after the other, never mixed, and never
   starve goats before drenching.
9. On a pen or batch record, mark what each goat got: leave a medicine out on the row of a
   goat that did not get it.
10. Read 'Not for sale until'. Leave it, or enter a later date if the label or the vet says
   longer. An earlier date needs the vet's name and prescription in 'Vet's authority'. (The
   form fills 'Vet's authority' from the prescription: check it.)
11. Spray-mark each goat the record keeps from sale, and keep it marked until its 'Not for
   sale until' date: mark it again whenever the mark fades.
12. If the record's date is before today, say when the doses were given: on that date, or
   today. Then save.
13. A male marked 'Bakrid lot': treat him if he needs it. With this medicine he cannot be
   sold for Bakrid and leaves the Bakrid lot, so tell the owner. A drench: where one with a
   shorter hold will do, use it. An antibiotic: give the first-line antibiotic for the
   illness, as the vet prescribed; never a reserve antibiotic, and never a switch to another
   antibiotic, to shorten the hold.

**A goat with a mark:**

1. Do not give the goat the drug its mark names. If the mark says two of her medicines give
   the same drug, give it once, from one of them.
2. On a pen, round or batch record: if she got the record's other medicines, choose 'Gave the
   rest, left the drug out' on her row; if two of her medicines give the same drug and she
   got one of them, choose 'Gave only' that one; if she got none of them, choose 'Not given:
   leave her out' (on a quarantine batch duty never leave her out: leave only the marked drug
   out on her row, and she counts as drenched).
3. Give what the mark says instead, on its own, and record it on that goat.
4. Choose 'Given anyway' only when the vet ordered it or it was already given.

**A banned medicine:**

1. Do not give it.
2. Ask the vet for another medicine.
3. If it was already given, tick 'It was already given': the goat is kept from any sale for
   2 years, and the vet gets a duty to review it unless you enter the vet's prescription.
4. Tell the owner the same day. If a goat given a banned painkiller dies, bury it deep or
   burn it: never leave it where vultures can feed.

**After a coccidiosis medicine: the T heap:**

1. From the treatment day until the date shown, sweep the treated kids' pen dung and bedding
   onto the marked T heap, not the main pit.
2. The owner decides which field gets the T heap.
3. No field gets that heap more than once in 3 years.

**The tick recheck** (the vet's recheck duty, 5 to 7 days after a pen's tick treatment; its page opens from the duty):

1. Between the dates the duty names (5 to 7 days after the treatment), catch each goat the
   duty names, by its ear tag. A recheck whose duty names no goats (the ticks were not
   counted before): pick the 5 goats of the pen with the most ticks now.
2. Count its live adult ticks the same way: ears, neck, inside the legs, udder or scrotum,
   belly and under the tail. Wear gloves, and never crush a tick.
3. Count the quarantine pen's goats last, after all the other pens, with that pen's own
   boots and tools, then wash your hands with soap.
4. Enter each goat's count and the day you counted. A goat sold or dead is shown as such and
   needs no count; leave a goat you cannot find empty (the app then cannot judge the drug).
5. Save. The live ticks must be down by at least 9 in 10, from at least 20 counted before.
   If not, the app asks you to check the counts and whether the pen was treated by the
   label; then it records that the drug failed, gives the pen a duty to be treated again now
   with the next drug (amitraz, then the drug the vet names), and the farm's next tick
   treatments use it.
6. The quarantine shed gets one duty, never two: its own skin treatment comes back and says "Ticks
   survived ...". Treat only the goats it names, with the drug it names, never the one that failed.
   A goat left out of the first treatment is not on it. When you treat a part of them today, the
   duty goes on naming the others; the second treatment comes 14 days after this one.

**Selling or culling an animal** (the owner or the Farm Manager):

1. Open 'Change status' and choose Sold (or Culled) and the date.
2. Read the dialog. 'Medicine withdrawal: not for sale until [date]' means the sale is
   refused until then.
3. 'FMD vaccine on [date]: the carcass may show an injection blemish until [date]' means:
   tell the buyer, or sell after that date. The sale goes ahead.
4. Sell. The sale's notes start with the FMD caution.

## Adding the goats you already own

Start with the goats already on the farm, before recording any new purchase. On the
dashboard's welcome card the owner's first step, "Add the goats you already own (no
quarantine)", opens Add animal in "Already on the farm – bought earlier". "Save and add
another" keeps the mode, pen, reason, seller and purchase date, so a register of 20–30
goats goes in one after another (a bigger herd waits for the bulk import).

- **Bought earlier**: enter the purchase date, and the price and seller if you have them.
  A price books the purchase as an expense on that date (leave it blank for no cost). Pick
  the goat's pen: there is no quarantine for it.
- **Born here**: enter the date of birth (or an estimate) and pick its pen: Male kids or
  Female kids for a grower, Foundation for a doeling, Breeding for a mature doe or buck
  (12 months and 22 kg for a doe, 12 months and 25 kg for a buck).
- **Bought in the last 45 days**: use "New purchase" with the real purchase date, so the
  quarantine duties follow the days it still has to go.

**A batch's ear tags.** On Purchases › New batch, type the goats' ear tags in "Ear tags",
one per line, in the same order as the arrival weights beside it: the first weight is the
goat with the first tag. There must be exactly one tag per goat, no tag twice and none
already on a goat of the farm; the form says which tag is wrong. Left blank, the app numbers
the goats B12-01, B12-02 … (12 is the batch number shown as #12 in the list; a batch of 100
or more gets three digits, B12-001), so paint or write those on the goats. Tags of that
shape (B, a number, a dash, a number) belong to the batches: Add animal, a kid's tag at
kidding and the ear-tags box all refuse one ("Tags like B12-01 are reserved for purchase
batches"). Goats bought before this release keep their long B12-dc391be343a9-0004 tags;
they cannot be renamed yet.

Bought goats leave quarantine on day 45 by sex: the duty reads "females to the Foundation
pen, males to the Male kids pen" for a mixed batch, and the crew pens each group as it says.
A goat the release places elsewhere is named after the pens by ear tag: "release to the
Foundation pen; except: B12-02 → Delivery, B12-05 → Recovery". That is a doe recorded
pregnant (her pregnancy pen by her gestation day on the release day: Pregnancy A, Pregnancy
B, or Delivery from day 135, ready to kid), a dam that kidded in quarantine and her kids
(Recovery), or a kid born there whose dam is gone (its kid pen). Pen each named goat where
it says: her records and her feed line go there. The duty on the tablet names every such
goat, however long the list. Only the stored English text, which must fit 200 characters
(the SMS reminder, and a release duty created before duties had Telugu titles), may end
"+3 more"; the batch's page under Purchases lists them all. A batch of a single doe in kid
simply reads "release to the Delivery pen" (or her pregnancy pen). The batch's page says the
same under "After quarantine", one line per goat placed elsewhere. Weigh each male as he is
released, so his ration and his fattening record start from a real weight.
The Male kids plan feeds a male over 3 months the 60:40 mix for his first 14 days there,
on a line of its own ("Moved in (first 14 days: step-up before the finisher)"), then the
50:50 finisher: his concentrate rises in two steps instead of doubling overnight. Q16 of
[Clinical sign-off](clinical-signoff.md), decided on 18 December 2026, replaces these steps
once ration-steps-and-et-gates ships: 7 days of Flush 70:30 after the release, males then
60:40 to day 21, and the finisher only when the male's ET course qualifies. Buying bucks to
keep? Choose "Breeding bucks to keep" on the batch form, or "Keep for
breeding" on a male's page: the dashboard then never suggests him for sale, and suggests
Breeding once he is 12 months and 25 kg. A kept buck stays in Male kids until then, then
moves to Breeding. A male bought before this release may still be in Foundation: the owner
moves him to Male kids (or Breeding) from his profile ([Deployment](deployment.md#bought-males-released-into-foundation-and-goats-stranded-in-quarantine)
lists them).

## A pregnant doe in quarantine

Work each protocol vaccine duty of a purchase batch with [Before you
vaccinate](#before-you-vaccinate), from the duty's own review. Only these facts are
specific to quarantine:

1. The duty closes when the listed goats are recorded, even when the app left some out,
   and the batch release still runs. A goat under a disease hold is left out, and the
   release waits for her clearance.
2. A goat left out of a quarantine dose gets it on a catch-up list for the batch on a later
   handling day (day 11, 18, 25, 30, 32, 39 or 53, then every 7 days), never within a week
   of a drench for PPR, goat pox, FMD or HS, and never FMD within a week after her own ET.
   A goat left out for a pregnancy rule, her quiet period or the Bakrid lot gets no
   catch-up: her dose is owed after her release, on the herd's "Owed doses" lists on the
   1st or 15th once her reason has passed. A dose no handling day can give gets the vet's
   look ("Vet: … decide her doses").
3. A fever or illness mark on a quarantine dose day lasts 1 week, so she is checked again
   at the next handling day; any other sign lasts 2 weeks, then 1 week after each later
   failed check on a live vaccine (days 11 → 25 → 32 → 39).
4. No vaccine but ET + TT while a goat's quarantine drench is owed, nor within a week
   before or after it; no vaccine on the day she leaves quarantine. On release day the
   goats join the herd's open rounds, and a catch-up round for CCPP or HS if one is owed,
   but dose them from the next day. A fluke drench or a re-drench that is late still holds
   PPR, goat pox and FMD: give it first, or the owner skips that duty. A drench typed on
   every goat's own page closes the batch's duty by itself.
5. A goat still in the quarantine pen is worked last, with that pen's own boots and tools.

What the app does around those steps:

- A duty whose list is empty today (every goat left out, with the reason under "Left out
  today") closes when you confirm the empty record: no dose is saved, and the app says
  "Duty closed: no goat on its list needed this dose today." or "Duty closed with no dose
  today: the goats left out get it later (on their catch-up day, or after release)." A
  catch-up or follow-up closes by itself once every goat it lists has left the quarantine
  pen or has had that dose; a goat who leaves is taken off the lists she was on.
- A goat that is not drinking on drench day is ticked "Not drinking: drench later": she is
  on the next day's drench catch-up ("Saved with no drench today: … not drinking — on
  tomorrow's drench catch-up." when nobody drank). The catch-up stays on its day: if it is
  missed it shows as overdue, so drench her as soon as she drinks. If the owner skips her
  catch-up, the vet gets a duty to decide her doses and no other drench is booked for her.
- FMD waits a week after an ET + TT, ET, tetanus or Black Quarter dose, and while an ET
  follow-up still lists her; a tetanus follow-up waiting for stock never holds FMD. While
  her ET is overdue no FMD catch-up is booked for her; if her quiet period (or the Bakrid
  lot's hold) comes before any day her FMD could be given, she gets it after her release.
- Record a vaccine for the batch from its step. A batch or quarantine-pen vaccination that
  is not linked to a step is refused while the batch has goats in the pen; a goat on her
  own can still be recorded one at a time.
- The drench steps say "no levamisole for a doe whose udder is filling": leave levamisole
  out for her. The fluke drench (triclabendazole) has no "no albendazole" mark: it gives no
  albendazole.

A doe bought in kid and recorded pregnant on arrival (Breeding › Record a pregnancy from an
off-farm service) still follows her batch's quarantine duties, worked the same way: each
vaccine duty leaves her out of the vaccines that wait for her, and its review lists her
under "Left out today" with the reason and the day her dose is owed (after her release, on
an "Owed doses" list). For the rest, the review of each
batch duty marks her row with what to watch, in yellow. What she is given
was decided on 18 December 2026 ([Clinical sign-off](clinical-signoff.md) Q14, with the
clusters that build it); the marks below are what the duties show today:

- **Day 4, the quarantine drench.** "Pregnant (day 32): no albendazole for this doe. Give fenbendazole
  in its place, always with the farm's second dewormer (closantel or levamisole); never
  fenbendazole alone." She is marked while she is below day 45 of her pregnancy on the date
  of the record. Albendazole is labelled against use in early pregnancy: the quarantine
  drench gives her fenbendazole, levamisole (left out where the app marks her), ivermectin
  by mouth and closantel, never albendazole. A goat drenched since arrival stays on the
  list, marked with the product and date; one that had the full quarantine drench is left
  off it. A goat that is not drinking is ticked "Not drinking: drench later" and listed on
  tomorrow's drench catch-up; not drinking twice running, the vet sees her. A herd
  deworming round marks such a doe the same way, on its round panel and its pen review, and
  marks every female of 6 months or older in the breeding pen too ("In the breeding pen,
  she may be in kid: no albendazole for this doe…"), since the bucks run with the does; to
  leave her out of a round, exclude her with a reason as usual (that leaves her out of every
  dose the round gives).
- **Day 11 PPR and Goat Pox.** She gets no Goat Pox while she is, or may be, in
  kid, no PPR from day 90 of her pregnancy, and no vaccine at all from 2 weeks before
  kidding to 2 weeks after; a doe bought at 3 months or older, or of unknown age, is taken
  as possibly in kid. The duty's review lists her under "Left out today": never dose her
  from it.
- **Day 4 ET + TT dose 1, and the day-25 booster.** A doe recorded pregnant on arrival at
  about day 93 to 133 has her pre-kidding ET + TT due within two weeks of the day-4 dose;
  the day-25 booster can meet her pre-kidding booster the same way. Her row says
  "Pregnant: her pre-kidding ET + TT is due on …. Give one ET dose, record it once, and ask
  the vet which", and her pre-kidding duty on the board says "(her batch's ET + Tetanus is
  due …: give one dose)". If she already had her pre-kidding dose, her row says "Had
  pre-kidding ET + TT on …". Once the batch's ET + Tetanus is recorded for her, her
  pre-kidding duty says "(had ET on …: ask the vet first)" instead.
- **A second ET dose within two weeks is not saved** ("Not saved: B12-03 had an ET dose on
  …"): ET from the batch's ET + TT steps, a herd round (the May ET round, an ET booster and
  repeat round) or the pre-kidding dose, within 14 days of another. The review of such a duty or
  round marks the goat before anyone doses ("Had an ET dose on …: no second ET dose unless
  the vet orders it") and Confirm waits for an answer. A one-animal record (her pre-kidding
  duty, or an ET vaccine typed for one goat) shows the same line and the boxes as soon as
  the goat and the vaccine are filled in, before Save. If the vet orders another ET dose,
  tick "The vet ordered another ET dose". If the dose was already given and no vet ordered
  it, tick "Already given, not on the vet's order": the record is saved as it happened and
  the vet gets a "Vet check" duty for that goat. Never tick the vet's box when no vet
  ordered it. If the vet says no second ET in a herd round, leave her out of the round
  with a reason, but only after recording the round's
  other vaccines for her: leaving her out of a round leaves her out of every vaccine in it,
  and the round can then close without them. In a round that asks two or more vaccines (a
  kids' 4-month round), record the round's other vaccines for her first, then leave her
  out, then record the vaccine she is kept off for the rest of the pen. The round panel
  says so when you select a goat to leave out. A pregnant doe whose pre-kidding
  ET + TT is due within two weeks is marked on a herd round's ET too ("Pregnant: her
  pre-kidding ET + TT is due on …"). A pre-kidding duty within two weeks of an ET dose says
  so on the board: "(had ET on …: ask the vet first)", including an ET dose recorded after
  the duty was created (a herd round's or the batch's).
- **Her pre-kidding booster is saved on its day.** The booster is the second dose of her
  pre-kidding course, not a second ET dose. Record it from its duty on the board. If her
  first pre-kidding dose was given a few days late, or the batch's ET + TT dose was
  given in its place, the booster is still saved on its own day, as long as that one dose
  came at least 10 days before. Closer than 10 days, or when she has already had two ET
  doses, the app asks for the vet's word as above.
- **A batch duty doses only the goats its review lists.** A goat it leaves out is shown
  under "Left out today" with the reason; record the duty for the others. If a goat it left
  out was vaccinated anyway (by a camp team, on the vet's order), tick "Vaccinated anyway"
  beside her name when you record, so her dose is saved. If the vet keeps another goat off
  a batch dose, mark her "Not fit today" or leave her out with the reason before
  recording.
- **Recording her batch ET + TT or pre-kidding dose** in Telugu, or when only one of ET and
  tetanus was given: see "The quarantine ET + TT steps and the pre-kidding ET + TT duties
  are one dose of both vaccines" and "Only one of the two vaccines was given" under [Kids'
  vaccinations and parasite checks](#kids-vaccinations-and-parasite-checks), the guide's
  section on vaccine duties.

## Monthly weigh day

Every 30 days the board gives the Animal Mover a "Monthly weighing round". Weigh before
the morning feed (06:00–06:30), grow-out pens first. Gut fill moves live weight by 3–4% in
the 6–8 hours after a feed: 0.6–0.8 kg on a 20 kg grower, a fifth to two-fifths of its
month's gain, so only weights taken at the same time of day compare. Record each weight
before closing the round: open the animal and use "Record weight" (the date is today
unless you enter the day it was really weighed). These weights size the pens' rations and
show when a doeling reaches 22 kg for breeding and a male 24 kg for sale. The round closes
only once the farm has at least one weight dated from 7 days before the round's date up to
today; Done before that is refused with "Record the weights first", and the round stays
open. If the round cannot be done (the scale is broken), skip it with a reason instead of
tapping Done. The worker tablet's duty board has no weight entry yet: until "Weigh a pen"
(UI-015) ships, write the weights on the weigh sheet and ask a manager to record them and
close the round on the web app. Done on the tablet before the weights are entered is
refused with "No weights are recorded for this round yet. Give the weigh sheet to the
manager", and the round stays on the board; once the manager has entered the sheet, Done
on the tablet closes it too (the tablet resends the refused Done, kept as a review receipt,
with its original key). If nobody could weigh, the Mover tells the manager, who skips the
round on the web app with the real reason (the tablet's Skip records only "Skipped on the
tablet").

## Going live with health records

The kids' and booster rounds decide whom to list from the doses recorded in the app. On a
farm that has only just started recording, the first rounds after the upgrade can
therefore miss some growers and ask again for doses others already had. Work through
these steps with the farm owner once, when the release goes live (the server side, and
its order, is in [Deployment](deployment.md#vaccination-records-at-go-live)):

1. **Record the doses already given.** For each animal, record every documented earlier
   FMD, PPR, ET, Goat Pox, CCPP, HS and deworming dose, with the date it was really given:
   on the health form pick the animal, the type (Vaccine or Deworming) and the vaccine in
   "Schedule/template name". A dose is documented by a seller's card, a camp slip, a vet's
   certificate, or the animal's record on the Bharat Pashudhan (NDLM) portal, which the
   District Veterinary Officer's office can show for its ear tag. Record a camp pox dose as
   Goat Pox only when the slip names goat pox vaccine. Record a vaccine that contains ET
   toxoid (an ET + TT vial, a multi-clostridial vaccine) with "ET" in the disease target or
   under Enterotoxaemia (ET): a record whose text names no vaccine the app knows counts for
   none, so a doe's dose before kidding would not count as her kids' ET cover. Leave the
   next-due date empty for a dose copied from a camp slip, a seller's card or a vet's
   certificate, unless the farm vet sets one for that animal: the rounds treat a next-due
   date as the dose's due date, so a printed date shorter than the farm's repeat (PPR and
   Goat Pox 3 years, FMD 6 months, ET 12 months) can make the next round give the dose
   again (a PPR-EP camp dose recorded with the slip's yearly date is given again on
   15 December). Do it before the upgrade, on the
   release still serving: the new release's first sweep runs a few minutes after it starts
   and puts this month's kids' and booster rounds on the board. A dose recorded later still
   counts, by each round's own rule, in the open rounds that list the animal, but until it
   is recorded they ask for it. For FMD and ET record at least the last two documented
   doses, so the course reads as complete: an animal with only one recorded FMD or ET dose
   (or two less than 14 days apart), adults included, is treated as unprimed and listed by
   a booster round when that dose is recent (its booster date is less than about eight
   months before this month's 1st: the 240-day catch-up), as the register decided for an
   animal of unknown history ([Clinical sign-off](clinical-signoff.md) Q2).

   A dose the seller gave before you bought the animal is the exception: the release
   still serving refuses any health record dated before the animal's purchase date, and
   it has no box for a seller's dose. Record those doses right after the upgrade, on the
   new release, before you run the repair (step 2) and before the crew works any kids' or
   herd round. On the health form pick the animal, enter the date on the seller's card,
   tick "Given before this animal was bought (seller's record)" and write the source in
   the notes ("seller's card", "vet's certificate"). Without the tick a date before the
   animal's purchase date is still refused. The box shows only for a bought animal, one
   at a time with no linked duty, and only once the date is before its purchase date: a
   dose given on the purchase day or later is the farm's own and is recorded without it,
   and a farm-born animal has no seller's dose. A seller's dose carries no cost, and the
   dose then counts like one given on the farm, by each round's own rule. The first sweep
   may already have listed the animal for it: a grower bought at five months, whose seller
   gave FMD, PPR and Goat Pox at four, is in the 4-month kids' round. As soon as the dose
   is recorded, each open round that lists the animal credits it by that rule: a kids'
   round stops asking for it, and a herd round does too while the dose still covers the
   animal until that vaccine's next whole-herd round (its repeat date reaches that round
   less 28 days: for FMD and ET a dose from the last few weeks, for PPR and Goat Pox an
   adult's dose from about the last two years; a vet's next-due date on the record is its
   due date instead; [Clinical sign-off](clinical-signoff.md) Q1); a round left with
   nothing to ask closes. Until then, tell the crew not to dose that animal in those
   rounds. A lone FMD or ET dose recorded this way is not on a booster
   round already on the board: the gap report (step 3) lists it in its booster lists.
   The app sets the dose's meat withdrawal from the seller's dose date by the
   farm's rule; if the seller's card shows a later withdrawal date, enter it on the record
   (an earlier one needs the vet's authority): one still running after you bought the
   animal then holds its sale and cull until that date, like a withdrawal the farm sets. A
   card naming a medicine that is not a dewormer or a vaccine: record it as a Treatment on
   the purchase day, with the card's date in the notes. A seller's dose with no card
   or no reliable date is not recorded, and the animal is vaccinated, not excluded: give
   it each dose its rounds list it for, as for a goat never vaccinated (for FMD and ET
   that is the round's dose and its booster 4 weeks later). For example, a grower in the
   4-month kids' round (FMD, PPR and Goat Pox) whose seller says he gave PPR but has no
   card gets all three vaccines through the round. Most bought goats have no FMD record:
   since 2024 the national programme has vaccinated sheep and goats against FMD only in
   migratory flocks of five northern states, so expect to give nearly every bought adult
   the two-dose FMD and ET courses.
2. **Settle the rounds opened before the upgrade.** Run the repair as a dry-run, go
   through its report with the owner (see
   [Deployment](deployment.md#herd-rounds-opened-before-the-upgrade)), and run it with
   `--apply` only once the owner agrees:

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/repair_round_quarantine_targets.py --farm-id 7 --verbose
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/repair_round_quarantine_targets.py --farm-id 7 --apply
   ```

   `--verbose` lists, under each round's line, the tags of the animals each pass would
   credit or exclude, each credit with its vaccine and the date of the dose it counts.

3. **Run the gap report** once the first sweep has put this month's rounds on the board.
   It writes nothing:

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/report_vaccination_gaps.py --farm-id 7
   ```

   It prints four lists for the farm, each line one animal and one vaccine. A round on
   the board keeps the list it was given when the sweep put it there: an animal
   registered, or a dose recorded, after that is not added to it, and the report says
   so rather than name a round that does not list the animal. `next_herd_round=` names
   the next whole-herd round that gives the vaccine, and the `series=` after it that
   round's series; `next_sweep=True` means the next cadence sweep issues that herd round
   today. A line marked `adult` is an animal over 12 months old, and `age_unknown` one
   with no recorded birth date. A line with `excluded_from=` also names the latest round
   of that vaccine that listed the animal and left it out: its month, its series
   (`excluded_series=`) and `excluded_reason=`, the reason recorded (late pregnancy, sick
   on the day). That round may still be open, or closed (done or skipped) if it was due
   on or after `catch_up_from=`: a round closes once every animal it asks is vaccinated or
   left out, and the vet's decision still stands. On a Missed by the kids' course line,
   `excluded_vaccine=` after it names another vaccine the animal was left out of, which
   the kids' round for that line would also ask (its FMD line, when it was left out of
   the Goat Pox round). A line with `excluded_from=` was excluded on purpose: do not add
   it to another round; ask the vet. An `excluded_reason=` ending “repair, approved by the
   farm owner)” was recorded by the go-live repair (step 2), not by the vet: it left a kid
   out of a herd round because it was too young for it, or a batch arrival whose
   quarantine protocol gives that dose. There is no vet's hold to keep, but the line still
   offers no round to add the animal to: record a dose it already had, or vaccinate it as
   the vet advises. The First doses list never shows such a reason.

   - **Missed by the kids' course**: animals with no recorded valid dose of the vaccine
     that no open round asks for and no kids' round will list. These are growers past
     the kids' rounds' 240-day catch-up, and kids due this month whom this month's
     kids' round, already on the board, does not list: registered after the sweep,
     excluded from it, or left in a round that was skipped or closed. Adults with no
     recorded dose are listed too: the header counts them (`adults:`), and their lines
     come after the growers' and kids'. `next_herd_round=` is the first round that will
     ask (for ET the 1 May ET round; for PPR and goat pox, before the farm's first
     15 December round, its first round at the next 1st or 15th, or the 15 December
     round for an animal the first rounds hold: her latest first-round listing is on a
     round nobody skipped, or a "Not eligible" or "No dose owed" about her dose stands
     with no list taking her in since; no later first round lists her), often months
     away. A doe held by a "Not eligible" because she might be in kid, whose pregnancy is
     now recorded: ask the vet, then do as
     [Working an Owed doses list](#working-an-owed-doses-list) step 3 says (add her by
     hand to an open first round of that vaccine; when none is open, the vet gives the
     dose on her own record when its form allows, usually from 14 days after she kids).
     `add_to=` names this
     month's kids' first vaccinations round of that age when it is open, the animal is
     not on its list, and the line is neither an adult's nor marked `excluded_from=`.
     An adult most likely had the vaccine before the app, so its line has no `add_to=`.
     An adult line waits for `next_herd_round=` unless the vet says otherwise. For each
     other line, do one of these:
     - record the dose the animal already had, with its real date (as in step 1, which
       also says how to record a dose the seller gave);
     - on a line with `add_to=`, open the round it names (the kids' first vaccinations
       round of that age: 4 months for FMD, PPR and Goat Pox, 2 months for ET as seeded)
       and, in its round panel, use "Add an animal to this round" with a reason. Adding
       an animal to a kids' first vaccinations round asks it for every vaccine of that
       round it has no record of (FMD, PPR and Goat Pox at 4 months), not only the
       line's vaccine. Its recorded doses are credited and the round asks only for what
       is missing; its booster round follows in a later month. A line with no `add_to=`
       has no such round to add it to (no kid was due, the round is closed, the animal
       is on its list but excluded, or it is marked `excluded_from=`): use one of the
       other two;
     - or vaccinate it as the vet advises and record the dose on the animal.

     A single earlier dose of FMD or ET, once recorded, needs its booster, and
     a booster round already on the board does not list the animal: run the report again
     at once and act on its line in the booster lists below. If its booster date is more
     than about eight months before this month's 1st, no booster round lists it, and the
     report puts it in the last list, Single doses past the booster rounds.
   - **First doses due this month or next, and the round that asks**: animals with no
     dose recorded whose first dose is due this or next month, and the round that asks
     for it (`round=`): the open round that lists the animal now (its month; `series=`
     when it is not a kids' round, such as the PPR or Goat Pox herd round), or this
     month's kids' round when the sweep has not put it on the board yet, or next
     month's. If any of them was vaccinated before the app, record that dose with its
     real date before the crew works the round, or the kid is vaccinated again (a dose
     the seller gave as in step 1). A kids' round that left the animal out on purpose
     (a vet's hold such as "Weak, vet to see", or a seller's dose with no card) does not
     stop a herd round that still lists it from asking: a kid in its last catch-up month
     is on every round that would ask it, and a grower can be on a herd round opened
     before the upgrade. Its line then names both rounds. On a line with
     `excluded_from=`, the round in `round=` still asks: ask the vet before the crew works
     it, and if the hold stands, exclude the animal from that round too, with the same
     reason. As in step 1, an exclusion leaves the animal out of every vaccine that round
     asks: first record through the round any of its other vaccines the vet still wants
     given.
   - **Booster rounds this month or next**: animals whose FMD or ET course is unboosted
     (one recorded valid dose, or two less than 14 days apart) and whose booster date falls
     in this or next month's booster round, and the round that asks for the booster
     (`round=`, as above). `round=none`
     means no round will: the booster date falls in this month's booster round only, and
     that round, already on the board, does not ask for it (the dose was recorded after
     the sweep, the animal was excluded, or the booster round was skipped). On a line
     with `add_to=`, open the booster round it names and use "Add an animal to this
     round" with a reason, or give the booster as the vet advises and record it;
     otherwise `next_herd_round=` is its first ask. A line marked `excluded_from=` has no
     `add_to=`: ask the vet. A line marked `adult` is an animal over 12 months old: its
     one recorded dose is most likely only its first in the app. Record its earlier dose
     with the real date, or the booster round asks for a second dose. The report counts
     a line marked `age_unknown` with the adults: the animal may be one. An adult of
     unknown history gets that booster: one dose alone does not protect
     ([Clinical sign-off](clinical-signoff.md#q2-boosters-for-animals-whose-only-recorded-dose-is-their-first-in-the-app)).
   - **Single doses past the booster rounds**: animals whose FMD or ET course is
     unboosted (one recorded valid dose, or two less than 14 days apart) with its booster
     date before this month's catch-up window (`catch_up_from=` on the farm's first line,
     240 days before this month's 1st), with no open round asking for the booster. No
     booster round will ever list them: `next_herd_round=` is their first ask, often
     months away (for a grower's ET the 1 May ET round). For each line, give the
     booster now (one dose alone does not protect), except to a doe within 14 days of
     kidding, before or after it, and record it when given. Adults are
     not listed one by one: the header counts their doses (`adult doses:`), and the list
     ends with their count, by vaccine; they get the booster too
     ([Clinical sign-off](clinical-signoff.md#q2-boosters-for-animals-whose-only-recorded-dose-is-their-first-in-the-app)).

   Run the report again after recording or adding, and act on any new line: a dose
   recorded now can leave its booster with no round (`round=none`) or past the booster
   rounds. A line dealt with is gone, or now names the round that asks for the dose
   (`round=`).
4. **Record the kids' rounds through their form, never with "Done".** Since the tablet
   release of duties-05, a vaccination, deworming, pregnancy-scan or kidding duty on the
   farm tablet has no "Done" and no "Skip": its card has one large button that names the
   job ("Record vaccination", "Record deworming", "Record scan result", "Record
   kidding") and opens its health, scan or kidding form; recording there is what closes
   the duty. A worker who may not record that form sees "Linked form unavailable with
   your permissions." instead, and the vet or a manager records the round. Before that
   release the card showed "Done", which the server always refused; offline it even
   showed "Saved", but nothing was recorded: a kid vaccinated that way has no record,
   and the next month's round asks for the same dose again. A tablet takes a new release
   the first time a worker page loads with signal after the upgrade ([Worker tablet
   app](#worker-tablet-app), duties-12): open its board once, and check that a
   vaccination card shows "Record vaccination" ("టీకా నమోదు చేయండి" in Telugu) and no
   "Done". Until it does, keep the kids' rounds off that tablet, and a manager or the
   vet records them on the web app's health form, one vaccine at a time, as described
   above. A "Needs review" receipt an earlier "Done" left on a tablet stays there until
   a worker dismisses it (device writes are never deleted silently): the dose it stood
   for was never recorded, so record it on the health form with its real date, then
   dismiss the receipt.
5. **Void a wrong back-dated dose; do not leave it.** A dose typed with the wrong date or
   on the wrong animal in step 1 keeps the goat counted as dosed (or held from sale) for
   good. Void it on the health log ("Void record", see
   [Kids' vaccinations and parasite checks](#kids-vaccinations-and-parasite-checks)),
   then record the right dose with its real date, before or after the void, from the
   goat's page or through the catch-up duty the void puts on the board. That duty asks
   only while the goat really owes the dose: it stops asking once the right dose counts
   by its rule, and it accepts the right dose with its true, earlier date. A dose a closed
   herd round lost is judged as that round judged the goat on the day it took her in, and
   also by her own schedule, so a corrected date never asks a dose months early. Leave
   "Ask for ... again" ticked for a wrong date; untick it for a record on the wrong goat.
6. **Record each adult doe's last kidding, service or scan.** The app leaves a doe that may
   be in kid out of goat pox and PPR (and, near kidding, out of every vaccine) from what is
   recorded: a doe in the breeding or pregnancy pens with no service, scan or kidding on
   record is taken as possibly in kid. Record each adult doe's last kidding, her last
   service and her last scan with their real dates, so the rounds dose the does that are
   open and leave out only those that may be in kid. A doe in the Foundation or Resting pen
   with nothing recorded is taken as open: record each doe's service (an estimated date if
   needed: "Record a service" for a doe bought in kid or covered off the farm) or have her
   scanned before the first PPR and goat pox rounds, so the app gives no goat pox to a doe
   it knows may be in kid.
7. **Expect the first PPR and goat pox rounds.** Until the farm has its first 15 December
   round, the farm's first PPR and goat pox rounds ("First PPR round (date) — listed
   animals only …; next: 15 December") come at the first 1st or 15th (the 15th in February,
   June, August and October) after its goats are recorded, and again at each later 1st or
   15th for goats recorded since, until 17 November; from then the 15 December round asks
   them. Record the herd and its documented doses before then (step 1). Work them by
   [Before you vaccinate](#before-you-vaccinate). A skipped first round comes back at the
   next 1st or 15th, without the goats a "Not eligible" or "No dose owed" left out: the
   15 December round asks them again. To dose one sooner, add her by hand to an open first
   round of that vaccine; when none is open, the vet gives the dose on her own record,
   after checking its form ([Working an Owed doses list](#working-an-owed-doses-list)
   step 3). An adult with no FMD or ET record waits for the next
   FMD round (1 March or 1 September) or the 1 May ET round unless the vet doses her
   sooner.
8. **Owner: before the first vaccination day.** Name the registered vet who supervises the
   PPR and goat pox sessions and leaves the reaction kit with written doses (the app gives
   no dose for it), and have a sharps box and an ice box for every vaccination day.

## Worker tablet app

`/worker` provides the field-worker workflow: a Telugu-first PWA (installable on the
farm tablet's home screen) with tap-your-name + PIN sign-in, the day's duties as large
cards, and a transactional IndexedDB outbox. Each manual completion or skip is committed
on the device before its first request and retains one `Idempotency-Key` across retries.
The UI acknowledges saving only after storage commits. Storage/capacity failures refuse
the new action while preserving existing work. Successful replies become receipts;
conflicts and other definitive rejections remain visible for review, and a duty with one
refuses a fresh action until it is retried or dismissed; the one exception is a weighing
round refused for missing weights, where Done on the card retries the refused Done itself
(duties-fu-03). A `429` (the server's write limit, or a busy edge) is not a rejection: the
duty stays pending with its key, and the tablet's queue waits the server's `Retry-After`
before sending it again (platform-01). Operations older
than 72 hours require review and are never silently expired. PIN model:

- One-time setup runs on the tablet: `/worker/login` offers "Set up this tablet", where
  a manager/owner signs in (password + TOTP or recovery code) and picks the farm to pin
  (`herdly.tabletFarm`). Pinning ends the temporary, cookie-free manager session
  immediately; exact-family revocation leaves the manager's sessions on other devices
  intact. Cancelled and late setup requests cannot install a manager identity on the
  tablet.
- Setup also enrols the tablet (security-02): before the manager session ends, the
  tablet calls `POST /api/team/tablets` for the chosen farm (the owner or a `team.manage`
  holder, signed in with a password; a tablet PIN session is refused). The answer sets a
  device cookie: a random 256-bit token, httpOnly, `SameSite=Strict`, `Path=/`, no
  Domain, `__Host-herdly_tablet` in production; the server stores only its SHA-256 in
  `tablet_devices`. The token buys the tablet budgets of its own, for its name list and
  for PIN sign-in on it (tab-fu-01), and nothing else: no session, no permission, no PIN
  bypass. An account that may not enrol (no `team.manage`), or a failed request, still
  pins the farm, and the tablet says it has no sign-in allowance of its own and asks for
  the owner or a team manager to set it up again. Re-running setup on a tablet that holds
  a live device of the same farm replaces that device.
- **After upgrading to this release**, set each shared tablet up once more so it is
  enrolled: on the tablet, tap "Manager: set this tablet up for another farm" below the
  names, sign in as the owner or a team manager, and choose the same farm again. Until
  then the tablet keeps working on the anonymous path described below.
- Moving a tablet to another farm is a manager's act (UI-046). The names screen has no
  one-tap "Change farm" any more: a small link at the bottom, "Manager: set this tablet
  up for another farm", opens the same manager sign-in. Only the owner or a team manager
  of the tablet's farm can finish: the tablet asks `GET /api/team/tablets` for its own
  device (`this_device`), revokes it (`DELETE /api/team/tablets/{id}`), and only then
  forgets its farm and its saved names; the same manager then chooses the new farm.
  Cancel returns to the names unchanged. Anyone else is refused ("Only the owner or a
  team manager of this tablet's farm can move it. The tablet stays on its farm."), a
  failed request keeps the farm too, and the temporary session ends either way. If the
  tablet's farm no longer exists, nobody can release it this way: clear the site's data
  in the tablet browser's settings.
- The Team page lists the farm's enrolled tablets ("Worker tablets": who set each up and
  when, when it last loaded its names, which one is this device) with Revoke.
  `DELETE /api/team/tablets` revokes all of them (an API call for a lost tablet nobody
  can tell apart). A revoked tablet loses only its own allowances and is back on the
  anonymous budgets: workers still sign in on it with their PINs, so for a lost or stolen
  tablet also reset the PINs used on it (or deactivate those workers). A tablet not used
  for a year (`GOATFARM_TABLET_DEVICE_TTL_SECONDS`) stops being enrolled; every use
  renews it.
- PINs are per-membership Argon2 credentials, provisioned/reset by the farm owner only
  (`POST /api/team/workers` with `pin`, `POST /api/team/workers/{id}/reset-pin`).
  A reset is refused (400) for an inactive membership ("Reactivate this membership
  before setting a tablet PIN.") and for the farm owner's own membership ("Farm owners
  cannot sign in with a tablet PIN."), again under the row locks (security-01). A
  rotation always ends that membership's tablet sessions on this farm. It signs the
  whole account out (every session and device, and its access tokens) only when this
  farm provisioned the account and it owns and works on no other farm, the rule that
  allows a password reset. Otherwise the account is its holder's: their password
  sessions and other farms are left alone, so a former employer cannot keep a worker
  who now runs their own farm signed out. Deactivating a worker also ends their tablet
  sessions on this farm for good (security-13): reactivating them later, PIN unchanged,
  does not sign a lost or stolen tablet back in, and the worker enters the PIN again.
  Their password sessions and other farms are left alone. For a lost tablet, either step
  ends its sessions; if a PIN may also be known (written down, or watched being typed),
  rotate it, because a reactivated membership accepts its old PIN. Exactly one credential
  per worker: a password
  (force-rotated via the must-change fence) or a tablet PIN — never both; a PIN-only
  worker's web password is an unguessable random hash, so the web login door stays shut.
  Production requires the full 12-digit PIN length; shorter legacy PINs are rejected at
  sign-in until an owner rotates them. The Team page's Add-worker and PIN dialogs read the
  server's length from `GET /api/auth/permissions` (`capabilities`, ui-bug-09): they state
  it under the field, refuse a PIN outside it before sending, and generate exactly the
  minimum (12 digits in production). A PIN the server still refuses as too short answers
  400 with its English detail unchanged plus `reason: PIN_LENGTH` and
  `params: {min, max}`, which the page shows in the owner's language.
- A PIN never bypasses the second factor (TOTP-active accounts get 403) and never admits
  an owner (owners hold no membership). Failed PIN sign-ins count against three budgets:
  10 per 5 minutes per (address, farm, worker); 100 per 5 minutes per (address, farm), so
  trying many workers from one address does not multiply the first; and 30 per 5 minutes
  per worker whatever the address, which refuses even the right PIN until the window
  passes. Each is a hard limit: once one is spent the answer is `429` with `Retry-After`
  before any PIN is checked, and the wrong PIN that spends a worker's 30th is itself
  answered `429`. `GOATFARM_WORKER_PIN_RATE_LIMIT_MAX_ATTEMPTS` (10) and
  `GOATFARM_WORKER_PIN_RATE_LIMIT_WINDOW_SECONDS` (300) set the first budget and the
  window; the other two are 10× and 3× it. A right PIN clears the worker's count at that
  address and their per-worker count, never the (address, farm) count. Anyone who has
  read the roster can spend a worker's 30 from anywhere. An enrolled tablet presenting
  its device cookie for its own farm is charged budgets of its own, of the same sizes
  (tab-fu-01), so failures from anywhere else never lock its workers out. Its own
  failures spend none of the anonymous budgets, and a right PIN on it clears only its
  own counts for that worker. In practice the tablet stops a worker after 10 wrong PINs
  in 5 minutes and everyone on it after 100 (its per-worker 30 mirrors the anonymous
  ceiling but cannot fill first, because a tablet serves one farm). A missing, malformed,
  doubled, unknown, revoked or expired cookie, or another farm's, takes the anonymous
  budgets.
- `GET /api/auth/worker-roster?farm_id=…` is deliberately unauthenticated so the
  tablet's first screen works without a session. Tradeoff: the display names of
  PIN-enabled workers are enumerable per farm id — names only, never emails or roles (a
  worker provisioned without a name is listed as "Worker \<membership_id\>"),
  hard-throttled: 30 calls per 5 minutes per IP, and 30 per 5 minutes per farm id
  whatever the address, so rotating addresses cannot crawl one farm's names. Anyone can
  spend that per-farm budget, so on its own it would also blank the farm's own tablet
  (be-auth-api-5). An enrolled tablet presenting its device cookie for its own farm skips
  both anonymous budgets and is charged its own instead
  (`GOATFARM_WORKER_ROSTER_DEVICE_MAX_ATTEMPTS`, 120 per window); the roster records its
  use at most hourly (the Team page's "last used") and renews the cookie then. A missing,
  malformed, revoked or expired cookie, or another farm's, takes the anonymous path. The
  remaining tradeoff: on a tablet that is not enrolled, someone spending the farm's
  anonymous budgets can still starve the name list and lock its workers out of PIN
  sign-in; on an enrolled tablet they cannot. Either way the tablet falls back to its
  saved names. The roster is off by default:
  `GOATFARM_WORKER_ROSTER_ENABLED=false` makes the endpoint answer 404 before any roster
  row is read, with `code: FEATURE_DISABLED` for every farm id (ui-bug-09). A provisioned
  shared tablet deployment must explicitly opt in with `true`. The tablet sign-in flow
  depends on the roster (its tap-to-sign-in screen has no manual id entry), so with it off
  "Set up this tablet" stops before pinning a farm and a pinned tablet says "Tablet sign-in
  is off on this server. Ask the manager." instead of a connection error. A roster with
  nobody on it yet says "No workers have a tablet PIN yet — a manager can set PINs on the
  Team page."
- The tablet keeps the last good name list (UI-047): each page that loads is saved on
  the tablet (`herdly.tabletRoster.v1`, the pinned farm's names only, which the screen
  already shows). Each failure has its own words. A 429 says "Too many tries — wait 5
  minutes" (the minutes come from `Retry-After`) above the saved names; with no signal,
  or a server error, the saved names show under "No signal — showing saved names". That
  includes a tablet whose browser already knows it is offline, for example after End
  shift in a shed with no signal: the list's read then waits for the signal instead of
  failing, so the saved names show at once and the read goes out by itself when the
  signal returns. Saved names stay on screen under their notice while the list is read
  again, and give way only to the live names or to that read's own failure. Tapping
  a saved name opens the PIN pad as usual (PIN sign-in is not limited by the roster's
  budgets). With nothing saved yet the screen says "No signal — names will load when the
  tablet is back online" (or the wait, on a 429) with Retry. Tablet sign-in switched off
  and an empty roster keep their own messages and never show saved names; an empty
  answer also replaces the saved list, so a name the server stopped listing is not shown
  again. Moving the tablet to another farm clears the saved names.
- Shared-device discipline: "End shift" removes credentials, views and the active cached
  shift while preserving unresolved actor/farm-scoped actions. They are visible and
  replayable only after the original worker signs in to the same farm. A fresh live
  session and farm epoch are checked before every replay. Multiple tabs share
  transactional writes and a replay lease.
- End shift holds even with no signal (security-07). The worker is signed out on the
  tablet at once. If the server did not hear the sign-out, the tablet remembers it
  (`herdly.pendingRevocation.v1`), the PIN pad says "Sign-out will finish when the
  tablet is back online", and the tablet never uses that worker's refresh cookie to sign
  anyone back in. It finishes the sign-out on its own (a cookie-only
  `POST /api/auth/logout`) at the next launch with signal, when the connection returns,
  when the tablet is picked up again, and before the next PIN, password or tablet-setup
  sign-in is sent. Only the server's answer clears it; a 5xx keeps the tablet signed out
  until it gets one or someone signs in. A PIN session also idles out after one shift:
  12 hours after the last refresh (`GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS`), so a
  tablet that never comes back online cannot keep it longer, and a worker idle that long
  enters the PIN again. If End shift is tapped while the tablet is still renewing the
  sign-in on a weak signal (security-12), the sign-out goes to the server as soon as that
  renewal ends: about 20 seconds at most, 30 if the renewal had to be sent again. The
  back-online message appears only if the server cannot be reached then. The next
  worker's PIN sign-in waits for that sign-out and, on a dead connection, for one more try
  of it: up to about half a minute after the PIN is entered. Another open tab of the same
  browser can show the back-online message until the sign-out reaches the server.
- End shift never depends on reading the tablet's saved duties (security-10). It reads
  them only to say how many are still unsent. If the tablet cannot read them (site data
  blocked, a damaged store, an older build's queue that cannot be imported), or the read
  has not answered within five seconds, it asks "End shift?" with "This tablet could not
  check its saved duties. Ending the shift will not delete any duties saved on this
  tablet.", and confirming signs the worker out the same durable way. Cancelling keeps
  the worker signed in. After a failed read (not a slow one) the red line above the
  board says the tablet could not read its saved duties and cannot send them right now,
  never "Too many saved duties".
- A farm that does not load right after a PIN sign-in or a reload (no signal, the server
  restarting) no longer signs the worker out (security-11). The board says "The farm did
  not load" with Retry: the worker stays signed in, and the offline duty list and the
  unsent duties stay on the tablet. Retry opens the tablet's farm once the list loads. End
  shift still signs the worker out; with no farm open the tablet cannot count the saved
  duties, so it asks "End shift?" with the "could not check" words. A reload of the PIN
  door under a live session shows the same message with Retry and End shift. A manager
  setting the tablet up sees "Couldn't load your farms" with Retry at the farm choice
  (Cancel still ends the setup sign-in). If the farms cannot load when the manager link
  moves the tablet, it says the tablet could not be taken off its farm (check the signal),
  never that the manager is not allowed, and the tablet stays on its farm.
- A duty that closes only through its record form (a vaccination, deworming, pregnancy
  scan or kidding; `requires_form` on every duty the API returns, duties-05) has no
  "Done" and no "Skip" on the tablet: `POST /api/tasks/{id}/complete` refuses a bare
  completion of exactly these duties (409, the same `task_requires_form` rule), and
  their skips need the duty board's typed reason. The card's one action is a large
  button that names the job ("Record vaccination", "Record deworming", "Record scan
  result", "Record kidding"; "Record details" for any other form duty) and opens the
  form with `returnTo=/worker`. A worker without the form's permission (`health.manage`,
  `breeding.manage` or `kidding.manage`) reads "Linked form unavailable with your
  permissions." instead, and a generated kidding or scan duty that lost its link reads
  "No form is linked to this duty." The board also refuses to save a Done or a Skip for
  such a duty before anything reaches the outbox, so the tablet never says "Saved" for
  a dose nobody recorded. The duty board on the web shows the same sentence for a form
  duty with no usable link, never Complete.
- The scan and kidding forms a duty opens go back to where the duty was (duties-06).
  The breeding and kidding pages read the link's `returnTo`, as the health form does
  (only an app page the worker may open; anything else is ignored), and return to it
  once the record the duty named is saved or its form is closed: the tablet's board,
  the duty board's tab, or the dashboard for its kiddings card's "Record". A form opened
  by hand on those pages (a row, or the kidding page's "Record kidding" picker) never
  leaves the page. While `returnTo` is present a back link names it at the top of the
  page ("Back to duties" for the tablet's board). Since closing the kidding form leaves
  the page, the form a duty opened offers "Record loss" for that pregnancy itself (a doe
  that aborted unseen, to anyone who may record a loss); saving the loss returns too,
  and cancelling it comes back to the kidding form. On a tablet a manager pinned to a
  farm, the manager app's Logout goes to the PIN pad, never the email sign-in page that
  PIN-only workers cannot use; it signs out the same durable way and the tablet stays
  pinned.
- A duty the verifier sent back (duties-07) comes back to the tablet pending, with a
  "Sent back" badge and the verifier's reason in a box above its Done ("Sent back:
  Trough still dirty – scrub and refill"), in the verifier's own words. The saved shift
  keeps the reason, so `/worker/offline` shows it too. Before this the duty looked like
  a fresh one and was done again without the fix.
- The board and the tablet's saved duties stay in step (duties-09). Each card shows what
  the tablet holds for it: "Saved on tablet" for a Done or Skip waiting to send, and
  "Needs checking" for one the server refused, an offline draft waiting for the
  worker's confirmation, or a save left too long; both keep the card but lock its Done
  and Skip until that saved action is sent, or dealt with in the saved-duties panel
  (confirmed, discarded, retried or dismissed). The weighing round refused for missing
  weights keeps its Done, as above. A duty sent after the board was
  read shows "Sent", with no actions, until the board reloads. The board no longer
  reloads itself the moment the signal returns: that read used to land before the saved
  duties were sent, so duties done offline came back as still to do, and a second tap
  saved a second action that the server refused ("Task is not pending") into a new
  review receipt. Instead the shell reloads the board after its outbox run that sent or
  had refused a saved duty, and after the run the returning signal starts (never on an
  idle 30-second check). A Done or Skip the server refuses for good also reloads the
  board after the card is restored. Inside its replay lease the outbox reads each saved
  duty again just before sending it, so one the board has meanwhile kept for review, or
  the worker dismissed, is never resent automatically.
- The saved-duties panel above the board lists every saved Done or Skip that still waits
  to send or needs review first, oldest first, each with its buttons (Confirm or Discard
  for an offline draft, Retry or Dismiss for a refusal), and then the newest 20 accepted
  receipts, newest first, with "Show all accepted" for the rest (duties-10). It opens by
  itself when a saved duty comes to need review; the worker may close it, and it opens
  again only when another one does (a retried one refused again included). Before this
  the panel listed only the last 20 records of any kind. Accepted receipts stay until the
  worker clears them, so after a day of online work an older draft or refusal dropped out
  of the list while the header still counted it: the draft was never sent, and its duty
  stayed locked on the board.
- Each saved Done or Skip in that panel says what it is (duties-11): "Completed" with a
  tick or "Skipped" with a cross, then the duty's title as the tablet showed it when the
  action was saved, the animal when the title does not name it, the due date and when it
  was recorded. A Done or Skip recorded on `/worker/offline` carries "Recorded without
  sign-in", kept after the worker confirms it and after it is sent, and while it waits a
  line asks the worker to confirm it only if they recorded it themselves. The Dismiss
  question shows the duty the same way. Done or Skip is read from the saved request
  itself, so a receipt can never call a saved Skip "Completed". The label (title, due
  date, tag) and where the action was saved stay on the tablet: the request the server
  receives is unchanged, and each saved action stores only its worker and farm, not the
  saved shift. Before this every row said only "Duty 4821", a number the board never
  shows, so a worker confirmed offline drafts blind, and a Skip someone else recorded on
  the open tablet could be confirmed as their own. Actions saved before this update have
  no label and say "Duty" with the duty's number.
- A Done or Skip is dated when the worker tapped it, not when the tablet sent it
  (duties-02). The tablet saves the moment of the tap, or of the offline draft, with the
  action (`performed_at`), and the server dates the work by it: the completion or skip
  time, the animals' moves (weaning, a pregnancy pen move, a quarantine release), the
  doe's rest and re-breed reminder, and a repeating duty's next date all run from that
  moment's farm day. Kids weaned at 6 pm with no signal and sent the next morning move on
  the evening's date, and a daily duty done yesterday and sent today is due again today,
  not tomorrow. The server takes the tablet's time only within the last 7 days and at most
  5 minutes ahead of its own clock, never before a scheduled duty's due date, and never
  before the duty was created or sent back by the verifier; any other time (a tablet clock
  far off, a draft confirmed more than a week later) is replaced by the time the action
  reaches the server, as before. Keep the tablet's date and time on automatic. A move
  someone recorded on the web while the action waited stays first in the animal's history:
  the tablet's move is dated no earlier than it. Nor is a move dated inside a movement
  restriction (disease hold) that was cleared after the work: the server refused the move
  while the hold stood, and once it is cleared the move is dated the day of the clearance.
  Nor is a release or a weaning dated before something recorded on the web while it waited
  that it depends on, when that record is dated after the tap's day. A quarantine release
  is dated no earlier than: a kidding, a pregnancy confirmation or a pregnancy loss of a
  doe it releases; the day a goat of the batch, or a kid born in its quarantine, left
  quarantine (moved out, or died, was culled or sold there); the death, cull or sale of a
  released kid's dam; or any health record entered for the whole batch (a dose, treatment,
  foot bath, exam or dung test). A weaning is dated no earlier than the day a kid of the
  litter left Recovery or died, was culled or sold there, and, when the weaning also sends
  the dam to rest, the day her last other kid still suckling on the tap's day did the
  same. The whole release or weaning then moves on that one day, never later than the day
  it reaches the server; a pregnant doe's pen is chosen by her gestation day on that day,
  and the completion time keeps the tap. A weight, a treatment of one animal, or any
  record dated on or before the tap's day does not change the date. A quarantine release
  dated earlier still joins the herd's vaccination rounds as of the day it reaches the
  server, so a round held in between catches the batch up. Health, scan and kidding
  records keep the date typed on their forms. A second tap on a duty whose Done or Skip is
  already saved sends that saved action with its own time, never a second one.
- An online, authorized board may save a minimal, credential-free snapshot for an
  ongoing 12-hour shift. `/worker/offline` can reopen it in the same browser tab after a
  connectivity-loss reload; it grants no API authority. Cached manual-duty actions are
  saved as untrusted drafts and are never replayed automatically. The original worker
  must sign in to the same farm, inspect each draft (its duty, Done or Skip, due date and
  recorded time, duties-11), and explicitly confirm it before delivery. Linked forms need
  connectivity. End shift or loss of the per-tab marker closes the cached view without
  deleting already-saved work.
- Each deployment reinstalls the tablet's offline engine, its service worker (duties-12).
  The worker pages register it as `/sw.js?build=<build id>`, the id each page also
  carries in its `herdly-build` meta tag. The first time a worker page loads with
  signal after a deployment (opening the app from the home screen, or reloading it), the
  tablet installs the new worker, which saves the new release's copy of every worker
  page: the board (`/worker`), the PIN pad (`/worker/login`) and the saved-shift page
  (`/worker/offline`). Before duties-12 only the page being opened was refreshed, so the
  PIN pad and the saved-shift page usually kept the version from the day the tablet was
  set up, and after two releases that changed the Telugu text they could open offline on
  "Language could not load". As a second safeguard, a worker page that opens from a new release
  brings the other two up to that release at once. Until the tablet gets signal it keeps
  working offline on its previous pages. Every worker page the service worker serves
  also fetches that release's Telugu text, whatever language the tablet shows, so a
  worker can still switch to Telugu without signal. Only the service worker's page cache
  changes: unsent duties and receipts, a pending End shift, the pinned farm and the
  saved name list stay on the tablet.
- Not implemented: worker-native simplified forms, Background Sync/push, QR badges. PIN
  sessions are restricted to their issuing membership and farm.

For session and permission rules, see [Authentication](authentication.md). For the photo
capture and veterinary review flow, see [Screening](screening.md).
