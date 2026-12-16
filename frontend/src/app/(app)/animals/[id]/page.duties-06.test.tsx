/**
 * duties-06 (UI-030): herd tag links keep their context.
 *
 * Tag links on the pens board (/buckets), in a purchase batch's dialog, in an
 * animal's offspring table and on its dam and sire went to /animals/{id} with
 * no returnTo, so the profile's back link always said 'Back to animals'. They
 * now carry where they came from, and the back link names it: 'Back to pens',
 * 'Back to batch #12', the tag of the animal the operator came from, and
 * 'Back to duties' for the tablet board. A destination the map has no words
 * for says 'Back', never another page's name.
 */

import type { QueryClient } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { getAnimalProfileApiAnimalsAnimalIdGetQueryKey } from "@/api/generated/endpoints";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const nav = vi.hoisted(() => ({ id: "1", search: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => `/animals/${nav.id}`,
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ id: nav.id }),
}));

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
  name: null,
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2025-05-10",
  estimated_dob: null,
  birth_type: "TWIN",
  source: "BORN",
  dam_id: 7,
  sire_id: 8,
  birth_weight: 2.4,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  status_notes: null,
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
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
};

const PROFILE = {
  animal: ANIMAL,
  kids: [
    {
      id: 21,
      tag_number: "G-021",
      sex: "F",
      date_of_birth: "2026-03-01",
      status: "ACTIVE",
    },
  ],
  kids_total: 1,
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

beforeEach(() => {
  nav.id = "1";
  nav.search = "";
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
  server.use(
    http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
    http.get("/api/health/restrictions/1", () =>
      HttpResponse.json({
        animal_id: 1,
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: 25,
        offset: 0,
      }),
    ),
  );
});

async function renderProfile(
  queryClient = createTestQueryClient(),
  seed: (client: QueryClient) => void = () => {},
) {
  // Signing in selects the farm, which empties the cache: anything the
  // operator loaded before this page is seeded after that, then the page.
  const view = renderWithProviders(<div />, queryClient);
  await view.waitForAuthIdle();
  seed(queryClient);
  view.rerender(<AnimalProfilePage />);
  await screen.findByRole("heading", { level: 1, name: /G-001/ });
  return view;
}

function backLink(): HTMLElement {
  return screen.getByTestId("back-link");
}

describe("duties-06: the profile's back link names where the tag link came from", () => {
  it("says 'Back to pens' for a tag link from the pens board", async () => {
    nav.search = "?returnTo=%2Fbuckets";
    await renderProfile();
    expect(backLink()).toHaveTextContent("Back to pens");
    expect(backLink()).toHaveAttribute("href", "/buckets");
  });

  it("says 'Back to batch #12' for a tag link from a purchase batch, and reopens it", async () => {
    nav.search = `?returnTo=${encodeURIComponent("/purchases?batch=12")}`;
    await renderProfile();
    expect(backLink()).toHaveTextContent("Back to batch #12");
    expect(backLink()).toHaveAttribute("href", "/purchases?batch=12");
  });

  it("names the animal the operator came from by its tag", async () => {
    nav.search = "?returnTo=%2Fanimals%2F7";
    // Its profile is still in this tab's cache, on whatever page of history.
    await renderProfile(createTestQueryClient(), (client) =>
      client.setQueryData(
        getAnimalProfileApiAnimalsAnimalIdGetQueryKey(7, { history_limit: 25, kids_offset: 25 }),
        {
          status: 200,
          data: { ...PROFILE, animal: { ...ANIMAL, id: 7, tag_number: "D-101" } },
          headers: new Headers(),
        },
      ),
    );
    expect(backLink()).toHaveTextContent("Back to D-101");
    expect(backLink()).toHaveAttribute("href", "/animals/7");
  });

  it("names it by number when its profile was never loaded in this tab", async () => {
    nav.search = "?returnTo=%2Fanimals%2F7";
    await renderProfile();
    expect(backLink()).toHaveTextContent("Back to #7");
  });

  it("never takes another animal's tag for the one it returns to", async () => {
    nav.search = "?returnTo=%2Fanimals%2F7";
    await renderProfile(createTestQueryClient(), (client) =>
      client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(70), {
        status: 200,
        data: { ...PROFILE, animal: { ...ANIMAL, id: 70, tag_number: "X-070" } },
        headers: new Headers(),
      }),
    );
    expect(backLink()).toHaveTextContent("Back to #7");
  });

  it("says 'Back to duties' for the tablet board", async () => {
    nav.search = "?returnTo=%2Fworker";
    await renderProfile();
    expect(backLink()).toHaveTextContent("Back to duties");
    expect(backLink()).toHaveAttribute("href", "/worker");
  });

  it("says 'Back' for a page the map has no words for, never 'Back to animals'", async () => {
    nav.search = "?returnTo=%2Freports";
    await renderProfile();
    expect(backLink()).toHaveTextContent(/^Back$/);
    expect(backLink()).toHaveAttribute("href", "/reports");
  });

  it("keeps 'Back to animals' with no returnTo", async () => {
    await renderProfile();
    expect(backLink()).toHaveTextContent("Back to animals");
    expect(backLink()).toHaveAttribute("href", "/animals");
  });

  it("names the pens, the batch and the animal in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    for (const [search, text] of [
      ["?returnTo=%2Fbuckets", "దొడ్లకు తిరిగి"],
      [`?returnTo=${encodeURIComponent("/purchases?batch=12")}`, "బ్యాచ్ #12కు తిరిగి"],
      ["?returnTo=%2Fanimals%2F7", "#7కు తిరిగి"],
      ["?returnTo=%2Fworker", "పనులకు తిరిగి"],
    ] as const) {
      nav.search = search;
      const view = renderWithProviders(
        <LanguageProvider>
          <AnimalProfilePage />
        </LanguageProvider>,
      );
      await screen.findByRole("heading", { level: 1, name: /G-001/ });
      expect(backLink()).toHaveTextContent(text);
      view.unmount();
    }
  });
});

describe("duties-06: the profile's own tag links keep their context", () => {
  it("sends the offspring, dam and sire links back to this animal", async () => {
    await renderProfile();
    expect(screen.getByRole("link", { name: "G-021" })).toHaveAttribute(
      "href",
      "/animals/21?returnTo=%2Fanimals%2F1",
    );
    expect(screen.getByRole("link", { name: "#7" })).toHaveAttribute(
      "href",
      "/animals/7?returnTo=%2Fanimals%2F1",
    );
    expect(screen.getByRole("link", { name: "#8" })).toHaveAttribute(
      "href",
      "/animals/8?returnTo=%2Fanimals%2F1",
    );
  });
});
