/**
 * te-fu-03: the Telugu range line puts the list's noun first, with a colon,
 * so no case ending is fused onto it. It read "120 నమోదులులో 51–100
 * చూపుతున్నాం": the locative లో glued onto a plural noun (నమోదులు + లో) is not
 * Telugu, and every caller's noun is a plural (మేకలు, ప్రసవ నమోదులు …).
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";

import { PaginationControls } from "./pagination-controls";

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function teluguRangeLine(label?: string): Promise<string> {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  render(
    <LanguageProvider>
      <PaginationControls total={120} limit={50} offset={50} label={label} onOffsetChange={vi.fn()} />
    </LanguageProvider>,
  );
  const nav = await screen.findByRole("navigation");
  return nav.querySelector("p")?.textContent ?? "";
}

describe("PaginationControls range line in Telugu (te-fu-03)", () => {
  it("fuses no case ending onto the generic noun", async () => {
    const line = await teluguRangeLine();
    expect(line).not.toContain("లులో");
    expect(line).toBe("నమోదులు: మొత్తం 120, 51–100 చూపుతున్నాం");
  });

  it("keeps a caller's plural noun whole", async () => {
    const line = await teluguRangeLine("ప్రసవ నమోదులు");
    expect(line).not.toContain("లులో");
    expect(line).toBe("ప్రసవ నమోదులు: మొత్తం 120, 51–100 చూపుతున్నాం");
  });

  it("leaves the English line as it was", async () => {
    render(
      <LanguageProvider>
        <PaginationControls total={120} limit={50} offset={50} onOffsetChange={vi.fn()} />
      </LanguageProvider>,
    );
    expect(await screen.findByText("Showing 51–100 of 120 records")).toBeInTheDocument();
  });
});
