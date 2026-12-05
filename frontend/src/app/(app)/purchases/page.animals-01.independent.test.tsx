/**
 * animals-01 / UI-057 independent verification (round 1): where the purchase
 * review and the batch detail say the batch goes after quarantine.
 *
 * - A finished release keeps the pens it used (frozen on the duty's args by
 *   the server), so the detail of a released male batch still says Male
 *   kids, not the key's default.
 * - The review names the pen for the batch's sex in Telugu too, and says
 *   nothing about a release when no animal stubs (so no release duty) will
 *   be created.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

const BATCH_ID = 44;
const BATCH = {
  id: BATCH_ID,
  date: "2026-09-01",
  supplier: "Armoor shandy",
  count: 5,
  sex: "F",
  avg_age_months: 9,
  avg_weight_kg: 21,
  total_price: 50000,
  notes: null,
  animals_created: 5,
  open_tasks: 0,
};

/** A DONE release as the server keeps it: the pens its release used. */
const DONE_RELEASE = {
  id: 700,
  title: `[Batch #${BATCH_ID}] Day 45: 10% zinc sulfate footbath → release to MALE_KIDS`,
  title_key: "quarantine_release",
  title_args: { batch_id: BATCH_ID, day: 45, due_date: "2026-10-15", destinations: ["MALE_KIDS"] },
  due_date: "2026-10-15",
  status: "DONE",
  category: "BUCKET_MOVE",
};

function serveBatch(tasks: unknown[]) {
  server.use(
    http.get("/api/purchases", () =>
      HttpResponse.json({ batches: [BATCH], total: 1, limit: 50, offset: 0 }),
    ),
    http.get(`/api/purchases/${BATCH_ID}`, () =>
      HttpResponse.json({
        batch: BATCH,
        animals: [],
        tasks,
        animals_total: 0,
        animals_limit: 100,
        animals_offset: 0,
      }),
    ),
  );
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the batch detail after the release ran", () => {
  it("names the pen the finished release used, not the key's default", async () => {
    serveBatch([DONE_RELEASE]);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    const row = (await screen.findByText(`#${BATCH_ID}`)).closest("tr") as HTMLElement;
    await user.click(within(row).getAllByRole("button")[0]);
    const dialog = await screen.findByRole("dialog");
    const pen = await within(dialog).findByTestId("batch-release-pen");
    expect(pen).toHaveTextContent("After quarantine: Male kids");
    expect(pen).not.toHaveTextContent("Foundation");
    expect(pen.textContent ?? "").not.toMatch(/MALE_KIDS|FOUNDATION/);
  });
});

describe("the purchase review", () => {
  async function openReview(options: { sex: "M" | "F"; stubs: boolean; language: "en" | "te" }) {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, options.language);
    server.use(
      http.get("/api/purchases", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    const te = options.language === "te";
    await user.click(
      await screen.findByRole("button", { name: te ? "కొత్త బ్యాచ్" : "New batch" }),
    );
    const dialog = await screen.findByRole("dialog");
    if (options.sex === "M") {
      await user.click(within(dialog).getByRole("combobox"));
      await user.click(await screen.findByRole("option", { name: te ? "మగ" : "Male" }));
    }
    if (!options.stubs) {
      await user.click(within(dialog).getByRole("checkbox"));
    }
    await user.click(
      within(dialog).getByRole("button", { name: te ? "బ్యాచ్ సమీక్షించండి" : "Review batch" }),
    );
    await within(dialog).findByText(
      te ? "కొనుగోలు పరిణామాలను సమీక్షించండి" : "Review purchase consequences",
    );
    return dialog;
  }

  it("names Male kids in Telugu for a batch of males", async () => {
    const dialog = await openReview({ sex: "M", stubs: true, language: "te" });
    expect(within(dialog).getByTestId("purchase-review-release-pen")).toHaveTextContent(
      "క్వారంటైన్ తర్వాత: మగ పిల్లలు",
    );
  });

  it("says nothing about a release when no animal stubs will be created", async () => {
    const dialog = await openReview({ sex: "M", stubs: false, language: "en" });
    expect(within(dialog).queryByTestId("purchase-review-release-pen")).not.toBeInTheDocument();
  });
});
