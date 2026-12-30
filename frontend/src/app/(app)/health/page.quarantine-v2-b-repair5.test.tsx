/**
 * quarantine-v2 round B, repair 5: the Health page and the quarantine shed's
 * treatment.
 *
 * - Opened from the shed's treatment duty (?duty=), the pen review lists that
 *   duty's goats, each with a tick; the goats left out of it are named with
 *   their reason, and only a ticked goat is recorded (S5, R58).
 * - The same kind of medicine within 14 days asks who, when and the next good
 *   day; the vet's tick sends it (S6). A record of one goat learns it from the
 *   server's refusal, for that very record only.
 * - The page leads to "Waiting for the lab" (R1).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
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

const TODAY = farmToday();
const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const SHED = [11, 12, 13];
const DUTY_LINK = "/health?create=1&type=TREATMENT&bucket=QUARANTINE&duty=91";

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

let previews: Body[];
let records: Body[];
let extra: Partial<HealthBulkTargetPreviewOut>;
let refuse: (body: Body) => Response | undefined;

beforeEach(() => {
  previews = [];
  records = [];
  extra = {};
  refuse = () => undefined;
  window.history.replaceState({}, "", "/health");
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () =>
      HttpResponse.json({
        animals: [{ id: 11, tag_number: "Q-11", sex: "F" }],
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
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
      const body = (await request.json()) as Body;
      previews.push(body);
      return HttpResponse.json({
        scope: "bucket", bucket: "QUARANTINE", purchase_batch_id: null, task_id: null, round_component: null,
        target_animal_ids: SHED,
        target_animals: SHED.map((id) => ({ id, tag_number: `Q-${id}`, name: null })),
        target_animal_ages_months: SHED.map(() => 10),
        target_count: SHED.length, max_targets: 250, has_more: false, matching_count: null,
        already_recorded_count: 0, recent_doses: [], same_day_other_products: [],
        ...extra,
      } satisfies HealthBulkTargetPreviewOut);
    }),
    http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Body;
      records.push(body);
      const refusal = refuse(body);
      if (refusal !== undefined) return refusal;
      const ids = (body.expected_animal_ids as number[] | undefined) ?? [body.animal_id as number];
      return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), { status: 201 });
    }),
  );
});

afterEach(() => {
  window.history.replaceState({}, "", "/health");
});

async function openForm(link: string) {
  window.history.replaceState({}, "", link);
  const user = userEvent.setup();
  renderWithProviders(<HealthPage />);
  const dialog = await screen.findByRole("dialog", { name: "Add health event" });
  return { user, dialog };
}

const review = (dialog: HTMLElement) =>
  within(dialog).getByRole("button", { name: EN("health.form.reviewTargets") });

describe("repair 5: the pen form opened from the shed's treatment duty", () => {
  it("names who is left out of it, and records only the goats still ticked", async () => {
    extra = {
      treats_left_out: [
        { animal_id: 14, animal_tag: "Q-NEWBORN", reason: "under the label's age" },
        { animal_id: 15, animal_tag: "Q-WEAK", reason: "weak today", again_on: addDays(TODAY, 3) },
      ],
    };
    const { user, dialog } = await openForm(DUTY_LINK);
    await user.click(review(dialog));
    const leftOut = await within(dialog).findByTestId("health-duty-left-out");
    // The review asks for this duty's goats, not the pen's.
    expect(previews.at(-1)).toMatchObject({ scope: "bucket", bucket: "QUARANTINE", treats_task_id: 91 });
    expect(leftOut).toHaveTextContent("Q-NEWBORN");
    expect(leftOut).toHaveTextContent("under the label's age");
    expect(leftOut).toHaveTextContent(formatDate(addDays(TODAY, 3)));
    for (const id of SHED) expect(within(dialog).getByTestId(`reviewed-treated-${id}`)).toBeChecked();
    // Q-12 was not dipped today: she stays on the duty, off the record.
    await user.click(within(dialog).getByTestId("reviewed-treated-12"));
    const confirm = await within(dialog).findByRole("button", {
      name: EN("health.form.confirmForMany", { count: 2 }),
    });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ scope: "bucket", bucket: "QUARANTINE", expected_animal_ids: [11, 13] });
  });

  it("says why a drench leaves a goat out: her first drugs too recent, or a male kept for Bakrid", async () => {
    const on = addDays(TODAY, -7);
    extra = {
      not_listed: [
        { animal_id: 14, animal_tag: "Q-LATE", reason: "FIRST_DRENCH_RECENT", component: "Deworming", date: on },
        { animal_id: 15, animal_tag: "Q-BAKRID", reason: "BAKRID_HOLD", component: "Deworming", date: null },
      ],
    };
    const { user, dialog } = await openForm(DUTY_LINK);
    await user.click(review(dialog));
    await waitFor(() =>
      expect(dialog).toHaveTextContent(
        EN("health.review.notListedFirstDrenchRecent", { tag: "Q-LATE", date: formatDate(on) }),
      ),
    );
    expect(dialog).toHaveTextContent(EN("health.review.notListedBakridHold", { tag: "Q-BAKRID" }));
  });

  it("a pen treatment opened any other way lists the pen, with no duty and no ticks", async () => {
    const { user, dialog } = await openForm("/health?create=1&type=TREATMENT&bucket=QUARANTINE");
    await user.click(review(dialog));
    await within(dialog).findByRole("button", { name: EN("health.form.confirmForMany", { count: 3 }) });
    expect(previews.at(-1)).not.toHaveProperty("treats_task_id");
    expect(within(dialog).queryByTestId("reviewed-treated-11")).not.toBeInTheDocument();
  });
});

describe("repair 5: the same kind of medicine within 14 days", () => {
  it("asks about each goat of a pen review, and waits for the vet's tick", async () => {
    extra = {
      early_repeats: [
        {
          animal_id: 12, animal_tag: "Q-12", kind: "ACARICIDE",
          last_on: addDays(TODAY, -12), next_on: addDays(TODAY, 2),
        },
      ],
    };
    const { user, dialog } = await openForm(DUTY_LINK);
    await user.click(review(dialog));
    const question = await within(dialog).findByTestId("health-early-repeat");
    expect(question).toHaveTextContent(
      EN("health.form.earlyRepeatRow", {
        tags: "Q-12",
        last: formatDate(addDays(TODAY, -12)),
        next: formatDate(addDays(TODAY, 2)),
      }),
    );
    const confirm = within(dialog).getByRole("button", {
      name: EN("health.form.confirmForMany", { count: 3 }),
    });
    expect(confirm).toBeDisabled();
    await user.click(within(question).getByTestId("health-early-repeat-ack"));
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    await waitFor(() => expect(records).toHaveLength(1));
    expect(records[0]).toMatchObject({ recent_dose_acknowledged: true });
  });

  it("shows the server's refusal of one goat's record, and sends it only ticked", async () => {
    refuse = (body) =>
      body.recent_dose_acknowledged === true
        ? undefined
        : HttpResponse.json(
            {
              detail: "Q-11 had the same kind of medicine less than 14 days ago",
              code: "LIFECYCLE_CONFLICT",
              reason: "RECENT_DOSE",
              params: {
                tags: ["Q-11"],
                kinds: ["ACARICIDE"],
                last: [addDays(TODAY, -5)],
                next: [addDays(TODAY, 9)],
              },
            },
            { status: 409 },
          );
    const { user, dialog } = await openForm("/health?create=1&type=TREATMENT&animal_id=11");
    await user.click(within(dialog).getByRole("button", { name: EN("health.form.save") }));
    const question = await within(dialog).findByTestId("health-early-repeat");
    expect(question).toHaveTextContent(formatDate(addDays(TODAY, 9)));
    expect(records[0]).not.toHaveProperty("recent_dose_acknowledged");
    const save = within(dialog).getByRole("button", { name: EN("health.form.retrySave") });
    expect(save).toBeDisabled();
    await user.click(within(question).getByTestId("health-early-repeat-ack"));
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(records).toHaveLength(2));
    expect(records[1]).toMatchObject({ animal_id: 11, recent_dose_acknowledged: true });
  });
});

describe("repair 5: from Health to the laboratory", () => {
  it("leads to 'Waiting for the lab'", async () => {
    renderWithProviders(<HealthPage />);
    expect(await screen.findByTestId("health-waiting-link")).toHaveAttribute(
      "href",
      "/health/samples?returnTo=%2Fhealth",
    );
  });
});
