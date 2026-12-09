/**
 * te-fu-03 independent verification (round 1): the health log names each
 * seeded programme in the reader's language under the next-due date, on the
 * phone card and in the table, through programmeLabel. Checked for every
 * seeded name programmeLabel knows, for names that only look like one
 * (another case, a suffix, an Object prototype key), for a record with no
 * programme, and across a language switch; the English log keeps every name
 * exactly as stored.
 */

import { act, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, useLanguage } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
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

/** The seeded schedule templates (backend app/seed.py) programmeLabel names. */
const SEEDED: readonly [string, MessageKey][] = [
  ["FMD", "taskGen.programme.fmd"],
  ["PPR", "taskGen.programme.ppr"],
  ["Goat Pox", "taskGen.programme.goat_pox"],
  ["Enterotoxaemia (ET)", "taskGen.programme.et"],
  ["Haemorrhagic Septicaemia (HS)", "taskGen.programme.hs"],
  ["CCPP", "taskGen.programme.ccpp"],
  ["Deworming", "taskGen.programme.deworming"],
];

function makeEvent(id: number, overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id,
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
    // Far ahead, so the date renders plainly, never as a due-soon badge.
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
    animal_tag: `G-${String(id).padStart(3, "0")}`,
    ...overrides,
  };
}

let events: HealthEventOut[] = [];

beforeEach(() => {
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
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
  events = [];
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

function LanguageSwitch() {
  const { language, setLanguage } = useLanguage();
  return (
    <button type="button" data-testid="te-fu-03-switch" onClick={() => setLanguage(language === "en" ? "te" : "en")}>
      switch
    </button>
  );
}

async function renderLog(language: "en" | "te"): Promise<HTMLElement> {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <LanguageSwitch />
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  return screen.findByRole("table");
}

/** The table's next-due cell for the event in a body row (header row first). */
function nextDueCell(table: HTMLElement, eventIndex: number, language: "en" | "te"): HTMLElement {
  const column = within(table)
    .getAllByRole("columnheader")
    .findIndex((header) => header.textContent === translate(language, "health.table.nextDue"));
  expect(column).toBeGreaterThanOrEqual(0);
  const row = within(table).getAllByRole("row")[eventIndex + 1]!;
  return within(row).getAllByRole("cell")[column]!;
}

describe("the health log's programme name under the next-due date (te-fu-03)", () => {
  it("names every seeded programme in Telugu, on the card and in the table", async () => {
    events = SEEDED.map(([name], index) =>
      makeEvent(index + 1, { schedule_template_name: name, next_due_authority: `Dr. ${index + 1}` }),
    );
    const table = await renderLog("te");
    for (const [index, [name, key]] of SEEDED.entries()) {
      const shown = `${translate("te", key)} · Dr. ${index + 1}`;
      expect(await screen.findAllByText(shown), name).toHaveLength(2);
      expect(nextDueCell(table, index, "te").textContent, name).toContain(shown);
    }
    // No seeded name that has a Telugu label is left in English.
    for (const [name, key] of SEEDED) {
      if (translate("te", key) !== name) {
        expect(screen.queryByText(`${name} · Dr. ${SEEDED.findIndex(([n]) => n === name) + 1}`), name).toBeNull();
      }
    }
  });

  it("keeps every stored name in the English log exactly as it was", async () => {
    events = SEEDED.map(([name], index) =>
      makeEvent(index + 1, { schedule_template_name: name, next_due_authority: `Dr. ${index + 1}` }),
    );
    const table = await renderLog("en");
    for (const [index, [name]] of SEEDED.entries()) {
      expect(await screen.findAllByText(`${name} · Dr. ${index + 1}`), name).toHaveLength(2);
      expect(nextDueCell(table, index, "en").textContent, name).toContain(`${name} · Dr. ${index + 1}`);
    }
  });

  it("leaves a name that only resembles a seeded one, or is an object key, as typed", async () => {
    const lookalikes = ["deworming", "FMD booster", "Deworming (kids)", "constructor", "toString", "__proto__", "hasOwnProperty"];
    events = lookalikes.map((name, index) => makeEvent(index + 1, { schedule_template_name: name }));
    const table = await renderLog("te");
    for (const [index, name] of lookalikes.entries()) {
      expect(await screen.findAllByText(name), name).toHaveLength(2);
      expect(nextDueCell(table, index, "te").textContent, name).toContain(name);
    }
    expect(screen.queryByText(translate("te", "taskGen.programme.deworming"))).toBeNull();
    expect(screen.queryByText(translate("te", "taskGen.programme.fmd"))).toBeNull();
  });

  it("adds no programme line to a record without one", async () => {
    events = [makeEvent(1, { schedule_template_name: null, next_due_authority: "Dr. Rao" })];
    const table = await renderLog("te");
    const cell = nextDueCell(table, 0, "te");
    expect(cell.textContent).not.toContain("·");
    expect(cell.textContent).not.toContain("Dr. Rao");
    expect(cell.querySelector("span.block")).toBeNull();
  });

  it("follows a language switch both ways without a reload", async () => {
    events = [
      makeEvent(1, { schedule_template_name: "Haemorrhagic Septicaemia (HS)" }),
      makeEvent(2, { schedule_template_name: "Deworming", next_due_authority: "Dr. Patil" }),
    ];
    const table = await renderLog("en");
    expect(await screen.findAllByText("Haemorrhagic Septicaemia (HS)")).toHaveLength(2);
    expect(screen.getAllByText("Deworming · Dr. Patil")).toHaveLength(2);

    await act(async () => screen.getByTestId("te-fu-03-switch").click());
    const hs = translate("te", "taskGen.programme.hs");
    const deworm = `${translate("te", "taskGen.programme.deworming")} · Dr. Patil`;
    expect(await screen.findAllByText(hs)).toHaveLength(2);
    expect(screen.getAllByText(deworm)).toHaveLength(2);
    expect(screen.queryByText("Haemorrhagic Septicaemia (HS)")).toBeNull();
    expect(nextDueCell(table, 1, "te").textContent).toContain(deworm);

    await act(async () => screen.getByTestId("te-fu-03-switch").click());
    expect(await screen.findAllByText("Haemorrhagic Septicaemia (HS)")).toHaveLength(2);
    expect(screen.queryByText(hs)).toBeNull();
  });
});
