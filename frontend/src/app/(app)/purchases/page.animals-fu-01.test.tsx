/**
 * animals-fu-01: the batch detail says where each goat goes after
 * quarantine.
 *
 * - A doe bought in kid, or a dam that kidded in quarantine, is listed
 *   under the pen line by ear tag and pen (`title_args.exceptions`).
 * - A batch with both sexes (a legacy batch with no sex) says which sex
 *   goes where: "After quarantine: females Foundation, males Male kids".
 * - A release duty from before title keys (no key, a generated batch
 *   BUCKET_MOVE) gets the pen line too.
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

const BATCH_ID = 32;
const BATCH = {
  id: BATCH_ID,
  date: "2026-11-01",
  supplier: "Armoor weekly shandy",
  count: 4,
  sex: "F",
  avg_age_months: 24,
  avg_weight_kg: 28,
  total_price: 48000,
  notes: null,
  animals_created: 4,
  open_tasks: 1,
};

function release(titleArgs: Record<string, unknown>, titleKey: string | null = "quarantine_release") {
  return {
    id: 600,
    title: `[Batch #${BATCH_ID}] Day 45: 10% zinc sulfate footbath → release to FOUNDATION`,
    title_key: titleKey,
    title_args: titleArgs,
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

describe("the batch detail lists the goats the release places elsewhere", () => {
  it("names the doe due to kid and the dam with her kids, by tag and pen", async () => {
    serveBatch([
      release({
        batch_id: BATCH_ID,
        destinations: ["FOUNDATION"],
        exceptions: [
          { tag: "B32-02", bucket: "DELIVERY" },
          { tag: "B32-03", bucket: "RECOVERY" },
          { tag: "K-7", bucket: "RECOVERY" },
        ],
      }),
    ]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Foundation",
    );
    const lines = within(dialog).getAllByTestId("batch-release-exception");
    expect(lines.map((line) => line.textContent)).toEqual([
      "B32-02: Delivery",
      "B32-03: Recovery",
      "K-7: Recovery",
    ]);
  });

  it("says it in Telugu", async () => {
    serveBatch([
      release({
        batch_id: BATCH_ID,
        destinations: ["FOUNDATION"],
        exceptions: [{ tag: "B32-02", bucket: "DELIVERY" }],
      }),
    ]);
    const dialog = await openDetail("te");
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "క్వారంటైన్ తర్వాత: ఫౌండేషన్",
    );
    expect(within(dialog).getByTestId("batch-release-exception")).toHaveTextContent(
      "B32-02: ప్రసూతి",
    );
  });

  it("lists nothing more for a batch that leaves by sex alone", async () => {
    serveBatch([release({ batch_id: BATCH_ID, destinations: ["FOUNDATION"] })]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Foundation",
    );
    expect(within(dialog).queryByTestId("batch-release-exception")).not.toBeInTheDocument();
  });

  it("names the one pen a batch of a single doe in kid goes to", async () => {
    serveBatch([release({ batch_id: BATCH_ID, destinations: ["PREGNANCY_LATE"] })]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Pregnancy B",
    );
  });
});

describe("legacy batches", () => {
  it("says which sex goes where for a batch with both", async () => {
    serveBatch([release({ batch_id: BATCH_ID, destinations: ["FOUNDATION", "MALE_KIDS"] })]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: females Foundation, males Male kids",
    );
  });

  it("says which sex goes where in Telugu", async () => {
    serveBatch([release({ batch_id: BATCH_ID, destinations: ["FOUNDATION", "MALE_KIDS"] })]);
    const dialog = await openDetail("te");
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "క్వారంటైన్ తర్వాత: ఆడవి ఫౌండేషన్, మగవి మగ పిల్లలు",
    );
  });

  it("gives a keyless release duty from before title keys its pen line", async () => {
    serveBatch([release({ destinations: ["MALE_KIDS"] }, null)]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Male kids",
    );
  });

  it("gives no pen line to a manual duty that is not the release", async () => {
    serveBatch([
      { ...release({ destinations: ["MALE_KIDS"] }, null), category: "OTHER" },
    ]);
    const dialog = await openDetail();
    await within(dialog).findAllByText(/zinc sulfate/);
    expect(within(dialog).queryByTestId("batch-release-pen")).not.toBeInTheDocument();
  });
});
