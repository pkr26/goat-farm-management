/**
 * breeding-05 (fe-livestock-5), independent tests, round 3: the way a worker
 * most often reaches a scan that is long overdue.
 *
 * A pregnancy-check duty left undone for months sits on the Duties board, and
 * its link opens the breeding page with ?ultrasound_id=<record>. When the
 * record is not on the list page the page fetches it on its own
 * (GET /api/breeding/:id) and mounts the same Ultrasound result dialog. These
 * cases hold that path to the day-200 rules: it opens on the service + 200
 * days, refuses a Pregnant answer on that date, and saves Not pregnant on it.
 * One more case switches the language while a past-ceiling dialog is open:
 * the hint follows the new language at once.
 *
 * The farm clock (Asia/Kolkata) is pinned, so the dates never depend on the
 * day the suite runs.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, useLanguage } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

const { navState } = vi.hoisted(() => ({ navState: { search: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(navState.search),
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

const MAX = farmVocabulary.facts.gestationWindowDays.max;
const DUE_DAY = 150;
/** Noon on 6 December 2026 at the farm (IST). */
const NOON = new Date("2026-12-06T06:30:00.000Z");
const TODAY = "2026-12-06";

function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (_, name: string) => String(vars[name]));
}

function record(
  id: number,
  bred: string,
  overrides: Partial<BreedingRecordOut> = {},
): BreedingRecordOut {
  return {
    id,
    doe_id: id + 100,
    buck_id: 900,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: `G-${id}`,
    buck_tag: "G-900",
    ...overrides,
  };
}

let listRecords: BreedingRecordOut[];
let detailRecords: Map<number, BreedingRecordOut>;
let scanPosts: { recordId: string; body: Record<string, unknown> }[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOON);
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
  navState.search = "";
  listRecords = [];
  detailRecords = new Map();
  scanPosts = [];
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: listRecords,
        candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
        total: listRecords.length,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/breeding/:recordId", ({ params }) => {
      const found = detailRecords.get(Number(params.recordId));
      return found
        ? HttpResponse.json(found)
        : HttpResponse.json({ detail: "Not found" }, { status: 404 });
    }),
    http.post("/api/breeding/:recordId/ultrasound", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      scanPosts.push({ recordId: String(params.recordId), body });
      const source = detailRecords.get(Number(params.recordId)) ?? listRecords[0];
      return HttpResponse.json({ ...source, ultrasound_done: true, outcome: "FAILED" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

describe("breeding-05 independent r3: an overdue pregnancy-check duty's link", () => {
  it("opens an off-page service on day 200, refuses Pregnant there and saves Not pregnant", async () => {
    const bred = addDays(TODAY, -230);
    const ceiling = addDays(bred, MAX);
    const due = addDays(bred, DUE_DAY);
    // The list page holds another, recent service; the linked one is fetched.
    listRecords = [record(3, addDays(TODAY, -10))];
    detailRecords.set(77, record(77, bred));
    navState.search = "?ultrasound_id=77";
    renderWithProviders(<BreedingPage />);

    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHint"], { days: MAX, date: formatDate(ceiling) }),
    );

    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
          date: formatDate(due),
          dueDay: DUE_DAY,
        }),
      ),
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(scanPosts).toEqual([]);

    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]).toEqual({
      recordId: "77",
      body: { result: "NOT_PREGNANT", date: ceiling },
    });
  });

  it("opens an on-page linked service inside its window on today, with no ceiling hint", async () => {
    const bred = addDays(TODAY, -60);
    listRecords = [record(41, bred)];
    navState.search = "?ultrasound_id=41";
    renderWithProviders(<BreedingPage />);

    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("scan-ceiling-hint")).not.toBeInTheDocument();
  });
});

function SwitchToTelugu() {
  const { setLanguage } = useLanguage();
  return (
    <button type="button" data-testid="switch-te" onClick={() => setLanguage("te")}>
      te
    </button>
  );
}

describe("breeding-05 independent r3: the language changes while a past-ceiling dialog is open", () => {
  it("shows the Pregnant ceiling hint in Telugu as soon as the language changes", async () => {
    const bred = addDays(TODAY, -230);
    const due = addDays(bred, DUE_DAY);
    listRecords = [record(52, bred)];
    renderWithProviders(
      <LanguageProvider>
        <SwitchToTelugu />
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    fireEvent.click(await within(table).findByRole("button", { name: "Ultrasound result" }));
    const dialog = await screen.findByRole("dialog");
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHintPregnant"], {
        date: formatDate(due),
        dueDay: DUE_DAY,
        max: MAX,
      }),
    );

    // The switch sits outside the modal: fire the click directly.
    fireEvent.click(screen.getByTestId("switch-te"));
    const template = te["breeding.ultrasound.ceilingHintPregnant"];
    expect(template).toBeDefined();
    await waitFor(() =>
      expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
        fill(template as string, {
          date: formatDate(due, "te"),
          dueDay: DUE_DAY,
          max: MAX,
        }),
      ),
    );
    expect(within(dialog).getByTestId("scan-ceiling-hint").textContent).not.toMatch(
      /[A-Za-z]{3,}/,
    );
    expect(within(dialog).getByLabelText(/\*/)).toHaveAttribute("max", due);
  });
});
