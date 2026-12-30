/**
 * quarantine-v2 round B, repair 6: the pen form opened from the shed's repeat.
 *
 * A goat somebody left out of the first skin treatment is asked about again at
 * the repeat (R58: two treatments for every goat). She starts without her
 * 'Treated today' tick, with the day and the reason she was left out, so a crew
 * that dips the others records nothing for her; the manager who takes her back
 * in ticks her on purpose. When every goat of the list was left out before,
 * nothing can be recorded until one is ticked.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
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
const DUTY_LINK = "/health?create=1&type=TREATMENT&bucket=QUARANTINE&duty=91";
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
let extra: Partial<HealthBulkTargetPreviewOut>;

beforeEach(() => {
  records = [];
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
    http.post("/api/health/events/preview", () =>
      HttpResponse.json({
        scope: "bucket", bucket: "QUARANTINE", purchase_batch_id: null, task_id: null, round_component: null,
        target_animal_ids: SHED,
        target_animals: SHED.map((id) => ({ id, tag_number: `Q-${id}`, name: null })),
        target_animal_ages_months: SHED.map(() => 10),
        target_count: SHED.length, max_targets: 250, has_more: false, matching_count: null,
        already_recorded_count: 0, recent_doses: [], same_day_other_products: [],
        ...extra,
      } satisfies HealthBulkTargetPreviewOut),
    ),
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

async function reviewed(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  window.history.replaceState({}, "", DUTY_LINK);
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

describe("repair 6: a goat left out of the first treatment, on the repeat's form", () => {
  it("starts un-ticked with the reason and the day, and is not recorded", async () => {
    const { user, dialog } = await reviewed();
    expect(within(dialog).getByTestId("reviewed-treated-11")).toBeChecked();
    expect(within(dialog).getByTestId("reviewed-treated-12")).toBeChecked();
    expect(within(dialog).getByTestId("reviewed-treated-13")).not.toBeChecked();
    const note = within(dialog).getByTestId("reviewed-left-out-before-13");
    expect(note).toHaveTextContent(
      EN("health.review.leftOutBefore", { date: formatDate(KID.on), reason: KID.reason }),
    );
    expect(note).toHaveAttribute("data-tone", "warning");
    expect(within(dialog).queryByTestId("reviewed-left-out-before-11")).not.toBeInTheDocument();
    const save = await confirm(dialog, 2);
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ expected_animal_ids: [11, 12] });
  });

  it("is recorded once somebody ticks her, and taken off again when un-ticked", async () => {
    const { user, dialog } = await reviewed();
    const hers = within(dialog).getByTestId("reviewed-treated-13");
    await user.click(hers);
    expect(hers).toBeChecked();
    await confirm(dialog, 3);
    await user.click(hers);
    expect(hers).not.toBeChecked();
    await confirm(dialog, 2);
    await user.click(hers);
    // Another goat not dipped today leaves the record as before.
    await user.click(within(dialog).getByTestId("reviewed-treated-12"));
    const save = await confirm(dialog, 2);
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ expected_animal_ids: [11, 13] });
  });

  it("records nothing while every goat of the list was left out before and none is ticked", async () => {
    extra = {
      target_animal_ids: [13],
      target_animals: [{ id: 13, tag_number: "Q-13", name: null }],
      target_animal_ages_months: [2],
      target_count: 1,
      treats_left_out_before: [KID],
    };
    window.history.replaceState({}, "", DUTY_LINK);
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: EN("health.form.reviewTargets") }));
    const hers = await within(dialog).findByTestId("reviewed-treated-13");
    expect(hers).not.toBeChecked();
    const buttons = within(dialog)
      .getAllByRole("button")
      .filter((button) => /confirm/i.test(button.textContent ?? ""));
    for (const button of buttons) expect(button).toBeDisabled();
    expect(records).toEqual([]);
    await user.click(hers);
    const save = await within(dialog).findByRole("button", { name: /confirm/i });
    await waitFor(() => expect(save).toBeEnabled());
  });

  it("says it in Telugu too", async () => {
    const { dialog } = await reviewed("te");
    const note = within(dialog).getByTestId("reviewed-left-out-before-13");
    expect(note).toHaveTextContent("వదిలేశారు");
    expect(note).toHaveTextContent(KID.reason);
  });
});
