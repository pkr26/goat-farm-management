/**
 * ui-bug-02-fu (D1) on the kidding page, independent checks with the real
 * toaster.
 *
 * A failed kidding record names its pregnancy. It closes once THAT
 * pregnancy's kidding is saved (on the retry, after the tag was fixed), and
 * stays when the vet goes on to record another doe's kidding: the first
 * litter has no records yet (no kid tags, no weaning or colostrum duties),
 * and its toast is the only sign of it once the dialog is closed.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { Toaster } from "@/components/ui/sonner";
import { addDays, farmToday } from "@/lib/format";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseKiddingAnswers } from "@/test/explicit-choices";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(),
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
  // sonner's system-theme detection needs matchMedia, which jsdom lacks.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});

const TODAY = farmToday();

function pregnancy(id: number, doeId: number, doeTag: string, dueInDays: number): BreedingRecordOut {
  return {
    id,
    doe_id: doeId,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: addDays(TODAY, -140),
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(TODAY, -90),
    ultrasound_result_date: null,
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: 2,
    expected_kidding_date: addDays(TODAY, dueInDays),
    outcome: "CONFIRMED_PREGNANT",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: doeTag,
    buck_tag: "G-020",
  };
}

// Doe G-010 is due first, so her row comes first.
const FIRST = pregnancy(12, 10, "G-010", 5);
const SECOND = pregnancy(13, 11, "G-011", 10);

const LIST: KiddingListOut = {
  records: [],
  upcoming: [FIRST, SECOND],
  upcoming_total: 2,
  upcoming_limit: 25,
  upcoming_offset: 0,
  overdue: [],
  overdue_total: 0,
  overdue_limit: 25,
  overdue_offset: 0,
  total: 0,
  limit: 50,
  offset: 0,
};

/** Each POST /api/kidding body that reached the server. */
let posts: Record<string, unknown>[];

beforeEach(() => {
  posts = [];
  server.use(
    http.get("/api/kidding", () => HttpResponse.json(LIST)),
    http.get("/api/kidding/pregnancies/:recordId", ({ params }) =>
      HttpResponse.json(Number(params.recordId) === 12 ? FIRST : SECOND),
    ),
    http.post("/api/kidding", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push(body);
      const kids = Array.isArray(body.kids) ? (body.kids as Array<Record<string, unknown>>) : [];
      // The server refuses a kid tag in a purchase batch's shape (ui-bug-05).
      if (kids.some((kid) => typeof kid.tag === "string" && /^B\d+-\d+$/.test(kid.tag))) {
        return HttpResponse.json(
          { detail: "Tags like B12-01 are reserved for purchase batches", code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }
      return HttpResponse.json(
        {
          id: 100 + posts.length,
          breeding_record_id: body.breeding_record_id,
          doe_id: body.breeding_record_id === 12 ? 10 : 11,
          kidding_date: TODAY,
          kids_born: 1,
          kids_alive: 1,
        },
        { status: 201 },
      );
    }),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  await new Promise((resolve) => setTimeout(resolve, 400));
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

async function renderKidding(): Promise<HTMLElement> {
  renderWithProviders(
    <>
      <KiddingPage />
      <Toaster />
    </>,
  );
  const upcoming = (await screen.findByText("Upcoming (next 30 days)")).closest(
    "[data-slot='card']",
  ) as HTMLElement;
  const table = upcoming.querySelector('[class~="md:block"] table') as HTMLElement;
  await within(table).findByText("G-011");
  return table;
}

async function openKidding(
  user: ReturnType<typeof userEvent.setup>,
  table: HTMLElement,
  doeTag: string,
): Promise<HTMLElement> {
  const row = within(table).getByText(doeTag).closest("tr") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "Record kidding" }));
  const dialog = await screen.findByRole("dialog");
  // breeding-04: the ease and each kid's sex and status are answered.
  await chooseKiddingAnswers(user, dialog);
  return dialog;
}

function typeKidTag(dialog: HTMLElement, tag: string) {
  fireEvent.change(within(dialog).getByLabelText("Kid 1 tag (auto if blank)"), {
    target: { value: tag },
  });
}

describe("kidding: only the same pregnancy's save settles its failure (ui-bug-02-fu independent)", () => {
  it("keeps G-010's refused kidding when G-011's kidding saves, and closes it once G-010's saves", async () => {
    const user = userEvent.setup();
    const table = await renderKidding();

    // G-010's kidding is refused: the kid tag is in a batch's shape.
    let dialog = await openKidding(user, table, "G-010");
    typeKidTag(dialog, "B5-01");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(errorToasts()[0]).toHaveTextContent("Tags like B12-01 are reserved for purchase batches.");
    // The vet closes the dialog for now.
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Another doe's kidding saves: G-010's litter is still unrecorded.
    dialog = await openKidding(user, table, "G-011");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({ breeding_record_id: 13 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
    expect(errorToasts()[0]).toHaveTextContent("Tags like B12-01 are reserved for purchase batches.");

    // G-010's kidding is saved with the tag fixed: her failure closes.
    dialog = await openKidding(user, table, "G-010");
    typeKidTag(dialog, "G-310");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(posts).toHaveLength(3));
    expect(posts[2]).toMatchObject({ breeding_record_id: 12 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    // breeding-04: three dialogs, each answering the ease and every kid's sex
    // and status, take longer than the default 5 s.
  }, 20_000);

  it("closes the refusal when the retry in the same dialog saves with a fixed tag", async () => {
    const user = userEvent.setup();
    const table = await renderKidding();

    const dialog = await openKidding(user, table, "G-010");
    typeKidTag(dialog, "B5-01");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    typeKidTag(dialog, "G-310");
    // After a failure the save button reads "Retry save kidding".
    await user.click(within(dialog).getByRole("button", { name: "Retry save kidding" }));
    await waitFor(() => expect(posts).toHaveLength(2));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    // Nothing comes back after the confirmation's own lifetime.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(0);
    // breeding-04: answering the ease and each kid's sex and status adds
    // several picker round-trips; allow more than the default 5 s.
  }, 20_000);
});
