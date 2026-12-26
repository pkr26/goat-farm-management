/**
 * kidding-litter-and-colostrum: the Kidding page's history shows what the
 * kidding stored (the dam's ET and tetanus status, each kid's colostral ET
 * protection, a confirmed coccidiosis case), and a health.manage user records
 * or withdraws a litter's confirmed coccidiosis
 * (POST /api/kidding/{id}/coccidiosis), which puts toltrazuril at the 4-week
 * check of its kidding window. The record dialog says what the colostrum
 * answer decides.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { KiddingListOut, KiddingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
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

const TODAY = farmToday();
const BORN = addDays(TODAY, -30);

function record(overrides: Partial<KiddingRecordOut> = {}): KiddingRecordOut {
  return {
    id: 71,
    doe_id: 7,
    date: BORN,
    breeding_record_id: 31,
    ease: "NORMAL",
    parity: 1,
    placenta_passed: true,
    mastitis_suspected: false,
    notes: null,
    created_at: "2026-01-01T00:00:00Z",
    dam_et_status: "BOOSTED",
    dam_tt_status: "NOT_BOOSTED",
    coccidiosis_confirmed_on: null,
    kids: [
      {
        id: 1,
        tag: "G-007-K1",
        sex: "M",
        birth_weight: null,
        status: "ALIVE",
        mortality_reported_at: null,
        colostrum_within_2h: true,
        navel_dipped: null,
        dam_rejected: false,
        colostral_et_protected: true,
        animal_id: 101,
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: 2,
        tag: "G-007-K2",
        sex: "F",
        birth_weight: null,
        status: "ALIVE",
        mortality_reported_at: null,
        colostrum_within_2h: null,
        navel_dipped: null,
        dam_rejected: false,
        colostral_et_protected: false,
        animal_id: 102,
        created_at: "2026-01-01T00:00:00Z",
      },
    ],
    doe_tag: "G-007",
    ...overrides,
  };
}

function listing(records: KiddingRecordOut[]): KiddingListOut {
  return {
    records,
    upcoming: [],
    upcoming_total: 0,
    upcoming_limit: 25,
    upcoming_offset: 0,
    overdue: [],
    overdue_total: 0,
    overdue_limit: 25,
    overdue_offset: 0,
    total: records.length,
    limit: 50,
    offset: 0,
  };
}

let current: KiddingRecordOut;
let posts: { id: string; body: Record<string, unknown> }[];

beforeEach(() => {
  current = record();
  posts = [];
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => HttpResponse.json(listing([current]))),
    http.post("/api/kidding/:id/coccidiosis", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push({ id: String(params.id), body });
      current = { ...current, coccidiosis_confirmed_on: (body.confirmed_on as string | null) ?? null };
      return HttpResponse.json(current);
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function historyTable(): HTMLElement {
  const card = screen.getByText("Recent kiddings").closest("[data-slot='card']") as HTMLElement;
  return card.querySelector('[class~="md:block"] table') as HTMLElement;
}

describe("kidding-litter-and-colostrum: the history shows the stored statuses", () => {
  it("names the dam's ET and tetanus status and each kid's colostral protection", async () => {
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    const table = historyTable();
    expect(within(table).getByText(/dam's ET boosted before kidding/)).toBeInTheDocument();
    expect(within(table).getByText(/dam's tetanus not boosted/)).toBeInTheDocument();
    expect(table).toHaveTextContent("protected against ET by colostrum");
    expect(table).toHaveTextContent("no colostral ET protection: ET at 7 days");
  });

  it("shows the facts in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    await waitFor(() =>
      expect(document.body).toHaveTextContent(te["kidding.history.damEtBoosted"]!),
    );
    expect(document.body).toHaveTextContent(te["kidding.history.etUnprotected"]!);
  });
});

describe("kidding-litter-and-colostrum: a litter's confirmed coccidiosis", () => {
  it("records the confirmation date and shows it on the row", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    await user.click(within(historyTable()).getByTestId("kidding-coccidiosis-71"));
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    expect(dialog).toHaveTextContent("toltrazuril 20 mg/kg");
    const confirmedOn = addDays(TODAY, -2);
    const input = within(dialog).getByLabelText(en["kidding.coccidiosis.dateLabel"]);
    await user.clear(input);
    await user.type(input, confirmedOn);
    await user.click(within(dialog).getByTestId("coccidiosis-save"));
    await waitFor(() => expect(posts).toEqual([{ id: "71", body: { confirmed_on: confirmedOn } }]));
    await waitFor(() =>
      expect(historyTable()).toHaveTextContent(`coccidiosis confirmed ${formatDate(confirmedOn)}`),
    );
  });

  it("refuses a date before the litter was born", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    await user.click(within(historyTable()).getByTestId("kidding-coccidiosis-71"));
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    const input = within(dialog).getByLabelText(en["kidding.coccidiosis.dateLabel"]);
    await user.clear(input);
    await user.type(input, addDays(BORN, -1));
    expect(
      within(dialog).getByText(`Cannot be before the litter was born (${formatDate(BORN)}).`),
    ).toBeInTheDocument();
    expect(within(dialog).getByTestId("coccidiosis-save")).toBeDisabled();
    expect(posts).toEqual([]);
  });

  it("withdraws a confirmation entered by mistake", async () => {
    current = record({ coccidiosis_confirmed_on: addDays(TODAY, -3) });
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    await user.click(within(historyTable()).getByTestId("kidding-coccidiosis-71"));
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    await user.click(within(dialog).getByTestId("coccidiosis-withdraw"));
    await waitFor(() => expect(posts).toEqual([{ id: "71", body: { confirmed_on: null } }]));
  });

  it("is offered only to a user who may record health events", async () => {
    server.use(
      permissionsHandler(ALL_PERMISSIONS.filter((permission) => permission !== "health.manage")),
    );
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    expect(within(historyTable()).queryByTestId("kidding-coccidiosis-71")).not.toBeInTheDocument();
  });
});
