/**
 * te-fu-01 independent verification (round 1): the new-batch dialog lists
 * the quarantine protocol the batch will get, and its Goat Pox step uses the
 * duty titles' word మేకల మశూచి, not మేక మచ్చలు ('goat spots').
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

beforeEach(() => {
  server.use(
    http.get("/api/purchases", () => HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 })),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("new purchase batch dialog, Goat Pox step (te-fu-01)", () => {
  it("names the Goat Pox dose మేకల మశూచి between ET+TT and FMD in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByRole("button", { name: "కొత్త బ్యాచ్" }));
    const dialog = await screen.findByRole("dialog", { name: "కొత్త కొనుగోలు బ్యాచ్" });
    const hint = within(dialog).getByText((_content, element) =>
      element?.tagName === "P" && (element.textContent ?? "").includes("క్వారంటైన్ ప్రోటోకాల్"),
    );
    const text = hint.textContent ?? "";
    // quarantine-v2 re-baseline: goat pox with PPR and FMD on day 11.
    expect(text).toContain("11వ రోజు PPR, మేకల మశూచి");
    expect(text).not.toContain("మచ్చలు");
    expect(text).not.toContain("Goat Pox");
    // The Goat Pox step is the duty board's own word for the same dose.
    expect(translate("te", "taskGen.quarantine_goat_pox_vaccine")).toContain("మేకల మశూచి");
  });

  it("keeps the English protocol list unchanged", async () => {
    const user = userEvent.setup();
    renderWithProviders(<PurchasesPage />);
    await user.click(await screen.findByRole("button", { name: "New batch" }));
    const dialog = await screen.findByRole("dialog");
    // quarantine-v2 re-baseline: the protocol v2's day-11 line.
    expect(dialog.textContent).toContain("day 11 PPR, goat pox (males and young females) and FMD");
  });
});
