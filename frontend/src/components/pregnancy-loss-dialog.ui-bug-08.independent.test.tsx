/**
 * ui-bug-08 (independent tester): the pregnancy-loss dialog moved out of the
 * Breeding page into components/pregnancy-loss-dialog.tsx. The move must keep
 * its guards wherever it opens: no loss before the scan or in the future, one
 * POST per tap, a refused save leaves the dialog open, and Telugu labels.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { PregnancyLossDialog } from "./pregnancy-loss-dialog";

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

const TODAY = farmToday();
const BRED = addDays(TODAY, -165);
const SCANNED = addDays(BRED, 32);

const RECORD: BreedingRecordOut = {
  id: 9,
  doe_id: 90,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: BRED,
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: SCANNED,
  ultrasound_result_date: SCANNED,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 1,
  expected_kidding_date: addDays(BRED, 150),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-090",
  buck_tag: "G-020",
};

let posts: Record<string, unknown>[];

beforeEach(() => {
  posts = [];
  server.use(
    http.post("/api/breeding/:id/abort", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      await delay(50);
      return HttpResponse.json({ ...RECORD, outcome: "ABORTED", loss_date: TODAY });
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function setDate(input: HTMLElement, value: string) {
  fireEvent.change(input, { target: { value } });
}

describe("PregnancyLossDialog (independent, ui-bug-08)", () => {
  it("refuses a loss dated before the scan or in the future", async () => {
    const onSaved = vi.fn();
    renderWithProviders(
      <PregnancyLossDialog record={RECORD} onClose={vi.fn()} onSaved={onSaved} />,
    );
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    const date = within(dialog).getByLabelText("Loss date *");
    const submit = within(dialog).getByRole("button", { name: "Record pregnancy loss" });

    setDate(date, addDays(SCANNED, -1));
    expect(await within(dialog).findByText(`Loss date cannot be before ${formatDate(SCANNED)}`)).toBeInTheDocument();
    expect(submit).toBeDisabled();

    setDate(date, addDays(TODAY, 1));
    expect(await within(dialog).findByText("Loss date can't be in the future")).toBeInTheDocument();
    expect(submit).toBeDisabled();

    setDate(date, SCANNED);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(posts).toEqual([]);
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("sends one loss for a double tap", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onSaved = vi.fn();
    renderWithProviders(
      <PregnancyLossDialog record={RECORD} onClose={onClose} onSaved={onSaved} />,
    );
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    const submit = within(dialog).getByRole("button", { name: "Record pregnancy loss" });
    await user.dblClick(submit);
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(posts).toHaveLength(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("stays open with the refusal when the server rejects the loss", async () => {
    server.use(
      http.post("/api/breeding/:id/abort", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          { detail: "Only a confirmed pregnancy without a kidding record can be aborted" },
          { status: 409 },
        );
      }),
    );
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onSaved = vi.fn();
    renderWithProviders(
      <PregnancyLossDialog record={RECORD} onClose={onClose} onSaved={onSaved} />,
    );
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(posts).toHaveLength(1);
    expect(onClose).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("speaks Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <PregnancyLossDialog record={RECORD} onClose={vi.fn()} onSaved={vi.fn()} />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", {
      name: translate("te", "breeding.loss.title"),
    });
    expect(within(dialog).getByLabelText(translate("te", "breeding.loss.dateLabel"))).toHaveValue(
      TODAY,
    );
    expect(within(dialog).getByLabelText(translate("te", "breeding.loss.notesLabel"))).toBeInTheDocument();
    expect(dialog).toHaveTextContent("G-090");
    expect(dialog).not.toHaveTextContent("Record pregnancy loss");
  });
});
