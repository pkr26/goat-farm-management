/**
 * feeding-03 independent verification: the recipes page shows each seeded
 * recipe's book-value dry matter, Ca:P and salt, always with the
 * "confirm with a feed test" note, in English and Telugu. The payload is what
 * the reformulated API serves (independently recomputed: FATTENING 2.20,
 * LACTATING 1.82, FLUSH 1.51, CREEP 1.60, MAINTENANCE 1.21 with the Ca 20 /
 * P 12 mineral mix; Ca:P truncated, never rounded up, since feeding-fu-02), so the new limestone, salt and ammonium chloride lines
 * are visible where a manager checks a ration. A ration without salt says
 * "0 kg" instead of hiding the gap, and an older server without the fields
 * still renders its cards.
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

const GREEN = "Super Napier green fodder";
const STOVER = "Dry jowar stover";
const LIMESTONE = "Limestone (feed-grade calcite)";
const NH4CL = "Ammonium chloride (feed grade)";

type Line = { ingredient: string; kg_per_100kg: number; category: string };
const line = (ingredient: string, kg: number, category = "CONCENTRATE"): Line => ({
  ingredient,
  kg_per_100kg: kg,
  category,
});

const SEEDED_PAYLOAD = {
  recipes: [
    {
      id: 1,
      code: "FATTENING_50_50",
      name: "Fattening 50:50",
      description: "Male kids day 91 → sale (50% roughage / 50% concentrate)",
      lines: [
        line(GREEN, 30, "ROUGHAGE_WET"),
        line(STOVER, 20, "ROUGHAGE_DRY"),
        line("Crushed maize", 23),
        line("Maize DDGS", 5),
        line("Soya DOC", 10),
        line("Mustard DOC", 7.5),
        line("Mineral mix", 1.5),
        line(LIMESTONE, 1.5),
        line("Salt", 1),
        line(NH4CL, 0.5),
      ],
      dm_pct: 70.1,
      ca_p_ratio: 2.2,
      salt_pct: 1,
    },
    {
      id: 2,
      code: "LACTATING_60_40",
      name: "Lactating 60:40",
      description: "Lactating does, growing doelings, frame-builder kids day 61–90",
      lines: [
        line(GREEN, 36, "ROUGHAGE_WET"),
        line(STOVER, 24, "ROUGHAGE_DRY"),
        line("Crushed maize", 14),
        line("Maize DDGS", 4.8),
        line("Soya DOC", 6),
        line("Mustard DOC", 10),
        line("DORB", 2),
        line("Mineral mix", 1.2),
        line(LIMESTONE, 1),
        line("Salt", 1),
      ],
      dm_pct: 66.12,
      ca_p_ratio: 1.82,
      salt_pct: 1,
    },
    {
      id: 3,
      code: "MAINTENANCE_75_25",
      name: "Maintenance 75:25",
      description: "Resting dry-off, breeding, early pregnancy, dry bucks",
      lines: [
        line(GREEN, 45, "ROUGHAGE_WET"),
        line(STOVER, 30, "ROUGHAGE_DRY"),
        line("Crushed maize", 7.5),
        line("Maize DDGS", 2.5),
        line("Soya DOC", 3),
        line("Mustard DOC", 3.75),
        line("DORB", 5.25),
        line("Mineral mix", 2),
        line("Salt", 1),
      ],
      dm_pct: 60.15,
      ca_p_ratio: 1.21,
      salt_pct: 1,
    },
    {
      id: 4,
      code: "FLUSH_70_30",
      name: "Flush 70:30",
      description: "3–4 weeks pre-breeding flush; resting does days ~10–30",
      lines: [
        line(GREEN, 42, "ROUGHAGE_WET"),
        line(STOVER, 28, "ROUGHAGE_DRY"),
        line("Crushed maize", 10.5),
        line("Maize DDGS", 4.5),
        line("Soya DOC", 4.5),
        line("Mustard DOC", 4.5),
        line("DORB", 3.6),
        line("Mineral mix", 0.9),
        line(LIMESTONE, 0.5),
        line("Salt", 1),
      ],
      dm_pct: 62.14,
      ca_p_ratio: 1.51,
      salt_pct: 1,
    },
    {
      id: 5,
      code: "CREEP",
      name: "Creep feed",
      description: "Kids weeks 2–8, dry concentrate only (approx 60/30/10 + mineral)",
      lines: [
        line("Crushed maize", 59),
        line("Soya DOC", 30),
        line("Maize DDGS", 8),
        line("Mineral mix", 1),
        line(LIMESTONE, 1.5),
        line("Salt", 0.5),
      ],
      dm_pct: 90,
      ca_p_ratio: 1.6,
      salt_pct: 0.5,
    },
  ],
  allocation: [
    { bucket: "MALE_KIDS", allocation: "Day ≤90 LACTATING_60_40 (frame-builder), day 91+ FATTENING_50_50" },
  ],
};

const EN_LINES: Record<string, string> = {
  FATTENING_50_50: "Dry matter 70.1% · Ca:P 2.2:1 · Salt 1 kg per 100 kg",
  LACTATING_60_40: "Dry matter 66.1% · Ca:P 1.82:1 · Salt 1 kg per 100 kg",
  MAINTENANCE_75_25: "Dry matter 60.2% · Ca:P 1.21:1 · Salt 1 kg per 100 kg",
  FLUSH_70_30: "Dry matter 62.1% · Ca:P 1.51:1 · Salt 1 kg per 100 kg",
  CREEP: "Dry matter 90% · Ca:P 1.6:1 · Salt 0.5 kg per 100 kg",
};
const EN_NOTE =
  "Book values — confirm with a feed test. Against urinary stones, the finisher ration (fed to male kids from day 91) needs Ca:P of at least 2:1; the ration for male kids aged 61–90 days awaits a vet decision.";

const TE_LINES: Record<string, string> = {
  FATTENING_50_50: "పొడి పదార్థం 70.1% · కాల్షియం:ఫాస్ఫరస్ 2.2:1 · 100 కిలోల మేతలో ఉప్పు 1 కిలో",
  LACTATING_60_40: "పొడి పదార్థం 66.1% · కాల్షియం:ఫాస్ఫరస్ 1.82:1 · 100 కిలోల మేతలో ఉప్పు 1 కిలో",
  MAINTENANCE_75_25:
    "పొడి పదార్థం 60.2% · కాల్షియం:ఫాస్ఫరస్ 1.21:1 · 100 కిలోల మేతలో ఉప్పు 1 కిలో",
  FLUSH_70_30: "పొడి పదార్థం 62.1% · కాల్షియం:ఫాస్ఫరస్ 1.51:1 · 100 కిలోల మేతలో ఉప్పు 1 కిలో",
  CREEP: "పొడి పదార్థం 90% · కాల్షియం:ఫాస్ఫరస్ 1.6:1 · 100 కిలోల మేతలో ఉప్పు 0.5 కిలో",
};
const TE_NOTE =
  "ఇవి పుస్తకాల్లోని సగటు లెక్కలు — మేతను ల్యాబ్‌లో పరీక్ష చేయించి నిర్ధారించుకోండి. మూత్రంలో రాళ్లు రాకుండా, 91వ రోజు నుండి మగ పిల్లలు తినే ఫ్యాటెనింగ్ మేతలో కాల్షియం:ఫాస్ఫరస్ కనీసం 2:1 ఉండాలి; 61–90 రోజుల మగ పిల్లల మేతపై పశువైద్యుడి నిర్ణయం ఇంకా రావాలి.";

function renderPage() {
  return renderWithProviders(
    <LanguageProvider>
      <RecipesPage />
    </LanguageProvider>,
  );
}

function recipeCard(code: string): HTMLElement {
  const composition = screen.getByTestId(`recipe-composition-${code}`);
  // The card holds both the composition block and the ingredient table.
  const card = composition.parentElement;
  expect(card).not.toBeNull();
  return card as HTMLElement;
}

describe("RecipesPage feeding-03 composition (independent)", () => {
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  describe("with the reformulated seed", () => {
    beforeEach(() => {
      server.use(http.get("/api/feeding/recipes", () => HttpResponse.json(SEEDED_PAYLOAD)));
    });

    it("shows dry matter, Ca:P and salt with the feed-test note on every recipe (English)", async () => {
      renderPage();
      await screen.findByTestId("recipe-composition-FATTENING_50_50");
      for (const [code, text] of Object.entries(EN_LINES)) {
        const block = screen.getByTestId(`recipe-composition-${code}`);
        expect(within(block).getByText(text)).toBeInTheDocument();
        expect(within(block).getByText(EN_NOTE)).toBeInTheDocument();
      }
      expect(screen.getAllByText(EN_NOTE)).toHaveLength(5);
    });

    it("lists the new additives on the rations that carry them, and the acidifier only on the finisher", async () => {
      renderPage();
      await screen.findByTestId("recipe-composition-FATTENING_50_50");
      const fattening = recipeCard("FATTENING_50_50");
      const nh4cl = within(fattening).getByText(NH4CL).closest("tr") as HTMLElement;
      expect(within(nh4cl).getByText("0.5")).toBeInTheDocument();
      const limestone = within(fattening).getByText(LIMESTONE).closest("tr") as HTMLElement;
      expect(within(limestone).getByText("1.5")).toBeInTheDocument();
      expect(within(fattening).queryByText("DORB")).not.toBeInTheDocument();

      expect(screen.getAllByText(NH4CL)).toHaveLength(1);
      for (const code of ["LACTATING_60_40", "FLUSH_70_30", "CREEP"]) {
        const card = recipeCard(code);
        expect(within(card).getByText(LIMESTONE)).toBeInTheDocument();
        expect(within(card).getByText("Salt")).toBeInTheDocument();
        expect(within(card).queryByText(NH4CL)).not.toBeInTheDocument();
      }
      expect(within(recipeCard("MAINTENANCE_75_25")).queryByText(LIMESTONE)).not.toBeInTheDocument();
    });

    it("renders every composition line and the note in Telugu, with no English left", async () => {
      localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      renderPage();
      await screen.findByTestId("recipe-composition-FATTENING_50_50");
      expect(document.documentElement.lang).toBe("te");
      for (const [code, text] of Object.entries(TE_LINES)) {
        const block = screen.getByTestId(`recipe-composition-${code}`);
        expect(within(block).getByText(text)).toBeInTheDocument();
        expect(within(block).getByText(TE_NOTE)).toBeInTheDocument();
        expect(within(block).queryByText(/Dry matter|Book values|Salt|Ca:P/)).not.toBeInTheDocument();
      }
    });
  });

  describe("with partial or older composition data", () => {
    it("states a missing salt as 0 kg and keeps an unknown Ca:P visible", async () => {
      server.use(
        http.get("/api/feeding/recipes", () =>
          HttpResponse.json({
            recipes: [
              {
                // The pre-feeding-03 finisher (e.g. after a downgrade).
                id: 1,
                code: "FATTENING_50_50",
                name: "Fattening 50:50",
                description: null,
                lines: [line("DORB", 6)],
                dm_pct: 70.1,
                ca_p_ratio: 0.86,
                salt_pct: 0,
              },
              {
                id: 2,
                code: "LOCAL_MIX",
                name: "Local mix",
                description: null,
                lines: [line("Cotton seed cake", 100)],
                dm_pct: 90,
                ca_p_ratio: null,
                salt_pct: null,
              },
              {
                id: 3,
                code: "OLD_SERVER",
                name: "Old server recipe",
                description: null,
                lines: [line("Crushed maize", 100)],
                dm_pct: null,
                ca_p_ratio: null,
                salt_pct: null,
              },
            ],
            allocation: [],
          }),
        ),
      );
      renderPage();
      const old = await screen.findByTestId("recipe-composition-FATTENING_50_50");
      expect(
        within(old).getByText("Dry matter 70.1% · Ca:P 0.86:1 · Salt 0 kg per 100 kg"),
      ).toBeInTheDocument();
      const local = screen.getByTestId("recipe-composition-LOCAL_MIX");
      expect(within(local).getByText("Dry matter 90% · Ca:P not known")).toBeInTheDocument();
      expect(within(local).getByText(EN_NOTE)).toBeInTheDocument();
      expect(screen.getByText("Old server recipe")).toBeInTheDocument();
      expect(screen.queryByTestId("recipe-composition-OLD_SERVER")).not.toBeInTheDocument();
    });

    it("never fetches or shows a composition without feeding.view", async () => {
      let calls = 0;
      server.use(
        permissionsHandler(["dashboard.view", "tasks.view"]),
        http.get("/api/feeding/recipes", () => {
          calls += 1;
          return HttpResponse.json(SEEDED_PAYLOAD);
        }),
      );
      const { waitForAuthIdle } = renderPage();
      await waitForAuthIdle();
      expect(await screen.findByText("You don't have access to this page.")).toBeInTheDocument();
      expect(screen.queryByTestId("recipe-composition-FATTENING_50_50")).not.toBeInTheDocument();
      expect(calls).toBe(0);
    });
  });
});
