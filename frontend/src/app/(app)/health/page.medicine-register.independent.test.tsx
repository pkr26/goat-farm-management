/**
 * Health form, medicine register: the independent tester's cases
 * (medicine-register, verification round 1).
 *
 * An answer the crew gave on the medicine panel must not outlive the control
 * that gave it. When the panel stops showing a control (the 'No medicine was
 * given' tick once a product is named, the 'It was already given' tick once
 * the name no longer names a banned drug, the picker's medicines once the
 * record becomes a vaccination), the write must not carry the hidden answer:
 * the server refuses such a record (422), and the crew can no longer see what
 * to undo, so the only way left to save is to remove the medicine's name.
 *
 * Also: the quarantine liver-tonic duty's 'Record a treatment' link opens the
 * vitamin record for its batch.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  HealthBulkTargetPreviewOut,
  MedicineCheckOut,
  MedicineProductOut,
  ScheduleTemplateOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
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

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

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
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
];

const PANACUR: MedicineProductOut = {
  id: 1,
  name: "Panacur 2.5%",
  kind: "MEDICINE",
  route: "ORAL",
  ingredients: [{ substance: "fenbendazole", mg_per_ml: 25 }],
  programmes: [],
  archived: false,
  substances: ["fenbendazole"],
  classes: ["BENZIMIDAZOLE"],
  hold: { days: 16, rule: "TABLE", source_substance: "fenbendazole" },
  label_longest_exceeds_hold: false,
};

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

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("HealthPage, medicine register: hidden answers never reach the write", () => {
  let recordBodies: Body[];
  let checkBodies: Body[];
  let check: (body: Body) => MedicineCheckOut;

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    check = () => QUIET;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () =>
        HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [PANACUR],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        return HttpResponse.json(check(body));
      }),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = (body.expected_animal_ids ?? [body.animal_id]) as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 900 + id, animal_id: id })), {
          status: 201,
        });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    window.history.replaceState({}, "", "/health");
  });

  async function openDialog(type: string) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, type);
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    return { user, dialog };
  }

  const saveButton = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Save event" });

  it("never sends a hidden 'No medicine was given' once the treatment names a medicine", async () => {
    check = (body) =>
      body.product_name || body.product_ids || body.no_medicine_given
        ? QUIET
        : { ...QUIET, withdrawal: { days: 28, rule: "UNNAMED", until: addDays(farmToday(), 28), course_days: 1 } };
    const { user, dialog } = await openDialog("Treatment");
    await user.click(await within(dialog).findByTestId("medicine-no-medicine"));
    // The crew then names what was given after all.
    await user.type(within(dialog).getByLabelText("Product name"), "Oxytetracycline LA");
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ product_name: "Oxytetracycline LA" }));
    // Either the tick stays on screen to be undone, or it is no longer sent.
    const tick = within(dialog).queryByTestId("medicine-no-medicine");
    if (tick !== null) await user.click(tick);
    else expect(checkBodies.at(-1)).not.toHaveProperty("no_medicine_given");
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ type: "TREATMENT", product_name: "Oxytetracycline LA" });
    expect(recordBodies[0]).not.toHaveProperty("no_medicine_given");
  });

  it("never sends a hidden 'It was already given' once the name no longer names a banned drug", async () => {
    check = (body) =>
      String(body.product_name ?? "").toLowerCase().includes("chloramph")
        ? { ...QUIET, prohibited: ["chloramphenicol"] }
        : QUIET;
    const { user, dialog } = await openDialog("Treatment");
    const name = within(dialog).getByLabelText("Product name");
    await user.type(name, "Chloramphenicol");
    await user.click(await within(dialog).findByTestId("medicine-prohibited-given"));
    // A slip of the pen: the goat was given oxytetracycline.
    await user.clear(name);
    await user.type(name, "Oxytetracycline LA");
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ product_name: "Oxytetracycline LA" }));
    // Either the tick stays on screen to be undone, or it is no longer sent.
    const tick = within(dialog).queryByTestId("medicine-prohibited-given");
    if (tick !== null) await user.click(tick);
    else expect(checkBodies.at(-1)).not.toHaveProperty("prohibited_already_given");
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ product_name: "Oxytetracycline LA" });
    expect(recordBodies[0]).not.toHaveProperty("prohibited_already_given");
  });

  it("never sends a hidden medicine pick on a record changed to a vaccination", async () => {
    const { user, dialog } = await openDialog("Deworming");
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ product_ids: [1] }));
    // The crew meant a vaccination.
    await chooseEventType(user, dialog, "Vaccination");
    // Either the medicine stays on screen to be unticked, or it is dropped:
    // the vaccine's name can then be typed, and the medicine is not sent.
    const pick = within(dialog).queryByTestId("medicine-product-1");
    if (pick !== null) await user.click(pick);
    const name = await within(dialog).findByLabelText("Product name");
    await user.type(name, "Raksha PPR");
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ type: "VACCINE", product_name: "Raksha PPR" });
    expect(recordBodies[0]).not.toHaveProperty("product_ids");
  });

  it("opens the liver-tonic duty's 'Record a treatment' as a vitamin record for its batch", async () => {
    server.use(
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({
          batches: [{ id: 7, active_quarantine_animal_count: 4 }],
          total: 1,
          limit: 50,
          offset: 0,
        })),
    );
    window.history.replaceState({}, "", "/health?create=1&type=VITAMIN&purchase_batch_id=7");
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    // The type is preset to a vitamin, and the scope to the duty's batch.
    await waitFor(() => expect(within(dialog).getByLabelText("Type")).toHaveTextContent(/Vitamin \/ supplement/));
    expect(within(dialog).queryByRole("button", { name: "Animal *" })).not.toBeInTheDocument();
  });
});

// ===========================================================================
// Verification round 2
// ===========================================================================

/**
 * R31 / I24 across hfu-10's sets: a pen treatment saved under an earlier
 * set's date ('Use <date>') and given today is recorded in sets. The crew
 * answers 'When were these doses given?' once; every later set of that
 * handling, saved under the same date, must still carry the dose day, or its
 * hold, Bakrid caution and spacing count from the earlier date.
 */
describe("HealthPage, medicine register (round 2): the dose day across a pen's sets", () => {
  const TODAY = farmToday();
  const EARLIER = addDays(TODAY, -2);
  let recordBodies: Body[];
  let checkBodies: Body[];
  let earlierReviews: number;

  function previewOf(ids: number[], more: boolean, recent: boolean): HealthBulkTargetPreviewOut {
    return {
      scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
      round_component: null,
      target_animal_ids: ids,
      target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
      target_animal_ages_months: ids.map(() => 5),
      target_count: ids.length, max_targets: 250,
      has_more: more, matching_count: null, already_recorded_count: 0,
      recent_doses: recent ? [{ animal_id: 11, date: EARLIER, product_name: "Oxytetracycline LA" }] : [],
      same_day_other_products: [],
    };
  }

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    earlierReviews = 0;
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
          products: [PANACUR],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        // A typed oxytetracycline holds from its dose day: a backdated set's
        // dose day matters, answered or not.
        const day = (body.dosed_on ?? body.date ?? TODAY) as string;
        return HttpResponse.json({
          ...QUIET,
          dose_day_matters: body.date === EARLIER,
          withdrawal: { days: 28, rule: "UNREGISTERED", until: addDays(day, 28), course_days: 1 },
          effective_until: addDays(day, 28),
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const body = (await request.json()) as Body;
        const repeat = body.repeat_check as { date?: string } | undefined;
        if (repeat?.date === EARLIER) {
          earlierReviews += 1;
          // The pen's first set under the earlier date, then the rest.
          return HttpResponse.json(
            earlierReviews === 1 ? previewOf([11, 12], true, false) : previewOf([13], false, false),
          );
        }
        // Reviewed under today's date: goat 11 had the product two days ago.
        return HttpResponse.json(previewOf([11, 12, 13], false, true));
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
    window.history.replaceState({}, "", "/health");
  });

  it("carries 'Today' into every later set saved under the earlier date", { timeout: 30_000 }, async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Oxytetracycline LA");
    const reviewButton = () => within(dialog).getByRole("button", { name: "Review target animals" });
    await user.click(reviewButton());
    await within(dialog).findByRole("button", { name: /^Confirm for \d+ animals?$/ });
    // Finishing the treatment begun two days ago: the set is saved under its date.
    await user.click(within(dialog).getByRole("button", { name: `Use ${formatDate(EARLIER)}` }));
    await user.click(reviewButton());
    const first = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(first).toBeEnabled());
    await user.click(first);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      date: EARLIER, dosed_on: TODAY, expected_animal_ids: [11, 12],
    });
    // The next set of the same handling, under the same date.
    await user.click(reviewButton());
    const second = await within(dialog).findByRole("button", { name: "Confirm for 1 animal" });
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ animal_ids: [13] }));
    await waitFor(() => expect(second).toBeEnabled());
    await user.click(second);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ date: EARLIER, expected_animal_ids: [13] });
    expect(recordBodies[1]).toMatchObject({ dosed_on: TODAY });
  });
});

// ===========================================================================
// Verification round 3
// ===========================================================================

/**
 * Q14 / R17 / I5: a course recorded once, on its first day, with 'Days given'
 * (P2 step 3) is judged by every dose it gives. The form's half of that rule:
 * the course reaches the medicine check (so the server can judge the course's
 * later dose days) and the write, and the save waits for the caution the
 * course raises until it is answered.
 */
describe("HealthPage, medicine register (round 3): a course is judged as its doses", () => {
  let recordBodies: Body[];
  let checkBodies: Body[];

  const COURSE_CAUTION: MedicineCheckOut = {
    ...QUIET,
    cautions: [
      {
        kind: "LEVAMISOLE_LATE_PREGNANCY",
        animal_id: 3,
        animal_tag: "G-003",
        requires_ack: true,
        params: { gestation_day: 100 },
      },
    ],
  };

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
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
          products: [PANACUR],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        // Gestation day 98 today: a 3-day course gives its last dose on day 100.
        return HttpResponse.json(body.course_days === 3 ? COURSE_CAUTION : QUIET);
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
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    window.history.replaceState({}, "", "/health");
  });

  async function openDeworming() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Deworming");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    return { user, dialog };
  }

  it("sends 'Days given' to the check and the write, and waits for the course's caution", async () => {
    const { user, dialog } = await openDeworming();
    await user.type(within(dialog).getByLabelText("Product name"), "Levamisole");
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ product_name: "Levamisole" }));
    expect(checkBodies.at(-1)).not.toHaveProperty("course_days");
    await user.type(within(dialog).getByLabelText("Days given"), "3");
    const caution = await within(dialog).findByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-3");
    expect(caution).toHaveTextContent("Late in pregnancy (day 100): no levamisole.");
    expect(checkBodies.at(-1)).toMatchObject({
      type: "DEWORMING", animal_ids: [3], product_name: "Levamisole", course_days: 3,
    });
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-ack-LEVAMISOLE_LATE_PREGNANCY-3"));
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      type: "DEWORMING",
      animal_id: 3,
      product_name: "Levamisole",
      course_days: 3,
      medicine_cautions_acknowledged: [{ kind: "LEVAMISOLE_LATE_PREGNANCY", animal_id: 3 }],
    });
  });

  it("drops the course's caution once 'Days given' no longer reaches the window", async () => {
    const { user, dialog } = await openDeworming();
    await user.type(within(dialog).getByLabelText("Product name"), "Levamisole");
    const days = within(dialog).getByLabelText("Days given");
    await user.type(days, "3");
    await within(dialog).findByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-3");
    // One dose today, on day 98: nothing to answer.
    await user.clear(days);
    await user.type(days, "1");
    await waitFor(() =>
      expect(within(dialog).queryByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-3")).not.toBeInTheDocument(),
    );
    const save = within(dialog).getByRole("button", { name: "Save event" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ product_name: "Levamisole", course_days: 1 });
    expect(recordBodies[0]).not.toHaveProperty("medicine_cautions_acknowledged");
  });
});

// ===========================================================================
// Verification round 4
// ===========================================================================

/**
 * Q18 / R14 / R20 / R29 with the round-3 repair: a closantel course recorded
 * once with 'Days given' is a repeat of itself, so on a pen every goat still
 * getting closantel is marked, each mark in the course's own words. Each mark
 * takes one of the three answers on the goat's row ('Gave the rest, left
 * closantel out', 'Given anyway', 'Not given: leave out'), and the write
 * carries the course with exactly those answers.
 */
describe("HealthPage, medicine register (round 4): a pen's closantel course", () => {
  const R4_FEN: MedicineProductOut = {
    ...PANACUR,
    id: 1,
    name: "Fenbendazole 2.5%",
  };
  const R4_CLO: MedicineProductOut = {
    ...PANACUR,
    id: 2,
    name: "Closantel 5%",
    ingredients: [{ substance: "closantel", mg_per_ml: 50 }],
    substances: ["closantel"],
    classes: ["SALICYLANILIDE"],
    hold: { days: 56, rule: "TABLE", source_substance: "closantel" },
  };
  const PEN = [11, 12, 13];
  let recordBodies: Body[];
  let checkBodies: Body[];

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [R4_FEN, R4_CLO],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        const ids = (body.animal_ids ?? []) as number[];
        const omitted = (body.omitted_products ?? []) as { animal_id: number; product_id: number }[];
        const course = body.course_days === 3;
        const getsClosantel = (id: number) =>
          ((body.product_ids ?? []) as number[]).includes(R4_CLO.id) &&
          !omitted.some((pair) => pair.animal_id === id && pair.product_id === R4_CLO.id);
        return HttpResponse.json({
          ...QUIET,
          cautions: course
            ? ids.filter(getsClosantel).map((id) => ({
                kind: "SALICYLANILIDE_REPEAT",
                animal_id: id,
                animal_tag: `MK-${id}`,
                requires_ack: true,
                params: { course_days: 3 },
              }))
            : [],
        });
      }),
      http.post("/api/health/events/preview", () => {
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null,
          target_animal_ids: PEN,
          target_animals: PEN.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: PEN.map(() => 5),
          target_count: PEN.length, max_targets: 250,
          has_more: false, matching_count: null, already_recorded_count: 0,
          recent_doses: [], same_day_other_products: [],
        };
        return HttpResponse.json(preview);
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
    window.history.replaceState({}, "", "/health");
  });

  it("marks each goat for the course and writes the course with each goat's own answer", { timeout: 30_000 }, async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await within(dialog).findByRole("button", { name: "Confirm for 3 animals" });
    // One dose each: nothing to answer.
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ animal_ids: PEN }));
    expect(within(dialog).queryByTestId("medicine-cautions")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Days given"), "3");
    const first = await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    expect(first).toHaveTextContent(
      "A closantel-type drug for 3 days: it is given once, never again within 21 days.",
    );
    expect(checkBodies.at(-1)).toMatchObject({ course_days: 3, product_ids: [1, 2], animal_ids: PEN });
    const confirmFor = (count: number) =>
      within(dialog).getByRole("button", { name: `Confirm for ${count} animals` });
    expect(confirmFor(3)).toBeDisabled();
    await user.click(within(first).getByTestId("medicine-omit-11"));
    await user.click(
      within(await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-12")).getByTestId(
        "medicine-ack-SALICYLANILIDE_REPEAT-12",
      ),
    );
    await user.click(
      within(within(dialog).getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-13")).getByTestId(
        "medicine-leave-out-13",
      ),
    );
    await waitFor(() =>
      expect(checkBodies.at(-1)).toMatchObject({
        animal_ids: [11, 12],
        course_days: 3,
        omitted_products: [{ animal_id: 11, product_id: 2 }],
      }),
    );
    await waitFor(() => expect(confirmFor(2)).toBeEnabled());
    await user.click(confirmFor(2));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket",
      type: "DEWORMING",
      product_ids: [1, 2],
      course_days: 3,
      expected_animal_ids: [11, 12],
      omitted_products: [{ animal_id: 11, product_id: 2 }],
      medicine_cautions_acknowledged: [{ kind: "SALICYLANILIDE_REPEAT", animal_id: 12 }],
    });
  });
});

// ===========================================================================
// Verification round 6 (convergence)
// ===========================================================================

/**
 * R12 / R22 / P2 step 5 ("Give each goat the dose the app shows ... never
 * more than shown"): the dose lines and the hold the panel shows are what the
 * record as it stands would apply. When the crew changes the medicine picked
 * for a goat (a 3% levamisole in place of the kids' 1.5% one, so half the ml
 * for the same mg; a closantel in place of a fenbendazole), the panel must
 * never go on showing the previous medicine's ml or its 'Not for sale until'
 * as the answer while the new medicine's check settles and loads: on a farm
 * connection that is seconds, and the crew reads the line and draws twice
 * the levamisole the goat may have. Fix-agnostic: the panel may blank, show
 * its loading line, or show only lines for the medicines picked now.
 *
 * Also the page's half of the round-5 'Gave only' answer: two picked
 * medicines give one drug, and each marked goat got one of them (or none).
 */
describe("HealthPage, medicine register (round 6): what the panel shows is the record as it stands", () => {
  const TODAY = farmToday();
  function levamisole(id: number, name: string, mgPerMl: number): MedicineProductOut {
    return {
      ...PANACUR,
      id,
      name,
      ingredients: [{ substance: "levamisole", mg_per_ml: mgPerMl }],
      substances: ["levamisole"],
      classes: ["IMIDAZOTHIAZOLE"],
      hold: { days: 4, rule: "TABLE", source_substance: "levamisole" },
    };
  }
  const LEV_KIDS = levamisole(21, "Levamisole 1.5% kids", 15);
  const LEV_ADULT = levamisole(22, "Levamisole 3%", 30);
  const CLOSANTEL: MedicineProductOut = {
    ...PANACUR,
    id: 2,
    name: "Closantel 5%",
    ingredients: [{ substance: "closantel", mg_per_ml: 50 }],
    substances: ["closantel"],
    classes: ["SALICYLANILIDE"],
    hold: { days: 56, rule: "TABLE", source_substance: "closantel" },
  };
  const PEN = [11, 12, 13];
  // The goat weighed 22.4 kg today: 268.8 mg of levamisole, 17.9 ml of the
  // 1.5% (15 mg/ml), 8.9 ml of the 3% (30 mg/ml); fenbendazole holds 16
  // days, closantel 56.
  const ML: Record<number, number> = { 21: 17.9, 22: 8.9 };
  const HOLD: Record<number, number> = { 1: 16, 2: 56, 21: 4, 22: 4 };
  let recordBodies: Body[];
  let checkBodies: Body[];
  let gate: Promise<void> | null;
  let release: () => void;

  function holdChecks() {
    gate = new Promise((resolve) => {
      release = () => {
        gate = null;
        resolve();
      };
    });
  }

  /** The server's answer: each picked levamisole's dose for the goat, the
   *  longest hold, and a DOUBLE_DOSE mark for a pen goat given both
   *  levamisole medicines (none left out for her). */
  function answer(body: Body): MedicineCheckOut {
    const picks = (body.product_ids ?? []) as number[];
    const ids = (body.animal_ids ?? []) as number[];
    const omitted = (body.omitted_products ?? []) as { animal_id: number; product_id: number }[];
    const given = (id: number) =>
      picks.filter((pick) => !omitted.some((pair) => pair.animal_id === id && pair.product_id === pick));
    const days = Math.max(0, ...picks.map((pick) => HOLD[pick] ?? 0));
    return {
      ...QUIET,
      withdrawal: days ? { days, rule: "TABLE", until: addDays(TODAY, days), course_days: 1 } : null,
      effective_until: days ? addDays(TODAY, days) : null,
      doses: ids.flatMap((id) =>
        given(id)
          .filter((pick) => ML[pick] !== undefined)
          .map((pick) => ({
            animal_id: id,
            product_id: pick,
            substance: "levamisole",
            weight_kg: 22.4,
            weight_date: TODAY,
            band_kg: null,
            mg: 268.8,
            ml: ML[pick],
            own_weight: false,
            dilute: false,
            note: null,
          })),
      ),
      cautions:
        body.scope === "animal"
          ? []
          : ids
              .filter((id) => given(id).includes(21) && given(id).includes(22))
              .map((id) => ({
                kind: "DOUBLE_DOSE",
                animal_id: id,
                animal_tag: `MK-${id}`,
                requires_ack: true,
                params: { substances: "levamisole" },
              })),
    };
  }

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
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
      http.get("/api/health/events/drench-gap-check", () =>
        HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [PANACUR, CLOSANTEL, LEV_KIDS, LEV_ADULT],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        if (gate !== null) await gate;
        return HttpResponse.json(answer(body));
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
        const ids = (body.expected_animal_ids ?? [body.animal_id]) as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 900 + id, animal_id: id })), { status: 201 });
      }),
    );
  });

  afterEach(() => {
    release();
    window.history.replaceState({}, "", "/health");
  });

  async function openOneGoatDrench() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Deworming");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    return { user, dialog };
  }

  it(
    "never shows the last medicine's ml for the medicine picked now while its check loads",
    { timeout: 30_000 },
    async () => {
      const { user, dialog } = await openOneGoatDrench();
      await user.click(await within(dialog).findByTestId("medicine-product-21"));
      const doses = await within(dialog).findByTestId("medicine-doses");
      await waitFor(() => expect(doses).toHaveTextContent("17.9 ml"));

      // The crew means the adults' 3% bottle: the 1.5% is unticked, the 3%
      // ticked, and the new check is slow to answer.
      holdChecks();
      await user.click(within(dialog).getByTestId("medicine-product-21"));
      await user.click(within(dialog).getByTestId("medicine-product-22"));
      await waitFor(() => expect(checkBodies.at(-1)?.product_ids).toEqual([22]));
      await new Promise((resolve) => setTimeout(resolve, 100));
      // 17.9 ml of a 3% levamisole is 537 mg: 24 mg/kg, twice the hard maximum.
      expect(within(dialog).queryByText(/17\.9 ml/)).not.toBeInTheDocument();

      release();
      await waitFor(() => expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent("8.9 ml"));
      expect(within(dialog).queryByText(/17\.9 ml/)).not.toBeInTheDocument();
    },
  );

  it(
    "never shows the last medicine's 'Not for sale until' as the new medicine's while its check loads",
    { timeout: 30_000 },
    async () => {
      const { user, dialog } = await openOneGoatDrench();
      await user.click(await within(dialog).findByTestId("medicine-product-1"));
      const short = `Not for sale until ${formatDate(addDays(TODAY, 16))}`;
      await within(dialog).findByText(short);

      holdChecks();
      await user.click(within(dialog).getByTestId("medicine-product-1"));
      await user.click(within(dialog).getByTestId("medicine-product-2"));
      await waitFor(() => expect(checkBodies.at(-1)?.product_ids).toEqual([2]));
      await new Promise((resolve) => setTimeout(resolve, 100));
      // Closantel holds 56 days: fenbendazole's 16 is not this record's hold.
      expect(within(dialog).queryByText(short)).not.toBeInTheDocument();

      release();
      await within(dialog).findByText(`Not for sale until ${formatDate(addDays(TODAY, 56))}`);
    },
  );

  it(
    "writes 'Gave only' as the other levamisole left out for that goat, and 'Gave the rest' as both",
    { timeout: 30_000 },
    async () => {
      const user = userEvent.setup();
      renderWithProviders(<HealthPage />);
      await screen.findByText("Event log");
      await user.click(await screen.findByRole("button", { name: "Add event" }));
      const dialog = await screen.findByRole("dialog", { name: "Add health event" });
      await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
      await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
      await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
      for (const id of [1, 21, 22]) await user.click(await within(dialog).findByTestId(`medicine-product-${id}`));
      await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
      const confirm = await within(dialog).findByRole("button", { name: "Confirm for 3 animals" });
      const marks = await Promise.all(
        PEN.map((id) => within(dialog).findByTestId(`medicine-caution-DOUBLE_DOSE-${id}`)),
      );
      await waitFor(() => expect(confirm).toBeDisabled());
      // MK-11 got the kids' bottle, MK-12 the adults', MK-13 neither.
      await user.click(within(marks[0]!).getByTestId("medicine-keep-11-21"));
      await user.click(
        within(await within(dialog).findByTestId("medicine-caution-DOUBLE_DOSE-12")).getByTestId(
          "medicine-keep-12-22",
        ),
      );
      await user.click(
        within(await within(dialog).findByTestId("medicine-caution-DOUBLE_DOSE-13")).getByTestId(
          "medicine-omit-13",
        ),
      );
      const expected = [
        { animal_id: 11, product_id: 22 },
        { animal_id: 12, product_id: 21 },
        { animal_id: 13, product_id: 21 },
        { animal_id: 13, product_id: 22 },
      ];
      await waitFor(() => {
        const sent = (checkBodies.at(-1)?.omitted_products ?? []) as unknown[];
        expect(sent).toHaveLength(expected.length);
        expect(sent).toEqual(expect.arrayContaining(expected));
      });
      await waitFor(() =>
        expect(within(dialog).queryByTestId("medicine-cautions")).not.toBeInTheDocument(),
      );
      await waitFor(() => expect(confirm).toBeEnabled());
      await user.click(confirm);
      await waitFor(() => expect(recordBodies).toHaveLength(1));
      const written = recordBodies[0]!;
      expect(written).toMatchObject({ type: "DEWORMING", product_ids: [1, 21, 22], expected_animal_ids: PEN });
      expect(written.omitted_products as unknown[]).toHaveLength(expected.length);
      expect(written.omitted_products).toEqual(expect.arrayContaining(expected));
      expect(written).not.toHaveProperty("medicine_cautions_acknowledged");
    },
  );
});
