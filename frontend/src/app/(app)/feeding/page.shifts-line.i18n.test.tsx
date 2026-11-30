/**
 * The feeding page's shift line (frontend-01, UI-027): each period word comes
 * from the shift enum label, so the Telugu template must not repeat it
 * ("ఉదయం ఉదయం 6:30"), and the morning chore names the feed bunks.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

async function shiftLineText(): Promise<string> {
  const node = await screen.findByText((_, element) =>
    element?.tagName === "P" && /^(Shifts:|షిఫ్టులు:)/.test(element.textContent ?? ""),
  );
  return node.textContent ?? "";
}

describe("FeedingPage shift line", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/plan", () =>
        HttpResponse.json({
          lines: [],
          records: [],
          records_total: 0,
          records_limit: 200,
          dispensed_totals: [],
        }),
      ),
      http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("renders each Telugu period word once, before its time", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const line = await shiftLineText();
    expect(line).toContain("షిఫ్టులు:");
    for (const doubled of ["ఉదయం ఉదయం", "మధ్యాహ్నం మధ్యాహ్నం", "రాత్రి రాత్రి"]) {
      expect(line).not.toContain(doubled);
    }
    expect(line).toContain("ఉదయం 6:30 (ముందు దాణా తొట్లు ఊడ్చండి)");
    expect(line).toContain("మధ్యాహ్నం 1:30");
    expect(line).toContain("రాత్రి 7:30");
    expect(line).not.toContain("దుబ్బులు");
  });

  it("keeps the English line unchanged", async () => {
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect(await shiftLineText()).toContain(
      "Shifts: Morning 6:30 AM (sweep bunks first) · Afternoon 1:30 PM · Night 7:30 PM.",
    );
  });
});
