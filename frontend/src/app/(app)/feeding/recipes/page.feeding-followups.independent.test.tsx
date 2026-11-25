/**
 * Independent verification of the recipes-page follow-up: Ca:P is shown to
 * two decimals and never rounded up (so nothing under the finisher's 2:1
 * floor reads as 2:1), binary noise never knocks a ratio down a step, and
 * the Telugu page shows the same figures.
 */

import { screen } from "@testing-library/react";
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
    salt_pct: 0.5,
  };
}

// Values whose x100 is not exact in binary (2.3 * 100 = 229.99999999999997,
// 1.15 * 100 = 114.99999999999999, 0.29 * 100 = 28.999999999999996) must not
// lose a hundredth; values just under the floor must not gain one.
const RATIOS: Array<[string, number, string]> = [
  ["NOISE_UP", 2.3, "2.3"],
  ["NOISE_MID", 1.15, "1.15"],
  ["NOISE_LOW", 0.29, "0.29"],
  ["UNDER_FLOOR", 1.996, "1.99"],
  ["HALF_UNDER", 1.995, "1.99"],
  ["AT_FLOOR", 2.0, "2"],
  ["OVER_FLOOR", 2.009, "2"],
];

describe("RecipesPage Ca:P (independent)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({
          recipes: RATIOS.map(([code, ratio], index) => recipe(index + 1, code, ratio)),
          allocation: [],
        }),
      ),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("shows two decimals, rounded down, with no binary-noise loss", async () => {
    renderWithProviders(<RecipesPage />);
    await screen.findByTestId("recipe-composition-NOISE_UP");
    for (const [code, , shown] of RATIOS) {
      expect(screen.getByTestId(`recipe-composition-${code}`), code).toHaveTextContent(
        `Ca:P ${shown}:1`,
      );
    }
    expect(screen.getByTestId("recipe-composition-UNDER_FLOOR")).not.toHaveTextContent(
      "Ca:P 2:1",
    );
  });

  it("shows the same figures on the Telugu page", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );
    const under = await screen.findByTestId("recipe-composition-UNDER_FLOOR");
    expect(under).toHaveTextContent("కాల్షియం:ఫాస్ఫరస్ 1.99:1");
    expect(under).not.toHaveTextContent("కాల్షియం:ఫాస్ఫరస్ 2:1");
    expect(under).toHaveTextContent("100 కిలోల మేతలో ఉప్పు 0.5 కిలో");
    expect(screen.getByTestId("recipe-composition-NOISE_UP")).toHaveTextContent(
      "కాల్షియం:ఫాస్ఫరస్ 2.3:1",
    );
  });
});
