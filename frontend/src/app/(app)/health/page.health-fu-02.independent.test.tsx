/**
 * Health page, independent cases (health-fu-02): a pen treatment's set that
 * lists animals already given the product in the days before its date.
 *
 * The review flags them (role=alert above the list, a mark on each row), the
 * Confirm button waits for the vet's tick on that very review, "Use <date>"
 * moves the date box to the flagged dose's date and clears the review, and
 * another product the same day is only pointed out. A pen review with nothing
 * left says so and cannot be confirmed. The clock is pinned to 2026-12-02.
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
import { enumLabel } from "@/lib/enum-labels";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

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
const TODAY = "2026-12-02";
const YESTERDAY = "2026-12-01";
const ACK = "The vet ordered this repeat (or the next dose of a course)";
const ACK_TE = "పశువైద్యుడు మళ్లీ వేయమన్నారు (లేదా కోర్సులో తర్వాతి మోతాదు)";
const RECENT_DOSE_DETAIL =
  "Some of these animals already have this product recorded in the last 7 days; "
  + "confirm the vet ordered a repeat";
const SAME_DAY_REPEAT_DETAIL =
  "Some of these animals already have this product recorded for this date; review again";

const norm = (value: string) => value.trim().toLowerCase();

interface Dose {
  animal: number;
  type: string;
  date: string;
  product: string;
}

describe("HealthPage pen set recent doses, independent cases (health-fu-02)", () => {
  let pen: number[];
  let doses: Dose[];
  let recordBodies: Body[];
  let previewBodies: Body[];
  /** An older server: its preview has no recent_doses / same_day_other_products. */
  let olderServer: boolean;
  /** Doses another tablet records just before the next write reaches the server. */
  let racedDoses: Dose[];

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`)); // 11:30 IST
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.error).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    pen = Array.from({ length: 12 }, (_, index) => index + 1);
    doses = [];
    recordBodies = [];
    previewBodies = [];
    olderServer = false;
    racedDoses = [];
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
        doses.push(...racedDoses);
        racedDoses = [];
        const ids = body.expected_animal_ids as number[];
        const product = String(body.product_name ?? "");
        const date = String(body.date);
        const type = String(body.type);
        if (product.trim() && body.same_day_repeat_acknowledged !== true) {
          const mine = doses.filter((dose) => ids.includes(dose.animal) && dose.type === type
            && norm(dose.product) === norm(product));
          if (mine.some((dose) => dose.date === date)) {
            return HttpResponse.json(
              { detail: SAME_DAY_REPEAT_DETAIL, code: "STALE_STATE_CONFLICT" }, { status: 409 });
          }
          const recent = mine.some((dose) => dose.date >= addDays(date, -7) && dose.date < date);
          if (recent && body.recent_dose_acknowledged !== true) {
            return HttpResponse.json(
              { detail: RECENT_DOSE_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
          }
        }
        ids.forEach((animal) => doses.push({ animal, type, date, product }));
        return HttpResponse.json(ids.map((id) => ({ id: 5000 + id, animal_id: id })), {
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
        const recordedOn = (id: number) => check !== undefined && doses.some((dose) =>
          dose.animal === id && dose.type === check.type && dose.date === check.date
          && norm(dose.product) === norm(check.product_name));
        const remaining = include ? pen : pen.filter((id) => !recordedOn(id));
        const ids = remaining.slice(0, 250);
        const recent: RecentDoseOut[] = [];
        const others: SameDayOtherProductOut[] = [];
        if (check !== undefined && !include) {
          for (const id of ids) {
            const latest = doses
              .filter((dose) => dose.animal === id && dose.type === check.type
                && dose.date >= addDays(check.date, -7) && dose.date < check.date
                && norm(dose.product) === norm(check.product_name))
              .sort((a, b) => b.date.localeCompare(a.date))[0];
            if (latest) recent.push({ animal_id: id, date: latest.date, product_name: latest.product });
            const seen = new Set<string>();
            for (const dose of doses) {
              if (dose.animal !== id || dose.type !== check.type || dose.date !== check.date) continue;
              if (norm(dose.product) === norm(check.product_name) || seen.has(norm(dose.product))) {
                continue;
              }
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
          target_animal_ages_months: ids.map(() => 6),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: target.allow_partial === true ? remaining.length : null,
          already_recorded_count:
            check !== undefined && !include ? pen.filter((id) => recordedOn(id)).length : 0,
          recent_doses: recent,
          same_day_other_products: others,
        };
        if (olderServer) {
          const older: Record<string, unknown> = { ...preview };
          delete older.recent_doses;
          delete older.same_day_other_products;
          return HttpResponse.json(older);
        }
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

  async function openPenTreatment(product: string | null = PRODUCT, type = "Treatment") {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), type);
    if (product !== null) {
      await user.type(within(dialog).getByLabelText(/^Product (name|or check name)$/), product);
    }
    return { user, dialog };
  }

  async function openPenTreatmentTelugu(type: "TREATMENT" | "EXAM" = "TREATMENT") {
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
    await pickOption(user, within(dialog).getByLabelText("రకం"), enumLabel("eventType", type, "te"));
    await user.click(within(dialog).getByRole("radio", { name: "మొత్తం దొడ్డి" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "దొడ్డి *" }), "మగ పిల్లలు");
    return { user, dialog };
  }

  function review(dialog: HTMLElement) {
    return within(dialog).getByRole("button", { name: "Review target animals" });
  }

  async function settle() {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }

  it("an older server's preview without the new lists records the set as before", async () => {
    olderServer = true;
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).queryByTestId("health-recent-doses")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-other-product-same-day")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: TODAY, expected_animal_ids: pen });
    expect(recordBodies[0]).not.toHaveProperty("recent_dose_acknowledged");
  });

  it("names only the latest date when the flagged doses differ, so no line sends the crew to an older date", async () => {
    // Animals 1-3 had the product yesterday; animal 4 four days ago (one
    // sick kid treated on its own). A review moved to the older date cannot
    // see the doses recorded after it (the window looks back only), so the
    // warning must never tell the crew to set the date to the older one.
    const older = addDays(TODAY, -4);
    given([1, 2, 3], YESTERDAY);
    given([4], older);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    const warning = within(dialog).getByRole("alert");
    expect(warning).toHaveTextContent(`set the date to ${formatDate(YESTERDAY)}`);
    expect(warning).not.toHaveTextContent(`set the date to ${formatDate(older)}`);
    expect(warning).not.toHaveTextContent(`recorded on ${formatDate(older)}`);
    expect(within(dialog).getByRole("button", { name: `Use ${formatDate(YESTERDAY)}` }))
      .toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: `Use ${formatDate(older)}` }))
      .not.toBeInTheDocument();
  });

  it("a pen dosed whole yesterday needs the vet's tick again for every set", async () => {
    pen = Array.from({ length: 400 }, (_, index) => index + 1);
    given(pen, YESTERDAY);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    let confirm = await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `250 of these animals already have ${PRODUCT} recorded on ${formatDate(YESTERDAY)}.`,
    );
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      date: TODAY, recent_dose_acknowledged: true, expected_animal_ids: pen.slice(0, 250),
    });

    // The dialog stays for the next set; its review needs the tick again.
    await user.click(await within(dialog).findByRole("button", { name: "Review target animals" }));
    confirm = await within(dialog).findByRole("button", { name: "Confirm for 150 animals" });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `150 of these animals already have ${PRODUCT} recorded on ${formatDate(YESTERDAY)}.`,
    );
    expect(within(dialog).getByRole("checkbox", { name: ACK })).not.toBeChecked();
    expect(confirm).toBeDisabled();
    fireEvent.submit(confirm.closest("form")!);
    await settle();
    expect(recordBodies).toHaveLength(1);
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({
      recent_dose_acknowledged: true, expected_animal_ids: pen.slice(250),
    });
  });

  it("unticking disables Confirm again, and Enter in a text box sends nothing", async () => {
    given([2, 5], YESTERDAY);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    const box = within(dialog).getByRole("checkbox", { name: ACK });
    await user.click(box);
    expect(confirm).toBeEnabled();
    await user.click(box);
    expect(box).not.toBeChecked();
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Product name"), "{Enter}");
    await settle();
    expect(recordBodies).toEqual([]);
    // Each flagged row says when, and an unflagged one says nothing.
    expect(within(dialog).getByTestId("reviewed-recent-dose-2")).toHaveTextContent(
      `had ${PRODUCT} on ${formatDate(YESTERDAY)}`,
    );
    expect(within(dialog).queryByTestId("reviewed-recent-dose-3")).not.toBeInTheDocument();
  });

  it("'Use <date>' takes the tick away, sends nothing and reviews again on that date", async () => {
    pen = Array.from({ length: 400 }, (_, index) => index + 1);
    given(pen.slice(0, 250), YESTERDAY);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await user.click(within(dialog).getByRole("button", { name: `Use ${formatDate(YESTERDAY)}` }));
    expect(recordBodies).toEqual([]);
    expect(within(dialog).getByLabelText("Date (defaults to today)")).toHaveValue(YESTERDAY);
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();

    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 150 animals" });
    expect(previewBodies.at(-1)).toMatchObject({
      repeat_check: { type: "TREATMENT", date: YESTERDAY, product_name: PRODUCT },
      allow_partial: true,
    });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ date: YESTERDAY, expected_animal_ids: pen.slice(250) });
    expect(recordBodies[0]).not.toHaveProperty("recent_dose_acknowledged");
  });

  it("a write refused because another tablet recorded yesterday's set clears the review; the next one flags them", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).queryByTestId("health-recent-doses")).not.toBeInTheDocument();
    racedDoses = pen.slice(0, 4).map((animal) => ({
      animal, type: "TREATMENT", date: YESTERDAY, product: PRODUCT,
    }));
    await user.click(confirm);
    expect(await within(dialog).findByText(
      "Not saved: some of these animals already have this medicine recorded in the last 7 days. "
        + "Check the date; tick the box only if the vet ordered a repeat.",
      { exact: false },
    )).toHaveAttribute("role", "alert");
    expect(review(dialog)).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();

    await user.click(review(dialog));
    const again = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).getByTestId("health-recent-dose-warning")).toHaveTextContent(
      `4 of these animals already have ${PRODUCT} recorded on ${formatDate(YESTERDAY)}.`,
    );
    expect(again).toBeDisabled();
    expect(recordBodies).toHaveLength(1);
  });

  it("a retyped product the same day is pointed out without a tick; typing the recorded name leaves them out", async () => {
    pen = Array.from({ length: 300 }, (_, index) => index + 1);
    given(pen.slice(0, 250), TODAY, "Oxytet LA");
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByTestId("health-other-product-same-day")).toHaveTextContent(
      `250 of these animals have Oxytet LA recorded for ${formatDate(TODAY)}. If it is the same `
        + "medicine, type that name so they drop out.",
    );
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();
    expect(confirm).toBeEnabled();

    const productBox = within(dialog).getByLabelText("Product name");
    await user.clear(productBox);
    await user.type(productBox, "Oxytet LA");
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 50 animals" });
    expect(within(dialog).queryByTestId("health-other-product-same-day")).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `250 animals here already have Oxytet LA recorded for ${formatDate(TODAY)} and are left out.`,
    );
  });

  it("a pen with nothing left cannot be confirmed; another date reviews again", async () => {
    given(pen, TODAY);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 0 animals" });
    expect(within(dialog).getByTestId("health-nothing-left")).toHaveTextContent(
      `Nothing left to record: every animal here already has ${PRODUCT} recorded for `
        + `${formatDate(TODAY)}.`,
    );
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Product name"), "{Enter}");
    await settle();
    expect(recordBodies).toEqual([]);

    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: addDays(TODAY, -10) },
    });
    expect(review(dialog)).toBeEnabled();
    expect(within(dialog).queryByTestId("health-nothing-left")).not.toBeInTheDocument();
  });

  it("reads the refusal, the other-product note and the nothing-left sentence in Telugu", async () => {
    pen = [1, 2, 3];
    given([1], TODAY, "Oxytet LA");
    const { user, dialog } = await openPenTreatmentTelugu();
    await user.type(within(dialog).getByLabelText("మందు పేరు"), PRODUCT);
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const date = formatDate(TODAY, "te");
    expect(await within(dialog).findByTestId("health-other-product-same-day")).toHaveTextContent(
      `వీటిలో 1 మేకకు ${date} న Oxytet LA నమోదై ఉంది. అదే మందు అయితే, ఆ పేరునే టైప్ చేయండి; `
        + "అప్పుడు అది లిస్టు నుండి తప్పుకుంటుంది.",
    );
    expect(within(dialog).queryByRole("checkbox", { name: ACK_TE })).not.toBeInTheDocument();

    // A raced refusal, in Telugu.
    racedDoses = [{ animal: 2, type: "TREATMENT", date: YESTERDAY, product: PRODUCT }];
    await user.click(within(dialog).getByRole("button", { name: "3 మేకల కోసం నిర్ధారించండి" }));
    expect(await within(dialog).findByText(
      "నమోదు కాలేదు: వీటిలో కొన్ని మేకలకు గత 7 రోజుల్లో ఇదే మందు నమోదై ఉంది. తేదీ సరిచూడండి; "
        + "పశువైద్యుడు మళ్లీ వేయమంటేనే పెట్టెను టిక్ చేయండి.",
      { exact: false },
    )).toHaveAttribute("role", "alert");
  });

  it("names the box 'మందు లేదా పరీక్ష పేరు' for an exam and says nothing is left in Telugu", async () => {
    pen = [1, 2];
    given(pen, TODAY, "FAMACHA check", "EXAM");
    const { user, dialog } = await openPenTreatmentTelugu("EXAM");
    await user.type(within(dialog).getByLabelText("మందు లేదా పరీక్ష పేరు"), "FAMACHA check");
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    expect(await within(dialog).findByTestId("health-nothing-left")).toHaveTextContent(
      `నమోదు చేయాల్సింది ఏమీ లేదు: ఇక్కడి ప్రతి మేకకు ${formatDate(TODAY, "te")} న FAMACHA check `
        + "ఇప్పటికే నమోదైంది.",
    );
    expect(within(dialog).getByRole("button", { name: "0 మేకల కోసం నిర్ధారించండి" })).toBeDisabled();
    expect(recordBodies).toEqual([]);
  });
});

/**
 * Round 2: the server flags a dose within 7 days of the review's date on
 * either side (a review dated back sees the doses recorded after it), and
 * the writer refuses the same window without the tick.
 */
describe("HealthPage pen set recent doses, independent cases round 2 (health-fu-02)", () => {
  let pen: number[];
  let doses: Dose[];
  let recordBodies: Body[];
  let previewBodies: Body[];
  let racedDoses: Dose[];

  const enDate = (iso: string) => formatDate(iso, "en");
  const inWindow = (doseDate: string, on: string) =>
    doseDate !== on && doseDate >= addDays(on, -7) && doseDate <= addDays(on, 7);

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`)); // 11:30 IST
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.error).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    pen = Array.from({ length: 12 }, (_, index) => index + 1);
    doses = [];
    recordBodies = [];
    previewBodies = [];
    racedDoses = [];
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
        doses.push(...racedDoses);
        racedDoses = [];
        const ids = body.expected_animal_ids as number[];
        const product = String(body.product_name ?? "");
        const date = String(body.date);
        const type = String(body.type);
        if (product.trim() && body.same_day_repeat_acknowledged !== true) {
          const mine = doses.filter((dose) => ids.includes(dose.animal) && dose.type === type
            && norm(dose.product) === norm(product));
          if (mine.some((dose) => dose.date === date)) {
            return HttpResponse.json(
              { detail: SAME_DAY_REPEAT_DETAIL, code: "STALE_STATE_CONFLICT" }, { status: 409 });
          }
          if (mine.some((dose) => inWindow(dose.date, date))
            && body.recent_dose_acknowledged !== true) {
            return HttpResponse.json(
              { detail: RECENT_DOSE_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
          }
        }
        ids.forEach((animal) => doses.push({ animal, type, date, product }));
        return HttpResponse.json(ids.map((id) => ({ id: 5000 + id, animal_id: id })), {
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
        const recordedOn = (id: number) => check !== undefined && doses.some((dose) =>
          dose.animal === id && dose.type === check.type && dose.date === check.date
          && norm(dose.product) === norm(check.product_name));
        const remaining = include ? pen : pen.filter((id) => !recordedOn(id));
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
            if (latest) recent.push({ animal_id: id, date: latest.date, product_name: latest.product });
            const seen = new Set<string>();
            for (const dose of doses) {
              if (dose.animal !== id || dose.type !== check.type || dose.date !== check.date) continue;
              if (norm(dose.product) === norm(check.product_name) || seen.has(norm(dose.product))) {
                continue;
              }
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
          target_animal_ages_months: ids.map(() => 6),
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

  async function openPenTreatment(product: string = PRODUCT) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), product);
    return { user, dialog };
  }

  function review(dialog: HTMLElement) {
    return within(dialog).getByRole("button", { name: "Review target animals" });
  }

  function dateBox(dialog: HTMLElement) {
    return within(dialog).getByLabelText("Date (defaults to today)");
  }

  async function settle() {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }

  it("a review dated back names the later dose, and 'Use' moves the date forward keeping the details", async () => {
    // Animal 1 had the product five days ago and yesterday; animal 2 only
    // five days ago. Reviewed three days back, the latest flagged dose is
    // yesterday, after the review's date.
    const five = addDays(TODAY, -5);
    const three = addDays(TODAY, -3);
    given([1], five);
    given([1, 2], YESTERDAY);
    given([3], five);
    const { user, dialog } = await openPenTreatment();
    await user.type(within(dialog).getByLabelText("Dose"), "1 ml per 10 kg");
    fireEvent.change(dateBox(dialog), { target: { value: three } });
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(previewBodies.at(-1)).toMatchObject({
      repeat_check: { type: "TREATMENT", date: three, product_name: PRODUCT },
    });
    const warning = within(dialog).getByRole("alert");
    expect(warning).toHaveTextContent(
      `3 of these animals already have ${PRODUCT} recorded on ${enDate(YESTERDAY)}. `
        + `If you are finishing that treatment, set the date to ${enDate(YESTERDAY)}.`,
    );
    expect(warning).not.toHaveTextContent(enDate(five));
    expect(within(dialog).getByTestId("reviewed-recent-dose-1")).toHaveTextContent(
      `had ${PRODUCT} on ${enDate(YESTERDAY)}`,
    );
    expect(within(dialog).getByTestId("reviewed-recent-dose-3")).toHaveTextContent(
      `had ${PRODUCT} on ${enDate(five)}`,
    );
    expect(within(dialog).queryByTestId("reviewed-recent-dose-4")).not.toBeInTheDocument();
    expect(confirm).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: `Use ${enDate(YESTERDAY)}` }));
    expect(dateBox(dialog)).toHaveValue(YESTERDAY);
    expect(within(dialog).getByLabelText("Product name")).toHaveValue(PRODUCT);
    expect(within(dialog).getByLabelText("Dose")).toHaveValue("1 ml per 10 kg");
    expect(recordBodies).toEqual([]);

    // On yesterday's date animals 1 and 2 drop out; animal 3 (five days ago)
    // is still flagged and still needs the tick.
    await user.click(review(dialog));
    const next = await within(dialog).findByRole("button", { name: "Confirm for 10 animals" });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `1 of these animals already has ${PRODUCT} recorded on ${enDate(five)}.`,
    );
    expect(next).toBeDisabled();
    fireEvent.submit(next.closest("form")!);
    await settle();
    expect(recordBodies).toEqual([]);
  });

  it("a recent dose and another product the same day: both are said, only the vet's tick unlocks", async () => {
    given([1, 2], YESTERDAY);
    given([5, 6, 7], TODAY, "Oxytet LA");
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).getByTestId("health-recent-dose-warning")).toHaveTextContent(
      `2 of these animals already have ${PRODUCT} recorded on ${enDate(YESTERDAY)}.`,
    );
    expect(within(dialog).getByTestId("health-other-product-same-day")).toHaveTextContent(
      `3 of these animals have Oxytet LA recorded for ${enDate(TODAY)}.`,
    );
    // One tick only: the vet's repeat.
    expect(within(dialog).getAllByRole("checkbox", { name: ACK })).toHaveLength(1);
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      date: TODAY, product_name: PRODUCT, expected_animal_ids: pen, recent_dose_acknowledged: true,
    });
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Health event recorded for 12 animals."));
  });

  it("a tick does not survive a change of pen, even back to the same pen", async () => {
    given([4], YESTERDAY);
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Foundation");
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    expect(within(dialog).queryByRole("checkbox", { name: ACK })).not.toBeInTheDocument();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).getByRole("checkbox", { name: ACK })).not.toBeChecked();
    expect(confirm).toBeDisabled();
    fireEvent.submit(confirm.closest("form")!);
    await settle();
    expect(recordBodies).toEqual([]);
  });

  it("a raced refusal for a recent dose, then the vet's tick on the next review records the set", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    const confirm = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(within(dialog).queryByTestId("health-recent-doses")).not.toBeInTheDocument();
    // Another tablet saves animals 1-3 under yesterday meanwhile.
    racedDoses = [1, 2, 3].map((animal) => ({
      animal, type: "TREATMENT", date: YESTERDAY, product: PRODUCT,
    }));
    await user.click(confirm);
    expect(await within(dialog).findByText(
      "Not saved: some of these animals already have this medicine recorded in the last 7 days.",
      { exact: false },
    )).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();

    await user.click(review(dialog));
    const again = await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(again).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: ACK }));
    await user.click(again);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ recent_dose_acknowledged: true, expected_animal_ids: pen });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Health event recorded for 12 animals."));
  });

  it("reads one flagged animal, its row, 'Use' and the tick in Telugu", async () => {
    pen = [1, 2, 3];
    given([2], YESTERDAY);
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
    await pickOption(user, within(dialog).getByLabelText("రకం"), enumLabel("eventType", "TREATMENT", "te"));
    await user.click(within(dialog).getByRole("radio", { name: "మొత్తం దొడ్డి" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "దొడ్డి *" }), "మగ పిల్లలు");
    await user.type(within(dialog).getByLabelText("మందు పేరు"), PRODUCT);
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const confirm = await within(dialog).findByRole("button", { name: "3 మేకల కోసం నిర్ధారించండి" });
    const date = formatDate(YESTERDAY, "te");
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `వీటిలో 1 మేకకు ${date} న ${PRODUCT} ఇప్పటికే నమోదైంది. ఆ చికిత్స పూర్తి చేస్తుంటే, `
        + `తేదీని ${date} గా మార్చండి. పశువైద్యుడు మళ్లీ వేయమంటేనే మళ్లీ వేయండి.`,
    );
    expect(within(dialog).getByTestId("reviewed-recent-dose-2")).toHaveTextContent(
      `${date} న ${PRODUCT} వేశారు`,
    );
    expect(within(dialog).getByRole("button", { name: `${date} తేదీ వాడండి` })).toBeInTheDocument();
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: ACK_TE }));
    expect(confirm).toBeEnabled();
  });
});
