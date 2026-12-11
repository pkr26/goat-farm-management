/**
 * hfu-09 (F02): the animal's health list keeps a voided record, struck
 * through (data-voided) with its reason, offers "Void record" only where the
 * API would accept it, and never on a voided row.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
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

const ANIMAL = {
  id: 1,
  tag_number: "G-001",
  name: "Lakshmi",
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2025-05-10",
  estimated_dob: null,
  birth_type: "TWIN",
  source: "BORN",
  dam_id: 7,
  sire_id: 8,
  birth_weight: 2.4,
  current_bucket: "PREGNANCY_EARLY",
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
  notes: "Calm doe, good milker.",
  created_at: "2026-01-01T05:30:00Z",
  age_months: 14,
  latest_weight_kg: 32.5,
  days_in_current_bucket: 12,
};

const HEALTH_EVENT = {
  animal_id: 1,
  purchase_batch_id: null,
  dose: null,
  route: null,
  vet_name: null,
  schedule_template_name: null,
  next_due_authority: null,
  product_manufactured_on: null,
  product_expires_on: null,
  vaccine_valid_until: null,
  official_tag_number: null,
  administered_by: null,
  authority_notified_at: null,
  isolation_started_at: null,
  notes: null,
};

const PROFILE = {
  animal: ANIMAL,
  kids: [],
  kids_total: 0,
  kids_offset: 0,
  weights: [
    { id: 11, date: "2026-07-01", weight_kg: 28.44, bcs: 3, notes: "Pre-monsoon" },
    { id: 12, date: "2026-08-01", weight_kg: 32.5, bcs: null, notes: null },
  ],
  weights_total: 2,
  weights_offset: 0,
  moves: [
    {
      id: 31,
      from_bucket: null,
      to_bucket: "QUARANTINE",
      reason: null,
      effective_date: "2026-06-20",
      // Naive UTC, as the backend serialises BucketMoveOut.moved_at: 20:15 UTC
      // on 20 Jun is already 01:45 on 21 Jun for the Asia/Kolkata test farm.
      moved_at: "2026-06-20T20:15:00",
    },
    {
      id: 32,
      from_bucket: "QUARANTINE",
      to_bucket: "FEMALE_KIDS",
      reason: "Weaned into the doeling pen",
      effective_date: "2026-07-01",
      moved_at: "2026-07-01T04:30:00",
    },
    {
      id: 33,
      from_bucket: "FEMALE_KIDS",
      to_bucket: "PREGNANCY_EARLY",
      reason: "Confirmed pregnant",
      effective_date: "2026-07-25",
      moved_at: "2026-07-25T06:00:00",
    },
  ],
  moves_total: 3,
  moves_offset: 0,
  health_events: [
    {
      ...HEALTH_EVENT,
      id: 41,
      date: "2026-07-10",
      type: "VACCINE",
      product_name: "PPR vaccine",
      disease_target: null,
      cost: 45.5,
      next_due_date: "2027-07-10",
      product_lot: "PPR-2607",
      certificate_number: "CERT-41",
      withdrawal_until: "2026-07-20",
      suspected_scheduled_disease: true,
    },
    {
      ...HEALTH_EVENT,
      id: 42,
      date: "2026-07-12",
      type: "DEWORMING",
      product_name: null,
      disease_target: null,
      cost: null,
      next_due_date: null,
      product_lot: null,
      certificate_number: null,
      withdrawal_until: null,
      suspected_scheduled_disease: false,
    },
  ],
  health_events_total: 2,
  health_events_offset: 0,
  breedings: [],
  breedings_total: 0,
  breedings_offset: 0,
  history_limit: 25,
};

const today = farmToday();
const justNow = new Date().toISOString().replace("Z", "");
const VOIDED_ROW = {
  ...HEALTH_EVENT,
  id: 43,
  date: "2026-07-14",
  type: "TREATMENT",
  product_name: "Oxytetracycline LA",
  disease_target: null,
  cost: 30,
  next_due_date: null,
  product_lot: "OXY-1",
  certificate_number: null,
  withdrawal_until: "2026-07-30",
  suspected_scheduled_disease: false,
  created_at: "2026-07-14T05:00:00",
  created_by_id: 1,
  voided_at: "2026-07-15T05:00:00",
  voided_by_id: 1,
  void_reason: "Recorded on the wrong goat",
  entry_id: 43,
};
const OWN_TODAY = {
  ...HEALTH_EVENT,
  id: 44,
  date: today,
  type: "VACCINE",
  product_name: "PPR vaccine",
  disease_target: "PPR",
  cost: null,
  next_due_date: null,
  product_lot: null,
  certificate_number: null,
  withdrawal_until: null,
  suspected_scheduled_disease: false,
  created_at: justNow,
  created_by_id: 1,
  voided_at: null,
  voided_by_id: null,
  void_reason: null,
  entry_id: 44,
};
const OTHERS_TODAY = { ...OWN_TODAY, id: 45, entry_id: 45, created_by_id: 9 };

function serve() {
  server.use(
    http.get("/api/animals/1", () =>
      HttpResponse.json({
        ...PROFILE,
        health_events: [VOIDED_ROW, OWN_TODAY, OTHERS_TODAY],
        health_events_total: 3,
      }),
    ),
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  serve();
});

describe("the animal's voided health records (F02)", () => {
  it("strikes a voided record, gives its reason and offers no void on it", async () => {
    renderWithProviders(<AnimalProfilePage />);
    const voided = await screen.findByTestId("animal-health-event-43");
    expect(voided).toHaveAttribute("data-voided", "true");
    expect(screen.getByTestId("animal-health-event-voided-43")).toHaveTextContent(
      "Voided: Recorded on the wrong goat",
    );
    expect(screen.getByTestId("animal-health-event-voided-trace-43")).toHaveTextContent(
      "Lot OXY-1",
    );
    expect(screen.queryByTestId("animal-health-event-void-43")).not.toBeInTheDocument();
    // The owner may void every live record.
    expect(screen.getByTestId("animal-health-event-44")).toHaveAttribute("data-voided", "false");
    expect(screen.getByTestId("animal-health-event-void-44")).toBeInTheDocument();
    expect(screen.getByTestId("animal-health-event-void-45")).toBeInTheDocument();
  });

  it("offers a health worker only their own same-day record", async () => {
    server.use(permissionsHandler(["animals.view", "health.view", "health.manage"]));
    renderWithProviders(<AnimalProfilePage />);
    expect(await screen.findByTestId("animal-health-event-void-44")).toBeInTheDocument();
    expect(screen.queryByTestId("animal-health-event-void-45")).not.toBeInTheDocument();
  });

  it("offers nothing to a reader without health.manage", async () => {
    server.use(permissionsHandler(["animals.view", "health.view"]));
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByTestId("animal-health-event-44");
    expect(screen.queryByTestId("animal-health-event-void-44")).not.toBeInTheDocument();
  });

  it("reads the reason in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    const voided = await screen.findByTestId("animal-health-event-voided-43");
    expect(voided).toHaveTextContent("రద్దయింది: Recorded on the wrong goat");
    expect(within(screen.getByTestId("animal-health-event-43")).queryByRole("button")).toBeNull();
  });
});
