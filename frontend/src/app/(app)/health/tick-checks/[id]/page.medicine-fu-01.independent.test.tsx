/**
 * medicine-fu-01, independent tests (verification round 2): the owner's
 * correction of a wrong tick recheck on the recheck page (R20).
 *
 * - The owner often corrects a recheck days later, after its window closed.
 *   The replacement recount is judged by the same window rule as a recheck,
 *   so the page must ask for the day the goats were counted, inside the
 *   window, before it sends the correction, and send that day with it.
 * - Replacement counts that would record a failure come back 409
 *   TICK_FAILURE_CONFIRM: the confirmation then re-sends the correction
 *   (the void with its replacement and both answers), never a new recheck.
 * - In Telugu the correction's prompts and the closed window read in
 *   Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TickCheckOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TickCheckPage from "./page";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/tick-checks/4",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ id: "4" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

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

const GOATS = [
  { position: 1, animal_id: 11, animal_tag: "T-11", health_event_id: 101, ticks_before: 30, ticks_after: 2, departed: false, status: "ACTIVE" },
  { position: 2, animal_id: 13, animal_tag: "T-13", health_event_id: 103, ticks_before: 40, ticks_after: 1, departed: false, status: "ACTIVE" },
];

/** A COUNTED check recorded WORKED, whose recheck window has closed; the
 *  owner may correct it. */
function workedCheck(overrides: Partial<TickCheckOut> = {}): TickCheckOut {
  return {
    id: 4, entry_id: 40, bucket: null, purchase_batch_id: 12, treated_on: "2027-04-01",
    substances: ["cypermethrin"], classes: ["PYRETHROID"], answer: "COUNTED",
    recheck_from: "2027-04-06", recheck_to: "2027-04-08", task_id: 9, task_status: "DONE",
    result: "WORKED", unclear_reason: null, efficacy_percent: 95.7, counted_on: "2027-04-07",
    application_ok: null, rechecked_at: "2027-04-07T05:00:00", rechecked_by_id: 3, voided_at: null,
    void_reason: null, created_at: "2027-04-01T05:00:00", window: "CLOSED", can_recheck: false,
    can_void_recheck: true, goats: GOATS, pickable: [], audit: [], follow_up_task_ids: [],
    tick_drug: { drug: "PYRETHROID", failures: [] },
    ...overrides,
  };
}

let current: TickCheckOut;
let recheckBodies: Record<string, unknown>[];
let voidBodies: Record<string, unknown>[];
let voidAnswers: (() => Response)[];

beforeEach(() => {
  pushMock.mockClear();
  window.localStorage.clear();
  current = workedCheck();
  recheckBodies = [];
  voidBodies = [];
  voidAnswers = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/tick-checks/:checkId", () => HttpResponse.json(current)),
    http.post("/api/health/tick-checks/:checkId/recheck", async ({ request }) => {
      recheckBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(current);
    }),
    http.post("/api/health/tick-checks/:checkId/recheck/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      const answer = voidAnswers.shift();
      return answer ? answer() : HttpResponse.json({ ...current, result: null, can_void_recheck: false });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openCorrection(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByTestId("tick-check-correct-open"));
  await user.type(screen.getByTestId("tick-check-correct-reason"), "Read out the counts of another pen");
  await user.click(screen.getByTestId("tick-check-correct-replace"));
  await user.type(screen.getByTestId("tick-check-count-11"), "20");
  await user.type(screen.getByTestId("tick-check-count-13"), "21");
}

describe("the owner's correction of a recheck after its window closed (R20)", () => {
  it("waits for the day the goats were counted, inside the window, and sends it with the counts", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    await openCorrection(user);
    const save = screen.getByTestId("tick-check-correct-save");
    // Sent without its day the replacement would be judged as counted today,
    // after the window: the server refuses it.
    expect(save).toBeDisabled();
    await user.type(screen.getByTestId("tick-check-counted-on"), "2027-04-09");
    expect(save).toBeDisabled();
    await user.clear(screen.getByTestId("tick-check-counted-on"));
    await user.type(screen.getByTestId("tick-check-counted-on"), "2027-04-07");
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Read out the counts of another pen",
      replacement: {
        counted_on: "2027-04-07",
        goats: [
          { animal_id: 11, ticks: 20 },
          { animal_id: 13, ticks: 21 },
        ],
      },
    });
    expect(recheckBodies).toEqual([]);
  });

  it("a correction whose counts need confirming is sent again as the correction, never as a recheck", async () => {
    voidAnswers = [
      () =>
        HttpResponse.json(
          {
            detail: "These counts would record that the drug failed",
            code: "LIFECYCLE_CONFLICT",
            reason: "TICK_FAILURE_CONFIRM",
            params: { efficacy_percent: 41.4, ticks_before: 70, ticks_after: 41 },
          },
          { status: 409 },
        ),
      () => {
        // The server's check now reads as corrected (a refetch sees it too).
        current = {
          ...current,
          result: "FAILED",
          efficacy_percent: 41.4,
          tick_drug: {
            drug: "AMITRAZ",
            failures: [{ cls: "PYRETHROID", substance: "cypermethrin", on: "2027-04-12", check_id: 4 }],
          },
        };
        return HttpResponse.json(current);
      },
    ];
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    await openCorrection(user);
    await user.type(screen.getByTestId("tick-check-counted-on"), "2027-04-07");
    await user.click(screen.getByTestId("tick-check-correct-save"));
    const dialog = await screen.findByTestId("tick-check-confirm");
    expect(dialog).toHaveTextContent(
      translate("en", "tickCheck.confirmBody", { efficacy: "41.4", before: 70, after: 41 }),
    );
    expect(within(dialog).getByTestId("tick-check-confirm-goats")).toHaveTextContent(
      translate("en", "tickCheck.confirmGoat", { tag: "T-11", before: 30, after: "20" }),
    );
    expect(within(dialog).getByTestId("tick-check-confirm-save")).toBeDisabled();
    await user.click(within(dialog).getByTestId("tick-check-application-yes"));
    await user.click(within(dialog).getByTestId("tick-check-confirm-save"));
    await waitFor(() => expect(voidBodies).toHaveLength(2));
    expect(voidBodies[1]).toEqual({
      reason: "Read out the counts of another pen",
      replacement: {
        counted_on: "2027-04-07",
        goats: [
          { animal_id: 11, ticks: 20 },
          { animal_id: 13, ticks: 21 },
        ],
        failure_confirmed: true,
        application_ok: true,
      },
    });
    expect(recheckBodies).toEqual([]);
    expect(await screen.findByTestId("tick-check-result-FAILED")).toHaveTextContent(
      translate("en", "tickCheck.result.FAILED", {
        efficacy: "41.4",
        next: translate("en", "taskGen.tick_next.AMITRAZ"),
      }),
    );
  });

  it("reads in Telugu: the batch, the result and the correction's prompts", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <TickCheckPage />
      </LanguageProvider>,
    );
    expect(await screen.findByTestId("tick-check-summary")).toHaveTextContent(
      translate("te", "tickCheck.summary", {
        pen: translate("te", "tickCheck.batch", { id: 12 }),
        drugs: translate("te", "medicine.substance.cypermethrin"),
        date: formatDate("2027-04-01"),
      }),
    );
    expect(screen.getByTestId("tick-check-result-WORKED")).toHaveTextContent(
      translate("te", "tickCheck.result.WORKED", { efficacy: "95.7" }),
    );
    await user.click(screen.getByTestId("tick-check-correct-open"));
    const correct = screen.getByTestId("tick-check-correct");
    expect(correct).toHaveTextContent(translate("te", "tickCheck.correctReason"));
    expect(correct).toHaveTextContent(translate("te", "tickCheck.correctReplace"));
    expect(translate("te", "tickCheck.correctReason")).not.toEqual(translate("en", "tickCheck.correctReason"));
  });
});
