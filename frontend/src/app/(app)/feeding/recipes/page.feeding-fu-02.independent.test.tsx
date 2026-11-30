/**
 * feeding-fu-02, independent tester: the recipes page.
 *
 * 1. The API now truncates Ca:P (a true 1.997:1 is served 1.99), so the page
 *    shows "1.99:1" next to the finisher's 2:1 floor, never "2:1"; a served
 *    2 still reads 2:1.
 * 7. The English composition note reads as a sentence ("the finisher ration
 *    (fed to male kids from day 91) needs ..."); the Telugu note, already
 *    clear, is unchanged.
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

const NOTE_EN =
  "Book values — confirm with a feed test. Against urinary stones, the finisher ration (fed to male kids from day 91) needs Ca:P of at least 2:1; the ration for male kids aged 61–90 days awaits a vet decision.";
const NOTE_TE =
  "ఇవి పుస్తకాల్లోని సగటు లెక్కలు — మేతను ల్యాబ్‌లో పరీక్ష చేయించి నిర్ధారించుకోండి. మూత్రంలో రాళ్లు రాకుండా, 91వ రోజు నుండి మగ పిల్లలు తినే ఫ్యాటెనింగ్ మేతలో కాల్షియం:ఫాస్ఫరస్ కనీసం 2:1 ఉండాలి; 61–90 రోజుల మగ పిల్లల మేతపై పశువైద్యుడి నిర్ణయం ఇంకా రావాలి.";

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
    urinary_acidifier: false,
  };
}

beforeEach(() => {
  server.use(
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({
        recipes: [
          // What the API serves for a true 1.9972:1 (maize, limestone, salt).
          recipe(1, "NEAR_TWO", 1.99),
          recipe(2, "EXACT_TWO", 2),
          recipe(3, "MAINTENANCE_75_25", 1.21),
        ],
        allocation: [],
        acidifier_caution_buckets: [],
      }),
    ),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("recipes page after feeding-fu-02", () => {
  it("shows the truncated ratio as served, and the reworded note", async () => {
    renderWithProviders(<RecipesPage />);
    const near = await screen.findByTestId("recipe-composition-NEAR_TWO");
    expect(near).toHaveTextContent("Ca:P 1.99:1");
    expect(near).not.toHaveTextContent("Ca:P 2:1");
    expect(screen.getByTestId("recipe-composition-EXACT_TWO")).toHaveTextContent("Ca:P 2:1");
    expect(screen.getByTestId("recipe-composition-MAINTENANCE_75_25")).toHaveTextContent(
      "Ca:P 1.21:1",
    );
    expect(within(near).getByText(NOTE_EN)).toBeInTheDocument();
    expect(near).not.toHaveTextContent("the finisher male kids eat from day 91 needs");
  });

  it("keeps the Telugu note", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <RecipesPage />
      </LanguageProvider>,
    );
    const near = await screen.findByTestId("recipe-composition-NEAR_TWO");
    expect(within(near).getByText(NOTE_TE)).toBeInTheDocument();
    expect(near).toHaveTextContent("కాల్షియం:ఫాస్ఫరస్ 1.99:1");
  });
});
