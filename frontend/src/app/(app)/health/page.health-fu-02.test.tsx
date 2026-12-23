/**
 * Health page: a pen treatment's sets continued another day, or retyped under
 * another product name, are flagged (health-fu-02).
 *
 * hfu-10 tracks an unlinked pen treatment's sets by their type, date and
 * product, and the date box defaults to today. A pen of 400 male kids whose
 * set 1 (250) was recorded as Oxytetracycline LA yesterday, reviewed today,
 * listed the same 250 as "not yet recorded" with no left-out line: dosing the
 * list gave them a second dose and left 150 untreated. The review now flags
 * the animals with the product recorded within 7 days of its date (before or
 * after it), names the latest such date, offers "Use <that date>", and keeps
 * Confirm disabled until the vet's tick; another product recorded the same
 * day is pointed out. A pen review with nothing left says so and cannot be
 * confirmed.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthBulkTargetPreviewOut,
  RecentDoseOut,
  SameDayOtherProductOut,
} from "@/api/generated/models";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { RECENT_DOSE_DETAIL } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventTypeTelugu } from "@/test/explicit-choices";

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

const PRODUCT = "Oxytetracycline LA";
const CAP_DETAIL = "Bulk health scope exceeds 250 animals; split it into smaller reviewed sets";
const SAME_DAY_REPEAT_DETAIL =
  "Some of these animals already have this product recorded for this date; review again";
/** The pinned farm day (Asia/Kolkata): D2. */
const D2 = "2026-12-02";
const D1 = "2026-12-01";
const ACK = "The vet ordered this repeat (or the next dose of a course)";

const norm = (product: string) => product.trim().toLowerCase();
/** The server's recent-dose window: 7 days either side, the day itself apart. */
const inWindow = (doseDate: string, on: string) =>
  doseDate !== on && doseDate >= addDays(on, -7) && doseDate <= addDays(on, 7);

interface Dose {
  animal: number;
  type: string;
  date: string;
  product: string;
}

describe("HealthPage pen sets continued another day or retyped (health-fu-02)", () => {
  let pen: number[];
  let doses: Dose[];
  let recordBodies: Body[];
  let previewBodies: Body[];
  /** An older server: the preview reports no recent doses, the writer still refuses. */
  let previewHidesRecent: boolean;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${D2}T06:00:00Z`)); // 11:30 IST
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    pen = Array.from({ length: 400 }, (_, index) => index + 1);
    doses = [];
    recordBodies = [];
    previewBodies = [];
    previewHidesRecent = false;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = body.expected_animal_ids as number[];
        const product = String(body.product_name ?? "");
        const date = String(body.date);
        const type = String(body.type);
        if (product.trim() && body.same_day_repeat_acknowledged !== true) {
          const sameDay = doses.some((dose) => ids.includes(dose.animal) && dose.type === type
            && dose.date === date && norm(dose.product) === norm(product));
          if (sameDay) {
            return HttpResponse.json(
              { detail: SAME_DAY_REPEAT_DETAIL, code: "STALE_STATE_CONFLICT" }, { status: 409 });
          }
          const recent = doses.some((dose) => ids.includes(dose.animal) && dose.type === type
            && inWindow(dose.date, date) && norm(dose.product) === norm(product));
          if (recent && body.recent_dose_acknowledged !== true) {
            return HttpResponse.json(
              { detail: RECENT_DOSE_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
          }
        }
        ids.forEach((animal) => doses.push({ animal, type, date, product }));
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), {
          status: 201,
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        const check = target.repeat_check as
          | { type: string; date: string; product_name: string }
          | undefined;
        const include = target.include_same_day_repeats === true;
        const recordedOn = (id: number) =>
          check !== undefined && doses.some((dose) => dose.animal === id
            && dose.type === check.type && dose.date === check.date
            && norm(dose.product) === norm(check.product_name));
        const remaining = include ? pen : pen.filter((id) => !recordedOn(id));
        if (remaining.length > 250 && target.allow_partial !== true) {
          return HttpResponse.json(
            { detail: CAP_DETAIL, code: "STANDING_QUOTA_CONFLICT" }, { status: 409 });
        }
        const ids = remaining.slice(0, 250);
        const recent: RecentDoseOut[] = [];
        const others: SameDayOtherProductOut[] = [];
        if (check !== undefined && !include) {
          for (const id of ids) {
            const latest = doses
              .filter((dose) => dose.animal === id && dose.type === check.type
                && inWindow(dose.date, check.date)
                && norm(dose.product) === norm(check.product_name))
              .sort((a, b) => b.date.localeCompare(a.date))[0];
            if (latest && !previewHidesRecent) {
              recent.push({ animal_id: id, date: latest.date, product_name: latest.product });
            }
            const seen = new Set<string>();
            for (const dose of doses) {
              if (dose.animal !== id || dose.type !== check.type || dose.date !== check.date) continue;
              if (!dose.product.trim() || norm(dose.product) === norm(check.product_name)) continue;
              if (seen.has(norm(dose.product))) continue;
              seen.add(norm(dose.product));
              others.push({ animal_id: id, product_name: dose.product });
            }
          }
        }
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 5),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: target.allow_partial === true ? remaining.length : null,
          already_recorded_count:
            check !== undefined && !include ? pen.filter((id) => recordedOn(id)).length : 0,
          recent_doses: recent,
          same_day_other_products: others,
        };
        return HttpResponse.json(preview);
      }),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function given(animals: number[], date: string, product = PRODUCT, type = "TREATMENT") {
    animals.forEach((animal) => doses.push({ animal, type, date, product }));
  }

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  /** Opens the record dialog for a whole-pen treatment of Male kids. */
  async function openPenTreatment(
    product: string | null = PRODUCT,
    type: string | RegExp = "Treatment",
  ) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), type);
    if (product !== null) await user.type(within(dialog).getByLabelText("Product name"), product);
    return { user, dialog };
  }

  function review(dialog: HTMLElement) {
    return within(dialog).getByRole("button", { name: "Review target animals" });
  }

  it("flags a set continued the next day and waits for the vet's tick", async () => {
    given(pen.slice(0, 250), D1);
    const { user, dialog } = await openPenTreatment();
    expect(within(dialog).getByLabelText("Date (defaults to today)")).toHaveValue(D2);
    await user.click(review(dialog));

    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    const warning = within(dialog).getByTestId("health-recent-dose-warning");
    expect(within(dialog).getByRole("alert")).toBe(warning);
    expect(warning).toHaveTextContent(
      `250 of these animals already have ${PRODUCT} recorded on ${formatDate(D1)}. If you are `
        + `finishing that treatment, set the date to ${formatDate(D1)}. Dose them again only if `
        + "the vet ordered a repeat.",
    );
    // Above the list, and every listed animal is marked with its dose.
    const list = within(dialog).getByRole("list", { name: "Reviewed target animals" });
    expect(
      warning.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    for (const id of [1, 125, 250]) {
      expect(within(list).getByTestId(`reviewed-recent-dose-${id}`)).toHaveTextContent(
        `had ${PRODUCT} on ${formatDate(D1)}`,
      );
    }
    // medicine-register: the form now asks when a backdated set's doses were
    // given (dosed_on), so the hint no longer asks the crew to count the
    // withdrawal by hand.
    expect(within(dialog).getByTestId("health-use-recent-date-hint")).toHaveTextContent(
      `This set is then saved under ${formatDate(D1)}. The form then asks when the doses `
        + "were given, so the withdrawal counts from that day.",
    );

    expect(confirm).toBeDisabled();
    // The form cannot be submitted around the disabled button either.
    fireEvent.submit(confirm.closest("form")!);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(recordBodies).toEqual([]);

    const box = within(dialog).getByRole("checkbox", { name: ACK });
    expect(box).not.toBeChecked();
    await user.click(box);
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      date: D2, product_name: PRODUCT, recent_dose_acknowledged: true,
      expected_animal_ids: pen.slice(0, 250),
    });
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Health event recorded for 250 animals."));
  });

  it("'Use D1' clears the review; the next review leaves the 250 out", async () => {
    given(pen.slice(0, 250), D1);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });

    await user.click(within(dialog).getByRole("button", { name: `Use ${formatDate(D1)}` }));
    expect(within(dialog).getByLabelText("Date (defaults to today)")).toHaveValue(D1);
    expect(review(dialog)).toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-recent-dose-warning")).not.toBeInTheDocument();

    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 150 animals" });
    expect(previewBodies[1]).toMatchObject({
      repeat_check: { type: "TREATMENT", date: D1, product_name: PRODUCT },
      allow_partial: true,
    });
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `250 animals here already have ${PRODUCT} recorded for ${formatDate(D1)} and are left out.`,
    );
    expect(within(dialog).queryByTestId("health-recent-dose-warning")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: D1, expected_animal_ids: pen.slice(250) });
    expect(recordBodies[0]).not.toHaveProperty("recent_dose_acknowledged");
  });

  it("names every flagged animal and only the latest date when the dates differ", async () => {
    pen = pen.slice(0, 6);
    given([1, 2, 3], D1);
    given([4], addDays(D2, -4));
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 6 animals" });
    // One sentence: the four flagged animals and the latest date. No line
    // sends the crew to the older date, behind the doses given after it.
    const warning = within(dialog).getByTestId("health-recent-dose-warning");
    expect(warning).toHaveTextContent(
      `4 of these animals already have ${PRODUCT} recorded on ${formatDate(D1)}. If you are `
        + `finishing that treatment, set the date to ${formatDate(D1)}. Dose them again only if `
        + "the vet ordered a repeat.",
    );
    expect(warning).not.toHaveTextContent(formatDate(addDays(D2, -4)));
    // "Use" offers the latest date; each row keeps its own.
    expect(within(dialog).getByRole("button", { name: `Use ${formatDate(D1)}` })).toBeInTheDocument();
    expect(
      within(dialog).queryByRole("button", { name: `Use ${formatDate(addDays(D2, -4))}` }),
    ).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("reviewed-recent-dose-4")).toHaveTextContent(
      `had ${PRODUCT} on ${formatDate(addDays(D2, -4))}`,
    );
    expect(within(dialog).queryByTestId("reviewed-recent-dose-5")).not.toBeInTheDocument();
  });

  it("says one flagged animal in the singular", async () => {
    pen = pen.slice(0, 6);
    given([5], D1);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 6 animals" });
    expect(within(dialog).getByTestId("health-recent-dose-warning")).toHaveTextContent(
      `1 of these animals already has ${PRODUCT} recorded on ${formatDate(D1)}. If you are `
        + `finishing that treatment, set the date to ${formatDate(D1)}. Dose it again only if `
        + "the vet ordered a repeat.",
    );
  });

  it("a review dated back behind today's set flags it; 'Use' today leaves nothing to record", async () => {
    pen = pen.slice(0, 20);
    given(pen, D2);
    const { user, dialog } = await openPenTreatment();
    const dateBox = within(dialog).getByLabelText("Date (defaults to today)");
    await user.clear(dateBox);
    await user.type(dateBox, D1);
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 20 animals" });
    expect(previewBodies[0]).toMatchObject({ repeat_check: { date: D1 } });
    expect(within(dialog).getByTestId("health-recent-dose-warning")).toHaveTextContent(
      `20 of these animals already have ${PRODUCT} recorded on ${formatDate(D2)}.`,
    );
    expect(within(dialog).getByTestId("reviewed-recent-dose-7")).toHaveTextContent(
      `had ${PRODUCT} on ${formatDate(D2)}`,
    );
    // Today's date needs no "count the withdrawal from today" hint.
    expect(within(dialog).queryByTestId("health-use-recent-date-hint")).not.toBeInTheDocument();
    expect(confirm).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: `Use ${formatDate(D2)}` }));
    expect(dateBox).toHaveValue(D2);
    await user.click(review(dialog));
    const empty = await within(dialog).findByRole("button", { name: "Confirm for 0 animals" });
    expect(within(dialog).getByTestId("health-nothing-left")).toBeInTheDocument();
    expect(empty).toBeDisabled();
    expect(recordBodies).toEqual([]);
  });

  it("points out a set retyped under another name the same day, with no tick", async () => {
    given(pen.slice(0, 250), D2);
    const { user, dialog } = await openPenTreatment("Oxytet LA");
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByTestId("health-other-product-same-day")).toHaveTextContent(
      `250 of these animals have ${PRODUCT} recorded for ${formatDate(D2)}. If it is the same `
        + "medicine, type that name so they drop out.",
    );
    expect(within(dialog).queryByTestId("health-recent-dose-warning")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("recent_dose_acknowledged");
  });

  it("says one animal with another product in the singular", async () => {
    pen = pen.slice(0, 3);
    given([2], D2, "Meloxicam");
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 3 animals" });
    expect(within(dialog).getByTestId("health-other-product-same-day")).toHaveTextContent(
      `1 of these animals has Meloxicam recorded for ${formatDate(D2)}. If it is the same `
        + "medicine, type that name so it drops out.",
    );
  });

  it("a pen with nothing left says so and cannot be confirmed", async () => {
    pen = pen.slice(0, 30);
    given(pen, D2);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 0 animals" });
    expect(within(dialog).getByTestId("health-nothing-left")).toHaveTextContent(
      `Nothing left to record: every animal here already has ${PRODUCT} recorded for `
        + `${formatDate(D2)}.`,
    );
    expect(
      within(dialog).queryByText("No active animals are in this reviewed target."),
    ).not.toBeInTheDocument();
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    fireEvent.submit(confirm.closest("form")!);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(recordBodies).toEqual([]);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("records a vet-ordered repeat on day 3 after the tick", async () => {
    pen = pen.slice(0, 40);
    const dayOne = addDays(D2, -2);
    given(pen, dayOne);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 40 animals" });
    expect(within(dialog).getByTestId("health-recent-dose-warning")).toHaveTextContent(
      `40 of these animals already have ${PRODUCT} recorded on ${formatDate(dayOne)}.`,
    );
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await user.click(confirm);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(recordBodies).toHaveLength(1);
    expect(recordBodies[0]).toMatchObject({
      date: D2, recent_dose_acknowledged: true, expected_animal_ids: pen,
    });
    expect(toast.success).toHaveBeenCalledWith("Health event recorded for 40 animals.");
  });

  it("a tick belongs to one review: a new review needs it again", async () => {
    pen = pen.slice(0, 40);
    given(pen, D1);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 40 animals" });
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    // The product changes and changes back: a new review, the box is clear.
    await user.type(within(dialog).getByLabelText("Product name"), "X");
    await user.type(within(dialog).getByLabelText("Product name"), "{Backspace}");
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 40 animals" });
    expect(within(dialog).getByRole("checkbox", { name: ACK })).not.toBeChecked();
    expect(confirm).toBeDisabled();
  });

  it("an older review the server refuses for a recent dose says why and clears the review", async () => {
    previewHidesRecent = true;
    pen = pen.slice(0, 40);
    given(pen, D1);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 40 animals" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Not saved: some of these animals already have this medicine recorded in the last 7 days. "
        + "Check the date; tick the box only if the vet ordered a repeat.",
    );
    expect(review(dialog)).toBeInTheDocument();
    expect(recordBodies).toHaveLength(1);
    expect(recordBodies[0]).not.toHaveProperty("recent_dose_acknowledged");
  });

  it("marks the product box when a pen above 250 is reviewed without a product", async () => {
    const { user, dialog } = await openPenTreatment(null);
    await user.click(review(dialog));
    const message =
      "Enter the product name: a pen of more than 250 animals is recorded in sets, "
      + "and the product is how the sets are tracked.";
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Product name")).toHaveAttribute("aria-invalid", "true"));
    expect(within(dialog).getByLabelText("Product name")).toHaveAccessibleDescription(message);
    // Naming it clears the mark, and the review runs.
    await user.type(within(dialog).getByLabelText("Product name"), PRODUCT);
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByLabelText("Product name")).not.toHaveAttribute("aria-invalid");
  });

  it("names the box 'Product or check name' for an exam or a dung check", async () => {
    const { user, dialog } = await openPenTreatment(null, "Clinical exam");
    expect(within(dialog).getByLabelText("Product or check name")).toBeInTheDocument();
    await pickOption(user, within(dialog).getByLabelText("Type"), "Fecal exam");
    expect(within(dialog).getByLabelText("Product or check name")).toBeInTheDocument();
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    expect(within(dialog).getByLabelText("Product name")).toBeInTheDocument();
  });

  it("reads the warning, the row mark, the tick and the button in Telugu", async () => {
    pen = pen.slice(0, 3);
    given(pen, D1);
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    await screen.findByText("నమోదుల చిట్టా");
    await user.click(await screen.findByRole("button", { name: "నమోదు చేర్చు" }));
    const dialog = await screen.findByRole("dialog", { name: "ఆరోగ్య నమోదు చేర్చు" });
    await chooseEventTypeTelugu(user, dialog, "TREATMENT");
    await user.click(within(dialog).getByRole("radio", { name: "మొత్తం దొడ్డి" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "దొడ్డి *" }), "మగ పిల్లలు");
    await user.type(within(dialog).getByLabelText("మందు పేరు"), PRODUCT);
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const date = formatDate(D1, "te");
    expect(await within(dialog).findByTestId("health-recent-dose-warning")).toHaveTextContent(
      `వీటిలో 3 మేకలకు ${date} న ${PRODUCT} ఇప్పటికే నమోదైంది. ఆ చికిత్స పూర్తి చేస్తుంటే, `
        + `తేదీని ${date} గా మార్చండి. పశువైద్యుడు మళ్లీ వేయమంటేనే మళ్లీ వేయండి.`,
    );
    expect(within(dialog).getByTestId("reviewed-recent-dose-1")).toHaveTextContent(
      `${date} న ${PRODUCT} వేశారు`,
    );
    expect(
      within(dialog).getByRole("checkbox", {
        name: "పశువైద్యుడు మళ్లీ వేయమన్నారు (లేదా కోర్సులో తర్వాతి మోతాదు)",
      }),
    ).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: `${date} తేదీ వాడండి` })).toBeInTheDocument();
  });
});
