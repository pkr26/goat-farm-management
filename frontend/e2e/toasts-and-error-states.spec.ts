import { expect, test, type Locator } from "@playwright/test";

import { pickSelectOption, signIn, uniqueTag } from "./helpers";

/**
 * ui-bug-02 (UI-068): sonner injects an unlayered stylesheet that beat the
 * Tailwind token classes the Toaster used to pass, so success and error toasts
 * looked the same, used 13 px text and errors vanished after 4 s. jsdom cannot
 * evaluate that cascade; a real browser can.
 */

async function px(locator: Locator, property: string): Promise<number> {
  return Number.parseFloat(
    await locator.evaluate((el, prop) => getComputedStyle(el).getPropertyValue(prop), property),
  );
}

async function background(locator: Locator): Promise<string> {
  return locator.evaluate((el) => getComputedStyle(el).backgroundColor);
}

test.describe("toasts", () => {
  test("error toasts look different from success, are legible in both languages and stay until closed", async ({
    page,
  }) => {
    test.setTimeout(90_000);
    await signIn(page);
    await page.goto("/finance");

    // A real save gives the success toast.
    await page.getByRole("button", { name: "New transaction" }).click();
    const dialog = page.getByRole("dialog", { name: "New transaction" });
    await pickSelectOption(dialog, "Category", "Feed");
    await dialog.getByLabel(/Amount/).fill("1");
    await dialog.getByLabel("Notes").fill(uniqueTag("E2E toast"));
    await dialog.getByRole("button", { name: "Add transaction" }).click();
    const success = page.locator('[data-sonner-toast][data-type="success"]').filter({
      hasText: "Transaction saved.",
    });
    await expect(success).toBeVisible();
    // Measured at once: sonner's default lifetime is only 4 s.
    expect(await px(success, "font-size")).toBeGreaterThanOrEqual(14);
    const successBackground = await background(success);

    // The next save is refused, which gives the error toast.
    await page.route("**/api/finance/new", (route) =>
      route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({ detail: "E2E refused this transaction." }),
      }),
    );
    await page.getByRole("button", { name: "New transaction" }).click();
    await pickSelectOption(dialog, "Category", "Feed");
    await dialog.getByLabel(/Amount/).fill("2");
    await dialog.getByRole("button", { name: "Add transaction" }).click();
    const error = page.locator('[data-sonner-toast][data-type="error"]').first();
    await expect(error).toBeVisible();
    await expect(error.locator('[data-tone="error"]')).toHaveCount(1);
    await page.keyboard.press("Escape");

    // At least 14 px in English, and the error fill differs from success.
    expect(await px(error, "font-size")).toBeGreaterThanOrEqual(14);
    expect(await background(error)).not.toBe(successBackground);

    // The close button meets the 24 px target minimum (SC 2.5.8).
    const close = error.getByRole("button", { name: "Close" });
    const box = await close.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThanOrEqual(24);
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(24);

    // Past sonner's 4 s default the success toast is gone; the error is not.
    await expect(success).toBeHidden({ timeout: 10_000 });
    await page.waitForTimeout(6_000);
    await expect(error).toBeVisible();

    // At least 16 px in Telugu (the error is still open across the switch).
    await page
      .getByRole("group", { name: "Language / భాష" })
      .getByRole("button", { name: "తెలుగు" })
      .click();
    await expect(page.locator("html")).toHaveAttribute("lang", "te");
    expect(await px(error, "font-size")).toBeGreaterThanOrEqual(16);

    // Only the close button dismisses it.
    await error.getByRole("button", { name: "మూసివేయి" }).click();
    await expect(error).toBeHidden();
  });
});
