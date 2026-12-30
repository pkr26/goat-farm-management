/**
 * quarantine-v2 round B, repair 7: whichever form a treatment is recorded on, a
 * goat somebody left out of it stays out until a person ticks her on purpose.
 *
 * - The quarantine pen's own form, opened by no duty, lists the whole pen: a goat
 *   left out of this treatment, or put off to a day, starts without her tick,
 *   with the reason and the day.
 * - So does a batch's own form: its review says what the record gives, and is made
 *   again when that changes.
 * - A tick re-treat of a herd pen that holds such a goat opens that pen's form
 *   with the duty's own goats, and says who stays out of it.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn(), info: vi.fn() },
}));

type Body = Record<string, unknown>;

const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const SHED = [11, 12, 13];
const PEN_LINK = "/health?create=1&type=TREATMENT&bucket=QUARANTINE";
const BATCH_LINK = "/health?create=1&type=TREATMENT&purchase_batch_id=7";
const RETREAT_LINK = "/health?create=1&type=TREATMENT&bucket=BREEDING&duty=77";
const KID = { animal_id: 13, animal_tag: "Q-13", reason: "Too young for the drug's label", on: "2027-03-01" };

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

let records: Body[];
let previews: Body[];
/** Whether somebody left a goat of the batch out of a treatment. */
let stands: boolean;
let extra: Partial<HealthBulkTargetPreviewOut>;

beforeEach(() => {
  records = [];
  previews = [];
  stands = true;
  extra = { treats_left_out_before: [KID] };
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      }),
    ),
    http.get("/api/health/medicines", () =>
      HttpResponse.json({
        products: [], substances: [], rules: { default_withdrawal_days: 28 }, pairs: [],
        scours_pair_alternatives: [],
      }),
    ),
    http.post("/api/health/events/medicine-check", () =>
      HttpResponse.json({
        applies: false, dose_day_matters: false, alternatives: [], cautions: [], doses: [], notes: [],
        pairs: [], rows: [],
      }),
    ),
    http.post("/api/health/events/preview", async ({ request }) => {
      const asked = (await request.json()) as Body;
      previews.push(asked);
      return HttpResponse.json({
        scope: asked.scope as "bucket", bucket: (asked.bucket ?? null) as "QUARANTINE" | null,
        purchase_batch_id: (asked.purchase_batch_id ?? null) as number | null, task_id: null, round_component: null,
        target_animal_ids: SHED,
        target_animals: SHED.map((id) => ({ id, tag_number: `Q-${id}`, name: null })),
        target_animal_ages_months: SHED.map(() => 10),
        target_count: SHED.length, max_targets: 250, has_more: false, matching_count: null,
        already_recorded_count: 0, recent_doses: [], same_day_other_products: [],
        ...(asked.scope === "batch" && asked.treatment_check === undefined ? { leave_outs_stand: stands } : extra),
      } satisfies HealthBulkTargetPreviewOut);
    }),
    http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Body;
      records.push(body);
      const ids = body.expected_animal_ids as number[];
      return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  window.history.replaceState({}, "", "/health");
});

async function reviewed(link: string, language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  window.history.replaceState({}, "", link);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  const dialog = await screen.findByRole("dialog");
  await user.click(
    within(dialog).getByRole("button", { name: translate(language, "health.form.reviewTargets") }),
  );
  await within(dialog).findByTestId("reviewed-treated-11");
  return { user, dialog };
}

const confirm = (dialog: HTMLElement, count: number) =>
  within(dialog).findByRole("button", { name: EN("health.form.confirmForMany", { count }) });

describe("repair 7: the pen's own form", () => {
  it("starts a goat left out of this treatment without her tick, and records the others", async () => {
    const { user, dialog } = await reviewed(PEN_LINK);
    expect(previews.at(-1)).not.toHaveProperty("treats_task_id");
    expect(within(dialog).getByTestId("reviewed-treated-11")).toBeChecked();
    expect(within(dialog).getByTestId("reviewed-treated-13")).not.toBeChecked();
    expect(within(dialog).getByTestId("reviewed-left-out-before-13")).toHaveTextContent(
      EN("health.review.leftOutBefore", { date: formatDate(KID.on), reason: KID.reason }),
    );
    const save = await confirm(dialog, 2);
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ expected_animal_ids: [11, 12] });
  });

  it("says until which day a goat is put off", async () => {
    extra = { treats_left_out_before: [{ ...KID, again_on: "2027-03-09" }] };
    const { dialog } = await reviewed(PEN_LINK);
    expect(within(dialog).getByTestId("reviewed-treated-13")).not.toBeChecked();
    expect(within(dialog).getByTestId("reviewed-left-out-before-13")).toHaveTextContent(
      EN("quarantine.leaveOut.putOff", { tag: "Q-13", date: formatDate("2027-03-09"), reason: KID.reason }),
    );
  });

  it("asks for no tick while nobody is left out", async () => {
    extra = {};
    window.history.replaceState({}, "", PEN_LINK);
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: EN("health.form.reviewTargets") }));
    await confirm(dialog, 3);
    expect(within(dialog).queryByTestId("reviewed-treated-11")).not.toBeInTheDocument();
  });

  it("says it in Telugu too", async () => {
    const { dialog } = await reviewed(PEN_LINK, "te");
    expect(within(dialog).getByTestId("reviewed-left-out-before-13")).toHaveTextContent("వదిలేశారు");
  });
});

describe("repair 7: a batch's own form", () => {
  async function batchForm(typed: string) {
    window.history.replaceState({}, "", BATCH_LINK);
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    const product = within(dialog).getByLabelText(EN("health.form.productNameLabel"));
    if (typed) await user.type(product, typed);
    await user.click(await within(dialog).findByRole("button", { name: EN("health.form.reviewTargets") }));
    return { user, dialog, product };
  }
  const plain = { scope: "batch", purchase_batch_id: 7 };
  const gives = (product_name: string) => ({ treatment_check: { type: "TREATMENT", date: farmToday(), product_name } });

  it("says what the record gives, and starts the goat left out of it without her tick", async () => {
    const { user, dialog, product } = await batchForm("Deltamethrin 1.25% dip");
    expect(await within(dialog).findByTestId("reviewed-treated-11")).toBeChecked();
    // Somebody left one of its goats out of a treatment: of this one?
    expect(previews).toEqual([plain, { ...plain, ...gives("Deltamethrin 1.25% dip") }]);
    expect(within(dialog).getByTestId("reviewed-treated-13")).not.toBeChecked();
    expect(within(dialog).getByTestId("reviewed-left-out-before-13")).toHaveTextContent(KID.reason);
    // Another medicine is another question: the goats are reviewed again.
    await user.type(product, " x2");
    await user.click(await confirm(dialog, 2));
    await waitFor(() => expect(previews).toHaveLength(4));
    expect(previews[3]).toEqual({ ...plain, ...gives("Deltamethrin 1.25% dip x2") });
    expect(records).toEqual([]);
    const save = await confirm(dialog, 2);
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ scope: "batch", expected_animal_ids: [11, 12] });
  });

  it("asks nothing more while nobody is left out", async () => {
    extra = {};
    stands = false;
    const { dialog } = await batchForm("Deltamethrin 1.25% dip");
    await confirm(dialog, 3);
    expect(previews).toEqual([plain]);
    expect(within(dialog).queryByTestId("reviewed-treated-11")).not.toBeInTheDocument();
  });
});

describe("repair 7: a tick re-treat of a herd pen", () => {
  it("lists the duty's own goats, and says who stays out of it and why", async () => {
    extra = {
      target_animal_ids: [11, 12],
      target_animals: [11, 12].map((id) => ({ id, tag_number: `Q-${id}`, name: null })),
      target_animal_ages_months: [10, 10],
      target_count: 2,
      treats_left_out: [KID],
    };
    const { user, dialog } = await reviewed(RETREAT_LINK);
    expect(previews.at(-1)).toMatchObject({ scope: "bucket", bucket: "BREEDING", treats_task_id: 77 });
    expect(within(dialog).getByTestId("health-duty-left-out")).toHaveTextContent(
      EN("quarantine.leaveOut.out", { tag: "Q-13", reason: KID.reason }),
    );
    expect(within(dialog).queryByTestId("reviewed-treated-13")).not.toBeInTheDocument();
    const save = await confirm(dialog, 2);
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ bucket: "BREEDING", expected_animal_ids: [11, 12] });
  });
});
