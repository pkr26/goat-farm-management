# Authentication and tenancy

[Documentation index](README.md) · [Project overview](../README.md)

## Access and refresh sessions

Login/register issue an RS256 **access JWT** (30 min, `Authorization: Bearer`, held in
memory only by the SPA) plus a rotating **refresh JWT** (14 d, httpOnly `SameSite=Lax`
cookie scoped to `/`; production uses the host-bound `__Host-goatfarm_refresh` name).
A worker's tablet PIN sign-in gets a refresh session of one shift instead: 12 h
(`GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS`, at least 900 s, never above the refresh TTL)
for the session row, the signed token and the cookie's Max-Age alike, renewed for another
12 h by each refresh, so an abandoned PIN session dies 12 h after its last use
(security-07). Data revision `c6e8a0b2d4f7` capped the live PIN sessions issued before
that at 12 h from the upgrade (the server checks the row's expiry, so older cookies that
still say 14 days stop working); its downgrade changes nothing.
Every refresh token is backed by a server-side **session row**: refresh consumes the
presented token and rotates it, presenting an already-consumed or revoked token is
treated as theft and revokes the whole token family (with a thirty-second idempotent
grace, security-12: a consumed token presented again within 30 s of its rotation, while
its successor is still unused, gets that same successor back, for simultaneous tabs and
for a browser whose refresh answer was lost on a slow link;
`GOATFARM_REFRESH_REUSE_GRACE_SECONDS`, at most 30), and logout / password change /
owner-initiated worker password reset revoke the user's sessions server-side. Farm-membership deactivation is
tenant-local: it immediately removes that farm's access without logging the same account
out of unrelated farms. It also ends that farm's tablet sessions for good: it revokes the
membership's PIN refresh families, so reactivating the worker (say the day after a shed
tablet was stolen, PIN unchanged) does not sign that tablet back in; the worker enters the
PIN again on the tablet they use. The account's password sessions, its tablet sessions on
other farms and its access version are untouched (security-13; the
`team.worker.status_change` audit event records `revoked_pin_sessions`). Data revision
`d0e2f4a6b8c1` revoked the PIN sessions of memberships deactivated before that; its
downgrade changes nothing. A tablet-PIN rotation (`POST /api/team/workers/{id}/reset-pin`,
owner-only, refused for an inactive membership and for the farm owner) is tenant-local
the same way unless the farm controls the account: it always revokes that membership's
PIN refresh families (their bearer tokens fail at once, because every request rechecks
its family), and it revokes every session and bumps the access version only when this
farm provisioned the account and it has no other farm, the password-reset rule
(security-01; the audit event records `revocation_scope` `account` or
`membership_pin` and `revoked_sessions`). Access JWTs carry a server-checked revocation
version, so those security events invalidate already-issued bearer tokens as well as
refresh sessions. API
responses are marked `Cache-Control: no-store`. Refresh families and retained rotations
are hard-capped per user/family; old consumed rows can be compacted without weakening
replay detection because every newly issued token carries its signed family identifier.
Expired server-side rows are purged only in ordered, lock-skipping finite batches at
startup and periodically (`GOATFARM_REFRESH_SESSION_CLEANUP_*`). Legacy tenant repairs,
inactive-animal duty retirement, and tombstoned-user membership deactivation likewise
run only in finite post-readiness batches (`GOATFARM_LEGACY_REPAIR_*`,
`GOATFARM_INACTIVE_ANIMAL_TASK_CLEANUP_*`, and `GOATFARM_DELETED_MEMBERSHIP_CLEANUP_*`).
Inactive-animal duties and deleted users are excluded from actionable/authorized views
immediately, before their retained rows converge in the background. Tokens require
issuer, audience, subject, kind, id, issued-at and expiry claims; configure stable
`GOATFARM_JWT_ISSUER` and `GOATFARM_JWT_AUDIENCE` values for every environment. `POST
/api/auth/change-password` gives users self-service password change (requires the
current password and, when two-factor is on, the authenticator code or a recovery code;
revokes all other sessions).

Sign-out in the SPA is durable (security-07). The refresh cookie is httpOnly, so only the
server's answer to `POST /api/auth/logout` revokes and deletes it. Before sending it, the
SPA stores a pending-revocation marker (`herdly.pendingRevocation.v1`: the account id and
a time, never a token) and clears it only on a definitive answer (2xx, or a 4xx such as
401/403 that a retry would repeat). A network error, a timeout, a 5xx, 408, 429 or a
captive portal's page keeps it. While it exists the SPA never calls `/api/auth/refresh`;
it sends a bearer-less, cookie-only logout under the auth-cookie lock instead, at launch,
on `online`, when the page becomes visible, and before any sign-in form posts
credentials. A cookie-only logout revokes the cookie's whole family, PIN families
included. A normal sign-in clears the marker (its Set-Cookie replaced the old cookie):
the API client clears it while it still holds the auth-cookie lock, as soon as that
sign-in's token answer arrives, so a revocation queued behind the sign-in (in any tab) or
fired by `online` before the form finishes never presents the new session's cookie. The
cookie-free tablet setup (its password step and its TOTP exchange) and a login answered
with a TOTP challenge set no cookie and leave the marker in place. The worker tablet's
End shift reaches this sign-out even when the tablet cannot read its saved duties, or
that read has not answered within five seconds (security-10): it asks once, and
confirming signs the worker out; see [Field workflows](field-workflows.md#worker-tablet-app).

A refresh in the SPA survives a slow link (security-12). Its caller still hears
"unavailable" (a transient error; the session is kept) 10 seconds after the request goes
out, but the request itself keeps running under the auth-cookie lock until it is answered
or 20 seconds pass, so a rotated cookie that arrives late is stored before a retry in this
tab or a request from another tab can present the consumed one (a reload abandons the
request and frees the lock; then only the server's grace keeps the session). Its token is
installed only into the same signed-in session and account that asked, never once a
sign-out is pending, and a late refusal is left to the next refresh to hear. A request
that was never answered (that 20-second cap, or a network error; a 5xx is an answer) is
sent again at once, once, still under the lock, with 10 seconds of its own: inside the
server's grace it receives the same successor instead of setting off the stolen-session
alarm (`auth.refresh.family_revoked`). A refresh asked for in the same tab meanwhile (a
query retry, or the launch's second try 750 ms later) waits for that answer instead of
sending its own; other tabs wait on the lock, which a refresh holds for about 30 seconds
at most, inside their 62-second wait. Before this, a refresh answered after 10 seconds
lost its rotated cookie, and the next refresh signed every tab out, deleted the worker's
offline duty list and raised a false theft alarm.

A sign-out made meanwhile (End shift, or Sign out in any tab of the same browser) signs
the device out at once. Its logout waits for the lock too and goes out as soon as the
refresh lets it go, presenting whatever cookie the jar holds then: the rotated one if it
arrived, otherwise the consumed one (the server's logout ends the whole session from
either), or the cookie of a sign-in that another tab started before the sign-out and
finished after it, whose session that sign-out ends too. A refresh never sends again once
a sign-out is pending, so on a dead link the server hears the sign-out at most about 20
seconds after the refresh began (30 if the refresh was already being sent again, or for a
sign-out in another tab while site storage is blocked). Every auth request's own time
limit (15 seconds for a logout, 60 for a sign-in) starts only once it holds the lock; the
wait for the lock has its own 62-second limit. The next worker's PIN sign-in first gives
the pending sign-out one more cookie-only try (security-07), so on a dead link it waits
for the refresh, the sign-out and that try: up to about 35 seconds after the PIN is
entered in the same window, and up to about 55 seconds when the refresh was running in
another tab of the same browser. With still more sign-ins or sign-outs queued from other
tabs its 62-second wait can run out; the PIN pad then shows an error and the PIN can be
entered again. Another tab of the same browser can show the back-online note until the
sign-out reaches the server.

After a sign-in or a reload the SPA reads the account's farms (`GET /api/auth/farms`, two
tries 750 ms apart). A read that fails for a reason a retry can fix (no connection, a
timeout, a 5xx during a restart or a rolling deploy, 408, or a 429 from the edge's shared
`/api/auth` limit, a captive portal's page where the list was due) keeps the session
(security-11): the person stays signed in with no farm selected, and the farm picker, the
tablet's board and its PIN door say the farms could not load, with Retry and Sign out (End
shift on the tablet). Nothing is revoked, so a recovery code the server spent on that TOTP
sign-in is not wasted, and nothing shared is touched: the selected farm
(`goatfarm.farmId`, whose removal every other tab reads as a sign-out), the retry keys of
ambiguous money and stock saves, the worker's offline shift and the outbox backoff all
stay, and Retry returns to the farm that was selected. Any other answer is the server's
refusal: an interactive sign-in revokes the session it just minted and reports the
failure, as before; a reload, which revoked nothing, forgets the session in that tab
only; and a session the server rejects (a 401 whose refresh is refused) is still ended in
every tab.

Shared farm tablets carry a device credential of their own (security-02), separate from
any session. "Set up this tablet" enrols the tablet with `POST /api/team/tablets` (the
farm owner or a `team.manage` holder; a tablet PIN session gets 403), which sets a random
256-bit token in an httpOnly `SameSite=Strict` cookie (`GOATFARM_TABLET_COOKIE_NAME`,
`__Host-herdly_tablet` in production; it must differ from the refresh cookie's name).
Only its SHA-256 is stored, in `tablet_devices` (revision `e7b9d1f3a5c8`). The token
authorizes nothing but budgets of the tablet's own: on the unauthenticated worker roster,
and for PIN sign-in on that tablet (`POST /api/auth/worker-login`, tab-fu-01), which is
charged device-keyed budgets of the anonymous ones' sizes, so wrong PINs sent from
elsewhere never lock its workers out; its budget refusals are counted under the
`worker-pin-device-account` scope (the throttle summary log and
`goatfarm_auth_rate_limit_rejections_total`). It unlocks nothing without the PIN, and a
request carrying it without a bearer is anonymous everywhere else. `GET /api/team/tablets`
lists the farm's live tablets (`this_device` marks the caller's own) and
`DELETE /api/team/tablets/{id}` or `DELETE /api/team/tablets` revokes one or all, with the
same permission and password-session rule; moving a tablet to another farm goes through
that revocation (UI-046, OWASP ASVS 5.0 8.2.1 / 8.3.1). The security events are
`team.tablet.enrolled`, `team.tablet.revoked` and `team.tablet.revoked_all`. See
[Field workflows](field-workflows.md#worker-tablet-app).

## Farm context

Farm context travels in the **`X-Farm-Id` header**, validated per request (owner or
active membership). Every farm-scoped domain endpoint requires it; the only exceptions
are `GET /api/simulation/defaults` and `GET /api/simulation/defaults/breeds`, which
serve global breed/production assumptions and need authentication alone (no farm
context, no permission). The defaults start in the current month (ui-bug-11): in the
timezone of the farm `X-Farm-Id` names when the caller owns it or is an active member,
otherwise in `Asia/Kolkata`. A header it cannot use (missing, malformed, another tenant's
or an unknown farm) is ignored, never refused, so the answer says nothing about other
farms. The other exception is the owner console (`GET /api/owner/overview`, `GET
/api/owner/benchmarks`), which spans every farm the CALLER owns — ownership is its
permission and its tenant scoping (a worker with full grants gets 403, and one owner's
response never includes another owner's farm).

## Permissions

owners hold every permission; workers get a role's permission bundle (presets: Farm
Manager, Animal Mover, Veterinarian, Procurement Officer, Feeder, Cleaner, Cleaner
Manager, Accountant, Auditor — all editable, plus custom roles). `GET
/api/auth/permissions` returns the caller's effective set for the active farm; the nav
and buttons mirror it. The same answer carries `capabilities`, which is the same for
every farm and caller: what this server has switched off (`screening`, `sms`,
`worker_roster`) and its tablet PIN length (`worker_pin_min_length`,
`worker_pin_max_length`). The app hides a feature the server has off instead of
offering it and failing (ui-bug-09); see [Configuration](configuration.md#features-the-app-reads-from-the-server).

Generated duties route to a preset role by category (`TASK_CATEGORY_ROLE_MAP` in
`backend/app/permissions.py`). Two maps beside it are the function-level authorization
rules for those duties: `TASK_CATEGORY_ACTION_PERMISSIONS` says what the assignee must
be able to do (for example, the form a duty is closed through) and
`TASK_CATEGORY_CONTEXT_PERMISSIONS` says what the assignee must be able to open to
understand it. Every task category appears in both maps, and a test holds each routed
preset to their union plus `tasks.view` / `tasks.complete`. So the Animal Mover, who
gets the monthly weighing round, records weights (`animals.weight`). The Veterinarian,
who runs the 45-day quarantine protocol, can open purchase batches (`purchases.view`,
read-only). That also shows her the purchase price, supplier and purchase date on
animal records. Farms seeded before these grants received them through Alembic revision
`7c3a5e9b1d24`, which applied to every live Mover and Veterinarian role, customised
ones included.

Revision `d7f9b1c3e5a8` (duties-fu-02) gives every live Mover and Veterinarian role that
still carries a description an earlier release seeded the current one, which names these
duties, provided the role holds what the new text adds (`animals.weight` for the Mover;
`purchases.view`, and `kidding.manage` over the first Vet text, for the Veterinarian); a
text the owner wrote is kept, and each changed role gets one `team.role.preset_migrated`
security event that removes and grants nothing. `7c3a5e9b1d24` wrote no `security_events`
rows for its grants, and none are added after the fact: it was already committed on main
when that gap was found, so its migration log line with the count is the only record. A
delegated team admin (a worker whose role holds `team.manage`) manages Movers only if
their role holds `animals.weight`, and Vets only if it holds `purchases.view`, on top of
the rest of those roles' permissions; otherwise the Team page hides those controls and
the API returns "You can only manage workers and roles within your own permissions."
A customised Mover that also feeds now records weights too, so the owner removes Record
weights from it or moves weighing to the Manager (UI decision 5). The `d7f9b1c3e5a8`
migration log names each such Mover and each delegated team admin it affects, and changes
neither.

Two feeding decisions are kept away from the feed crew (ISO/IEC 27001:2022 A.5.3,
segregation of duties; OWASP ASVS 5.0 8.2.1). Fixing or resetting a pen's daily ration
(`POST /api/feeding/settings`, `DELETE /api/feeding/settings/{bucket}`) and setting or
clearing an ingredient's feed-stock alert level (`PATCH /api/feeding/inventory/{item_id}`)
need `feeding.rations` ("Set pen daily rations and feed-stock alert levels; with Record
dispensing, correct any feeding entry"), which the Farm Manager preset holds and the
Feeder preset never does. `feeding.manage` ("Record dispensing, mix batches, receive
stock") no longer sets rations. Receiving feed stays a crew job, but a price on a
delivery (`price_per_kg` on `POST /api/feeding/inventory/{item_id}/add`, ₹0 included)
books a FEED expense. So it also needs `finance.manage`, which the owner and the
Accountant hold. Anyone else gets a 403 (`PERMISSION_DENIED`, detail "Only someone who
records money can enter a feed price"), nothing changes, and the Idempotency-Key stays
unclaimed, so the delivery can be resent without the price. Farms seeded before this
split received `feeding.rations` through Alembic revision `424858f3be22`. It applied to
every live Farm Manager role that held `feeding.manage` and `feeding.view`. Custom roles
are not granted it. The migration log lists every other live role that holds
`feeding.manage` (the Feeder excepted), so the owner can review them. Its downgrade takes
the code back only from the rows the upgrade grants it to, so a role the owner granted it
keeps it over a rollback; the previous release ignores the code.

A mistaken feeding entry is cancelled, never edited or deleted
(`POST /api/feeding/records/{record_id}/void`, ui-bug-04). It needs `feeding.manage`.
The person who recorded the entry may cancel it on the farm day it is dated; the owner
and anyone holding `feeding.rations` may cancel or correct any entry on any day. Anyone
else gets a 403 (detail "Only a manager can cancel another worker's feeding entry or one
from an earlier day"). The cancel returns exactly the stock the entry debited and keeps
the entry in history with its reason; a correction records the replacement for the same
date in the same transaction.

A wrong health record is voided, never edited or deleted
(`POST /api/health/events/{event_id}/void`, hfu-09). It needs `health.manage`, and then
the farm owner (any record, any day) or the record's creator on the farm day it was
entered, for a record with no medicine withdrawal through today and no suspected
scheduled disease. Anyone else gets a 403 (detail "Only the farm owner can void this
health record"). The route REQUIRES an `Idempotency-Key`: a replay returns the first
answer and never re-books the expense or issues a second catch-up round. Its preview
(`POST /api/health/events/{event_id}/void-preview`) has the same checks, persists
nothing and takes no key.

Who sees which duty (duties-03; ISO/IEC 27001:2022 A.5.15 and A.5.18, OWASP ASVS 5.0
8.2.2). A worker sees the duties of their own role and those assigned to them personally.
The farm-wide supervisory view is its own permission, "See the whole team's duties"
(`tasks.view_all`, which needs `tasks.view`), held by the Farm Manager preset only. It
is never implied by "Verify completed duties" (`tasks.verify`, which the Cleaner Manager
holds for cleaning reviews) or by "Create & assign duties" (`tasks.create`). Its holder
sees every duty assigned to a role or a worker on the duty board, the dashboard and a
duty's own link, and may complete or skip one, or close a vaccine or deworming duty
through the health form; the record names them as the one who did it, as it names the
owner. Their tablet board (`GET /api/tasks?view=worker`) and morning SMS digest still list
only their own duties, and a duty nobody is assigned to stays the owner's own to-do,
visible to the owner alone. Only the owner creates such a duty: anyone else must give a new
duty to a role or a worker (`GET /api/tasks/assignees`, for `tasks.create` holders, names
the farm's live roles and active workers without emails), and every assignee's role must
hold `tasks.view` and `tasks.complete`. Farms seeded before this release received
`tasks.view_all` through Alembic revision `e4b6d8f0a2c5`. It applied to every live Farm
Manager role that held `tasks.view`; custom roles are not granted it.

The Farm Manager preset holds no Money (`finance.view`, the ledger and P&L) and no Plan
(`simulation.view`: Planner, Simulation, Ops Simulation) (ui-bug-01, UI decisions 2 and
3: least privilege and segregation of duties, NIST SP 800-53 AC-5/AC-6, ISO/IEC
27001:2022 A.5.3, A.5.15 and A.5.18). It still records purchases and sales and sees what
was paid for stock through `purchases.view`; the books and the plans are the owner's,
the Accountant's and the read-only Auditor's. Every Farm Manager text the app writes
comes from one rule (`app.permissions.manager_description`): the daily-operations areas,
"and sees the whole team's duties" only with `tasks.view_all`, then "No money, planning
or team admin." when the role holds no Money, Plan or team admin, "Also sees money and
planning; no team admin." when it holds both views without team admin, and no clause
otherwise. Saving the Farm Manager role with one of the app's own Farm Manager texts (the
role editor pre-fills the stored one) stores the text that is true of the saved
permissions, whoever saves it; the owner's own words are kept.

Existing farms get this through two Alembic revisions. Schema revision `a4c6e8f0b2d5`
adds `role_preset_changes`, one row per role a preset data migration changed, with the
exact permission array and text before and after, and the owner notice the change opened.
Data revision `b5d7f9a1c3e6` takes the two codes off every live Farm Manager role whose
permissions are still the bundle every unedited era reaches (the retired milk codes a
Manager seeded from 1 to 8 Sep 2026 still stores are ignored), in place, and records it.
A customised Farm Manager keeps its permissions; where it carries one of the app's own
Farm Manager texts, that text becomes the one that is true of what it holds, and the
owner's own words are kept. The Accountant text no longer speaks of a "parlour". The
migration log lists every customised Farm Manager for the owner.

The farm owner sees a one-time notice on the Team page for each trimmed Farm Manager
role, and only the farm owner answers it: Keep as is
(`POST /api/team/role-changes/{notice_id}/dismiss`), Give back (an ordinary
`PUT /api/team/roles/{role_id}` that re-adds the missing codes with the true text), or
the owner's own save of the role. Keep as is raises the role's revision, so a role form
opened before it must be refreshed. A delegated team admin never answers the notice: their
save of the role leaves it open, and if they re-add one of the two codes the notice asks
only about the other. An ownership transfer neither answers nor reopens it; the new owner
answers it. After the trim, a delegated team admin whose role holds every code the
trimmed Farm Manager role stores, plus `team.manage`, can edit that role and assign
workers to it (`_guard_role_scope`); on a milk-era Manager the retired milk codes it
still stores keep such admins out. The migration log names each such admin.

A rollback (`b5d7f9a1c3e6` downgraded) inverts only what that revision recorded and
never reads the `security_events` ledger: a Farm Manager whose notice is still unanswered
gets Plan and Money back (its exact previous array, or the two codes appended if the role
was saved since); one the owner kept, gave back or answered by saving keeps what it now
holds; a Farm Manager with no record (seeded by this release, or trimmed by hand before
it) is left as is and logged. A text the revision wrote comes back as it was where it is
still the written one. A redeploy after a rollback honours the owner's Give back: a Farm
Manager whose latest answer was Give back is not trimmed again; any other Manager back at
the old bundle is trimmed again and the owner is asked again. The descriptions are pinned
by `tests/test_role_preset_descriptions.py`.

An animal record (`AnimalOut`: the register, the animal profile and a purchase batch's
detail) is filtered field by field for its reader in `app.api._shared.animal_out`. The
purchase price needs `finance.view` or `purchases.view`; the sale price and buyer need
`finance.view`; the supplier and purchase date need `purchases.view`; the breeding
verdicts need `breeding.view`; why an animal is held (every reader sees that it is), the
death record and the animal's notes need `health.view`. The note typed with a sale, death
or cull (`status_notes`, with the server's advisories such as "Neonatal mortality
recorded") follows the exit it describes (security-06): `health.view` for a death,
`finance.view` for a sale, both for a cull. So the Animal Mover reads none of these notes,
the Accountant reads sale notes but not death or cull notes, and the Veterinarian, the
Procurement Officer and a Farm Manager without Money read death notes but not sale or cull
notes.
`tests/test_animal_field_classification.py` lists every `AnimalOut` field as one every
`animals.view` holder sees or as a masked one, so a field added later fails CI until
someone decides who may read it.

## Legacy password imports

Legacy `pbkdf2_sha256$iterations$salt_hex$digest_hex` password hashes (pre-migration
users) verify transparently and are upgraded to Argon2id on first login. The supported
import range is an iteration count from 1 through 1,000,000; spellings Python's `int()`
accepts (`+50000`, `50_000`, surrounding whitespace) verify for compatibility with
historical imports, and a hash outside the ceiling now logs a server-side warning so the
lockout is diagnosable instead of reading as a wrong password. Every rejected login
additionally pays `GOATFARM_REJECTED_LOGIN_PBKDF2_WORK_BUDGET` PBKDF2 iterations of
timing padding (default 50,000); a deployment importing costlier legacy hashes must
raise it to at least its maximum imported iteration count. Before importing an external
user table or deploying this boundary over existing rows, audit accounts that need an
offline rehash/password reset:

```sql
WITH legacy AS (
    SELECT id, email, split_part(password_hash, '$', 2) AS iteration_text
    FROM users
    WHERE password_hash LIKE 'pbkdf2_sha256$%'
)
SELECT id, email, iteration_text
FROM legacy
WHERE CASE
    WHEN iteration_text ~ '^[0-9]+$'
    THEN iteration_text::numeric NOT BETWEEN 1 AND 1000000
    ELSE TRUE
END;
```

Any returned row cannot log in through the legacy verifier; review it before rollout
rather than raising the per-request work ceiling ad hoc.

## Auth throttling

Login and register are rate-limited (failed attempts for login, keyed per client IP and
email; all register attempts per client IP) and farm ownership is capped per user.
Behind a reverse proxy, set `GOATFARM_TRUSTED_PROXY_HOSTS` so real client IPs key the
limiter, and enforce a shared edge/WAF ceiling on every auth path—including successful
login and refresh traffic—and every bearer-protected endpoint before CPU-hard password
work, JWT verification, or session-row mutation. Rejected refresh attempts are
IP-throttled; successful page-load refreshes do not consume the abuse budget. The SPA
coordinates refresh across tabs with the browser Web Locks API when available.

## Worker provisioning

until verified invitations are implemented, **every pre-existing account is refused** by
worker provisioning. Password resets are allowed only for new accounts explicitly
provisioned by that farm; the provenance is stored on the membership and legacy rows
fail closed.

## Account deletion

Non-owner account deletion atomically tombstones the login identity, scrubs its
profile/password, and revokes sessions. That User tombstone is the immediate
authorization barrier. Memberships and task assignments remain as non-authorizing
audit/FK anchors; active memberships are deactivated later in finite `FOR UPDATE SKIP
LOCKED` batches, never enumerated by the deletion request. Attributed farm, health,
task, and finance history is therefore not rewritten. Tombstones cannot authenticate and
display as `Deleted account`; the old email can register as a new user ID. This is
de-identification/pseudonymization, not a promise that every operational record is
anonymous. Set documented legal-purpose and retention rules before production. Farm
owners must currently transfer/dispose of ownership through an operator process before
their sign-in account can be deleted. Farm-selector and account-export hydration also
fail explicitly above the configurable `GOATFARM_MAX_ACCOUNT_AFFILIATIONS_PER_RESPONSE`
ceiling, so a pathological legacy/imported identity cannot force an unbounded response.

## Two-factor authentication

Any account can enroll from Account → Two-factor authentication (RFC 6238, any
authenticator app; on phones the otpauth:// link opens the app directly). Enrollment is
opt-in but **strongly recommended for farm owners** — owners have all farm permissions.
Design notes: the shared secret is AES-GCM encrypted at rest under an independent stable
TOTP key (a DB dump alone recovers nothing; follow the ordered stable-key → rekey →
JWT-cutover [security runbook](security-operations.md) rather than re-enrolling active
users); codes are single-use per time step; the login challenge token is single-use,
5-minute, version-bound and throttled to 5 attempts/5 minutes per account. Because there
is no external recovery channel (see [Account recovery](#account-recovery)), losing the
authenticator means an owner-provisioned reset is impossible for the owner account
itself — keep the one-use recovery codes generated during enrollment securely; an unused
code can complete the login challenge.

Turning two-factor on (`POST /api/auth/totp/confirm`) and making new recovery codes
(`POST /api/auth/totp/recovery/regenerate`) each mint ten recovery codes, ten Argon2
hashes (security-05). Both hold the account's password-work reservation (the one a
password change and an account deletion take) from before the code check (confirm) or
the password check (regenerate) until the new codes are stored: a double-clicked Confirm,
or a password change, account deletion or new enrollment for the same account during
that time, gets the retryable 429 "Password service is busy". An account may mint three
times an hour; the fourth confirm or regenerate is a 429 "Two-factor was switched on or
given new recovery codes too often. Try again in an hour." (`Retry-After: 3600`) before
any hashing. Every mint that reached the hashing pool counts, a successful one included,
and nothing but the passing hour clears the count, so switching two-factor on and off in
a loop cannot keep the password service busy for other users. Recovery codes are hashed
with a cheaper Argon2id profile (OWASP's minimum) than passwords; see
[Configuration](configuration.md#password-and-token-work-limits).

Once two-factor is on, the identity operations need it too (security-04): changing the
password (`POST /api/auth/change-password`), deleting the account (`DELETE
/api/auth/account`) and transferring a farm (`POST
/api/auth/farms/{farm_id}/transfer-ownership`) take `code`, a current authenticator code
or an unused recovery code, beside the current password. A signed-in session plus a
phished password is therefore not enough to lock the owner out, delete the account or
move the farm. Without `code` the answer is 400 "Enter the code from your authenticator
app." (reason `SECOND_FACTOR_REQUIRED`), and nothing changes. A wrong code is a 400 "That
code is not valid right now." charged to one guess budget the three routes share (5
wrong codes per window, counted per account and per address and account, as for
disable), and an exhausted budget answers 429 even to a correct code. An authenticator code is single-use: a step already
used to sign in or for another of these operations is refused, and a successful operation
spends its step. A recovery code is spent and recorded as `auth.totp.recovery_code_used`
with a `purpose` (`password_change`, `account_delete` or `ownership_transfer`); the
operation's own event (`auth.password.changed`, `auth.account.deleted`,
`auth.farm.ownership_transferred`) says which factor was used in `second_factor` (`totp`,
`recovery_code`, or null without two-factor). The account and ownership-transfer dialogs
show the code field when two-factor is on. An owner who lost both the authenticator and
every recovery code can do none of the three until the operator reset below.

## Account recovery

There is no self-service email/SMS or support recovery channel. Farm owners can reset
only accounts provisioned by that farm. An operator can recover a lost second factor
through the [TOTP reset
runbook](security-operations.md#totp-recovery-and-operator-reset), after verifying the
owner's identity out of band and opening a ticket. The reset signs out every session of
the account: it bumps `token_version` (bearer tokens and in-flight login challenges) and
revokes every refresh session (the refresh cookie on every device, a stolen phone's
included). In the same transaction it records an append-only `auth.totp.breakglass_reset`
security event carrying the ticket reference, and `--apply` is refused without one
(security-03). The owner then changes the password if the lost device had it saved, and
re-enrolls two-factor at once. Any future recovery channel must preserve the account
identity and second-factor guarantees.

## Retrying side-effecting requests

Farm creation, finance transaction creation/correction, purchase-batch,
individual-animal and animal-weight creation, manual-duty and worker-account creation,
health-event creation, saved-simulation-scenario creation, and feed
dispense/mix/stock-add accept an `Idempotency-Key` header (1–128 printable,
non-whitespace ASCII characters). Farm creation, finance transaction creation, purchase
batches, and feed dispense/mix/stock-add require this header. Purchased-animal creation
requires it when the request books money; other supported operations accept it
optionally. Missing required keys return 422. Farm creation has no tenant yet, so those
keys are scoped by authenticated actor and operation. Every other key remains scoped by
authenticated actor, farm, route and concrete path. Reusing a key with the same
validated request replays the original successful JSON/status without repeating farm
seeding, ledger, animal, task, scenario or inventory effects; changing the body or
concrete path identity returns HTTP 409. Failed 4xx/5xx attempts are not cached.

Successful records are retained for seven days by default, configurable with
`GOATFARM_IDEMPOTENCY_RETENTION_HOURS` (1 hour–90 days). The raw key is never stored,
only its SHA-256 digest. A background job uses the expiry index plus `FOR UPDATE SKIP
LOCKED` to delete small fixed batches (interval, batch size and maximum batches are
configurable). User requests never scan or delete a global expiry cohort; reusing one
expired key removes only that exact scoped row.

Retained records are a replay cache, not a quota (platform-01). A fresh keyed request
(never a replay) is refused with `429`, code `RATE_LIMITED`, reason `TOO_MANY_SAVES` and
`Retry-After` only when the account has made more than 2,000 keyed requests on that farm
in the last hour, or holds more than 50,000 unexpired records there; nothing runs and the
claim is discarded, so the same key saves normally after the wait. See [Idempotency
retention and write limits](configuration.md#idempotency-retention-and-write-limits).

See [Security operations](security-operations.md) for recovery and rotation, [Field
workflows](field-workflows.md) for shared-tablet sessions, and
[Configuration](configuration.md) for production safeguards.
