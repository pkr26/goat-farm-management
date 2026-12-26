/**
 * Health form: the medicine register (medicine-register).
 *
 * - A product picked from the farm's list is sent as product_ids (never a
 *   typed name), to the medicine check and to the write; the check's hold
 *   shows before anyone doses.
 * - The save waits for the answers the check asks for: a goat's caution
 *   ('Given anyway' sends the exact acknowledgement), a banned drug already
 *   given, the dose day of a backdated record ('Today' sends dosed_on).
 * - A medicine refusal from the write reads in words.
 * - The page header links to the Medicines page; the log shows a record's
 *   medicine lines (the vet's authority, the products left out, the marks).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  HealthEventOut,
  MedicineCheckOut,
  MedicineProductOut,
  ScheduleTemplateOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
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

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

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
    id: 1, name: "PPR", timing_note: "Every 3 years", event_type: "VACCINE",
    next_due_short_gap_days: 30, booster_round: false,
  },
];

/** The write's medicine fields: sent only when used. */
const NEW_KEYS = [
  "product_ids",
  "course_days",
  "withdrawal_authority",
  "medicine_cautions_acknowledged",
  "prohibited_already_given",
  "dosed_on",
  "no_medicine_given",
  "omitted_products",
  "alternatives_given",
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

describe("HealthPage: the medicine register", () => {
  let recordBodies: Body[];
  let checkBodies: Body[];
  let check: (body: Body) => MedicineCheckOut;
  let respond: (body: Body) => Response | undefined;
  let events: HealthEventOut[];

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    events = [];
    check = () => QUIET;
    respond = () => undefined;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 })),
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
        const custom = respond(body);
        if (custom !== undefined) return custom;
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

  async function openDialog(type = "Deworming") {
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

  it("sends a product picked from the farm's list as product_ids and shows its hold first", async () => {
    const until = addDays(farmToday(), 16);
    check = () => ({
      ...QUIET,
      products: [{ id: 1, name: "Panacur 2.5%", kind: "MEDICINE", route: "ORAL" }],
      withdrawal: { days: 16, rule: "TABLE", until, course_days: 1 },
      effective_until: until,
    });
    const gapQueries: URLSearchParams[] = [];
    server.use(
      http.get("/api/health/events/drench-gap-check", ({ request }) => {
        gapQueries.push(new URL(request.url).searchParams);
        return HttpResponse.json({ applies: false, drench_vaccine_gaps: [] });
      }),
    );
    const { user, dialog } = await openDialog();
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    // The drench-gap check reads the picked product by its ingredients.
    await waitFor(() => expect(gapQueries.some((query) => query.get("product_ids") === "1")).toBe(true));
    // The typed-name box gives way to the picked product.
    expect(within(dialog).queryByLabelText("Product name")).not.toBeInTheDocument();
    const hold = await within(dialog).findByTestId("medicine-hold");
    await waitFor(() =>
      expect(hold).toHaveTextContent(EN("health.medicine.holdUntil", { date: formatDate(until) })),
    );
    const last = checkBodies.at(-1)!;
    expect(last).toMatchObject({ type: "DEWORMING", scope: "animal", animal_ids: [3], product_ids: [1] });
    expect(last).not.toHaveProperty("product_name");

    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 3, type: "DEWORMING", product_ids: [1] });
    expect(recordBodies[0]?.product_name ?? null).toBeNull();
  });

  it("offers the farm's product for a close typed name and links it when chosen", async () => {
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Product name"), "Panacur 2.5% bolus");
    const suggestion = await within(dialog).findByTestId("medicine-suggest-1");
    expect(suggestion).toHaveTextContent(EN("health.medicine.suggest", { name: "Panacur 2.5%" }));
    await user.click(suggestion);
    expect(within(dialog).queryByLabelText("Product name")).not.toBeInTheDocument();
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ product_ids: [1] }));
    expect(checkBodies.at(-1)).not.toHaveProperty("product_name");
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ product_ids: [1] });
    expect(recordBodies[0]?.product_name ?? null).toBeNull();
  });

  it("waits for a goat's caution and sends the exact 'Given anyway'", async () => {
    check = () => ({
      ...QUIET,
      cautions: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 3, animal_tag: "G-003", requires_ack: true }],
    });
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Product name"), "Albendazole");
    const caution = await within(dialog).findByTestId("medicine-caution-ALBENDAZOLE_FEMALE-3");
    expect(caution).toHaveTextContent(EN("health.medicine.caution.albendazoleFemale"));
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    // One goat: there is no pen to leave her out of.
    expect(within(dialog).queryByTestId("medicine-leave-out-3")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("medicine-ack-ALBENDAZOLE_FEMALE-3"));
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      product_name: "Albendazole",
      medicine_cautions_acknowledged: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 3 }],
    });
  });

  it("refuses a banned drug until it is marked as already given", async () => {
    check = (body) =>
      body.prohibited_already_given
        ? { ...QUIET, prohibited: ["chloramphenicol"], effective_until: addDays(farmToday(), 730) }
        : { ...QUIET, prohibited: ["chloramphenicol"] };
    const { user, dialog } = await openDialog("Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Chloramphenicol");
    const box = await within(dialog).findByTestId("medicine-prohibited");
    expect(box).toHaveTextContent(
      EN("health.medicine.prohibitedTitle", { names: EN("medicine.substance.chloramphenicol") }),
    );
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.click(within(dialog).getByTestId("medicine-prohibited-given"));
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ product_name: "Chloramphenicol", prohibited_already_given: true });
  });

  it("asks when a backdated record's doses were given and sends 'Today' as dosed_on", async () => {
    const recordDate = addDays(farmToday(), -3);
    check = (body) => ({ ...QUIET, dose_day_matters: body.dosed_on === undefined });
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: recordDate },
    });
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    const day = await within(dialog).findByTestId("medicine-dose-day");
    expect(day).toHaveTextContent(EN("health.medicine.doseDayTitle"));
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.click(within(dialog).getByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: recordDate, dosed_on: farmToday() });
  });

  it("reads the write's medicine-caution refusal in words", async () => {
    respond = () =>
      HttpResponse.json(
        {
          detail:
            "Medicine cautions for: G-003 (ALBENDAZOLE_FEMALE). Leave the medicine out for these " +
            "animals, leave them out of the record, or confirm each one (medicine_cautions_acknowledged)",
          code: "LIFECYCLE_CONFLICT",
          reason: "MEDICINE_CAUTION",
          params: { tags: ["G-003"], kinds: ["ALBENDAZOLE_FEMALE"], more: 0 },
        },
        { status: 409 },
      );
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Product name"), "Fenbendazole");
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(
      await within(dialog).findByText(
        new RegExp(EN("serverErrors.medicineCaution", { animals: "G-003" }).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")),
      ),
    ).toBeInTheDocument();
  });

  it("asks the vet's authority for a typed date before the rule", async () => {
    const rule = addDays(farmToday(), 28);
    check = (body) =>
      body.withdrawal_until
        ? {
            ...QUIET,
            below_rule: !body.withdrawal_authority,
            withdrawal: { days: 28, rule: "UNREGISTERED", until: rule, course_days: 1 },
            effective_until: String(body.withdrawal_until),
          }
        : { ...QUIET, withdrawal: { days: 28, rule: "UNREGISTERED", until: rule, course_days: 1 } };
    const { user, dialog } = await openDialog("Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Wound oil");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    fireEvent.change(within(dialog).getByLabelText(/withdrawal/i), {
      target: { value: addDays(farmToday(), 5) },
    });
    const authority = await within(dialog).findByTestId("medicine-authority");
    expect(authority).toHaveTextContent(EN("health.medicine.authorityHint", { date: formatDate(rule) }));
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.type(within(dialog).getByTestId("medicine-authority-input"), "Dr Rao, Rx 12");
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      withdrawal_until: addDays(farmToday(), 5),
      withdrawal_authority: "Dr Rao, Rx 12",
    });
  });

  it("offers 'No medicine was given' on a treatment naming none, and sends it", async () => {
    check = (body) =>
      body.no_medicine_given
        ? QUIET
        : { ...QUIET, withdrawal: { days: 28, rule: "UNNAMED", until: addDays(farmToday(), 28), course_days: 1 } };
    const { user, dialog } = await openDialog("Treatment");
    expect(await within(dialog).findByTestId("medicine-unnamed")).toHaveTextContent(
      EN("health.medicine.unnamed", { days: 28 }),
    );
    expect(within(dialog).getByTestId("medicine-course-days")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("medicine-no-medicine"));
    await waitFor(() => expect(within(dialog).queryByTestId("medicine-unnamed")).not.toBeInTheDocument());
    // No medicine given: there is no course to count.
    expect(within(dialog).queryByTestId("medicine-course-days")).not.toBeInTheDocument();
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ type: "TREATMENT", no_medicine_given: true });
  });

  it("waits for which alternative was given, and sends it", async () => {
    check = () => ({ ...QUIET, alternatives: [["albendazole", "closantel"]] });
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Product name"), "Albendazole/Closantel");
    expect(await within(dialog).findByTestId("medicine-alternatives")).toHaveTextContent(
      EN("health.medicine.alternativesTitle"),
    );
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.click(within(dialog).getByTestId("medicine-alternative-closantel"));
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      product_name: "Albendazole/Closantel",
      alternatives_given: ["closantel"],
    });
  });

  it("sends none of the medicine fields when none is used", async () => {
    const { user, dialog } = await openDialog("Vaccination");
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha PPR");
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    // A vaccination is never a course.
    expect(within(dialog).queryByTestId("medicine-course-days")).not.toBeInTheDocument();
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    for (const key of NEW_KEYS) expect(recordBodies[0], key).not.toHaveProperty(key);
  });

  it("opens from a litter check's 'Record a treatment' with the anti-coccidial programme preset", async () => {
    window.history.replaceState(
      {},
      "",
      "/health?create=1&type=TREATMENT&programme=Anti-coccidial%20drench",
    );
    check = (body) =>
      body.schedule_template_name === "Anti-coccidial drench"
        ? {
            ...QUIET,
            anti_coccidial_unknown: true,
            withdrawal: { days: 116, rule: "UNNAMED", until: addDays(farmToday(), 116), course_days: 1 },
            effective_until: addDays(farmToday(), 116),
            manure_heap_until: addDays(farmToday(), 42),
          }
        : QUIET;
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    expect(await within(dialog).findByTestId("medicine-manure")).toHaveTextContent(
      EN("health.medicine.manure", { date: formatDate(addDays(farmToday(), 42)) }),
    );
    expect(within(dialog).getByTestId("medicine-hold")).toHaveTextContent(
      EN("health.medicine.antiCoccidialUnknown", { days: 116 }),
    );
    expect(checkBodies.at(-1)).toMatchObject({
      type: "TREATMENT",
      schedule_template_name: "Anti-coccidial drench",
    });
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      type: "TREATMENT",
      schedule_template_name: "Anti-coccidial drench",
      animal_id: 3,
    });
  });

  it("shows the ET repeat and the Bakrid lot's withdrawal together and saves once both are answered", async () => {
    server.use(
      http.get("/api/health/events/et-repeat-check", () =>
        HttpResponse.json({
          gives_et: true,
          recent_et_doses: [{ animal_id: 3, animal_tag: "G-003", date: addDays(farmToday(), -5) }],
        })),
    );
    check = () => ({
      ...QUIET,
      withdrawal: { days: 21, rule: "LABEL", until: addDays(farmToday(), 21), course_days: 1 },
      effective_until: addDays(farmToday(), 21),
      cautions: [
        { kind: "BAKRID_WITHDRAWAL", animal_id: 3, animal_tag: "G-003", params: { festival: "2027-05-17" } },
      ],
    });
    const { user, dialog } = await openDialog("Vaccination");
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha ET");
    expect(await within(dialog).findByTestId("health-et-repeat")).toBeInTheDocument();
    expect(await within(dialog).findByTestId("medicine-caution-BAKRID_WITHDRAWAL-3")).toHaveTextContent(
      EN("health.medicine.caution.bakridWithdrawal", { date: formatDate("2027-05-17") }),
    );
    await waitFor(() => expect(saveButton(dialog)).toBeDisabled());
    await user.click(within(dialog).getByTestId("health-et-repeat-confirm"));
    expect(saveButton(dialog)).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-ack-BAKRID_WITHDRAWAL-3"));
    await waitFor(() => expect(saveButton(dialog)).not.toBeDisabled());
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      et_repeat_acknowledged: true,
      medicine_cautions_acknowledged: [{ kind: "BAKRID_WITHDRAWAL", animal_id: 3 }],
    });
  });

  it("links the header to Medicines and shows a record's medicine lines in the log", async () => {
    events = [
      {
        id: 41,
        animal_id: 3,
        animal_tag: "G-003",
        date: "2026-12-10",
        type: "DEWORMING",
        product_name: "Panacur 2.5% + Closicare",
        withdrawal_until: "2026-12-20",
        withdrawal_authority: "Dr Rao, Rx 4",
        products: [
          { product_id: 1, name: "Panacur 2.5%", position: 1, given: true },
          { product_id: 2, name: "Closicare", position: 2, given: false },
        ],
        medicine_cautions: ["ALBENDAZOLE_FEMALE"],
      } as HealthEventOut,
      {
        id: 42,
        animal_id: 3,
        animal_tag: "G-003",
        date: "2026-12-05",
        type: "TREATMENT",
        product_name: "Toltrazuril 5%",
        course_days: 3,
        dosed_on: "2026-12-06",
        manure_heap_until: "2027-01-17",
      } as HealthEventOut,
      {
        id: 43,
        animal_id: 3,
        animal_tag: "G-003",
        date: "2026-12-04",
        type: "TREATMENT",
        product_name: null,
        no_medicine_given: true,
      } as HealthEventOut,
      // An older record carries no medicine facts and shows no medicine line.
      { id: 44, animal_id: 3, animal_tag: "G-003", date: "2026-11-01", type: "VACCINE", product_name: "PPR" } as HealthEventOut,
    ];
    renderWithProviders(<HealthPage />);
    const link = await screen.findByTestId("health-medicines-link");
    expect(link).toHaveAttribute("href", "/health/medicines");
    expect(link).toHaveTextContent(EN("health.medicine.headerLink"));
    const [lines] = await screen.findAllByTestId("health-event-medicine-41");
    expect(lines).toHaveTextContent(EN("health.log.authority", { authority: "Dr Rao, Rx 4" }));
    expect(lines).toHaveTextContent(EN("health.log.productsGiven", { products: "Panacur 2.5%" }));
    expect(lines).toHaveTextContent(EN("health.log.productsLeftOut", { products: "Closicare" }));
    expect(lines).toHaveTextContent(
      EN("health.log.marks", { marks: EN("health.log.markKind.ALBENDAZOLE_FEMALE") }),
    );
    // Every product given: no given/left-out lines.
    const [course] = await screen.findAllByTestId("health-event-medicine-42");
    expect(course).toHaveTextContent(EN("health.log.course", { days: 3 }));
    expect(course).toHaveTextContent(EN("health.log.dosedOn", { date: formatDate("2026-12-06") }));
    expect(course).toHaveTextContent(EN("health.log.manure", { date: formatDate("2027-01-17") }));
    expect(course).not.toHaveTextContent(EN("health.log.productsGiven", { products: "" }).trim());
    const [none] = await screen.findAllByTestId("health-event-medicine-43");
    expect(none).toHaveTextContent(EN("health.log.noMedicine"));
    expect(screen.queryByTestId("health-event-medicine-44")).not.toBeInTheDocument();
  });
});
