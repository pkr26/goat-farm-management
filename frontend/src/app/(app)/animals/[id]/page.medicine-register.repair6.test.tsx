/**
 * The animal profile's sale dialog, medicine register round-6 repair: the
 * sale facts (a medicine withdrawal's last day, an FMD dose's carcass-blemish
 * caution) are shown only for the date chosen now. While they are read the
 * dialog says it is checking and shows none of an earlier date's or an
 * earlier opening's answer; a failure says so (the server still refuses a
 * sale inside a withdrawal). Nothing is read from an earlier answer, even
 * under the app's own 15-second freshness.
 */

import { QueryClient } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { setActiveLanguage } from "@/lib/active-language";
import { formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const nav = vi.hoisted(() => ({ id: "1", search: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ id: nav.id }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;
});

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const ANIMAL = {
  id: 1,
  tag_number: "G-001",
  name: "Raju",
  breed: "Osmanabadi",
  sex: "M",
  date_of_birth: "2025-05-10",
  estimated_dob: null,
  birth_type: "TWIN",
  source: "BORN",
  dam_id: null,
  sire_id: null,
  birth_weight: 2.4,
  current_bucket: "MALE_KIDS",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  sale_price_per_kg: null,
  purchase_date: null,
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  movement_restricted: false,
  restriction_reason: null,
  suspected_scheduled_disease: false,
  suspected_disease: null,
  authority_notified_at: null,
  restriction_cleared_at: null,
  restriction_cleared_by_id: null,
  restriction_clearance_reference: null,
  restriction_version: 0,
  mortality_cause: null,
  mortality_cause_code: null,
  disposal_method: null,
  necropsy_done: false,
  necropsy_findings: null,
  mortality_reported_at: null,
  notes: null,
  created_at: "2026-01-01T05:30:00Z",
  age_months: 19,
  latest_weight_kg: 32.5,
  days_in_current_bucket: 12,
};

const PROFILE = {
  animal: ANIMAL,
  kids: [],
  kids_total: 0,
  kids_offset: 0,
  weights: [],
  weights_total: 0,
  weights_offset: 0,
  moves: [],
  moves_total: 0,
  moves_offset: 0,
  health_events: [],
  health_events_total: 0,
  health_events_offset: 0,
  breedings: [],
  breedings_total: 0,
  breedings_offset: 0,
  history_limit: 25,
};

/** Held through 19 Jan 2027, with an FMD dose's caution to 30 Jan, for a
 *  sale today; nothing for a sale dated 15 Dec 2026 (before the dose). */
const HELD = { withdrawal_until: "2027-01-19", fmd_dose_date: "2026-12-01", fmd_caution_until: "2027-01-30" };
const NOTHING = { withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null };

describe("AnimalProfilePage: the sale facts only for the date chosen now (round 6)", () => {
  let asked: (string | null)[];
  let answer: (on: string | null) => Record<string, string | null> | Response;
  let gate: Promise<void> | null;
  let release: () => void;

  function holdChecks() {
    gate = new Promise((resolve) => {
      release = () => {
        gate = null;
        resolve();
      };
    });
  }

  beforeEach(() => {
    nav.id = "1";
    asked = [];
    answer = (on) => (on === "2026-12-15" ? NOTHING : HELD);
    gate = null;
    release = () => {};
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", async ({ request }) => {
        const on = new URL(request.url).searchParams.get("on");
        asked.push(on);
        if (gate !== null) await gate;
        const out = answer(on);
        return out instanceof Response ? out : HttpResponse.json(out);
      }),
    );
  });

  afterEach(() => {
    release();
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    setActiveLanguage("en");
  });

  async function openSale(client?: QueryClient, ui = <AnimalProfilePage />) {
    const user = userEvent.setup();
    renderWithProviders(ui, client);
    await screen.findByRole("heading", { level: 1, name: /G-001/ });
    return { user, dialog: await openDialog(user) };
  }

  async function openDialog(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole("button", { name: /Change status|స్థితి/ }));
    return screen.findByRole("dialog");
  }

  const holdText = EN("animalDetail.statusDialog.withdrawalHold", { date: formatDate(HELD.withdrawal_until) });

  function expectChecking(dialog: HTMLElement, loading = EN("animalDetail.statusDialog.saleCheckLoading")) {
    expect(within(dialog).getByTestId("sale-check-loading")).toHaveTextContent(loading);
    expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-check-fmd")).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(holdText);
  }

  it("says it is checking while the date's facts load, and shows none of the earlier date's", async () => {
    holdChecks();
    const { dialog } = await openSale();
    await waitFor(() => expect(asked).toHaveLength(1));
    expectChecking(dialog);
    release();
    expect(await within(dialog).findByTestId("sale-check-withdrawal")).toHaveTextContent(holdText);
    expect(within(dialog).getByTestId("sale-check-fmd")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-check-loading")).not.toBeInTheDocument();

    // A sale dated before the dose: the facts for that date, never today's.
    holdChecks();
    fireEvent.change(within(dialog).getByLabelText(/^date/i), { target: { value: "2026-12-15" } });
    expectChecking(dialog);
    await waitFor(() => expect(asked).toContain("2026-12-15"));
    expectChecking(dialog);
    release();
    await waitFor(() => expect(within(dialog).queryByTestId("sale-check-loading")).not.toBeInTheDocument());
    expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-check-fmd")).not.toBeInTheDocument();
  });

  it("says the facts could not be checked when the check fails, and still lets the sale be confirmed", async () => {
    answer = () => HttpResponse.json({ detail: "boom" }, { status: 500 });
    const { dialog } = await openSale();
    expect(await within(dialog).findByTestId("sale-check-failed")).toHaveTextContent(
      EN("animalDetail.statusDialog.saleCheckFailed"),
    );
    expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-check-loading")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Confirm" })).not.toBeDisabled();
  });

  it("reads the facts afresh at each opening, never from the last opening's answer", async () => {
    const client = new QueryClient({
      defaultOptions: {
        queries: { retry: false, refetchOnWindowFocus: false, staleTime: 15_000 },
        mutations: { retry: false },
      },
    });
    const { user, dialog } = await openSale(client);
    expect(await within(dialog).findByTestId("sale-check-withdrawal")).toHaveTextContent(holdText);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The withdrawal was corrected meanwhile: the next opening reads it again.
    answer = () => NOTHING;
    holdChecks();
    const before = asked.length;
    const again = await openDialog(user);
    expectChecking(again);
    await waitFor(() => expect(asked.length).toBeGreaterThan(before));
    expectChecking(again);
    release();
    await waitFor(() => expect(within(again).queryByTestId("sale-check-loading")).not.toBeInTheDocument());
    expect(within(again).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
  });

  it("says it is checking, and that a failure could not be checked, in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    holdChecks();
    const { dialog } = await openSale(
      undefined,
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    await waitFor(() => expect(asked).toHaveLength(1));
    expect(within(dialog).getByTestId("sale-check-loading")).toHaveTextContent(
      TE("animalDetail.statusDialog.saleCheckLoading"),
    );
    expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
    answer = () => HttpResponse.json({ detail: "boom" }, { status: 500 });
    release();
    expect(await within(dialog).findByTestId("sale-check-failed")).toHaveTextContent(
      TE("animalDetail.statusDialog.saleCheckFailed"),
    );
  });
});
