/**
 * animals-01 / UI-057 (UI decision 7): the purchase review and the batch
 * detail say where the batch goes after quarantine.
 *
 * The day-45 release moves a bought male to Male kids and a bought female to
 * Foundation. The review names the pen for the batch's sex before it is
 * created; the batch detail names the pens its release duty names (read by
 * the server from the goats still in quarantine), so a batch with both sexes
 * names both.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

const BATCH_ID = 31;
const BATCH = {
  id: BATCH_ID,
  date: "2026-11-01",
  supplier: "Nizamabad Bakrid market",
  count: 6,
  sex: "M",
  avg_age_months: 8,
  avg_weight_kg: 20,
  total_price: 60000,
  notes: null,
  animals_created: 6,
  open_tasks: 1,
};

function release(destinations: string[] | undefined, titleKey = "quarantine_release_males") {
  return {
    id: 500,
    title: `[Batch #${BATCH_ID}] Day 45: 10% zinc sulfate footbath → release to MALE_KIDS`,
    title_key: titleKey,
    title_args: {
      batch_id: BATCH_ID,
      day: 45,
      due_date: "2026-12-15",
      ...(destinations ? { destinations } : {}),
    },
    due_date: "2026-12-15",
    status: "PENDING",
    category: "BUCKET_MOVE",
  };
}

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

async function openDetail(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <PurchasesPage />
    </LanguageProvider>,
  );
  const row = (await screen.findByText(`#${BATCH_ID}`)).closest("tr") as HTMLElement;
  await user.click(within(row).getAllByRole("button")[0]);
  return await screen.findByRole("dialog");
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the batch detail names the pen(s) the release sends the batch to", () => {
  it("names Male kids for a batch of males", async () => {
    serveBatch([release(["MALE_KIDS"])]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Male kids",
    );
  });

  it("names both pens when the batch has both sexes in quarantine", async () => {
    serveBatch([release(["FOUNDATION", "MALE_KIDS"])]);
    const dialog = await openDetail();
    // animals-fu-01 (rider 6): and says which sex goes where.
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: females Foundation, males Male kids",
    );
  });

  it("falls back to the duty's own pen, and says it in Telugu", async () => {
    serveBatch([release(undefined, "quarantine_release")]);
    const dialog = await openDetail("te");
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "క్వారంటైన్ తర్వాత: ఫౌండేషన్",
    );
  });

  it("says nothing for a batch with no release duty (no animal stubs)", async () => {
    serveBatch([]);
    const dialog = await openDetail();
    await within(dialog).findByText("No open quarantine tasks.");
    expect(within(dialog).queryByTestId("batch-release-pen")).not.toBeInTheDocument();
  });
});

describe("the purchase review names the pen for the batch's sex", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/purchases", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
    );
  });

  async function review(sex: "Male" | "Female") {
    const user = userEvent.setup();
    renderWithProviders(<PurchasesPage />);
    await user.click(await screen.findByRole("button", { name: "New batch" }));
    const dialog = await screen.findByRole("dialog");
    if (sex === "Male") {
      await user.click(within(dialog).getByRole("combobox"));
      await user.click(await screen.findByRole("option", { name: "Male" }));
    }
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    await within(dialog).findByText("Review purchase consequences");
    return dialog;
  }

  it("sends a batch of males to Male kids", async () => {
    const dialog = await review("Male");
    expect(within(dialog).getByTestId("purchase-review-release-pen")).toHaveTextContent(
      "After quarantine: Male kids",
    );
  });

  it("sends a batch of females to Foundation", async () => {
    const dialog = await review("Female");
    expect(within(dialog).getByTestId("purchase-review-release-pen")).toHaveTextContent(
      "After quarantine: Foundation",
    );
  });
});
