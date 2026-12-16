/**
 * duties-06 (fe-livestock-3, product-ux-gaps-2, UI-030): the Kidding page
 * honours the duty link's returnTo.
 *
 * A kidding-due duty's Record button on the tablet opens
 * /kidding/new?breeding_id=…&returnTo=/worker, which the shim forwards to
 * /kidding with the same query. The page never read returnTo, so a vet who
 * recorded the kidding (or closed the form) stayed in the manager app, with
 * no way back to the duty board on an installed tablet.
 *
 * - The page resolves returnTo with permittedAppPath (as the health page
 *   does) and goes back to it after saving or dismissing the record the link
 *   opened; a dialog opened by hand (a row, or the header picker) never does.
 * - A back link shows while returnTo is present.
 * - Once leaving the form leaves the page, the form itself offers Record loss
 *   for the pregnancy the duty named: a doe that aborted unseen is still
 *   recorded from the duty, as she was from the Overdue row before.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  KiddingListOut,
  KiddingPregnancyListOut,
} from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { chooseKiddingAnswers } from "@/test/explicit-choices";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingNewRedirect from "./new/page";
import KiddingPage from "./page";

/** A router whose replace() changes what useSearchParams() returns (as Next
 * does), and whose push() records where the page sent the operator. */
const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    pushed: [] as string[],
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
    push: (href: string) => {
      nav.pushed.push(href);
    },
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

/** The duty's pregnancy: bred 152 days ago, two days overdue. */
const DUTY = pregnancy(1, "G-001", 152);
/** Another overdue doe on the same page. */
const OTHER = pregnancy(11, "G-011", 160);
/** Due in 45 days: only the header picker reaches her. */
const EARLY = pregnancy(45, "G-045", 105);

let kiddingPosts: Record<string, unknown>[];
let abortPosts: { id: string; body: Record<string, unknown> }[];

beforeEach(() => {
  nav.set("");
  nav.pushed.length = 0;
  nav.replaced.length = 0;
  kiddingPosts = [];
  abortPosts = [];
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => HttpResponse.json(queues([DUTY, OTHER], []))),
    http.get("/api/kidding/pregnancies", ({ request }) => {
      const url = new URL(request.url);
      const rows = [EARLY, DUTY, OTHER];
      const body: KiddingPregnancyListOut = {
        pregnancies: rows,
        total: rows.length,
        limit: Number(url.searchParams.get("limit") ?? 30),
        offset: Number(url.searchParams.get("offset") ?? 0),
      };
      return HttpResponse.json(body);
    }),
    http.get("/api/kidding/pregnancies/:id", ({ params }) => {
      const row = [EARLY, DUTY, OTHER].find((r) => String(r.id) === params.id);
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
          doe_id: DUTY.doe_id,
          date: body.date,
          breeding_record_id: body.breeding_record_id,
          ease: "NORMAL",
          parity: 1,
          placenta_passed: null,
          mastitis_suspected: false,
          notes: null,
          created_at: "2026-01-01T00:00:00Z",
          kids: [],
          doe_tag: "G-001",
        },
        { status: 201 },
      );
    }),
    http.post("/api/breeding/:id/abort", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      abortPosts.push({ id: String(params.id), body });
      return HttpResponse.json({ ...DUTY, outcome: "ABORTED", loss_date: body.loss_date });
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

/** The tablet's duty link, through the /kidding/new shim. */
async function arriveFromDuty(returnTo = "/worker", breedingId = DUTY.id) {
  const search = new URLSearchParams({ breeding_id: String(breedingId), returnTo });
  nav.set(search.toString());
  const shim = render(<KiddingNewRedirect />);
  await waitFor(() => expect(nav.replaced).toHaveLength(1));
  shim.unmount();
  renderWithProviders(<KiddingPage />);
}

function overdueRow(tag: string): HTMLElement {
  const table = screen
    .getByText(/Overdue/)
    .closest("[data-slot='card']")!
    .querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText(tag).closest("tr") as HTMLElement;
}

describe("duties-06: the Kidding page goes back where the duty link came from", () => {
  it("lands a kidding saved from /kidding?breeding_id=1&returnTo=/worker on /worker", async () => {
    await arriveFromDuty();
    expect(nav.replaced).toEqual(["/kidding?breeding_id=1&returnTo=%2Fworker"]);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = userEvent.setup();
    await chooseKiddingAnswers(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));

    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(kiddingPosts[0]).toMatchObject({ breeding_record_id: 1 });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  }, 20_000);

  it("goes back to the duty board when the duty's dialog is cancelled", async () => {
    await arriveFromDuty();
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    expect(kiddingPosts).toEqual([]);
  });

  it("goes back to the dashboard the Record link came from", async () => {
    await arriveFromDuty("/dashboard");
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(nav.pushed).toEqual(["/dashboard"]));
  });

  it("shows a back link to the duty board while returnTo is present", async () => {
    nav.set("returnTo=%2Fworker");
    renderWithProviders(<KiddingPage />);
    const back = await screen.findByRole("link", { name: "Back to duties" });
    expect(back).toHaveAttribute("href", "/worker");
  });

  it("names the way back in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    nav.set("returnTo=%2Fworker");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const back = await screen.findByRole("link", { name: "పనులకు తిరిగి" });
    expect(back).toHaveAttribute("href", "/worker");
  });

  it("shows no back link without returnTo", async () => {
    renderWithProviders(<KiddingPage />);
    await screen.findByText(/Overdue/);
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
  });

  it.each([
    ["a foreign site", "https://evil.example/worker"],
    ["a protocol-relative URL", "//evil.example/worker"],
    ["an encoded traversal", "/worker/%2e%2e/team"],
  ])("ignores %s as returnTo", async (_label, returnTo) => {
    await arriveFromDuty(returnTo);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    const user = userEvent.setup();
    await chooseKiddingAnswers(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));

    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
  }, 20_000);

  it("ignores a returnTo the operator may not open", async () => {
    server.use(
      permissionsHandler(["kidding.view", "kidding.manage", "breeding.view", "breeding.manage"]),
    );
    // /worker needs tasks.view, which this role lacks.
    await arriveFromDuty("/worker");
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
  });

  it("does not leave for a dialog opened by hand from a row", async () => {
    // The duty's pregnancy is already recorded (404): no dialog opens, and the
    // operator records another doe from her row.
    await arriveFromDuty("/worker", 99);
    expect(await screen.findByRole("link", { name: "Back to duties" })).toBeInTheDocument();
    await screen.findByText(/no longer/i);
    const user = userEvent.setup();
    await user.click(within(overdueRow("G-011")).getByRole("button", { name: "Record kidding" }));
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    // No loss shortcut in a dialog opened by hand: the row has its own.
    expect(within(dialog).queryByTestId("kidding-record-loss")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(within(overdueRow("G-011")).getByRole("button", { name: "Record kidding" }));
    const again = await screen.findByRole("dialog", { name: "Record kidding" });
    await chooseKiddingAnswers(user, again);
    await user.click(within(again).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(kiddingPosts[0]).toMatchObject({ breeding_record_id: 11 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
  }, 20_000);

  it("does not leave for a doe chosen from the header picker", async () => {
    await arriveFromDuty("/worker", 99);
    await screen.findByText(/no longer/i);
    const user = userEvent.setup();
    const header = screen.getByRole("heading", { level: 1 }).parentElement!.parentElement!;
    await user.click(within(header).getByRole("button", { name: "Record kidding" }));
    const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    await user.click(await within(picker).findByRole("option", { name: /G-045/ }));
    // The choice keeps the way back in the address.
    expect(nav.replaced.at(-1)).toBe("/kidding?breeding_id=45&returnTo=%2Fworker");

    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute("href", "/worker");
  });
});

describe("duties-06: Record loss from the duty's own kidding form", () => {
  it("records the loss of the duty's pregnancy and then goes back", async () => {
    await arriveFromDuty();
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = userEvent.setup();
    await user.click(within(kidding).getByTestId("kidding-record-loss"));

    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(within(loss).getByText(/G-001/)).toBeInTheDocument();
    expect(nav.pushed).toEqual([]);
    await user.click(within(loss).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]).toEqual({
      id: "1",
      body: { loss_date: TODAY, cause: "UNKNOWN", notes: null },
    });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    expect(kiddingPosts).toEqual([]);
  });

  it("returns to the kidding form when the loss is cancelled", async () => {
    await arriveFromDuty();
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = userEvent.setup();
    await user.click(within(kidding).getByTestId("kidding-record-loss"));
    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(loss).getByRole("button", { name: "Cancel" }));

    expect(await screen.findByRole("dialog", { name: "Record kidding" })).toBeInTheDocument();
    expect(abortPosts).toEqual([]);
    expect(nav.pushed).toEqual([]);
  });

  it("offers no loss shortcut without breeding.manage", async () => {
    server.use(
      permissionsHandler(["kidding.view", "kidding.manage", "breeding.view", "tasks.view"]),
    );
    await arriveFromDuty();
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(kidding).queryByTestId("kidding-record-loss")).not.toBeInTheDocument();
  });

  it("offers no loss shortcut when the form stays on the page (no returnTo)", async () => {
    nav.set(`breeding_id=${DUTY.id}`);
    renderWithProviders(<KiddingPage />);
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(kidding).queryByTestId("kidding-record-loss")).not.toBeInTheDocument();
  });
});
