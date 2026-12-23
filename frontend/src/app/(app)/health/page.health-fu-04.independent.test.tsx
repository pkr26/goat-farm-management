/**
 * Health form: a seller's dose (health-fu-04, independent verification).
 *
 * The implementer's tests pin the spec's scenarios. These aim at what they
 * leave open:
 * - the server re-reads the animal as farm-born after refusing the tick: the
 *   box goes, the tick goes with it, and the resend carries no flag;
 * - clearing the date (today) or switching the type away and back drops the
 *   tick; another bought animal starts unticked;
 * - a next-due confirmation ticked for one animal is asked again for another
 *   animal, and one ticked for one pen is asked again for another pen;
 * - a pen record refused for an animal bought after its date names that
 *   animal (and never says to tick the seller's box);
 * - the mis-tick sentence reads in Telugu, never mentions the withdrawal,
 *   and the withdrawal date stays on the form and on the record.
 *
 * The clock is pinned to 8 Dec 2026 (IST morning).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthAnimalOptionOut, ScheduleTemplateOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { GIVEN_BEFORE_PURCHASE_DATE_DETAIL } from "@/lib/server-error-phrases";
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

const TODAY = "2026-12-08";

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

/** Two growers bought in November, and a kid born on the farm. */
const BASE_ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "MALE_KIDS",
    movement_restricted: false, restriction_version: 1, purchase_date: "2026-11-10",
  },
  {
    id: 4, tag_number: "G-004", name: "Godavari", current_bucket: "MALE_KIDS",
    movement_restricted: false, restriction_version: 1, purchase_date: "2026-11-25",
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

function escapeRegExp(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

function setDate(dialog: HTMLElement, value: string, label = "Date (defaults to today)") {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
}

describe("HealthPage: a seller's dose (health-fu-04, independent)", () => {
  let recordBodies: Body[];
  let respond: (body: Body) => Response | undefined;
  let animals: HealthAnimalOptionOut[];
  let lookups: string[];

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`)); // 11:30 IST
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    respond = () => undefined;
    animals = BASE_ANIMALS.map((animal) => ({ ...animal }));
    lookups = [];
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
        lookups.push(q ?? "");
        const found = q?.startsWith("#")
          ? animals.filter((animal) => `#${animal.id}` === q)
          : animals;
        return HttpResponse.json({ animals: found, total: found.length, limit: 50, offset: 0 });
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
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        const ids = [11, 12];
        return HttpResponse.json({
          scope: "bucket", bucket: target.bucket ?? "MALE_KIDS", purchase_batch_id: null,
          task_id: null, round_component: null, target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 4), target_count: ids.length,
          max_targets: 250, has_more: false, matching_count: null, already_recorded_count: 0,
        });
      }),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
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
  // The tick follows the box
  // -------------------------------------------------------------------------
  it("hides the box and drops the tick when the server re-reads the animal as farm-born", async () => {
    // The server holds no purchase date for G-003 (corrected since the form
    // loaded): it refuses the tick, and the next lookup says so.
    respond = (body) => {
      if (body.given_before_purchase !== true) return undefined;
      animals = animals.map((animal) =>
        animal.id === 3 ? { ...animal, purchase_date: null } : animal);
      return HttpResponse.json(
        { detail: GIVEN_BEFORE_PURCHASE_DATE_DETAIL, code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    };
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-09-15");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 3, given_before_purchase: true });
    expect(
      await within(dialog).findByText(escapeRegExp(EN("serverErrors.beforePurchaseNotBought"))),
    ).toBeInTheDocument();
    // The lookup ran again and the box went with the purchase date.
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());

    // The form's own resend (the button reads "Retry save" after a refusal)
    // re-reads the form: no box, no flag.
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Retry save" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Retry save" }));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ animal_id: 3, date: "2026-09-15" });
    expect(recordBodies[1]).not.toHaveProperty("given_before_purchase");
  });

  it("drops the tick when the date is cleared to today, and sends no flag", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-09-15");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    setDate(dialog, "");
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 3, type: "DEWORMING" });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("drops the tick when the type moves to Treatment and back", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-09-15");
    await user.click(await within(dialog).findByRole("checkbox", { name: SELLER_BOX }));
    await chooseEventType(user, dialog, "Treatment");
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    await chooseEventType(user, dialog, "Deworming");
    expect(await within(dialog).findByRole("checkbox", { name: SELLER_BOX })).not.toBeChecked();
  });

  it("starts another bought animal unticked, and follows its own purchase date", async () => {
    const { user, dialog } = await openDialog(/G-003/, "Deworming");
    setDate(dialog, "2026-11-15");
    // 15 Nov is after G-003's purchase (10 Nov): the farm's own dose.
    expect(sellerBox(dialog)).not.toBeInTheDocument();
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-004/);
    // ...and before G-004's (25 Nov): the seller's box is offered, unticked.
    const box = await within(dialog).findByRole("checkbox", { name: SELLER_BOX });
    expect(box).not.toBeChecked();
    await user.click(box);
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    await waitFor(() => expect(sellerBox(dialog)).not.toBeInTheDocument());
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 3, date: "2026-11-15" });
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
  });

  it("never offers the box for a farm-born kid opened by a deep link", async () => {
    window.history.replaceState({}, "", "/health?animal_id=5");
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Deworming");
    setDate(dialog, "2026-09-15");
    await waitFor(() => expect(lookups).toContain("#5"));
    expect(sellerBox(dialog)).not.toBeInTheDocument();
  });

  // -------------------------------------------------------------------------
  // The next-due confirmation follows its target
  // -------------------------------------------------------------------------
  async function fillShortNextDue(user: User, dialog: HTMLElement) {
    setDate(dialog, "2026-12-01");
    fireEvent.change(within(dialog).getByLabelText("Next due date"), {
      target: { value: "2026-12-03" },
    });
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await pickOption(user, within(dialog).getByLabelText("Schedule/template name"), /^FMD/);
    fireEvent.change(within(dialog).getByLabelText("Next-due authority"), {
      target: { value: "Farm vet visit note" },
    });
  }

  it("asks the next-due confirmation again for another animal", async () => {
    const { user, dialog } = await openDialog();
    await fillShortNextDue(user, dialog);
    const confirm = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    await user.click(confirm);
    expect(confirm).toBeChecked();

    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-004/);
    const again = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    expect(again).not.toBeChecked();
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    await user.click(save);
    expect(recordBodies).toEqual([]);

    // Confirmed for G-004, the record goes with the vet's confirmation.
    await user.click(again);
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled());
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ animal_id: 4, next_due_short_acknowledged: true });
  });

  it("asks the next-due confirmation again for another pen", async () => {
    const { user, dialog } = await openDialog(null);
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await fillShortNextDue(user, dialog);
    const confirm = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    await user.click(confirm);
    expect(confirm).toBeChecked();
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeEnabled();

    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    const again = await within(dialog).findByRole("checkbox", { name: CONFIRM_BOX });
    expect(again).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeDisabled();
    expect(recordBodies).toEqual([]);
  });

  // -------------------------------------------------------------------------
  // The refusals
  // -------------------------------------------------------------------------
  it("names the animal when a pen record predates its purchase, and never offers the box", async () => {
    respond = () =>
      HttpResponse.json(
        { detail: "Health event cannot predate MK-12's recorded purchase date", code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    const { user, dialog } = await openDialog(null, "Deworming");
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    setDate(dialog, "2026-11-01");
    expect(sellerBox(dialog)).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const confirmPen = await within(dialog).findByRole("button", { name: "Confirm for 2 animals" });
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(confirmPen).toBeEnabled());
    await user.click(confirmPen);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("given_before_purchase");
    const message = EN("serverErrors.healthBeforePurchaseOther", { tag: "MK-12" });
    expect(message).toBe(
      "MK-12 was bought after this date, so it did not get this dose here. Check the date, or record the dose for the other animals one by one.",
    );
    expect(await within(dialog).findByText(escapeRegExp(message))).toBeInTheDocument();
    expect(within(dialog).queryByText(/tick ‘Given before this animal was bought’/)).toBeNull();
  });

  it("reads the mis-tick sentence in Telugu and keeps the seller's withdrawal date", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?animal_id=3");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: TE("health.form.title") });
    await chooseEventTypeTelugu(user, dialog, "DEWORMING");
    setDate(dialog, "2026-10-20", TE("health.form.dateLabel"));
    const box = await within(dialog).findByRole("checkbox", {
      name: TE("health.form.givenBeforePurchase"),
    });
    await user.click(box);
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.costLabel")), {
      target: { value: "90" },
    });
    await user.click(within(dialog).getByText(TE("health.form.advancedTitle")));
    const withdrawal = within(dialog).getByLabelText(TE("health.form.withdrawalLabel"));
    fireEvent.change(withdrawal, { target: { value: "2026-11-20" } });
    await user.click(within(dialog).getByRole("button", { name: TE("health.form.save") }));

    const error = await within(dialog).findByText(TE("health.validation.beforePurchaseOnlyDose"));
    expect(error).toHaveTextContent(
      "అమ్మకందారు వేసిన మోతాదును ఖర్చు, అనుమానిత వ్యాధి నమోదు లేకుండానే సేవ్ చేస్తాం. ఈ మోతాదు ఫారంలో వేసినదైతే, పెట్టెలో టిక్ తీసేయండి.",
    );
    // Never "clear the withdrawal date" (మందు అవశేష కాలం), as hfu-16 said.
    expect(error.textContent ?? "").not.toMatch(/అవశేష/);
    expect(recordBodies).toEqual([]);
    expect(withdrawal).toHaveValue("2026-11-20");

    // The seller's dose carries no cost: cleared, it is saved as the seller's
    // with the card's withdrawal date, which runs past the purchase.
    fireEvent.change(within(dialog).getByLabelText(TE("health.form.costLabel")), {
      target: { value: "" },
    });
    await user.click(within(dialog).getByRole("button", { name: TE("health.form.save") }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      animal_id: 3,
      type: "DEWORMING",
      date: "2026-10-20",
      withdrawal_until: "2026-11-20",
      given_before_purchase: true,
      cost: null,
    });
  });
});
