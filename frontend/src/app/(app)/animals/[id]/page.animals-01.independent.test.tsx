/**
 * animals-01 independent verification (round 2): the animal profile's Move
 * bucket dialog after UI decision 7.
 *
 * The day-45 release now sends a bought male to Male kids, and FOUNDATION
 * (the doelings' pen) takes no new male. A buck an older release put in
 * Foundation is not moved automatically: the owner moves him from his
 * profile. The dialog must therefore offer him Male kids (the new
 * FOUNDATION -> MALE_KIDS move) and Breeding, never Foundation; never offer a
 * male anywhere else the doelings' pen; and never offer a doe the Male kids
 * pen. The same holds in Telugu.
 */

import { configure, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ id: "1" }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  configure({ asyncUtilTimeout: 3000 });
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

type User = ReturnType<typeof userEvent.setup>;

const ANIMAL = {
  id: 1,
  tag_number: "B7-0001",
  name: null,
  breed: "Osmanabadi",
  sex: "M",
  date_of_birth: null,
  estimated_dob: "2025-07-01",
  birth_type: null,
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  sale_price_per_kg: null,
  purchase_date: "2026-03-01",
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
  created_at: "2026-03-01T05:30:00Z",
  age_months: 17,
  latest_weight_kg: 31,
  days_in_current_bucket: 200,
};

function profile(animal: Partial<typeof ANIMAL>) {
  return {
    animal: { ...ANIMAL, ...animal },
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
}

let moveBodies: Record<string, unknown>[];

function serve(animal: Partial<typeof ANIMAL>) {
  server.use(http.get("/api/animals/1", () => HttpResponse.json(profile(animal))));
}

beforeEach(() => {
  moveBodies = [];
  serve({});
  server.use(
    http.post("/api/animals/1/move", async ({ request }) => {
      moveBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...ANIMAL, current_bucket: "MALE_KIDS" }, { status: 200 });
    }),
    http.get("/api/health/restrictions/1", ({ request }) => {
      const params = new URL(request.url).searchParams;
      return HttpResponse.json({
        animal_id: 1,
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: Number(params.get("limit") ?? 25),
        offset: Number(params.get("offset") ?? 0),
      });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openMoveDialog(user: User, buttonName: string | RegExp = "Move bucket") {
  await screen.findByRole("heading", { level: 1, name: /B7-0001/ });
  await user.click(await screen.findByRole("button", { name: buttonName }));
  return await screen.findByRole("dialog");
}

async function offeredPens(user: User, dialog: HTMLElement): Promise<string[]> {
  await user.click(within(dialog).getByRole("combobox"));
  const names = (await screen.findAllByRole("option")).map((option) => option.textContent ?? "");
  await user.keyboard("{Escape}");
  return names;
}

describe("Move bucket after release by sex (animals-01 independent, round 2)", () => {
  it("offers a buck the old release left in Foundation Male kids and Breeding, and moves him", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);
    const dialog = await openMoveDialog(user);

    const offered = await offeredPens(user, dialog);
    expect(offered).toContain("Male kids");
    expect(offered).toContain("Breeding");
    for (const forbidden of ["Foundation", "Female kids", "Resting", "Pregnancy A", "Delivery"]) {
      expect(offered, forbidden).not.toContain(forbidden);
    }

    await user.click(within(dialog).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "Male kids" }));
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(moveBodies).toHaveLength(1));
    expect(moveBodies[0]).toMatchObject({ to_bucket: "MALE_KIDS" });
    expect(moveBodies[0]).not.toHaveProperty("history_override", true);
  });

  it("never offers a male in Male kids or Breeding the doelings' Foundation pen", async () => {
    for (const bucket of ["MALE_KIDS", "BREEDING"]) {
      serve({ current_bucket: bucket });
      const user = userEvent.setup();
      const view = renderWithProviders(<AnimalProfilePage />);
      const dialog = await openMoveDialog(user);
      const offered = await offeredPens(user, dialog);
      expect(offered, bucket).not.toContain("Foundation");
      view.unmount();
    }
  });

  it("never offers a doe in Foundation the Male kids pen", async () => {
    serve({ sex: "F", tag_number: "B7-0001" });
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);
    const dialog = await openMoveDialog(user);
    const offered = await offeredPens(user, dialog);
    expect(offered).toContain("Breeding");
    expect(offered).not.toContain("Male kids");
  });

  it("offers the legacy buck the male kids' pen in Telugu, never Foundation", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    const dialog = await openMoveDialog(user, "దొడ్డి మార్చండి");
    const offered = await offeredPens(user, dialog);
    expect(offered).toContain("మగ పిల్లలు");
    expect(offered).not.toContain("ఫౌండేషన్");
  });
});
