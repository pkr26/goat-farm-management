/**
 * duties-09 (fe-worker-offline-7) in the worker shell: the board's refresh
 * follows the outbox's drain. The shell refreshes the duty board (the
 * ['/api/tasks'] queries) after a run whose drain sent or refused a saved
 * duty, and after the run a reconnect started, never on an idle poll; and it
 * hands this worker's saved duties to the board through WorkerOutboxContext,
 * so each card can show its own saved state.
 */

import { act, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import type { OutboxRun, OutboxTrigger, WorkerOperation } from "@/lib/worker-outbox";
import { useWorkerOutboxRecords } from "@/lib/worker-outbox-context";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";

const { outbox, startWorkersMock } = vi.hoisted(() => ({
  outbox: {
    onChange: null as ((records: WorkerOperation[], run?: OutboxRun) => void) | null,
    onError: null as ((trigger?: OutboxTrigger) => void) | null,
  },
  startWorkersMock: vi.fn(),
}));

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
    signOut: vi.fn(() => Promise.resolve()),
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: () => [],
  }),
}));

vi.mock("@/lib/worker-outbox", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  startWorkerOutbox: startWorkersMock,
}));

function record(id: string, task: number, state: WorkerOperation["state"]): WorkerOperation {
  return {
    id, path: `/api/tasks/${task}/complete`, method: "POST", body: null, idempotencyKey: `key-${id}`,
    queuedAt: Date.now(), state, actorScope: "7", farmScope: "3",
  };
}

const drain = (replayed: number, rejected: number) => ({ replayed, rejected, remaining: 0 });

beforeEach(() => {
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  outbox.onChange = null;
  outbox.onError = null;
  startWorkersMock.mockReset().mockImplementation((
    _getScope: unknown,
    onChange: (records: WorkerOperation[], run?: OutboxRun) => void,
    onError: (trigger?: OutboxTrigger) => void,
  ) => {
    outbox.onChange = onChange;
    outbox.onError = onError;
    return vi.fn();
  });
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
  );
});

/** What the board sees of the shell's saved duties. */
function OutboxProbe() {
  const records = useWorkerOutboxRecords();
  return (
    <p data-testid="outbox-probe">
      {records.map((item) => `${item.path.match(/\/tasks\/(\d+)/)?.[1]}:${item.state}`).join(",")}
    </p>
  );
}

async function renderShell() {
  const client = createTestQueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  renderWithProviders(<WorkerShell><OutboxProbe /></WorkerShell>, client);
  await screen.findByTestId("end-shift");
  expect(outbox.onChange).toBeTypeOf("function");
  return invalidate;
}

/** The shell's invalidations of the duty board's queries. */
function boardInvalidations(invalidate: { mock: { calls: unknown[][] } }): number {
  return invalidate.mock.calls.filter(([filters]) => {
    const key = (filters as { queryKey?: unknown } | undefined)?.queryKey;
    return Array.isArray(key) && key[0] === "/api/tasks";
  }).length;
}

async function report(records: WorkerOperation[], run?: OutboxRun) {
  await act(async () => { outbox.onChange?.(records, run); });
}

describe("the shell refreshes the duty board after the outbox drains (duties-09)", () => {
  it("refreshes the board after a drain that sent a saved duty", async () => {
    const invalidate = await renderShell();
    await report([record("a", 11, "sent")], { trigger: "change", drain: drain(1, 0) });
    expect(boardInvalidations(invalidate)).toBe(1);
  });

  it("refreshes the board after a drain the server refused", async () => {
    const invalidate = await renderShell();
    await report([record("a", 11, "review")], { trigger: "focus", drain: drain(0, 1) });
    expect(boardInvalidations(invalidate)).toBe(1);
  });

  it("refreshes the board after the reconnect's run, even when it sent nothing", async () => {
    const invalidate = await renderShell();
    await report([], { trigger: "online", drain: drain(0, 0) });
    await report([], { trigger: "online", drain: null });
    expect(boardInvalidations(invalidate)).toBe(2);
  });

  it("refreshes the board when the reconnect's run failed, so the board is not left unrefreshed", async () => {
    const invalidate = await renderShell();
    await act(async () => { outbox.onError?.("online"); });
    expect(boardInvalidations(invalidate)).toBe(1);
    await act(async () => { outbox.onError?.("poll"); });
    expect(boardInvalidations(invalidate)).toBe(1);
  });

  it("never refreshes the board on idle polls or a run that changed nothing", async () => {
    const invalidate = await renderShell();
    await report([record("a", 11, "pending")], { trigger: "poll", drain: drain(0, 0) });
    await report([record("a", 11, "pending")], { trigger: "poll", drain: null });
    await report([record("a", 11, "pending")], { trigger: "mount", drain: drain(0, 0) });
    await report([record("a", 11, "pending")], { trigger: "change", drain: drain(0, 0) });
    await report([record("a", 11, "pending")], { trigger: "focus", drain: null });
    // A caller that reports no run at all (an older outbox) changes nothing.
    await report([record("a", 11, "pending")]);
    expect(boardInvalidations(invalidate)).toBe(0);
  });
});

describe("the shell hands the board this worker's saved duties (duties-09)", () => {
  it("publishes the records of every run to the board through WorkerOutboxContext", async () => {
    await renderShell();
    expect(screen.getByTestId("outbox-probe")).toHaveTextContent(/^$/);

    await report([record("a", 11, "pending"), record("b", 12, "review")], { trigger: "poll", drain: null });
    expect(screen.getByTestId("outbox-probe")).toHaveTextContent("11:pending,12:review");

    await report([record("a", 11, "sent"), record("b", 12, "review")], { trigger: "change", drain: drain(1, 0) });
    expect(screen.getByTestId("outbox-probe")).toHaveTextContent("11:sent,12:review");
  });

  it("gives the board no saved duties once the tablet could not read them", async () => {
    await renderShell();
    await report([record("a", 11, "pending")], { trigger: "poll", drain: null });
    await act(async () => { outbox.onError?.("poll"); });
    expect(screen.getByTestId("outbox-probe")).toHaveTextContent(/^$/);
  });
});
