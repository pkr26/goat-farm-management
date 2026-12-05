/**
 * animals-01 / animals-01-fu independent verification (round 1): the
 * empty-farm welcome card's first two steps, by who is looking.
 *
 * Step 2 ("Record a purchase batch") follows purchases.manage, the right the
 * Purchases page's create button needs; step 1 sends the owner to the goats
 * already on the farm (no quarantine) and anyone else to a new purchase.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { ALL_PERMISSIONS, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// The Farm Manager preset (backend/app/permissions.py ROLE_PRESETS, MANAGER),
// trimmed to what the welcome card reads.
const MANAGER = [
  "animals.create",
  "animals.view",
  "dashboard.view",
  "purchases.manage",
  "purchases.view",
  "tasks.view",
];

const EMPTY_FARM = {
  buckets: [],
  total_active: 0,
  sex_counts: {},
  status_totals: {},
  todays_tasks: [],
  overdue_tasks: [],
  ultrasounds_due: [],
  kiddings_due: [],
  cull_candidates: [],
  suggestions: [],
  recent_weights: [],
  todays_tasks_total: 0,
  overdue_tasks_total: 0,
  ultrasounds_due_total: 0,
  kiddings_due_total: 0,
  cull_candidates_total: 0,
  suggestions_total: 0,
  recent_weights_total: 0,
  preview_limit: 20,
  recent_weights_limit: 10,
};

async function renderAs(isOwner: boolean, permissions: readonly string[], language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  server.use(
    http.get("/api/auth/permissions", () =>
      HttpResponse.json({ is_owner: isOwner, permissions }),
    ),
    http.get("/api/dashboard", () => HttpResponse.json(EMPTY_FARM)),
  );
  renderWithProviders(
    <LanguageProvider>
      <DashboardPage />
    </LanguageProvider>,
  );
  await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument());
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("welcome steps 1 and 2 (animals-01 independent)", () => {
  it("shows the Farm Manager both a new-purchase step 1 and step 2", async () => {
    await renderAs(false, MANAGER, "en");
    await screen.findByText("Welcome to your new farm");
    expect(screen.getByRole("link", { name: "Add animal" })).toHaveAttribute(
      "href",
      "/animals/new",
    );
    expect(screen.queryByText(/no quarantine/)).not.toBeInTheDocument();
    expect(screen.getByText("Record a purchase batch")).toBeInTheDocument();
  });

  it("hides step 2 from a custom role that can add animals but only view purchases", async () => {
    await renderAs(false, ["animals.create", "animals.view", "dashboard.view", "purchases.view"], "en");
    await screen.findByText("Welcome to your new farm");
    expect(screen.queryByText("Record a purchase batch")).not.toBeInTheDocument();
  });

  it("sends the Telugu-speaking owner to the goats already on the farm", async () => {
    await renderAs(true, ALL_PERMISSIONS, "te");
    const cta = await screen.findByRole("link", { name: "ఉన్న మేకలను చేర్చండి" });
    expect(cta).toHaveAttribute("href", "/animals/new?mode=existing");
    expect(
      screen.getByText(
        "మీ దగ్గర ఇప్పటికే ఉన్న మేకలను చేర్చండి (క్వారంటైన్ లేదు) — ట్యాగ్‌లే మొత్తం ఫారాన్ని కలుపుతాయి.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("కొనుగోలు బ్యాచ్ నమోదు చేయండి")).toBeInTheDocument();
  });
});
