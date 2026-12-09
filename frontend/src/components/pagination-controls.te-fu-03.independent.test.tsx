/**
 * te-fu-03 independent verification (round 1): the Telugu range line under
 * every paged list puts the list's noun first, with a colon, so no case
 * ending is glued onto it ('120 నమోదులులో' was not Telugu). Checked with every
 * noun a caller passes, at the boundaries, after a language switch, and
 * against the unchanged English line and landmark name.
 */

import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, interpolate, useLanguage } from "@/lib/i18n";

import { PaginationControls } from "./pagination-controls";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** Every noun a PaginationControls caller passes (by its catalog key), in Telugu. */
const CALLER_NOUN_KEYS: readonly MessageKey[] = [
  "animals.list.paginationLabel",
  "breeding.list.paginationLabel",
  "feeding.history.paginationLabel",
  "insurance.paginationLabel",
  "finance.paginationLabel",
  "health.pagination.label",
  "kidding.overdue.paginationLabel",
  "kidding.upcoming.paginationLabel",
  "purchases.detail.paginationLabel",
  "purchases.pagination.label",
  "simulation.scenarios.paginationLabel",
  "animalDetail.pagination.restrictionActions",
  "animalDetail.pagination.weightRecords",
  "animalDetail.pagination.bucketMoves",
  "animalDetail.pagination.healthEvents",
  "animalDetail.pagination.offspring",
  "animalDetail.pagination.breedingRecords",
  "health.form.reviewedListLabel",
  "screening.review.history",
  // The duty board's tabs (tasks/page.tsx tabItem.paginationLabel).
  "tasks.pagination.today",
  "tasks.pagination.overdue",
  "tasks.pagination.upcoming",
  "tasks.pagination.awaiting",
  "tasks.pagination.completed",
];

function rangeLine(): string {
  return screen.getByRole("navigation").querySelector("p")?.textContent ?? "";
}

async function renderTelugu(props: { total: number; limit: number; offset: number; label?: string }) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const view = render(
    <LanguageProvider>
      <PaginationControls {...props} onOffsetChange={vi.fn()} />
    </LanguageProvider>,
  );
  if (props.total > 0) await screen.findByRole("navigation");
  return view;
}

describe("the Telugu range line (te-fu-03)", () => {
  it("is the spec's sentence, with the same placeholders as the English", () => {
    expect(TE["pagination.showing"]).toBe("{label}: మొత్తం {total}, {first}–{last} చూపుతున్నాం");
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort();
    expect(placeholders(TE["pagination.showing"]!)).toEqual(placeholders(EN["pagination.showing"]));
    expect(EN["pagination.showing"]).toBe("Showing {first}–{last} of {total} {label}");
  });

  it("leads with every caller's own noun, whole, and glues no case ending onto it", async () => {
    for (const key of CALLER_NOUN_KEYS) {
      const noun = TE[key];
      expect(noun, key).toBeDefined();
      const view = await renderTelugu({ total: 120, limit: 50, offset: 50, label: noun });
      const line = rangeLine();
      expect(line, key).toBe(`${noun}: మొత్తం 120, 51–100 చూపుతున్నాం`);
      expect(line, key).not.toContain(`${noun}లో`);
      expect(line, key).not.toContain("లులో");
      view.unmount();
    }
  });

  it("reads the kidding history's noun as the kidding page builds it", async () => {
    const noun = interpolate(TE["kidding.history.paginationLabel"]!, { parturition: TE["kidding.noun.parturition"]! });
    expect(noun).toBe("ప్రసవం నమోదులు");
    await renderTelugu({ total: 120, limit: 50, offset: 50, label: noun });
    expect(rangeLine()).toBe("ప్రసవం నమోదులు: మొత్తం 120, 51–100 చూపుతున్నాం");
  });

  it("holds at the boundaries: one record, the last short page, an offset past the end", async () => {
    let view = await renderTelugu({ total: 1, limit: 50, offset: 0 });
    expect(rangeLine()).toBe("నమోదులు: మొత్తం 1, 1–1 చూపుతున్నాం");
    view.unmount();

    view = await renderTelugu({ total: 120, limit: 50, offset: 100 });
    expect(rangeLine()).toBe("నమోదులు: మొత్తం 120, 101–120 చూపుతున్నాం");
    view.unmount();

    // A stale offset past the end clamps to the last record, never '91–5'.
    view = await renderTelugu({ total: 5, limit: 10, offset: 90 });
    expect(rangeLine()).toBe("నమోదులు: మొత్తం 5, 5–5 చూపుతున్నాం");
    view.unmount();
  });

  it("renders nothing for an empty list", async () => {
    const { container } = await renderTelugu({ total: 0, limit: 50, offset: 0 });
    expect(container).toBeEmptyDOMElement();
  });

  it("keeps the landmark's Telugu name, which te-fu-03 did not change", async () => {
    await renderTelugu({ total: 120, limit: 50, offset: 50 });
    expect(screen.getByRole("navigation", { name: "నమోదులు పుటల మార్పు" })).toBeInTheDocument();
  });

  it("follows a language switch both ways", async () => {
    function Switch() {
      const { language, setLanguage } = useLanguage();
      return (
        <button type="button" onClick={() => setLanguage(language === "en" ? "te" : "en")}>
          switch
        </button>
      );
    }
    render(
      <LanguageProvider>
        <Switch />
        <PaginationControls total={120} limit={50} offset={50} onOffsetChange={vi.fn()} />
      </LanguageProvider>,
    );
    expect(await screen.findByText("Showing 51–100 of 120 records")).toBeInTheDocument();
    await act(async () => screen.getByRole("button", { name: "switch" }).click());
    expect(await screen.findByText("నమోదులు: మొత్తం 120, 51–100 చూపుతున్నాం")).toBeInTheDocument();
    await act(async () => screen.getByRole("button", { name: "switch" }).click());
    expect(await screen.findByText("Showing 51–100 of 120 records")).toBeInTheDocument();
  });
});
