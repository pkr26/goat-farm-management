/**
 * Breeding register — below-md mobile card list (md:hidden) with ≥44px
 * touch-target actions alongside the untouched desktop table
 * (hidden md:block, min-w-[900px] floor). Mirrors the tasks board's
 * worker-UX pattern: the phone is the worker's primary device, and panning
 * a 9-column table inside a 390px screen is a scroll toy, not a register.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

beforeAll(() => {
  // jsdom lacks the pointer-capture / observer APIs Base UI relies on.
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

function makeRecord(overrides: Partial<BreedingRecordOut>): BreedingRecordOut {
  return {
    id: 1,
    doe_id: 10,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: "2026-07-01",
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: "2026-08-02",
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: "G-010",
    buck_tag: "G-020",
    ...overrides,
  };
}

const PENDING_REC = makeRecord({ id: 1 });
const PREGNANT_REC = makeRecord({
  id: 2,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 2,
  expected_kidding_date: "2026-11-28",
  outcome: "CONFIRMED_PREGNANT",
});

/** The below-md card list container (class-based lookup keeps jsdom honest —
 * Tailwind responsive classes are the source of truth for the breakpoint). */
function mobileCardList(): HTMLElement {
  const list = document.querySelector('[class~="md:hidden"]');
  expect(list).not.toBeNull();
  return list as HTMLElement;
}

function desktopTable(): HTMLElement {
  const wrapper = document.querySelector('[class~="md:block"]');
  expect(wrapper).not.toBeNull();
  const table = wrapper!.querySelector("table");
  expect(table).not.toBeNull();
  return table as HTMLElement;
}

describe("BreedingPage mobile card list", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [PENDING_REC, PREGNANT_REC],
          candidate_availability: null,
          total: 2,
          limit: 50,
          offset: 0,
        }),
      ),
    );
  });

  it("renders a below-md card per record and keeps the desktop table, both class-gated", async () => {
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-010");

    const cards = mobileCardList();
    // Both records render as cards with their key fields on the phone surface.
    expect(within(cards).getAllByText("G-010")).toHaveLength(2);
    expect(within(cards).getByText("Pending")).toBeInTheDocument();
    expect(within(cards).getByText("Confirmed Pregnant")).toBeInTheDocument();
    expect(within(cards).getByText(/Ultrasound due 2 Aug 2026/)).toBeInTheDocument();
    expect(within(cards).getByText(/Expected kidding: 28 Nov 2026/)).toBeInTheDocument();

    // The table stays untouched and hidden below md, keeping its wide floor.
    expect(desktopTable()).toHaveClass("min-w-[900px]");
  });

  it("links the doe and buck from the card when animals.view is held", async () => {
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-010");

    const card = mobileCardList().querySelectorAll(":scope > div")[0] as HTMLElement;
    expect(within(card).getByRole("link", { name: "G-010" })).toHaveAttribute(
      "href",
      "/animals/10",
    );
    expect(within(card).getByRole("link", { name: "G-020" })).toHaveAttribute(
      "href",
      "/animals/20",
    );
  });

  // breeding-09 (fe-livestock-7): a card for a record with no herd buck used
  // to read "G-010 × Buck #null" with a link to /animals/null.
  it("shows the semen buck or an off-farm buck on the card, never 'Buck #null'", async () => {
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [
            makeRecord({
              id: 31,
              method: "AI",
              buck_id: null,
              buck_tag: null,
              semen_sire_name: "Boer straw 114",
            }),
            makeRecord({
              id: 32,
              method: "AI_SEXED",
              buck_id: null,
              buck_tag: null,
              semen_sire_name: null,
            }),
            // breeding-01's off-farm pregnancy: NATURAL with no herd buck.
            makeRecord({ id: 33, method: "NATURAL", buck_id: null, buck_tag: null }),
          ],
          candidate_availability: null,
          total: 3,
          limit: 50,
          offset: 0,
        }),
      ),
    );
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("Boer straw 114");

    const list = mobileCardList();
    expect(list.textContent).not.toMatch(/#null|#undefined/);
    for (const link of within(list).getAllByRole("link")) {
      expect(link.getAttribute("href")).not.toMatch(/\/animals\/(null|undefined)$/);
    }
    const [named, unnamed, offFarm] = Array.from(
      list.querySelectorAll(":scope > div"),
    ) as HTMLElement[];

    expect(within(named).getByText("Boer straw 114").closest("a")).toBeNull();
    expect(within(named).getByTestId("breeding-method-chip")).toHaveTextContent("AI");
    expect(within(named).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
      "/animals/10",
    ]);

    expect(within(unnamed).getByText("Semen buck not recorded")).toBeInTheDocument();
    expect(within(unnamed).getByTestId("breeding-method-chip")).toHaveTextContent("AI (sexed)");
    expect(within(unnamed).getAllByRole("link")).toHaveLength(1);

    expect(within(offFarm).getByText("Off-farm buck")).toBeInTheDocument();
    expect(within(offFarm).queryByTestId("breeding-method-chip")).not.toBeInTheDocument();
    expect(within(offFarm).getAllByRole("link")).toHaveLength(1);
  });

  it("gives card actions ≥44px touch targets while table actions stay compact", async () => {
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-010");

    const cards = mobileCardList();
    const cardUltrasound = within(cards).getByRole("button", { name: "Ultrasound result" });
    expect(cardUltrasound).toHaveClass("h-11");
    const cardLoss = within(cards).getByRole("button", { name: "Record loss" });
    expect(cardLoss).toHaveClass("h-11");

    const table = desktopTable();
    expect(within(table).getByRole("button", { name: "Ultrasound result" })).toHaveClass("h-9");
    expect(within(table).getByRole("button", { name: "Record loss" })).toHaveClass("h-9");
  });

  it("opens the ultrasound dialog from the card action", async () => {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-010");

    await user.click(
      within(mobileCardList()).getByRole("button", { name: "Ultrasound result" }),
    );
    expect(
      await screen.findByRole("dialog", { name: "Ultrasound result" }),
    ).toBeInTheDocument();
  });
});
