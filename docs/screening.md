# Photo screening

[Documentation index](README.md) · [Project overview](../README.md)

## Registration and processing

Photos registered through the upload flow are screened by a vision model for visible
disease signs. A healthy gate verdict ends that crop's cascade; flagged photos continue
to specialist and cross-check calls. Results are review flags for the veterinary team.

- **Upload registration**: the API chooses each `raw/<farm>/<date>/<bucket>/…` key and
  persists a PENDING row before it returns a presigned **POST** form. The S3 policy
  binds that exact key, a per-row token, the declared JPEG/PNG type, and a 1-byte–25-MiB
  size range. The worker processes registered rows only; direct raw-prefix writes are
  deliberately ignored.
- **Worker**: `screening-worker` compose service (same image as the API, `python -m
  app.worker`). Polls every `GOATFARM_SCREENING_POLL_INTERVAL_SECONDS`, claims
  registered rows fairly across farms (plus retry-eligible PROCESSING/ERROR rows),
  normalizes each photo to a bounded derivative (EXIF stripped, longest edge
  `GOATFARM_SCREENING_IMAGE_MAX_EDGE_PX`). Before any provider call, it durably stores
  that derivative and permanently deletes every version/delete marker of the raw upload.
  A failed raw deletion stops provider disclosure and retries from the sanitized
  derivative. Provider APIs receive only the sanitized derivative. The worker then runs
  the gate model. An identical copy of a photo (uploaded again, or sent twice by the
  walkthrough's retry after a lost response) is never screened twice. It ends Skipped
  with a reason saying what the farm's first copy is doing: "already screened",
  "currently being screened", or "waiting to be screened" (held by the farm's budget, or
  part-way through and retrying). The first copy keeps its place, its results and any
  flag. A new copy takes over, and is screened itself, only when the first was skipped,
  ran out of attempts, or failed before any provider call. Everything is farm-scoped and
  per-image committed, so one bad photo never blocks the batch. Claims commit durably
  under `FOR UPDATE SKIP LOCKED` (two workers can never double-screen a photo). A cycle
  that claimed its full `GOATFARM_SCREENING_MAX_IMAGES_PER_CYCLE` runs the next cycle
  after a one-second pause instead of the poll interval, so a busy walkthrough drains
  without waiting five minutes between batches. Its heartbeat health check turns a
  live-but-failing worker unhealthy after
  `GOATFARM_SCREENING_WORKER_HEALTH_MAX_AGE_SECONDS`.
- **Every upload is stored first.** Storing and sanitizing a photo (the steps above)
  calls no AI provider, so the worker does it for every uploaded photo whatever the
  farm's [daily call budget](#capture-policy-and-call-budget) and however far behind it
  is; the budget applies only from the first provider call. Nothing ends an upload by
  age. Once a direct upload's form has expired (presign expiry plus one hour of
  clock/final-write slack, 75 minutes by default), the worker still claims the row,
  after the farm's fresh photos, and asks storage. An upload that is there is screened
  as usual. Only when storage, asked after that horizon, has no object does the row end
  SKIPPED "presigned upload never arrived (URL expired)". A photo that did arrive but
  whose bytes were deleted before the worker stored it (a lifecycle rule or manual
  delete on the raw prefix) ends SKIPPED "photo was removed from storage before it could
  be screened; upload it again". After its form expires, an abandoned walkthrough slot
  therefore costs one more HEAD request and leaves the queue within a few cycles. Before
  this release (screening-01) a separate sweep marked every upload not yet stored 75
  minutes after its form was issued as "never arrived", and the raw cleanup deleted its
  bytes. To list those rows per farm, photo date and pen, so the owner knows which pens
  to photograph again, run the read-only
  `backend/scripts/report_screening_never_arrived.sql` (its header says how).
- **Raw cleanup**: the worker's eager delete does not mark the raw key clean: the
  original presigned form can recreate it until expiry. Every upload therefore retains
  an indexed cleanup obligation due at the exact form expiry plus one hour of
  clock/final-write slack. The API's minute-scale maintenance saga claims finite `FOR
  UPDATE SKIP LOCKED` pages, permanently re-purges and verifies the key, then
  acknowledges it in a separate transaction. A crash after object success safely
  repeats the idempotent purge; capped backoff continues independently of the model
  retry ceiling. This also covers uploads that stop as abandoned, invalid, oversized,
  duplicate, or attempt-exhausted. While screening is enabled the saga waits for the
  worker: an upload not yet stored and sanitized (PENDING, PROCESSING, or ERROR with
  attempts left) keeps its obligation due but untouched until the worker has stored it,
  skipped it or run out of attempts. Raw photos, which carry EXIF and GPS data, therefore
  stay in the bucket until the worker ingests them, longer while it is down; the
  [evidence retention sweep](data-retention.md) is the ceiling, and it also covers every
  retained derivative and crop. Any bucket lifecycle rule on the raw prefix must outlast
  the longest worker outage you expect, or it deletes photos before they are screened.
  With screening disabled nothing will ingest them, and the saga purges as soon as the
  obligation is due, as before.
- **Providers**: `GOATFARM_SCREENING_PROVIDER=anthropic` (Messages API) or
  `openai_compatible` (GLM / GPT / any OpenAI-shaped endpoint). Both answer the
  identical prompt + JSON contract (`app/services/screening/gate.py`).
- **Review**: `GET /api/screening/images` (list, latest verdict, pending finding count)
  and `GET /api/screening/images/{id}` (runs, findings, short-lived presigned photo URL)
  back the frontend **Photo screening** page (health.view permission). Screenings are
  flags for a vet check, not diagnoses.
- **Off by default** (`GOATFARM_SCREENING_ENABLED=false` boots everything as
  configured); enabling with incomplete S3/provider credentials fails startup. All
  settings: [backend/.env.example](../backend/.env.example). With it off the app hides
  the Photo screening menu item, the owner console's screening-flags column and the
  screening SMS alert class, and a direct visit to `/screening` says the feature is not
  set up on this server (`capabilities.screening` in `GET /api/auth/permissions`,
  ui-bug-09).

The three audit tables (`screening_images`, `screening_runs`, `screening_findings`)
record provider, model, prompt version and confidence per call — the corpus later
fine-tuning builds on.

**Bucket CORS is a separate deployment requirement.** CSP permits the browser to contact
the configured object-store origin; it does not make S3 accept a cross-origin presigned
POST. Configure the bucket (or equivalent MinIO CORS policy) to answer preflights for
the exact public app origin; the `AllowedOrigins` value must never be `*`. For example,
an AWS S3 bucket used by `https://app.example.com` can use:

```json
[
  {
    "AllowedOrigins": ["https://app.example.com"],
    "AllowedMethods": ["POST", "GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 300
  }
]
```

`AllowedHeaders: ["*"]` above is intentional: the S3 form uses provider signed fields
whose names can change. It does not widen which websites may make the request—the exact
`AllowedOrigins` list enforces that boundary.

For AWS S3 with `GOATFARM_S3_ENDPOINT_URL` unset, presigned URLs use the regional
virtual-host origin `https://<bucket>.s3.<region>.amazonaws.com`; set both runtime CSP
origin lists to that same origin. Keep the CORS allowlist to the public SPA origin, even
when the CSP list names the bucket origin.

## Provider cascade and veterinary review

The cascade runs: **gate → (if flagged) specialists + cross-check**.

- **Round-robin**: `GOATFARM_SCREENING_PROVIDER_ROTATION` is a JSON array of named
  providers (e.g. `claude`, `glm`). The day's ordinal picks the gate primary — Monday
  Claude, Tuesday GLM — with zero stored state; a failed primary falls through to the
  next provider, and the run row records who actually served (`detail.served_by`,
  `detail.fallbacks_failed`).
- **Specialists**: gate observations map to body-region specialists
  (skin/eye/hoof/udder/general) with bounded disease vocabularies (ORF, goat pox,
  ringworm, mange, CL, pinkeye, FAMACHA anemia, foot rot, FMD-suspect, mastitis, …).
  Specialist conditions become the findings; unknown model guesses are coerced to
  `OTHER` with the original kept in the note. If every specialist call fails, the gate's
  own observations remain the findings — the queue is never silently empty.
- **Cross-check**: flagged photos get one second-opinion gate call from the *next*
  provider in the rotation. Disagreement preserves the finding for human review; the page shows
  "models disagree" alongside the provider results.
- **Vet review**: `POST /api/screening/findings/{id}/review` (`health.manage`)
  confirms/rejects a finding with optimistic concurrency (`expected_status`; races get
  409). Confirmed/rejected rows accumulate as the training corpus and carry reviewer +
  timestamp + note.
- The whole-photo cascade uses one gate call when the result is healthy. Enabled crop
  detection adds its own call; each detected crop then has its own gate and any required
  specialist or cross-check calls.

## Per-goat crops, statistics and dataset export

The complete pipeline: **detect → per-goat cascade → vet review → training
corpus**.

- **Multi-goat detection**: one VLM call per photo returns a bounding box per goat
  (0-1000 normalized); each crop runs the full cascade independently, so a healthy goat
  costs one gate call even in a photo where its pen-mate is flagged. Zero detected goats
  — or a failed detection call — falls back to screening the whole photo: a detection
  miss can never leave a herd unscreened. Retries reuse the original boxes and
  re-screen only errored crops, so already-flagged goats never produce duplicate
  findings. Boxes and crop derivatives
  (`screening/<farm>/<date>/v2/images/<image_id>/crops/<crop_id>/<sha>-c<N>.jpg`) are
  persisted. `GOATFARM_SCREENING_CROP_DETECTION_ENABLED=false` restores whole-photo
  behavior; `GOATFARM_SCREENING_MAX_CROPS_PER_IMAGE` caps goats per photo.
- **Provider scoreboard** (`GET /api/screening/stats?days=30`, health.view): gate
  volume, flag rate, error rate, average latency, cross-check agreement, and
  vet-confirmed/rejected/pending finding counts per provider — the measured comparison
  that makes the round-robin a quality tool, not just vendor insurance. Surfaced as the
  "Provider scoreboard" card on the Photo screening page.
- **Dataset export** (`GET /api/screening/export?vet_status=…`, health.manage): every
  reviewed finding with its image/crop S3 keys, detection box, label, severity and vet
  verdict — the fine-tuning corpus. The page's "Export dataset" button downloads it as
  JSON. When the labeled set grows large enough, a fine-tuned classifier can slot in
  behind the same `VisionProvider` seam and the rotation adapts.

## Capture policy and call budget

Choose the capture schedule with the veterinary team, accounting for quarantine,
pregnancy and delivery pens as well as periodic broader reviews. Use the provider
scoreboard to compare flag rate, cross-check agreement and veterinary outcomes on the
farm's own data before changing the provider rotation.

`GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM` (default 400) caps each farm's provider
calls per farm-local day. It is a durable reservation made before every outbound
provider attempt, including the one transport retry of a failed request, and it resets
at the farm's local midnight (00:00 IST for a farm in India), not at UTC midnight.
Photos are always stored and sanitized first (see [Every upload is stored
first](#registration-and-processing)); the budget only stops provider calls. When a
farm has reserved its whole budget:

- A photo with no screening result yet shows **Pending** and waits until the farm's
  next local midnight, then is screened from its stored derivative. The wait uses none
  of its five attempts.
- A photo already part-way through (for example the whole-photo check done but a goat's
  crop not yet) keeps what was recorded, shows **Error** "Daily screening call budget
  reached; unfinished screening waits for the next local day", and resumes through the
  hourly retry once the farm has budget again, also without losing an attempt.
- Uploading the same photo again while it waits neither loses it nor gets it screened
  sooner. The new copy shows **Skipped** "duplicate: identical bytes are waiting to be
  screened for this farm", and the first copy is screened as above, with any finding it
  already holds.

Crop detection, gate, specialist and cross-check calls all count. With crop detection
on, a healthy photo of a pen of five goats costs about seven calls (one detection, one
whole-photo safety gate, one gate per goat), so the default 400 covers roughly 57 such
photos a day. Each goat that is flagged adds one specialist call per kind of body region
flagged (skin, eye, hoof, udder or general), plus a cross-check when a second provider
is configured. Size the budget to the farm's walkthroughs: ten pens at ten photos each
needs about 700 calls on a healthy day. A raised budget (the worker reads it when it
starts) applies to new photos at once; photos already waiting are screened at the next
local midnight. Waiting photos count toward the farm's 250 in-flight photos (below).

## Photo upload walkthrough

The "Disease check" button on the Photo screening page runs the whole on-farm capture
loop with **no AWS credentials on any device**:

1. **Start**: the dialog lets the worker choose a herd bucket. It creates a batch lazily
   on the first upload, so opening and abandoning a walkthrough leaves no empty batch
   behind.
2. **Per pen**: the worker picks a herd bucket (the same pens as the _buckets_ module),
   takes a photo (`capture="environment"` opens the camera), and taps upload per photo.
   The app creates the batch and requests a constrained presigned POST form (`POST
   /api/screening/uploads`) — the server builds the key
   `raw/<farm>/<date>/<bucket>/<batch>-<id>.jpg` and pre-creates the PENDING image row.
   The browser appends every returned `upload_fields` entry and then the `file` as
   multipart form data sent **straight to S3**. The API never proxies photo bytes; S3
   enforces the declared JPEG/PNG type, row token, and 25-MiB maximum.
3. **Finish & process**: `POST /api/screening/batches/{id}/submit` locks the batch; the
   worker's next cycle claims the PENDING rows (an object that has not landed yet is
   quietly re-checked five minutes later, never an error) and stores and sanitizes every
   uploaded photo, whatever the farm's remaining budget; every photo then runs the full
   cascade with its bucket recorded, the same day while the budget lasts. An upload
   that has still not landed once its form has expired (75 minutes by default) is
   skipped as "never arrived", after a final storage check.
4. **Review**: results appear in the review list (filterable by bucket), per-goat crops
   included.

Operational guidance (≥10 clear photos per bucket) is surfaced in the UI rather than
hard-enforced — small pens legitimately have fewer goats. The API rejects queue
amplification above 5 open batches, 100 photos in one batch, or 250 in-flight
PENDING/PROCESSING/ERROR images for a farm. Raw S3 writes that did not originate from
this registration flow remain stored but are never scheduled for screening.

The [Live sandbox contract](../ops/SCREENING_LIVE_CONTRACT.md) checks external
object-store and vision-provider behavior with sandbox credentials.
