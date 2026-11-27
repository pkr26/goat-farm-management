# Field workflows

[Documentation index](README.md) · [Project overview](../README.md)

## Notifications

`GOATFARM_NOTIFICATIONS_ENABLED=true` turns on the minute-tick dispatcher in the API
process: a per-farm morning digest (each opted-in recipient gets their task-scope duties
for the day) plus same-day alerts — vet-confirmed screening findings (hooked into the
review endpoint), the kidding-watch head count, duties overdue by at least three days and feed items
under reorder level. Provider adapters: `console` (default, logs) and `msg91` (SMS;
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

## Kids' vaccinations and parasite checks

Farm-born kids get their own duties; they no longer wait for the next whole-herd round
(the rules are in [Domain model](domain.md#young-stock-course)):

- **Every month** the board may show "Kids' first vaccinations at 3 months" (FMD, PPR,
  Goat Pox), "… at 4 months" (ET), and one "Booster round" per vaccine for animals that
  have had only one dose, including bought animals after quarantine. Each lists exactly
  the animals due, and its duty says so ("listed kids only", "listed animals only"):
  the kids' round and the booster rounds of a month share the kids' pens, so a kid
  dosed by the kids' round this week has had one dose but is not due its booster for
  about 3.5 weeks. Dose only the animals on the round's list, never the whole pen. A
  booster round asks for a booster from a week before its date; an
  animal added to it by hand whose date is further off is shown "covered by an earlier
  dose", and a later month's booster round asks for it. When the vet wrote a next-due
  date on an animal's first dose, that date is its booster date: the animal comes in
  the booster round of the vet's month (the next month's if the date is after the 8th),
  not 3.5 weeks after the dose, and its schedule page shows the same date. Open a
  round from its duty, pick one vaccine, review the pen, record; do the next vaccine the
  same way. The vaccines may be given on different days if the vet wants them spaced. A
  kid that cannot be vaccinated (sick, too weak) is excluded with a reason and comes
  back in next month's round while it is still in the catch-up window.
- **Whole-herd rounds** (FMD, PPR, Goat Pox, ET + HS) leave out kids too young for them
  and kids the kids' rounds are giving those vaccines this month or next. Their duties
  say "listed animals only", and the round panel says how many animals were left to the
  kids' and booster rounds: dose only the animals on the round's list, even when they
  share a pen with others. A kid near the end of its catch-up is on both lists, so
  skipping a kids' round never leaves it unvaccinated; give it once and record it in
  either round. A kids' round left open past last month no longer keeps a kid off the
  herd round's pen list. The ET + HS round takes kids from 4 months, and the CCPP and
  deworming rounds take every age, because no kids' round gives HS or CCPP.
- **A dose counts in every round.** If one animal is listed in two open rounds for the
  same vaccine (an old booster round still open when the May ET + HS round comes), give
  it once and record it in either round: the other round drops it from its pen list and
  closes itself if that was its last dose. A camp dose recorded on the animal counts the
  same way. Never give a second dose because a round still shows the animal; check the
  pen list first.
- **After each kidding** the vet's list gets two litter checks: at 4 weeks a coccidiosis
  check (scours, pen dung sample; coccidiostat only as the vet plan says) and on weaning
  day a parasite check (FAMACHA and a pooled egg count; deworm only by the result). Both
  close themselves if no kid of the litter is left.
- Vaccine rounds close only through the health form. On the worker tablet, ask a manager
  to record them; do not tap Complete.
- **Leaving a goat out of a round** (sick, too young): tick it in the round panel, type
  the reason and tap "Exclude selected targets" (Enter in the reason box does the same
  when only one action fits). The record button waits while a ticked goat, a chosen
  arrival or a typed reason is not saved: save it, or clear it (untick, delete the
  reason, set the arrival to none), then review the pen again. A recorded dose cannot
  be edited, so check the list before recording.
- **A pen with more than 250 animals still needing the dose** (300 does in Foundation,
  400 male kids) is recorded in sets. The review lists the first 250 of them, in the
  order they were entered, and says how many still need it ("Reviewing 250 of the 310
  animals on this round's list in Foundation that still need PPR"). Record the set
  once the listed animals are dosed; the dialog stays open with the same details, and
  the next review lists the animals still left. The cost box is emptied after each
  set, because each record books its own expense: enter only that set's cost. After
  the pen's last set the dialog closes as usual. An event not linked to a round still
  covers at most 250 animals of a pen at once.

## Worker tablet app

`/worker` provides the field-worker workflow: a Telugu-first PWA (installable on the
farm tablet's home screen) with tap-your-name + PIN sign-in, the day's duties as large
cards, and a transactional IndexedDB outbox. Each manual completion or skip is committed
on the device before its first request and retains one `Idempotency-Key` across retries.
The UI acknowledges saving only after storage commits. Storage/capacity failures refuse
the new action while preserving existing work. Successful replies become receipts;
conflicts and other definitive rejections remain visible for review. Operations older
than 72 hours require review and are never silently expired. PIN model:

- One-time setup runs on the tablet: `/worker/login` offers "Set up this tablet", where
  a manager/owner signs in (password + TOTP or recovery code) and picks the farm to pin
  (`herdly.tabletFarm`). Pinning ends the temporary, cookie-free manager session
  immediately; exact-family revocation leaves the manager's sessions on other devices
  intact. Cancelled and late setup requests cannot install a manager identity on the
  tablet.
- PINs are per-membership Argon2 credentials, provisioned/reset by the farm owner only
  (`POST /api/team/workers` with `pin`, `POST /api/team/workers/{id}/reset-pin`);
  rotation revokes every session. Exactly one credential per worker: a password
  (force-rotated via the must-change fence) or a tablet PIN — never both; a PIN-only
  worker's web password is an unguessable random hash, so the web login door stays shut.
  Production requires the full 12-digit PIN length; shorter legacy PINs are rejected at
  sign-in until an owner rotates them.
- A PIN never bypasses the second factor (TOTP-active accounts get 403) and never admits
  an owner (owners hold no membership). Login-grade throttling: per (IP, farm,
  membership) plus a farm-wide spray scope at 10×.
- `GET /api/auth/worker-roster?farm_id=…` is deliberately unauthenticated so the
  tablet's first screen works without a session. Tradeoff: the display names of
  PIN-enabled workers are enumerable per farm id — names only, never emails or roles (a
  worker provisioned without a name is listed as "Worker \<membership_id\>"),
  hard-throttled per IP (30/5 min). The roster is off by default:
  `GOATFARM_WORKER_ROSTER_ENABLED=false` makes the endpoint answer 404 before any roster
  row is read. A provisioned shared tablet deployment must explicitly opt in with
  `true`. The tablet sign-in flow depends on the roster (its tap-to-sign-in screen has
  no manual id entry).
- Shared-device discipline: "End shift" removes credentials, views and the active cached
  shift while preserving unresolved actor/farm-scoped actions. They are visible and
  replayable only after the original worker signs in to the same farm. A fresh live
  session and farm epoch are checked before every replay. Multiple tabs share
  transactional writes and a replay lease.
- An online, authorized board may save a minimal, credential-free snapshot for an
  ongoing 12-hour shift. `/worker/offline` can reopen it in the same browser tab after a
  connectivity-loss reload; it grants no API authority. Cached manual-duty actions are
  saved as untrusted drafts and are never replayed automatically. The original worker
  must sign in to the same farm, inspect each draft, and explicitly confirm it before
  delivery. Linked forms need connectivity. End shift or loss of the per-tab marker
  closes the cached view without deleting already-saved work.
- Not implemented: worker-native simplified forms, Background Sync/push, QR badges. PIN
  sessions are restricted to their issuing membership and farm.

For session and permission rules, see [Authentication](authentication.md). For the photo
capture and veterinary review flow, see [Screening](screening.md).
