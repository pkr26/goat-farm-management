/**
 * frontend-03 independent verification (round 1): one name per page, as the
 * rendered app shell shows it.
 *
 * The cluster's parity test compares catalog keys. This one renders the real
 * sidebar for an owner who can see every page, reads each link's visible text
 * and href, then navigates the shell to that href and reads the browser-tab
 * title the shell sets. A Telugu owner who taps 'దొడ్లు' must get a tab named
 * 'దొడ్లు', not 'బకెట్‌లు' or 'పెంటలు'; the same holds in English.
 */

import { screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { APP_NAME } from "@/lib/brand";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, type Language } from "@/lib/i18n";
import { TE_CORE_TERMS, TE_PEN } from "@/lib/i18n/te-glossary";
import { renderWithProviders } from "@/test/render";

import { AppLayoutClient as AppLayout } from "./app-layout-client";

const { navState } = vi.hoisted(() => ({ navState: { pathname: "/dashboard" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});

beforeEach(() => {
  navState.pathname = "/dashboard";
  document.title = "";
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function sidebarLinks(): { href: string; label: string }[] {
  return screen
    .queryAllByRole("link")
    .filter((link) => link.closest('[data-slot="sidebar-content"]'))
    .map((link) => ({ href: link.getAttribute("href") ?? "", label: (link.textContent ?? "").trim() }));
}

function groupItems(label: string): string[] {
  const group = screen.getByText(label).closest('[data-slot="sidebar-group"]');
  if (!group) throw new Error(`no sidebar group titled "${label}"`);
  return Array.from(group.querySelectorAll("a")).map((link) => (link.textContent ?? "").trim());
}

function shell() {
  return (
    <LanguageProvider>
      <AppLayout defaultOpen={true}>{null}</AppLayout>
    </LanguageProvider>
  );
}

async function renderShellIn(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const rendered = renderWithProviders(shell());
  // 16 links plus the owners-only "All farms" console (the test identity owns the farm).
  await waitFor(() => expect(sidebarLinks()).toHaveLength(17));
  return rendered;
}

async function expectEachTabTitleMatchesItsLink(language: Language) {
  const rendered = await renderShellIn(language);
  const links = sidebarLinks();
  const problems: string[] = [];
  for (const { href, label } of links) {
    navState.pathname = href;
    rendered.rerender(shell());
    const expected = `${label} · ${APP_NAME}`;
    try {
      await waitFor(() => expect(document.title).toBe(expected));
    } catch {
      problems.push(`${href}: link '${label}' opens a tab titled '${document.title}'`);
    }
  }
  expect(problems).toEqual([]);
  return links;
}

describe("sidebar links and browser-tab titles (frontend-03, independent round 1)", () => {
  it("names every page the same in the Telugu sidebar and its tab title", async () => {
    const links = await expectEachTabTitleMatchesItsLink("te");
    const byHref = new Map(links.map(({ href, label }) => [href, label]));
    expect(byHref.get("/buckets")).toBe(TE_PEN.many);
    expect(byHref.get("/tasks")).toBe(TE_CORE_TERMS.duty.many);
    // Nothing in the sidebar is a dung heap, a pail, a pen for writing, or 'thickness'.
    for (const { label } of links) expect(label).not.toMatch(/పెంట|బకెట్|పెన్|మందం|విధు/u);
  });

  it("names every page the same in the English sidebar and its tab title", async () => {
    const links = await expectEachTabTitleMatchesItsLink("en");
    const byHref = new Map(links.map(({ href, label }) => [href, label]));
    // The English rename to Pens and Duties is out of scope (redesign step 6).
    expect(byHref.get("/buckets")).toBe("Buckets");
    expect(byHref.get("/tasks")).toBe("Tasks");
    expect(byHref.get("/kidding")).toBe("Kidding");
    expect(byHref.get("/purchases")).toBe("Purchases");
  });

  it("groups the herd pages under మంద, with the pen page as దొడ్లు", async () => {
    await renderShellIn("te");
    expect(groupItems(TE_CORE_TERMS.herd.word)).toEqual([
      "మేకలు",
      TE_PEN.many,
      "సంతానోత్పత్తి",
      "ప్రసవం",
    ]);
    expect(screen.queryByText("మందం")).not.toBeInTheDocument();
  });
});
