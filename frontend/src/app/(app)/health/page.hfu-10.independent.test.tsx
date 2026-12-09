/**
 * hfu-10 independent verification: a pen treatment with no round recorded in
 * sets on the health page.
 *
 * A whole-bucket event with no linked duty and a product name is reviewed in
 * sets of at most 250, tracked by its type, date and product. These cases aim
 * at what the implementer's own page tests do not pin:
 *
 * - a herd round (health-05) and a purchase batch never send the pen-set
 *   fields, even with a product typed, and the round keeps its own copy;
 * - a pen of at most 250 with a product is one set: the dialog closes, the
 *   write carries the review's date, and no acknowledgement;
 * - a blank date box holds the set's date after set 1;
 * - the "second dose" box is cleared by a date change and by a scope change;
 * - after a SAME_DAY_REPEAT refusal the next review leaves out what the other
 *   tablet recorded, with the left-out note;
 * - a fully recorded pen never writes anything;
 * - the set note, the product prompt, the repeat refusal and the second-dose
 *   cap read in Telugu.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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
const SAME_DAY_REPEAT_SCOPE_DETAIL =
  "A second dose the same day can be reviewed for at most 250 animals of a pen at once";
const EMPTY_SNAPSHOT_DETAIL = "Bulk health events require a non-empty reviewed target snapshot";

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

describe("HealthPage pen treatment in sets, independent cases (hfu-10)", () => {
  /** The pen's animal ids; a test may shrink it. */
  let pen: number[];
  let recordBodies: Body[];
  let previewBodies: Body[];
  /** Animal id -> the lower-cased products recorded for it on the review date. */
  let recorded: Map<number, string[]>;
  /** Before refusing the next write, another tablet records these. */
  let otherTabletRecords: number[] | null;
  /** The server counts more left out than it reports (already_recorded_count null). */
  let leftOutUnknown: boolean;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    pen = Array.from({ length: 260 }, (_, index) => index + 1);
    recordBodies = [];
    previewBodies = [];
    recorded = new Map();
    otherTabletRecords = null;
    leftOutUnknown = false;
    const mark = (ids: number[], product: string) =>
      ids.forEach((id) => recorded.set(id, [...(recorded.get(id) ?? []), product.toLowerCase()]));
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({
          batches: [{ id: 2, active_quarantine_animal_count: 12 }],
          total: 1, limit: 50, offset: 0,
        })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdTask)),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        task_id: 12, task_status: "PENDING", initialized: true,
        snapshot_at: "2026-11-20T05:00:00Z", required_components: ["PPR"],
        total_targets: 260, excluded_targets: 0, covered_targets: 0,
        remaining_units: 260, available_additions: 0, limit: 50, offset: 0, targets: [],
      })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        const ids = (body.expected_animal_ids ?? []) as number[];
        const product = String(body.product_name ?? "");
        if (body.scope === "bucket" && ids.length === 0) {
          return HttpResponse.json(
            { detail: EMPTY_SNAPSHOT_DETAIL, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
        }
        if (otherTabletRecords !== null) {
          mark(otherTabletRecords, product);
          otherTabletRecords = null;
        }
        const repeated = ids.some((id) =>
          (recorded.get(id) ?? []).includes(product.toLowerCase()));
        if (body.task_id == null && product && repeated && body.same_day_repeat_acknowledged !== true) {
          return HttpResponse.json(
            { detail: SAME_DAY_REPEAT_DETAIL, code: "STALE_STATE_CONFLICT" },
            { status: 409 },
          );
        }
        if (product) mark(ids, product);
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), {
          status: 201,
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        if (target.scope === "batch") {
          const ids = Array.from({ length: 12 }, (_, index) => 900 + index);
          const preview: HealthBulkTargetPreviewOut = {
            scope: "batch", bucket: null, purchase_batch_id: 2, task_id: null,
            round_component: null, target_animal_ids: ids,
            target_animals: ids.map((id) => ({ id, tag_number: `Q-${id}`, name: null })),
            target_animal_ages_months: ids.map(() => 8), target_count: ids.length,
            max_targets: 1000, has_more: false, matching_count: null,
            already_recorded_count: 0,
          };
          return HttpResponse.json(preview);
        }
        const check = target.repeat_check as { product_name: string } | undefined;
        const product = check?.product_name.toLowerCase();
        const done = (id: number) =>
          product !== undefined && (recorded.get(id) ?? []).includes(product);
        const include = target.include_same_day_repeats === true;
        const remaining = include ? pen : pen.filter((id) => !done(id));
        if (remaining.length > 250 && target.allow_partial !== true) {
          return HttpResponse.json(
            {
              detail: include ? SAME_DAY_REPEAT_SCOPE_DETAIL : CAP_DETAIL,
              code: "STANDING_QUOTA_CONFLICT",
            },
            { status: 409 },
          );
        }
        const ids = remaining.slice(0, 250);
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: target.bucket as HealthBulkTargetPreviewOut["bucket"],
          purchase_batch_id: null, task_id: (target.task_id ?? null) as number | null,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 5),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: target.allow_partial === true ? remaining.length : null,
          already_recorded_count:
            check !== undefined && !include
              ? leftOutUnknown ? null : pen.filter((id) => done(id)).length
              : 0,
        };
        return HttpResponse.json(preview);
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    return { user, dialog };
  }

  /** A treatment of the whole Male kids pen with the product typed. */
  async function openPenTreatment(product: string | null = PRODUCT) {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    if (product !== null) await user.type(within(dialog).getByLabelText("Product name"), product);
    return { user, dialog };
  }

  function review(dialog: HTMLElement, name = "Review target animals") {
    return within(dialog).getByRole("button", { name });
  }

  it("a herd round never sends the pen-set fields and keeps its own set copy, even with a product", async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } },
    );
    const productBox = within(dialog).getByLabelText("Product name");
    await user.clear(productBox);
    await user.type(productBox, "Raksha PPR");

    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(previewBodies).toEqual([{
      scope: "bucket", bucket: "MALE_KIDS", task_id: 12, round_component: "PPR",
      allow_partial: true,
    }]);
    expect(within(dialog).getByTestId("health-chunk-progress")).toHaveTextContent(
      "Reviewing 250 of the 260 animals on this round's list in Male kids that still need PPR.",
    );
    expect(within(dialog).queryByTestId("health-already-recorded")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-include-same-day-repeats")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Confirm for 250 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    expect(recordBodies[0]).toMatchObject({ task_id: 12, product_name: "Raksha PPR" });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      "Health event recorded for 250 animals. More listed animals in this pen still need it.",
    ));
    expect(await within(dialog).findByTestId("health-chunk-next")).toHaveTextContent(
      "Saved for 250 animals. More animals on this round's list in Male kids still need PPR: "
        + "review the next set.",
    );
  });

  it("a purchase batch with a product reviews its whole quarantine set as before", async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("radio", { name: "Purchase batch" }));
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: "Purchase batch *" }),
      "Batch #2 — 12 active in quarantine",
    );
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), PRODUCT);
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 12 animals" });
    expect(previewBodies).toEqual([{ scope: "batch", purchase_batch_id: 2 }]);
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 12 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    expect(recordBodies[0]).toMatchObject({ scope: "batch", date: farmToday() });
  });

  it("a pen of at most 250 with a product is one set: the dialog closes after it", async () => {
    pen = pen.slice(0, 40);
    const { user, dialog } = await openPenTreatment(`  ${PRODUCT} `);
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 40 animals" });
    expect(previewBodies).toEqual([{
      scope: "bucket", bucket: "MALE_KIDS",
      repeat_check: { type: "TREATMENT", date: farmToday(), product_name: PRODUCT },
      include_same_day_repeats: false, allow_partial: true,
    }]);
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-already-recorded")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 40 animals" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(recordBodies).toHaveLength(1);
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket", product_name: PRODUCT, date: farmToday(), task_id: null,
      expected_animal_ids: pen,
    });
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    expect(toast.success).toHaveBeenCalledWith("Health event recorded for 40 animals.");
  });

  it("a cleared date box holds the set's date after set 1, and the next set is reviewed for it", async () => {
    const { user, dialog } = await openPenTreatment();
    const dateBox = within(dialog).getByLabelText("Date (defaults to today)");
    expect(dateBox).toHaveValue(farmToday());
    await user.clear(dateBox);
    expect(dateBox).toHaveValue("");
    await user.click(review(dialog));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    await within(dialog).findByTestId("health-chunk-next");
    expect(dateBox).toHaveValue(farmToday());
    // Filling the box did not hide the set note (it is the same treatment).
    expect(within(dialog).getByTestId("health-chunk-next")).toHaveTextContent("Saved for 250 animals.");
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 10 animals" });
    expect(previewBodies[1]).toEqual(previewBodies[0]);
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 10 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ date: farmToday(), expected_animal_ids: pen.slice(250) });
  });

  it("the second-dose box is cleared by a date change and by a scope change", async () => {
    pen.slice(0, 20).forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 240 animals" });
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `20 animals here already have ${PRODUCT} recorded for ${formatDate(farmToday())} `
        + "and are left out.",
    );
    await user.click(within(dialog).getByTestId("health-include-same-day-repeats"));
    expect(within(dialog).getByTestId("health-include-same-day-repeats")).toBeChecked();

    // Another date is another treatment: the box goes.
    const yesterday = new Date(`${farmToday()}T00:00:00Z`);
    yesterday.setUTCDate(yesterday.getUTCDate() - 1);
    const dateBox = within(dialog).getByLabelText("Date (defaults to today)");
    await user.clear(dateBox);
    await user.type(dateBox, yesterday.toISOString().slice(0, 10));
    expect(within(dialog).queryByTestId("health-include-same-day-repeats")).not.toBeInTheDocument();
    await user.clear(dateBox);
    await user.type(dateBox, farmToday());
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 240 animals" });
    expect(previewBodies.at(-1)).toMatchObject({
      include_same_day_repeats: false, allow_partial: true,
    });

    // Ticked again, then a trip to Single animal and back clears it too.
    await user.click(within(dialog).getByTestId("health-include-same-day-repeats"));
    await user.click(within(dialog).getByRole("radio", { name: "Single animal" }));
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    expect(within(dialog).queryByTestId("health-include-same-day-repeats")).not.toBeInTheDocument();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 240 animals" });
    expect(previewBodies.at(-1)).toMatchObject({
      include_same_day_repeats: false, allow_partial: true,
    });
    expect(recordBodies).toEqual([]);
  });

  it("after a same-day refusal the next review leaves out what the other tablet recorded", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    otherTabletRecords = pen.slice(100, 105);
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Some of these animals already have this product recorded for this date. "
        + "Review the pen again.",
    );
    expect(recordBodies).toHaveLength(1);

    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `5 animals here already have ${PRODUCT} recorded for ${formatDate(farmToday())} `
        + "and are left out.",
    );
    expect(within(dialog).getByTestId("health-chunk-progress")).toHaveTextContent(
      `Reviewing 250 of the 255 animals in Male kids not yet recorded for ${PRODUCT} on `
        + `${formatDate(farmToday())}.`,
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 250 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1].expected_animal_ids).toEqual([...pen.slice(0, 100), ...pen.slice(105, 255)]);
    expect(recordBodies[1]).not.toHaveProperty("same_day_repeat_acknowledged");
    expect(await within(dialog).findByTestId("health-chunk-next")).toHaveTextContent(
      `Saved for 250 animals. More animals in Male kids are not yet recorded for ${PRODUCT}: `
        + "review the next set.",
    );
  });

  it("words the left-out note for one animal and for an uncounted number", async () => {
    pen.slice(0, 1).forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    expect(await within(dialog).findByTestId("health-already-recorded")).toHaveTextContent(
      `1 animal here already has ${PRODUCT} recorded for ${formatDate(farmToday())} `
        + "and is left out.",
    );

    leftOutUnknown = true;
    await user.type(within(dialog).getByLabelText("Product name"), " ");
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `Animals here that already have ${PRODUCT} recorded for ${formatDate(farmToday())} `
        + "are left out.",
    );
    // The second-dose box is still offered for an uncounted number.
    expect(within(dialog).getByTestId("health-include-same-day-repeats")).not.toBeChecked();
  });

  it("a pen already fully recorded writes nothing", async () => {
    pen = pen.slice(0, 30);
    pen.forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    expect(await within(dialog).findByTestId("health-already-recorded")).toHaveTextContent(
      `30 animals here already have ${PRODUCT} recorded for ${formatDate(farmToday())} `
        + "and are left out.",
    );
    const confirm = within(dialog).getByRole("button", { name: /Confirm for 0 animals/ });
    // health-fu-02: the review says nothing is left, and its button is
    // disabled (it used to send an empty set the server refused).
    expect(within(dialog).getByTestId("health-nothing-left")).toHaveTextContent(
      `Nothing left to record: every animal here already has ${PRODUCT} recorded for `
        + `${formatDate(farmToday())}.`,
    );
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    // Whatever the dialog says, no animal gets a second record.
    expect(recordBodies).toEqual([]);
    expect(
      recordBodies.filter((body) => ((body.expected_animal_ids ?? []) as number[]).length > 0),
    ).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("reads the set note, the product prompt and both refusals in Telugu", async () => {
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
    // breeding-04: the record type is chosen (టీకా was the old default).
    await chooseEventTypeTelugu(user, dialog);
    await user.click(within(dialog).getByRole("radio", { name: "మొత్తం దొడ్డి" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "దొడ్డి *" }), "మగ పిల్లలు");
    const reviewTe = () =>
      within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" });

    // No product: the pen-sets prompt, never the quota sentence.
    await user.click(reviewTe());
    // health-fu-02: the banner and the product box both say it.
    const prompts = await within(dialog).findAllByRole("alert");
    expect(prompts).toHaveLength(2);
    for (const prompt of prompts) {
      expect(prompt).toHaveTextContent(
        "మందు పేరు రాయండి: 250 కంటే ఎక్కువ మేకలు ఉన్న దొడ్డిలో నమోదును విడతలుగా చేస్తారు",
      );
      expect(prompt).not.toHaveTextContent("పరిమితి నిండింది");
    }
    expect(within(dialog).getByLabelText("మందు పేరు")).toHaveAttribute("aria-invalid", "true");

    await user.type(within(dialog).getByLabelText("మందు పేరు"), PRODUCT);
    await user.click(reviewTe());
    await user.click(
      await within(dialog).findByRole("button", { name: "250 మేకల కోసం నిర్ధారించండి" }));
    expect(await within(dialog).findByTestId("health-chunk-next")).toHaveTextContent(
      `250 మేకలకు నమోదు సేవ్ అయింది. మగ పిల్లలు దొడ్డిలో ఇంకా కొన్ని మేకలకు ${PRODUCT} నమోదు కాలేదు: `
        + "తర్వాతి విడతను సమీక్షించండి.",
    );

    // The other tablet records the rest meanwhile: the repeat refusal.
    await user.click(reviewTe());
    otherTabletRecords = pen.slice(250, 252);
    await user.click(
      await within(dialog).findByRole("button", { name: "10 మేకల కోసం నిర్ధారించండి" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "ఈ మేకల్లో కొన్నింటికి ఈ తేదీన ఈ మందు ఇప్పటికే నమోదైంది.",
    );

    // A second dose for the whole 260 pen: the second-dose cap.
    await user.click(reviewTe());
    await within(dialog).findByRole("button", { name: "8 మేకల కోసం నిర్ధారించండి" });
    await user.click(within(dialog).getByTestId("health-include-same-day-repeats"));
    await user.click(reviewTe());
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "అదే రోజు రెండో మోతాదును ఒక దొడ్డిలో ఒకేసారి 250 మేకలకు మాత్రమే నమోదు చేయవచ్చు",
    );
  });
});
