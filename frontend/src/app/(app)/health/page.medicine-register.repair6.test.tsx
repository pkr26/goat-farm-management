/**
 * Health form, medicine register: verification round 6 repair (convergence).
 *
 * The record form never shows a medicine answer for inputs other than the
 * ones on the form: no dose, strength, 'Not for sale until' date, mark or
 * caution of the record as it was before a change. While a changed record is
 * checked the panel says so ('Checking the medicine…') and shows none of the
 * earlier answer; a failed check shows its failed line and none of it.
 *
 * Pinned for one goat, a pen and a duty-linked record (the tablet's 'Record
 * a treatment' link opens this same form, returning to /worker), in English
 * and Telugu, for a change of the medicine, its strength, the route, the
 * date, the dose day and the course, a drug or a goat left out; and: a return
 * to earlier inputs, and the same record after a save, are checked afresh
 * (no cached answer, under the app's own 15-second freshness), a re-read
 * after a refused save shows the checking line, the product picker says the
 * farm's list is loading or did not load (never that it is empty), and the
 * ET-repeat and drench-gap notes are never read from an earlier answer.
 */

import { QueryClient } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  HealthBulkTargetPreviewOut,
  MedicineCheckOut,
  MedicineDoseOut,
  MedicineProductOut,
  ScheduleTemplateOut,
  TaskOut,
} from "@/api/generated/models";
import { setActiveLanguage } from "@/lib/active-language";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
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
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const TODAY = farmToday();
const DAYS_AGO = (days: number) => addDays(TODAY, -days);

const TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 3, name: "Deworming", timing_note: "When the worm check says so", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 1, name: "PPR", timing_note: "Every 3 years", event_type: "VACCINE",
    next_due_short_gap_days: 30, booster_round: false,
  },
];

const ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "MALE_KIDS",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
  // A doe of 3 years: no albendazole for her.
  {
    id: 7, tag_number: "G-007", name: "Ganga", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
];

function product(id: number, name: string, substance: string, mgPerMl: number, holdDays: number): MedicineProductOut {
  return {
    id,
    name,
    kind: "MEDICINE",
    route: "ORAL",
    ingredients: [{ substance: substance as never, mg_per_ml: mgPerMl }],
    programmes: [],
    archived: false,
    substances: [substance],
    classes: [],
    hold: { days: holdDays, rule: "TABLE", source_substance: substance },
    label_longest_exceeds_hold: false,
  };
}

// The goat weighs 22.4 kg: fenbendazole 224 mg (11.2 ml of 20 mg/ml),
// closantel 224 mg (4.5 ml of 50 mg/ml), levamisole 268.8 mg (17.9 ml of the
// kids' 1.5%, 8.9 ml of the 3%).
const FEN = product(1, "Fenbendazole 2%", "fenbendazole", 20, 16);
const CLO = product(2, "Closantel 5%", "closantel", 50, 56);
const LEV_KIDS = product(21, "Levamisole 1.5% kids", "levamisole", 15, 4);
const LEV_ADULT = product(22, "Levamisole 3%", "levamisole", 30, 4);
const ALB = product(8, "Albendazole 2.5%", "albendazole", 25, 10);
const ML: Record<number, number> = { 1: 11.2, 2: 4.5, 21: 17.9, 22: 8.9 };
const MG: Record<number, number> = { 1: 224, 2: 224, 21: 268.8, 22: 268.8 };
const HOLD: Record<number, number> = { 1: 16, 2: 56, 21: 4, 22: 4, 8: 10 };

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

const DEWORM_DUTY: TaskOut = {
  id: 21,
  title: "Deworm: G-003",
  title_key: null,
  title_args: {},
  due_date: TODAY,
  status: "PENDING",
  category: "DEWORMING",
  auto_generated: true,
  animal_id: 3,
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
};

function doseLine(animalId: number, productId: number): MedicineDoseOut {
  const item = [FEN, CLO, LEV_KIDS, LEV_ADULT, ALB].find((candidate) => candidate.id === productId)!;
  return {
    animal_id: animalId,
    product_id: productId,
    substance: item.substances![0]!,
    weight_kg: 22.4,
    weight_date: TODAY,
    band_kg: null,
    mg: MG[productId] ?? null,
    ml: ML[productId] ?? null,
    own_weight: false,
    dilute: false,
    note: null,
  };
}

/** The server's answer for a body, as the record would apply it: each goat's
 *  doses by mouth (none for another route), the longest hold counted from
 *  the course's last dose day (the dose day, or the record's date), and a
 *  closantel mark for MK-11 on a pen record that gives it to her. */
function answerFor(body: Body): MedicineCheckOut {
  const picks = (body.product_ids ?? []) as number[];
  const ids = (body.animal_ids ?? []) as number[];
  const omitted = (body.omitted_products ?? []) as { animal_id: number; product_id: number }[];
  const route = String(body.route ?? "");
  const day = String(body.dosed_on ?? body.date ?? TODAY);
  const course = Number(body.course_days ?? 1);
  const given = (id: number) =>
    picks.filter((pick) => !omitted.some((pair) => pair.animal_id === id && pair.product_id === pick));
  const days = Math.max(0, ...picks.map((pick) => HOLD[pick] ?? 0));
  const until = days ? addDays(addDays(day, course - 1), days) : null;
  return {
    ...QUIET,
    dose_day_matters: typeof body.date === "string" && body.date < TODAY,
    withdrawal: days && until ? { days, rule: "TABLE", until, course_days: course } : null,
    effective_until: until,
    doses: route === "" || route === "ORAL" ? ids.flatMap((id) => given(id).map((pick) => doseLine(id, pick))) : [],
    cautions:
      body.scope === "animal"
        ? ids
            .filter((id) => id === 7 && given(id).includes(8))
            .map((id) => ({
              kind: "ALBENDAZOLE_FEMALE",
              animal_id: id,
              animal_tag: "G-007",
              requires_ack: true,
              params: {},
            }))
        : ids
            .filter((id) => id === 11 && given(id).includes(2))
            .map((id) => ({
              kind: "SALICYLANILIDE_REPEAT",
              animal_id: id,
              animal_tag: `MK-${id}`,
              requires_ack: true,
              params: { date: DAYS_AGO(10) },
            })),
  };
}

/** The panel's sale hold, as it reads for a date. */
const holdLine = (until: string) => EN("health.medicine.holdUntil", { date: formatDate(until) });

/** Everything the panel renders from a check's answer. */
const ANSWER_TEST_IDS = [
  "medicine-hold",
  "medicine-doses",
  "medicine-dose-strengths",
  "medicine-cautions",
  "medicine-pairs",
  "medicine-notes",
  "medicine-manure",
  "medicine-acaricide",
  "medicine-fmd",
];

/** The panel says it is checking, and nothing of an answer is on screen:
 *  in particular none of ``stale`` (an earlier answer's ml, hold or mark). */
function expectChecking(dialog: HTMLElement, stale: (string | RegExp)[], loading = EN("health.medicine.loading")) {
  const panel = within(dialog).getByTestId("medicine-panel");
  expect(within(panel).getByTestId("medicine-check-loading")).toHaveTextContent(loading);
  for (const id of ANSWER_TEST_IDS) expect(within(panel).queryByTestId(id), id).not.toBeInTheDocument();
  for (const text of stale) expect(dialog).not.toHaveTextContent(text);
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

/** The app's own query settings (providers.tsx): answers stay fresh for 15 s. */
function appQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false, staleTime: 15_000 },
      mutations: { retry: false },
    },
  });
}

describe("HealthPage, medicine register (round 6 repair): an answer only for the record as it stands", { timeout: 30_000 }, () => {
  let recordBodies: Body[];
  let checkBodies: Body[];
  let check: (body: Body) => MedicineCheckOut | Response;
  let record: (body: Body) => Response | undefined;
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
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    check = answerFor;
    record = () => undefined;
    gate = null;
    release = () => {};
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [DEWORM_DUTY], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", ({ params }) =>
        String(params.taskId) === String(DEWORM_DUTY.id)
          ? HttpResponse.json(DEWORM_DUTY)
          : new HttpResponse(null, { status: 404 })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 })),
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/events/drench-gap-check", () =>
        HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [FEN, CLO, LEV_KIDS, LEV_ADULT, ALB],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        if (gate !== null) await gate;
        const answer = check(body);
        return answer instanceof Response ? answer : HttpResponse.json(answer);
      }),
      http.post("/api/health/events/preview", () => {
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null,
          target_animal_ids: PEN,
          target_animals: PEN.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: PEN.map(() => 9),
          target_count: PEN.length, max_targets: 250,
          has_more: false, matching_count: null, already_recorded_count: 0,
          recent_doses: [], same_day_other_products: [],
        };
        return HttpResponse.json(preview);
      }),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const custom = record(body);
        if (custom !== undefined) return custom;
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

  const lastCheck = () => checkBodies.at(-1) ?? {};

  async function openOne(client?: QueryClient, animal: RegExp = /G-003/) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />, client);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Deworming");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), animal);
    return { user, dialog };
  }

  /** Switch the picked medicine: untick one, tick the other. */
  async function switchPick(user: User, dialog: HTMLElement, from: number, to: number) {
    await user.click(within(dialog).getByTestId(`medicine-product-${from}`));
    await user.click(within(dialog).getByTestId(`medicine-product-${to}`));
  }

  function setDate(dialog: HTMLElement, iso: string) {
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: iso } });
  }

  /** One change of the record with its check held: from the change until the
   *  answer for the record as it stands arrives, the panel says it is
   *  checking and shows none of ``stale``; then ``after`` holds. */
  async function changeHeld(
    dialog: HTMLElement,
    change: () => Promise<unknown> | void,
    sent: Body,
    stale: (string | RegExp)[],
    after: () => Promise<unknown>,
  ) {
    holdChecks();
    await change();
    expectChecking(dialog, stale);
    await waitFor(() => expect(lastCheck()).toMatchObject(sent));
    expectChecking(dialog, stale);
    release();
    await after();
  }

  const routeSelect = (dialog: HTMLElement) => within(dialog).getByRole("combobox", { name: "Route" });

  // -------------------------------------------------------------------------
  // One goat: each input the answer depends on
  // -------------------------------------------------------------------------
  it("shows nothing of the last medicine's ml or hold while another medicine is checked", async () => {
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("11.2 ml");

    holdChecks();
    await switchPick(user, dialog, 1, 2);
    // At once, and with the new medicine's check sent and unanswered.
    expectChecking(dialog, [/11\.2 ml/, holdLine(addDays(TODAY, 16))]);
    await waitFor(() => expect(lastCheck().product_ids).toEqual([2]));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expectChecking(dialog, [/11\.2 ml/, holdLine(addDays(TODAY, 16))]);

    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 56)));
    expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("4.5 ml");
    expect(within(dialog).queryByTestId("medicine-check-loading")).not.toBeInTheDocument();
  });

  it("shows neither the last strength's ml nor its strength line while another strength is checked", async () => {
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-21"));
    await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("17.9 ml"));
    expect(within(dialog).getByTestId("medicine-dose-strength-21")).toBeInTheDocument();

    holdChecks();
    await switchPick(user, dialog, 21, 22);
    await waitFor(() => expect(lastCheck().product_ids).toEqual([22]));
    // 17.9 ml of the 3% is 537 mg: twice the most a 22.4 kg goat may have.
    expectChecking(dialog, [/17\.9 ml/]);
    expect(within(dialog).queryByTestId("medicine-dose-strength-21")).not.toBeInTheDocument();

    release();
    await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("8.9 ml"));
    expect(within(dialog).getByTestId("medicine-dose-strength-22")).toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/17\.9 ml/);
  });

  it("shows nothing of the by-mouth answer while another route is checked", async () => {
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-21"));
    await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("17.9 ml"));

    holdChecks();
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Route" }), "IM (intramuscular)");
    await waitFor(() => expect(lastCheck().route).toBe("IM"));
    expectChecking(dialog, [/17\.9 ml/, holdLine(addDays(TODAY, 4))]);

    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 4)));
    // An injection shows no ml by mouth.
    expect(within(dialog).queryByTestId("medicine-doses")).not.toBeInTheDocument();
  });

  it("shows nothing of the last date's or dose day's hold while the changed record is checked", async () => {
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));

    // The date.
    holdChecks();
    setDate(dialog, DAYS_AGO(3));
    expectChecking(dialog, [holdLine(addDays(TODAY, 16))]);
    await waitFor(() => expect(lastCheck().date).toBe(DAYS_AGO(3)));
    expectChecking(dialog, [holdLine(addDays(TODAY, 16))]);
    release();
    await within(dialog).findByText(holdLine(addDays(DAYS_AGO(3), 16)));

    // The dose day: given today, not on the record's date.
    holdChecks();
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(lastCheck().dosed_on).toBe(TODAY));
    expectChecking(dialog, [holdLine(addDays(DAYS_AGO(3), 16)), /11\.2 ml/]);
    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
  });

  it("shows nothing of the one-dose answer while a course is checked", async () => {
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));

    holdChecks();
    await user.type(within(dialog).getByTestId("medicine-course-days"), "3");
    await waitFor(() => expect(lastCheck().course_days).toBe(3));
    expectChecking(dialog, [holdLine(addDays(TODAY, 16)), /11\.2 ml/]);
    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 2 + 16)));
  });

  it("never shows a doe's 'no mark' answer as albendazole's while albendazole is checked", async () => {
    const { user, dialog } = await openOne(undefined, /G-007/);
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    expect(within(dialog).queryByTestId("medicine-cautions")).not.toBeInTheDocument();

    holdChecks();
    await switchPick(user, dialog, 1, 8);
    await waitFor(() => expect(lastCheck().product_ids).toEqual([8]));
    // Fenbendazole's answer (no mark, its hold, its ml) is not albendazole's.
    expectChecking(dialog, [holdLine(addDays(TODAY, 16)), /11\.2 ml/]);
    release();
    expect(await within(dialog).findByTestId("medicine-caution-ALBENDAZOLE_FEMALE-7")).toBeInTheDocument();
    await within(dialog).findByText(holdLine(addDays(TODAY, 10)));
  });

  it("shows the failed line, and nothing of the last answer, when the changed record's check fails", async () => {
    check = (body) =>
      ((body.product_ids ?? []) as number[]).includes(2)
        ? HttpResponse.json({ detail: "boom" }, { status: 500 })
        : answerFor(body);
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    await switchPick(user, dialog, 1, 2);
    expect(await within(dialog).findByTestId("medicine-check-failed")).toHaveTextContent(
      EN("health.medicine.failed"),
    );
    const panel = within(dialog).getByTestId("medicine-panel");
    for (const id of ANSWER_TEST_IDS) expect(within(panel).queryByTestId(id), id).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/11\.2 ml/);
    expect(dialog).not.toHaveTextContent(holdLine(addDays(TODAY, 16)));
  });

  it("says the farm's list is loading, or did not load, never that it is empty", async () => {
    // The farm's list is held, then fails (the tablet lost its signal).
    let releaseList: () => void = () => {};
    const listGate = new Promise<void>((resolve) => {
      releaseList = resolve;
    });
    server.use(
      http.get("/api/health/medicines", async () => {
        await listGate;
        return HttpResponse.error();
      }),
    );
    try {
      const { dialog } = await openOne();
      expect(await within(dialog).findByTestId("medicine-picker-loading")).toHaveTextContent(EN("common.loading"));
      expect(within(dialog).queryByTestId("medicine-picker-empty")).not.toBeInTheDocument();
      releaseList();
      expect(await within(dialog).findByTestId("medicine-picker-failed")).toHaveTextContent(
        EN("medicines.loadFailed"),
      );
      expect(within(dialog).queryByTestId("medicine-picker-empty")).not.toBeInTheDocument();
    } finally {
      releaseList();
    }
  });

  // -------------------------------------------------------------------------
  // No cached answer
  // -------------------------------------------------------------------------
  it("checks a return to an earlier medicine afresh, never from its earlier answer", async () => {
    const { user, dialog } = await openOne(appQueryClient());
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    await switchPick(user, dialog, 1, 2);
    await within(dialog).findByText(holdLine(addDays(TODAY, 56)));

    holdChecks();
    const before = checkBodies.length;
    await switchPick(user, dialog, 2, 1);
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), holdLine(addDays(TODAY, 16)), /4\.5 ml/, /11\.2 ml/]);
    // A new check is asked for, though fenbendazole's answer is seconds old.
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(before));
    expect(lastCheck().product_ids).toEqual([1]);
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), holdLine(addDays(TODAY, 16)), /11\.2 ml/]);
    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
  });

  it("checks the same record afresh after a save, never from the answer before it", async () => {
    const client = appQueryClient();
    const { user, dialog } = await openOne(client);
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    const save = within(dialog).getByRole("button", { name: "Save event" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The same goat and medicine again, seconds later: the goat now has the
    // dose just saved, so the earlier answer is not this record's.
    holdChecks();
    const before = checkBodies.length;
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const again = await screen.findByRole("dialog");
    await chooseEventType(user, again, "Deworming");
    await pickOption(user, within(again).getByRole("button", { name: "Animal *" }), /G-003/);
    await user.click(await within(again).findByTestId("medicine-product-1"));
    expectChecking(again, [holdLine(addDays(TODAY, 16)), /11\.2 ml/]);
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(before));
    expectChecking(again, [holdLine(addDays(TODAY, 16)), /11\.2 ml/]);
    release();
    await within(again).findByText(holdLine(addDays(TODAY, 16)));
  });

  it("shows the checking line, not the refused answer, while the check is read again after a refused save", async () => {
    let refused = false;
    record = () => {
      refused = true;
      return HttpResponse.json(
        {
          detail:
            "Medicine cautions for: G-003 (SALICYLANILIDE_REPEAT). Leave the medicine out for these " +
            "animals, leave them out of the record, or confirm each one (medicine_cautions_acknowledged)",
          code: "LIFECYCLE_CONFLICT",
          reason: "MEDICINE_CAUTION",
          params: { tags: ["G-003"], kinds: ["SALICYLANILIDE_REPEAT"], more: 0 },
        },
        { status: 409 },
      );
    };
    // Under its locks the server found a closantel dose recorded meanwhile.
    check = (body) =>
      refused
        ? {
            ...answerFor(body),
            cautions: [
              {
                kind: "SALICYLANILIDE_REPEAT",
                animal_id: 3,
                animal_tag: "G-003",
                requires_ack: true,
                params: { date: TODAY },
              },
            ],
          }
        : answerFor(body);
    const { user, dialog } = await openOne();
    await user.click(await within(dialog).findByTestId("medicine-product-2"));
    await within(dialog).findByText(holdLine(addDays(TODAY, 56)));
    const save = within(dialog).getByRole("button", { name: "Save event" });
    await waitFor(() => expect(save).toBeEnabled());

    holdChecks();
    const before = checkBodies.length;
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(before));
    // The answer the server just refused is not shown as the record's.
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), /4\.5 ml/]);
    release();
    expect(await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-3")).toBeInTheDocument();
  });

  // -------------------------------------------------------------------------
  // A pen
  // -------------------------------------------------------------------------
  it("shows none of a pen's marks, doses or hold while a drug, a goat or a course left out is checked", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    for (const id of [1, 2]) await user.click(await within(dialog).findByTestId(`medicine-product-${id}`));
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 3 animals" });
    const mark = await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    await within(dialog).findByText(holdLine(addDays(TODAY, 56)));
    const doses = () => within(dialog).getByTestId("medicine-doses");
    expect(doses()).toHaveTextContent("MK-11: Closantel");

    // MK-11 got the fenbendazole only.
    holdChecks();
    await user.click(within(mark).getByTestId("medicine-omit-11"));
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), /MK-11: Closantel/]);
    expect(within(dialog).queryByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(lastCheck().omitted_products).toEqual([{ animal_id: 11, product_id: 2 }]),
    );
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), /MK-11: Closantel/]);
    release();
    await waitFor(() => expect(doses()).toHaveTextContent("MK-12: Closantel"));
    expect(doses()).not.toHaveTextContent("MK-11: Closantel");
    expect(within(dialog).queryByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11")).not.toBeInTheDocument();

    // MK-12 leaves the record.
    holdChecks();
    await user.click(within(dialog).getByTestId("medicine-given-leave-out-12"));
    expectChecking(dialog, [/MK-12: Closantel/, holdLine(addDays(TODAY, 56))]);
    await waitFor(() => expect(lastCheck().animal_ids).toEqual([11, 13]));
    expectChecking(dialog, [/MK-12: Closantel/, holdLine(addDays(TODAY, 56))]);
    release();
    await waitFor(() => expect(doses()).toHaveTextContent("MK-13: Closantel"));
    expect(doses()).not.toHaveTextContent("MK-12");

    // A three-day course.
    holdChecks();
    await user.type(within(dialog).getByTestId("medicine-course-days"), "3");
    await waitFor(() => expect(lastCheck().course_days).toBe(3));
    expectChecking(dialog, [holdLine(addDays(TODAY, 56)), /MK-13: Closantel/]);
    release();
    await within(dialog).findByText(holdLine(addDays(TODAY, 2 + 56)));
  });

  it("shows none of a pen's answer while its route or dose day is checked, and clears it with the medicine, strength or date", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    for (const id of [1, 2]) await user.click(await within(dialog).findByTestId(`medicine-product-${id}`));
    const reviewPen = async () => {
      await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
      await within(dialog).findByRole("button", { name: "Confirm for 3 animals" });
    };
    const doses = () => within(dialog).getByTestId("medicine-doses");
    await reviewPen();
    await waitFor(() => expect(doses()).toHaveTextContent("MK-11: Closantel"));

    // The route: an injection shows no ml by mouth.
    await changeHeld(
      dialog,
      () => pickOption(user, routeSelect(dialog), "IM (intramuscular)"),
      { route: "IM", animal_ids: PEN },
      [/MK-11: Closantel/, holdLine(addDays(TODAY, 56))],
      async () => {
        await within(dialog).findByText(holdLine(addDays(TODAY, 56)));
        expect(within(dialog).queryByTestId("medicine-doses")).not.toBeInTheDocument();
      },
    );
    await changeHeld(
      dialog,
      () => pickOption(user, routeSelect(dialog), "Oral"),
      { route: "ORAL", animal_ids: PEN },
      [holdLine(addDays(TODAY, 56))],
      () => waitFor(() => expect(doses()).toHaveTextContent("MK-11: Closantel")),
    );

    // The medicine: the review is cleared, and nothing of its answer stays.
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    await within(dialog).findByRole("button", { name: "Review target animals" });
    expect(within(dialog).queryByTestId("medicine-panel")).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/MK-11: Closantel/);
    expect(dialog).not.toHaveTextContent(holdLine(addDays(TODAY, 56)));

    // The strength: the kids' levamisole, then the 3%: cleared again.
    await user.click(within(dialog).getByTestId("medicine-product-21"));
    await reviewPen();
    await waitFor(() => expect(doses()).toHaveTextContent("17.9 ml"));
    await switchPick(user, dialog, 21, 22);
    await within(dialog).findByRole("button", { name: "Review target animals" });
    expect(within(dialog).queryByTestId("medicine-panel")).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/17\.9 ml/);

    // The date: cleared, and the next review is checked for the new date.
    await reviewPen();
    await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
    setDate(dialog, DAYS_AGO(3));
    await within(dialog).findByRole("button", { name: "Review target animals" });
    expect(within(dialog).queryByTestId("medicine-panel")).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(holdLine(addDays(TODAY, 16)));
    await reviewPen();
    await within(dialog).findByText(holdLine(addDays(DAYS_AGO(3), 16)));

    // The dose day: given today, not on the record's date.
    await changeHeld(
      dialog,
      () => user.click(within(dialog).getByTestId("medicine-dose-day-today")),
      { dosed_on: TODAY, animal_ids: PEN },
      [holdLine(addDays(DAYS_AGO(3), 16)), /8\.9 ml/],
      () => within(dialog).findByText(holdLine(addDays(TODAY, 16))),
    );
  });

  // -------------------------------------------------------------------------
  // A duty-linked record (the tablet's link opens this form), en and te
  // -------------------------------------------------------------------------
  it("shows nothing stale on a duty's record opened from the tablet: strength, medicine, route, date, dose day, course", async () => {
    window.history.replaceState({}, "", `/health?task_id=${DEWORM_DUTY.id}&animal_id=3&returnTo=%2Fworker`);
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Deworming"));
    await user.click(await within(dialog).findByTestId("medicine-product-21"));
    const doses = () => within(dialog).getByTestId("medicine-doses");
    await waitFor(() => expect(doses()).toHaveTextContent("17.9 ml"));
    expect(lastCheck()).toMatchObject({ task_id: DEWORM_DUTY.id, animal_ids: [3] });
    const duty = { task_id: DEWORM_DUTY.id, animal_ids: [3] };

    // The strength.
    await changeHeld(dialog, () => switchPick(user, dialog, 21, 22), { ...duty, product_ids: [22] }, [/17\.9 ml/], () =>
      waitFor(() => expect(doses()).toHaveTextContent("8.9 ml")),
    );
    // The medicine.
    await changeHeld(
      dialog,
      () => switchPick(user, dialog, 22, 1),
      { ...duty, product_ids: [1] },
      [/8\.9 ml/, holdLine(addDays(TODAY, 4))],
      () => within(dialog).findByText(holdLine(addDays(TODAY, 16))),
    );
    expect(doses()).toHaveTextContent("11.2 ml");
    // The route, there and back.
    await changeHeld(
      dialog,
      () => pickOption(user, routeSelect(dialog), "IM (intramuscular)"),
      { ...duty, route: "IM" },
      [/11\.2 ml/, holdLine(addDays(TODAY, 16))],
      async () => {
        await within(dialog).findByText(holdLine(addDays(TODAY, 16)));
        expect(within(dialog).queryByTestId("medicine-doses")).not.toBeInTheDocument();
      },
    );
    await changeHeld(
      dialog,
      () => pickOption(user, routeSelect(dialog), "Oral"),
      { ...duty, route: "ORAL" },
      [holdLine(addDays(TODAY, 16))],
      () => waitFor(() => expect(doses()).toHaveTextContent("11.2 ml")),
    );
    // The date.
    await changeHeld(
      dialog,
      () => setDate(dialog, DAYS_AGO(3)),
      { ...duty, date: DAYS_AGO(3) },
      [holdLine(addDays(TODAY, 16)), /11\.2 ml/],
      () => within(dialog).findByText(holdLine(addDays(DAYS_AGO(3), 16))),
    );
    // The dose day.
    await changeHeld(
      dialog,
      () => user.click(within(dialog).getByTestId("medicine-dose-day-today")),
      { ...duty, dosed_on: TODAY },
      [holdLine(addDays(DAYS_AGO(3), 16)), /11\.2 ml/],
      () => within(dialog).findByText(holdLine(addDays(TODAY, 16))),
    );
    // The course.
    await changeHeld(
      dialog,
      () => user.type(within(dialog).getByTestId("medicine-course-days"), "3"),
      { ...duty, course_days: 3 },
      [holdLine(addDays(TODAY, 16)), /11\.2 ml/],
      () => within(dialog).findByText(holdLine(addDays(TODAY, 2 + 16))),
    );
  });

  it("says it is checking in Telugu, with nothing of the last strength's ml", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", `/health?task_id=${DEWORM_DUTY.id}&animal_id=3&returnTo=%2Fworker`);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(await within(dialog).findByTestId("medicine-product-21"));
    await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("17.9"));

    holdChecks();
    await switchPick(user, dialog, 21, 22);
    await waitFor(() => expect(lastCheck().product_ids).toEqual([22]));
    expectChecking(dialog, [/17\.9/], TE("health.medicine.loading"));
    release();
    await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("8.9"));
    expect(dialog).not.toHaveTextContent(/17\.9/);
  });
});

describe("HealthPage (round 6 repair): the ET-repeat and drench-gap notes are never an earlier answer", { timeout: 30_000 }, () => {
  let etGate: Promise<void> | null;
  let etRelease: () => void;
  let etAsked: URLSearchParams[];
  let gapAsked: URLSearchParams[];

  function holdPreChecks() {
    etGate = new Promise((resolve) => {
      etRelease = () => {
        etGate = null;
        resolve();
      };
    });
  }

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    etGate = null;
    etRelease = () => {};
    etAsked = [];
    gapAsked = [];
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
      // G-003 had ET five days ago, and a PPR dose three days ago.
      http.get("/api/health/events/et-repeat-check", async ({ request }) => {
        const params = new URL(request.url).searchParams;
        etAsked.push(params);
        if (etGate !== null) await etGate;
        return HttpResponse.json(
          /clostri/i.test(params.get("product_name") ?? "")
            ? { gives_et: true, recent_et_doses: [{ animal_id: 3, animal_tag: "G-003", date: DAYS_AGO(5) }] }
            : { gives_et: false, recent_et_doses: [] },
        );
      }),
      http.get("/api/health/events/drench-gap-check", async ({ request }) => {
        const params = new URL(request.url).searchParams;
        gapAsked.push(params);
        if (etGate !== null) await etGate;
        return HttpResponse.json(
          /fenbend/i.test(params.get("product_name") ?? "")
            ? {
                applies: true,
                drench_vaccine_gaps: [
                  { animal_id: 3, animal_tag: "G-003", date: DAYS_AGO(3), kind: "VACCINE", name: "PPR" },
                ],
              }
            : { applies: true, drench_vaccine_gaps: [] },
        );
      }),
    );
  });

  afterEach(() => {
    etRelease();
    window.history.replaceState({}, "", "/health");
  });

  async function openOne(type: string) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />, appQueryClient());
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, type);
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    return { user, dialog };
  }

  async function retype(user: User, dialog: HTMLElement, text: string) {
    const name = within(dialog).getByLabelText("Product name");
    await user.clear(name);
    await user.type(name, text);
  }

  it("reads the ET-repeat check afresh on a return to an earlier vaccine", async () => {
    const { user, dialog } = await openOne("Vaccination");
    await retype(user, dialog, "Clostrivax");
    expect(await within(dialog).findByTestId("health-et-check-3", {}, { timeout: 3000 })).toBeInTheDocument();
    await retype(user, dialog, "Raksha PPR");
    await waitFor(() => expect(within(dialog).queryByTestId("health-et-check-3")).not.toBeInTheDocument());
    await waitFor(() => expect(etAsked.at(-1)?.get("product_name")).toBe("Raksha PPR"));

    holdPreChecks();
    const before = etAsked.length;
    await retype(user, dialog, "Clostrivax");
    await waitFor(() => expect(etAsked.length).toBeGreaterThan(before), { timeout: 3000 });
    expect(etAsked.at(-1)?.get("product_name")).toBe("Clostrivax");
    expect(within(dialog).queryByTestId("health-et-check-3")).not.toBeInTheDocument();
    etRelease();
    expect(await within(dialog).findByTestId("health-et-check-3")).toBeInTheDocument();
  });

  it("reads the drench-gap check afresh on a return to an earlier drench", async () => {
    const { user, dialog } = await openOne("Deworming");
    await retype(user, dialog, "Fenbendazole");
    expect(await within(dialog).findByTestId("health-drench-gap-animal", {}, { timeout: 3000 })).toBeInTheDocument();
    await retype(user, dialog, "Levamisole");
    await waitFor(() => expect(within(dialog).queryByTestId("health-drench-gap-animal")).not.toBeInTheDocument());
    await waitFor(() => expect(gapAsked.at(-1)?.get("product_name")).toBe("Levamisole"));

    holdPreChecks();
    const before = gapAsked.length;
    await retype(user, dialog, "Fenbendazole");
    await waitFor(() => expect(gapAsked.length).toBeGreaterThan(before), { timeout: 3000 });
    expect(gapAsked.at(-1)?.get("product_name")).toBe("Fenbendazole");
    expect(within(dialog).queryByTestId("health-drench-gap-animal")).not.toBeInTheDocument();
    etRelease();
    expect(await within(dialog).findByTestId("health-drench-gap-animal")).toBeInTheDocument();
  });
});
