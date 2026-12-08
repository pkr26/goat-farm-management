/**
 * animals-fu-01 independent verification (round 1): the batch detail's
 * "After quarantine" line and the release in its schedule name where each
 * goat goes, for every shape of release duty the server can send.
 *
 * - A completed release keeps the pens and the goats it placed elsewhere.
 * - A keyless release (from before title keys) gets the line and its list.
 * - Telugu names each pen by its Telugu label, never a raw code.
 * - A manual BUCKET_MOVE that is not the release gets no line.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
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

const BATCH_ID = 41;
const BATCH = {
  id: BATCH_ID,
  date: "2026-10-20",
  supplier: "Bodhan shandy",
  count: 5,
  sex: "F",
  avg_age_months: 24,
  avg_weight_kg: 27,
  total_price: 60000,
  notes: null,
  animals_created: 5,
  open_tasks: 1,
};
const RAW_PEN_CODE =
  /\b(FOUNDATION|MALE_KIDS|FEMALE_KIDS|RECOVERY|PREGNANCY_EARLY|PREGNANCY_LATE|DELIVERY)\b/;

function releaseRow(
  titleArgs: Record<string, unknown>,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    id: 900,
    title: `[Batch #${BATCH_ID}] Day 45: 10% zinc sulfate footbath → release to FOUNDATION`,
    title_key: "quarantine_release",
    title_args: { batch_id: BATCH_ID, day: 45, ...titleArgs },
    due_date: "2026-12-03",
    status: "PENDING",
    category: "BUCKET_MOVE",
    ...overrides,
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

function exceptionLines(dialog: HTMLElement): string[] {
  return within(dialog)
    .queryAllByTestId("batch-release-exception")
    .map((line) => line.textContent ?? "");
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the batch detail after the release is done", () => {
  it("keeps the pens and the goats it placed elsewhere", async () => {
    serveBatch([
      releaseRow(
        {
          destinations: ["FOUNDATION"],
          exceptions: [
            { tag: "B41-02", bucket: "DELIVERY" },
            { tag: "B41-04", bucket: "PREGNANCY_EARLY" },
          ],
        },
        { status: "DONE" },
      ),
    ]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Foundation",
    );
    expect(exceptionLines(dialog)).toEqual(["B41-02: Delivery", "B41-04: Pregnancy A"]);
  });
});

describe("Telugu", () => {
  it("names every pen of the list in Telugu", async () => {
    // remediation r1: the server names every goat placed elsewhere and
    // sends no count (a goat named nowhere is penned by the main text).
    serveBatch([
      releaseRow({
        destinations: ["FOUNDATION", "MALE_KIDS"],
        exceptions: [
          { tag: "B41-01", bucket: "PREGNANCY_LATE" },
          { tag: "B41-03", bucket: "RECOVERY" },
          { tag: "K-12", bucket: "FEMALE_KIDS" },
        ],
      }),
    ]);
    const dialog = await openDetail("te");
    const pen = await within(dialog).findByTestId("batch-release-pen");
    expect(pen).toHaveTextContent(
      `క్వారంటైన్ తర్వాత: ఆడవి ${enumLabel("bucket", "FOUNDATION", "te")}, మగవి ${enumLabel(
        "bucket",
        "MALE_KIDS",
        "te",
      )}`,
    );
    const lines = exceptionLines(dialog);
    expect(lines).toEqual([
      `B41-01: ${enumLabel("bucket", "PREGNANCY_LATE", "te")}`,
      `B41-03: ${enumLabel("bucket", "RECOVERY", "te")}`,
      `K-12: ${enumLabel("bucket", "FEMALE_KIDS", "te")}`,
    ]);
    for (const line of [pen.textContent ?? "", ...lines]) {
      expect(line).not.toMatch(RAW_PEN_CODE);
      expect(line).not.toMatch(/[{}]/);
    }
  });

  it("shows the release in the schedule with the goats it places elsewhere", async () => {
    serveBatch([
      releaseRow({
        destinations: ["FOUNDATION"],
        exceptions: [{ tag: "B41-02", bucket: "DELIVERY" }],
      }),
    ]);
    const dialog = await openDetail("te");
    expect(
      await within(dialog).findByText(
        `[బ్యాచ్ #${BATCH_ID}] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల; ఇవి తప్ప: B41-02 → ${enumLabel(
          "bucket",
          "DELIVERY",
          "te",
        )}`,
      ),
    ).toBeInTheDocument();
  });
});

describe("release shapes", () => {
  it("a keyless release from before title keys gets the line and its list", async () => {
    serveBatch([
      releaseRow(
        {
          destinations: ["FOUNDATION"],
          exceptions: [{ tag: "B41-05", bucket: "DELIVERY" }],
        },
        {
          title_key: null,
          title: `[Batch #${BATCH_ID}] Day 45: 10% zinc sulfate footbath → release to FOUNDATION; except: B41-05 -> DELIVERY`,
        },
      ),
    ]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Foundation",
    );
    expect(exceptionLines(dialog)).toEqual(["B41-05: Delivery"]);
  });

  it("a batch of a dam that kidded here and her kids names Recovery", async () => {
    serveBatch([releaseRow({ destinations: ["RECOVERY"] })]);
    const dialog = await openDetail();
    expect(await within(dialog).findByTestId("batch-release-pen")).toHaveTextContent(
      "After quarantine: Recovery",
    );
    expect(exceptionLines(dialog)).toEqual([]);
  });

  it("a manual BUCKET_MOVE of the batch that is not the release gets no line", async () => {
    serveBatch([
      releaseRow(
        { destinations: ["MALE_KIDS"] },
        { title_key: null, auto_generated: false, purchase_batch_id: BATCH_ID, title: "Move bucks" },
      ),
    ]);
    const dialog = await openDetail();
    await within(dialog).findByText("Move bucks");
    expect(within(dialog).queryByTestId("batch-release-pen")).not.toBeInTheDocument();
    expect(exceptionLines(dialog)).toEqual([]);
  });
});
