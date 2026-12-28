/**
 * frontend-04 independent verification (round 1): the worker tablet must tell
 * overlapping quarantine batches apart (fe-i18n-telugu-1).
 *
 * Batch #12 arrived 20 Nov; batches #13 and #14 both arrived 26 Nov. On 29 Nov
 * the board carries #12's day-10 PPR vaccine and the day-4 deworming of both
 * #13 and #14, plus every earlier protocol duty still open as overdue. Each
 * card shows only its title and due date, so the title must name its batch in
 * Telugu (the tablet default) and in English, and the offline shift snapshot
 * a worker falls back to without signal must carry the same names.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import type { TaskOut } from "@/api/generated/models";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import { readOfflineShift } from "@/lib/worker-offline-shift";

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

type Entry = readonly [day: number, key: string, category: TaskOut["category"], english: string];

// quarantine-v2 re-baseline: backend/app/models/helpers.py QUARANTINE_STEPS,
// days 1-11 (the backend's English titles).
const ARRIVAL_INSPECTION: Entry = [
  1,
  "quarantine_arrival_inspection",
  "QUARANTINE",
  "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and teeth of every goat; skin, mouth, lumps, feet; footbath",
];
const REST: Entry = [
  1,
  "quarantine_rest",
  "QUARANTINE",
  "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows",
];
const DEWORM: Entry = [
  4,
  "quarantine_deworm",
  "DEWORMING",
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
];
const LIVER: Entry = [5, "quarantine_liver_tonic", "QUARANTINE", "Days 5–9: liver tonic in water + Vitamin AD3E injection"];
const PPR: Entry = [
  11,
  "quarantine_ppr_vaccine",
  "VACCINE",
  "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
];
/** The two duties whose card shows the catalog's whole instruction, which
 * the backend's 200-character title shortens. */
const SHOWN_IN_FULL: Readonly<Record<string, string>> = {
  quarantine_arrival_inspection: en["taskGen.quarantine_arrival_inspection"],
  quarantine_deworm: en["taskGen.quarantine_deworm"],
};

function dueOn(arrival: string, day: number): string {
  const date = new Date(`${arrival}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + day - 1);
  return date.toISOString().slice(0, 10);
}

/** A quarantine duty exactly as GET /api/tasks?view=worker sends it. */
function duty(id: number, batchId: number, arrival: string, [day, key, category, english]: Entry): TaskOut {
  const due = dueOn(arrival, day);
  return {
    id,
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: due },
    due_date: due,
    status: "PENDING",
    category,
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: batchId,
    breeding_record_id: null,
    assigned_role_id: 4,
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
    created_at: "2026-11-20T00:30:00Z",
    created_by_id: null,
    assigned_role_name: "Vet",
    assigned_user_name: null,
    animal_tag: null,
    needs_verification: false,
    action_url: null,
  } as TaskOut;
}

const B12 = "2026-11-20";
// quarantine-v2 re-baseline: #13 and #14 arrive on 27 Nov, so their day 4 is
// #12's day 11 (30 Nov).
const B13 = "2026-11-27";
const B14 = "2026-11-27";

/** id → batch, for every card on the board. */
const OVERDUE: [TaskOut, number][] = [
  [duty(101, 12, B12, ARRIVAL_INSPECTION), 12],
  [duty(102, 12, B12, REST), 12],
  [duty(103, 12, B12, DEWORM), 12],
  [duty(104, 12, B12, LIVER), 12],
  [duty(111, 13, B13, ARRIVAL_INSPECTION), 13],
  [duty(112, 13, B13, REST), 13],
  [duty(121, 14, B14, ARRIVAL_INSPECTION), 14],
  [duty(122, 14, B14, REST), 14],
];
const TODAY: [TaskOut, number][] = [
  [duty(105, 12, B12, PPR), 12],
  [duty(113, 13, B13, DEWORM), 13],
  [duty(123, 14, B14, DEWORM), 14],
];
const ALL = [...OVERDUE, ...TODAY];

let board: ReturnType<typeof tabs>;

function tabs(overdue: TaskOut[], today: TaskOut[]) {
  return {
    today,
    overdue,
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: today.length,
    today_offset: 0,
    overdue_total: overdue.length,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: 0,
    awaiting_offset: 0,
    active_limit: 200,
    completed_total: 0,
    completed_limit: 50,
    completed_offset: 0,
  };
}

function renderBoard(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function cardTitle(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  return within(card).getAllByText((_, element) => element?.tagName === "P")[0].textContent ?? "";
}

const LABEL = { en: (id: number) => `[Batch #${id}] `, te: (id: number) => `[బ్యాచ్ #${id}] ` };

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  board = tabs(
    OVERDUE.map(([task]) => task),
    TODAY.map(([task]) => task),
  );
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
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => HttpResponse.json(board)),
  );
});

describe("worker board with three overlapping quarantine batches (frontend-04, independent)", () => {
  it("names every card's own batch in Telugu, with no two cards alike", async () => {
    renderBoard("te");
    // Wait for the Telugu catalog before reading titles.
    await waitFor(async () => expect(await cardTitle(105)).toMatch(/^\[బ్యాచ్ #12\] రోజు 11: /));

    const titles = new Map<number, string>();
    for (const [task, batchId] of ALL) {
      const title = await cardTitle(task.id);
      titles.set(task.id, title);
      expect(title.startsWith(LABEL.te(batchId)), `${task.id}: ${title}`).toBe(true);
      expect(title.match(/\[బ్యాచ్ #/g), title).toHaveLength(1);
      expect(title, title).not.toMatch(/Batch|Day \d/);
    }
    expect(new Set(titles.values()).size).toBe(ALL.length);
    // 30 Nov: #13 and #14 are both on the day-4 drench; only the label differs.
    expect(titles.get(113)?.slice(LABEL.te(13).length)).toBe(titles.get(123)?.slice(LABEL.te(14).length));
    expect(titles.get(113)).not.toBe(titles.get(123));
  });

  it("names every card's own batch in English, exactly as the backend titled it", async () => {
    renderBoard("en");
    for (const [task, batchId] of ALL) {
      const full = task.title_key ? SHOWN_IN_FULL[task.title_key] : undefined;
      expect(await cardTitle(task.id)).toBe(full === undefined ? task.title : `[Batch #${batchId}] ${full}`);
    }
  });

  it("keeps the batch names in the offline shift a worker falls back to", async () => {
    renderBoard("te");
    await waitFor(async () => {
      const shift = await readOfflineShift();
      expect(shift?.tasks).toHaveLength(ALL.length);
      for (const [task, batchId] of ALL) {
        const saved = shift?.tasks.find((item) => item.id === task.id);
        expect(saved?.title.startsWith(LABEL.te(batchId)), `${task.id}: ${saved?.title}`).toBe(true);
      }
    });
    const shift = await readOfflineShift();
    expect(new Set(shift?.tasks.map((item) => item.title)).size).toBe(ALL.length);
  });

  it("labels a card whose args predate batch_id from its batch link", async () => {
    // Older payload shape: title_args without batch_id; purchase_batch_id set.
    const legacy = TODAY.map(([task]) => ({ ...task, title_args: { day: task.title_args.day } }));
    board = tabs([], legacy);
    renderBoard("te");
    await waitFor(async () => expect(await cardTitle(105)).toMatch(/^\[బ్యాచ్ #12\] రోజు 11: /));
    expect(await cardTitle(113)).toMatch(/^\[బ్యాచ్ #13\] రోజు 4: /);
    expect(await cardTitle(123)).toMatch(/^\[బ్యాచ్ #14\] రోజు 4: /);
  });

  it("leaves a duty with no batch at all exactly as before", async () => {
    // A manual duty and an animal duty: no batch label may appear.
    const manual = {
      ...duty(201, 12, B12, REST),
      title: "Clean the quarantine shed",
      title_key: null,
      title_args: {},
      purchase_batch_id: null,
      category: "CLEANING",
    } as TaskOut;
    const kidding = {
      ...duty(202, 12, B12, REST),
      title: "Kidding due: G-7",
      title_key: "kidding_due",
      title_args: { tag: "G-7" },
      purchase_batch_id: null,
      animal_id: 9,
      animal_tag: "G-7",
      category: "KIDDING_DUE",
    } as TaskOut;
    board = tabs([], [manual, kidding]);
    renderBoard("en");
    expect(await cardTitle(201)).toBe("Clean the quarantine shed");
    expect(await cardTitle(202)).toBe("Kidding due: G-7");
  });
});
