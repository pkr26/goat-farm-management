/**
 * Wave-1 follow-up on the recipes page: Ca:P was formatted to one decimal,
 * so a 1.95:1 ration read "2:1" right next to the note that male kids need
 * at least 2:1; and the note claimed every male kid needs 2:1 while the
 * page assigns 61-90-day males LACTATING_60_40 at about 1.8:1. Ca:P now
 * shows two decimals, never rounded up, and the note names the finisher
 * floor and the grower ration's pending vet decision.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import RecipesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding/recipes",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function recipe(id: number, code: string, caP: number) {
  return {
    id,
    code,
    name: code,
    description: null,
    lines: [{ ingredient: "Crushed maize", kg_per_100kg: 100, category: "CONCENTRATE" }],
    dm_pct: 70,
    ca_p_ratio: caP,
    salt_pct: 1,
  };
}

describe("RecipesPage Ca:P display (follow-up)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({
          recipes: [
            recipe(1, "JUST_UNDER", 1.95),
            recipe(2, "NEARLY", 1.999),
            recipe(3, "AT_FLOOR", 2),
            recipe(4, "FINISHER", 2.2),
          ],
          allocation: [],
        }),
      ),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("never shows a ratio under the 2:1 floor as 2:1", async () => {
    renderWithProviders(<RecipesPage />);
    const under = await screen.findByTestId("recipe-composition-JUST_UNDER");
    expect(under).toHaveTextContent("Ca:P 1.95:1");
    expect(under).not.toHaveTextContent("Ca:P 2:1");
    expect(screen.getByTestId("recipe-composition-NEARLY")).toHaveTextContent("Ca:P 1.99:1");
    expect(screen.getByTestId("recipe-composition-AT_FLOOR")).toHaveTextContent("Ca:P 2:1");
    expect(screen.getByTestId("recipe-composition-FINISHER")).toHaveTextContent("Ca:P 2.2:1");
  });

  it("states the finisher floor and the grower ration's pending vet decision", async () => {
    renderWithProviders(<RecipesPage />);
    const block = await screen.findByTestId("recipe-composition-FINISHER");
    expect(
      within(block).getByText(
        "Book values — confirm with a feed test. Against urinary stones, the finisher ration (fed to male kids from day 91) needs Ca:P of at least 2:1; the ration for male kids aged 61–90 days awaits a vet decision.",
      ),
    ).toBeInTheDocument();
    expect(block).not.toHaveTextContent("Male kids need Ca:P of at least 2:1");
  });

  it("uses the number-neutral kilo in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );
    const block = await screen.findByTestId("recipe-composition-FINISHER");
    expect(block).toHaveTextContent("100 కిలోల మేతలో ఉప్పు 1 కిలో");
    expect(block).not.toHaveTextContent("1 కిలోలు");
    expect(block).toHaveTextContent(
      "91వ రోజు నుండి మగ పిల్లలు తినే ఫ్యాటెనింగ్ మేతలో కాల్షియం:ఫాస్ఫరస్ కనీసం 2:1 ఉండాలి; 61–90 రోజుల మగ పిల్లల మేతపై పశువైద్యుడి నిర్ణయం ఇంకా రావాలి.",
    );
  });
});
