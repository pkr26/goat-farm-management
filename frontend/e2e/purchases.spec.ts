import { expect, test } from "@playwright/test";

import { signIn, uniqueTag } from "./helpers";

test.describe("purchases", () => {
  test("a new batch stubs animals into QUARANTINE with the 45-day task schedule", async ({
    page,
  }) => {
    test.setTimeout(90_000);
    const supplier = uniqueTag("E2E-Supplier");
    await signIn(page);
    await page.goto("/purchases");

    // Record a batch of 3 animals; "Create animal stubs in QUARANTINE" stays
    // checked (the default) and the ear-tags box stays blank, so the batch
    // numbers its goats B<batch>-01 … B<batch>-03.
    await page.getByRole("button", { name: "New batch" }).click();
    const dialog = page.getByRole("dialog", { name: "New purchase batch" });
    await expect(dialog).toBeVisible();
    await dialog.getByLabel("Supplier").fill(supplier);
    await dialog.getByLabel("Count *").fill("3");
    await dialog.getByLabel("Avg age (months)").fill("12");
    await dialog.getByLabel("Avg weight (kg)").fill("24");
    await dialog.getByLabel("Total price (₹)").fill("24000");
    await dialog.getByRole("button", { name: "Review batch" }).click();
    const review = page.getByRole("dialog", { name: "Review purchase consequences" });
    await expect(review).toBeVisible();
    await expect(review).toContainText("3 female goats");
    await expect(review).toContainText("3 in QUARANTINE");
    await expect(review).toContainText("45-day quarantine schedule");
    await review.getByRole("button", { name: "Confirm and create" }).click();
    await expect(page.getByText("Purchase batch created.")).toBeVisible();
    await expect(review).toBeHidden();

    // The new batch is listed: count 3, 3 animals stubbed, 11 open quarantine
    // protocol tasks (the 45-day protocol: days 1, 1, 4, 5, 10, 13, 20, 30,
    // 30, 40 and 45).
    const row = page.getByRole("row", { name: new RegExp(supplier) });
    await expect(row).toBeVisible({ timeout: 15_000 });
    await expect(row.getByRole("cell", { name: "3", exact: true })).toHaveCount(2);
    await expect(row.getByRole("cell", { name: "11", exact: true })).toBeVisible();
    const batchId = (
      await row.getByRole("cell", { name: /^#\d+$/ }).textContent()
    )?.slice(1);
    expect(batchId).toBeTruthy();

    // Batch detail: the stubbed animals sit in QUARANTINE and the protocol
    // schedule is listed, ending with the day-45 release to Foundation (the
    // pen's label: duty titles never show a raw pen code).
    await row.getByRole("button", { name: "View" }).click();
    const detail = page.getByRole("dialog", { name: `Batch #${batchId}` });
    await expect(detail).toBeVisible();
    await expect(
      detail.getByRole("heading", { name: "Animals created (3)" }),
    ).toBeVisible({ timeout: 15_000 });
    // ui-bug-05: a batch with no ear tags numbers its goats B{id}-01,
    // B{id}-02 … (short enough to match to a goat in the shed); the old
    // B{id}-{12 hex}-0001 nonce is gone, because the B<n>-<n> shape is now
    // reserved for batches and refused on manual entry instead.
    const firstTagPattern = new RegExp(`\\bB${batchId}-01\\b`);
    const animalRow = detail.getByRole("row", { name: firstTagPattern });
    await expect(animalRow).toBeVisible();
    const firstTag = (await animalRow.getByRole("cell").first().innerText()).trim();
    expect(firstTag).toBe(`B${batchId}-01`);
    await expect(animalRow.getByRole("cell", { name: "QUARANTINE" })).toBeVisible();
    await expect(animalRow.getByRole("cell", { name: "ACTIVE" })).toBeVisible();
    await expect(
      detail.getByRole("heading", { name: "Open quarantine tasks (11)" }),
    ).toBeVisible();
    await expect(
      detail.getByText(/Day 45: 10% zinc sulfate footbath → release to Foundation/),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(detail).toBeHidden();
    // The dialog closes optimistically; its URL replacement must also commit
    // before a hard navigation can interrupt the pending App Router request.
    await expect(page).toHaveURL(
      (url) => url.pathname === "/purchases" && !url.searchParams.has("batch"),
    );

    // The herd list's quarantine bucket shows the stubbed animal. (The day-45
    // release is due 44 days out — not automatable without date travel.)
    await page.goto("/animals?bucket=QUARANTINE");
    await page.getByPlaceholder("Search tag or name…").fill(firstTag);
    const herdRow = page.getByRole("row", { name: new RegExp(`\\b${firstTag}\\b`) });
    await expect(herdRow).toBeVisible({ timeout: 15_000 });
    await expect(herdRow.getByRole("cell", { name: "QUARANTINE" })).toBeVisible();
    await expect(herdRow.getByRole("cell", { name: "ACTIVE" })).toBeVisible();
  });
});
