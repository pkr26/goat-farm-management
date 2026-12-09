/**
 * ui-bug-07, independent verification.
 *
 * Spec: the Sold stat never reads 0 when the API withheld SOLD (no
 * animals.view): it renders the existing "Requires animals access" marker.
 * The Ultrasounds card is a farm-wide breeding section gated on breeding.view
 * (the API nulls its total otherwise); "Record result" stays gated on
 * breeding.manage.
 *
 * Aims at what the implementer's file leaves open: the cleaner and the animal
 * mover presets, the reverse stale-cache direction (the permission cache
 * still says yes, the payload is already withheld), the Telugu Sold marker,
 * the vet/manager/owner "Record result" rows, the bounded-preview notes on a
 * withheld card, the overdue/today fallback tabs, and the Kiddings card
 * staying in step with Ultrasounds.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { ALL_PERMISSIONS, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = farmToday();

/** The seeded presets (backend/app/permissions.py ROLE_PRESETS). */
const PRESETS = {
  MANAGER: [
    "dashboard.view", "animals.view", "animals.create", "animals.move", "animals.weight",
    "animals.status", "buckets.view", "breeding.view", "breeding.manage", "kidding.view",
    "kidding.manage", "health.view", "health.manage", "purchases.view", "purchases.manage",
    "feeding.view", "feeding.manage", "feeding.rations", "tasks.view", "tasks.view_all",
    "tasks.create", "tasks.complete", "tasks.verify", "finance.view", "simulation.view",
    "reports.view",
  ],
  MOVER: [
    "dashboard.view", "animals.view", "animals.move", "animals.weight", "buckets.view",
    "tasks.view", "tasks.complete",
  ],
  VET: [
    "dashboard.view", "animals.view", "animals.weight", "buckets.view", "breeding.view",
    "breeding.manage", "kidding.view", "kidding.manage", "health.view", "health.manage",
    "purchases.view", "tasks.view", "tasks.complete",
  ],
  FEEDER: [
    "dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view",
    "tasks.complete",
  ],
  CLEANER: ["dashboard.view", "tasks.view", "tasks.complete"],
  VIEWER: [
    "dashboard.view", "animals.view", "buckets.view", "breeding.view", "kidding.view",
    "health.view", "purchases.view", "feeding.view", "tasks.view", "finance.view",
    "simulation.view", "reports.view",
  ],
} as const;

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

function scan(id: number, breedingId: number, dueDate: string, tag: string): TaskOut {
  return makeTask({
    id,
    title: `Pregnancy check: ${tag}`,
    category: "ULTRASOUND",
    auto_generated: true,
    animal_id: 100 + id,
    breeding_record_id: breedingId,
    assigned_role_id: 3,
    assigned_role_name: "Veterinarian",
    due_date: dueDate,
    action_url: `/breeding/${breedingId}/ultrasound`,
  });
}

const OVERDUE_SCAN = scan(51, 9, addDays(TODAY, -3), "UB7I-D1");
const TODAY_SCAN = scan(52, 10, TODAY, "UB7I-D2");
const UPCOMING_SCAN = scan(53, 11, addDays(TODAY, 7), "UB7I-D3");

/** The owner's populated view: everything permitted. */
function payload(overrides: Record<string, unknown> = {}): DashboardOut {
  return {
    buckets: [{ code: "BREEDING", name: "Breeding", count: 12 }],
    total_active: 12,
    sex_counts: { F: 10, M: 2 },
    status_totals: { ACTIVE: 12, SOLD: 3 },
    todays_tasks: [],
    todays_tasks_total: 0,
    overdue_tasks: [],
    overdue_tasks_total: 0,
    ultrasounds_due: [OVERDUE_SCAN, TODAY_SCAN, UPCOMING_SCAN],
    ultrasounds_due_total: 3,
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

/** The API's shape without animals.view: herd summary, weights, suggestions
 * and SOLD withheld (the clinical statuses need health.view too). */
const ANIMALS_WITHHELD = {
  buckets: null,
  total_active: null,
  sex_counts: null,
  status_totals: {},
  suggestions_total: null,
  restricted_animals_total: null,
  recent_weights_total: null,
};

/** The API's shape without breeding.view. */
const BREEDING_WITHHELD = {
  ultrasounds_due: [],
  ultrasounds_due_total: null,
  kiddings_due_total: null,
  cull_candidates_total: null,
  suggestions_total: null,
};

async function renderAs(
  permissions: readonly string[],
  body: DashboardOut,
  { isOwner = false, language = "en" }: { isOwner?: boolean; language?: "en" | "te" } = {},
) {
  try {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  } catch {
    // Storage may be unavailable in this jsdom.
  }
  server.use(
    http.get("/api/auth/permissions", () =>
      HttpResponse.json({ is_owner: isOwner, permissions }),
    ),
    http.get("/api/dashboard", () => HttpResponse.json(body)),
  );
  renderWithProviders(
    <LanguageProvider>
      <DashboardPage />
    </LanguageProvider>,
  );
  await screen.findByRole("heading", { name: language === "te" ? /డాష్‌బోర్డు/ : /Dashboard/ });
  await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument());
}

function statCard(label: string): HTMLElement {
  return screen.getByText(label).parentElement as HTMLElement;
}

function cardOf(titleText: RegExp): HTMLElement {
  return screen.getByText(titleText).closest('[data-slot="card"]') as HTMLElement;
}

function scanRow(card: HTMLElement, task: TaskOut): HTMLElement {
  return within(card).getByText(task.title).closest("tr") as HTMLElement;
}

afterEach(() => {
  try {
    window.localStorage.clear();
  } catch {
    // Nothing to clean up without storage.
  }
  document.documentElement.lang = "en";
});

describe("ui-bug-07 independent — the Sold stat", () => {
  it("withholds Sold from the cleaner preset, never '0'", async () => {
    await renderAs(PRESETS.CLEANER, payload({ ...ANIMALS_WITHHELD, ...BREEDING_WITHHELD }));
    const sold = statCard("Sold (all time)");
    expect(within(sold).getByText("Requires animals access")).toBeInTheDocument();
    expect(within(sold).queryByText(/^\d+$/)).not.toBeInTheDocument();
  });

  it("shows the animal mover its sold count while its scan card stays withheld", async () => {
    await renderAs(PRESETS.MOVER, payload(BREEDING_WITHHELD));
    expect(within(statCard("Sold (all time)")).getByText("3")).toBeInTheDocument();
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(within(card).queryByText("No ultrasounds due.")).not.toBeInTheDocument();
  });

  it("fails closed when the cache still grants animals.view but the payload is withheld", async () => {
    // The permission query is a separate cache: a freshly revoked auditor
    // still "can" animals.view for its staleTime, while the dashboard
    // payload already left SOLD out. Absent SOLD must not read as 0.
    await renderAs(PRESETS.VIEWER, payload(ANIMALS_WITHHELD));
    const sold = statCard("Sold (all time)");
    expect(within(sold).getByText("Requires animals access")).toBeInTheDocument();
    expect(within(sold).queryByText("0")).not.toBeInTheDocument();
  });

  it("keeps the owner's genuine 0 and a wound-down herd's real count", async () => {
    await renderAs(ALL_PERMISSIONS, payload({ status_totals: { ACTIVE: 12 } }), { isOwner: true });
    expect(within(statCard("Sold (all time)")).getByText("0")).toBeInTheDocument();
  });

  it("shows a wound-down herd's sold count (no active animals left)", async () => {
    await renderAs(
      ALL_PERMISSIONS,
      payload({
        total_active: 0,
        sex_counts: { F: 0, M: 0 },
        buckets: [{ code: "BREEDING", name: "Breeding", count: 0 }],
        status_totals: { SOLD: 5 },
      }),
      { isOwner: true },
    );
    expect(within(statCard("Sold (all time)")).getByText("5")).toBeInTheDocument();
  });

  it("names the withheld Sold figure in Telugu for the feeder", async () => {
    await renderAs(PRESETS.FEEDER, payload({ ...ANIMALS_WITHHELD, ...BREEDING_WITHHELD }), {
      language: "te",
    });
    const sold = statCard("అమ్మినవి (అన్ని కాలాల)");
    expect(within(sold).getByText("animals యాక్సెస్ అవసరం")).toBeInTheDocument();
    expect(within(sold).queryByText("0")).not.toBeInTheDocument();
    // The scan card names breeding access in Telugu, not "none due".
    expect(screen.getByText("అల్ట్రాసౌండ్‌లకు breeding యాక్సెస్ అవసరం.")).toBeInTheDocument();
    expect(
      screen.getByText(
        "గడువులోని గర్భ పరీక్షలు ఇక్కడ కనిపించాలంటే అడ్మిన్‌ను అడగండి breeding.view అనుమతి ఇవ్వమని.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("గడువులో ఏ అల్ట్రాసౌండ్‌లు లేవు.")).not.toBeInTheDocument();
  });
});

describe("ui-bug-07 independent — who may act on a farm-wide scan", () => {
  it.each([
    ["the vet", PRESETS.VET, false],
    ["the farm manager", PRESETS.MANAGER, false],
    ["the owner", ALL_PERMISSIONS, true],
  ] as const)("gives %s 'Record result' on every scan row", async (_who, perms, isOwner) => {
    await renderAs(perms, payload(), { isOwner });
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds due in 7 days (3)")).toBeInTheDocument();
    for (const task of [OVERDUE_SCAN, TODAY_SCAN, UPCOMING_SCAN]) {
      expect(within(scanRow(card, task)).getByRole("link", { name: "Record result" })).toHaveAttribute(
        "href",
        `/breeding/${task.breeding_record_id}/ultrasound?returnTo=%2Fdashboard`,
      );
    }
    // The overdue scan carries its days-late marker.
    expect(within(scanRow(card, OVERDUE_SCAN)).getByText("(3d late)")).toBeInTheDocument();
  });

  it("shows the auditor every scan with no action link, in Telugu too", async () => {
    await renderAs(PRESETS.VIEWER, payload(), { language: "te" });
    const card = cardOf(/^7 రోజుల్లో గడువు అయ్యే అల్ట్రాసౌండ్‌లు/);
    expect(within(card).getByText("7 రోజుల్లో గడువు అయ్యే అల్ట్రాసౌండ్‌లు (3)")).toBeInTheDocument();
    for (const task of [OVERDUE_SCAN, TODAY_SCAN, UPCOMING_SCAN]) {
      const row = scanRow(card, task);
      expect(within(row).queryByRole("link")).not.toBeInTheDocument();
      expect(within(row).queryByText("ఫలితం నమోదు చేయండి")).not.toBeInTheDocument();
      expect(within(row).queryByText("చూడండి")).not.toBeInTheDocument();
    }
    expect(within(scanRow(card, OVERDUE_SCAN)).getByText("(3 రోజులు ఆలస్యం)")).toBeInTheDocument();
  });

  it("sends a team-board viewer without breeding.manage to the tab that holds each scan", async () => {
    await renderAs(["dashboard.view", "breeding.view", "tasks.view", "tasks.view_all"], payload());
    const card = cardOf(/^Ultrasounds due in 7 days/);
    const hrefs = [OVERDUE_SCAN, TODAY_SCAN, UPCOMING_SCAN].map((task) =>
      within(scanRow(card, task)).getByRole("link", { name: "View" }).getAttribute("href"),
    );
    expect(hrefs).toEqual(["/tasks?tab=overdue", "/tasks?tab=today", "/tasks?tab=upcoming"]);
    expect(within(card).queryByRole("link", { name: "Record result" })).not.toBeInTheDocument();
  });
});

describe("ui-bug-07 independent — withheld cards stay withheld", () => {
  it("fails closed when the cache still grants breeding.view but the payload withheld the scans", async () => {
    // Stale rows next to a null total (the reverse of a revoked grant).
    await renderAs(PRESETS.VIEWER, payload({ ultrasounds_due_total: null }));
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(within(card).queryByText(OVERDUE_SCAN.title)).not.toBeInTheDocument();
    expect(within(card).queryByText(/\(\d+\)/)).not.toBeInTheDocument();
  });

  it("says 'Showing 100 of 150' and the preview note for a bounded farm-wide list", async () => {
    const rows = Array.from({ length: 100 }, (_, index) =>
      scan(1000 + index, 2000 + index, addDays(TODAY, index % 8), `UB7I-B${index}`),
    );
    await renderAs(PRESETS.VIEWER, payload({ ultrasounds_due: rows, ultrasounds_due_total: 150 }));
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds due in 7 days (150)")).toBeInTheDocument();
    expect(within(card).getByText("Showing 100 of 150.")).toBeInTheDocument();
    expect(screen.getByText(/Dashboard operational previews are capped at 100 rows/)).toBeInTheDocument();
  });

  it("never claims a bounded preview of scans a revoked caller cannot see", async () => {
    // Stale bounded rows, but the permission cache already lost breeding.view.
    const rows = Array.from({ length: 100 }, (_, index) =>
      scan(3000 + index, 4000 + index, TODAY, `UB7I-S${index}`),
    );
    await renderAs(
      PRESETS.MOVER,
      payload({
        ultrasounds_due: rows,
        ultrasounds_due_total: 150,
        kiddings_due_total: null,
        cull_candidates_total: null,
        suggestions_total: null,
      }),
    );
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    expect(within(card).queryByText(/Showing/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dashboard operational previews are capped/)).not.toBeInTheDocument();
    expect(screen.queryByText("Pregnancy check: UB7I-S0")).not.toBeInTheDocument();
  });

  it("keeps the Kiddings card in step with Ultrasounds for each preset", async () => {
    await renderAs(PRESETS.CLEANER, payload({ ...ANIMALS_WITHHELD, ...BREEDING_WITHHELD }));
    expect(screen.getByText("Kiddings require breeding access.")).toBeInTheDocument();
    expect(screen.getByText("Ultrasounds require breeding access.")).toBeInTheDocument();
    // The cleaner's own task cards still follow tasks.view: a factual 0.
    expect(within(statCard("Tasks due + overdue")).getByText("0")).toBeInTheDocument();
  });

  it("shows a breeding viewer a real 'No ultrasounds due.' only when the total is 0", async () => {
    await renderAs(PRESETS.VIEWER, payload({ ultrasounds_due: [], ultrasounds_due_total: 0 }));
    const card = cardOf(/^Ultrasounds due in 7 days/);
    expect(within(card).getByText("Ultrasounds due in 7 days (0)")).toBeInTheDocument();
    expect(within(card).getByText("No ultrasounds due.")).toBeInTheDocument();
    expect(within(card).queryByText(/require/)).not.toBeInTheDocument();
  });
});
