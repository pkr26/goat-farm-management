/**
 * ui-bug-09, independent tests (tester): the owner console's screening-flags
 * column follows the server's capabilities.
 *
 * What the implementer's tests leave out: every row keeping its cells under
 * the right headers on both kinds of server (nine columns with screening,
 * eight without, each figure under its own heading), the Telugu header, and
 * the worst-first ranking on overdue duties staying first either way.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { capabilitiesHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import OwnerPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/owner",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    selectFarm: vi.fn(),
    farmId: 1,
    farms: [
      { id: 1, name: "Overdue Farm", timezone: "Asia/Kolkata", role: null },
      { id: 2, name: "Flag Farm", timezone: "Asia/Kolkata", role: null },
    ],
  }),
}));

function farm(id: number, name: string, overdue: number, flags: number, holds: number) {
  return {
    farm_id: id,
    farm_name: name,
    timezone: "Asia/Kolkata",
    active_animals: 40 + id,
    overdue_duties: overdue,
    todays_duties_pending: 2,
    todays_duties_done: 1,
    kidding_watch: 0,
    movement_restricted: holds,
    open_screening_flags: flags,
    month_income: "0.00",
    month_expense: "0.00",
    month_net: "1250.00",
  };
}

beforeEach(() => {
  server.use(
    http.get("/api/owner/overview", () =>
      HttpResponse.json({
        farms: [farm(2, "Flag Farm", 0, 9, 0), farm(1, "Overdue Farm", 1, 0, 4)],
      }),
    ),
    http.get("/api/owner/benchmarks", () => HttpResponse.json({ days: 90, farms: [] })),
  );
});

function renderOwner(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <OwnerPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function overviewTable(): Promise<HTMLElement> {
  const cell = await screen.findByText("Overdue Farm");
  return cell.closest("table") as HTMLElement;
}

/** Each body row's cells keyed by the header above them. */
function rowsByHeader(table: HTMLElement): Record<string, string>[] {
  const headers = within(table)
    .getAllByRole("columnheader")
    .map((header) => header.textContent ?? "");
  return within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) => {
      const cells = within(row).getAllByRole("cell");
      expect(cells).toHaveLength(headers.length);
      return Object.fromEntries(headers.map((header, index) => [header, cells[index]!.textContent ?? ""]));
    });
}

describe("owner console columns (ui-bug-09, independent)", () => {
  it("keeps every figure under its own heading without the flags column", async () => {
    server.use(capabilitiesHandler({ screening: false }));
    renderOwner();
    const table = await overviewTable();
    await vi.waitFor(() => expect(within(table).getAllByRole("columnheader")).toHaveLength(8));
    const rows = rowsByHeader(table);
    // Overdue duties still rank first; the nine flags carry no weight here.
    expect(rows.map((row) => row[translate("en", "owner.overview.farm")])).toEqual([
      "Overdue Farm",
      "Flag Farm",
    ]);
    expect(rows[0]![translate("en", "owner.overview.holds")]).toBe("4");
    expect(rows[0]![translate("en", "owner.overview.active")]).toBe("41");
    expect(Object.values(rows[1]!)).not.toContain("9");
  });

  it("keeps nine columns, the badge under its heading, and overdue still first with it", async () => {
    server.use(capabilitiesHandler({ screening: true }));
    renderOwner();
    const table = await overviewTable();
    await vi.waitFor(() => expect(within(table).getAllByRole("columnheader")).toHaveLength(9));
    const rows = rowsByHeader(table);
    // 1 overdue (1000) outweighs 9 flags (900) in the worst-first score.
    expect(rows.map((row) => row[translate("en", "owner.overview.farm")])).toEqual([
      "Overdue Farm",
      "Flag Farm",
    ]);
    expect(rows[1]![translate("en", "owner.overview.flags")]).toBe("9");
    expect(rows[1]![translate("en", "owner.overview.holds")]).toBe("—");
  });

  it("leaves the Telugu flags heading out on a server without screening", async () => {
    server.use(capabilitiesHandler({ screening: false }));
    renderOwner("te");
    const table = await overviewTable();
    await vi.waitFor(() => expect(within(table).getAllByRole("columnheader")).toHaveLength(8));
    expect(
      within(table).queryByRole("columnheader", { name: translate("te", "owner.overview.flags") }),
    ).toBeNull();
  });
});
