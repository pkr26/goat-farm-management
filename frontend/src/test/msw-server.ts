/**
 * Shared MSW server for the vitest suite. Started/stopped globally in
 * vitest.setup.ts; tests add or override handlers via `server.use(...)`
 * (runtime handlers take precedence over the session defaults below).
 *
 * Default handlers establish an authenticated session through the real
 * AuthProvider bootstrap path: POST /api/auth/refresh succeeds, the farm
 * list yields one farm (selected automatically), and the permissions
 * endpoint grants the full catalog (mirrors the farm owner) on a server with
 * every optional feature on (TEST_CAPABILITIES). Test files override the
 * permissions handler when they need a reduced set or a feature off.
 */

import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

export const TEST_ACCESS_TOKEN = "test-access-token";

export const TEST_USER = {
  id: 1,
  email: "owner@goatfarm.test",
  name: "Test Owner",
};

export const TEST_FARMS = [
  {
    id: 1,
    name: "Test Goat Farm",
    location: "Solapur",
    timezone: "Asia/Kolkata",
    role: null,
  },
];

/** Mirror of backend app/permissions.py ALL_PERMISSIONS (owner holds all). */
export const ALL_PERMISSIONS = [
  "dashboard.view",
  "animals.view",
  "animals.create",
  "animals.move",
  "animals.weight",
  "animals.status",
  "buckets.view",
  "breeding.view",
  "breeding.manage",
  "kidding.view",
  "kidding.manage",
  "health.view",
  "health.manage",
  "purchases.view",
  "purchases.manage",
  "feeding.view",
  "feeding.manage",
  "feeding.rations",
  "tasks.view",
  "tasks.view_all",
  "tasks.create",
  "tasks.complete",
  "tasks.verify",
  "finance.view",
  "finance.manage",
  "simulation.view",
  "simulation.manage",
  "reports.view",
  "team.manage",
];

/** The server's switched-off features and tablet PIN length (ui-bug-09) as
 *  a development server with every optional feature on answers them: Photo
 *  screening, SMS alerts and the tablet roster on, PINs of 4–12 digits.
 *  Tests of a server with a feature off pass their own (capabilitiesHandler). */
export const TEST_CAPABILITIES = {
  screening: true,
  sms: true,
  worker_roster: true,
  worker_pin_min_length: 4,
  worker_pin_max_length: 12,
} as const;

/** Permissions endpoint override for tests that need a reduced/granular set. */
export function permissionsHandler(permissions: string[]) {
  return http.get("/api/auth/permissions", () =>
    HttpResponse.json({ is_owner: false, permissions, capabilities: TEST_CAPABILITIES }),
  );
}

/** The owner's full grant on a server whose capabilities differ from
 *  TEST_CAPABILITIES (a feature switched off, production's 12-digit PIN). */
export function capabilitiesHandler(
  capabilities: Partial<Record<keyof typeof TEST_CAPABILITIES, boolean | number>>,
  permissions: string[] = ALL_PERMISSIONS,
  isOwner = true,
) {
  return http.get("/api/auth/permissions", () =>
    HttpResponse.json({
      is_owner: isOwner,
      permissions,
      capabilities: { ...TEST_CAPABILITIES, ...capabilities },
    }),
  );
}

/** Seeded global reference data: the exact programme names a VACCINE or
 *  DEWORMING event may cite (the API accepts nothing else). */
// next_due_short_gap_days / booster_round (hfu-16) as the server computes
// them from the seeded templates: FMD's 25-day booster less the 7-day cohort
// lead, and the 14-day floor for a programme without a booster round.
export const SCHEDULE_TEMPLATES = [
  {
    id: 1, name: "FMD", timing_note: "Every 6 months", event_type: "VACCINE",
    next_due_short_gap_days: 18, booster_round: true,
  },
  {
    id: 2, name: "PPR", timing_note: "Core vaccine", event_type: "VACCINE",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 3, name: "Deworming", timing_note: "Every 3 months", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
];

/** GET /api/tasks/assignees as a seeded farm answers it: the preset roles
 *  (the Auditor cannot complete duties), two workers, and the roles Feed and
 *  Cleaning duties route to. */
export const TASK_ASSIGNEES = {
  roles: [
    { id: 11, name: "Farm Manager", code: "MANAGER", can_complete: true },
    { id: 12, name: "Feeder", code: "FEEDER", can_complete: true },
    { id: 13, name: "Cleaner", code: "CLEANER", can_complete: true },
    { id: 14, name: "Auditor (read-only)", code: "VIEWER", can_complete: false },
  ],
  members: [
    { user_id: 21, label: "Ravi", role_id: 12, role_name: "Feeder" },
    { user_id: 22, label: "Sravan", role_id: 13, role_name: "Cleaner" },
    { user_id: 23, label: "Lakshmi", role_id: 14, role_name: "Auditor (read-only)" },
  ],
  category_roles: { FEED: 12, CLEANING: 13 },
};

/** The backend's 422 for a keyless request to a route that depends on
 *  RequiredIdempotencyKey (app/services/idempotency.required_idempotency_key),
 *  byte for byte. */
export const IDEMPOTENCY_KEY_REQUIRED_DETAIL =
  "Idempotency-Key header is required for this mutation — resend the same key to retry safely";

/** A handler's answer to a request the server would refuse before any work
 *  because it carries no Idempotency-Key, or null when it carries one. Every
 *  test handler of a route whose spec marks the key required uses it, so a
 *  client that stops sending the key fails its tests as it fails in the app
 *  (herd-round-deferrals-and-spacing verification round 5: the mark void). */
export function refuseKeyless(request: Request): Response | null {
  return request.headers.get("Idempotency-Key")
    ? null
    : HttpResponse.json({ detail: IDEMPOTENCY_KEY_REQUIRED_DETAIL }, { status: 422 });
}

export const server = setupServer(
  http.post("/api/auth/refresh", () =>
    HttpResponse.json({ access_token: TEST_ACCESS_TOKEN, user: TEST_USER }),
  ),
  http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
  http.get("/api/feeding/records", () =>
    HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
  ),
  http.get("/api/feeding/finished-stock", () => HttpResponse.json([])),
  // Seeded global reference data: the exact programme names a VACCINE/
  // DEWORMING event may cite.
  http.get("/api/health/schedule-templates", () =>
    HttpResponse.json({ templates: SCHEDULE_TEMPLATES }),
  ),
  // health-fu-03: a one-animal vaccine record's ET-repeat check finds no
  // recent ET dose unless a test says otherwise.
  http.get("/api/health/events/et-repeat-check", () =>
    HttpResponse.json({ gives_et: false, recent_et_doses: [] }),
  ),
  // herd-round-deferrals-and-spacing: the one deferral rule leaves nobody out
  // of a one-animal vaccine record, a 'Not fit today' mark stores nothing
  // anyone reads back, and a mark's void finds none, unless a test says
  // otherwise.
  http.post("/api/health/events/vaccine-deferral-check", () =>
    HttpResponse.json({ applies: true, deferrals: [] }),
  ),
  http.post("/api/health/fitness-marks", () =>
    HttpResponse.json({
      marks: [],
      deferred: [],
      round: null,
      vet_review_task_ids: [],
      killed_vaccines_wait: false,
    }),
  ),
  // The void requires an Idempotency-Key, as the server does (422 first).
  http.post("/api/health/fitness-marks/:markId/void", ({ request }) =>
    refuseKeyless(request) ?? HttpResponse.json({ detail: "Fitness mark not found" }, { status: 404 }),
  ),
  // herd-round-deferrals-and-spacing repair 1: no open marks for any goat
  // (each with can_void when a test returns some), unless a test says
  // otherwise.
  http.get("/api/health/fitness-marks", () => HttpResponse.json({ marks: [] })),
  // medicine-register: no products registered, a medicine check that applies
  // to nothing (never gates a save once it has answered: a backdated record
  // waits for it to settle, medicine-register repair I24), and a sale with no
  // hold or FMD caution,
  // unless a test says otherwise.
  http.get("/api/health/medicines", () =>
    HttpResponse.json({
      products: [],
      substances: [],
      rules: {
        default_withdrawal_days: 28,
        off_label_factor: 1.5,
        unregistered_min_withdrawal_days: 28,
        anti_coccidial_unknown_hold_days: 116,
        prohibited_given_hold_days: 730,
        fmd_blemish_caution_days: 60,
        salicylanilide_repeat_min_days: 21,
        closantel_max_doses_per_year: 3,
        no_albendazole_females_from_months: 6,
        no_levamisole_from_gestation_day: 100,
        toltrazuril_manure_separate_days: 42,
        toltrazuril_manure_same_plot_years: 3,
        drench_weight_band_kg: 5,
        test_dip_min_goats: 5,
        test_dip_max_goats: 10,
        young_kid_own_weight_max_age_months: 2,
        max_course_days: 30,
        max_products_per_record: 4,
      },
      pairs: [],
      scours_pair_alternatives: ["levamisole", "ivermectin"],
      // medicine-fu-01: the farm's tick drug, no failure recorded.
      tick_drug: { drug: "PYRETHROID", failures: [] },
    }),
  ),
  http.post("/api/health/events/medicine-check", () =>
    HttpResponse.json({
      applies: false,
      dose_day_matters: false,
      alternatives: [],
      cautions: [],
      doses: [],
      notes: [],
      pairs: [],
      rows: [],
      // medicine-fu-01: no paperwork, no tick question, no tick drug line.
      prescription: null,
      tick_check: null,
      tick_drug: null,
    }),
  ),
  // medicine-fu-01: the farm has no tick checks, unless a test says otherwise;
  // a check, a recount and its void answer 404 until a test seeds one.
  http.get("/api/health/tick-checks", () => HttpResponse.json({ checks: [], total: 0, limit: 50, offset: 0 })),
  http.get("/api/health/tick-checks/:checkId", () =>
    HttpResponse.json({ detail: "Tick check not found" }, { status: 404 }),
  ),
  http.post("/api/health/tick-checks/:checkId/recheck", () =>
    HttpResponse.json({ detail: "Tick check not found" }, { status: 404 }),
  ),
  http.post("/api/health/tick-checks/:checkId/recheck/void", () =>
    HttpResponse.json({ detail: "Tick check not found" }, { status: 404 }),
  ),
  http.get("/api/animals/:animalId/sale-check", () =>
    HttpResponse.json({ withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null }),
  ),
  // A freshly linked herd duty has no round snapshot until explicit start.
  // Tests exercising coverage override this with their declared cohort.
  http.get("/api/health/rounds/:taskId", ({ params }) => HttpResponse.json({
    task_id: Number(params.taskId), task_status: "PENDING", initialized: false, snapshot_at: null,
    required_components: ["PPR"], total_targets: 0, excluded_targets: 0, covered_targets: 0,
    remaining_units: 0, available_additions: 0, targets: [], limit: 50, offset: 0,
  })),
  // The animal profile's lifetime P&L card (finance.view-gated) — a zero-safe
  // default so profile renders never need a per-file handler.
  http.get("/api/finance/animals/:animalId/lifetime-pnl", () =>
    HttpResponse.json({
      animal_id: 1,
      tag_number: "G-001",
      purchase_cost: 0,
      health_cost: 0,
      insurance_premiums: 0,
      sale_income: 0,
      net: 0,
      note: "Feed costs are not attributed per animal (farm-level dispensing).",
    }),
  ),
  http.get("/api/auth/permissions", () =>
    HttpResponse.json({
      is_owner: true,
      permissions: ALL_PERMISSIONS,
      capabilities: TEST_CAPABILITIES,
    }),
  ),
  // The New-duty dialog's directory (GET /api/tasks/assignees, duties-03).
  http.get("/api/tasks/assignees", () => HttpResponse.json(TASK_ASSIGNEES)),
  // security-02: the Team page's tablets card finds no enrolled tablet, and
  // "Set up this tablet" enrols the farm its request names (X-Farm-Id).
  // Tests of the card or of a refused enrolment override these.
  http.get("/api/team/tablets", () => HttpResponse.json({ items: [] })),
  http.post("/api/team/tablets", ({ request }) =>
    HttpResponse.json(
      {
        id: 1,
        farm_id: Number(request.headers.get("X-Farm-Id")),
        label: null,
        created_at: "2026-12-01T05:00:00",
        created_by_name: TEST_USER.name,
        last_seen_at: null,
        this_device: true,
      },
      { status: 201 },
    ),
  ),
);
