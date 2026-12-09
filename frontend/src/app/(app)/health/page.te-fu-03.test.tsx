/**
 * te-fu-03: the health log names a seeded programme in the reader's language
 * under each next-due date, on the phone card and in the table, as the herd
 * round panel does (programmeLabel). A Telugu session showed 'Deworming' and
 * 'FMD' in English. A programme name the vet typed stays as typed.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

function makeEvent(overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id: 1,
    animal_id: 3,
    purchase_batch_id: null,
    date: "2026-07-15",
    type: "VACCINE",
    product_name: null,
    disease_target: null,
    dose: null,
    route: null,
    vet_name: null,
    cost: null,
    // Far enough ahead to render as a plain date, not a due-soon badge.
    next_due_date: "2027-07-15",
    schedule_template_name: null,
    next_due_authority: null,
    product_lot: null,
    product_manufactured_on: null,
    product_expires_on: null,
    vaccine_valid_until: null,
    certificate_number: null,
    official_tag_number: null,
    administered_by: null,
    withdrawal_until: null,
    suspected_scheduled_disease: false,
    authority_notified_at: null,
    isolation_started_at: null,
    notes: null,
    created_at: "2026-01-01T00:00:00Z",
    animal_tag: "G-003",
    ...overrides,
  };
}

const EVENTS: HealthEventOut[] = [
  makeEvent({
    id: 1,
    type: "DEWORMING",
    schedule_template_name: "Deworming",
    next_due_authority: "Dr. Patil",
  }),
  makeEvent({ id: 2, schedule_template_name: "FMD" }),
  makeEvent({
    id: 3,
    schedule_template_name: "Monsoon booster (vet)",
    next_due_authority: "Dr. Rao",
  }),
];

beforeEach(() => {
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: EVENTS, total: EVENTS.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () =>
      HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 }),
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
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

async function renderLog(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  return screen.findByRole("table");
}

/** The Telugu table's next-due cell for an event, by its row (header row first). */
function nextDueCell(table: HTMLElement, eventIndex: number): HTMLElement {
  const row = within(table).getAllByRole("row")[eventIndex + 1]!;
  const column = within(table)
    .getAllByRole("columnheader")
    .findIndex((header) => header.textContent === translate("te", "health.table.nextDue"));
  expect(column).toBeGreaterThanOrEqual(0);
  return within(row).getAllByRole("cell")[column]!;
}

describe("the health log's next-due programme in Telugu (te-fu-03)", () => {
  it("names the Deworming programme by the glossary's deworming word, on the card and in the table", async () => {
    const table = await renderLog("te");
    const deworm = TE_CORE_TERMS.deworm.word;
    // One line on the phone card, one in the table.
    expect(await screen.findAllByText(`${deworm} · Dr. Patil`)).toHaveLength(2);
    expect(screen.queryByText(/Deworming/)).not.toBeInTheDocument();
    const cell = nextDueCell(table, 0);
    expect(cell.textContent).toContain(`${deworm} · Dr. Patil`);
  });

  it("names a seeded vaccine programme in Telugu too", async () => {
    const table = await renderLog("te");
    const fmd = translate("te", "taskGen.programme.fmd");
    expect(fmd).not.toBe("FMD");
    expect(await screen.findAllByText(fmd)).toHaveLength(2);
    expect(nextDueCell(table, 1).textContent).toContain(fmd);
  });

  it("keeps a programme name the vet typed as typed", async () => {
    const table = await renderLog("te");
    expect(await screen.findAllByText("Monsoon booster (vet) · Dr. Rao")).toHaveLength(2);
    expect(nextDueCell(table, 2).textContent).toContain("Monsoon booster (vet) · Dr. Rao");
  });

  it("leaves the English log as it was", async () => {
    await renderLog("en");
    expect(await screen.findAllByText("Deworming · Dr. Patil")).toHaveLength(2);
    expect(screen.getAllByText("FMD")).toHaveLength(2);
    expect(screen.getAllByText("Monsoon booster (vet) · Dr. Rao")).toHaveLength(2);
  });
});
