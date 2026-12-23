/**
 * The farm's Medicines page, medicine register round-6 repair: the list
 * (each product's strengths and sale hold) is shown only once it has loaded
 * for the choice on screen. While it loads the page says so, never 'No
 * medicines on the farm's list yet'; a failure reads as a failure with
 * Retry, never as an empty list; showing archived products loads that list
 * afresh.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { MedicineProductOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import MedicinesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/medicines",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

beforeAll(() => {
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

const PANACUR: MedicineProductOut = {
  id: 1,
  name: "Panacur 2.5%",
  kind: "MEDICINE",
  route: "ORAL",
  ingredients: [{ substance: "fenbendazole", mg_per_ml: 25 }],
  programmes: [],
  archived: false,
  substances: ["fenbendazole"],
  classes: ["BENZIMIDAZOLE"],
  hold: { days: 16, rule: "TABLE", source_substance: "fenbendazole" },
  label_longest_exceeds_hold: false,
};
const ARCHIVED: MedicineProductOut = { ...PANACUR, id: 3, name: "Old Panacur", archived: true };

function listOf(products: MedicineProductOut[]) {
  return {
    products,
    substances: [],
    rules: { default_withdrawal_days: 28 },
    pairs: [],
    scours_pair_alternatives: ["levamisole", "ivermectin"],
  };
}

describe("MedicinesPage: the list only once it has loaded (round 6)", () => {
  let gate: Promise<void> | null;
  let release: () => void;
  let respond: (archivedToo: boolean) => Response;
  let asked: number;

  function holdList() {
    gate = new Promise((resolve) => {
      release = () => {
        gate = null;
        resolve();
      };
    });
  }

  beforeEach(() => {
    gate = null;
    release = () => {};
    asked = 0;
    respond = (archivedToo) => HttpResponse.json(listOf(archivedToo ? [PANACUR, ARCHIVED] : [PANACUR]));
    server.use(
      http.get("/api/health/medicines", async ({ request }) => {
        asked += 1;
        if (gate !== null) await gate;
        return respond(new URL(request.url).searchParams.get("include_archived") === "true");
      }),
    );
  });

  afterEach(() => {
    release();
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  });

  it("says it is loading, never that the list is empty, until the list arrives", async () => {
    holdList();
    renderWithProviders(<MedicinesPage />);
    expect(await screen.findByTestId("medicines-loading")).toHaveTextContent(EN("common.loading"));
    await waitFor(() => expect(asked).toBeGreaterThan(0));
    expect(screen.queryByText(EN("medicines.empty"))).not.toBeInTheDocument();
    release();
    expect(await screen.findByTestId("medicine-row-1")).toHaveTextContent("Panacur 2.5%");
    expect(screen.queryByTestId("medicines-loading")).not.toBeInTheDocument();
  });

  it("shows a failed list as a failure with Retry, never as an empty list", async () => {
    respond = () => HttpResponse.error();
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    const failure = await screen.findByRole("alert");
    expect(failure).toHaveTextContent(EN("common.somethingWentWrong"));
    expect(failure).toHaveTextContent(EN("medicines.loadFailed"));
    expect(screen.queryByText(EN("medicines.empty"))).not.toBeInTheDocument();
    respond = (archivedToo) => HttpResponse.json(listOf(archivedToo ? [PANACUR, ARCHIVED] : [PANACUR]));
    await user.click(within(failure).getByRole("button", { name: EN("common.retry") }));
    expect(await screen.findByTestId("medicine-row-1")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says it is loading while the archived list loads, never the earlier list or an empty one", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await screen.findByTestId("medicine-row-1");
    holdList();
    await user.click(screen.getByTestId("medicines-show-archived"));
    expect(await screen.findByTestId("medicines-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-row-1")).not.toBeInTheDocument();
    expect(screen.queryByText(EN("medicines.empty"))).not.toBeInTheDocument();
    release();
    expect(await screen.findByTestId("medicine-row-3")).toHaveTextContent("Old Panacur");
  });

  it("reads the failure in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    respond = () => HttpResponse.error();
    renderWithProviders(
      <LanguageProvider>
        <MedicinesPage />
      </LanguageProvider>,
    );
    const failure = await screen.findByRole("alert");
    expect(failure).toHaveTextContent(TE("medicines.loadFailed"));
    expect(screen.queryByText(TE("medicines.empty"))).not.toBeInTheDocument();
  });
});
