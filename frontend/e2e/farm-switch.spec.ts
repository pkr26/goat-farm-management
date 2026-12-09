import { expect, test } from "@playwright/test";

import { createAnimal, e2eCredentials, signIn, uniqueTag } from "./helpers";

/** Owner nav, mirrored from auth.spec — the e2e user owns both farms. */
const OWNER_NAV = [
  "Dashboard",
  "Animals",
  "Buckets",
  "Breeding",
  "Kidding",
  "Health",
  "Feeding",
  "Purchases",
  "Tasks",
  "Finance",
  "Reports",
  "Team",
];

test.describe("farm switching", () => {
  test("switching farms renders none of the previous farm's cached data", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const { farmName } = e2eCredentials();

    // Farm A: the farm provisioned by globalSetup, plus one uniquely tagged animal.
    await signIn(page);
    await expect(page.getByText(farmName, { exact: true })).toBeVisible({
      timeout: 20_000,
    });
    const tagA = uniqueTag("E2E-A");
    await createAnimal(page, {
      tag: tagA,
      historicalImportReason: "E2E farm-isolation fixture",
    });
    // Sonner pauses its dismissal timer while the pointer is over a toast.
    // Wait for the success acknowledgement to leave before clicking the
    // header link it can temporarily cover in WebKit.
    await expect(page.getByText("Animal added.", { exact: true })).toBeHidden({
      timeout: 15_000,
    });

    // Create farm B through the picker; creating selects it immediately.
    const farmB = uniqueTag("E2E Farm B");
    await page.getByRole("link", { name: "switch farm" }).click();
    await expect(page).toHaveURL(/\/farm-select\?returnTo=%2Fanimals$/, {
      timeout: 15_000,
    });
    await page.getByLabel("Farm name").fill(farmB);
    await page.getByRole("button", { name: "Create farm" }).click();

    // Farm creation honors the safe return target captured by the picker.
    await expect(page).toHaveURL(/\/animals$/, { timeout: 20_000 });
    await expect(page.getByText(farmB, { exact: true })).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.getByText(farmName, { exact: true })).toHaveCount(0);

    // Nav reflects farm B's freshly loaded permissions (owner → full nav).
    const nav = page.locator("nav");
    for (const label of OWNER_NAV) {
      await expect(nav.getByRole("link", { name: label, exact: true })).toBeVisible();
    }

    // Farm B's herd is empty; farm A's animal must not leak from the cache.
    await expect(page.getByText("No goats on the farm now")).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByRole("link", { name: tagA, exact: true })).toHaveCount(0);

    // Switching back refetches farm A's data — the animal is still there.
    await page.getByRole("link", { name: "switch farm" }).click();
    await expect(page).toHaveURL(/\/farm-select\?returnTo=%2Fanimals$/, {
      timeout: 15_000,
    });
    await page.getByRole("button", { name: farmName }).click();
    await expect(page).toHaveURL(/\/animals$/, { timeout: 20_000 });
    await expect(page.getByText(farmName, { exact: true })).toBeVisible({
      timeout: 20_000,
    });
    await page.getByPlaceholder("Search tag or name…").fill(tagA);
    await expect(page.getByRole("link", { name: tagA, exact: true })).toBeVisible({
      timeout: 15_000,
    });
  });
});
