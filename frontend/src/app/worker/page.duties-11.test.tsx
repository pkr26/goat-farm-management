/**
 * duties-11 (fe-worker-offline-9): a Done or Skip tapped on the duty board is
 * saved with the duty's title as the card showed it (in the tablet's
 * language), its due date and the animal's tag, marked as saved on the board.
 * The label stays on the tablet for its receipts; the request the server
 * receives is the path, the body and the key, as before.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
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

const SCOPES = { actorScope: "7", farmScope: "3" };

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title: `Duty title ${id}`, title_key: null, title_args: {}, due_date: today(), status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, animal_tag: null,
    ...overrides,
  };
}

/** A generated duty about one doe, titled by its key in the tablet's language. */
const MOVE_TO_RESTING = duty(21, {
  title: "Move D-204 to RESTING after postpartum recovery",
  title_key: "move_to_resting",
  title_args: { tag: "D-204", bucket: "RESTING" },
  category: "BUCKET_MOVE",
  auto_generated: true,
  animal_id: 204,
  animal_tag: "D-204",
  due_date: "2026-12-01",
});
const LIMP = duty(22, { title: "Check the limp", animal_id: 12, animal_tag: "G-12" });

let board: TaskOut[];
let posts: Array<{ path: string; body: string; headers: string }>;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  board = [MOVE_TO_RESTING, LIMP];
  posts = [];
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({
      access_token: "worker-test-token",
      user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    })),
    http.get("/api/auth/farms", () => HttpResponse.json([
      { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
    ])),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [], overdue: board, upcoming: [], awaiting: [], completed: [],
      today_total: 0, today_offset: 0, overdue_total: board.length, overdue_offset: 0,
    })),
    http.post("/api/tasks/:id/:kind", async ({ params, request }) => {
      posts.push({
        path: new URL(request.url).pathname,
        body: await request.text(),
        headers: JSON.stringify([...request.headers.entries()]),
      });
      const id = Number(params.id);
      board = board.filter((task) => task.id !== id);
      return HttpResponse.json({ ...duty(id), status: params.kind === "skip" ? "SKIPPED" : "DONE" });
    }),
  );
});

afterEach(() => {
  window.dispatchEvent(new Event("online"));
  setCurrentFarmId(null);
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

async function renderBoard(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    language === "te" ? <LanguageProvider><WorkerBoardPage /></LanguageProvider> : <WorkerBoardPage />,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

/** The title line of a duty card, as the worker read it. */
async function cardTitle(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  return within(card).getAllByText(/\S/)[0]!.textContent ?? "";
}

async function savedFor(path: string) {
  let record: Awaited<ReturnType<typeof readWorkerOutbox>>[number] | undefined;
  await waitFor(async () => {
    record = (await readWorkerOutbox(SCOPES)).find((item) => item.path === path);
    expect(record, path).toBeDefined();
  });
  return record!;
}

describe("duties-11: the board saves each action with its label", () => {
  it("a Done keeps the title the card showed in Telugu, the due date and the tag; the server gets no label", async () => {
    const user = userEvent.setup();
    await renderBoard("te");
    const shown = await cardTitle(21);
    // The card shows the Telugu title, not the payload's English one.
    expect(shown).not.toBe(MOVE_TO_RESTING.title);
    expect(shown).toContain("D-204");

    await user.click(screen.getByTestId("complete-21"));

    const saved = await savedFor("/api/tasks/21/complete");
    expect(saved).toMatchObject({
      origin: "board",
      display: { title: shown, dueDate: "2026-12-01", animalTag: "D-204" },
    });
    await waitFor(() => expect(posts.map((post) => post.path)).toContain("/api/tasks/21/complete"));
    for (const post of posts) {
      for (const text of [shown, "D-204", "2026-12-01", "board"]) {
        expect(post.body, text).not.toContain(text);
        expect(post.headers, text).not.toContain(text);
      }
    }
  });

  it("a Skip keeps the title and the tag of a hand-written duty; its request carries only the skip reason and its tap time", async () => {
    const user = userEvent.setup();
    await renderBoard("en");
    expect(await cardTitle(22)).toBe("Check the limp");

    await user.click(screen.getByTestId("skip-22"));

    const saved = await savedFor("/api/tasks/22/skip");
    expect(saved).toMatchObject({
      origin: "board",
      display: { title: "Check the limp", dueDate: today(), animalTag: "G-12" },
    });
    await waitFor(() => expect(posts.map((post) => post.path)).toContain("/api/tasks/22/skip"));
    const skip = posts.find((post) => post.path === "/api/tasks/22/skip")!;
    // duties-02: and the moment of the tap.
    expect(JSON.parse(skip.body)).toEqual({ reason: "Skipped on the tablet", performed_at: expect.any(String) });
    expect(skip.headers).not.toContain("Check the limp");
  });
});
