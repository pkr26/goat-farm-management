/**
 * frontend-03 independent verification (round 1): the pen board in Telugu.
 *
 * The sidebar sent a Telugu owner to 'పెంటలు' (dung heaps) and the page they
 * landed on was headed 'బకెట్‌లు' (pails). The page must now be headed with
 * the sidebar's own word, and every pen on it — the card chrome, the column
 * header, the empty pen — must say the one glossary pen word.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BucketsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/buckets",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function animal(id: number, tag: string) {
  return {
    id,
    tag_number: tag,
    name: null,
    breed: "Osmanabadi",
    sex: "F",
    date_of_birth: "2025-05-10",
    estimated_dob: null,
    birth_type: null,
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: null,
    current_bucket: "BREEDING",
    status: "ACTIVE",
    status_date: null,
    sale_price: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    notes: null,
    created_at: "2026-01-01T05:30:00Z",
    age_months: 14,
    latest_weight_kg: 30.5,
    days_in_current_bucket: 21,
  };
}

const ROWS = [
  {
    bucket: "BREEDING",
    name: "Breeding Bucket",
    who: "Does ready to conceive",
    exit_rule: "Confirmed pregnant → PREGNANCY_EARLY",
    daily_kg_per_head: 1.5,
    animals_total: 1,
    animals_limit: 100,
    animals_page_path: "/animals?bucket=BREEDING",
    animals: [animal(1, "NZB-101")],
  },
  {
    bucket: "QUARANTINE",
    name: "Quarantine",
    who: "New arrivals, 45 days",
    exit_rule: "",
    daily_kg_per_head: 1.25,
    animals_total: 0,
    animals_limit: 100,
    animals_page_path: "/animals?bucket=QUARANTINE",
    animals: [],
  },
];

beforeEach(() => {
  server.use(http.get("/api/buckets", () => HttpResponse.json(ROWS)));
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function renderIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  renderWithProviders(
    <LanguageProvider>
      <BucketsPage />
    </LanguageProvider>,
  );
}

describe("pen board headings and chrome (frontend-03, independent round 1)", () => {
  it("heads the Telugu page with the sidebar's pen word and names every pen దొడ్డి", async () => {
    renderIn("te");
    await screen.findByText("NZB-101");

    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading).toHaveTextContent(translate("te", "nav.buckets"));
    expect(heading).toHaveTextContent(TE_PEN.many);
    expect(screen.getByText(`ఒక్కో ${TE_PEN.to} రోజువారీ మేత ప్రణాళిక, అందులో ఎన్ని మేకలు ఉన్నాయో.`)).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: `${TE_PEN.in} రోజులు` })).toBeInTheDocument();
    expect(screen.getByText(`ఈ ${TE_PEN.in} మేకలు లేవు.`)).toBeInTheDocument();
    // No Telugu on the page calls a pen a dung heap, a pail or a writing pen.
    expect(document.body.textContent).not.toMatch(/పెంట|బకెట్|పెన్/u);
  });

  it("keeps the English page headed Buckets, the same as its sidebar link", async () => {
    renderIn("en");
    await screen.findByText("NZB-101");
    expect(screen.getByRole("heading", { level: 1, name: "Buckets" })).toBeInTheDocument();
    expect(translate("en", "nav.buckets")).toBe("Buckets");
    expect(screen.getByRole("columnheader", { name: "Days in bucket" })).toBeInTheDocument();
  });
});
