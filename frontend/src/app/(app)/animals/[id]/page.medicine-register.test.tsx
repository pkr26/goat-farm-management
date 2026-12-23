/**
 * The animal profile's sale dialog (medicine-register): the sale facts for
 * the chosen date come from GET /api/animals/{id}/sale-check. A medicine
 * withdrawal names the date the sale is refused through; an FMD dose within
 * 60 days names its carcass-blemish caution (a warning: the sale goes
 * ahead); the crew's procedure (P7) is one tap away. Nothing shows when the
 * check finds neither.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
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

describe("AnimalProfilePage: the sale holds (medicine-register)", () => {
  let asked: (string | null)[];
  let saleCheck: Record<string, string | null>;

  beforeEach(() => {
    nav.id = "1";
    asked = [];
    saleCheck = { withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null };
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("on"));
        return HttpResponse.json(saleCheck);
      }),
    );
  });

  async function openSale() {
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByRole("heading", { level: 1, name: /G-001/ });
    await user.click(screen.getByRole("button", { name: "Change status" }));
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("names the withdrawal date and the FMD blemish caution, and the procedure", async () => {
    saleCheck = {
      withdrawal_until: "2027-01-19",
      fmd_dose_date: "2026-12-01",
      fmd_caution_until: "2027-01-30",
    };
    const { dialog } = await openSale();
    const hold = await within(dialog).findByTestId("sale-check-withdrawal");
    expect(hold).toHaveAttribute("data-tone", "destructive");
    expect(hold).toHaveTextContent(
      EN("animalDetail.statusDialog.withdrawalHold", { date: formatDate("2027-01-19") }),
    );
    const fmd = within(dialog).getByTestId("sale-check-fmd");
    expect(fmd).toHaveAttribute("data-tone", "warning");
    expect(fmd).toHaveTextContent(
      EN("animalDetail.statusDialog.fmdBlemish", {
        dose: formatDate("2026-12-01"),
        until: formatDate("2027-01-30"),
      }),
    );
    const procedure = within(dialog).getByTestId("sale-holds-procedure");
    expect(procedure).toHaveTextContent(EN("animalDetail.statusDialog.saleHoldsTitle"));
    expect(within(procedure).getAllByRole("listitem").map((item) => item.textContent)).toEqual(
      [1, 2, 3, 4].map((n) => EN(`animalDetail.statusDialog.saleHolds.step${n}` as never)),
    );
    // The sale is never disabled by them: the server refuses a held sale.
    expect(within(dialog).getByRole("button", { name: "Confirm" })).not.toBeDisabled();
  });

  it("shows nothing for a death: a dead goat is never held", async () => {
    saleCheck = {
      withdrawal_until: "2027-01-19",
      fmd_dose_date: "2026-12-01",
      fmd_caution_until: "2027-01-30",
    };
    const { user, dialog } = await openSale();
    await within(dialog).findByTestId("sale-check-withdrawal");
    await user.click(within(dialog).getByLabelText(/new status/i));
    await user.click(await screen.findByRole("option", { name: "Dead" }));
    await waitFor(() => expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument());
    expect(within(dialog).queryByTestId("sale-check-fmd")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-holds-procedure")).not.toBeInTheDocument();
  });

  it("asks again for the chosen date and shows nothing when the check finds nothing", async () => {
    const { dialog } = await openSale();
    await waitFor(() => expect(asked.length).toBeGreaterThan(0));
    expect(within(dialog).queryByTestId("sale-check-withdrawal")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("sale-check-fmd")).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/^date/i), { target: { value: "2026-12-15" } });
    await waitFor(() => expect(asked).toContain("2026-12-15"));
  });
});
