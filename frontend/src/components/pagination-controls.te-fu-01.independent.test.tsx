/**
 * te-fu-01 independent verification (round 1): the generic record noun of
 * the shared pagination says నమోదులు, the catalog's word for records
 * (about 200 values say నమోదు), not the transliteration రికార్డ్‌లు.
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";

import { PaginationControls } from "./pagination-controls";

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function renderTelugu(label?: string) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  render(
    <LanguageProvider>
      <PaginationControls total={120} limit={50} offset={50} label={label} onOffsetChange={vi.fn()} />
    </LanguageProvider>,
  );
}

describe("PaginationControls record noun in Telugu (te-fu-01)", () => {
  it("names unlabelled lists నమోదులు in the landmark and the range line", async () => {
    renderTelugu();
    const nav = await screen.findByRole("navigation", { name: "నమోదులు పుటల మార్పు" });
    expect(nav.textContent).toContain("నమోదులు");
    expect(nav.textContent).toContain("51–100");
    expect(nav.textContent).not.toContain("రికార్డ్");
    expect(nav.textContent).not.toContain("records");
  });

  it("still uses the caller's own noun when one is given", async () => {
    renderTelugu("ప్రసవ నమోదులు");
    expect(
      await screen.findByRole("navigation", { name: "ప్రసవ నమోదులు పుటల మార్పు" }),
    ).toBeInTheDocument();
  });

  it("keeps the English noun unchanged", async () => {
    render(
      <LanguageProvider>
        <PaginationControls total={120} limit={50} offset={0} onOffsetChange={vi.fn()} />
      </LanguageProvider>,
    );
    expect(await screen.findByText("Showing 1–50 of 120 records")).toBeInTheDocument();
  });
});
