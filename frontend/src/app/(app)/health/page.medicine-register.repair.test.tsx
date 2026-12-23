/**
 * Health form, medicine register: verification round 1 repair (test matrix
 * M-F01 to M-F45).
 *
 * - The dose-day question has one owner (repair I24): a backdated record
 *   whose dose day may move a medicine fact waits for it while the medicine
 *   check settles or loads (a likely dosing record shows the question at
 *   once), follows the check once it answers, and after a failure asks a
 *   likely record; a seller's dose, a banned drug already given and 'No
 *   medicine was given' are never asked; 'Today' only within the lag.
 * - Each answer is bound to the question it answered (I23): it lapses, and is
 *   never sent, once its inputs change; omissions are never destroyed (held
 *   back while their medicine is unpicked or the scope is one goat).
 * - Every standing answer keeps its control on screen (I25); the editor never
 *   leaves a goat without a giver; a refused check reads in words.
 * - The picked vaccines reach the ET-repeat check (R33).
 */

import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  HealthBulkTargetPreviewOut,
  MedicineCautionOut,
  MedicineCheckOut,
  MedicineProductOut,
  ScheduleTemplateOut,
} from "@/api/generated/models";
import { setActiveLanguage } from "@/lib/active-language";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn(), info: vi.fn() },
}));

type User = ReturnType<typeof userEvent.setup>;
type Body = Record<string, unknown>;

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

const TODAY = farmToday();
const DAYS_AGO = (days: number) => addDays(TODAY, -days);

const TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 3, name: "Deworming", timing_note: "When the worm check says so", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 7, name: "Anti-coccidial drench", timing_note: "Kids at 3-4 weeks", event_type: "TREATMENT",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 8, name: "Fluke treatment", timing_note: "When the vet finds fluke eggs", event_type: "TREATMENT",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 1, name: "PPR", timing_note: "Every 3 years", event_type: "VACCINE",
    next_due_short_gap_days: 30, booster_round: false,
  },
];

const ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
  {
    id: 4, tag_number: "G-004", name: "Bought", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: DAYS_AGO(1),
  },
];

function medicine(id: number, name: string, substances: string[], kind: "MEDICINE" | "VACCINE" = "MEDICINE"): MedicineProductOut {
  return {
    id,
    name,
    kind,
    route: kind === "MEDICINE" ? "ORAL" : "SC",
    ingredients: substances.map((substance) => ({ substance: substance as never, mg_per_ml: 25 })),
    programmes: kind === "VACCINE" ? ["Enterotoxaemia (ET)"] : [],
    archived: false,
    substances,
    // The pen fixtures carry no classes: the client derives them (verifier MF5).
    classes: [],
    hold: kind === "MEDICINE" ? { days: 16, rule: "TABLE", source_substance: substances[0] ?? null } : null,
    label_longest_exceeds_hold: false,
  };
}

const FEN = medicine(1, "Fenbendazole 2.5%", ["fenbendazole"]);
const CLO = medicine(2, "Closantel 5%", ["closantel"]);
const LEV = medicine(3, "Levamisole 3%", ["levamisole"]);
const VITB = medicine(4, "Vitamin B", []);
const TOL = medicine(5, "Toltranil 2.5%", ["toltrazuril"]);
const AMP = medicine(6, "Amprolium 20%", ["amprolium"]);
const OXY = medicine(7, "Oxy LA", ["oxytetracycline"]);
const ALB = medicine(8, "Albendazole 2.5%", ["albendazole"]);
const TONIC = medicine(9, "Liver tonic", []);
const CLOSTRIVAX = medicine(20, "Clostrivax", [], "VACCINE");
const FMDV = { ...medicine(21, "Raksha-Ovac", [], "VACCINE"), programmes: ["FMD"] };

const QUIET: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  alternatives: [],
  cautions: [],
  doses: [],
  notes: [],
  pairs: [],
  rows: [],
};

const PEN = [11, 12, 13];

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

// Each case drives a whole record form, some across several inputs: the
// local default (5 s) is too short under a parallel suite's load.
describe("HealthPage, medicine register repair", { timeout: 20_000 }, () => {
  let recordBodies: Body[];
  let checkBodies: Body[];
  let previewBodies: Body[];
  let etQueries: URLSearchParams[];
  let products: MedicineProductOut[];
  let check: (body: Body) => MedicineCheckOut | Response;
  let preview: (body: Body) => Response | undefined;
  let penIds: number[];
  let gate: Promise<void> | null;
  let release: () => void;

  /** Holds every medicine check until the test releases it. */
  function holdChecks() {
    gate = new Promise((resolve) => {
      release = () => {
        gate = null;
        resolve();
      };
    });
  }

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    vi.mocked(toast.message).mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    previewBodies = [];
    etQueries = [];
    products = [FEN, CLO, LEV, VITB, TOL, AMP, OXY, ALB, TONIC, CLOSTRIVAX, FMDV];
    check = () => QUIET;
    preview = () => undefined;
    penIds = PEN;
    gate = null;
    release = () => {};
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products,
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.get("/api/health/events/et-repeat-check", ({ request }) => {
        etQueries.push(new URL(request.url).searchParams);
        return HttpResponse.json({ gives_et: false, recent_et_doses: [] });
      }),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        if (gate !== null) await gate;
        const answer = check(body);
        return answer instanceof Response ? answer : HttpResponse.json(answer);
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const body = (await request.json()) as Body;
        previewBodies.push(body);
        const custom = preview(body);
        if (custom !== undefined) return custom;
        const out: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null,
          target_animal_ids: penIds,
          target_animals: penIds.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: penIds.map(() => 5),
          target_count: penIds.length, max_targets: 250,
          has_more: false, matching_count: null, already_recorded_count: 0,
          recent_doses: [], same_day_other_products: [],
        };
        return HttpResponse.json(out);
      }),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = (body.expected_animal_ids ?? [body.animal_id]) as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 900 + id, animal_id: id })), { status: 201 });
      }),
    );
  });

  afterEach(() => {
    release();
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    setActiveLanguage("en");
    window.history.replaceState({}, "", "/health");
  });

  async function openOne(type: string, animal: RegExp = /G-003/) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, type);
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), animal);
    return { user, dialog };
  }

  async function openPen(type: string, ...productIds: number[]) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), type);
    for (const id of productIds) await user.click(await within(dialog).findByTestId(`medicine-product-${id}`));
    return { user, dialog };
  }

  const saveButton = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Save event" });
  const reviewButton = (dialog: HTMLElement) =>
    within(dialog).getByRole("button", { name: "Review target animals" });
  const confirmButton = (dialog: HTMLElement) =>
    within(dialog).findByRole("button", { name: /^Confirm for \d+ animals?$/ });

  function setDate(dialog: HTMLElement, iso: string) {
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: iso } });
  }

  async function review(user: User, dialog: HTMLElement) {
    await user.click(reviewButton(dialog));
    return confirmButton(dialog);
  }

  async function openAdvanced(user: User, dialog: HTMLElement) {
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
  }

  const lastCheck = () => checkBodies.at(-1) ?? {};

  // -------------------------------------------------------------------------
  // The dose day (I24)
  // -------------------------------------------------------------------------
  it("asks a backdated deworming's dose day at once while its check is pending (M-F01, M-F27)", async () => {
    holdChecks();
    const { user, dialog } = await openOne("Deworming");
    setDate(dialog, DAYS_AGO(3));
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    expect(saveButton(dialog)).toBeDisabled();
    // A submit around the disabled button writes nothing either.
    fireEvent.submit(saveButton(dialog).closest("form")!);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(recordBodies).toEqual([]);
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: DAYS_AGO(3), dosed_on: TODAY });
  });

  it("holds Confirm on a pen set re-dated by 'Use <date>' while the re-review's check is pending (M-F02)", async () => {
    const earlier = DAYS_AGO(2);
    preview = (body) => {
      const repeat = body.repeat_check as { date?: string } | undefined;
      if (repeat?.date !== TODAY) return undefined;
      const out: HealthBulkTargetPreviewOut = {
        scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
        round_component: null,
        target_animal_ids: PEN,
        target_animals: PEN.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
        target_animal_ages_months: PEN.map(() => 5),
        target_count: PEN.length, max_targets: 250,
        has_more: false, matching_count: null, already_recorded_count: 0,
        recent_doses: [{ animal_id: 11, date: earlier, product_name: "Oxytetracycline LA" }],
        same_day_other_products: [],
      };
      return HttpResponse.json(out);
    };
    const { user, dialog } = await openPen("Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Oxytetracycline LA");
    await review(user, dialog);
    holdChecks();
    await user.click(within(dialog).getByRole("button", { name: `Use ${formatDate(earlier)}` }));
    const button = await review(user, dialog);
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    expect(button).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: earlier, dosed_on: TODAY });
  });

  it("never holds a one-goat record dated today, nor asks its dose day (M-F03)", async () => {
    holdChecks();
    const { user, dialog } = await openOne("Deworming");
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    expect(saveButton(dialog)).toBeEnabled();
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });

  it("holds a backdated vaccination until its check says whether the dose day matters (M-F04)", async () => {
    holdChecks();
    const { user, dialog } = await openOne("Vaccination");
    setDate(dialog, DAYS_AGO(3));
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha PPR");
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_name: "Raksha PPR" }));
    // A typed vaccine: Save waits, the question is not asked yet.
    expect(saveButton(dialog)).toBeDisabled();
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    release();
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    // A picked vaccine: the question at once.
    await user.clear(within(dialog).getByLabelText("Product name"));
    holdChecks();
    await user.click(within(dialog).getByTestId("medicine-product-20"));
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    expect(saveButton(dialog)).toBeDisabled();
  });

  it("asks a backdated vaccination named only by its target once the check says it matters (M-F04)", async () => {
    holdChecks();
    check = () => ({ ...QUIET, dose_day_matters: true, fmd_blemish_caution_until: addDays(DAYS_AGO(3), 60) });
    const { user, dialog } = await openOne("Vaccination");
    setDate(dialog, DAYS_AGO(3));
    await user.type(within(dialog).getByLabelText("Disease target"), "FMD");
    await waitFor(() => expect(lastCheck()).toMatchObject({ disease_target: "FMD" }));
    expect(saveButton(dialog)).toBeDisabled();
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    release();
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    expect(saveButton(dialog)).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-dose-day-record"));
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
  });

  it("holds a backdated pen footbath's Confirm, then waits for the dose day it matters for (M-F05)", async () => {
    holdChecks();
    check = (body) => ({ ...QUIET, dose_day_matters: body.dosed_on === undefined });
    const { user, dialog } = await openPen("Foot bath");
    setDate(dialog, DAYS_AGO(2));
    await user.type(within(dialog).getByLabelText("Product name"), "Cypermethrin dip");
    const button = await review(user, dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "FOOTBATH", animal_ids: PEN }));
    expect(button).toBeDisabled();
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    release();
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    expect(button).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(button).toBeEnabled());
  });

  it("never asks a seller's dose its dose day, even answered before the box was ticked (M-F06)", async () => {
    check = () => ({ ...QUIET, dose_day_matters: true });
    const { user, dialog } = await openOne("Deworming", /G-004/);
    setDate(dialog, DAYS_AGO(5));
    await user.type(within(dialog).getByLabelText("Product name"), "Closantel");
    // Answered first, as the farm's own dose.
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ dosed_on: TODAY }));
    await user.click(await within(dialog).findByTestId("health-given-before-purchase"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ given_before_purchase: true }));
    expect(lastCheck()).not.toHaveProperty("dosed_on");
    expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    // Unticked: the farm's dose again, its answer standing.
    await user.click(within(dialog).getByTestId("health-given-before-purchase"));
    expect(await within(dialog).findByTestId("medicine-dose-day-today")).toHaveAttribute("aria-pressed", "true");
    await user.click(within(dialog).getByTestId("health-given-before-purchase"));
    await waitFor(() => expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument());
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ given_before_purchase: true });
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });

  it("offers only 'On <date>' for a record dated past the lag (M-F07)", async () => {
    check = () => ({ ...QUIET, dose_day_matters: true });
    const { user, dialog } = await openOne("Deworming");
    setDate(dialog, DAYS_AGO(40));
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    expect(await within(dialog).findByTestId("medicine-dose-day-too-late")).toHaveTextContent(
      EN("health.medicine.doseDayTooLate", { days: 30 }),
    );
    expect(within(dialog).queryByTestId("medicine-dose-day-today")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("medicine-dose-day-record"));
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });

  it.each([
    { label: "a deworming", type: "Deworming", name: "Fenbendazole", asked: true },
    { label: "a typed vaccine", type: "Vaccination", name: "Oil HS vaccine", asked: true },
    { label: "a vaccination naming nothing", type: "Vaccination", name: "", asked: false },
    { label: "a footbath", type: "Foot bath", name: "Cypermethrin dip", asked: true },
  ])("waits while a failing check is pending, then asks $label only if likely (M-F08)", async ({ type, name, asked }) => {
    holdChecks();
    check = () => HttpResponse.json({ detail: "boom" }, { status: 500 });
    const { user, dialog } = await openOne(type);
    setDate(dialog, DAYS_AGO(2));
    if (name) await user.type(within(dialog).getByLabelText("Product name"), name);
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    expect(saveButton(dialog)).toBeDisabled();
    release();
    await waitFor(() => expect(within(dialog).getByTestId("medicine-check-failed")).toBeInTheDocument());
    if (asked) {
      expect(within(dialog).getByTestId("medicine-dose-day")).toBeInTheDocument();
      expect(saveButton(dialog)).toBeDisabled();
    } else {
      expect(within(dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
      await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    }
  });

  it("never asks the dose day of a seller's dose, a 'No medicine was given' or a banned drug already given (M-F43)", async () => {
    // (1) A seller's deworming whose check fails.
    check = () => HttpResponse.json({ detail: "boom" }, { status: 500 });
    let opened = await openOne("Deworming", /G-004/);
    setDate(opened.dialog, DAYS_AGO(5));
    await opened.user.type(within(opened.dialog).getByLabelText("Product name"), "Closantel");
    await opened.user.click(await within(opened.dialog).findByTestId("health-given-before-purchase"));
    await waitFor(() => expect(within(opened.dialog).getByTestId("medicine-check-failed")).toBeInTheDocument());
    expect(within(opened.dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    await waitFor(() => expect(saveButton(opened.dialog)).toBeEnabled());
    cleanup();
    // (2) 'No medicine was given', the check failing.
    opened = await openOne("Treatment");
    setDate(opened.dialog, DAYS_AGO(5));
    await opened.user.click(await within(opened.dialog).findByTestId("medicine-no-medicine"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ no_medicine_given: true }));
    await waitFor(() => expect(within(opened.dialog).getByTestId("medicine-check-failed")).toBeInTheDocument());
    expect(within(opened.dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    await waitFor(() => expect(saveButton(opened.dialog)).toBeEnabled());
    cleanup();
    // (3) A banned drug ticked as already given, its check refused.
    check = (body) =>
      body.prohibited_already_given
        ? HttpResponse.json({ detail: "refused" }, { status: 422 })
        : { ...QUIET, prohibited: ["nitroimidazole"], dose_day_matters: true };
    opened = await openOne("Treatment");
    setDate(opened.dialog, DAYS_AGO(5));
    await opened.user.type(within(opened.dialog).getByLabelText("Product name"), "Metronidazole");
    await opened.user.click(await within(opened.dialog).findByTestId("medicine-prohibited-given"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ prohibited_already_given: true }));
    expect(lastCheck()).not.toHaveProperty("dosed_on");
    await waitFor(() => expect(saveButton(opened.dialog)).toBeEnabled());
    expect(within(opened.dialog).queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    await opened.user.click(saveButton(opened.dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ prohibited_already_given: true });
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });

  // -------------------------------------------------------------------------
  // Answers bound to their questions (I23)
  // -------------------------------------------------------------------------
  it("asks the alternatives again once the text or the type changes (M-F10)", async () => {
    const text = "Albendazole/Closantel oral + Ivermectin SC";
    check = (body) =>
      String(body.product_name ?? "").includes("/")
        ? { ...QUIET, alternatives: [["albendazole", "closantel"]] }
        : QUIET;
    const { user, dialog } = await openOne("Deworming");
    const name = within(dialog).getByLabelText("Product name");
    await user.type(name, text);
    await user.click(await within(dialog).findByTestId("medicine-alternative-closantel"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ alternatives_given: ["closantel"] }));
    await user.type(name, " x");
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_name: `${text} x` }));
    expect(lastCheck()).not.toHaveProperty("alternatives_given");
    await user.clear(name);
    await user.type(name, text);
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_name: text }));
    expect(lastCheck()).not.toHaveProperty("alternatives_given");
    expect(await within(dialog).findByTestId("medicine-alternative-closantel")).not.toBeChecked();
    await user.click(within(dialog).getByTestId("medicine-alternative-closantel"));
    await chooseEventType(user, dialog, "Vaccination");
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "VACCINE" }));
    expect(lastCheck()).not.toHaveProperty("alternatives_given");
  });

  it("asks the dose day again once the date changes, and sends none on an exam (M-F11)", async () => {
    check = (body) => ({ ...QUIET, dose_day_matters: body.dosed_on === undefined });
    const { user, dialog } = await openOne("Deworming");
    setDate(dialog, DAYS_AGO(3));
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    await user.click(await within(dialog).findByTestId("medicine-dose-day-record"));
    setDate(dialog, DAYS_AGO(2));
    await waitFor(() => expect(lastCheck()).toMatchObject({ date: DAYS_AGO(2) }));
    setDate(dialog, DAYS_AGO(3));
    await waitFor(() => expect(lastCheck()).toMatchObject({ date: DAYS_AGO(3) }));
    expect(await within(dialog).findByTestId("medicine-dose-day-record")).toHaveAttribute("aria-pressed", "false");
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await chooseEventType(user, dialog, "Clinical exam");
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ type: "EXAM" });
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });

  it("lapses 'It was already given' with the name, the target, the type, and the goats (M-F12)", async () => {
    check = (body) =>
      /chloramph|metronid/i.test(String(body.product_name ?? ""))
        ? { ...QUIET, prohibited: ["chloramphenicol"] }
        : QUIET;
    const { user, dialog } = await openOne("Treatment");
    const name = within(dialog).getByLabelText("Product name");
    await user.type(name, "Chloramphenicol");
    await user.click(await within(dialog).findByTestId("medicine-prohibited-given"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ prohibited_already_given: true }));
    await user.type(name, " 250");
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_name: "Chloramphenicol 250" }));
    expect(lastCheck()).not.toHaveProperty("prohibited_already_given");
    expect(await within(dialog).findByTestId("medicine-prohibited-given")).not.toBeChecked();
    await user.click(within(dialog).getByTestId("medicine-prohibited-given"));
    await user.type(within(dialog).getByLabelText("Disease target"), "Pneumonia");
    await waitFor(() => expect(lastCheck()).toMatchObject({ disease_target: "Pneumonia" }));
    expect(lastCheck()).not.toHaveProperty("prohibited_already_given");
    await user.click(within(dialog).getByTestId("medicine-prohibited-given"));
    await chooseEventType(user, dialog, "Clinical exam");
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("prohibited_already_given");
  });

  it("never carries one goat's 'It was already given' to a pen (M-F12)", async () => {
    check = (body) =>
      /metronid/i.test(String(body.product_name ?? "")) ? { ...QUIET, prohibited: ["nitroimidazole"] } : QUIET;
    const { user, dialog } = await openOne("Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Metronidazole");
    await user.click(await within(dialog).findByTestId("medicine-prohibited-given"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ prohibited_already_given: true }));
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await review(user, dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ scope: "bucket", animal_ids: PEN }));
    expect(lastCheck()).not.toHaveProperty("prohibited_already_given");
    expect(within(dialog).getByTestId("medicine-prohibited-given")).not.toBeChecked();
  });

  it("holds the course back on a vaccination and offers no 'No medicine' while a course stands (M-F13)", async () => {
    const { user, dialog } = await openOne("Deworming");
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    await user.type(within(dialog).getByTestId("medicine-course-days"), "3");
    await waitFor(() => expect(lastCheck()).toMatchObject({ course_days: 3 }));
    check = () => ({
      ...QUIET,
      cautions: [{ kind: "BAKRID_WITHDRAWAL", animal_id: 3, animal_tag: "G-003", params: { festival: "2027-05-17" } }],
    });
    await chooseEventType(user, dialog, "Vaccination");
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "VACCINE" }));
    expect(lastCheck()).not.toHaveProperty("course_days");
    await user.click(await within(dialog).findByTestId("medicine-ack-BAKRID_WITHDRAWAL-3"));
    check = () => QUIET;
    await chooseEventType(user, dialog, "Deworming");
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "DEWORMING", course_days: 3 }));
    expect(within(dialog).getByTestId("medicine-course-days")).toHaveValue("3");
    cleanup();
    // A treatment naming nothing with a course is no 'No medicine' record.
    const opened = await openOne("Treatment");
    await opened.user.type(await within(opened.dialog).findByTestId("medicine-course-days"), "3");
    await waitFor(() => expect(within(opened.dialog).queryByTestId("medicine-no-medicine")).not.toBeInTheDocument());
    await opened.user.clear(within(opened.dialog).getByTestId("medicine-course-days"));
    expect(await within(opened.dialog).findByTestId("medicine-no-medicine")).toBeInTheDocument();
  });

  it("drops a hidden 'No medicine' with a pick or a type, and shows it unticked after (M-F14)", async () => {
    const { user, dialog } = await openOne("Treatment");
    const tick = () => within(dialog).queryByTestId("medicine-no-medicine");
    await user.click(await within(dialog).findByTestId("medicine-no-medicine"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ no_medicine_given: true }));
    // A pick.
    await user.click(within(dialog).getByTestId("medicine-product-7"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_ids: [7] }));
    expect(lastCheck()).not.toHaveProperty("no_medicine_given");
    expect(tick()).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("medicine-product-7"));
    expect(await within(dialog).findByTestId("medicine-no-medicine")).not.toBeChecked();
    // A vitamin.
    await user.click(within(dialog).getByTestId("medicine-no-medicine"));
    await chooseEventType(user, dialog, "Vitamin / supplement");
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "VITAMIN" }));
    expect(lastCheck()).not.toHaveProperty("no_medicine_given");
    await chooseEventType(user, dialog, "Treatment");
    expect(await within(dialog).findByTestId("medicine-no-medicine")).not.toBeChecked();
  });

  it("never offers 'No medicine' under a treatment programme in any spelling (M-F14)", async () => {
    const { user, dialog } = await openOne("Treatment");
    const tick = () => within(dialog).queryByTestId("medicine-no-medicine");
    await openAdvanced(user, dialog);
    const programme = within(dialog).getByLabelText("Schedule/template name");
    for (const name of ["Anti-coccidial drench", "anti-coccidial drench", "Anticoccidial drench", "fluke treatment"]) {
      await user.click(await within(dialog).findByTestId("medicine-no-medicine"));
      await user.type(programme, name);
      await waitFor(() => expect(tick()).not.toBeInTheDocument());
      await waitFor(() => expect(lastCheck()).toMatchObject({ schedule_template_name: name }));
      expect(lastCheck()).not.toHaveProperty("no_medicine_given");
      await user.clear(programme);
      expect(await within(dialog).findByTestId("medicine-no-medicine")).not.toBeChecked();
    }
  });

  it("never offers 'No medicine' for coccidiosis, and reads the server's refusal of a drug in the target (M-F14)", async () => {
    const { user, dialog } = await openOne("Treatment");
    const tick = () => within(dialog).queryByTestId("medicine-no-medicine");
    const target = within(dialog).getByLabelText("Disease target");
    for (const word of ["Coccidiosis", "Anticoccidial"]) {
      await user.click(await within(dialog).findByTestId("medicine-no-medicine"));
      await user.type(target, word);
      await waitFor(() => expect(tick()).not.toBeInTheDocument());
      await user.clear(target);
      expect(await within(dialog).findByTestId("medicine-no-medicine")).not.toBeChecked();
    }
    // A drug named in the target: the server's words, the tick still there.
    check = (body) =>
      body.no_medicine_given
        ? HttpResponse.json(
            { detail: "no_medicine_given applies only to a treatment that names no medicine and no withdrawal" },
            { status: 422 },
          )
        : QUIET;
    await user.click(within(dialog).getByTestId("medicine-no-medicine"));
    await user.type(target, "Oxytetracycline");
    expect(await within(dialog).findByTestId("medicine-check-reason")).toHaveTextContent(
      EN("health.medicine.failedReason", { reason: EN("serverErrors.noMedicine") }),
    );
    expect(within(dialog).getByTestId("medicine-no-medicine")).toBeChecked();
  });

  it("never offers 'No medicine' on the litter check's drench link (M-F14)", async () => {
    window.history.replaceState({}, "", "/health?create=1&type=TREATMENT&programme=Anti-coccidial%20drench");
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    await waitFor(() => expect(lastCheck()).toMatchObject({ schedule_template_name: "Anti-coccidial drench" }));
    expect(within(dialog).queryByTestId("medicine-no-medicine")).not.toBeInTheDocument();
  });

  it("drops picks and their answers across a kind change, holds the omission back, keeps all on a treatment (M-F15)", async () => {
    check = (body) => ({
      ...QUIET,
      cautions:
        ((body.product_ids ?? []) as number[]).includes(2) && ((body.animal_ids ?? []) as number[]).includes(12)
          ? [{ kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12, animal_tag: "MK-12", params: { count: 4 } }]
          : [],
    });
    const { user, dialog } = await openPen("Deworming", 1, 2);
    await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-2"));
    await user.click(await within(dialog).findByTestId("medicine-ack-CLOSANTEL_YEARLY_LIMIT-12"));
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] }),
    );
    // A vaccination: the medicines and the answer go, the omission is held back.
    await chooseEventType(user, dialog, "Vaccination");
    expect(await within(dialog).findByLabelText("Product name")).toBeInTheDocument();
    await review(user, dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ type: "VACCINE", animal_ids: PEN }));
    expect(lastCheck()).not.toHaveProperty("product_ids");
    expect(lastCheck()).not.toHaveProperty("omitted_products");
    // Back on a deworming, the same medicines picked again bring it back.
    await chooseEventType(user, dialog, "Deworming");
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    await review(user, dialog);
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({
        product_ids: [1, 2],
        omitted_products: [{ animal_id: 11, product_id: 2 }],
      }),
    );
    expect(within(dialog).getByTestId("medicine-given-editor")).toHaveAttribute("open");
    expect(await within(dialog).findByTestId("medicine-ack-CLOSANTEL_YEARLY_LIMIT-12")).not.toBeChecked();
    await user.click(within(dialog).getByTestId("medicine-ack-CLOSANTEL_YEARLY_LIMIT-12"));
    // A treatment takes the same medicines: everything is kept and sent.
    await chooseEventType(user, dialog, "Treatment");
    const button = await review(user, dialog);
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({
        type: "TREATMENT",
        product_ids: [1, 2],
        omitted_products: [{ animal_id: 11, product_id: 2 }],
      }),
    );
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      type: "TREATMENT",
      product_ids: [1, 2],
      omitted_products: [{ animal_id: 11, product_id: 2 }],
      medicine_cautions_acknowledged: [{ kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12 }],
    });
  });

  it("lets the vet's authority stand only for the record it answered (M-F16)", async () => {
    const rule = addDays(TODAY, 28);
    check = (body) =>
      body.withdrawal_until
        ? {
            ...QUIET,
            below_rule: true,
            withdrawal: { days: 28, rule: "UNREGISTERED", until: rule, course_days: 1 },
            effective_until: String(body.withdrawal_until),
          }
        : { ...QUIET, withdrawal: { days: 28, rule: "UNREGISTERED", until: rule, course_days: 1 } };
    const { user, dialog } = await openOne("Treatment");
    const name = within(dialog).getByLabelText("Product name");
    await user.type(name, "Oxytetracycline LA");
    await openAdvanced(user, dialog);
    const typed = within(dialog).getByLabelText(/withdrawal/i);
    fireEvent.change(typed, { target: { value: addDays(TODAY, 21) } });
    const authority = async () => within(dialog).findByTestId("medicine-authority-input");
    await user.type(await authority(), "Dr Rao, Rx 12");
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    const change = async (step: () => Promise<void> | void) => {
      await step();
      await waitFor(() => expect(within(dialog).getByTestId("medicine-authority-input")).toHaveValue(""));
      await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
      await user.type(within(dialog).getByTestId("medicine-authority-input"), "Dr Rao, Rx 12");
      await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    };
    // The product.
    await change(async () => {
      await user.clear(name);
      await user.type(name, "Closantel");
    });
    // The course.
    await change(() => user.type(within(dialog).getByTestId("medicine-course-days"), "5"));
    // The typed date, cleared and typed again.
    await change(() => {
      fireEvent.change(typed, { target: { value: "" } });
      fireEvent.change(typed, { target: { value: addDays(TODAY, 21) } });
    });
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ withdrawal_authority: "Dr Rao, Rx 12", product_name: "Closantel" });
  });

  it("lapses the vet's authority when a goat leaves a pen record (M-F16)", async () => {
    check = (body) =>
      body.withdrawal_until
        ? {
            ...QUIET,
            below_rule: true,
            withdrawal: { days: 56, rule: "TABLE", until: addDays(TODAY, 56), course_days: 1 },
            cautions:
              ((body.animal_ids ?? []) as number[]).includes(12)
                ? [{ kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12, animal_tag: "MK-12", params: { count: 4 } }]
                : [],
          }
        : QUIET;
    const { user, dialog } = await openPen("Deworming", 1, 2);
    await openAdvanced(user, dialog);
    fireEvent.change(within(dialog).getByLabelText(/withdrawal/i), { target: { value: addDays(TODAY, 30) } });
    await review(user, dialog);
    await user.type(await within(dialog).findByTestId("medicine-authority-input"), "Dr Rao");
    await user.click(await within(dialog).findByTestId("medicine-leave-out-12"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ animal_ids: [11, 13] }));
    await waitFor(() => expect(within(dialog).getByTestId("medicine-authority-input")).toHaveValue(""));
  });

  it("lapses 'Given anyway' when the picks, the text or the date change (M-F17)", async () => {
    check = () => ({
      ...QUIET,
      cautions: [
        { kind: "SALICYLANILIDE_REPEAT", animal_id: 3, animal_tag: "G-003", params: { date: DAYS_AGO(10) } },
      ],
    });
    const { user, dialog } = await openOne("Deworming");
    const name = within(dialog).getByLabelText("Product name");
    await user.type(name, "Closantel");
    const ack = () => within(dialog).findByTestId("medicine-ack-SALICYLANILIDE_REPEAT-3");
    await user.click(await ack());
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.type(name, " 10%");
    expect(await ack()).not.toBeChecked();
    await user.click(await ack());
    setDate(dialog, DAYS_AGO(1));
    await waitFor(async () => expect(await ack()).not.toBeChecked());
    await user.click(await ack());
    await user.clear(name);
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    await waitFor(async () => expect(await ack()).not.toBeChecked());
  });

  // -------------------------------------------------------------------------
  // The ET repeat (R33)
  // -------------------------------------------------------------------------
  it("reads a picked vaccine in the ET-repeat check and answers it with the Bakrid caution at once (M-F22)", async () => {
    server.use(
      http.get("/api/health/events/et-repeat-check", ({ request }) => {
        const params = new URL(request.url).searchParams;
        etQueries.push(params);
        return HttpResponse.json(
          params.get("product_ids") === "20"
            ? { gives_et: true, recent_et_doses: [{ animal_id: 3, animal_tag: "G-003", date: DAYS_AGO(5) }] }
            : { gives_et: false, recent_et_doses: [] },
        );
      }),
    );
    check = () => ({
      ...QUIET,
      withdrawal: { days: 21, rule: "LABEL", until: addDays(TODAY, 21), course_days: 1 },
      cautions: [
        { kind: "BAKRID_WITHDRAWAL", animal_id: 3, animal_tag: "G-003", params: { festival: "2027-05-17" } },
      ],
    });
    const { user, dialog } = await openOne("Vaccination");
    await user.click(await within(dialog).findByTestId("medicine-product-20"));
    expect(await within(dialog).findByTestId("health-et-repeat")).toBeInTheDocument();
    expect(etQueries.some((query) => query.get("product_ids") === "20")).toBe(true);
    await user.click(within(dialog).getByTestId("health-et-repeat-confirm"));
    await user.click(await within(dialog).findByTestId("medicine-ack-BAKRID_WITHDRAWAL-3"));
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      product_ids: [20],
      et_repeat_acknowledged: true,
      medicine_cautions_acknowledged: [{ kind: "BAKRID_WITHDRAWAL", animal_id: 3 }],
    });
  });

  // -------------------------------------------------------------------------
  // The products-given editor and the goats left out (I25)
  // -------------------------------------------------------------------------
  it("leaves a goat out of a pen record from the editor, and names her in the plain note (M-F29)", async () => {
    const { user, dialog } = await openPen("Deworming", 1, 3);
    const button = await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-leave-out-12"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ animal_ids: [11, 13] }));
    expect(within(dialog).getByTestId("medicine-left-out")).toHaveTextContent(
      EN("health.medicine.leftOutList", { tags: "MK-12" }),
    );
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ expected_animal_ids: [11, 13] });
    await waitFor(() =>
      expect(toast.message).toHaveBeenCalledWith(EN("health.medicine.leftOutPlainNote", { tags: "MK-12" })),
    );
  });

  it("offers 'Gave the rest' only where she keeps a dewormer (M-F30)", async () => {
    check = (body) => ({
      ...QUIET,
      cautions: ((body.product_ids ?? []) as number[]).includes(8)
        ? [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 11, animal_tag: "MK-11" }]
        : ((body.product_ids ?? []) as number[]).includes(2) &&
            !((body.omitted_products ?? []) as { animal_id: number }[]).some((pair) => pair.animal_id === 11)
          ? [{ kind: "SALICYLANILIDE_REPEAT", animal_id: 11, animal_tag: "MK-11", params: { date: DAYS_AGO(10) } }]
          : [],
    });
    let opened = await openPen("Deworming", 8, 9);
    await review(opened.user, opened.dialog);
    expect(await within(opened.dialog).findByTestId("medicine-caution-ALBENDAZOLE_FEMALE-11")).toBeInTheDocument();
    expect(within(opened.dialog).queryByTestId("medicine-omit-11")).not.toBeInTheDocument();
    cleanup();
    opened = await openPen("Deworming", 1, 2);
    const button = await review(opened.user, opened.dialog);
    await opened.user.click(await within(opened.dialog).findByTestId("medicine-omit-11"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] }));
    await waitFor(() => expect(button).toBeEnabled());
    await opened.user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] });
  });

  it("gives each kid of the drench her own coccidiosis medicine (M-F33)", async () => {
    const { user, dialog } = await openPen("Treatment", 5, 6);
    await openAdvanced(user, dialog);
    await user.type(within(dialog).getByLabelText("Schedule/template name"), "Anti-coccidial drench");
    const button = await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-6"));
    await user.click(within(dialog).getByTestId("medicine-given-12-5"));
    expect(within(dialog).getByTestId("medicine-given-11-5")).toHaveAttribute("aria-disabled", "true");
    expect(within(dialog).getByTestId("medicine-given-12-6")).toHaveAttribute("aria-disabled", "true");
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({
        omitted_products: [
          { animal_id: 11, product_id: 6 },
          { animal_id: 12, product_id: 5 },
        ],
      }),
    );
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      schedule_template_name: "Anti-coccidial drench",
      omitted_products: [
        { animal_id: 11, product_id: 6 },
        { animal_id: 12, product_id: 5 },
      ],
    });
  });

  it("keeps the editor and the omission on screen when the check refuses it (M-F34)", async () => {
    check = (body) =>
      body.schedule_template_name && body.omitted_products
        ? HttpResponse.json(
            {
              detail:
                "omitted_products must leave each animal a medicine that gives the record's programme (a dewormer on a deworming record, a coccidiostat on the anti-coccidial drench)",
            },
            { status: 422 },
          )
        : QUIET;
    const { user, dialog } = await openPen("Treatment", 5, 7);
    await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-5"));
    await openAdvanced(user, dialog);
    await user.type(within(dialog).getByLabelText("Schedule/template name"), "Anti-coccidial drench");
    expect(await within(dialog).findByTestId("medicine-check-reason")).toHaveTextContent(
      EN("serverErrors.omissionProgramme"),
    );
    expect(within(dialog).getByTestId("medicine-given-editor")).toBeInTheDocument();
    expect(within(dialog).getByTestId("medicine-given-11-5")).not.toBeChecked();
    expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 5 }] });
  });

  it("holds an omission back while its medicine is unpicked, and brings it back (M-F35)", async () => {
    const { user, dialog } = await openPen("Deworming", 1, 3, 4);
    await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-3"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 3 }] }));
    await user.click(within(dialog).getByTestId("medicine-product-4"));
    await review(user, dialog);
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({ product_ids: [1, 3], omitted_products: [{ animal_id: 11, product_id: 3 }] }),
    );
    await user.click(within(dialog).getByTestId("medicine-product-3"));
    await review(user, dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_ids: [1] }));
    expect(lastCheck()).not.toHaveProperty("omitted_products");
    await user.click(within(dialog).getByTestId("medicine-product-3"));
    await review(user, dialog);
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({ product_ids: [1, 3], omitted_products: [{ animal_id: 11, product_id: 3 }] }),
    );
    expect(within(dialog).getByTestId("medicine-given-editor")).toHaveAttribute("open");
  });

  it("answers the Bakrid lot's caution by the editor, never 'Gave the rest' (M-F36)", async () => {
    check = (body) => {
      const omitted = (body.omitted_products ?? []) as { animal_id: number; product_id: number }[];
      return {
        ...QUIET,
        cautions: omitted.some((pair) => pair.animal_id === 11 && pair.product_id === 2)
          ? []
          : [{ kind: "BAKRID_WITHDRAWAL", animal_id: 11, animal_tag: "MK-11", params: { festival: "2027-05-17" } }],
      };
    };
    const { user, dialog } = await openPen("Deworming", 1, 2);
    const button = await review(user, dialog);
    expect(await within(dialog).findByTestId("medicine-caution-BAKRID_WITHDRAWAL-11")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("medicine-omit-11")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("medicine-given-11-2"));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("medicine-caution-BAKRID_WITHDRAWAL-11")).not.toBeInTheDocument(),
    );
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] });
  });

  it("reads the review's programme refusal in words and reviews once a dewormer is picked (M-F37)", async () => {
    preview = (body) => {
      const ids = ((body.repeat_check as { product_ids?: number[] } | undefined)?.product_ids ?? []) as number[];
      return ids.length === 1 && ids[0] === 7
        ? HttpResponse.json(
            {
              detail:
                "A deworming record must give a dewormer, and none of the medicines it names is one: record any other medicine as a treatment or a vitamin",
            },
            { status: 422 },
          )
        : undefined;
    };
    const { user, dialog } = await openPen("Deworming", 7);
    await user.click(reviewButton(dialog));
    expect(await within(dialog).findByText(new RegExp(EN("serverErrors.programmeDewormer").slice(0, 40)))).toBeInTheDocument();
    expect(reviewButton(dialog)).toBeEnabled();
    await user.click(within(dialog).getByTestId("medicine-product-1"));
    expect(await review(user, dialog)).toBeInTheDocument();
  });

  it("puts a goat left out back when the medicine changes, and keeps her out across saved sets (M-F40)", async () => {
    check = (body) => ({
      ...QUIET,
      cautions:
        ((body.product_ids ?? []) as number[]).includes(2) && ((body.animal_ids ?? []) as number[]).includes(12)
          ? [{ kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12, animal_tag: "MK-12", params: { count: 4 } }]
          : [],
    });
    let opened = await openPen("Deworming", 1, 2);
    await review(opened.user, opened.dialog);
    await opened.user.click(await within(opened.dialog).findByTestId("medicine-leave-out-12"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ animal_ids: [11, 13] }));
    await opened.user.click(within(opened.dialog).getByTestId("medicine-product-2"));
    await review(opened.user, opened.dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ product_ids: [1], animal_ids: PEN }));
    expect(within(opened.dialog).queryByTestId("medicine-left-out")).not.toBeInTheDocument();
    cleanup();
    // Saved sets of one handling: she stays out and is named again.
    let set = 0;
    preview = () => {
      set += 1;
      const ids = set === 1 ? PEN : [12, 14];
      const out: HealthBulkTargetPreviewOut = {
        scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
        round_component: null,
        target_animal_ids: ids,
        target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
        target_animal_ages_months: ids.map(() => 5),
        target_count: ids.length, max_targets: 250,
        has_more: set === 1, matching_count: null, already_recorded_count: 0,
        recent_doses: [], same_day_other_products: [],
      };
      return HttpResponse.json(out);
    };
    opened = await openPen("Deworming", 1, 2);
    const first = await review(opened.user, opened.dialog);
    await opened.user.click(await within(opened.dialog).findByTestId("medicine-leave-out-12"));
    await waitFor(() => expect(first).toBeEnabled());
    await opened.user.click(first);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ expected_animal_ids: [11, 13] });
    await review(opened.user, opened.dialog);
    await waitFor(() => expect(lastCheck()).toMatchObject({ animal_ids: [14] }));
    expect(within(opened.dialog).getByTestId("medicine-left-out")).toHaveTextContent(
      EN("health.medicine.leftOutList", { tags: "MK-12" }),
    );
  });

  it("keeps an omission through an untick and re-tick of its medicine (M-F41)", async () => {
    const { user, dialog } = await openPen("Deworming", 1, 2);
    await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-2"));
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    const button = await review(user, dialog);
    expect(await within(dialog).findByTestId("medicine-given-editor")).toHaveAttribute("open");
    expect(within(dialog).getByTestId("medicine-given-11-2")).not.toBeChecked();
    await waitFor(() => expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] }));
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] });
  });

  it("keeps the alternatives on screen when the check refuses the answer, and saves another (M-F42)", async () => {
    check = (body) => {
      const given = (body.alternatives_given ?? []) as string[];
      if (given.includes("oxytetracycline")) {
        return HttpResponse.json(
          {
            detail:
              "A deworming record must give a dewormer, and none of the medicines it names is one: record any other medicine as a treatment or a vitamin",
          },
          { status: 422 },
        );
      }
      return { ...QUIET, alternatives: [["fenbendazole", "oxytetracycline"]] };
    };
    const { user, dialog } = await openOne("Deworming");
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole or Oxytetracycline");
    await user.click(await within(dialog).findByTestId("medicine-alternative-oxytetracycline"));
    expect(await within(dialog).findByTestId("medicine-check-reason")).toHaveTextContent(
      EN("serverErrors.programmeDewormer"),
    );
    expect(within(dialog).getByTestId("medicine-alternative-oxytetracycline")).toBeChecked();
    await user.click(within(dialog).getByTestId("medicine-alternative-oxytetracycline"));
    await user.click(await within(dialog).findByTestId("medicine-alternative-fenbendazole"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ alternatives_given: ["fenbendazole"] }));
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ alternatives_given: ["fenbendazole"] });
  });

  it("keeps a pen's omission while a medicine is unpicked for one goat (M-F44)", async () => {
    const { user, dialog } = await openPen("Deworming", 1, 2, 3);
    await review(user, dialog);
    await user.click(await within(dialog).findByTestId("medicine-given-11-2"));
    await waitFor(() => expect(lastCheck()).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] }));
    await user.click(within(dialog).getByRole("radio", { name: "Single animal" }));
    await user.click(within(dialog).getByTestId("medicine-product-3"));
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    const button = await review(user, dialog);
    await waitFor(() =>
      expect(lastCheck()).toMatchObject({ product_ids: [1, 2], omitted_products: [{ animal_id: 11, product_id: 2 }] }),
    );
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ omitted_products: [{ animal_id: 11, product_id: 2 }] });
  });

  it("never loops on held-back answers after a pen session (M-F45)", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const { user, dialog } = await openPen("Deworming", 1, 2);
      await review(user, dialog);
      await user.click(await within(dialog).findByTestId("medicine-given-11-2"));
      await user.type(within(dialog).getByTestId("medicine-course-days"), "3");
      await user.click(within(dialog).getByRole("radio", { name: "Single animal" }));
      await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
      await chooseEventType(user, dialog, "Vaccination");
      await waitFor(() => expect(lastCheck()).toMatchObject({ type: "VACCINE", scope: "animal" }));
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(
        errors.mock.calls.some((call) => String(call[0]).includes("Maximum update depth")),
      ).toBe(false);
    } finally {
      errors.mockRestore();
    }
  });

  it("refuses a banned word in a picked record's target without a tick, until it is rewritten (M-F32, M-F39)", async () => {
    check = (body) =>
      /pen: strep/i.test(String(body.disease_target ?? "")) || /pen strep/i.test(String(body.product_name ?? ""))
        ? { ...QUIET, prohibited: ["streptomycin"] }
        : QUIET;
    const { user, dialog } = await openOne("Treatment");
    await user.click(await within(dialog).findByTestId("medicine-product-7"));
    const target = within(dialog).getByLabelText("Disease target");
    await user.type(target, "Kid pen: strep");
    const box = await within(dialog).findByTestId("medicine-prohibited");
    expect(within(box).getAllByRole("listitem")).toHaveLength(3);
    expect(within(box).getByTestId("medicine-prohibited-misread")).toBeInTheDocument();
    expect(within(box).getByTestId("medicine-prohibited-own-record")).toBeInTheDocument();
    expect(within(box).queryByTestId("medicine-prohibited-given")).not.toBeInTheDocument();
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.clear(target);
    await user.type(target, "Abscess");
    await waitFor(() => expect(within(dialog).queryByTestId("medicine-prohibited")).not.toBeInTheDocument());
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("prohibited_already_given");
    cleanup();
    // A typed banned name with no target: no misread hint.
    const opened = await openOne("Treatment");
    await opened.user.type(within(opened.dialog).getByLabelText("Product name"), "Pen Strep");
    expect(await within(opened.dialog).findByTestId("medicine-prohibited")).toBeInTheDocument();
    expect(within(opened.dialog).queryByTestId("medicine-prohibited-misread")).not.toBeInTheDocument();
  });

  it("shows no editor on a pen vaccination of two vaccines: every goat gets every vaccine (M-F19)", async () => {
    const { user, dialog } = await openPen("Vaccination", 20, 21);
    await review(user, dialog);
    expect(await within(dialog).findByTestId("medicine-vaccine-every-goat")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("medicine-given-editor")).not.toBeInTheDocument();
  });
});

export type { MedicineCautionOut };
