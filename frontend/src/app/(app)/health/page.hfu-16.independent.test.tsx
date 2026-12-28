/**
 * hfu-16 independent verification: recording doses on the health page.
 *
 * These cases aim at what the implementer's page tests do not pin:
 *
 * - the spec's six strings, byte for byte, in English and Telugu;
 * - a deworming repeat one day under its 14-day threshold warns in the
 *   herd-round wording, and the threshold itself does not;
 * - a confirmation ticked for one programme does not carry to another;
 * - a blank date box is measured from the farm's today;
 * - after the server's refusal, clearing the next-due date removes the box and
 *   the resend carries no confirmation;
 * - a pen record the server refuses waits for the box before its next review,
 *   and the review's write carries the confirmation;
 * - the seller's box does not follow the operator to another animal, a linked
 *   duty hides it, and (health-fu-04) a withdrawal date goes with it;
 * - the refusals read in Telugu.
 *
 * health-fu-04: the seller's box shows only for a bought animal (both goats
 * here were bought on 10 Nov 2026) and a date before its purchase, so the
 * seller's-dose cases enter the seller's date before ticking it.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthBulkTargetPreviewOut,
  ScheduleTemplateOut,
  TaskOut,
} from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { NEXT_DUE_SHORT_GAP_DETAIL } from "@/lib/server-error-phrases";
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

/** As the server lists the seeded programmes (api/health.py schedule_templates). */
const TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 1, name: "FMD", timing_note: "Every 6 months", event_type: "VACCINE",
    next_due_short_gap_days: 18, booster_round: true,
  },
  {
    id: 2, name: "PPR", timing_note: "Core vaccine", event_type: "VACCINE",
    next_due_short_gap_days: 14, booster_round: false,
  },
  {
    id: 5, name: "Goat Pox", timing_note: "Annual", event_type: "VACCINE",
    next_due_short_gap_days: 18, booster_round: true,
  },
  {
    id: 3, name: "Deworming", timing_note: "Every 3 months", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
];

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const CHRONOLOGY_DETAIL = "Health event cannot predate G-003's recorded purchase date";
const SELLER_BOX = "Given before this animal was bought (seller's record)";
const CONFIRM_BOX = "The vet set this date";

const animalDuty: TaskOut = {
  id: 41, title: "FMD booster for G-003", title_key: null, title_args: {},
  due_date: "2026-11-01", status: "PENDING", category: "VACCINE", auto_generated: false,
  animal_id: 3, purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

function escapeRegExp(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("HealthPage recording doses, independent cases (hfu-16)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let respond: (body: Body) => Response | undefined;
  let templates: ScheduleTemplateOut[];
  let duties: TaskOut[];

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    respond = () => undefined;
    templates = TEMPLATES;
    duties = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: duties, overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({
          animals: [
            // health-fu-04: the seller's box needs the purchase date.
            {
              id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "MALE_KIDS",
              purchase_date: "2026-11-10",
            },
            {
              id: 4, tag_number: "G-004", name: "Godavari", current_bucket: "MALE_KIDS",
              purchase_date: "2026-11-10",
            },
          ],
          total: 2,
          limit: 50,
          offset: 0,
        })),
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
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        const ids = [11, 12];
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null, target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 4), target_count: ids.length,
          max_targets: 250, has_more: false, matching_count: null, already_recorded_count: 0,
        };
        return HttpResponse.json(preview);
      }),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    window.history.replaceState({}, "", "/health");
  });

  async function openDialog(animal: RegExp | null = /G-003/) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    // breeding-04: the record type is chosen (Vaccination was the old default).
    await chooseEventType(user, dialog);
    if (animal !== null) {
      await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), animal);
    }
    return { user, dialog };
  }

  async function enterVetDate(
    user: User,
    dialog: HTMLElement,
    { programme, date, nextDue }: { programme: RegExp; date: string | null; nextDue: string },
  ) {
    if (date !== null) {
      fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
        target: { value: date },
      });
    }
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: nextDue },
    });
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), programme);
    fireEvent.change(within(dialog).getByLabelText("Next-due authority"), {
      target: { value: "Farm vet visit note" },
    });
  }

  it("carries the spec's strings byte for byte in English and Telugu", () => {
    expect(EN("health.form.nextDueShortWarning", { days: 2 })).toBe(
      "The vet's next-due date is only 2 days after this dose. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose. Check the date before saving.",
    );
    expect(TE("health.form.nextDueShortWarning", { days: 2 })).toBe(
      "పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత 2 రోజులకే ఉంది. ఆ తేదీ ఉన్న నెల బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది (తేదీ 8వ తారీఖు తర్వాత అయితే వచ్చే నెల రౌండ్), కానీ డోసు పడిన రెండు వారాల లోపు ఎప్పుడూ చూపించదు. సేవ్ చేసే ముందు తేదీని సరిచూడండి.",
    );
    expect(EN("health.form.nextDueShortConfirm")).toBe("The vet set this date");
    expect(TE("health.form.nextDueShortConfirm")).toBe("ఈ తేదీని పశువైద్యుడే చెప్పారు");
    expect(EN("serverErrors.nextDueShortGap")).toBe(
      "The next-due date is very close to this dose. Check it, and tick the confirmation if the vet set it.",
    );
    expect(TE("serverErrors.nextDueShortGap")).toBe(
      "తదుపరి తేదీ ఈ మోతాదుకు చాలా దగ్గరగా ఉంది. తేదీని సరిచూడండి; పశువైద్యుడే చెప్పి ఉంటే నిర్ధారణను టిక్ చేయండి.",
    );
    expect(EN("health.form.givenBeforePurchase")).toBe(
      "Given before this animal was bought (seller's record)",
    );
    expect(TE("health.form.givenBeforePurchase")).toBe(
      "ఈ మేకను కొనక ముందే వేశారు (అమ్మకందారు రికార్డు)",
    );
    // health-fu-04 rewrote the hint and the purchase-date refusal (its spec's
    // strings, pinned in page.health-fu-04.test.tsx); quarantine-v2 re-baseline
    // (R9): a seller's vaccine counts only with its card or certificate.
    expect(EN("health.form.givenBeforePurchaseHint")).toBe(
      "Use this only for a dose the seller's card or the vet confirms, and write the source in the notes. A seller's vaccine counts for its course and the rounds, by each round's own rule, only with its certificate number or the card seen (otherwise it is kept as history only); a seller's dose never counts for a quarantine duty.",
    );
    expect(TE("health.form.givenBeforePurchaseHint")).toBe(
      "అమ్మకందారు కార్డు లేదా పశువైద్యుడు నిర్ధారించిన మోతాదుకే దీన్ని వాడండి, ఆధారాన్ని గమనికలో రాయండి. అమ్మకందారు వేసిన టీకాను సర్టిఫికెట్ నంబరు ఉంటేనో, కార్డు చూస్తేనో మాత్రమే ప్రతి రౌండ్ తన నియమం ప్రకారం దాని కోర్సుకు లెక్కిస్తుంది (లేకపోతే చరిత్రగా మాత్రమే ఉంచుతారు); అమ్మకందారు వేసిన మోతాదు ఏ క్వారంటైన్ పనికీ లెక్కలోకి రాదు.",
    );
    expect(EN("serverErrors.healthBeforePurchase")).toBe(
      "This date is before the animal was bought. Check the date first: if the farm gave this dose, correct it. Only for a dose the seller gave, tick ‘Given before this animal was bought’.",
    );
    expect(TE("serverErrors.healthBeforePurchase")).toBe(
      "ఈ తేదీ మేకను కొన్న తేదీ కంటే ముందుది. ముందు తేదీ సరిచూడండి: ఫారంలో వేసిన మోతాదు అయితే తేదీని సరిచేయండి. అమ్మకందారు వేసిన మోతాదుకే ‘ఈ మేకను కొనక ముందే వేశారు’ ను టిక్ చేయండి.",
    );
  });

  it("warns about a deworming repeat 13 days on in the herd-round wording, not at 14", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    await enterVetDate(user, dialog, {
      programme: /^Deworming/, date: "2026-11-01", nextDue: "2026-11-14",
    });
    const warning = await within(dialog).findByTestId("health-next-due-short");
    expect(warning).toHaveTextContent(
      "The vet's next-due date is only 13 days after this dose. From that date the herd rounds ask for this dose again. Check the date before saving.",
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeDisabled();

    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-11-15" },
    });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-next-due-short")).not.toBeInTheDocument());
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      type: "DEWORMING", schedule_template_name: "Deworming", next_due_date: "2026-11-15",
    });
    expect(recordBodies[0]).not.toHaveProperty("next_due_short_acknowledged");
  });

  it("asks again when the programme changes after the tick", async () => {
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    await user.click(await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX }));
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());

    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), /^Goat Pox/);
    const again = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    expect(again).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeDisabled();
    await user.click(again);
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      schedule_template_name: "Goat Pox", next_due_short_acknowledged: true,
    });
  });

  it("measures a blank date box from the farm's today", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-28T06:00:00Z"));
    expect(farmToday()).toBe("2026-11-28");
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "" },
    });
    await enterVetDate(user, dialog, { programme: /^FMD/, date: null, nextDue: "2026-12-03" });
    expect(await within(dialog).findByTestId("health-next-due-short")).toHaveTextContent(
      EN("health.form.nextDueShortWarning", { days: 5 }),
    );
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: CONFIRM_BOX }));
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      next_due_date: "2026-12-03", next_due_short_acknowledged: true,
    });
  });

  it("drops the box and the confirmation once the refused next-due date is cleared", async () => {
    // A programme list that does not flag the date: the 409 is the first word.
    templates = TEMPLATES.map((item) => ({ ...item, next_due_short_gap_days: 1 }));
    respond = (body) =>
      body.next_due_date && body.next_due_short_acknowledged !== true
        ? HttpResponse.json(
            { detail: NEXT_DUE_SHORT_GAP_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          )
        : undefined;
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await within(dialog).findByTestId("health-next-due-short");

    fireEvent.change(within(dialog).getByLabelText("Next due date"), { target: { value: "" } });
    fireEvent.change(within(dialog).getByLabelText("Next-due authority"), {
      target: { value: "" },
    });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-next-due-short")).not.toBeInTheDocument());
    const save = within(dialog).getByRole("button", { name: /Save event|Retry save/ });
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ next_due_date: null });
    expect(recordBodies[1]).not.toHaveProperty("next_due_short_acknowledged");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("holds a refused pen record's next review for the box, and its write carries the confirmation", async () => {
    templates = TEMPLATES.map((item) => ({ ...item, next_due_short_gap_days: 1 }));
    respond = (body) =>
      body.next_due_short_acknowledged === true
        ? undefined
        : HttpResponse.json(
            { detail: NEXT_DUE_SHORT_GAP_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
    const { user, dialog } = await openDialog(null);
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    expect(within(dialog).queryByRole("checkbox", { name: SELLER_BOX })).not.toBeInTheDocument();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });

    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const confirmPen = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(confirmPen).toBeEnabled());
    await user.click(confirmPen);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ scope: "bucket", expected_animal_ids: [11, 12] });
    expect(recordBodies[0]).not.toHaveProperty("next_due_short_acknowledged");

    const review = await within(dialog).findByRole("button", { name: "Review target animals" });
    expect(within(dialog).getByTestId("health-next-due-short")).toHaveTextContent(
      EN("health.form.nextDueShortWarning", { days: 2 }),
    );
    expect(review).toBeDisabled();
    await user.click(review);
    expect(previewBodies).toHaveLength(1);

    await user.click(within(dialog).getByRole("checkbox", { name: CONFIRM_BOX }));
    expect(review).toBeEnabled();
    await user.click(review);
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({
      scope: "bucket",
      expected_animal_ids: [11, 12],
      next_due_date: "2026-11-30",
      next_due_short_acknowledged: true,
    });
    expect(recordBodies[1]).not.toHaveProperty("given_before_purchase");
    // The review request has its own strict schema: neither flag rides on it.
    expect(previewBodies).toHaveLength(2);
    for (const body of previewBodies) {
      expect(body).not.toHaveProperty("next_due_short_acknowledged");
      expect(body).not.toHaveProperty("given_before_purchase");
    }
  });

  it("does not carry the seller's tick to another animal", async () => {
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    expect(within(dialog).getByRole("checkbox", { name: SELLER_BOX })).toBeChecked();
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-004/);
    expect(within(dialog).getByRole("checkbox", { name: SELLER_BOX })).not.toBeChecked();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 4 });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("hides the seller's box for a linked duty and never sends the flag with it", async () => {
    duties = [{ ...animalDuty, due_date: farmToday() }];
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /FMD booster for G-003/);
    await waitFor(() =>
      expect(within(dialog).queryByRole("checkbox", { name: SELLER_BOX })).not.toBeInTheDocument());
    // The duty is due today: the dose is today's.
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: farmToday() },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ task_id: 41, animal_id: 3 });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("sends a seller's dose with the withdrawal date on the seller's card", async () => {
    // health-fu-04: a seller's record keeps the card's withdrawal date (it
    // was refused on the client, and its error said to clear the date).
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    fireEvent.change(within(dialog).getByLabelText(/withdrawal/i), {
      target: { value: "2026-09-30" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      withdrawal_until: "2026-09-30",
      given_before_purchase: true,
    });
    expect(within(dialog).queryByText(EN("health.validation.beforePurchaseOnlyDose"))).toBeNull();
  });

  it("reads the next-due refusal and the purchase-date refusal in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?animal_id=3");
    templates = TEMPLATES.map((item) => ({ ...item, next_due_short_gap_days: 1 }));
    respond = (body) =>
      body.next_due_date
        ? HttpResponse.json(
            { detail: NEXT_DUE_SHORT_GAP_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          )
        : HttpResponse.json(
            { detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" },
            { status: 422 },
          );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: TE("health.form.title") });
    // breeding-04: an animal deep link with no duty chooses no type.
    await chooseEventTypeTelugu(user, dialog);
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-09-15" },
    });
    const submitButton = () =>
      within(dialog).getByRole("button", {
        name: new RegExp(`${TE("health.form.save")}|${TE("health.form.retrySave")}`),
      });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    const submit = async () => {
      await waitFor(() => expect(submitButton()).toBeEnabled());
      await user.click(submitButton());
    };
    await submit();
    expect(
      await within(dialog).findByText(escapeRegExp(TE("serverErrors.healthBeforePurchase"))),
    ).toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText(TE("health.form.nextDueLabel")), {
      target: { value: "2026-09-17" },
    });
    await user.click(within(dialog).getByText(TE("health.form.advancedTitle")));
    await pickOption(user, within(dialog).getByLabelText(TE("health.form.templateLabel")), /^FMD/);
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.nextDueAuthorityLabel")), {
      target: { value: "Farm vet visit note" },
    });
    await submit();
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(
      await within(dialog).findByText(escapeRegExp(TE("serverErrors.nextDueShortGap"))),
    ).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-next-due-short")).toHaveTextContent(
      TE("health.form.nextDueShortWarning", { days: 2 }),
    );
    expect(
      within(dialog).getByRole("checkbox", { name: TE("health.form.nextDueShortConfirm") }),
    ).not.toBeChecked();
  });
  // -------------------------------------------------------------------------
  // Verification round 2
  // -------------------------------------------------------------------------
  it("asks a fresh confirmation for the next record after a confirmed save", async () => {
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    await user.click(await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX }));
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      animal_id: 3, next_due_date: "2026-11-30", next_due_short_acknowledged: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The next goat of the same visit, same dates: the tick was for the
    // record just saved, not for this one.
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const next = await screen.findByRole("dialog");
    // breeding-04: every new record's type is chosen afresh.
    await chooseEventType(user, next);
    await pickOption(user, within(next).getByRole("button", { name: "Animal *" }), /G-004/);
    await enterVetDate(user, next, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    const box = await within(next).findByRole("checkbox", { name: CONFIRM_BOX });
    expect(box).not.toBeChecked();
    const save = within(next).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    // The blocked button points at the warning that explains it.
    expect(save.getAttribute("aria-describedby") ?? "").toContain("next-due-short-warning");
    expect(next.querySelector("#next-due-short-warning")).toHaveTextContent(
      EN("health.form.nextDueShortWarning", { days: 2 }),
    );
    await user.click(save);
    expect(recordBodies).toHaveLength(1);
  });

  it("sends a seller's deworming dose with its flag", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    const seller = await within(dialog).findByRole("checkbox", { name: SELLER_BOX });
    expect(within(dialog).getByText(EN("health.form.givenBeforePurchaseHint"))).toBeInTheDocument();
    await user.click(seller);
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), /^Deworming/);
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "animal",
      animal_id: 3,
      type: "DEWORMING",
      schedule_template_name: "Deworming",
      date: "2026-09-15",
      given_before_purchase: true,
    });
    expect(recordBodies[0]).not.toHaveProperty("next_due_short_acknowledged");
  });

  it("keeps the seller's flag on the confirmed resend after the server's next-due refusal", async () => {
    // The seller's card carries a next-due date two days on, and the
    // programme list does not flag it: the 409 is the first word.
    templates = TEMPLATES.map((item) => ({ ...item, next_due_short_gap_days: 1 }));
    respond = (body) =>
      body.next_due_short_acknowledged === true
        ? undefined
        : HttpResponse.json(
            { detail: NEXT_DUE_SHORT_GAP_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-09-15", nextDue: "2026-09-17" });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ given_before_purchase: true });
    expect(
      await within(dialog).findByText(escapeRegExp(EN("serverErrors.nextDueShortGap"))),
    ).toBeInTheDocument();
    // The seller's tick survives the refusal.
    expect(within(dialog).getByRole("checkbox", { name: SELLER_BOX })).toBeChecked();
    await user.click(within(dialog).getByRole("checkbox", { name: CONFIRM_BOX }));
    await user.click(within(dialog).getByRole("button", { name: /Save event|Retry save/ }));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({
      date: "2026-09-15",
      next_due_date: "2026-09-17",
      given_before_purchase: true,
      next_due_short_acknowledged: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("renders the herd-round wording and the seller's hint in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?animal_id=3");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: TE("health.form.title") });
    // breeding-04: an animal deep link with no duty chooses no type.
    await chooseEventTypeTelugu(user, dialog);
    // health-fu-04: the box and its hint show for a date before the purchase.
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-09-15" },
    });
    expect(
      await within(dialog).findByText(TE("health.form.givenBeforePurchaseHint")),
    ).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-11-20" },
    });
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.nextDueLabel")), {
      target: { value: "2026-11-25" },
    });
    await user.click(within(dialog).getByText(TE("health.form.advancedTitle")));
    await pickOption(user, within(dialog).getByLabelText(TE("health.form.templateLabel")), /^PPR/);
    const warning = await within(dialog).findByTestId("health-next-due-short");
    const text = TE("health.form.nextDueShortWarningRepeat", { days: 5 });
    expect(text).not.toContain("{days}");
    expect(text).toContain("5");
    expect(warning).toHaveTextContent(text);

    fireEvent.change(within(dialog).getByLabelText(TE("health.form.nextDueLabel")), {
      target: { value: "2026-11-21" },
    });
    await waitFor(() =>
      expect(within(dialog).getByTestId("health-next-due-short")).toHaveTextContent(
        TE("health.form.nextDueShortWarningRepeatOne"),
      ));
  });
});
