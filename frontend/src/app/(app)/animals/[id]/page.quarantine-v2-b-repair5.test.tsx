/**
 * quarantine-v2 round B, repair 5 (RR8): a Johne's suspect (her blood test
 * positive, her dung test and both repeats negative) is shown as one on her own
 * page until both tests are done again six months after her release.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { translate } from "@/lib/i18n";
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

const HISTORY = ["kids", "weights", "moves", "health_events", "breedings"] as const;
const PROFILE = {
  animal: {
    id: 1, tag_number: "G-001", name: null, breed: "Osmanabadi", sex: "F", date_of_birth: "2024-05-10",
    estimated_dob: null, birth_type: null, source: "PURCHASED", dam_id: null, sire_id: null,
    birth_weight: null, current_bucket: "FOUNDATION", status: "ACTIVE", status_date: null,
    sale_price: null, purchase_date: "2026-11-01", purchase_price: 9000, seller_name: null,
    cull_candidate: false, movement_restricted: false, restriction_reason: null,
    suspected_scheduled_disease: false, suspected_disease: null, restriction_version: 0,
    created_at: "2026-11-01T05:30:00Z", age_months: 31, latest_weight_kg: 34, days_in_current_bucket: 20,
  },
  ...Object.fromEntries(HISTORY.flatMap((name) => [[name, []], [`${name}_total`, 0], [`${name}_offset`, 0]])),
  history_limit: 25,
};

describe("repair 5: a Johne's suspect on her page", () => {
  it.each([
    [true, 1],
    [false, 0],
  ])("suspect %s", async (suspect, shown) => {
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json({ ...PROFILE, johnes_suspect: suspect })),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", () =>
        HttpResponse.json({ withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null }),
      ),
    );
    renderWithProviders(<AnimalProfilePage />);
    expect((await screen.findAllByText(/G-001/)).length).toBeGreaterThan(0);
    const notes = screen.queryAllByTestId("animal-johnes-suspect");
    expect(notes).toHaveLength(shown);
    if (suspect) expect(notes[0]).toHaveTextContent(translate("en", "animalDetail.johnesSuspect"));
  });
});
