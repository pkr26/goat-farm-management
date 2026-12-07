/**
 * decision-7-extras (UI decision 7): the Animals list marks a male kept for
 * breeding, on the table row and on the phone card.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver =
    ResizeObserverStub;
});

function animal(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    tag_number: `MK-${id}`,
    name: null,
    breed: "Osmanabadi",
    sex: "M",
    date_of_birth: "2026-01-10",
    estimated_dob: null,
    birth_type: "SINGLE",
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: 2.6,
    current_bucket: "MALE_KIDS",
    status: "ACTIVE",
    status_date: null,
    sale_price: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    retain_as_sire: false,
    notes: null,
    created_at: "2026-01-10T05:30:00Z",
    age_months: 10,
    latest_weight_kg: 22,
    ...overrides,
  };
}

beforeEach(() => {
  server.use(
    http.get("/api/animals", () =>
      HttpResponse.json({
        animals: [animal(1, { retain_as_sire: true }), animal(2), animal(3, { sex: "F", current_bucket: "FOUNDATION" })],
        total: 3,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("decision-7-extras: the Kept for breeding badge on the Animals list", () => {
  it("marks only the kept male, on his row and his card", async () => {
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByTestId("retain-as-sire-row-badge-1")).toHaveTextContent(
      "Kept for breeding",
    );
    expect(screen.getByTestId("retain-as-sire-badge-1")).toHaveTextContent("Kept for breeding");
    expect(screen.queryByTestId("retain-as-sire-row-badge-2")).toBeNull();
    expect(screen.queryByTestId("retain-as-sire-row-badge-3")).toBeNull();
  });

  it("says it in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <AnimalsPage />
      </LanguageProvider>,
    );
    expect(await screen.findByTestId("retain-as-sire-row-badge-1")).toHaveTextContent(
      translate("te", "animals.retainAsSire.badge"),
    );
  });
});
