/**
 * Feed recipes page: recipe cards with ingredient lines, the bucket→recipe
 * allocation reference table, nav tabs, empty/error states and RBAC gating.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import RecipesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/recipes",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const PAYLOAD = {
  recipes: [
    {
      id: 1,
      code: "LACTATING_60_40",
      name: "Lactating 60/40",
      description: "For lactating does and growing kids",
      lines: [
        { ingredient: "Super Napier green fodder", kg_per_100kg: 36, category: "GREEN" },
        { ingredient: "Crushed maize", kg_per_100kg: 14, category: "ENERGY" },
      ],
    },
    {
      id: 2,
      code: "FATTENING_50_50",
      name: "Fattening 50/50",
      description: null,
      lines: [{ ingredient: "Maize DDGS", kg_per_100kg: 10, category: "PROTEIN" }],
    },
  ],
  allocation: [
    { bucket: "BREEDING", allocation: "LACTATING_60_40" },
    { bucket: "QUARANTINE", allocation: "dry roughage only (days 1–3) → MAINTENANCE" },
  ],
};

describe("RecipesPage", () => {
  beforeEach(() => {
    server.use(http.get("/api/feeding/recipes", () => HttpResponse.json(PAYLOAD)));
  });

  async function renderLoaded() {
    renderWithProviders(<RecipesPage />);
    expect(await screen.findByText("Lactating 60/40")).toBeInTheDocument();
  }

  it("renders a card per recipe with code badge and description", async () => {
    await renderLoaded();

    expect(screen.getByRole("heading", { name: "TMR recipes" })).toBeInTheDocument();
    // Code badge on the card (also echoed in the allocation table below).
    expect(screen.getAllByText("LACTATING_60_40").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("For lactating does and growing kids")).toBeInTheDocument();
    expect(screen.getByText("FATTENING_50_50")).toBeInTheDocument();
  });

  it("renders ingredient lines with kg/100kg and category", async () => {
    await renderLoaded();

    const row = screen.getByText("Super Napier green fodder").closest("tr") as HTMLElement;
    expect(within(row).getByText("36")).toBeInTheDocument();
    expect(within(row).getByText("GREEN")).toBeInTheDocument();

    const maize = screen.getByText("Crushed maize").closest("tr") as HTMLElement;
    expect(within(maize).getByText("14")).toBeInTheDocument();
    expect(within(maize).getByText("ENERGY")).toBeInTheDocument();
  });

  it("omits the description paragraph when the recipe has none", async () => {
    await renderLoaded();

    const card = screen.getByText("Fattening 50/50").closest("div");
    expect(card).not.toBeNull();
    // Only the other recipe's description exists.
    expect(screen.getAllByText(/For lactating does/)).toHaveLength(1);
  });

  it("renders the bucket → recipe allocation reference table", async () => {
    await renderLoaded();

    expect(
      screen.getByText("Bucket → recipe allocation (reference)"),
    ).toBeInTheDocument();
    const row = screen
      .getByText("dry roughage only (days 1–3) → MAINTENANCE")
      .closest("tr") as HTMLElement;
    // Buckets render through the enum vocabulary, never as raw codes.
    expect(within(row).getByText("Quarantine")).toBeInTheDocument();
  });

  it("links the feeding nav tabs", async () => {
    await renderLoaded();

    expect(screen.getByRole("link", { name: "Today's plan" })).toHaveAttribute("href", "/feeding");
    expect(screen.getByRole("link", { name: "Recipes" })).toHaveAttribute(
      "href",
      "/feeding/recipes",
    );
    expect(screen.getByRole("link", { name: "Inventory" })).toHaveAttribute(
      "href",
      "/feeding/inventory",
    );
  });

  it("renders no recipe cards when the list is empty", async () => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ recipes: [], allocation: [{ bucket: "BREEDING", allocation: "X" }] }),
      ),
    );
    renderWithProviders(<RecipesPage />);

    expect(
      await screen.findByText("Bucket → recipe allocation (reference)"),
    ).toBeInTheDocument();
    expect(screen.queryByText("LACTATING_60_40")).not.toBeInTheDocument();
  });

  it("shows the error detail when the recipes GET fails", async () => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "recipes unavailable" }, { status: 500 }),
      ),
    );
    renderWithProviders(<RecipesPage />);
    expect(await screen.findByText("recipes unavailable")).toBeInTheDocument();
  });

  it("denies access without feeding.view and never calls the endpoint", async () => {
    let calls = 0;
    server.use(
      permissionsHandler(["animals.view"]),
      http.get("/api/feeding/recipes", () => {
        calls += 1;
        return HttpResponse.json(PAYLOAD);
      }),
    );
    const { waitForAuthIdle } = renderWithProviders(<RecipesPage />);
    await waitForAuthIdle();

    expect(await screen.findByText("You don't have access to this page.")).toBeInTheDocument();
    expect(calls).toBe(0);
  });

  it("shows a permission error instead of misreporting no access", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 }),
      ),
    );
    renderWithProviders(<RecipesPage />);

    expect(
      await screen.findByText("Could not load your permissions — refresh the page to try again."),
    ).toBeInTheDocument();
  });
});

// feeding-03: each recipe card shows its book-value dry matter, Ca:P and salt,
// always with the "confirm with a feed test" note.
const COMPOSITION_PAYLOAD = {
  recipes: [
    {
      id: 1,
      code: "FATTENING_50_50",
      name: "Fattening 50:50",
      description: "Male kids day 91 → sale",
      lines: [{ ingredient: "Limestone (feed-grade calcite)", kg_per_100kg: 1.5, category: "CONCENTRATE" }],
      dm_pct: 70.1,
      ca_p_ratio: 2.2,
      salt_pct: 1,
    },
    {
      id: 2,
      code: "LOCAL_MIX",
      name: "Local mix",
      description: null,
      lines: [{ ingredient: "Cotton seed cake", kg_per_100kg: 99.5, category: "CONCENTRATE" }],
      dm_pct: 90,
      ca_p_ratio: null,
      salt_pct: 0.5,
    },
    {
      // A server from before feeding-03 sends no composition at all.
      id: 3,
      code: "CREEP",
      name: "Creep feed",
      description: null,
      lines: [{ ingredient: "Crushed maize", kg_per_100kg: 60, category: "CONCENTRATE" }],
    },
  ],
  allocation: [],
};

describe("RecipesPage composition (feeding-03)", () => {
  beforeEach(() => {
    server.use(http.get("/api/feeding/recipes", () => HttpResponse.json(COMPOSITION_PAYLOAD)));
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("shows dry matter, Ca:P and salt with the feed-test note in English", async () => {
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );
    const fattening = await screen.findByTestId("recipe-composition-FATTENING_50_50");
    expect(
      within(fattening).getByText("Dry matter 70.1% · Ca:P 2.2:1 · Salt 1 kg per 100 kg"),
    ).toBeInTheDocument();
    expect(
      within(fattening).getByText(
        "Book values — confirm with a feed test. Against urinary stones, the finisher ration (fed to male kids from day 91) needs Ca:P of at least 2:1; the ration for male kids aged 61–90 days awaits a vet decision.",
      ),
    ).toBeInTheDocument();

    // An ingredient without book values: Ca:P is reported unknown, never guessed.
    const local = screen.getByTestId("recipe-composition-LOCAL_MIX");
    expect(
      within(local).getByText("Dry matter 90% · Ca:P not known · Salt 0.5 kg per 100 kg"),
    ).toBeInTheDocument();

    // No composition from the server: no line, and the card still renders.
    expect(screen.getByText("Creep feed")).toBeInTheDocument();
    expect(screen.queryByTestId("recipe-composition-CREEP")).not.toBeInTheDocument();
  });

  it("shows the composition line and note in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );
    const fattening = await screen.findByTestId("recipe-composition-FATTENING_50_50");
    expect(document.documentElement.lang).toBe("te");
    expect(
      within(fattening).getByText(
        "పొడి పదార్థం 70.1% · కాల్షియం:ఫాస్ఫరస్ 2.2:1 · 100 కిలోల మేతలో ఉప్పు 1 కిలో",
      ),
    ).toBeInTheDocument();
    expect(
      within(fattening).getByText(
        "ఇవి పుస్తకాల్లోని సగటు లెక్కలు — మేతను ల్యాబ్‌లో పరీక్ష చేయించి నిర్ధారించుకోండి. మూత్రంలో రాళ్లు రాకుండా, 91వ రోజు నుండి మగ పిల్లలు తినే ఫ్యాటెనింగ్ మేతలో కాల్షియం:ఫాస్ఫరస్ కనీసం 2:1 ఉండాలి; 61–90 రోజుల మగ పిల్లల మేతపై పశువైద్యుడి నిర్ణయం ఇంకా రావాలి.",
      ),
    ).toBeInTheDocument();
    const local = screen.getByTestId("recipe-composition-LOCAL_MIX");
    expect(
      within(local).getByText(
        "పొడి పదార్థం 90% · కాల్షియం:ఫాస్ఫరస్ తెలియదు · 100 కిలోల మేతలో ఉప్పు 0.5 కిలో",
      ),
    ).toBeInTheDocument();
  });
});
