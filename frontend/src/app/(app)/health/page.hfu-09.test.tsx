/**
 * hfu-09 (F01, F03, F08): a wrong health record is voided from the event log.
 *
 * The owner sees "Void record" on every live row; the recorder only on their
 * own row entered today with no medicine hold or suspicion. A voided row
 * stays in the log, struck through (data-voided), with its reason, in English
 * and in Telugu, and never shows a live hold, suspicion or next-due badge.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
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
const justNow = new Date().toISOString().replace("Z", "");

function row(overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id: 1, animal_id: 3, purchase_batch_id: null, date: today, type: "VACCINE",
    product_name: "Raksha PPR", disease_target: "PPR", dose: null, route: null, vet_name: null,
    cost: null, next_due_date: null, schedule_template_name: "PPR", next_due_authority: null,
    product_lot: null, product_manufactured_on: null, product_expires_on: null,
    vaccine_valid_until: null, certificate_number: null, official_tag_number: null,
    administered_by: null, withdrawal_until: null, suspected_scheduled_disease: false,
    authority_notified_at: null, isolation_started_at: null, notes: null, created_at: justNow,
    animal_tag: "G-3", created_by_id: 1, voided_at: null, void_reason: null, voided_by_id: null,
    entry_id: 1,
    ...overrides,
  };
}

/** TEST_USER is user 1 (msw-server). */
const ownDose = row({ id: 11, entry_id: 11, animal_tag: "G-11" });
const othersDose = row({ id: 12, entry_id: 12, animal_tag: "G-12", created_by_id: 5 });
const yesterdaysDose = row({
  id: 13,
  entry_id: 13,
  animal_tag: "G-13",
  created_at: new Date(Date.now() - 36 * 3600 * 1000).toISOString(),
});
const heldTreatment = row({
  id: 14, entry_id: 14, animal_tag: "G-14", type: "TREATMENT", schedule_template_name: null,
  disease_target: null, product_name: "Oxytetracycline LA", withdrawal_until: addDays(today, 10),
});
const VOIDED = "2026-12-01T05:00:00";
const voidedHold = row({
  id: 31, entry_id: 31, animal_tag: "G-31", type: "TREATMENT", schedule_template_name: null,
  product_name: "Oxytetracycline LA", withdrawal_until: addDays(today, 10),
  voided_at: VOIDED, void_reason: "Recorded on the wrong pen", voided_by_id: 1,
});
const voidedDue = row({
  id: 32, entry_id: 32, animal_tag: "G-32", next_due_date: addDays(today, -2),
  next_due_authority: "Farm vet", voided_at: VOIDED, void_reason: "Wrong date", voided_by_id: 1,
});
const voidedSuspicion = row({
  id: 33, entry_id: 33, animal_tag: "G-33", type: "EXAM", schedule_template_name: null,
  suspected_scheduled_disease: true, voided_at: VOIDED, void_reason: "Wrong goat", voided_by_id: 1,
});

function serveLog(events: HealthEventOut[]) {
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
  );
}

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function liveBadges(container: HTMLElement): Element[] {
  return Array.from(
    container.querySelectorAll('[data-slot="badge"][data-variant="destructive"], [data-slot="badge"][data-variant="warning"]'),
  );
}

describe("who sees Void record (F03)", () => {
  it("shows it to the owner on every live row and never on a voided one", async () => {
    serveLog([ownDose, othersDose, yesterdaysDose, heldTreatment, voidedHold]);
    renderWithProviders(<HealthPage />);
    for (const id of [11, 12, 13, 14]) {
      expect(await screen.findByTestId(`health-event-void-${id}`)).toBeInTheDocument();
      expect(screen.getByTestId(`health-event-void-card-${id}`)).toBeInTheDocument();
    }
    expect(screen.queryByTestId("health-event-void-31")).not.toBeInTheDocument();
    expect(screen.queryByTestId("health-event-void-card-31")).not.toBeInTheDocument();
  });

  it("shows a health worker only their own same-day record without a hold", async () => {
    server.use(permissionsHandler(["health.view", "health.manage", "animals.view"]));
    serveLog([ownDose, othersDose, yesterdaysDose, heldTreatment]);
    renderWithProviders(<HealthPage />);
    expect(await screen.findByTestId("health-event-void-11")).toBeInTheDocument();
    for (const id of [12, 13, 14]) {
      expect(screen.queryByTestId(`health-event-void-${id}`)).not.toBeInTheDocument();
    }
  });

  it("shows nothing to a reader without health.manage", async () => {
    server.use(permissionsHandler(["health.view", "animals.view"]));
    serveLog([ownDose]);
    renderWithProviders(<HealthPage />);
    await screen.findByTestId("health-event-row-11");
    expect(screen.queryByTestId("health-event-void-11")).not.toBeInTheDocument();
  });

  it("opens the void dialog from the row", async () => {
    serveLog([ownDose]);
    server.use(
      http.post("/api/health/events/:eventId/void-preview", () =>
        HttpResponse.json({
          scope: "event", target_count: 1, entry_live_count: 1, withdrawal_until: null,
          catch_ups: [], unasked: [], unasked_without_ask_again: [], vet_checks_closed: [],
          restriction_kept_animal_ids: [], ledger_adjusted: false,
        })),
    );
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await user.click(await screen.findByTestId("health-event-void-11"));
    const dialog = await screen.findByTestId("health-void-dialog");
    expect(within(dialog).getByText("Void this health record")).toBeInTheDocument();
    expect(await within(dialog).findByTestId("health-void-preview")).toBeInTheDocument();
  });
});

describe("a voided row is struck history (F01)", () => {
  it("marks the row and card, shows the reason and no live badge", async () => {
    serveLog([voidedHold, voidedDue, voidedSuspicion, heldTreatment]);
    renderWithProviders(<HealthPage />);
    for (const event of [voidedHold, voidedDue, voidedSuspicion]) {
      const tableRow = await screen.findByTestId(`health-event-row-${event.id}`);
      const card = screen.getByTestId(`health-event-card-${event.id}`);
      expect(tableRow).toHaveAttribute("data-voided", "true");
      expect(card).toHaveAttribute("data-voided", "true");
      expect(screen.getByTestId(`health-event-voided-${event.id}`)).toHaveTextContent(
        `Voided: ${event.void_reason}`,
      );
      expect(screen.getByTestId(`health-event-voided-card-${event.id}`)).toHaveTextContent(
        `Voided: ${event.void_reason}`,
      );
      expect(liveBadges(tableRow)).toEqual([]);
      expect(liveBadges(card)).toEqual([]);
    }
    expect(screen.getByTestId("health-event-voided-hold-31")).toHaveTextContent("Not for sale until");
    expect(screen.getByTestId("health-event-voided-hold-card-31")).toHaveTextContent("Not for sale until");
    // Control: the live hold keeps its badge (the phone card's hold badge).
    expect(screen.getByTestId("health-event-row-14")).toHaveAttribute("data-voided", "false");
    const live = screen.getByTestId("health-event-card-14");
    expect(live).toHaveAttribute("data-voided", "false");
    expect(liveBadges(live).length).toBeGreaterThan(0);
  });

  it("reads the reason in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serveLog([voidedHold]);
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    await waitFor(() =>
      expect(screen.getByTestId("health-event-voided-31")).toHaveTextContent(
        "రద్దయింది: Recorded on the wrong pen",
      ),
    );
    expect(screen.getByTestId("health-event-row-31")).toHaveAttribute("data-voided", "true");
  });
});
