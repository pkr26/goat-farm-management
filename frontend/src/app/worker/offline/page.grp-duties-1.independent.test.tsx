/**
 * grp-duties-1 (duties-07), independent tester, round 1: the saved shift's
 * offline page shows a duty the verifier sent back with the 'Sent back'
 * badge and the verifier's own words, so a cleaner with no signal still sees
 * what to fix (product-ux-gaps-3).
 *
 * - from the board to the offline page: the note the online board read is the
 *   note the offline page shows, after the signal is lost;
 * - each sent-back duty shows its own note (overdue and today), a fresh duty
 *   none, in English and Telugu, the words exactly as typed;
 * - the sent-back duty can still be redone offline as a draft for the worker
 *   to confirm, and its note stays on screen.
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import { readOfflineShift, saveOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "../page";
import OfflineWorkerPage from "./page";

const { replace, auth } = vi.hoisted(() => ({
  replace: vi.fn(),
  auth: {
    signIn: () => undefined,
    signOut: () => Promise.resolve(),
    user: null as { id: number; email: string; name: string; must_change_password: boolean } | null,
    farmId: 3,
    farms: [{ id: 3, name: "East Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: () => undefined,
    refreshFarms: () => undefined,
    updateUser: () => undefined,
    getFarms: () => [],
  },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker/offline",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => auth,
}));
vi.mock("@/lib/toast", () => ({ toast: { info: vi.fn(), error: vi.fn(), success: vi.fn() } }));

/** 10:00 in Nizamabad (IST) on 16 Dec 2026. */
const NOW = new Date("2026-12-16T04:30:00Z");
const TODAY = "2026-12-16";
const NOTE = "Trough still dirty – scrub and refill";
const OVERDUE_NOTE = "Lime missing near the gate – spread it again";
const SCOPES = { actorScope: "7", farmScope: "3" };

const SHIFT = {
  actorScope: "7", farmScope: "3", workerName: "Lakshmi", farmName: "East Farm",
  tasks: [
    { id: 51, title: "Lime the shed floor", dueDate: "2026-12-14", canComplete: true, canSkip: true, sentBackNote: OVERDUE_NOTE },
    { id: 52, title: "Clean water troughs", dueDate: TODAY, canComplete: true, canSkip: true, sentBackNote: NOTE },
    { id: 53, title: "Sweep the kidding pen", dueDate: TODAY, canComplete: true, canSkip: true },
  ],
};

function cleaningDuty(id: number, title: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id, title, title_key: null, title_args: {}, due_date: TODAY, status: "PENDING",
    category: "CLEANING", auto_generated: false, animal_id: null, purchase_batch_id: null,
    breeding_record_id: null, assigned_role_id: 4, assigned_user_id: 7, recur_days: null,
    recurring_series_id: null, completed_by_id: null, completed_at: null, verified_by_id: null,
    verified_at: null, verification_note: null, skipped_by_id: null, skipped_at: null,
    skip_reason: null, rejected_by_id: null, rejected_at: null, created_at: "2026-12-01T00:30:00Z",
    created_by_id: null, action_url: null, requires_form: false, ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  sessionStorage.clear();
  localStorage.clear();
  replace.mockReset();
  auth.user = null;
  auth.loading = false;
  setAccessToken("worker-session", 7);
  setCurrentFarmId("3");
});

afterEach(() => {
  vi.useRealTimers();
  setCurrentFarmId(null);
  sessionStorage.clear();
  localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

function mountOffline(language: Language) {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
}

/** Saves the shift as the online board would, then loses the session. */
async function saveShiftAndLoseSignal(shift: typeof SHIFT = SHIFT) {
  await saveOfflineShift(shift);
  setAccessToken(null);
  setCurrentFarmId(null);
}

describe("duties-07 on the offline page", () => {
  it.each(["en", "te"] as const)(
    "%s: each sent-back duty shows its own badge and note, a fresh duty none",
    async (language) => {
      await saveShiftAndLoseSignal();
      mountOffline(language);

      const overdue = await screen.findByTestId("offline-duty-51");
      const today = screen.getByTestId("offline-duty-52");
      const fresh = screen.getByTestId("offline-duty-53");
      expect(within(overdue).getByTestId("offline-sent-back-51").textContent).toBe(
        translate(language, "worker.card.sentBackNote", { note: OVERDUE_NOTE }),
      );
      expect(within(today).getByTestId("offline-sent-back-52").textContent).toBe(
        translate(language, "worker.card.sentBackNote", { note: NOTE }),
      );
      expect(within(overdue).getByTestId("offline-sent-back-badge-51")).toHaveTextContent(
        translate(language, "worker.card.sentBack"),
      );
      expect(within(fresh).queryByTestId("offline-sent-back-53")).toBeNull();
      expect(within(fresh).queryByTestId("offline-sent-back-badge-53")).toBeNull();
      expect(fresh).not.toHaveTextContent(translate(language, "worker.card.sentBack"));
      // The sent-back duties can still be redone offline.
      expect(within(overdue).getByTestId("offline-complete-51")).toBeEnabled();
      expect(within(today).getByTestId("offline-complete-52")).toBeEnabled();
    },
  );

  it("shows the verifier's words exactly as typed, markup and placeholders included", async () => {
    const note = "<b>Scrub</b> {note} $& $' and refill";
    await saveShiftAndLoseSignal({
      ...SHIFT,
      tasks: [{ id: 54, title: "Clean water troughs", dueDate: TODAY, canComplete: true, canSkip: true, sentBackNote: note }],
    });
    mountOffline("en");

    const callout = await screen.findByTestId("offline-sent-back-54");
    expect(callout.textContent).toBe(`Sent back: ${note}`);
    expect(callout.querySelector("b")).toBeNull();
  });

  it("a redo saved offline is a draft for the worker to confirm, and the note stays on screen", async () => {
    await saveShiftAndLoseSignal();
    mountOffline("en");

    fireEvent.click(await screen.findByTestId("offline-complete-52"));

    await waitFor(async () => {
      expect(await readWorkerOutbox(SCOPES)).toMatchObject([
        { path: "/api/tasks/52/complete", state: "review", reason: "offline-untrusted" },
      ]);
    });
    const card = screen.getByTestId("offline-duty-52");
    expect(await within(card).findByText(translate("en", "worker.receipts.review"))).toBeInTheDocument();
    expect(within(card).getByTestId("offline-sent-back-52")).toHaveTextContent(`Sent back: ${NOTE}`);
    expect(within(card).queryByTestId("offline-complete-52")).toBeNull();
  });
});

describe("duties-07 from the online board to the offline page", () => {
  it("te: the note the board read is the note the offline page shows once the signal is gone", async () => {
    auth.user = { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false };
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      permissionsHandler(["tasks.view", "tasks.complete"]),
      http.post("/api/auth/refresh", () => HttpResponse.json({
        access_token: "worker-session",
        user: { id: 7, email: "cleaner@farm.in", name: "Lakshmi", must_change_password: false },
      })),
      http.get("/api/auth/farms", () => HttpResponse.json([
        { id: 3, name: "East Farm", location: null, timezone: "Asia/Kolkata", role: null },
      ])),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [
          cleaningDuty(52, "Clean water troughs", {
            verification_note: NOTE, rejected_by_id: 2, rejected_at: "2026-12-16T04:00:00Z",
            completed_by_id: 7, completed_at: "2026-12-16T03:15:00Z",
          }),
          cleaningDuty(53, "Sweep the kidding pen"),
        ],
        overdue: [], upcoming: [], awaiting: [], completed: [],
        today_total: 2, today_offset: 0, overdue_total: 0, overdue_offset: 0,
      })),
    );
    const online = renderWithProviders(
      <LanguageProvider><WorkerBoardPage /></LanguageProvider>,
      createTestQueryClient(),
    );
    expect(await screen.findByTestId("sent-back-52")).toHaveTextContent(`తిరిగి పంపారు: ${NOTE}`);
    await waitFor(async () => expect((await readOfflineShift())?.tasks).toHaveLength(2));
    online.unmount();

    // The signal and the session are gone; the tablet reloads to the saved shift.
    setAccessToken(null);
    setCurrentFarmId(null);
    auth.user = null;
    mountOffline("te");

    const card = await screen.findByTestId("offline-duty-52");
    expect(within(card).getByTestId("offline-sent-back-52").textContent).toBe(`తిరిగి పంపారు: ${NOTE}`);
    expect(within(card).getByTestId("offline-sent-back-badge-52")).toHaveTextContent("తిరిగి పంపారు");
    expect(within(screen.getByTestId("offline-duty-53")).queryByTestId("offline-sent-back-53")).toBeNull();
  });
});
