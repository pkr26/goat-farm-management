/**
 * Health page: a pen treatment of more than 250 animals with no round is
 * recorded in sets (hfu-10).
 *
 * A review carries at most 250 animals. The vet orders oxytetracycline LA
 * (a meat withdrawal) for 260 male kids: the whole-bucket review used to be
 * refused with "A limit for this farm is full", the only way left was 260
 * single-animal entries, and the treatment went unrecorded, so the males
 * could be sold mid-withdrawal. Now a whole-bucket event with no linked duty
 * and a product name is reviewed in sets tracked by its type, date and
 * product: the animals already recorded with it that day drop out of the
 * next review (a closed and reopened dialog included), and a second dose the
 * same day needs its own box.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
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

/** 260 male kids: ids 1..260. */
const PEN = Array.from({ length: 260 }, (_, index) => index + 1);

describe("HealthPage pen treatment recorded in sets (hfu-10)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  /** Animal id -> the products recorded for it today (lower-cased). */
  let recorded: Map<number, string[]>;
  let refuseNextRecord: boolean;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    recorded = new Map();
    refuseNextRecord = false;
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
        if (refuseNextRecord) {
          refuseNextRecord = false;
          return HttpResponse.json(
            { detail: SAME_DAY_REPEAT_DETAIL, code: "STALE_STATE_CONFLICT" },
            { status: 409 },
          );
        }
        const ids = body.expected_animal_ids as number[];
        const product = String(body.product_name ?? "").toLowerCase();
        ids.forEach((id) => recorded.set(id, [...(recorded.get(id) ?? []), product]));
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), {
          status: 201,
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        const check = target.repeat_check as { product_name: string } | undefined;
        const product = check?.product_name.toLowerCase();
        const done = (id: number) =>
          product !== undefined && (recorded.get(id) ?? []).includes(product);
        const include = target.include_same_day_repeats === true;
        const remaining = include ? PEN : PEN.filter((id) => !done(id));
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
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: null,
          round_component: null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `MK-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 5),
          target_count: ids.length, max_targets: 250,
          has_more: remaining.length > ids.length,
          matching_count: target.allow_partial === true ? remaining.length : null,
          already_recorded_count:
            check !== undefined && !include ? PEN.filter((id) => done(id)).length : 0,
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

  /** Opens the record dialog for a treatment of the whole Male kids pen. */
  async function openPenTreatment(product: string | null = PRODUCT) {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    if (product !== null) await user.type(within(dialog).getByLabelText("Product name"), product);
    return { user, dialog };
  }

  function review(dialog: HTMLElement) {
    return within(dialog).getByRole("button", { name: "Review target animals" });
  }

  const today = () => farmToday();
  const repeatCheck = () => ({ type: "TREATMENT", date: today(), product_name: PRODUCT });

  it("records a 260 pen in sets: set 1 keeps the details and clears the cost, the next review lists the 10", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.type(within(dialog).getByLabelText(/^Dose/), "5 ml");
    await user.type(within(dialog).getByLabelText(/^Total cost/), "3900");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    await user.type(within(dialog).getByLabelText("Product lot/batch"), "OXY-LOT-3");

    await user.click(review(dialog));
    expect(await within(dialog).findByTestId("health-chunk-progress")).toHaveTextContent(
      `Reviewing 250 of the 260 animals in Male kids not yet recorded for ${PRODUCT} on `
        + `${formatDate(today())}. Record this set, then review the next one.`,
    );
    expect(within(dialog).queryByTestId("health-already-recorded")).not.toBeInTheDocument();
    expect(previewBodies).toEqual([{
      scope: "bucket", bucket: "MALE_KIDS", repeat_check: repeatCheck(),
      include_same_day_repeats: false, allow_partial: true,
    }]);

    await user.click(within(dialog).getByRole("button", { name: "Confirm for 250 animals" }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket", bucket: "MALE_KIDS", type: "TREATMENT", product_name: PRODUCT,
      date: today(), dose: "5 ml", product_lot: "OXY-LOT-3", cost: 3900, task_id: null,
      expected_animal_ids: PEN.slice(0, 250),
    });
    expect(recordBodies[0]).not.toHaveProperty("same_day_repeat_acknowledged");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Health event recorded for 250 animals."));

    // The dialog stays open for the next set with every detail but the cost.
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
    const note = await within(dialog).findByTestId("health-chunk-next");
    expect(note).toHaveTextContent(
      `Saved for 250 animals. More animals in Male kids are not yet recorded for ${PRODUCT}: `
        + "review the next set.",
    );
    expect(note).toHaveTextContent("The cost box is empty again");
    expect(within(dialog).getByLabelText(/^Total cost/)).toHaveValue("");
    expect(within(dialog).getByLabelText(/^Dose/)).toHaveValue("5 ml");
    expect(within(dialog).getByLabelText("Product lot/batch")).toHaveValue("OXY-LOT-3");
    expect(within(dialog).getByLabelText("Product name")).toHaveValue(PRODUCT);
    expect(pushMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();

    // The next review leaves the 250 just recorded out: it is the last set.
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 10 animals" });
    expect(previewBodies[1]).toEqual(previewBodies[0]);
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
      `250 animals here already have ${PRODUCT} recorded for ${formatDate(today())} `
        + "and are left out.",
    );
    // The left-out animals can be included only by saying it is a second dose.
    expect(within(dialog).getByTestId("health-include-same-day-repeats")).not.toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Confirm for 10 animals" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(recordBodies).toHaveLength(2);
    expect(recordBodies[1]).toMatchObject({
      product_name: PRODUCT, dose: "5 ml", product_lot: "OXY-LOT-3", cost: null,
      expected_animal_ids: PEN.slice(250),
    });
    expect(toast.success).toHaveBeenLastCalledWith("Health event recorded for 10 animals.");
  });

  it("a dialog reopened after set 1 reviews only the animals not yet recorded", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    await within(dialog).findByTestId("health-chunk-next");

    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const reopened = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(reopened).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(reopened).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(reopened).getByLabelText("Type"), "Treatment");
    await user.type(within(reopened).getByLabelText("Product name"), PRODUCT);
    await user.click(review(reopened));
    await within(reopened).findByRole("button", { name: "Confirm for 10 animals" });
    expect(previewBodies[1]).toEqual(previewBodies[0]);
  });

  it("without a product, a pen above 250 asks for the product instead of 'a limit is full'", async () => {
    const { user, dialog } = await openPenTreatment(null);
    await user.click(review(dialog));
    // health-fu-02: the banner and the product box both say it.
    const alerts = await within(dialog).findAllByRole("alert");
    expect(alerts).toHaveLength(2);
    for (const alert of alerts) {
      expect(alert).toHaveTextContent(
        "Enter the product name: a pen of more than 250 animals is recorded in sets, "
          + "and the product is how the sets are tracked.",
      );
      expect(alert).not.toHaveTextContent("A limit for this farm is full");
    }
    expect(within(dialog).getByLabelText("Product name")).toHaveAttribute("aria-invalid", "true");
    expect(previewBodies).toEqual([{ scope: "bucket", bucket: "MALE_KIDS" }]);

    // Naming the product turns the next review into a set review.
    await user.type(within(dialog).getByLabelText("Product name"), PRODUCT);
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(previewBodies[1]).toMatchObject({ repeat_check: repeatCheck(), allow_partial: true });
  });

  it("changing the product, type or date clears the review", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    await user.type(within(dialog).getByLabelText("Product name"), " 200");
    expect(review(dialog)).toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(previewBodies[1]).toMatchObject({
      repeat_check: { ...repeatCheck(), product_name: `${PRODUCT} 200` },
    });

    await pickOption(user, within(dialog).getByLabelText("Type"), "Vitamin / supplement");
    expect(review(dialog)).toBeInTheDocument();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(previewBodies[2]).toMatchObject({ repeat_check: { type: "VITAMIN" } });

    const yesterday = new Date(`${today()}T00:00:00Z`);
    yesterday.setUTCDate(yesterday.getUTCDate() - 1);
    const dateBox = within(dialog).getByLabelText("Date (defaults to today)");
    await user.clear(dateBox);
    await user.type(dateBox, yesterday.toISOString().slice(0, 10));
    expect(review(dialog)).toBeInTheDocument();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 250 animals" });
    expect(previewBodies[3]).toMatchObject({
      repeat_check: { date: yesterday.toISOString().slice(0, 10) },
    });
    expect(recordBodies).toEqual([]);
  });

  it("clears the review and says why when the pen was recorded meanwhile", async () => {
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    refuseNextRecord = true;
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 250 animals" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Some of these animals already have this product recorded for this date. "
        + "Review the pen again.",
    );
    expect(review(dialog)).toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
  });

  it("a second dose the same day is one ticked, whole review sent with its acknowledgement", async () => {
    // The morning dose: the first 200 have it already, 60 do not.
    PEN.slice(0, 200).forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
    const { user, dialog } = await openPenTreatment();
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: "Confirm for 60 animals" });
    const box = within(dialog).getByTestId("health-include-same-day-repeats");
    expect(
      within(dialog).getByRole("checkbox", {
        name: "Include them: this is a second dose the same day",
      }),
    ).toBe(box);

    await user.click(box);
    expect(box).toBeChecked();
    expect(review(dialog)).toBeInTheDocument();
    // The whole pen is more than one set: nothing would drop out of a next
    // review, so the second dose cannot be recorded in sets.
    await user.click(review(dialog));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "A second dose the same day can be recorded for at most 250 animals of a pen at once",
    );
    expect(previewBodies[1]).toEqual({
      scope: "bucket", bucket: "MALE_KIDS", repeat_check: repeatCheck(),
      include_same_day_repeats: true, allow_partial: false,
    });
    expect(recordBodies).toEqual([]);

    // A changed product is another treatment: the box is cleared.
    await user.type(within(dialog).getByLabelText("Product name"), "X");
    expect(within(dialog).queryByTestId("health-include-same-day-repeats")).not.toBeInTheDocument();
  });

  it("records a ticked second dose for a pen of at most 250 with the acknowledgement", async () => {
    PEN.splice(200);
    try {
      PEN.forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
      const { user, dialog } = await openPenTreatment();
      await user.click(review(dialog));
      await within(dialog).findByRole("button", { name: "Confirm for 0 animals" });
      expect(within(dialog).getByTestId("health-already-recorded")).toHaveTextContent(
        `200 animals here already have ${PRODUCT} recorded for ${formatDate(today())} `
          + "and are left out.",
      );
      await user.click(within(dialog).getByTestId("health-include-same-day-repeats"));
      await user.click(review(dialog));
      await user.click(
        await within(dialog).findByRole("button", { name: "Confirm for 200 animals" }));
      await waitFor(() => expect(recordBodies).toHaveLength(1));
      expect(recordBodies[0]).toMatchObject({
        same_day_repeat_acknowledged: true, expected_animal_ids: PEN,
      });
      await waitFor(() =>
        expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    } finally {
      PEN.splice(0, PEN.length, ...Array.from({ length: 260 }, (_, index) => index + 1));
    }
  });

  it("renders the left-out note in Telugu", async () => {
    PEN.slice(0, 1).forEach((id) => recorded.set(id, [PRODUCT.toLowerCase()]));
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
    await user.type(within(dialog).getByLabelText("మందు పేరు"), PRODUCT);
    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    const date = formatDate(today(), "te");
    expect(await within(dialog).findByTestId("health-already-recorded")).toHaveTextContent(
      `ఇక్కడ 1 మేకకు ${date} న ${PRODUCT} ఇప్పటికే నమోదైంది; దాన్ని ఈ లిస్టులో చేర్చలేదు.`,
    );
    expect(within(dialog).getByTestId("health-chunk-progress")).toHaveTextContent(
      `మగ పిల్లలు దొడ్డిలో ${date} న ఇంకా ${PRODUCT} నమోదు కాని 259 మేకల్లో 250 మేకలు ఈ విడతలో ఉన్నాయి.`,
    );
    expect(
      within(dialog).getByRole("checkbox", { name: "వాటినీ చేర్చండి: ఇది అదే రోజు రెండో మోతాదు" }),
    ).not.toBeChecked();
  });
});
