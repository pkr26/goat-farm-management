/**
 * ui-bug-02 independent verification (round 1): the worker tablet board's
 * load failure (UI-069) and its neighbours.
 *
 * A board that failed must never pass for "no duties", and the change must
 * not leak the other way: a genuinely empty board stays the friendly empty
 * state, a failed background refresh keeps the cached duties (with the stale
 * warning, not the full error state), a Retry that fails again stays an
 * error, and an offline tablet still reads as a failure.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const TODAY = "2026-11-27";

function duty(id: number, title: string) {
  return {
    id,
    title,
    due_date: TODAY,
    category: "OTHER",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: false,
    action_url: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    rejected_by_id: null,
    rejected_at: null,
    skip_reason: null,
    skipped_by_id: null,
    skipped_at: null,
    created_at: "2026-11-27T01:00:00Z",
    updated_at: "2026-11-27T01:00:00Z",
    title_key: null,
    title_args: {},
  };
}

function board(today: ReturnType<typeof duty>[]) {
  return {
    today,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    totals: { today: today.length, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
  };
}

let reads = 0;
let online = true;

beforeEach(() => {
  reads = 0;
  online = true;
  window.localStorage.clear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** "fail": the server answers 503; "drop": the request never reaches it. */
function serveBoard(responses: Array<"fail" | "drop" | ReturnType<typeof board>>) {
  server.use(
    http.get("/api/tasks", () => {
      const next = responses[Math.min(reads, responses.length - 1)];
      reads += 1;
      if (next === "drop") return HttpResponse.error();
      return next === "fail"
        ? HttpResponse.json({ detail: "board unavailable" }, { status: 503 })
        : HttpResponse.json(next);
    }),
  );
}

function errorStates(): Element[] {
  return Array.from(document.querySelectorAll('[role="alert"][data-tone="error"]'));
}

describe("worker board failure vs empty vs stale (ui-bug-02 independent)", () => {
  it("shows a board that loaded empty as the friendly empty state, with no alert", async () => {
    serveBoard([board([])]);
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    expect(await screen.findByText("No duties right now")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(errorStates()).toHaveLength(0);
    expect(screen.queryByText("Duties could not load")).not.toBeInTheDocument();
  });

  it("keeps the cached duties and the stale warning when only a background refresh fails", async () => {
    serveBoard([board([duty(1, "Feed the bucks")]), "fail"]);
    const client = createTestQueryClient();
    renderWithProviders(<WorkerBoardPage />, client);
    expect(await screen.findByText("Feed the bucks")).toBeInTheDocument();

    await act(async () => {
      await client.refetchQueries();
    });

    const warning = await screen.findByRole("alert");
    expect(warning).toHaveTextContent("Could not refresh duties.");
    // The full failure state replaces the board; it must not appear while
    // the last good duties are still on screen.
    expect(errorStates()).toHaveLength(0);
    expect(screen.queryByText("Duties could not load")).not.toBeInTheDocument();
    expect(screen.getByText("Feed the bucks")).toBeInTheDocument();
    expect(screen.getByTestId("complete-1")).toBeEnabled();
  });

  it("stays an error, never 'no duties', when Retry fails again, and recovers to the duties", async () => {
    serveBoard(["fail", "fail", board([duty(2, "Clean water trough")])]);
    const user = userEvent.setup();
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const first = await screen.findByRole("alert");
    expect(first).toHaveAttribute("data-tone", "error");
    expect(first).toHaveTextContent("Duties could not load");
    await user.click(within(first).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads).toBe(2));

    const second = await screen.findByRole("alert");
    expect(second).toHaveTextContent("Duties could not load");
    expect(screen.queryByText("No duties right now")).not.toBeInTheDocument();

    await user.click(within(second).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Clean water trough")).toBeInTheDocument();
    expect(errorStates()).toHaveLength(0);
  });

  it("gives the tablet's large Retry, at least 44 px, and exactly one Retry", async () => {
    serveBoard(["fail"]);
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    const retries = within(alert).getAllByRole("button");
    expect(retries).toHaveLength(1);
    // h-14 is 56 px; it must not be shrunk back to the default h-11 or lower.
    expect(retries[0].className.split(/\s+/)).toContain("h-14");
    expect(retries[0].className.split(/\s+/)).not.toContain("h-9");
  });

  it("still reads as a failure with the no-signal icon when the tablet is offline", async () => {
    online = false;
    serveBoard(["fail"]);
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("This is not an empty list. Check the signal and tap Retry.");
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();
    expect(screen.queryByText("No duties right now")).not.toBeInTheDocument();
  });

  it("tells a Telugu worker the duties did not load and to press the Retry it shows", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    // ui-bug-02-fu R1: "check the signal" is for a request that never reached
    // the server; a 503 now says the server answered with an error.
    serveBoard(["drop"]);
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("పనులు లోడ్ కాలేదు")).toBeInTheDocument();
    expect(
      within(alert).getByText("ఇది ఖాళీ జాబితా కాదు. సిగ్నల్ చూసి మళ్ళీ ప్రయత్నించు నొక్కండి."),
    ).toBeInTheDocument();
    // The copy names the button by its exact Telugu label.
    const retry = within(alert).getByRole("button");
    expect(retry).toHaveTextContent("మళ్ళీ ప్రయత్నించు");
    expect(alert.textContent ?? "").not.toMatch(/[A-Za-z]{3,}/);
  });
});
