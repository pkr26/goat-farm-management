/**
 * hfu-02: the batch-quarantine note follows what the release now does.
 *
 * A purchase batch's release lists its animals in every open whole-herd
 * round and, for a CCPP/HS dose a closed round gave while they were on the
 * farm, puts a catch-up round on the duty board. So an open round's note
 * tells the crew not to add them by hand (the release does it, or catches
 * them up if the round closes first), a DONE or VERIFIED round's note carries
 * no add instruction at all, and a SKIPPED, young-stock or catch-up round
 * (which the release leaves alone) says a later round lists them. One animal
 * reads in the singular, in English and Telugu.
 *
 * hfu-13 re-baseline: the open note no longer promises an unconditional join
 * (a kid below the round's first-dose age does not join, and a round that
 * closes before the release is caught up instead), and a SKIPPED round, never
 * a catch-up source, shows the "later" note.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const round = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-01-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 3,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 4,
      animal_tag: "HERD-1",
      animal_status: "ACTIVE",
      current_bucket: "FOUNDATION",
      covered_components: [],
      earlier_dose_components: [],
      exclusion_reason: null,
      excluded_by_id: null,
      excluded_at: null,
      inclusion_reason: null,
      added_at: "2026-01-01T00:30:00Z",
    },
  ],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(payload: Record<string, unknown>, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(payload)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("HealthRoundProgress quarantine note (hfu-02)", () => {
  it("tells the crew an open round takes the batch on release, so nobody adds it by hand", async () => {
    renderPanel(round);
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "open");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNote"], { count: 3 }));
    const text = note.textContent ?? "";
    expect(text).toContain("3 animals in purchase-batch quarantine are not on this list");
    expect(text).toContain(
      "If this round is still open when the batch is released, those old enough join it automatically");
    // hfu-13: a round that closes before the release is caught up instead.
    expect(text).toContain("if it has closed by then");
    expect(text).toContain("the release puts a catch-up round on the duty board for any CCPP or HS this round gave");
    expect(text).not.toContain("When the batch is released they join this round automatically");
    expect(text).toContain("Do not add them before release");
    // The old copy asked the manager to add them by hand after release.
    expect(text).not.toContain("add them here while the round is open");
    // The booster paragraph moved to the docs; the note stays short.
    expect(text).not.toMatch(/booster/i);
    expect(text.split(". ").length).toBeLessThanOrEqual(4);
  });

  it.each(["DONE", "VERIFIED"])("gives no add instruction on a %s round", async (status) => {
    renderPanel({ ...round, task_status: status });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "closed");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNoteClosed"], { count: 3 }));
    const text = note.textContent ?? "";
    expect(text).not.toMatch(/\badd\b/i);
    expect(text).not.toContain("while the round is open");
    // health-fu-01: a kid below the round's age gate is on no catch-up.
    expect(text).toContain("their release puts a catch-up round on the duty board for those old enough");
  });

  it("says a later round lists them on a SKIPPED round, which the release never catches up (hfu-13)", async () => {
    // Even from a server that still says the round takes the batch.
    renderPanel({ ...round, task_status: "SKIPPED" });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "later");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNoteLater"], { count: 3 }));
    const text = note.textContent ?? "";
    expect(text).not.toMatch(/automatically|catch-up/i);
    expect(text).not.toMatch(/\badd\b/i);
  });

  it("says a later round lists them on a round the release leaves alone", async () => {
    renderPanel({ ...round, quarantine_joins_on_release: false });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "later");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNoteLater"], { count: 3 }));
    expect(note.textContent ?? "").not.toContain("automatically");
  });

  it("never promises the automatic join when the server does not say the round takes them", async () => {
    const legacy: Record<string, unknown> = { ...round };
    delete legacy.quarantine_joins_on_release;
    renderPanel(legacy);
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "later");
  });

  it("reads one animal in the singular in English", async () => {
    renderPanel({ ...round, quarantine_animals: 1 });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNoteOne"], { count: 1 }));
    const text = note.textContent ?? "";
    expect(text).toContain("1 animal in purchase-batch quarantine is not on this list");
    expect(text).toContain("If this round is still open when the batch is released, it joins automatically if old enough");
    expect(text).toContain("if it has closed by then");
    expect(text).not.toContain("1 animals");
  });

  it("reads one animal in the singular on a closed round too", async () => {
    renderPanel({ ...round, task_status: "DONE", quarantine_animals: 1 });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveTextContent(fill(en["health.round.quarantineNoteClosedOne"], { count: 1 }));
    expect(note.textContent ?? "").toContain("1 animal in purchase-batch quarantine was not on this list");
    expect(note.textContent ?? "").toContain("its release puts a catch-up round on the duty board if it is old enough");
  });

  it("reads one animal in the singular in Telugu, and the plural for more", async () => {
    renderPanel({ ...round, quarantine_animals: 1 }, "te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note).toHaveTextContent(fill(te["health.round.quarantineNoteOne"] ?? "", { count: 1 })),
    );
    const text = note.textContent ?? "";
    expect(text).toContain("1 మేక ఈ లిస్టులో లేదు");
    expect(text).toContain("వయసు సరిపోతే అది ఇందులో ఆటోమేటిక్‌గా చేరుతుంది");
    expect(text).toContain("అప్పటికే రౌండ్ ముగిసి ఉంటే");
    expect(text).not.toContain("1 మేకలు");
    expect(text).not.toMatch(/[A-Za-z]{4,} [a-z]{3,} [a-z]{3,}/);
  });

  it("tells the crew in Telugu that an open round takes the batch, or a catch-up round if it closes first (hfu-13)", async () => {
    renderPanel(round, "te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note).toHaveTextContent(fill(te["health.round.quarantineNote"] ?? "", { count: 3 })),
    );
    expect(note).toHaveAttribute("data-note", "open");
    const text = note.textContent ?? "";
    expect(text).toContain("3 మేకలు ఈ లిస్టులో లేవు");
    expect(text).toContain("బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే");
    expect(text).toContain("వయసు సరిపోయిన మేకలు ఇందులో ఆటోమేటిక్‌గా చేరతాయి");
    expect(text).toContain("అప్పటికే రౌండ్ ముగిసి ఉంటే");
    expect(text).toContain("క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది");
    expect(text).toContain("విడుదలకు ముందు వాటిని చేర్చకండి");
    expect(text).not.toContain("purchase-batch");
    expect(text).not.toMatch(/[A-Za-z]{4,} [a-z]{3,} [a-z]{3,}/);
  });

  it("shows the closed note in Telugu with no add instruction", async () => {
    renderPanel({ ...round, task_status: "DONE" }, "te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note).toHaveTextContent(fill(te["health.round.quarantineNoteClosed"] ?? "", { count: 3 })),
    );
    const text = note.textContent ?? "";
    expect(text).toContain("3 మేకలు");
    expect(text).toContain("వయసు సరిపోయిన వాటికి ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది");
    expect(text).not.toContain("చేర్చ");
  });

  it("has real Telugu with the same placeholders for every note", () => {
    for (const key of [
      "health.round.quarantineNote",
      "health.round.quarantineNoteOne",
      "health.round.quarantineNoteClosed",
      "health.round.quarantineNoteClosedOne",
      "health.round.quarantineNoteLater",
      "health.round.quarantineNoteLaterOne",
    ] as const) {
      const telugu = te[key] ?? "";
      expect(telugu, key).toMatch(/[ఀ-౿]/);
      expect(telugu, key).not.toBe(en[key]);
      expect(en[key], key).toContain("{count}");
      expect(telugu, key).toContain("{count}");
    }
  });
});
