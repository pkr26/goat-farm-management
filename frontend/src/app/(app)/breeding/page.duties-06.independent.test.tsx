/**
 * duties-06, independent tester (round 1): the Breeding page goes back where
 * a pregnancy-scan duty link came from (fe-livestock-3, product-ux-gaps-2,
 * UI-030).
 *
 * Aimed at what the implementer's tests leave open:
 * - a scan the server refuses, or one that never reaches it, keeps the vet
 *   on the form (leaving would read as "saved");
 * - the form cannot be closed while its save is in flight;
 * - every answer leaves once: Pregnant (with a kid count) and Not sure (a
 *   check planned again), and a Not sure the form itself refuses leaves
 *   nothing and stays;
 * - a service that is not on the loaded register page (fetched by its id);
 * - the dashboard's own "Record result" link, through the ultrasound shim;
 * - the page's other dialogs (a loss, Add breeding, Bought pregnant) never
 *   leave, even while a way back is on the page;
 * - the way back survives a failed register load and a stale link's "Clear";
 * - the Telugu screen.
 *
 * The farm clock is pinned (Date only), so every date below is fixed.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, DashboardOut, TaskOut } from "@/api/generated/models";
import { addDays } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { withReturnTo } from "@/lib/permission-navigation";
import { RECHECK_DEFAULT_DAYS } from "@/lib/pregnancy-recheck";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import DashboardPage from "../dashboard/page";
import BreedingUltrasoundRedirect from "./[id]/ultrasound/page";
import BreedingPage from "./page";

const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    id: "5",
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
  usePathname: () => "/breeding",
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        nav.subscribe,
        () => nav.search,
        () => nav.search,
      ),
    ),
  useParams: () => ({ id: nav.id }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

function record(
  id: number,
  bred: string,
  overrides: Partial<BreedingRecordOut> = {},
): BreedingRecordOut {
  return {
    id,
    doe_id: id + 100,
    buck_id: 900,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: `G-${id}`,
    buck_tag: "G-900",
    ...overrides,
  };
}

/** The duty's service, 40 days ago: its day-32 check is due. */
const DUTY = record(5, addDays(TODAY, -40));
/** Another service waiting for its scan. */
const OTHER = record(6, addDays(TODAY, -41));
/** A confirmed pregnancy: its row offers Record loss. */
const CONFIRMED = record(7, addDays(TODAY, -60), {
  ultrasound_done: true,
  ultrasound_result_date: addDays(TODAY, -28),
  pregnant: true,
  kid_count_detected: 1,
  outcome: "CONFIRMED_PREGNANT",
  expected_kidding_date: addDays(TODAY, 90),
});
/** Served 20 days ago: its first planned check is 12 days away. */
const EARLY = record(8, addDays(TODAY, -20));
/** Not on the loaded register page: the page fetches it by id. */
const OFF_PAGE = record(9, addDays(TODAY, -38));

let registerRows: BreedingRecordOut[];
let registerReads: number;
let scanPosts: { recordId: string; body: Record<string, unknown> }[];
let scanAnswer: (recordId: string, body: Record<string, unknown>) => Response | Promise<Response>;
let abortPosts: string[];

function scanSaved(recordId: string, body: Record<string, unknown>): Response {
  const source = [DUTY, OTHER, EARLY, OFF_PAGE].find((r) => String(r.id) === recordId) ?? DUTY;
  if (body.result === "INCONCLUSIVE") {
    return HttpResponse.json({ ...source, ultrasound_date: body.recheck_on }) as Response;
  }
  return HttpResponse.json({
    ...source,
    ultrasound_done: true,
    ultrasound_result_date: body.date,
    outcome: body.result === "PREGNANT" ? "CONFIRMED_PREGNANT" : "FAILED",
  }) as Response;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  nav.set("");
  nav.id = "5";
  nav.pushed.length = 0;
  nav.replaced.length = 0;
  registerRows = [DUTY, OTHER, CONFIRMED, EARLY];
  registerReads = 0;
  scanPosts = [];
  scanAnswer = scanSaved;
  abortPosts = [];
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/breeding", () => {
      registerReads += 1;
      return HttpResponse.json({
        records: registerRows,
        candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
        total: registerRows.length,
        limit: 50,
        offset: 0,
      });
    }),
    http.get("/api/breeding/candidates", () =>
      HttpResponse.json({ candidates: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.get("/api/breeding/:recordId", ({ params }) => {
      const row = [DUTY, OTHER, CONFIRMED, EARLY, OFF_PAGE].find(
        (r) => String(r.id) === params.recordId,
      );
      return row
        ? HttpResponse.json(row)
        : HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
    }),
    http.post("/api/breeding/:recordId/ultrasound", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      scanPosts.push({ recordId: String(params.recordId), body });
      return scanAnswer(String(params.recordId), body);
    }),
    http.post("/api/breeding/:recordId/abort", async ({ params, request }) => {
      abortPosts.push(String(params.recordId));
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ ...CONFIRMED, outcome: "ABORTED", loss_date: body.loss_date });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

/** Follow a /breeding/{id}/ultrasound link the way the app does: the shim
 * forwards its query to /breeding, then the Breeding page renders. */
async function follow(href: string, language: "en" | "te" = "en") {
  const url = new URL(href, "https://farm.invalid");
  const match = /^\/breeding\/(\d+)\/ultrasound$/.exec(url.pathname);
  expect(match).not.toBeNull();
  nav.id = match?.[1] ?? "";
  nav.set(url.search.replace(/^\?/, ""));
  const before = nav.replaced.length;
  const shim = render(<BreedingUltrasoundRedirect />);
  await waitFor(() => expect(nav.replaced).toHaveLength(before + 1));
  shim.unmount();
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
  } else {
    renderWithProviders(<BreedingPage />);
  }
}

/** The tablet DutyCard's own link builder (worker/page.tsx). */
function tabletDutyLink(recordId = DUTY.id, returnTo = "/worker"): string {
  return withReturnTo(`/breeding/${recordId}/ultrasound`, returnTo);
}

async function scanDialog() {
  return screen.findByRole("dialog", { name: "Ultrasound result" });
}

function desktopRow(tag: string): HTMLElement {
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText(tag).closest("tr") as HTMLElement;
}

describe("duties-06 (independent): a scan that did not save never leaves the form", () => {
  it("keeps the vet on the form when the server refuses the scan, and leaves once a retry saves", async () => {
    scanAnswer = () =>
      HttpResponse.json(
        { detail: "Scan date is before the service date" },
        { status: 422 },
      ) as Response;
    await follow(tabletDutyLink());
    const dialog = await scanDialog();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Ultrasound result" })).toBeInTheDocument();

    scanAnswer = scanSaved;
    await user.click(within(dialog).getByRole("button", { name: /^(Save|Retry)/ }));
    await waitFor(() => expect(scanPosts).toHaveLength(2));
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });

  it("keeps the vet on the form when the scan never reaches the server (no signal)", async () => {
    scanAnswer = () => HttpResponse.error() as Response;
    await follow(tabletDutyLink());
    const dialog = await scanDialog();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    // The client may retry a transport failure once; none of them landed.
    await waitFor(() => expect(scanPosts.length).toBeGreaterThanOrEqual(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Ultrasound result" })).toBeInTheDocument();
  });

  it("cannot be closed while its save is in flight, and leaves once when it lands", async () => {
    let release: (() => void) | undefined;
    const parked = new Promise<void>((resolve) => {
      release = resolve;
    });
    scanAnswer = async (recordId, body) => {
      await parked;
      return scanSaved(recordId, body);
    };
    await follow(tabletDutyLink());
    const dialog = await scanDialog();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanPosts).toHaveLength(1));

    await user.keyboard("{Escape}");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Ultrasound result" })).toBeInTheDocument();

    release?.();
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });

  it("stays when the form refuses a Not sure before the first planned check (nothing is sent)", async () => {
    await follow(tabletDutyLink(EARLY.id));
    const dialog = await scanDialog();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    expect(await within(dialog).findByText(/^Too early/)).toBeInTheDocument();
    await settle();
    expect(scanPosts).toEqual([]);
    expect(nav.pushed).toEqual([]);
  });
});

describe("duties-06 (independent): every saved answer goes back once", () => {
  it("goes back once after a Not sure plans the next check", async () => {
    await follow(tabletDutyLink());
    const dialog = await scanDialog();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]).toEqual({
      recordId: "5",
      body: { result: "INCONCLUSIVE", date: TODAY, recheck_on: addDays(TODAY, RECHECK_DEFAULT_DAYS) },
    });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle(100);
    // The service is still PENDING (a check is planned again): the form must
    // not reopen for it, and nothing leaves twice.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(nav.pushed).toEqual(["/worker"]);
  });

  it("goes back once after a Pregnant answer with its kid count, even after the register refetches", async () => {
    await follow(tabletDutyLink());
    const dialog = await scanDialog();
    const readsBefore = registerReads;
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]?.body).toEqual({ result: "PREGNANT", date: TODAY, kid_count: 2 });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    await waitFor(() => expect(registerReads).toBeGreaterThan(readsBefore));
    await settle(100);
    expect(nav.pushed).toEqual(["/worker"]);
  });

  it("goes back after saving a service that is not on the loaded register page", async () => {
    await follow(tabletDutyLink(OFF_PAGE.id));
    const dialog = await scanDialog();
    expect(within(dialog).getByText(/G-9/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]?.recordId).toBe("9");
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });

  it("goes back when the duty's scan is closed with Escape", async () => {
    await follow(tabletDutyLink());
    await scanDialog();
    await userEvent.setup().keyboard("{Escape}");
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    expect(scanPosts).toEqual([]);
  });

  it("follows the dashboard's own Record result link and comes back to the dashboard", async () => {
    const scanDuty: TaskOut = {
      id: 44,
      title: "Pregnancy check: G-5",
      title_key: null,
      title_args: {},
      due_date: addDays(TODAY, -8),
      status: "PENDING",
      category: "ULTRASOUND",
      auto_generated: true,
      animal_id: DUTY.doe_id,
      purchase_batch_id: null,
      breeding_record_id: DUTY.id,
      assigned_role_id: null,
      assigned_user_id: null,
      recur_days: null,
      recurring_series_id: null,
      completed_by_id: null,
      completed_at: null,
      verified_by_id: null,
      verified_at: null,
      verification_note: null,
      skipped_by_id: null,
      skipped_at: null,
      skip_reason: null,
      rejected_by_id: null,
      rejected_at: null,
      created_at: "2026-11-01T00:00:00Z",
      created_by_id: null,
      action_url: `/breeding/${DUTY.id}/ultrasound`,
      requires_form: true,
    };
    const dashboard: DashboardOut = {
      buckets: [],
      total_active: 0,
      sex_counts: {},
      status_totals: {},
      todays_tasks: [],
      overdue_tasks: [],
      ultrasounds_due: [scanDuty],
      kiddings_due: [],
      cull_candidates: [],
      suggestions: [],
      restricted_animals: [],
      recent_weights: [],
      insurance_expiring: [],
      todays_tasks_total: 0,
      overdue_tasks_total: 0,
      ultrasounds_due_total: 1,
      kiddings_due_total: 0,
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
    const link = await screen.findByRole("link", { name: "Record result" });
    const href = link.getAttribute("href") ?? "";
    board.unmount();

    await follow(href);
    expect(nav.replaced.at(-1)).toBe("/breeding?returnTo=%2Fdashboard&ultrasound_id=5");
    expect(await screen.findByRole("link", { name: "Back to dashboard" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    const dialog = await scanDialog();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(nav.pushed).toEqual(["/dashboard"]));
  });

  it("goes back from the Telugu scan form, and names the way back in Telugu", async () => {
    await follow(tabletDutyLink(), "te");
    expect(await screen.findByRole("link", { name: "పనులకు తిరిగి" })).toHaveAttribute(
      "href",
      "/worker",
    );
    const dialog = await screen.findByRole("dialog", {
      name: translate("te", "breeding.ultrasound.title"),
    });
    await userEvent
      .setup()
      .click(within(dialog).getByRole("button", { name: translate("te", "common.cancel") }));
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });
});

describe("duties-06 (independent): the page's other dialogs never leave", () => {
  it("records a loss by hand from a confirmed row without leaving, while the way back stays", async () => {
    nav.set("returnTo=%2Fworker");
    renderWithProviders(<BreedingPage />);
    expect(await screen.findByRole("link", { name: "Back to duties" })).toBeInTheDocument();
    await screen.findAllByText("G-7");
    const user = userEvent.setup();
    await user.click(within(desktopRow("G-7")).getByRole("button", { name: "Record loss" }));
    const loss = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(loss).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toEqual(["7"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute("href", "/worker");
  });

  it("closes Add breeding and Bought pregnant without leaving", async () => {
    nav.set("returnTo=%2Fworker");
    renderWithProviders(<BreedingPage />);
    await screen.findByRole("link", { name: "Back to duties" });
    await screen.findAllByText("G-5");
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Add breeding" }));
    const add = await screen.findByRole("dialog", { name: "Add breeding" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(add).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Bought pregnant / off-farm buck" }));
    const bought = await screen.findByRole("dialog");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(bought).not.toBeInTheDocument());

    await settle();
    expect(nav.pushed).toEqual([]);
  });

  it("does not leave for a scan opened by hand while the duty's own service is still loading", async () => {
    // The duty's service is off the register page and its own read is slow:
    // the vet opens another doe's scan meanwhile, saves it, and stays.
    let releaseRead: (() => void) | undefined;
    const parkedRead = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    server.use(
      http.get("/api/breeding/:recordId", async ({ params }) => {
        await parkedRead;
        return params.recordId === String(OFF_PAGE.id)
          ? HttpResponse.json(OFF_PAGE)
          : HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
      }),
    );
    await follow(tabletDutyLink(OFF_PAGE.id));
    await screen.findAllByText("G-6");
    const user = userEvent.setup();
    await user.click(within(desktopRow("G-6")).getByRole("button", { name: "Ultrasound result" }));
    const other = await scanDialog();
    await user.click(within(other).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(other).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]?.recordId).toBe("6");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);

    // The duty's own service then opens, and closing it goes back.
    releaseRead?.();
    const duty = await scanDialog();
    expect(within(duty).getByText(/G-9/)).toBeInTheDocument();
    await user.click(within(duty).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });
});

describe("duties-06 (independent): the way back stays on the page", () => {
  it("shows the back link when the register fails to load", async () => {
    server.use(
      http.get("/api/breeding", () =>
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
    await follow(tabletDutyLink(CONFIRMED.id));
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
    server.use(permissionsHandler(["breeding.view", "breeding.manage", "tasks.view"]));
    await follow(tabletDutyLink(DUTY.id, "/dashboard"));
    const dialog = await scanDialog();
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
  });

  it.each([
    ["a javascript: URL", "javascript:alert(1)"],
    ["an encoded slash", "/worker%2F..%2Fteam"],
    ["a dot-segment escape", "/worker/../team"],
  ])("ignores %s as returnTo", async (_label, returnTo) => {
    await follow(tabletDutyLink(DUTY.id, returnTo));
    const dialog = await scanDialog();
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await settle();
    expect(nav.pushed).toEqual([]);
  });
});
