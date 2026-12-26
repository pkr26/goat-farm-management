/**
 * duties-06, independent tester (round 1): the Kidding page goes back where a
 * duty link came from (fe-livestock-3, product-ux-gaps-2, UI-030).
 *
 * Aimed at what the implementer's tests leave open:
 * - a save the server refuses, or one that never reaches it (no signal in
 *   the shed), must keep the vet on the form: leaving would read as "saved";
 * - the form cannot be closed (and so cannot leave) while its save is in
 *   flight, and a save leaves exactly once even after the queues refetch;
 * - a pregnancy that is not on the loaded queue pages (fetched by its id);
 * - Escape, the manager board's tab, and the dashboard's real Record link
 *   (rendered from the dashboard itself, then through the /kidding/new shim);
 * - a loss the server refuses keeps the vet on the loss form;
 * - the way back survives a failed queue load and a stale link's "Clear";
 * - a returnTo the operator may not open, and the Telugu screen.
 *
 * The farm clock is pinned (Date only), so every date below is fixed.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  DashboardOut,
  KiddingListOut,
  KiddingPregnancyListOut,
} from "@/api/generated/models";
import { addDays } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { withReturnTo } from "@/lib/permission-navigation";
import { chooseKiddingAnswers } from "@/test/explicit-choices";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import DashboardPage from "../dashboard/page";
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

// 16 Dec 2026, 11:30 IST.
const NOW = new Date("2026-12-16T06:00:00Z");
const TODAY = "2026-12-16";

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

/** The duty's pregnancy (T-014): bred 151 days ago, a day overdue. */
const DUTY = pregnancy(1, "T-014", 151);
/** Another overdue doe. */
const OTHER = pregnancy(11, "G-011", 158);

/** What the queue endpoint answers; a test may drop the duty's doe from it. */
let queueRows: { overdue: BreedingRecordOut[]; upcoming: BreedingRecordOut[] };
let queueReads: number;
let kiddingPosts: Record<string, unknown>[];
/** The kidding POST's answer; the default saves. */
let kiddingAnswer: () => Response | Promise<Response>;
let abortPosts: Record<string, unknown>[];
let abortAnswer: () => Response;

function savedKidding(): Response {
  return HttpResponse.json(
    {
      id: 900,
      doe_id: DUTY.doe_id,
      date: TODAY,
      breeding_record_id: DUTY.id,
      ease: "NORMAL",
      parity: 1,
      placenta_passed: null,
      mastitis_suspected: false,
      notes: null,
      created_at: "2026-12-16T06:00:00Z",
      kids: [],
      doe_tag: DUTY.doe_tag,
    },
    { status: 201 },
  ) as Response;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  nav.set("");
  nav.pushed.length = 0;
  nav.replaced.length = 0;
  queueRows = { overdue: [DUTY, OTHER], upcoming: [] };
  queueReads = 0;
  kiddingPosts = [];
  kiddingAnswer = savedKidding;
  abortPosts = [];
  abortAnswer = () =>
    HttpResponse.json({ ...DUTY, outcome: "ABORTED", loss_date: TODAY }) as Response;
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => {
      queueReads += 1;
      return HttpResponse.json(queues(queueRows.overdue, queueRows.upcoming));
    }),
    http.get("/api/kidding/pregnancies", ({ request }) => {
      const url = new URL(request.url);
      const rows = [DUTY, OTHER];
      const body: KiddingPregnancyListOut = {
        pregnancies: rows,
        total: rows.length,
        limit: Number(url.searchParams.get("limit") ?? 30),
        offset: Number(url.searchParams.get("offset") ?? 0),
      };
      return HttpResponse.json(body);
    }),
    http.get("/api/kidding/pregnancies/:id", ({ params }) => {
      const row = [DUTY, OTHER].find((r) => String(r.id) === params.id);
      return row
        ? HttpResponse.json(row)
        : HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
    }),
    http.post("/api/kidding", async ({ request }) => {
      kiddingPosts.push((await request.json()) as Record<string, unknown>);
      return kiddingAnswer();
    }),
    http.post("/api/breeding/:id/abort", async ({ request }) => {
      abortPosts.push((await request.json()) as Record<string, unknown>);
      return abortAnswer();
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

/** Follow a link the way the app does: the /kidding/new shim forwards its
 * query to /kidding, then the Kidding page renders. */
async function follow(href: string, language: "en" | "te" = "en") {
  const query = href.includes("?") ? href.slice(href.indexOf("?") + 1) : "";
  nav.set(query);
  const before = nav.replaced.length;
  const shim = render(<KiddingNewRedirect />);
  await waitFor(() => expect(nav.replaced).toHaveLength(before + 1));
  shim.unmount();
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
  } else {
    renderWithProviders(<KiddingPage />);
  }
}

/** The tablet DutyCard's own link builder (worker/page.tsx). */
function tabletDutyLink(breedingId = DUTY.id, returnTo = "/worker"): string {
  return withReturnTo(`/kidding/new?breeding_id=${breedingId}`, returnTo);
}

async function fillAndSave(dialog: HTMLElement) {
  const user = userEvent.setup();
  await chooseKiddingAnswers(user, dialog);
  await user.click(within(dialog).getByRole("button", { name: /^(Save|Retry)/ }));
  return user;
}

describe("duties-06 (independent): a kidding that did not save never leaves the form", () => {
  it("keeps the vet on the form when the server refuses the kidding, and leaves once a retry saves", async () => {
    kiddingAnswer = () =>
      HttpResponse.json(
        { detail: "Kidding date is after today" },
        { status: 422 },
      ) as Response;
    await follow(tabletDutyLink());
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = await fillAndSave(dialog);

    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Record kidding" })).toBeInTheDocument();

    // The same form, saved again once the server accepts it.
    kiddingAnswer = savedKidding;
    await user.click(within(dialog).getByRole("button", { name: /^(Save|Retry)/ }));
    await waitFor(() => expect(kiddingPosts).toHaveLength(2));
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  }, 20_000);

  it("keeps the vet on the form when the save never reaches the server (no signal)", async () => {
    kiddingAnswer = () => HttpResponse.error() as Response;
    await follow(tabletDutyLink());
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await fillAndSave(dialog);

    // The client may retry a transport failure once; none of them landed.
    await waitFor(() => expect(kiddingPosts.length).toBeGreaterThanOrEqual(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Record kidding" })).toBeInTheDocument();
  }, 20_000);

  it("cannot be closed while its save is in flight, and leaves once when it lands", async () => {
    let release: (() => void) | undefined;
    const parked = new Promise<void>((resolve) => {
      release = resolve;
    });
    kiddingAnswer = async () => {
      await parked;
      return savedKidding();
    };
    await follow(tabletDutyLink());
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = await fillAndSave(dialog);
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));

    await user.keyboard("{Escape}");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(within(dialog).getByTestId("kidding-record-loss")).toBeDisabled();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Record kidding" })).toBeInTheDocument();

    release?.();
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  }, 20_000);
});

describe("duties-06 (independent): a saved or dismissed duty form goes back once", () => {
  it("goes back exactly once, and the form does not reopen when the queues refetch", async () => {
    await follow(tabletDutyLink());
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    const readsBefore = queueReads;
    // The saved doe leaves the queues, as the server would answer.
    queueRows = { overdue: [OTHER], upcoming: [] };
    await fillAndSave(dialog);

    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    await waitFor(() => expect(queueReads).toBeGreaterThan(readsBefore));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle(100);
    expect(nav.pushed).toEqual(["/worker"]);
    expect(kiddingPosts).toHaveLength(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  }, 20_000);

  it("goes back after saving a pregnancy that is not on the loaded queue pages", async () => {
    queueRows = { overdue: [OTHER], upcoming: [] };
    await follow(tabletDutyLink());
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/T-014/)).toBeInTheDocument();
    await fillAndSave(dialog);

    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(kiddingPosts[0]).toMatchObject({ breeding_record_id: DUTY.id, date: TODAY });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  }, 20_000);

  it("goes back when the duty's form is closed with Escape", async () => {
    await follow(tabletDutyLink());
    await screen.findByRole("dialog", { name: "Record kidding" });
    await userEvent.setup().keyboard("{Escape}");

    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    expect(kiddingPosts).toEqual([]);
  });

  it("goes back to the manager board's own tab and anchor", async () => {
    await follow(tabletDutyLink(DUTY.id, "/tasks?tab=overdue#task-7"));
    expect(await screen.findByRole("link", { name: "Back to tasks" })).toHaveAttribute(
      "href",
      "/tasks?tab=overdue#task-7",
    );
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(nav.pushed).toEqual(["/tasks?tab=overdue#task-7"]));
  });

  it("follows the dashboard's own Record link and comes back to the dashboard", async () => {
    const dashboard: DashboardOut = {
      buckets: [],
      total_active: 0,
      sex_counts: {},
      status_totals: {},
      todays_tasks: [],
      overdue_tasks: [],
      ultrasounds_due: [],
      kiddings_due: [
        {
          id: DUTY.id,
          doe_id: DUTY.doe_id,
          doe_tag: "T-014",
          expected_kidding_date: DUTY.expected_kidding_date ?? TODAY,
        },
      ],
      cull_candidates: [],
      suggestions: [],
      restricted_animals: [],
      recent_weights: [],
      insurance_expiring: [],
      todays_tasks_total: 0,
      overdue_tasks_total: 0,
      ultrasounds_due_total: 0,
      kiddings_due_total: 1,
      cull_candidates_total: 0,
      suggestions_total: 0,
      restricted_animals_total: 0,
      recent_weights_total: 0,
      insurance_expiring_total: 0,
      preview_limit: 20,
      recent_weights_limit: 10,
    };
    server.use(http.get("/api/dashboard", () => HttpResponse.json(dashboard)));
    const board = renderWithProviders(<DashboardPage />);
    const doe = await screen.findByRole("link", { name: "T-014" });
    const row = doe.closest("tr") as HTMLElement;
    const record = within(row).getByRole("link", { name: "Record" });
    const href = record.getAttribute("href") ?? "";
    expect(new URL(href, "https://farm.invalid").searchParams.get("returnTo")).toBe("/dashboard");
    board.unmount();

    await follow(href);
    expect(nav.replaced.at(-1)).toBe("/kidding?breeding_id=1&returnTo=%2Fdashboard");
    expect(await screen.findByRole("link", { name: "Back to dashboard" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    await fillAndSave(dialog);
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    await waitFor(() => expect(nav.pushed).toEqual(["/dashboard"]));
  }, 20_000);

  it("goes back from the Telugu duty form, and names the way back in Telugu", async () => {
    await follow(tabletDutyLink(), "te");
    expect(await screen.findByRole("link", { name: "పనులకు తిరిగి" })).toHaveAttribute(
      "href",
      "/worker",
    );
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByRole("button", { name: translate("te", "kidding.row.recordLoss") }),
    ).toBeInTheDocument();
    await userEvent
      .setup()
      .click(within(dialog).getByRole("button", { name: translate("te", "common.cancel") }));
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });
});

describe("duties-06 (independent): the loss shortcut on the duty's form", () => {
  it("keeps the vet on the loss form when the server refuses the loss", async () => {
    abortAnswer = () =>
      HttpResponse.json(
        { detail: "Loss date is before the service" },
        { status: 422 },
      ) as Response;
    await follow(tabletDutyLink());
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = userEvent.setup();
    await user.click(within(kidding).getByTestId("kidding-record-loss"));
    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(loss).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(await within(loss).findByRole("alert")).toBeInTheDocument();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Record pregnancy loss" })).toBeInTheDocument();
    expect(kiddingPosts).toEqual([]);
  });

  it("goes back once after the loss saves, and the kidding form does not come back", async () => {
    await follow(tabletDutyLink());
    const kidding = await screen.findByRole("dialog", { name: "Record kidding" });
    const user = userEvent.setup();
    await user.click(within(kidding).getByTestId("kidding-record-loss"));
    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(loss).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle(100);
    expect(nav.pushed).toEqual(["/worker"]);
    expect(abortPosts).toHaveLength(1);
    expect(kiddingPosts).toEqual([]);
  });

  it("does not leave for a loss recorded by hand from another doe's overdue row", async () => {
    // The duty's link is stale (its pregnancy is gone), so no form opens; the
    // vet records another doe's loss from her row instead.
    abortAnswer = () =>
      HttpResponse.json({ ...OTHER, outcome: "ABORTED", loss_date: TODAY }) as Response;
    await follow(tabletDutyLink(404));
    await screen.findByRole("button", { name: "Clear link" });
    const table = screen
      .getByText(/^Overdue/)
      .closest("[data-slot='card']")
      ?.querySelector('[class~="md:block"] table') as HTMLElement;
    const row = within(table).getByText("G-011").closest("tr") as HTMLElement;
    const user = userEvent.setup();
    await user.click(within(row).getByRole("button", { name: "Record loss" }));
    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(loss).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute(
      "href",
      "/worker",
    );
  });
});

describe("duties-06 (independent): the way back stays on the page", () => {
  it("shows the back link when the queues fail to load", async () => {
    server.use(
      http.get("/api/kidding", () =>
        HttpResponse.json({ detail: "Service unavailable" }, { status: 503 }),
      ),
    );
    await follow(tabletDutyLink());
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute(
      "href",
      "/worker",
    );
    expect(nav.pushed).toEqual([]);
  });

  it("keeps the back link, and stays put, when a stale duty link is cleared", async () => {
    // The duty's pregnancy no longer exists (recorded or removed elsewhere).
    await follow(tabletDutyLink(404));
    const clear = await screen.findByRole("button", { name: "Clear link" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.setup().click(clear);

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Clear link" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute(
      "href",
      "/worker",
    );
    await settle();
    expect(nav.pushed).toEqual([]);
  });

  it("ignores a returnTo naming a page the operator may not open (the dashboard)", async () => {
    server.use(
      permissionsHandler([
        "kidding.view",
        "kidding.manage",
        "breeding.view",
        "breeding.manage",
        "tasks.view",
      ]),
    );
    await follow(tabletDutyLink(DUTY.id, "/dashboard"));
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    // Without a way back there is nothing to leave for: no loss shortcut either.
    expect(within(dialog).queryByTestId("kidding-record-loss")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
  });

  it.each([
    ["a javascript: URL", "javascript:alert(1)"],
    ["a data: URL", "data:text/html,hi"],
    ["a dot-segment escape", "/worker/../team"],
  ])("ignores %s as returnTo", async (_label, returnTo) => {
    await follow(tabletDutyLink(DUTY.id, returnTo));
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
  });
});
