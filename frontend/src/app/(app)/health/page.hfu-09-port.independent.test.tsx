/**
 * hfu-09-port, independent verification (round 1): the health log after a void.
 *
 * Written by an independent tester. The implementer's page tests render
 * fixed voided rows; this one drives the whole loop from the log: the owner
 * opens "Void record" on a live row with a medicine hold, confirms, and the
 * log re-reads the server and shows the row as struck history with its
 * reason, no live hold badge and no void action, in English and in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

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

const today = farmToday();
const until = addDays(today, 6);

function held(overrides: Partial<HealthEventOut> = {}): HealthEventOut {
  return {
    id: 41,
    animal_id: 9,
    purchase_batch_id: null,
    date: today,
    type: "TREATMENT",
    product_name: "Oxytetracycline LA",
    disease_target: null,
    dose: null,
    route: null,
    vet_name: null,
    cost: null,
    next_due_date: null,
    schedule_template_name: null,
    next_due_authority: null,
    product_lot: null,
    product_manufactured_on: null,
    product_expires_on: null,
    vaccine_valid_until: null,
    certificate_number: null,
    official_tag_number: null,
    administered_by: null,
    withdrawal_until: until,
    suspected_scheduled_disease: false,
    authority_notified_at: null,
    isolation_started_at: null,
    notes: null,
    created_at: new Date().toISOString().replace("Z", ""),
    animal_tag: "H-9",
    created_by_id: 1,
    voided_at: null,
    void_reason: null,
    voided_by_id: null,
    entry_id: 41,
    ...overrides,
  };
}

let current: HealthEventOut;
let voidBodies: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  current = held();
  voidBodies = [];
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [current], total: 1, limit: 50, offset: 0 }),
    ),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: [],
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        completed_total: 0,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
    http.post("/api/health/events/:eventId/void-preview", () =>
      HttpResponse.json({
        scope: "event",
        target_count: 1,
        entry_live_count: 1,
        withdrawal_until: until,
        catch_ups: [],
        unasked: [],
        unasked_without_ask_again: [],
        vet_checks_closed: [],
        restriction_kept_animal_ids: [],
        ledger_adjusted: false,
      }),
    ),
    http.post("/api/health/events/:eventId/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      current = held({
        voided_at: "2026-12-10T06:00:00",
        void_reason: "Recorded on the wrong goat",
        voided_by_id: 1,
      });
      return HttpResponse.json({
        voided: [current],
        catch_up_task_id: null,
        catch_ups: [],
        unasked: [],
        vet_checks_closed: [],
        restriction_kept_animal_ids: [],
        ledger_adjusted: false,
      });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function holdBadges(container: HTMLElement): Element[] {
  return Array.from(
    container.querySelectorAll(
      '[data-slot="badge"][data-variant="destructive"], [data-slot="badge"][data-variant="warning"]',
    ),
  );
}

describe("voiding from the log", () => {
  it("strikes the row once the server has voided it, with no hold badge and no action", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const liveRow = await screen.findByTestId("health-event-row-41");
    expect(liveRow).toHaveAttribute("data-voided", "false");
    // The phone card carries the live hold as a destructive badge.
    expect(holdBadges(screen.getByTestId("health-event-card-41"))).not.toHaveLength(0);

    await user.click(within(liveRow).getByTestId("health-event-void-41"));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Recorded on the wrong goat");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    await user.click(within(dialog).getByTestId("health-void-withdrawal-confirm"));
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Recorded on the wrong goat",
      scope: "event",
      ask_again: true,
      lift_withdrawal_acknowledged: true,
    });

    await waitFor(() =>
      expect(screen.getByTestId("health-event-row-41")).toHaveAttribute("data-voided", "true"),
    );
    const struck = screen.getByTestId("health-event-row-41");
    expect(within(struck).getByTestId("health-event-voided-41")).toHaveTextContent(
      "Voided: Recorded on the wrong goat",
    );
    expect(holdBadges(struck)).toHaveLength(0);
    expect(within(struck).queryByTestId("health-event-void-41")).not.toBeInTheDocument();
    const card = screen.getByTestId("health-event-card-41");
    expect(card).toHaveAttribute("data-voided", "true");
    expect(holdBadges(card)).toHaveLength(0);
    expect(within(card).queryByTestId("health-event-void-card-41")).not.toBeInTheDocument();
  });

  it("shows the voided card's reason and hold as plain text in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    current = held({
      voided_at: "2026-12-10T06:00:00",
      void_reason: "తప్పు మేక",
      voided_by_id: 1,
    });
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const card = await screen.findByTestId("health-event-card-41");
    expect(card).toHaveAttribute("data-voided", "true");
    expect(within(card).getByTestId("health-event-voided-card-41")).toHaveTextContent(
      "రద్దయింది: తప్పు మేక",
    );
    expect(within(card).getByTestId("health-event-voided-hold-card-41")).toBeInTheDocument();
    expect(holdBadges(card)).toHaveLength(0);
    expect(within(card).queryByTestId("health-event-void-card-41")).not.toBeInTheDocument();
  });
});
