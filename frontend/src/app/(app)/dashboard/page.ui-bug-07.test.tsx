/**
 * ui-bug-07: the dashboard never shows a withheld figure as 0, and the
 * Ultrasounds card is a farm-wide breeding section.
 *
 * - The API leaves SOLD out of status_totals for a caller without
 *   animals.view (the feeder, the cleaner), but the Sold stat rendered
 *   `SOLD ?? 0`: a factual-looking "Sold (all time) 0" beside three
 *   "Requires animals access" markers.
 * - The Ultrasounds card followed the task register (tasks.view) while the
 *   API read the caller's own duty board; it now follows breeding.view and
 *   the API reads every pending scan on the farm. "Record result" stays on
 *   breeding.manage, and the read-only Auditor gets no row link at all: its
 *   own board does not hold the vet's scan.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = farmToday();

/** The presets as backend/app/permissions.py seeds them (the parts the
 * dashboard reads). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view", "tasks.complete"];
const ACCOUNTANT = [
  "dashboard.view",
  "animals.view",
  "tasks.view",
  "tasks.complete",
  "finance.view",
  "finance.manage",
  "reports.view",
];
const VIEWER = [
  "dashboard.view",
  "animals.view",
  "buckets.view",
  "breeding.view",
  "kidding.view",
  "health.view",
  "purchases.view",
  "feeding.view",
  "tasks.view",
  "finance.view",
  "simulation.view",
  "reports.view",
];

function makeTask(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 1,
    title: "Task",
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "OTHER",
    auto_generated: false,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: null,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

/** A generated pregnancy check routed to the Veterinarian's board. */
const VET_SCAN = makeTask({
  id: 41,
  title: "Pregnancy check: D-101 (bred 01-11)",
  category: "ULTRASOUND",
  auto_generated: true,
  animal_id: 11,
  breeding_record_id: 7,
  assigned_role_id: 3,
  assigned_role_name: "Veterinarian",
  due_date: addDays(TODAY, 4),
  action_url: "/breeding/7/ultrasound",
});

/** Every section in its permitted, populated shape (the owner's view). */
function ownerPayload(overrides: Record<string, unknown> = {}): DashboardOut {
  return {
    buckets: [{ code: "BREEDING", name: "Breeding", count: 9 }],
    total_active: 9,
    sex_counts: { F: 8, M: 1 },
    status_totals: { ACTIVE: 9, SOLD: 4 },
    todays_tasks: [],
    todays_tasks_total: 0,
    overdue_tasks: [],
    overdue_tasks_total: 0,
    ultrasounds_due: [VET_SCAN],
    ultrasounds_due_total: 1,
    kiddings_due: [],
    kiddings_due_total: 0,
    cull_candidates: [],
    cull_candidates_total: 0,
    suggestions: [],
    suggestions_total: 0,
    restricted_animals: [],
    restricted_animals_total: 0,
    recent_weights: [],
    recent_weights_total: 0,
    insurance_expiring: [],
    insurance_expiring_total: 0,
    preview_limit: 100,
    recent_weights_limit: 10,
    ...overrides,
  } as DashboardOut;
}

/** What GET /api/dashboard returns to the Feeder preset: no animals.view
 * (the herd summary, weights, suggestions and SOLD are withheld), no
 * breeding.view (kiddings, culls and, since ui-bug-07, ultrasounds), no
 * finance.view. */
const FEEDER_PAYLOAD = ownerPayload({
  buckets: null,
  total_active: null,
  sex_counts: null,
  // The API drops SOLD here; the clinical statuses need health.view too.
  status_totals: {},
  ultrasounds_due: [],
  ultrasounds_due_total: null,
  kiddings_due_total: null,
  cull_candidates_total: null,
  suggestions_total: null,
  restricted_animals_total: null,
  recent_weights_total: null,
  insurance_expiring_total: null,
});

function dashboardHandler(payload: DashboardOut) {
  return http.get("/api/dashboard", () => HttpResponse.json(payload));
}

function statValue(label: string): HTMLElement {
  return screen.getByText(label).parentElement as HTMLElement;
}

function ultrasoundCard(): HTMLElement {
  const title = screen.getByText(/^Ultrasounds due in 7 days/);
  return title.closest('[data-slot="card"]') as HTMLElement;
}

afterEach(() => {
  try {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  } catch {
    // Storage may be unavailable in this jsdom; nothing to clean up then.
  }
});

describe("ui-bug-07 — the Sold stat is withheld, never 0", () => {
  it("shows the feeder the animals-access marker for Sold, not '0'", async () => {
    server.use(permissionsHandler(FEEDER), dashboardHandler(FEEDER_PAYLOAD));
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const sold = statValue("Sold (all time)");
    expect(within(sold).getByText("Requires animals access")).toBeInTheDocument();
    expect(within(sold).queryByText("0")).not.toBeInTheDocument();
    // Active, Females, Males and Sold all name the same withholding.
    expect(screen.getAllByText("Requires animals access")).toHaveLength(4);
  });

  it("fails closed on a stale payload once animals.view is revoked", async () => {
    // The permission cache says no; the payload still carries SOLD from
    // before the revocation — the figure must not come back.
    server.use(
      permissionsHandler(FEEDER),
      dashboardHandler(ownerPayload({ status_totals: { SOLD: 4 } })),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const sold = statValue("Sold (all time)");
    expect(within(sold).getByText("Requires animals access")).toBeInTheDocument();
    expect(within(sold).queryByText("4")).not.toBeInTheDocument();
  });

  it("keeps a genuine 0 for a caller who may see the herd but sold nothing", async () => {
    server.use(
      permissionsHandler(ACCOUNTANT),
      dashboardHandler(ownerPayload({ status_totals: { ACTIVE: 9 }, ultrasounds_due: [], ultrasounds_due_total: null })),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const sold = statValue("Sold (all time)");
    expect(within(sold).getByText("0")).toBeInTheDocument();
    expect(within(sold).queryByText("Requires animals access")).not.toBeInTheDocument();
  });

  it("shows the sold count to a caller with animals.view", async () => {
    server.use(dashboardHandler(ownerPayload()));
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    expect(within(statValue("Sold (all time)")).getByText("4")).toBeInTheDocument();
  });
});

describe("ui-bug-07 — the Ultrasounds card follows breeding access", () => {
  it("withholds the card from the feeder instead of saying none are due", async () => {
    server.use(permissionsHandler(FEEDER), dashboardHandler(FEEDER_PAYLOAD));
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const card = ultrasoundCard();
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(
      within(card).getByText(
        "Ask an admin to grant breeding.view to see pregnancy-check scans due here.",
      ),
    ).toBeInTheDocument();
    expect(within(card).queryByText("No ultrasounds due.")).not.toBeInTheDocument();
    expect(within(card).getByText("Ultrasounds due in 7 days")).toBeInTheDocument();
    expect(within(card).queryByText(/\(\d+\)/)).not.toBeInTheDocument();
  });

  it("withholds the card from the accountant, who holds tasks.view but not breeding.view", async () => {
    server.use(
      permissionsHandler(ACCOUNTANT),
      dashboardHandler(ownerPayload({ ultrasounds_due: [], ultrasounds_due_total: null })),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const card = ultrasoundCard();
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(within(card).queryByText("No ultrasounds due.")).not.toBeInTheDocument();
  });

  it("fails closed on stale scan rows once breeding.view is revoked", async () => {
    server.use(permissionsHandler(ACCOUNTANT), dashboardHandler(ownerPayload()));
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const card = ultrasoundCard();
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(within(card).queryByText(VET_SCAN.title)).not.toBeInTheDocument();
    expect(screen.queryByText("Ultrasounds due in 7 days (1)")).not.toBeInTheDocument();
  });

  it("lists the vet's scan for a breeding.view holder without tasks access", async () => {
    server.use(
      permissionsHandler(["dashboard.view", "breeding.view"]),
      dashboardHandler(ownerPayload({ todays_tasks_total: null, overdue_tasks_total: null })),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const card = ultrasoundCard();
    expect(within(card).getByText("Ultrasounds due in 7 days (1)")).toBeInTheDocument();
    expect(within(card).getByText(VET_SCAN.title)).toBeInTheDocument();
    expect(within(card).queryByText(/require/)).not.toBeInTheDocument();
    // No duty board, no form: the row offers nothing to click.
    const row = within(card).getByText(VET_SCAN.title).closest("tr") as HTMLElement;
    expect(within(row).queryByRole("link")).not.toBeInTheDocument();
    expect(within(row).queryByText("Action unavailable")).not.toBeInTheDocument();
  });

  it("shows the Auditor the list without Record result or a dead-end View link", async () => {
    server.use(permissionsHandler(VIEWER), dashboardHandler(ownerPayload()));
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const card = ultrasoundCard();
    expect(within(card).getByText("Ultrasounds due in 7 days (1)")).toBeInTheDocument();
    const row = within(card).getByText(VET_SCAN.title).closest("tr") as HTMLElement;
    expect(within(row).queryByRole("link", { name: "Record result" })).not.toBeInTheDocument();
    // The Auditor's own board does not hold the vet's scan.
    expect(within(row).queryByRole("link", { name: "View" })).not.toBeInTheDocument();
    // The card's shortcut to the breeding register stays.
    expect(within(card).getByRole("link", { name: "Breeding" })).toHaveAttribute(
      "href",
      "/breeding",
    );
  });

  it("gives a breeding.manage holder 'Record result' on the vet's scan", async () => {
    server.use(
      permissionsHandler(["dashboard.view", "breeding.view", "breeding.manage", "tasks.view"]),
      dashboardHandler(ownerPayload()),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const row = within(ultrasoundCard()).getByText(VET_SCAN.title).closest("tr") as HTMLElement;
    expect(within(row).getByRole("link", { name: "Record result" })).toHaveAttribute(
      "href",
      "/breeding/7/ultrasound?returnTo=%2Fdashboard",
    );
  });

  it("sends a team-duty viewer without breeding.manage to the board tab that holds the scan", async () => {
    server.use(
      permissionsHandler(["dashboard.view", "breeding.view", "tasks.view", "tasks.view_all"]),
      dashboardHandler(ownerPayload()),
    );
    renderWithProviders(<DashboardPage />);
    await screen.findByRole("heading", { name: /— Dashboard/ });

    const row = within(ultrasoundCard()).getByText(VET_SCAN.title).closest("tr") as HTMLElement;
    expect(within(row).queryByRole("link", { name: "Record result" })).not.toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "View" })).toHaveAttribute(
      "href",
      "/tasks?tab=upcoming",
    );
  });

  it("names breeding access in Telugu too", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(permissionsHandler(FEEDER), dashboardHandler(FEEDER_PAYLOAD));
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );

    expect(
      await screen.findByText("అల్ట్రాసౌండ్‌లకు breeding యాక్సెస్ అవసరం."),
    ).toBeInTheDocument();
    expect(screen.queryByText("గడువులో ఏ అల్ట్రాసౌండ్‌లు లేవు.")).not.toBeInTheDocument();
    expect(te["dashboard.ultrasounds.withheldTitle"] ?? "").not.toContain("tasks");
    expect(te["dashboard.ultrasounds.withheldDescription"] ?? "").toContain("breeding.view");
    expect(en["dashboard.ultrasounds.withheldDescription"]).toContain("breeding.view");
  });
});
