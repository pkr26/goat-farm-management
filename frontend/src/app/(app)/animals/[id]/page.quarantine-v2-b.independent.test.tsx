/**
 * quarantine-v2 round B, verification round 3 (the independent tester): the
 * live sale the server refuses for a goat whose brucellosis tests are not
 * finished (repair 2, R40 (1)-(4), R35). The status dialog explains the
 * refusal next to the form in the active language (English and Telugu), and
 * the sentence never asks for the vet's certificate box: a certificate does
 * not finish a brucellosis test.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "1" }),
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

type User = ReturnType<typeof userEvent.setup>;

const ANIMAL = {
  id: 1,
  tag_number: "B7-02",
  name: null,
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: null,
  estimated_dob: "2025-03-01",
  birth_type: null,
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "QUARANTINE",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  sale_price_per_kg: null,
  purchase_date: "2027-03-01",
  purchase_price: 9000,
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
  created_at: "2027-03-01T05:30:00Z",
  age_months: 25,
  latest_weight_kg: 31,
  days_in_current_bucket: 53,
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

function fill(template: string, params: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => params[name] ?? `{${name}}`);
}

async function pickOption(user: User, trigger: HTMLElement, name: string) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("AnimalProfilePage: a live sale refused while brucellosis tests are unfinished", () => {
  let statusBodies: Record<string, unknown>[];
  let refusal: Record<string, unknown>;

  beforeEach(() => {
    statusBodies = [];
    refusal = {};
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", () =>
        HttpResponse.json({ withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null }),
      ),
      http.post("/api/animals/1/status", async ({ request }) => {
        statusBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(refusal, { status: 409 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  /** Open the status dialog in ``language``, pick Sold and confirm: the
   * server's refusal shown next to the form. */
  async function trySale(language: "en" | "te") {
    const words = language === "te" ? te : en;
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    await screen.findByRole("heading", { level: 1, name: /B7-02/ });
    await user.click(screen.getByRole("button", { name: words["animalDetail.actions.changeStatus"] }));
    const dialog = await screen.findByRole("dialog");
    const sold = language === "te" ? "అమ్మబడింది" : "Sold";
    const statusPicker = dialog.querySelector<HTMLElement>("#animal-new-status");
    expect(statusPicker).not.toBeNull();
    await pickOption(user, statusPicker!, sold);
    await user.click(within(dialog).getByRole("button", { name: words["animalDetail.statusDialog.confirm"] }));
    await waitFor(() => expect(statusBodies).toHaveLength(1));
    return within(dialog).findByTestId("status-server-error");
  }

  it("explains BRUCELLOSIS_PENDING in English and asks for no certificate", async () => {
    refusal = {
      detail: "B7-02 is sold for meat only when the brucellosis tests are finished",
      reason: "SLAUGHTER_ONLY",
      params: { tag: "B7-02", bar: "EGGS_AFTER_REDRENCH", problem: "BRUCELLOSIS_PENDING" },
    };
    const message = await trySale("en");
    expect(message).toHaveTextContent(
      fill(en["serverErrors.slaughterOnly.BRUCELLOSIS_PENDING"], { tag: "B7-02" }),
    );
    expect(statusBodies[0]).toMatchObject({ new_status: "SOLD" });
    // A certificate does not finish a brucellosis test: no certificate box.
    expect(screen.queryByLabelText(/certificate/i)).not.toBeInTheDocument();
  });

  it("explains INVESTIGATION_OPEN in English", async () => {
    refusal = {
      detail: "B7-02's brucellosis tests are not finished",
      reason: "SLAUGHTER_ONLY",
      params: { tag: "B7-02", bar: "INVESTIGATION_OPEN", problem: "INVESTIGATION_OPEN" },
    };
    const message = await trySale("en");
    expect(message).toHaveTextContent(
      fill(en["serverErrors.slaughterOnly.INVESTIGATION_OPEN"], { tag: "B7-02" }),
    );
  });

  it("explains BRUCELLOSIS_PENDING in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    refusal = {
      detail: "B7-02 is sold for meat only when the brucellosis tests are finished",
      reason: "SLAUGHTER_ONLY",
      params: { tag: "B7-02", bar: "EGGS_AFTER_REDRENCH", problem: "BRUCELLOSIS_PENDING" },
    };
    const message = await trySale("te");
    expect(message).toHaveTextContent(
      fill(te["serverErrors.slaughterOnly.BRUCELLOSIS_PENDING"] ?? "missing", { tag: "B7-02" }),
    );
    expect(message.textContent ?? "").not.toMatch(/brucellosis tests are finished/);
  });
});
