/**
 * Health form, a whole pen: the medicine register (medicine-register).
 *
 * - After the review the medicine check is posted with the reviewed goats
 *   and the picked products; the review's repeat check carries product_ids.
 * - Each marked goat needs an answer before Confirm: 'Gave the rest, left
 *   <drug> out' writes an omitted_products pair, 'Not given: leave out'
 *   drops her from expected_animal_ids, and the note after the save names
 *   each goat left out with the drug her mark names.
 * - A goat left out stays named, with a way back onto the record.
 * - Changing a picked medicine clears the review; a 409 MEDICINE_CAUTION
 *   from the write reads the check again; a backdated pen set waits for its
 *   dose day.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthBulkTargetPreviewOut,
  MedicineCautionOut,
  MedicineCheckOut,
  MedicineProductOut,
} from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { translate } from "@/lib/i18n";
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

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn(), info: vi.fn() },
}));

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

function product(id: number, name: string, substance: string): MedicineProductOut {
  return {
    id,
    name,
    kind: "MEDICINE",
    route: "ORAL",
    ingredients: [{ substance: substance as never, mg_per_ml: 25 }],
    programmes: [],
    archived: false,
    substances: [substance],
    classes: [],
    hold: { days: 16, rule: "TABLE", source_substance: substance },
    label_longest_exceeds_hold: false,
  };
}

const FEN = product(1, "Fenbendazole 2.5%", "fenbendazole");
const CLO = product(2, "Closantel 5%", "closantel");
const PEN = [11, 12, 13];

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

describe("HealthPage, a whole pen: the medicine register", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let checkBodies: Body[];
  let respond: (body: Body) => Response | undefined;
  let doseDayMatters: boolean;

  /** The marks the server would raise: MK-11 had closantel 10 days ago and
   *  MK-12 has had three this year; a goat left out, or given the rest
   *  without closantel, has none. */
  function cautions(body: Body): MedicineCautionOut[] {
    const ids = (body.animal_ids ?? []) as number[];
    const omitted = (body.omitted_products ?? []) as { animal_id: number; product_id: number }[];
    const getsClosantel = (id: number) =>
      ((body.product_ids ?? []) as number[]).includes(2) &&
      !omitted.some((pair) => pair.animal_id === id && pair.product_id === 2);
    const out: MedicineCautionOut[] = [];
    if (ids.includes(11) && getsClosantel(11)) {
      out.push({
        kind: "SALICYLANILIDE_REPEAT",
        animal_id: 11,
        animal_tag: "MK-11",
        params: { date: addDays(farmToday(), -10) },
      });
    }
    if (ids.includes(12) && getsClosantel(12)) {
      out.push({ kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12, animal_tag: "MK-12", params: { count: 4 } });
    }
    return out;
  }

  beforeEach(() => {
    pushMock.mockClear();
    replaceMock.mockClear();
    vi.mocked(toast.message).mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    checkBodies = [];
    respond = () => undefined;
    doseDayMatters = false;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [FEN, CLO],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        return HttpResponse.json({
          ...QUIET,
          dose_day_matters: doseDayMatters && body.dosed_on === undefined,
          cautions: cautions(body),
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        previewBodies.push((await request.json()) as Body);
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
        const custom = respond(body);
        if (custom !== undefined) return custom;
        const ids = body.expected_animal_ids as number[];
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/health");
  });

  async function openPenDrench() {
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
    return { user, dialog };
  }

  const review = (dialog: HTMLElement) =>
    within(dialog).getByRole("button", { name: "Review target animals" });
  const confirm = (dialog: HTMLElement) =>
    within(dialog).findByRole("button", { name: "Confirm for 3 animals" });

  it("checks the reviewed goats and waits for each mark's answer, then writes them", async () => {
    const { user, dialog } = await openPenDrench();
    await user.click(review(dialog));
    const button = await confirm(dialog);
    expect(previewBodies.at(-1)?.repeat_check).toMatchObject({ type: "DEWORMING", product_ids: [1, 2] });
    await waitFor(() =>
      expect(checkBodies.at(-1)).toMatchObject({ scope: "bucket", animal_ids: PEN, product_ids: [1, 2] }),
    );
    const first = await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    expect(first).toHaveTextContent("MK-11");
    expect(within(dialog).getByTestId("medicine-caution-CLOSANTEL_YEARLY_LIMIT-12")).toHaveTextContent("MK-12");
    await waitFor(() => expect(button).toBeDisabled());

    // MK-11 got the fenbendazole only; MK-12 got nothing and leaves the record.
    await user.click(within(first).getByTestId("medicine-omit-11"));
    // Round 6: the record changed, so it is checked again and none of the
    // answer before the change (MK-12's mark included) is on screen until
    // the answer for the record as it stands arrives.
    await user.click(await within(dialog).findByTestId("medicine-leave-out-12"));
    // The boxes leave the screen as soon as the record changes, so the
    // answer for the record as it stands is waited for by its body.
    await waitFor(() =>
      expect(checkBodies.at(-1)).toMatchObject({
        animal_ids: [11, 13],
        omitted_products: [{ animal_id: 11, product_id: 2 }],
      }),
    );
    await waitFor(() => expect(within(dialog).queryByTestId("medicine-check-loading")).not.toBeInTheDocument());
    expect(within(dialog).queryByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("medicine-caution-CLOSANTEL_YEARLY_LIMIT-12")).not.toBeInTheDocument();
    await waitFor(() => expect(button).not.toBeDisabled());
    // The Confirm count leaves the goat out too.
    expect(button).toHaveAccessibleName("Confirm for 2 animals");
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket",
      type: "DEWORMING",
      expected_animal_ids: [11, 13],
      product_ids: [1, 2],
      omitted_products: [{ animal_id: 11, product_id: 2 }],
    });
    expect(recordBodies[0]).not.toHaveProperty("medicine_cautions_acknowledged");
    await waitFor(() =>
      expect(toast.message).toHaveBeenCalledWith(
        EN("health.medicine.leftOutNote", { tags: `MK-12 (${EN("medicine.substance.closantel")})` }),
      ),
    );
  });

  it("names the goats left out and puts one back onto the record", async () => {
    const { user, dialog } = await openPenDrench();
    await user.click(review(dialog));
    const button = await confirm(dialog);
    await user.click(await within(dialog).findByTestId("medicine-leave-out-12"));
    const leftOut = await within(dialog).findByTestId("medicine-left-out");
    expect(leftOut).toHaveTextContent(EN("health.medicine.leftOutList", { tags: "MK-12" }));
    await waitFor(() => expect(checkBodies.at(-1)?.animal_ids).toEqual([11, 13]));
    await user.click(within(leftOut).getByTestId("medicine-put-back-12"));
    expect(within(dialog).queryByTestId("medicine-left-out")).not.toBeInTheDocument();
    await waitFor(() => expect(checkBodies.at(-1)?.animal_ids).toEqual(PEN));
    expect(await within(dialog).findByTestId("medicine-caution-CLOSANTEL_YEARLY_LIMIT-12")).toBeInTheDocument();
    expect(button).toHaveAccessibleName("Confirm for 3 animals");
  });

  it("'Given anyway' answers a mark with its exact acknowledgement", async () => {
    const { user, dialog } = await openPenDrench();
    await user.click(review(dialog));
    const button = await confirm(dialog);
    await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    await user.click(within(dialog).getByTestId("medicine-ack-all"));
    await waitFor(() => expect(button).not.toBeDisabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]?.expected_animal_ids).toEqual(PEN);
    expect(recordBodies[0]?.medicine_cautions_acknowledged).toEqual(
      expect.arrayContaining([
        { kind: "SALICYLANILIDE_REPEAT", animal_id: 11 },
        { kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12 },
      ]),
    );
    expect(toast.message).not.toHaveBeenCalled();
  });

  it("clears the review when a picked medicine changes", async () => {
    const { user, dialog } = await openPenDrench();
    await user.click(review(dialog));
    await confirm(dialog);
    await user.click(within(dialog).getByTestId("medicine-product-2"));
    expect(await within(dialog).findByRole("button", { name: "Review target animals" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Confirm for 3 animals" })).not.toBeInTheDocument();
  });

  it("reads the check again after the write's MEDICINE_CAUTION refusal", async () => {
    respond = () =>
      HttpResponse.json(
        {
          detail:
            "Medicine cautions for: MK-13 (ALBENDAZOLE_FEMALE). Leave the medicine out for these " +
            "animals, leave them out of the record, or confirm each one (medicine_cautions_acknowledged)",
          code: "LIFECYCLE_CONFLICT",
          reason: "MEDICINE_CAUTION",
          params: { tags: ["MK-13"], kinds: ["ALBENDAZOLE_FEMALE"], more: 0 },
        },
        { status: 409 },
      );
    const { user, dialog } = await openPenDrench();
    await user.click(review(dialog));
    const button = await confirm(dialog);
    await within(dialog).findByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    await user.click(within(dialog).getByTestId("medicine-ack-all"));
    await waitFor(() => expect(button).not.toBeDisabled());
    const before = checkBodies.length;
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(before));
  });

  it("waits for a backdated pen set's dose day before Confirm", async () => {
    doseDayMatters = true;
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Deworming");
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: addDays(farmToday(), -1) },
    });
    await user.click(review(dialog));
    const button = await confirm(dialog);
    expect(await within(dialog).findByTestId("medicine-dose-day")).toBeInTheDocument();
    await waitFor(() => expect(button).toBeDisabled());
    await user.click(within(dialog).getByTestId("medicine-dose-day-record"));
    await waitFor(() => expect(button).not.toBeDisabled());
    await user.click(button);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    // 'On <date>' keeps the record's date as the dose day: no dosed_on.
    expect(recordBodies[0]).toMatchObject({ date: addDays(farmToday(), -1), product_ids: [1] });
    expect(recordBodies[0]).not.toHaveProperty("dosed_on");
  });
});
