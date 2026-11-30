/**
 * ui-bug-02 independent verification (round 2): the worker tablet board with
 * the REAL app toaster and toast wrapper.
 *
 * Error toasts now stay until closed, and the wrapper folds a repeat of the
 * same failure into the toast that is already open. On the board a worker
 * taps through several duties in a row. Each refused duty must be what the
 * worker sees after the tap, even when an earlier duty was refused for the
 * same reason and a later one has just been confirmed: before this change
 * every refusal opened a new toast at the front of sonner's stack.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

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

const TODAY = new Date().toISOString().slice(0, 10);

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

beforeAll(() => {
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

beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
  );
});

afterEach(async () => {
  toast.dismiss();
  // Let sonner's dismiss frames and its 200 ms exit run on real timers.
  await new Promise((resolve) => setTimeout(resolve, 400));
  setCurrentFarmId(null);
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function frontToast(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-sonner-toast][data-front="true"]');
}

describe("worker board refusals with the real toaster (ui-bug-02 independent, round 2)", () => {
  it("shows the third duty's refusal, not the second duty's 'Marked done.', right after the tap", async () => {
    const duties = [duty(1, "Feed the bucks"), duty(2, "Clean water trough"), duty(3, "Check kid pen")];
    const posts: number[] = [];
    server.use(
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: duties,
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          totals: { today: duties.length, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
        }),
      ),
      http.post("/api/tasks/:id/complete", ({ params }) => {
        const id = Number(params.id);
        posts.push(id);
        // Another worker already closed duties 1 and 3 on their phone.
        return id === 2
          ? HttpResponse.json({ ...duty(2, "Clean water trough"), status: "DONE" })
          : HttpResponse.json({ detail: "Task is not pending" }, { status: 409 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <WorkerBoardPage />
        <Toaster />
      </>,
      createTestQueryClient(),
    );

    // Duty 1 is refused; the worker leaves the error open and carries on.
    await user.click(await screen.findByTestId("complete-1"));
    await waitFor(() => expect(frontToast()).toHaveTextContent("This duty is already closed."));

    // Duty 2 is confirmed: "Marked done." goes on top.
    await user.click(screen.getByTestId("complete-2"));
    await waitFor(() => expect(frontToast()).toHaveTextContent("Marked done."));

    // Duty 3 is refused for the same reason within the confirmation's 4 s.
    await user.click(screen.getByTestId("complete-3"));
    await waitFor(() => expect(posts).toEqual([1, 2, 3]));
    // The refusal reaches the toaster on a timer; give it a moment.
    await new Promise((resolve) => setTimeout(resolve, 300));

    // What the worker sees in front right after tapping duty 3.
    const front = frontToast();
    expect(front).toHaveAttribute("data-type", "error");
    expect(front).toHaveTextContent("This duty is already closed.");
  });
});
