/**
 * medicine-fu-01 (F08): the tick recheck page.
 *
 * - The window: not yet (no save), open, closed (only a count made inside
 *   it, with its day).
 * - The marked goats with their counts before; a goat sold or dead needs no
 *   count.
 * - Saving posts every marked goat with an Idempotency-Key and goes back to
 *   returnTo; counts that would record a failure open a confirmation with
 *   each goat's counts and the application question, then save again with
 *   both answers.
 * - The results: worked, failed with the farm's next drug, each unclear
 *   reason, a voided check and a skipped duty, each toned.
 * - The owner corrects a wrong recheck with a reason and the right counts.
 * - health.view alone reads the page; a refused window reads in words.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TickCheckOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TickCheckPage from "./page";

const { pushMock, search } = vi.hoisted(() => ({ pushMock: vi.fn(), search: { value: "returnTo=%2Fworker" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/tick-checks/4",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({ id: "4" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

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
  { position: 1, animal_id: 11, animal_tag: "T-11", health_event_id: 101, ticks_before: 30, ticks_after: null, departed: false, status: "ACTIVE" },
  { position: 2, animal_id: 12, animal_tag: "T-12", health_event_id: 102, ticks_before: 25, ticks_after: null, departed: false, status: "SOLD" },
  { position: 3, animal_id: 13, animal_tag: "T-13", health_event_id: 103, ticks_before: 40, ticks_after: null, departed: false, status: "ACTIVE" },
];

function check(overrides: Partial<TickCheckOut> = {}): TickCheckOut {
  return {
    id: 4, entry_id: 40, bucket: "FOUNDATION", purchase_batch_id: null, treated_on: "2027-04-01",
    substances: ["deltamethrin"], classes: ["PYRETHROID"], answer: "COUNTED",
    recheck_from: "2027-04-06", recheck_to: "2027-04-08", task_id: 9, task_status: "PENDING",
    result: null, unclear_reason: null, efficacy_percent: null, counted_on: null, application_ok: null,
    rechecked_at: null, rechecked_by_id: null, voided_at: null, void_reason: null,
    created_at: "2027-04-01T05:00:00", window: "OPEN", can_recheck: true, can_void_recheck: false,
    goats: GOATS, pickable: [], audit: [], follow_up_task_ids: [],
    tick_drug: { drug: "PYRETHROID", failures: [] },
    ...overrides,
  };
}

let current: TickCheckOut;
let recheckBodies: { body: Record<string, unknown>; key: string | null }[];
let recheckAnswers: (() => Response)[];
let voidBodies: Record<string, unknown>[];

beforeEach(() => {
  pushMock.mockClear();
  search.value = "returnTo=%2Fworker";
  current = check();
  recheckBodies = [];
  recheckAnswers = [];
  voidBodies = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/tick-checks/:checkId", () => HttpResponse.json(current)),
    http.post("/api/health/tick-checks/:checkId/recheck", async ({ request }) => {
      recheckBodies.push({
        body: (await request.json()) as Record<string, unknown>,
        key: request.headers.get("Idempotency-Key"),
      });
      const answer = recheckAnswers.shift();
      return answer ? answer() : HttpResponse.json({ ...current, result: "WORKED", efficacy_percent: 100 });
    }),
    http.post("/api/health/tick-checks/:checkId/recheck/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...current, result: null, can_void_recheck: false });
    }),
  );
});

describe("F08: the tick recheck page", () => {
  it("records each marked goat's count, a sold goat with none, and goes back to the board", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-summary")).toHaveTextContent(
      EN("tickCheck.summary", {
        pen: "Foundation",
        drugs: EN("medicine.substance.deltamethrin"),
        date: formatDate("2027-04-01"),
      }),
    );
    expect(screen.getByTestId("tick-check-window-OPEN")).toHaveTextContent(
      EN("tickCheck.window.OPEN", { from: formatDate("2027-04-06"), to: formatDate("2027-04-08") }),
    );
    expect(within(screen.getByTestId("tick-check-procedure")).getAllByRole("listitem")).toHaveLength(5);
    expect(screen.getByTestId("tick-check-count-first")).toHaveTextContent(EN("health.medicine.acaricide.step5"));
    expect(screen.getByTestId("tick-check-departed-12")).toHaveTextContent(EN("tickCheck.departed"));
    expect(screen.queryByTestId("tick-check-count-12")).toBeNull();
    expect(screen.getByTestId("back-link")).toHaveAttribute("href", "/worker");
    await user.type(screen.getByTestId("tick-check-count-11"), "0");
    await user.type(screen.getByTestId("tick-check-count-13"), "2");
    await user.click(screen.getByTestId("tick-check-save"));
    await waitFor(() => expect(recheckBodies).toHaveLength(1));
    expect(recheckBodies[0]!.body).toEqual({
      goats: [
        { animal_id: 11, ticks: 0 },
        { animal_id: 12, ticks: null },
        { animal_id: 13, ticks: 2 },
      ],
    });
    expect(recheckBodies[0]!.key).toMatch(/^[0-9a-f-]{36}$/i);
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/worker"));
  });

  it("confirms the counts and the application before it records a failure", async () => {
    recheckAnswers = [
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
      () =>
        HttpResponse.json({
          ...current,
          result: "FAILED",
          efficacy_percent: 41.4,
          tick_drug: { drug: "AMITRAZ", failures: [{ cls: "PYRETHROID", substance: "deltamethrin", on: "2027-04-07", check_id: 4 }] },
        }),
    ];
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    await user.type(await screen.findByTestId("tick-check-count-11"), "20");
    await user.type(screen.getByTestId("tick-check-count-13"), "21");
    await user.click(screen.getByTestId("tick-check-save"));
    const dialog = await screen.findByTestId("tick-check-confirm");
    expect(dialog).toHaveTextContent(EN("tickCheck.confirmBody", { efficacy: "41.4", before: 70, after: 41 }));
    expect(within(dialog).getByTestId("tick-check-confirm-goats")).toHaveTextContent(
      EN("tickCheck.confirmGoat", { tag: "T-11", before: 30, after: "20" }),
    );
    expect(within(dialog).getByTestId("tick-check-confirm-save")).toBeDisabled();
    await user.click(within(dialog).getByTestId("tick-check-application-yes"));
    await user.click(within(dialog).getByTestId("tick-check-confirm-save"));
    await waitFor(() => expect(recheckBodies).toHaveLength(2));
    expect(recheckBodies[1]!.body).toMatchObject({ failure_confirmed: true, application_ok: true });
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/worker"));
  });

  it("shows each result toned: worked, failed with the next drug, and every unclear reason", async () => {
    const cases: [Partial<TickCheckOut>, string, string][] = [
      [{ result: "WORKED", efficacy_percent: 95 }, EN("tickCheck.result.WORKED", { efficacy: "95" }), "success"],
      [
        { result: "FAILED", efficacy_percent: 40, tick_drug: { drug: "AMITRAZ", failures: [] } },
        EN("tickCheck.result.FAILED", { efficacy: "40", next: EN("taskGen.tick_next.AMITRAZ") }),
        "destructive",
      ],
      ...(["RETREATED", "GOAT_NOT_COUNTED", "NONE_LEFT", "NO_BEFORE_COUNT", "FEW_TICKS", "APPLICATION"] as const).map(
        (reason): [Partial<TickCheckOut>, string, string] => [
          { result: "UNCLEAR", unclear_reason: reason },
          EN(`tickCheck.unclear.${reason}`),
          "warning",
        ],
      ),
    ];
    for (const [overrides, text, tone] of cases) {
      current = check({ ...overrides, can_recheck: false });
      const { unmount } = renderWithProviders(<TickCheckPage />);
      const card = await screen.findByTestId(`tick-check-result-${overrides.result}`);
      expect(card).toHaveTextContent(text);
      expect(card).toHaveAttribute("data-tone", tone);
      expect(screen.queryByTestId("tick-check-save")).toBeNull();
      unmount();
    }
  });

  it("says when the window is not yet open, closed, or the check voided or skipped", async () => {
    current = check({ window: "NOT_YET", can_recheck: false });
    let view = renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-window-NOT_YET")).toBeInTheDocument();
    view.unmount();
    current = check({ window: "CLOSED" });
    view = renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-window-CLOSED")).toHaveTextContent(
      EN("tickCheck.window.CLOSED", { from: formatDate("2027-04-06"), to: formatDate("2027-04-08") }),
    );
    // A late entry needs the day the goats were counted, inside the window.
    const user = userEvent.setup();
    await user.type(screen.getByTestId("tick-check-count-11"), "0");
    await user.type(screen.getByTestId("tick-check-count-13"), "0");
    expect(screen.getByTestId("tick-check-save")).toBeDisabled();
    await user.type(screen.getByTestId("tick-check-counted-on"), "2027-04-07");
    expect(screen.getByTestId("tick-check-save")).toBeEnabled();
    view.unmount();
    current = check({ voided_at: "2027-04-02T05:00:00", void_reason: "Its treatment record was voided" });
    view = renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-voided")).toHaveTextContent(
      EN("tickCheck.voided", { reason: "Its treatment record was voided" }),
    );
    view.unmount();
    current = check({ task_status: "SKIPPED", can_recheck: false });
    view = renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-skipped")).toHaveTextContent(EN("tickCheck.skipped"));
    view.unmount();
  });

  it("lets the owner void a wrong recheck with a reason and the right counts", async () => {
    current = check({ result: "WORKED", efficacy_percent: 100, can_recheck: false, can_void_recheck: true });
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    await user.click(await screen.findByTestId("tick-check-correct-open"));
    await user.type(screen.getByTestId("tick-check-correct-reason"), "Counted the wrong pen");
    await user.click(screen.getByTestId("tick-check-correct-replace"));
    await user.type(screen.getByTestId("tick-check-count-11"), "12");
    await user.type(screen.getByTestId("tick-check-count-13"), "14");
    await user.click(screen.getByTestId("tick-check-correct-save"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Counted the wrong pen",
      replacement: {
        goats: [
          { animal_id: 11, ticks: 12 },
          { animal_id: 12, ticks: null },
          { animal_id: 13, ticks: 14 },
        ],
      },
    });
  });

  it("is read-only with health.view alone, and words a refused window", async () => {
    server.use(permissionsHandler(["health.view"]));
    const view = renderWithProviders(<TickCheckPage />);
    expect(await screen.findByTestId("tick-check-read-only")).toHaveTextContent(EN("tickCheck.readOnly"));
    expect(screen.queryByTestId("tick-check-save")).toBeNull();
    expect(screen.queryByTestId("tick-check-count-11")).toBeNull();
    view.unmount();
    server.use(permissionsHandler(["health.view", "health.manage", "tasks.view"]));
    recheckAnswers = [
      () =>
        HttpResponse.json(
          {
            detail: "The tick recheck is counted between 2027-04-06 and 2027-04-08, never after today",
            code: "VALIDATION_ERROR",
            reason: "TICK_RECHECK_WINDOW",
            params: { from: "2027-04-06", to: "2027-04-08" },
          },
          { status: 422 },
        ),
    ];
    const user = userEvent.setup();
    renderWithProviders(<TickCheckPage />);
    await user.type(await screen.findByTestId("tick-check-count-11"), "1");
    await user.type(screen.getByTestId("tick-check-count-13"), "1");
    await user.click(screen.getByTestId("tick-check-save"));
    expect(await screen.findByTestId("tick-check-error")).toHaveTextContent(
      EN("serverErrors.tickRecheckWindow", { from: formatDate("2027-04-06"), to: formatDate("2027-04-08") }),
    );
    expect(pushMock).not.toHaveBeenCalled();
  });
});
