/**
 * Independent tests for ui-bug-11 on the Planner.
 *
 * The clock is pinned to 26 Nov 2026, 11:30 IST: the Planner's start month is
 * 2026-11, and the breed defaults the server now serves start in that month
 * too, with their Bakrid list worked out for it (anchor 2026-11).
 *
 * (a) A Breed preset or Production system pick over the owner's own values
 *     (a herd import, a calibration, an opened plan, NLM edits) asks first.
 *     These tests follow the original failure to its end, the Update that
 *     saved the presets over the plan, and attack the confirm's other exits
 *     (the close button), repeat picks, cached defaults and the start month.
 * (b) "Use farm records" shows what the records covered and the
 *     calibration's warnings: counted by area across nested and repeated
 *     paths, replaced by a later calibration, kept when a later calibration
 *     fails (the calibrated values are still in place).
 * (c) The page sends the farm-month defaults as served.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CalibrationEvidence } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, interpolate, type MessageKey } from "@/lib/i18n";
import teCatalog from "@/lib/i18n/te";
import { farmCalibration } from "@/test/fixtures/farm-calibration";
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

// 26 Nov 2026, 11:30 IST.
const NOW = new Date("2026-11-26T06:00:00Z");
const MONTH = "2026-11";
// The embedded Bakrid calendar from a 2026-11 start (May 2027 = month 7).
const NOVEMBER_BAKRIDS = [7, 19, 30, 42, 54, 65, 77, 88, 100, 112];

const FINANCE = {
  nlm_subsidy: false,
  nlm_unit_females: null,
  nlm_unit_males: null,
  nlm_eligible_capital_cost: null,
  nlm_approved_subsidy_amount: null,
  nlm_subsidy_receipts: [],
};

/** Each preset carries its own doe count, so a payload names its preset. */
const PRESET_DOES: Record<string, number> = {
  "osmanabadi|stall_fed": 50,
  "osmanabadi|semi_intensive": 45,
  "sirohi|stall_fed": 40,
  "sirohi|semi_intensive": 35,
  "boer_cross|stall_fed": 30,
};

/** A defaults answer as the server now serves it on the pinned day. */
function defaultsFor(breed: string, system: string) {
  return {
    meta: { horizon_months: 120, start_year_month: MONTH },
    herd: { does: PRESET_DOES[`${breed}|${system}`] ?? 1, bucks: 2 },
    sales: {
      meat_price_per_kg: 370,
      festival_sale_months: NOVEMBER_BAKRIDS,
      festival_months_anchor: MONTH,
      festival_date_overrides: null,
      festival_date_source: null,
    },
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

function evidence(path: string, confidence: CalibrationEvidence["confidence"]): CalibrationEvidence {
  return {
    path,
    previous_value: 1,
    calibrated_value: 1.1,
    sample_size: confidence === "low" ? 3 : 40,
    confidence,
    method: "Observed on the farm",
    source: "animals",
    period_start: "2024-11-01",
    period_end: "2026-11-26",
  };
}

const LOW_WARNING =
  "2 calibrated input(s) have low confidence; review them before lending or investment decisions.";
const MISSING_WARNING = "No sufficient farm evidence for: costs, feed, sales; preset values remain.";

/** Calibrated values (does 58) with two low-confidence values over four areas. */
const CALIBRATION_WITH_WARNINGS = farmCalibration(
  { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 58, bucks: 3 } },
  {
    evidence: [
      evidence("herd.does", "high"),
      evidence("growth.birth_weight_kg", "low"),
      evidence("reproduction.litter_size", "high"),
      evidence("mortality.kid_pre_weaning", "low"),
    ],
    warnings: [MISSING_WARNING, LOW_WARNING],
  },
);

/** A later, fuller calibration (does 59): seven areas, nothing to warn about. */
const CALIBRATION_WITHOUT_WARNINGS = farmCalibration(
  { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 59, bucks: 3 } },
  {
    evidence: [
      evidence("herd.does", "high"),
      evidence("growth.weight_by_age_months", "high"),
      evidence("reproduction.conception_rate", "medium"),
      evidence("mortality.kid_pre_weaning", "high"),
      evidence("sales.meat_price_per_kg", "high"),
      evidence("feed.dmi_grower", "medium"),
      evidence("costs.labour_per_month", "high"),
    ],
    warnings: [],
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
      meta: { horizon_months: 120, start_year_month: "2026-09" },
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
    horizon_months: 120,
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

type Sales = { festival_sale_months?: number[] | null; festival_months_anchor?: string | null };
type Document = { meta: { start_year_month: string }; herd: { does: number }; sales?: Sales };
type PlanBody = { assumptions: Document };
type PatchBody = { start_year_month: string; assumptions: Document };
type CalibrationAnswer = { status: number; body: unknown };

async function renderPlanner(
  options: {
    calibrations?: CalibrationAnswer[];
    savedPlans?: unknown[];
    breeds?: string[];
    telugu?: boolean;
  } = {},
) {
  const state = {
    defaultsCalls: [] as { breed: string; system: string }[],
    snapshotBreeds: [] as (string | null)[],
    calibrationCalls: [] as { breed: string | null; system: string | null }[],
    planBodies: [] as PlanBody[],
    patchBodies: [] as PatchBody[],
  };
  const plans = options.savedPlans ?? [];
  const calibrations = [...(options.calibrations ?? [])];
  server.use(
    http.get("/api/auth/farms", () => HttpResponse.json(TEST_FARMS)),
    http.get("/api/simulation/defaults/breeds", () =>
      HttpResponse.json({
        breeds: options.breeds ?? ["osmanabadi", "sirohi"],
        systems: ["stall_fed", "semi_intensive"],
      }),
    ),
    http.get("/api/simulation/defaults", ({ request }) => {
      const url = new URL(request.url);
      const breed = url.searchParams.get("breed") ?? "osmanabadi";
      const system = url.searchParams.get("system") ?? "stall_fed";
      state.defaultsCalls.push({ breed, system });
      return HttpResponse.json(defaultsFor(breed, system));
    }),
    http.get("/api/simulation/herd-snapshot", ({ request }) => {
      state.snapshotBreeds.push(new URL(request.url).searchParams.get("breed"));
      return HttpResponse.json(SNAPSHOT);
    }),
    http.get("/api/simulation/calibration", ({ request }) => {
      const params = new URL(request.url).searchParams;
      state.calibrationCalls.push({ breed: params.get("breed"), system: params.get("system") });
      const answer = calibrations.shift() ?? { status: 200, body: CALIBRATION_WITH_WARNINGS };
      return HttpResponse.json(answer.body as Record<string, unknown>, { status: answer.status });
    }),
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
    options.telugu ? (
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

const startInput = () => document.getElementById("planner-start") as HTMLInputElement;

const noteStartingWith = (prefix: string) => (_: string, el: Element | null) =>
  el?.tagName === "P" && el.getAttribute("role") === "note" && !!el.textContent?.startsWith(prefix);

/** The Telugu catalog value of a key. */
function te(key: MessageKey): string {
  const value = teCatalog[key];
  expect(value, key).toBeTruthy();
  return value as string;
}

async function pick(user: User, select: string, option: string) {
  await user.click(screen.getByLabelText(select));
  await user.click(await screen.findByRole("option", { name: option }));
}

async function useHerd(user: User, label = "Use my herd") {
  toastMocks.success.mockClear();
  await user.click(screen.getByRole("button", { name: label }));
  await waitFor(() => expect(toastMocks.success).toHaveBeenCalled());
}

async function useFarmRecords(user: User) {
  toastMocks.success.mockClear();
  toastMocks.error.mockClear();
  await user.click(screen.getByRole("button", { name: "Use farm records" }));
  await waitFor(() =>
    expect(toastMocks.success.mock.calls.length + toastMocks.error.mock.calls.length).toBe(1),
  );
}

async function openSavedPlan(user: User) {
  await user.click((await screen.findAllByRole("button", { name: "Open" }))[0]!);
  await screen.findByText(noteStartingWith("Starting from a saved plan's assumptions."));
}

async function confirmDialog() {
  return screen.findByRole("dialog", { name: "Replace your values?" });
}

async function dialogClosed() {
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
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

async function updatePlan(user: User, state: { patchBodies: PatchBody[] }): Promise<PatchBody> {
  const before = state.patchBodies.length;
  await user.click(screen.getByRole("button", { name: "Update “Festival plan”" }));
  await waitFor(() => expect(state.patchBodies.length).toBe(before + 1));
  return state.patchBodies[before]!;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  toastMocks.error.mockClear();
  toastMocks.success.mockClear();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("Planner replace confirm (ui-bug-11, independent)", () => {
  it("the original failure: herd over an opened plan, a breed pick, Keep, Update saves the herd on the plan's month", async () => {
    const { state, user } = await renderPlanner({ savedPlans: [savedPlan()] });
    await openSavedPlan(user);
    await useHerd(user);

    await pick(user, "Breed preset", "sirohi");
    const dialog = await confirmDialog();
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();

    const patch = await updatePlan(user, state);
    expect(patch.assumptions.herd.does).toBe(61);
    expect(patch.start_year_month).toBe("2026-09");
    expect(patch.assumptions.meta.start_year_month).toBe("2026-09");
    expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);
  });

  it("calibrated values over an opened plan survive a system pick and Keep, and Update saves them", async () => {
    const { state, user } = await renderPlanner({ savedPlans: [savedPlan()] });
    await openSavedPlan(user);
    await useFarmRecords(user);
    expect(screen.getByTestId("planner-calibration-summary")).toBeInTheDocument();

    await pick(user, "Production system", "Semi-intensive");
    const dialog = await confirmDialog();
    expect(dialog).toHaveTextContent(
      "This replaces your herd numbers and calibrated values with osmanabadi Semi-intensive defaults.",
    );
    await user.click(within(dialog).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();

    expect(screen.getByLabelText("Production system")).toHaveTextContent("Stall-fed");
    expect(screen.getByTestId("planner-calibration-summary")).toBeInTheDocument();
    const patch = await updatePlan(user, state);
    expect(patch.assumptions.herd.does).toBe(58);
    expect(patch.start_year_month).toBe("2026-09");
    expect(state.defaultsCalls.some((call) => call.system === "semi_intensive")).toBe(false);
  });

  it("the dialog's close button keeps the values like Keep my values", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    await pick(user, "Breed preset", "sirohi");
    const dialog = await confirmDialog();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await dialogClosed();

    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("osmanabadi");
    expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);
    expect((await planPayload(user, state)).herd.does).toBe(61);
  });

  it("Keep is not a one-off: the same pick asks again, and Replace then loads the preset", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    await dialogClosed();
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    expect((await planPayload(user, state)).herd.does).toBe(40);
  });

  it("Replace back to a breed whose defaults are already loaded once puts them in place", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    expect((await planPayload(user, state)).herd.does).toBe(40);

    await useHerd(user);
    await pick(user, "Breed preset", "osmanabadi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));
    expect(screen.getByLabelText("Breed preset")).toHaveTextContent("osmanabadi");
    expect((await planPayload(user, state)).herd.does).toBe(50);
  });

  it("after Replace, the next pick over the untouched defaults switches without asking", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));

    await pick(user, "Production system", "Semi-intensive");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() =>
      expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "semi_intensive" }),
    );
    await waitFor(async () => expect((await planPayload(user, state)).herd.does).toBe(35));
  });

  it("a start month the owner chose stays through Replace", async () => {
    const { state, user } = await renderPlanner();
    expect(startInput().value).toBe(MONTH);
    fireEvent.change(startInput(), { target: { value: "2026-09" } });
    expect(startInput().value).toBe("2026-09");

    await useHerd(user);
    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    await screen.findByText(noteStartingWith("Starting from breed-preset defaults."));

    expect(startInput().value).toBe("2026-09");
    const sent = await planPayload(user, state);
    expect(sent.herd.does).toBe(40);
    expect(sent.meta.start_year_month).toBe("2026-09");
  });

  it("Keep leaves no trace: herd and records still bucket by the loaded breed and system", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    expect(state.snapshotBreeds).toEqual(["osmanabadi"]);

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();
    await pick(user, "Production system", "Semi-intensive");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();

    await useHerd(user);
    expect(state.snapshotBreeds).toEqual(["osmanabadi", "osmanabadi"]);
    await useFarmRecords(user);
    expect(state.calibrationCalls).toEqual([{ breed: "osmanabadi", system: "stall_fed" }]);
    expect(state.defaultsCalls.every((call) => call.breed === "osmanabadi")).toBe(true);
    expect(state.defaultsCalls.every((call) => call.system === "stall_fed")).toBe(true);
  });

  it("Keep leaves a plan result fresh; Replace marks it stale", async () => {
    const { state, user } = await renderPlanner();
    await useHerd(user);
    expect((await planPayload(user, state)).herd.does).toBe(61);
    expect(await screen.findByText("The plan is feasible")).toBeInTheDocument();

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();
    expect(screen.queryByText(/stale — re-run after edits/)).toBeNull();

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Replace" }));
    expect(await screen.findByText(/stale — re-run after edits/)).toBeInTheDocument();
  });

  it("names a multi-word breed as the select shows it", async () => {
    const { user } = await renderPlanner({ breeds: ["osmanabadi", "boer_cross", "sirohi"] });
    await useHerd(user);
    await pick(user, "Breed preset", "boer cross");
    expect(await confirmDialog()).toHaveTextContent(
      "This replaces your herd numbers and calibrated values with boer cross Stall-fed defaults.",
    );
  });

  it("NLM figures typed and then switched off are still the owner's own values: the pick asks", async () => {
    const { user } = await renderPlanner();
    await user.click(screen.getByRole("checkbox", { name: "Apply NLM subsidy" }));
    await user.type(
      await screen.findByLabelText("Declared breeding females in eligible unit"),
      "40",
    );
    await user.click(screen.getByRole("checkbox", { name: "Apply NLM subsidy" }));

    await pick(user, "Breed preset", "sirohi");
    await user.click(within(await confirmDialog()).getByRole("button", { name: "Keep my values" }));
    await dialogClosed();
    await user.click(screen.getByRole("checkbox", { name: "Apply NLM subsidy" }));
    expect(await screen.findByLabelText("Declared breeding females in eligible unit")).toHaveValue(40);
  });

  it("asks in Telugu, naming the breed and the Telugu system label", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    try {
      const { state, user } = await renderPlanner({ telugu: true });
      await useHerd(user, te("planner.useMyHerd"));
      await pick(user, te("planner.basis.breedPreset"), "sirohi");
      const dialog = await screen.findByRole("dialog", {
        name: te("planner.basis.replaceConfirm.title"),
      });
      expect(dialog).toHaveTextContent(
        interpolate(te("planner.basis.replaceConfirm.body"), {
          breed: "sirohi",
          system: te("planner.system.stallFed"),
        }),
      );
      expect(dialog).not.toHaveTextContent("Replace your values?");
      await user.click(
        within(dialog).getByRole("button", { name: te("planner.basis.replaceConfirm.keep") }),
      );
      await dialogClosed();
      expect(state.defaultsCalls.some((call) => call.breed === "sirohi")).toBe(false);

      await pick(user, te("planner.basis.breedPreset"), "sirohi");
      const again = await screen.findByRole("dialog", {
        name: te("planner.basis.replaceConfirm.title"),
      });
      await user.click(
        within(again).getByRole("button", { name: te("planner.basis.replaceConfirm.replace") }),
      );
      await waitFor(() =>
        expect(state.defaultsCalls).toContainEqual({ breed: "sirohi", system: "stall_fed" }),
      );
    } finally {
      window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    }
  });
});

describe("Planner calibration evidence (ui-bug-11, independent)", () => {
  it("counts areas by the first part of each path: seven areas, repeated and nested paths once", async () => {
    const calibration = farmCalibration(
      { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 58, bucks: 3 } },
      {
        evidence: [
          evidence("herd.does", "high"),
          evidence("herd.bucks", "low"),
          evidence("growth.weight_by_age_months", "high"),
          evidence("growth.birth_weight_kg", "high"),
          evidence("reproduction.parity_multipliers.litter_size", "low"),
          evidence("mortality.kid_pre_weaning", "medium"),
          evidence("sales.meat_price_per_kg", "high"),
          evidence("feed.dmi_grower", "high"),
          evidence("costs.labour_per_month", "low"),
          evidence("costs.vet_per_animal_per_year", "high"),
        ],
        warnings: [],
      },
    );
    const { user } = await renderPlanner({ calibrations: [{ status: 200, body: calibration }] });
    await useFarmRecords(user);
    expect(await screen.findByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 7 areas · 3 low-confidence values",
    );
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
    expect(toastMocks.success).toHaveBeenCalledWith(
      "Calibrated 10 assumptions from your farm records.",
    );
  });

  it("a later calibration replaces the earlier one's summary and warnings", async () => {
    const { state, user } = await renderPlanner({
      calibrations: [
        { status: 200, body: CALIBRATION_WITH_WARNINGS },
        { status: 200, body: CALIBRATION_WITHOUT_WARNINGS },
      ],
    });
    await useFarmRecords(user);
    expect(await screen.findByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 4 areas · 2 low-confidence values",
    );
    const warnings = screen.getByTestId("planner-calibration-warnings");
    expect([...warnings.querySelectorAll("p")].map((line) => line.textContent)).toEqual([
      "Check before lending decisions",
      MISSING_WARNING,
      LOW_WARNING,
    ]);

    await useFarmRecords(user);
    await waitFor(() =>
      expect(screen.getByTestId("planner-calibration-summary")).toHaveTextContent(
        "Calibrated from records: 7 areas · 0 low-confidence values",
      ),
    );
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
    expect((await planPayload(user, state)).herd.does).toBe(59);
  });

  it("a failed later calibration keeps the summary of the calibrated values still in place", async () => {
    const { state, user } = await renderPlanner({
      calibrations: [
        { status: 200, body: CALIBRATION_WITH_WARNINGS },
        { status: 500, body: { detail: "Calibration produced an assumption set the model rejects." } },
      ],
    });
    await useFarmRecords(user);
    await screen.findByTestId("planner-calibration-summary");

    await useFarmRecords(user);
    expect(toastMocks.error).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 4 areas · 2 low-confidence values",
    );
    expect(screen.getByTestId("planner-calibration-warnings")).toHaveTextContent(LOW_WARNING);
    expect(
      screen.getByText(noteStartingWith("Starting from assumptions calibrated against")),
    ).toBeInTheDocument();
    expect((await planPayload(user, state)).herd.does).toBe(58);
  });

  it("the herd alone shows no calibration summary", async () => {
    const { user } = await renderPlanner();
    await useHerd(user);
    expect(screen.queryByTestId("planner-calibration-summary")).toBeNull();
    expect(screen.queryByTestId("planner-calibration-warnings")).toBeNull();
  });

  it("every warning kind the server words renders on its own line, under the title", async () => {
    const warningsList = [
      "No active animals were found; herd counts were calibrated to zero.",
      "Weight calibration used the 5,000 most recent records.",
      MISSING_WARNING,
      LOW_WARNING,
    ];
    const calibration = farmCalibration(
      { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 0, bucks: 0 } },
      { evidence: [evidence("herd.does", "low"), evidence("herd.bucks", "low")], warnings: warningsList },
    );
    const { user } = await renderPlanner({ calibrations: [{ status: 200, body: calibration }] });
    await useFarmRecords(user);
    const warnings = await screen.findByTestId("planner-calibration-warnings");
    expect([...warnings.querySelectorAll("p")].map((line) => line.textContent)).toEqual([
      "Check before lending decisions",
      ...warningsList,
    ]);
    expect(screen.getByTestId("planner-calibration-summary")).toHaveTextContent(
      "Calibrated from records: 1 areas · 2 low-confidence values",
    );
  });

  it("the Telugu warnings carry no English server text", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    try {
      const calibration = farmCalibration(
        { ...defaultsFor("osmanabadi", "stall_fed"), herd: { does: 0, bucks: 0 } },
        {
          evidence: [evidence("herd.does", "low"), evidence("herd.bucks", "low")],
          warnings: [
            "No active animals were found; herd counts were calibrated to zero.",
            "Weight calibration used the 5,000 most recent records.",
            MISSING_WARNING,
            LOW_WARNING,
          ],
        },
      );
      const { user } = await renderPlanner({
        calibrations: [{ status: 200, body: calibration }],
        telugu: true,
      });
      await user.click(
        await screen.findByRole("button", { name: te("planner.basis.useFarmRecords") }),
      );
      const warnings = await screen.findByTestId("planner-calibration-warnings");
      const lines = [...warnings.querySelectorAll("p")].map((line) => line.textContent ?? "");
      expect(lines).toHaveLength(5);
      expect(lines[0]).toBe(te("planner.calibration.warningsTitle"));
      expect(lines[1]).toBe(te("simulation.evidence.warning.noAnimals"));
      for (const line of lines) expect(line).not.toMatch(/[A-Za-z]{4,}/);
      expect(screen.getByTestId("planner-calibration-summary")).toHaveTextContent(
        interpolate(te("planner.calibration.summary"), { areas: 1, low: 2 }),
      );
    } finally {
      window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    }
  });
});

describe("Planner with the farm-month defaults (ui-bug-11, independent)", () => {
  it("starts in the farm's month and sends the defaults' Bakrid list as served", async () => {
    const { state, user } = await renderPlanner();
    expect(startInput().value).toBe(MONTH);
    const sent = await planPayload(user, state);
    expect(sent.meta.start_year_month).toBe(MONTH);
    expect(sent.sales?.festival_sale_months).toEqual(NOVEMBER_BAKRIDS);
    expect(sent.sales?.festival_months_anchor).toBe(MONTH);
  });
});
