/**
 * Health form: recording doses (hfu-16).
 *
 * - A vet next-due date only days after a vaccine or deworming dose (30 Nov
 *   typed for 30 Dec after a 28 Nov FMD dose) put the kid in the 1 Dec
 *   booster round three days after its first dose. The form now warns when
 *   the gap is under the programme's threshold (the server's
 *   next_due_short_gap_days: 18 days for FMD, 14 for PPR or deworming) and
 *   saves only once "The vet set this date" is ticked; a server refusal
 *   (409) shows the same box.
 * - A seller's dose dated before the animal's purchase date was refused, so
 *   the kids' rounds asked for a second live dose. "Given before this animal
 *   was bought" sends given_before_purchase, and the chronology refusal
 *   says to tick it. health-fu-04: the box shows only for a bought animal
 *   (G-003 was bought on 10 Nov 2026) and a date before its purchase, so the
 *   seller's-dose cases enter the seller's date before ticking it.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { ScheduleTemplateOut } from "@/api/generated/models";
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

const TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 1,
    name: "FMD",
    timing_note: "Every 6 months",
    event_type: "VACCINE",
    next_due_short_gap_days: 18,
    booster_round: true,
  },
  {
    id: 2,
    name: "PPR",
    timing_note: "Core vaccine",
    event_type: "VACCINE",
    next_due_short_gap_days: 14,
    booster_round: false,
  },
  {
    id: 3,
    name: "Deworming",
    timing_note: "Every 3 months",
    event_type: "DEWORMING",
    next_due_short_gap_days: 14,
    booster_round: false,
  },
];

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const CHRONOLOGY_DETAIL = "Health event cannot predate G-003's recorded purchase date";

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("HealthPage recording doses (hfu-16)", () => {
  let recordBodies: Body[];
  let respond: (body: Body) => Response | undefined;
  let templates: ScheduleTemplateOut[];

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    respond = () => undefined;
    templates = TEMPLATES;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({
          animals: [
            // health-fu-04: the seller's box needs the purchase date.
            {
              id: 3,
              tag_number: "G-003",
              name: "Kaveri",
              current_bucket: "MALE_KIDS",
              purchase_date: "2026-11-10",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const custom = respond(body);
        if (custom !== undefined) return custom;
        return HttpResponse.json([{ id: 900, animal_id: body.animal_id }], { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    window.history.replaceState({}, "", "/health");
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    // breeding-04: the record type is chosen (Vaccination was the old default).
    await chooseEventType(user, dialog);
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    return { user, dialog };
  }

  /** The dose with the vet's next-due date, as the operator enters it. */
  async function enterVetDate(
    user: User,
    dialog: HTMLElement,
    { programme, date, nextDue }: { programme: RegExp; date: string; nextDue: string },
  ) {
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: date } });
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: nextDue },
    });
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), programme);
    fireEvent.change(within(dialog).getByLabelText("Next-due authority"), {
      target: { value: "Farm vet visit note" },
    });
  }

  it("warns about a vet date two days after an FMD dose and saves only once confirmed", async () => {
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });

    const warning = await within(dialog).findByTestId("health-next-due-short");
    expect(warning).toHaveAttribute("data-tone", "warning");
    expect(warning).toHaveTextContent(EN("health.form.nextDueShortWarning", { days: 2 }));
    expect(warning).toHaveTextContent(
      "The vet's next-due date is only 2 days after this dose. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose. Check the date before saving.",
    );
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute("aria-describedby", "next-due-short-warning");
    await user.click(save);
    expect(recordBodies).toEqual([]);

    await user.click(within(dialog).getByRole("checkbox", { name: "The vet set this date" }));
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      date: "2026-11-28",
      next_due_date: "2026-11-30",
      schedule_template_name: "FMD",
      next_due_short_acknowledged: true,
    });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("asks again after the dates change, and says nothing about a plausible date", async () => {
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    const confirm = await within(dialog).findByRole("checkbox", { name: "The vet set this date" });
    await user.click(confirm);
    expect(confirm).toBeChecked();

    // Still close (17 days, FMD's threshold is 18): the tick was for 30 Nov.
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-12-15" },
    });
    const again = await within(dialog).findByRole("checkbox", { name: "The vet set this date" });
    expect(again).not.toBeChecked();
    expect(within(dialog).getByTestId("health-next-due-short")).toHaveTextContent(
      EN("health.form.nextDueShortWarning", { days: 17 }),
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeDisabled();

    // The intended date: no warning, no flag.
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-12-30" },
    });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-next-due-short")).not.toBeInTheDocument(),
    );
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ next_due_date: "2026-12-30" });
    expect(recordBodies[0]).not.toHaveProperty("next_due_short_acknowledged");
  });

  it("words a programme with no booster round by the herd rounds, one day in the singular", async () => {
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^PPR/, date: "2026-11-01", nextDue: "2026-11-02" });
    expect(await within(dialog).findByTestId("health-next-due-short")).toHaveTextContent(
      "The vet's next-due date is only 1 day after this dose. From that date the herd rounds ask for this dose again. Check the date before saving.",
    );
    // PPR's threshold is 14 days: 14 days later is no slip.
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-11-15" },
    });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-next-due-short")).not.toBeInTheDocument(),
    );
  });

  it("shows the box when the server refuses a close date the programme list did not flag", async () => {
    // A programme list from before the threshold field: the server's 409 is
    // then the first word of it.
    templates = TEMPLATES.map((item) => ({ ...item, next_due_short_gap_days: 1 }));
    respond = (body) =>
      body.next_due_short_acknowledged === true
        ? undefined
        : HttpResponse.json(
            { detail: NEXT_DUE_SHORT_GAP_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
    const { user, dialog } = await openDialog();
    await enterVetDate(user, dialog, { programme: /^FMD/, date: "2026-11-28", nextDue: "2026-11-30" });
    expect(within(dialog).queryByTestId("health-next-due-short")).not.toBeInTheDocument();

    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(await within(dialog).findByText(new RegExp(EN("serverErrors.nextDueShortGap").replace(/[.]/g, "\\."))))
      .toBeInTheDocument();
    const warning = await within(dialog).findByTestId("health-next-due-short");
    expect(warning).toHaveTextContent(EN("health.form.nextDueShortWarning", { days: 2 }));
    const save = within(dialog).getByRole("button", { name: /Save event|Retry save/ });
    expect(save).toBeDisabled();

    await user.click(within(dialog).getByRole("checkbox", { name: "The vet set this date" }));
    await user.click(save);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ next_due_short_acknowledged: true });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("sends a seller's dose with its flag, only while the box applies", async () => {
    const { user, dialog } = await openDialog();
    // health-fu-04: the box shows once the date is before the purchase.
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: "2026-09-15" } });
    const box = await within(dialog).findByRole("checkbox", {
      name: "Given before this animal was bought (seller's record)",
    });
    expect(within(dialog).getByText(EN("health.form.givenBeforePurchaseHint"))).toBeInTheDocument();
    await user.click(box);
    fireEvent.change(within(dialog).getByLabelText("Notes"), {
      target: { value: "Seller's vaccination card" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "animal",
      animal_id: 3,
      type: "VACCINE",
      date: "2026-09-15",
      given_before_purchase: true,
    });
  });

  it("drops the seller's box for a treatment and for a pen, and never sends it there", async () => {
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(
      await within(dialog).findByRole("checkbox", {
        name: "Given before this animal was bought (seller's record)",
      }),
    );
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    expect(
      within(dialog).queryByRole("checkbox", {
        name: "Given before this animal was bought (seller's record)",
      }),
    ).not.toBeInTheDocument();
    // Back to a vaccine: the earlier tick does not come back with it.
    await pickOption(user, within(dialog).getByLabelText("Type"), "Vaccination");
    expect(
      within(dialog).getByRole("checkbox", {
        name: "Given before this animal was bought (seller's record)",
      }),
    ).not.toBeChecked();
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    expect(
      within(dialog).queryByRole("checkbox", {
        name: "Given before this animal was bought (seller's record)",
      }),
    ).not.toBeInTheDocument();
  });

  it("refuses a seller's dose with a cost before sending it", async () => {
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    await user.click(
      await within(dialog).findByRole("checkbox", {
        name: "Given before this animal was bought (seller's record)",
      }),
    );
    fireEvent.change(within(dialog).getByLabelText(/total cost/i), { target: { value: "120" } });
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    expect(
      await within(dialog).findByText(EN("health.validation.beforePurchaseOnlyDose")),
    ).toBeInTheDocument();
    expect(recordBodies).toEqual([]);
  });

  it("says to tick the seller's box when a date before the purchase is refused", async () => {
    respond = () =>
      HttpResponse.json({ detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });
    const { user, dialog } = await openDialog();
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), { target: { value: "2026-09-15" } });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
    // health-fu-04: the date is checked first (a farm dose mis-dated before
    // the purchase must not be saved as the seller's).
    expect(
      await within(dialog).findByText(
        new RegExp(
          "This date is before the animal was bought\\. Check the date first: if the farm gave this dose, correct it\\. Only for a dose the seller gave, tick ‘Given before this animal was bought’\\.",
        ),
      ),
    ).toBeInTheDocument();
  });

  it("names the animal when a treatment dated before the purchase is refused", async () => {
    // The box is not offered for a treatment (nor a pen, a batch or a linked
    // duty), so the refusal must not ask to tick it here.
    respond = () =>
      HttpResponse.json({ detail: CHRONOLOGY_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: "2026-09-15" },
    });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    // health-fu-04: the refusal names the animal the server named.
    expect(
      await within(dialog).findByText(
        new RegExp(
          EN("serverErrors.healthBeforePurchaseOther", { tag: "G-003" }).replace(
            /[.()?*+[\]{}|^$\\]/g,
            "\\$&",
          ),
        ),
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/tick ‘Given before this animal was bought’\./)).toBeNull();
  });

  it("renders the warning, the confirmation and the seller's box in Telugu", async () => {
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
    // health-fu-04: the box shows for a date before G-003's purchase.
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-09-15" },
    });
    expect(
      await within(dialog).findByRole("checkbox", { name: TE("health.form.givenBeforePurchase") }),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(TE("health.form.givenBeforePurchaseHint"))).toBeInTheDocument();
    expect(TE("health.form.givenBeforePurchase")).toBe(
      "ఈ మేకను కొనక ముందే వేశారు (అమ్మకందారు రికార్డు)",
    );

    fireEvent.change(within(dialog).getByLabelText(TE("health.form.dateLabel")), {
      target: { value: "2026-11-28" },
    });
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.nextDueLabel")), {
      target: { value: "2026-11-30" },
    });
    await user.click(within(dialog).getByText(TE("health.form.advancedTitle")));
    await pickOption(
      user,
      within(dialog).getByLabelText(TE("health.form.templateLabel")),
      /^FMD/,
    );
    const warning = await within(dialog).findByTestId("health-next-due-short");
    expect(warning).toHaveTextContent(
      "పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత 2 రోజులకే ఉంది. ఆ తేదీ ఉన్న నెల బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది (తేదీ 8వ తారీఖు తర్వాత అయితే వచ్చే నెల రౌండ్), కానీ డోసు పడిన రెండు వారాల లోపు ఎప్పుడూ చూపించదు. సేవ్ చేసే ముందు తేదీని సరిచూడండి.",
    );
    expect(
      within(dialog).getByRole("checkbox", { name: "ఈ తేదీని పశువైద్యుడే చెప్పారు" }),
    ).not.toBeChecked();
  });
});
