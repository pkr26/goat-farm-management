/**
 * breeding-fu-01 (D2), independent tests (tester, round 1): the Record loss
 * dialog for a pregnancy recorded from an estimated service date caps its
 * date at the earlier of today and the confirmation + 200, as mark_aborted()
 * and ck_breeding_loss_within_max_gestation now do.
 *
 * The implementer's tests cover C = today - 30 and C = today - 210 in
 * English. These take the day boundary itself (today = C + 200 and
 * C + 201), the Telugu hint and refusal, and an estimated record with no
 * confirmation date (anchored on its service date, like the server).
 *
 * The farm clock is pinned (Asia/Kolkata noon).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { PregnancyLossDialog } from "./pregnancy-loss-dialog";

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

/** Noon on 8 December 2026 at the farm (IST). */
const NOON = new Date("2026-12-08T06:30:00.000Z");
const TODAY = "2026-12-08";
const MAX = 200;

/** A doe sold as "six months pregnant", confirmed on `confirmedOn`. */
function estimated(confirmedOn: string | null, estimate: string): BreedingRecordOut {
  return {
    id: 77,
    doe_id: 70,
    buck_id: 12,
    semen_sire_name: null,
    breeding_date: estimate,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: confirmedOn,
    ultrasound_result_date: confirmedOn,
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: null,
    expected_kidding_date: addDays(estimate, 150),
    outcome: "CONFIRMED_PREGNANT",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-05-01T00:00:00Z",
    has_kidding: false,
    doe_tag: "D-070",
    buck_tag: "B-012",
    // A herd buck named by the owner: HERD origin, estimated date.
    service_origin: "HERD",
    service_date_estimated: true,
  };
}

let posts: Record<string, unknown>[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOON);
  posts = [];
  server.use(
    http.post("/api/breeding/:id/abort", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ outcome: "ABORTED" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function open(record: BreedingRecordOut, language: "en" | "te" = "en") {
  const dialog = <PregnancyLossDialog record={record} onClose={vi.fn()} onSaved={vi.fn()} />;
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(<LanguageProvider>{dialog}</LanguageProvider>);
  } else {
    renderWithProviders(dialog);
  }
  return screen.findByRole("dialog", { name: translate(language, "breeding.loss.title") });
}

function dateInput(dialog: HTMLElement, language: "en" | "te" = "en") {
  return within(dialog).getByLabelText(translate(language, "breeding.loss.dateLabel"));
}

describe("PregnancyLossDialog — the estimated window's last day (breeding-fu-01, independent)", () => {
  it("still opens on today when today is the confirmation + 200, and saves it", async () => {
    const confirmedOn = addDays(TODAY, -MAX);
    const record = estimated(confirmedOn, addDays(confirmedOn, -183));
    const dialog = await open(record);
    const input = dateInput(dialog);
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("min", confirmedOn);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ loss_date: TODAY });
  });

  it("caps at the confirmation + 200 the day after, and says why in Telugu", async () => {
    const confirmedOn = addDays(TODAY, -(MAX + 1));
    const ceiling = addDays(TODAY, -1);
    const record = estimated(confirmedOn, addDays(confirmedOn, -183));
    const dialog = await open(record, "te");
    const input = dateInput(dialog, "te");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      translate("te", "breeding.loss.estimatedWindow", {
        date: formatDate(ceiling),
        days: MAX,
      }),
    );
    fireEvent.change(input, { target: { value: TODAY } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      translate("te", "breeding.loss.validation.afterCeiling", {
        date: formatDate(ceiling),
        days: MAX,
      }),
    );
    fireEvent.change(input, { target: { value: ceiling } });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("refuses a date before her confirmation, though after the estimate", async () => {
    const confirmedOn = addDays(TODAY, -30);
    const record = estimated(confirmedOn, addDays(confirmedOn, -183));
    const dialog = await open(record);
    fireEvent.change(dateInput(dialog), { target: { value: addDays(confirmedOn, -1) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      translate("en", "breeding.loss.validation.tooEarly", { date: formatDate(confirmedOn) }),
    );
    expect(posts).toHaveLength(0);
  });

  it("anchors an estimated record with no confirmation date on its service date", async () => {
    const estimate = addDays(TODAY, -230);
    const record = estimated(null, estimate);
    const dialog = await open(record);
    const ceiling = addDays(estimate, MAX);
    expect(dateInput(dialog)).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      translate("en", "breeding.loss.ceilingHint", { date: formatDate(ceiling), days: MAX }),
    );
  });
});
