/**
 * Health form: a seller's dose (health-fu-04).
 *
 * hfu-16's "Given before this animal was bought" showed on every one-animal
 * vaccine or deworming record, farm-born kids included, and with it ticked a
 * withdrawal date was refused: the box's error told the crew to clear it. A
 * farm dewormer saved that way had no withdrawal date, so the sale guards
 * let the animal be sold inside its meat withdrawal.
 *
 * - The box shows only for a bought animal (GET /api/health/animals names
 *   its purchase_date) and a date before that purchase; a tick does not
 *   survive the date moving on or after it.
 * - A seller's record keeps the card's withdrawal date; the box's error no
 *   longer tells anyone to clear it.
 * - The purchase-date refusal names the animal where the box is not offered,
 *   and says to check the date first where it is.
 * - A next-due confirmation ticked for one animal does not follow the record
 *   to a pen.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthAnimalOptionOut, ScheduleTemplateOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import {
  GIVEN_BEFORE_PURCHASE_DATE_DETAIL,
  mapServerError,
} from "@/lib/server-error-phrases";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType, chooseEventTypeTelugu } from "@/test/explicit-choices";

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

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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
    id: 1, name: "FMD", timing_note: "Every 6 months", event_type: "VACCINE",
    next_due_short_gap_days: 18, booster_round: true,
  },
  {
    id: 3, name: "Deworming", timing_note: "Every 3 months", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
];

/** A grower bought on 10 Nov 2026, and a kid born on the farm. */
const ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "MALE_KIDS",
    movement_restricted: false, restriction_version: 1, purchase_date: "2026-11-10",
  },
  {
    id: 5, tag_number: "K-005", name: null, current_bucket: "FEMALE_KIDS",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
];

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const SELLER_BOX = "Given before this animal was bought (seller's record)";
const CONFIRM_BOX = "The vet set this date";
const CHRONOLOGY_DETAIL = "Health event cannot predate G-003's recorded purchase date";

function escapeRegExp(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

function setDate(dialog: HTMLElement, value: string) {
  fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
    target: { value },
  });
}

describe("HealthPage: a seller's dose (health-fu-04)", () => {
  let recordBodies: Body[];
  let respond: (body: Body) => Response | undefined;

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    respond = () => undefined;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () =>
        HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/animals", ({ request }) => {
        const q = new URL(request.url).searchParams.get("q");
        const animals = q?.startsWith("#")
          ? ANIMALS.filter((animal) => `#${animal.id}` === q)
          : ANIMALS;
        return HttpResponse.json({ animals, total: animals.length, limit: 50, offset: 0 });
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
      http.post("/api/health/events/preview", () => {
        const ids = [11, 12];
        return HttpResponse.json({
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null, target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 4), target_count: ids.length,
          max_targets: 250, has_more: false, matching_count: null, already_recorded_count: 0,
        });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    window.history.replaceState({}, "", "/health");
  });

  async function openDialog(animal: RegExp | null = /G-003/, type = "Vaccination") {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, type);
    if (animal !== null) {
      await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), animal);
    }
    return { user, dialog };
  }

  const sellerBox = (dialog: HTMLElement) =>
    within(dialog).queryByRole("checkbox", { name: SELLER_BOX });

  // -------------------------------------------------------------------------
  // The box: a bought animal, a date before its purchase
  // -------------------------------------------------------------------------
  it("offers the seller's box only for a bought animal and a date before its purchase", async () => {
    const { user, dialog } = await openDialog();
    // Today is after G-003's purchase on 10 Nov: the farm's own dose.
    expect(sellerBox(dialog)).not.toBeInTheDocument();
    setDate(dialog, "2026-09-15");
    expect(await within(dialog).findByRole("checkbox", { name: SELLER_BOX })).not.toBeChecked();
    // quarantine-v2 re-baseline (R9 (1)): a seller's dose on the purchase day
    // takes the box too; the day after is the farm's.
    setDate(dialog, "2026-11-11");
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    setDate(dialog, "2026-11-10");
    expect(await within(dialog).findByRole("checkbox", { name: SELLER_BOX })).toBeInTheDocument();

    // A kid born on the farm has no purchase date, so no seller's dose.
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /K-005/);
    setDate(dialog, "2026-09-15");
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 5, date: "2026-09-15" });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("drops the tick when the date moves to the purchase or later, and does not bring it back", async () => {
    const { user, dialog } = await openDialog();
    setDate(dialog, "2026-09-15");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    setDate(dialog, "2026-11-12");
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    setDate(dialog, "2026-09-15");
    expect(await within(dialog).findByRole("checkbox", { name: SELLER_BOX })).not.toBeChecked();
    setDate(dialog, "2026-11-12");
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 3, date: "2026-11-12" });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  // -------------------------------------------------------------------------
  // quarantine-v2 (R9 (3)): a seller's vaccine with no card is history only
  // -------------------------------------------------------------------------
  it("offers a seller's vaccine the 'card seen' tick with the history-only note, and sends it", async () => {
    const { user, dialog } = await openDialog();
    setDate(dialog, "2026-11-10");
    expect(within(dialog).queryByTestId("health-seller-card-seen")).not.toBeInTheDocument();
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    const card = await within(dialog).findByTestId("health-seller-card-seen");
    expect(card).not.toBeChecked();
    expect(within(dialog).getByTestId("health-seller-history-only")).toHaveTextContent(
      EN("health.form.sellerHistoryOnly"),
    );
    await user.click(card);
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      animal_id: 3,
      date: "2026-11-10",
      given_before_purchase: true,
      seller_card_seen: true,
    });
  });

  it("never offers the card tick on a seller's drench, nor once the seller's box is unticked", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-11-01");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    expect(within(dialog).queryByTestId("health-seller-card-seen")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("seller_card_seen");
  });

  // -------------------------------------------------------------------------
  // The withdrawal date stays on the record
  // -------------------------------------------------------------------------
  it("sends a seller's deworming dose with the card's withdrawal date", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-11-01");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    fireEvent.change(within(dialog).getByLabelText(/withdrawal/i), {
      target: { value: "2026-11-25" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      animal_id: 3,
      type: "DEWORMING",
      date: "2026-11-01",
      withdrawal_until: "2026-11-25",
      given_before_purchase: true,
    });
  });

  it("answers a mis-tick with a cost by the new sentence and keeps the withdrawal date", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-09-15");
    const box = await within(dialog).findByRole("checkbox", { name: SELLER_BOX });
    await user.click(box);
    fireEvent.change(within(dialog).getByLabelText(/total cost/i), { target: { value: "120" } });
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    const withdrawal = within(dialog).getByLabelText(/withdrawal/i);
    fireEvent.change(withdrawal, { target: { value: "2026-10-01" } });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));

    const error = await within(dialog).findByText(EN("health.validation.beforePurchaseOnlyDose"));
    expect(error).toHaveTextContent(
      "A seller's dose is saved without a cost or a suspected-disease report. If the farm gave this dose, untick the box.",
    );
    expect(error.textContent ?? "").not.toMatch(/withdrawal|clear/i);
    expect(recordBodies).toEqual([]);
    expect(withdrawal).toHaveValue("2026-10-01");

    // The farm gave it: untick, and the withdrawal goes with the record.
    await user.click(box);
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ withdrawal_until: "2026-10-01", cost: 120 });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  // -------------------------------------------------------------------------
  // The refusals
  // -------------------------------------------------------------------------
  it("names the animal in the purchase-date refusal, in English and Telugu", () => {
    const detail = "Health event cannot predate G-17's recorded purchase date";
    const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate("en", key, vars);
    const te = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate("te", key, vars);
    expect(mapServerError(en, detail, 422, "VALIDATION_ERROR")).toBe(
      "G-17 was bought after this date, so it did not get this dose here. Check the date, or record the dose for the other animals one by one.",
    );
    expect(mapServerError(te, detail, 422, "VALIDATION_ERROR")).toBe(
      "G-17ను ఈ తేదీ తర్వాతే కొన్నారు, కాబట్టి ఈ మోతాదు దానికి ఇక్కడ వేయలేదు. తేదీ సరిచూడండి, లేదా మిగతా మేకలకు ఒక్కొక్కటిగా నమోదు చేయండి.",
    );
    expect(mapServerError(en, GIVEN_BEFORE_PURCHASE_DATE_DETAIL, 422, "VALIDATION_ERROR")).toBe(
      EN("serverErrors.beforePurchaseNotBought"),
    );
    expect(mapServerError(te, GIVEN_BEFORE_PURCHASE_DATE_DETAIL, 422, "VALIDATION_ERROR")).toBe(
      TE("serverErrors.beforePurchaseNotBought"),
    );
  });

  it("says to check the date first when the box is offered and the server refuses the date", async () => {
    respond = () =>
      HttpResponse.json({ detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });
    const { user, dialog } = await openDialog();
    setDate(dialog, "2026-09-15");
    await within(dialog).findByRole("checkbox", { name: SELLER_BOX });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
    expect(
      await within(dialog).findByText(escapeRegExp(EN("serverErrors.healthBeforePurchase"))),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/Check the date first: if the farm gave this dose, correct it\./))
      .toBeInTheDocument();
  });

  it("names the animal when the box is not offered (a treatment) and the server refuses the date", async () => {
    respond = () =>
      HttpResponse.json({ detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });
    const { user, dialog } = await openDialog(/G-003/, "Treatment");
    setDate(dialog, "2026-09-15");
    expect(sellerBox(dialog)).not.toBeInTheDocument();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(
      await within(dialog).findByText(
        escapeRegExp(EN("serverErrors.healthBeforePurchaseOther", { tag: "G-003" })),
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/^G-003 was bought after this date/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/tick ‘Given before this animal was bought’/)).toBeNull();
  });

  it("shows the server's refusal of the box when the purchase date it holds differs", async () => {
    respond = (body) =>
      body.given_before_purchase === true
        ? HttpResponse.json(
            { detail: GIVEN_BEFORE_PURCHASE_DATE_DETAIL, code: "VALIDATION_ERROR" },
            { status: 422 },
          )
        : undefined;
    const { user, dialog } = await openDialog();
    setDate(dialog, "2026-09-15");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(
      await within(dialog).findByText(escapeRegExp(EN("serverErrors.beforePurchaseNotBought"))),
    ).toBeInTheDocument();
  });

  it("reads the box's hint and refusals in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?animal_id=3");
    respond = () =>
      HttpResponse.json({ detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: TE("health.form.title") });
    await chooseEventTypeTelugu(user, dialog);
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-09-15" },
    });
    expect(
      await within(dialog).findByRole("checkbox", { name: TE("health.form.givenBeforePurchase") }),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(TE("health.form.givenBeforePurchaseHint"))).toBeInTheDocument();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: TE("health.form.save") })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: TE("health.form.save") }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(
      await within(dialog).findByText(escapeRegExp(TE("serverErrors.healthBeforePurchase"))),
    ).toBeInTheDocument();
  });

  // -------------------------------------------------------------------------
  // The next-due confirmation follows its target
  // -------------------------------------------------------------------------
  it("asks the next-due confirmation again after the record moves from one animal to a pen", async () => {
    const { user, dialog } = await openDialog();
    setDate(dialog, "2026-11-28");
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-11-30" },
    });
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), /^FMD/);
    fireEvent.change(within(dialog).getByLabelText("Next-due authority"), {
      target: { value: "Farm vet visit note" },
    });
    const confirm = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    await user.click(confirm);
    expect(confirm).toBeChecked();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());

    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    const again = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    expect(again).not.toBeChecked();
    const review = within(dialog).getByRole("button", { name: "Review target animals" });
    expect(review).toBeDisabled();
    await user.click(review);
    expect(recordBodies).toEqual([]);
  });

  // -------------------------------------------------------------------------
  // The spec's strings
  // -------------------------------------------------------------------------
  it("carries the spec's strings byte for byte in English and Telugu", () => {
    expect(EN("health.validation.beforePurchaseOnlyDose")).toBe(
      "A seller's dose is saved without a cost or a suspected-disease report. If the farm gave this dose, untick the box.",
    );
    expect(TE("health.validation.beforePurchaseOnlyDose")).toBe(
      "అమ్మకందారు వేసిన మోతాదును ఖర్చు, అనుమానిత వ్యాధి నమోదు లేకుండానే సేవ్ చేస్తాం. ఈ మోతాదు ఫారంలో వేసినదైతే, పెట్టెలో టిక్ తీసేయండి.",
    );
    expect(EN("serverErrors.healthBeforePurchase")).toBe(
      "This date is before the animal was bought. Check the date first: if the farm gave this dose, correct it. Only for a dose the seller gave, tick ‘Given before this animal was bought’.",
    );
    expect(TE("serverErrors.healthBeforePurchase")).toBe(
      "ఈ తేదీ మేకను కొన్న తేదీ కంటే ముందుది. ముందు తేదీ సరిచూడండి: ఫారంలో వేసిన మోతాదు అయితే తేదీని సరిచేయండి. అమ్మకందారు వేసిన మోతాదుకే ‘ఈ మేకను కొనక ముందే వేశారు’ ను టిక్ చేయండి.",
    );
    expect(EN("serverErrors.healthBeforePurchaseOther", { tag: "G-17" })).toBe(
      "G-17 was bought after this date, so it did not get this dose here. Check the date, or record the dose for the other animals one by one.",
    );
    expect(TE("serverErrors.healthBeforePurchaseOther", { tag: "G-17" })).toBe(
      "G-17ను ఈ తేదీ తర్వాతే కొన్నారు, కాబట్టి ఈ మోతాదు దానికి ఇక్కడ వేయలేదు. తేదీ సరిచూడండి, లేదా మిగతా మేకలకు ఒక్కొక్కటిగా నమోదు చేయండి.",
    );
    // quarantine-v2 re-baseline (R9): a seller's vaccine counts only with its
    // card or certificate, never for a quarantine duty; the purchase day
    // itself takes the box.
    expect(EN("health.form.givenBeforePurchaseHint")).toBe(
      "Use this only for a dose the seller's card or the vet confirms, and write the source in the notes. A seller's vaccine counts for its course and the rounds, by each round's own rule, only with its certificate number or the card seen (otherwise it is kept as history only); a seller's dose never counts for a quarantine duty.",
    );
    expect(TE("health.form.givenBeforePurchaseHint")).toBe(
      "అమ్మకందారు కార్డు లేదా పశువైద్యుడు నిర్ధారించిన మోతాదుకే దీన్ని వాడండి, ఆధారాన్ని గమనికలో రాయండి. అమ్మకందారు వేసిన టీకాను సర్టిఫికెట్ నంబరు ఉంటేనో, కార్డు చూస్తేనో మాత్రమే ప్రతి రౌండ్ తన నియమం ప్రకారం దాని కోర్సుకు లెక్కిస్తుంది (లేకపోతే చరిత్రగా మాత్రమే ఉంచుతారు); అమ్మకందారు వేసిన మోతాదు ఏ క్వారంటైన్ పనికీ లెక్కలోకి రాదు.",
    );
    expect(EN("serverErrors.beforePurchaseNotBought")).toBe(
      "Only a bought animal's dose, dated on or before its purchase date, can be marked ‘Given before this animal was bought’. Untick the box.",
    );
    expect(TE("serverErrors.beforePurchaseNotBought")).toBe(
      "కొన్న మేకకు, కొన్న తేదీన లేదా దానికి ముందు వేసిన మోతాదుకే ‘ఈ మేకను కొనక ముందే వేశారు’ పెట్టవచ్చు. పెట్టెలో టిక్ తీసేయండి.",
    );
  });
});
