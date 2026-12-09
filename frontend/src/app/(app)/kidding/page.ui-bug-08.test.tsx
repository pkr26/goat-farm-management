/**
 * ui-bug-08 (UI-033): record a kidding from the Kidding page for any
 * confirmed pregnancy, and record a loss from an overdue row.
 *
 * The page could start a kidding only from an Overdue or Upcoming row (due
 * within 30 days) or from a duty link. A doe that kids early, before she
 * enters the 30-day list (gestation day 100–119 is inside the goat band), could
 * not be recorded at all, so her kids got no first vaccines or parasite checks
 * (health-03 schedules them from the kidding record). A doe long overdue that
 * aborted unseen had to be found in the Breeding register to record the loss.
 *
 * - The header's "Record kidding" (kidding.manage) opens a picker of every
 *   confirmed pregnancy (GET /api/kidding/pregnancies) showing the tag, the
 *   expected date and the gestation day. Choosing one sets ?breeding_id= and
 *   the deep-link path opens the dialog.
 * - An overdue row's "Record loss" (breeding.manage, which the loss endpoint
 *   requires) opens the shared pregnancy-loss dialog and posts to
 *   POST /api/breeding/{id}/abort.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  KiddingListOut,
  KiddingPregnancyListOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { chooseKiddingAnswers } from "@/test/explicit-choices";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

/** A router whose replace() really changes what useSearchParams() returns,
 * so the page re-renders on the URL it set, as Next's router does. */
const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    replaced: [] as string[],
    get search() {
      return search;
    },
    set(next: string) {
      search = next;
      for (const listener of listeners) listener();
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: vi.fn(),
    replace: (href: string) => {
      nav.replaced.push(href);
      nav.set(href.includes("?") ? href.slice(href.indexOf("?") + 1) : "");
    },
    prefetch: vi.fn(),
  }),
  usePathname: () => "/kidding",
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        nav.subscribe,
        () => nav.search,
        () => nav.search,
      ),
    ),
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

function pregnancy(
  id: number,
  doeTag: string,
  gestationDay: number,
  overrides: Partial<BreedingRecordOut> = {},
): BreedingRecordOut {
  const bred = addDays(TODAY, -gestationDay);
  return {
    id,
    doe_id: id + 100,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: addDays(bred, 32),
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: 1,
    expected_kidding_date: addDays(bred, 150),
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
    ...overrides,
  };
}

function queues(overdue: BreedingRecordOut[], upcoming: BreedingRecordOut[]): KiddingListOut {
  return {
    records: [],
    upcoming,
    upcoming_total: upcoming.length,
    upcoming_limit: 25,
    upcoming_offset: 0,
    overdue,
    overdue_total: overdue.length,
    overdue_limit: 25,
    overdue_offset: 0,
    total: 0,
    limit: 50,
    offset: 0,
  };
}

/** Bred 105 days ago: due in 45 days, outside the 30-day Upcoming queue. */
const EARLY = pregnancy(45, "G-045", 105);
/** Bred 170 days ago: 20 days overdue. */
const OVERDUE = pregnancy(11, "G-011", 170);

let pickerRequests: URL[];
let pickerRows: BreedingRecordOut[];
let kiddingPosts: Record<string, unknown>[];
let abortPosts: { id: string; body: Record<string, unknown> }[];
let listCalls: number;

beforeEach(() => {
  nav.set("");
  nav.replaced.length = 0;
  pickerRequests = [];
  pickerRows = [EARLY, OVERDUE];
  kiddingPosts = [];
  abortPosts = [];
  listCalls = 0;
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => {
      listCalls += 1;
      return HttpResponse.json(queues([OVERDUE], []));
    }),
    http.get("/api/kidding/pregnancies", ({ request }) => {
      const url = new URL(request.url);
      pickerRequests.push(url);
      const q = (url.searchParams.get("q") ?? "").toLowerCase();
      const rows = pickerRows.filter((row) => (row.doe_tag ?? "").toLowerCase().includes(q));
      const body: KiddingPregnancyListOut = {
        pregnancies: rows,
        total: rows.length,
        limit: Number(url.searchParams.get("limit") ?? 30),
        offset: Number(url.searchParams.get("offset") ?? 0),
      };
      return HttpResponse.json(body);
    }),
    http.get("/api/kidding/pregnancies/:id", ({ params }) => {
      const row = pickerRows.find((r) => String(r.id) === params.id);
      return row
        ? HttpResponse.json(row)
        : HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
    }),
    http.post("/api/kidding", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      kiddingPosts.push(body);
      return HttpResponse.json(
        {
          id: 900,
          doe_id: EARLY.doe_id,
          date: body.date,
          breeding_record_id: body.breeding_record_id,
          ease: "NORMAL",
          parity: 1,
          placenta_passed: null,
          mastitis_suspected: false,
          notes: null,
          created_at: "2026-01-01T00:00:00Z",
          kids: [],
          doe_tag: "G-045",
        },
        { status: 201 },
      );
    }),
    http.post("/api/breeding/:id/abort", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      abortPosts.push({ id: String(params.id), body });
      return HttpResponse.json({ ...OVERDUE, outcome: "ABORTED", loss_date: body.loss_date });
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function card(title: string | RegExp): HTMLElement {
  return screen.getByText(title).closest("[data-slot='card']") as HTMLElement;
}

function desktopTable(section: HTMLElement): HTMLElement {
  return section.querySelector('[class~="md:block"] table') as HTMLElement;
}

async function renderLoaded() {
  renderWithProviders(<KiddingPage />);
  await screen.findByText(/Overdue/);
}

describe("ui-bug-08: Record kidding from the header for any confirmed pregnancy", () => {
  it("records the kidding of a doe due in 45 days, which no queue lists", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    // She is in neither queue: the Overdue card shows only G-011.
    expect(screen.queryByText("G-045")).not.toBeInTheDocument();

    const header = screen.getByRole("heading", { level: 1 }).parentElement!.parentElement!;
    await user.click(within(header).getByRole("button", { name: "Record kidding" }));
    const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    const option = await within(picker).findByRole("option", { name: /G-045/ });
    // Tag, expected date and gestation day.
    expect(option).toHaveTextContent(`Expected ${formatDate(EARLY.expected_kidding_date)}`);
    expect(option).toHaveTextContent("Day 105");
    expect(within(picker).getByRole("option", { name: /G-011/ })).toHaveTextContent("Day 170");
    expect(pickerRequests[0]?.searchParams.get("offset")).toBe("0");

    await user.click(option);
    // Choosing sets ?breeding_id=, and the deep link opens the dialog.
    expect(nav.replaced).toEqual(["/kidding?breeding_id=45"]);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-045 · due/)).toBeInTheDocument();
    // Gestation day 100 is the earliest kidding the goat band accepts.
    expect(within(dialog).getByLabelText(/Kidding date/)).toHaveAttribute(
      "min",
      addDays(EARLY.breeding_date, 100),
    );

    await chooseKiddingAnswers(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(kiddingPosts[0]).toMatchObject({ breeding_record_id: 45, date: TODAY });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }, 20_000);

  it("searches the doe's tag on the server and says when none is pregnant", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    const header = screen.getByRole("heading", { level: 1 }).parentElement!.parentElement!;
    await user.click(within(header).getByRole("button", { name: "Record kidding" }));
    const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    await within(picker).findByRole("option", { name: /G-045/ });

    await user.type(within(picker).getByRole("searchbox"), "011");
    await waitFor(() =>
      expect(pickerRequests.at(-1)?.searchParams.get("q")).toBe("011"),
    );
    await waitFor(() =>
      expect(within(picker).queryByRole("option", { name: /G-045/ })).not.toBeInTheDocument(),
    );
    expect(within(picker).getByRole("option", { name: /G-011/ })).toBeInTheDocument();

    await user.clear(within(picker).getByRole("searchbox"));
    await user.type(within(picker).getByRole("searchbox"), "none");
    expect(await within(picker).findByText("No confirmed pregnancies.")).toBeInTheDocument();
  });

  it("reopens the dialog when the same doe is chosen again after a cancel", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    const header = screen.getByRole("heading", { level: 1 }).parentElement!.parentElement!;

    for (let attempt = 0; attempt < 2; attempt += 1) {
      await user.click(within(header).getByRole("button", { name: "Record kidding" }));
      const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
      await user.click(await within(picker).findByRole("option", { name: /G-045/ }));
      const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
      await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
    expect(kiddingPosts).toEqual([]);
  });

  it("offers no header picker without kidding.manage", async () => {
    server.use(permissionsHandler(["kidding.view", "breeding.view", "breeding.manage"]));
    await renderLoaded();
    expect(screen.queryByRole("button", { name: "Record kidding" })).not.toBeInTheDocument();
    expect(pickerRequests).toEqual([]);
  });

  it("names the header action and the picker in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const button = await screen.findByRole("button", {
      name: translate("te", "kidding.header.record"),
    });
    expect(button).toHaveTextContent("ఈత నమోదు చేయండి");
    await user.click(button);
    const picker = await screen.findByRole("dialog", { name: "ఏ ఆడ మేక ఈనింది?" });
    expect(await within(picker).findByRole("option", { name: /G-045/ })).toHaveTextContent(
      "105వ రోజు",
    );
  });
});

describe("ui-bug-08: Record loss from an overdue row", () => {
  it("opens the pregnancy-loss dialog and posts to the loss endpoint", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    const overdue = card(/Overdue/);
    const row = within(desktopTable(overdue)).getByText("G-011").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(dialog).toHaveAttribute("data-testid", "pregnancy-loss-dialog");
    expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(TODAY);
    const callsBefore = listCalls;
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]).toEqual({
      id: "11",
      body: { loss_date: TODAY, cause: "UNKNOWN", notes: null },
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // The queues refresh so the doe leaves the Overdue list.
    await waitFor(() => expect(listCalls).toBeGreaterThan(callsBefore));
  });

  it("puts Record loss on the phone card too, with a 44px target", async () => {
    await renderLoaded();
    const cards = card(/Overdue/).querySelector(".md\\:hidden") as HTMLElement;
    const button = within(cards).getByRole("button", { name: "Record loss" });
    expect(button).toHaveClass("h-11");
  });

  it("keeps Record loss off overdue rows without breeding.manage", async () => {
    server.use(permissionsHandler(["kidding.view", "kidding.manage", "breeding.view"]));
    await renderLoaded();
    const overdue = card(/Overdue/);
    expect(within(overdue).getAllByRole("button", { name: "Record kidding" }).length).toBeGreaterThan(0);
    expect(within(overdue).queryByRole("button", { name: "Record loss" })).not.toBeInTheDocument();
  });

  it("labels Record loss in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const [button] = await screen.findAllByRole("button", { name: "గర్భ నష్టం నమోదు చేయండి" });
    expect(button).toBeInTheDocument();
  });
});
