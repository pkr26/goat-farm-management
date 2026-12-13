/**
 * ui-bug-11 (UI-080) on the Planner.
 *
 * (a) Picking a Breed preset or Production system used to load that preset's
 *     defaults at once, replacing a "Use my herd" import, a calibration, NLM
 *     edits or an opened plan's assumptions without a word, so a following
 *     "Update plan" saved the presets over the plan. Over the owner's own
 *     values the pick now asks first: Replace loads the defaults, Keep my
 *     values (or Escape) puts the select back and changes nothing. Untouched
 *     defaults still switch at once.
 * (b) "Use farm records" used to show only a toast. The basis card now shows
 *     what the records covered (areas, low-confidence values) and the
 *     calibration's own warnings, meant for lending decisions, through the
 *     Simulation editor's warning list (Telugu included).
 * (c) The defaults now start in the farm's month (backend test
 *     test_ui_bug_11_defaults_start_month.py); an opened saved plan keeps its
 *     own month, also when its assumptions are replaced.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, interpolate, type MessageKey } from "@/lib/i18n";
import teCatalog from "@/lib/i18n/te";
import { calibrationEvidence, farmCalibration } from "@/test/fixtures/farm-calibration";
import { server, TEST_FARMS } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import PlannerPage from "./page";

const toastMocks = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/planner",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const FINANCE = {
  nlm_subsidy: false,
  nlm_unit_females: null,
  nlm_unit_males: null,
  nlm_eligible_capital_cost: null,
  nlm_approved_subsidy_amount: null,
  nlm_subsidy_receipts: [],
};

/** Each preset carries its own doe count, so a payload names the preset. */
const PRESET_DOES: Record<string, number> = {
  "osmanabadi|stall_fed": 50,
  "osmanabadi|semi_intensive": 45,
  "sirohi|stall_fed": 40,
  "sirohi|semi_intensive": 35,
};

function defaultsFor(breed: string, system: string) {
  return {
    meta: { horizon_months: 60, start_year_month: farmToday().slice(0, 7) },
    herd: { does: PRESET_DOES[`${breed}|${system}`] ?? 1, bucks: 2 },
    sales: { meat_price_per_kg: 370 },
    finance: FINANCE,
  };
}

const SNAPSHOT = {
  does: 61,
  bucks: 3,
  f_kids: 3,
  f_weaners: 2,
  f_growers: 1,
  m_kids: 3,
  m_weaners: 2,
  m_growers: 1,
  total_head: 76,
};

/** Areas: herd, growth, reproduction (two values), mortality = 4; two of the
 * five values rest on too few records. */
const LOW_CONFIDENCE_CALIBRATION = farmCalibration(
  { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 58, bucks: 3 } },
  {
    evidence: calibrationEvidence(5, ["high", "low", "high", "low", "medium"]),
    warnings: [
      "No sufficient farm evidence for: costs, feed, sales; preset values remain.",
      "2 calibrated input(s) have low confidence; review them before lending or investment decisions.",
    ],
  },
);

function savedPlan() {
  return {
    id: 7,
    farm_id: 1,
    name: "Festival plan",
    notes: "",
    start_year_month: "2026-09",
    targets: [{ year_month: "2027-05", animal_class: "male_grower", count: 20 }],
    assumptions: {
      ...defaultsFor("osmanabadi", "stall_fed"),
      meta: { horizon_months: 60, start_year_month: "2026-09" },
      herd: { does: 77, bucks: 4 },
    },
    valid: true,
    validation_error: null,
    revision: 1,
    created_at: "2026-09-02T10:00:00Z",
    updated_at: "2026-09-02T10:00:00Z",
  };
}

function report(start: string) {
  const evaluation = {
    targets: [],
    npv: 0,
    minimum_cash_balance: 0,
    minimum_cash_month: 1,
    additional_working_capital_required: 0,
    total_shortfall: 0,
    all_met: true,
  };
  return {
    start_year_month: start,
    horizon_months: 60,
    targets_echo: [],
    plan: {
      before: evaluation,
      after: null,
      recommended_purchases: [],
      gaps_closed: true,
      probabilities: null,
      notes: [],
    },
    stage_plan: [],
    actions: [],
    chains: [],
    notes: [],
  };
}

type Document = { meta: { start_year_month: string }; herd: { does: number } };
type PlanBody = { assumptions: Document };
type PatchBody = { start_year_month: string; assumptions: Document };

async function renderPlanner(
  options: { calibration?: unknown; savedPlans?: unknown[]; wrap?: boolean } = {},
) {
  const state = {
    defaultsCalls: [] as { breed: string; system: string }[],
    planBodies: [] as PlanBody[],
    patchBodies: [] as PatchBody[],
  };
  const plans = options.savedPlans ?? [];
  server.use(
    http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({ breeds: ["osmanabadi", "sirohi"], systems: ["stall_fed", "semi_intensive"] }),
    ),
    http.get("/api/simulation/defaults", ({ request }) => {
      const url = new URL(request.url);
      const breed = url.searchParams.get("breed") ?? "osmanabadi";
      const system = url.searchParams.get("system") ?? "stall_fed";
      state.defaultsCalls.push({ breed, system });
      return HttpResponse.json(defaultsFor(breed, system));
    }),
    http.get("/api/simulation/herd-snapshot", () => HttpResponse.json(SNAPSHOT)),
    http.get("/api/simulation/calibration", () =>
      HttpResponse.json(
        options.calibration ??
          farmCalibration({ ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 58, bucks: 3 } }),
      ),
    ),
    http.get("/api/planner/plans", () =>
      HttpResponse.json({ items: plans, total: plans.length, limit: 50, offset: 0 }),
    ),
    http.post("/api/planner/plan", async ({ request }) => {
      const body = (await request.json()) as PlanBody;
      state.planBodies.push(body);
      return HttpResponse.json(report(body.assumptions.meta.start_year_month));
    }),
    http.patch("/api/planner/plans/:id", async ({ request }) => {
      const body = (await request.json()) as PatchBody;
      state.patchBodies.push(body);
      return HttpResponse.json({
        ...savedPlan(),
        start_year_month: body.start_year_month,
        assumptions: body.assumptions,
        revision: 2,
      });
    }),
  );
  const user = userEvent.setup();
  renderWithProviders(
    options.wrap ? (
      <LanguageProvider>
        <PlannerPage />
      </LanguageProvider>
    ) : (
      <PlannerPage />
    ),
    createTestQueryClient(),
  );
  await waitFor(() => expect(state.defaultsCalls.length).toBeGreaterThan(0));
  await waitFor(() => expect(document.getElementById("planner-start")).not.toBeNull());
  return { state, user };
}

type User = ReturnType<typeof userEvent.setup>;

const noteStartingWith = (prefix: string) => (_: string, el: Element | null) =>
  el?.tagName === "P" && el.getAttribute("role") === "note" && !!el.textContent?.startsWith(prefix);

async function pick(user: User, select: string, option: string) {
  await user.click(screen.getByLabelText(select));
  await user.click(await screen.findByRole("option", { name: option }));
}

async function useHerd(user: User) {
  await user.click(screen.getByRole("button", { name: "Use my herd" }));
  await waitFor(() =>
    expect(toastMocks.success).toHaveBeenCalledWith(
      "Starting stock set to your current herd (76 head).",
    ),
  );
}

/** Run the plan once more and return the assumptions it sent. */
async function planPayload(user: User, state: { planBodies: PlanBody[] }): Promise<Document> {
  const before = state.planBodies.length;
  if (screen.queryAllByRole("button", { name: /^Remove target / }).length === 0) {
    await user.click(screen.getByRole("button", { name: "Add target" }));
  }
  await user.click(screen.getByRole("button", { name: "Plan" }));
  await waitFor(() => expect(state.planBodies.length).toBe(before + 1));
  return state.planBodies[before]!.assumptions;
}

beforeEach(() => {
  toastMocks.error.mockClear();
  toastMocks.success.mockClear();
});

/** The Telugu catalog value of a key (every key this file reads has one). */
function te(key: MessageKey): string {
  const value = teCatalog[key];
  expect(value, key).toBeTruthy();
  return value as string;
}

describe("Planner: a breed or system change asks before it replaces the owner's values", () => {
  it("asks after 'Use my herd', and Keep my values keeps the herd counts and the select", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);

    await pick(user, "Breed preset", "sirohi");
    const dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    expect(dialog).toHaveTextContent(
      "This replaces your herd numbers and calibrated values with sirohi Stall-fed defaults.",
    );
    // Nothing is fetched or replaced while the owner decides.
    expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);

    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("osmanabadi");
    expect(screen.getByLabelText("Breed preset")).not.toHaveTextContent("sirohi");
    expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);
    expect(screen.getByText(noteStartingWith("Starting from your live herd's"))).toBeInTheDocument();
    expect((await planPayload(user, state)).herd.does).toBe(61);
  });

  it("Replace loads the picked preset's defaults over the herd", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);

    await pick(user, "Breed preset", "sirohi");
    const dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Replace" }));
    await waitFor(() =>
      expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "stall_fed" }),
    );
    expect(
      await screen.findByText(noteStartingWith("Starting from breed-preset defaults.")),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("sirohi");
    expect((await planPayload(user, state)).herd.does).toBe(40);
  });

  it("asks for a Production system change too, and keeps or replaces as told", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);

    await pick(user, "Production system", "Semi-intensive");
    let dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    expect(dialog).toHaveTextContent(
      "This replaces your herd numbers and calibrated values with osmanabadi Semi-intensive defaults.",
    );
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("Production system")).toHaveTextContent("Stall-fed");
    expect(state.defaultsCalls.some((call) => call.system === "semi_intensive")).toBe(false);
    expect((await planPayload(user, state)).herd.does).toBe(61);

    await pick(user, "Production system", "Semi-intensive");
    dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Replace" }));
    await waitFor(() =>
      expect(state.defaultsCalls).toContainEqual({ breed: "osmanabadi", system: "semi_intensive" }),
    );
    expect(screen.getByLabelText("Production system")).toHaveTextContent("Semi-intensive");
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    expect((await planPayload(user, state)).herd.does).toBe(45);
  });

  it("Escape keeps the values like Keep my values", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    await pick(user, "Breed preset", "sirohi");
    const dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("osmanabadi");
    expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);
    expect((await planPayload(user, state)).herd.does).toBe(61);
  });

  it("switches untouched breed defaults at once, without asking", async () => {
    const { state, user } = await renderPlanner();
    expect((await planPayload(user, state)).herd.does).toBe(50);
    expect(await screen.findByText("The plan is feasible")).toBeInTheDocument();

    await pick(user, "Breed preset", "sirohi");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() =>
      expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "stall_fed" }),
    );
    // The new defaults landing changes the inputs, so the report goes stale.
    expect(await screen.findByText(/stale — re-run after edits/)).toBeInTheDocument();
    expect((await planPayload(user, state)).herd.does).toBe(40);
  });

  it("asks once the NLM funding fields differ from the loaded defaults", async () => {
    const { state, user } = await renderPlanner();
    // Ticking the scheme alone changes no assumption: the pick switches at once.
    await user.click(screen.getByRole("checkbox", { name: "Apply NLM subsidy" }));
    await pick(user, "Breed preset", "sirohi");
    await waitFor(() =>
      expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "stall_fed" }),
    );
    expect(screen.queryByRole("dialog")).toBeNull();

    // An edited funding field is the owner's own value.
    await user.type(
      await screen.findByLabelText("Declared breeding females in eligible unit"),
      "40",
    );
    await pick(user, "Breed preset", "osmanabadi");
    const dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("sirohi");
    expect(screen.getByLabelText("Declared breeding females in eligible unit")).toHaveValue(40);
  });

  it("asks over an opened plan; the plan keeps its own month whichever the owner picks", async () => {
    const { state, user } = await renderPlanner({ savedPlans: [savedPlan()] });
    await user.click((await screen.findAllByRole("button", { name: "Open" }))[0]!);
    await screen.findByText(noteStartingWith("Starting from a saved plan's assumptions."));
    const start = () => (document.getElementById("planner-start") as HTMLInputElement).value;
    expect(start()).toBe("2026-09");

    await pick(user, "Breed preset", "sirohi");
    let dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    let sent = await planPayload(user, state);
    expect(sent.herd.does).toBe(77);
    expect(sent.meta.start_year_month).toBe("2026-09");
    expect(start()).toBe("2026-09");

    await pick(user, "Breed preset", "sirohi");
    dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    // The defaults start in the farm's month; the plan still starts in its own.
    expect(start()).toBe("2026-09");
    sent = await planPayload(user, state);
    expect(sent.herd.does).toBe(40);
    expect(sent.meta.start_year_month).toBe("2026-09");

    // Update saves what the owner chose, on the plan's own month.
    await user.click(screen.getByRole("button", { name: "Update “Festival plan”" }));
    await waitFor(() => expect(state.patchBodies).toHaveLength(1));
    expect(state.patchBodies[0]!.start_year_month).toBe("2026-09");
    expect(state.patchBodies[0]!.assumptions.meta.start_year_month).toBe("2026-09");
    expect(state.patchBodies[0]!.assumptions.herd.does).toBe(40);
  });
});

describe("Planner: 'Use farm records' shows what the records covered and their warnings", () => {
  it("renders the evidence summary and the calibration's warnings on the basis card", async () => {
    const { user } = await renderPlanner({ calibration: LOW_CONFIDENCE_CALIBRATION });
    expect(screen.queryByTestId("planner-calibration-summary")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Use farm records" }));

    expect(await screen.findByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 4 areas · 2 low-confidence values",
    );
    const warnings = screen.getByTestId("planner-calibration-warnings");
    expect(warnings).toHaveAttribute("role", "status");
    expect(within(warnings).getByText("Check before lending decisions")).toBeInTheDocument();
    expect(
      within(warnings).getByText(
        "No sufficient farm evidence for: costs, feed, sales; preset values remain.",
      ),
    ).toBeInTheDocument();
    expect(
      within(warnings).getByText(
        "2 calibrated input(s) have low confidence; review them before lending or investment decisions.",
      ),
    ).toBeInTheDocument();
    expect(toastMocks.success).toHaveBeenCalledWith(
      "Calibrated 5 assumptions from your farm records.",
    );
  });

  it("shows no warning list when the calibration has none", async () => {
    const { user } = await renderPlanner();
    await user.click(screen.getByRole("button", { name: "Use farm records" }));
    expect(await screen.findByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 3 areas · 0 low-confidence values",
    );
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
  });

  it("keeps the warnings while the calibrated values stay, and drops them when they are replaced", async () => {
    const { state, user } = await renderPlanner({ calibration: LOW_CONFIDENCE_CALIBRATION });
    await user.click(screen.getByRole("button", { name: "Use farm records" }));
    await screen.findByTestId("planner-calibration-summary");

    // 'Use my herd' over a calibration changes only the head counts: the
    // calibrated values, their warnings and the basis line stay.
    await useHerd(user);
    expect(
      screen.getByText(noteStartingWith("Starting from assumptions calibrated against")),
    ).toBeInTheDocument();
    expect(screen.getByTestId("planner-calibration-warnings")).toBeInTheDocument();
    expect((await planPayload(user, state)).herd.does).toBe(61);

    // A breed pick over calibrated values asks; Keep leaves everything.
    await pick(user, "Breed preset", "sirohi");
    let dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByTestId("planner-calibration-summary")).toBeInTheDocument();

    // Replace puts the preset in place: its basis has no calibration.
    await pick(user, "Breed preset", "sirohi");
    dialog = await screen.findByRole("dialog", { name: "Replace your values?" });
    await user.click(within(dialog).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    expect(screen.queryByTestId("planner-calibration-summary")).toBeNull();
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
    expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "stall_fed" });
  });

  it("drops the calibration's summary when a saved plan is opened", async () => {
    const { user } = await renderPlanner({
      calibration: LOW_CONFIDENCE_CALIBRATION,
      savedPlans: [savedPlan()],
    });
    await user.click(screen.getByRole("button", { name: "Use farm records" }));
    await screen.findByTestId("planner-calibration-summary");
    await user.click((await screen.findAllByRole("button", { name: "Open" }))[0]!);
    await screen.findByText(noteStartingWith("Starting from a saved plan's assumptions."));
    expect(screen.queryByTestId("planner-calibration-summary")).toBeNull();
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
  });

  it("speaks Telugu: the summary, the title and the server's warnings", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const { user } = await renderPlanner({ calibration: LOW_CONFIDENCE_CALIBRATION, wrap: true });
    await user.click(await screen.findByRole("button", { name: te("planner.basis.useFarmRecords") }));

    expect(await screen.findByTestId("planner-calibration-summary")).toHaveTextContent(
      interpolate(te("planner.calibration.summary"), { areas: 4, low: 2 }),
    );
    const warnings = screen.getByTestId("planner-calibration-warnings");
    expect(warnings).toHaveTextContent(te("planner.calibration.warningsTitle"));
    expect(warnings).toHaveTextContent(
      interpolate(te("simulation.evidence.warning.lowConfidence"), { count: "2" }),
    );
    expect(warnings).not.toHaveTextContent("low confidence");
    expect(warnings).not.toHaveTextContent("No sufficient farm evidence");
  });
});
