/**
 * feeding-02, independent verification: the buckets board labels a ration the
 * farm FIXED (BucketBoardRow.ration_fixed), in English and Telugu, and never
 * labels a seeded default — including a board payload from a server that does
 * not send the flag yet.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BucketsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/buckets",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function row(bucket: string, name: string, kg: number, extra: Record<string, unknown> = {}) {
  return {
    bucket,
    name,
    who: "Herd",
    exit_rule: "",
    daily_kg_per_head: kg,
    animals_total: 0,
    animals_limit: 100,
    animals_page_path: `/animals?bucket=${bucket}`,
    animals: [],
    ...extra,
  };
}

const BOARD = [
  row("RECOVERY", "Recovery pen", 1.65, { ration_fixed: true }),
  row("BREEDING", "Breeding pen", 1.5, { ration_fixed: false }),
  // An older server: no ration_fixed at all.
  row("RESTING", "Resting pen", 1.5),
];

function cardOf(title: string): HTMLElement {
  return screen.getByText(title).closest('[data-slot="card"]') as HTMLElement;
}

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("buckets board: farm-fixed ration (feeding-02 independent)", () => {
  it("badges only the fixed bucket, next to its fixed amount", async () => {
    server.use(http.get("/api/buckets", () => HttpResponse.json(BOARD)));
    renderWithProviders(<BucketsPage />);
    await screen.findByText("Recovery pen");
    const recovery = cardOf("Recovery pen");
    expect(recovery).toHaveTextContent("1.65 kg/head/day");
    const badge = within(recovery).getByTestId("bucket-ration-fixed");
    expect(badge).toHaveAttribute("data-fixed", "true");
    expect(badge).toHaveTextContent("Fixed by farm");
    expect(screen.getAllByTestId("bucket-ration-fixed")).toHaveLength(1);
    expect(within(cardOf("Breeding pen")).queryByTestId("bucket-ration-fixed")).toBeNull();
    expect(within(cardOf("Resting pen")).queryByTestId("bucket-ration-fixed")).toBeNull();
  });

  it("labels the fixed ration in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/buckets", () => HttpResponse.json(BOARD)));
    renderWithProviders(
      <LanguageProvider>
        <BucketsPage />
      </LanguageProvider>,
    );
    await screen.findByText("Recovery pen");
    const badge = within(cardOf("Recovery pen")).getByTestId("bucket-ration-fixed");
    expect(badge).toHaveTextContent("ఫారం నిర్ణయించిన మేత");
    expect(screen.queryByText("Fixed by farm")).toBeNull();
    expect(screen.getAllByTestId("bucket-ration-fixed")).toHaveLength(1);
  });
});
