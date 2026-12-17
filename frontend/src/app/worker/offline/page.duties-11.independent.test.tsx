/**
 * duties-11 independent tests (fe-worker-offline-9) on the offline page: a
 * Done or Skip recorded with no server session keeps, on the tablet, the
 * duty's title and due date exactly as this page showed them, so the worker
 * who signs in later can tell what each draft is before confirming it. The
 * request it will send is the action alone (since duties-02 with the moment it
 * was recorded here), and nothing else from the saved shift (other duties,
 * the verifier's note, the worker's and farm's names) is stored with it.
 */

import { act, render, screen, waitFor, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { saveOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox, type WorkerOperation } from "@/lib/worker-outbox";
import { workerReceiptLabel } from "@/lib/worker-receipts";

import OfflineWorkerPage from "./page";

const { replace, auth, toastInfo, toastError } = vi.hoisted(() => ({
  replace: vi.fn(),
  auth: { user: null as { id: number } | null, loading: false },
  toastInfo: vi.fn(),
  toastError: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => auth }));
vi.mock("@/lib/toast", () => ({ toast: { info: toastInfo, error: toastError } }));

const SCOPES = { actorScope: "7", farmScope: "3" };
const NOTE = "Trough still dirty – scrub and refill";
const TELUGU_SPRAY = "క్వారంటైన్ షెడ్‌లో పేల మందు పిచికారీ చేయండి";

const shift = {
  ...SCOPES, workerName: "Lakshmi", farmName: "East Farm",
  tasks: [
    { id: 41, title: "Clean water troughs", dueDate: "2026-12-16", canComplete: true, canSkip: true, sentBackNote: NOTE },
    { id: 42, title: TELUGU_SPRAY, dueDate: "2026-12-15", canComplete: true, canSkip: true },
    { id: 43, title: "Sweep the kidding pen", dueDate: "not a date", canComplete: true, canSkip: false },
  ],
};

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  sessionStorage.clear(); localStorage.clear();
  replace.mockReset(); toastInfo.mockReset(); toastError.mockReset();
  auth.user = null; auth.loading = false;
  setAccessToken("worker-session", 7); setCurrentFarmId("3");
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.lang = "en";
});

async function openOfflinePage(language: "en" | "te" = "en") {
  await saveOfflineShift(shift); setAccessToken(null); setCurrentFarmId(null);
  localStorage.setItem("herdly.language", language);
  render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
  await screen.findByTestId("offline-duty-41");
}

async function tap(testId: string): Promise<void> {
  const before = toastInfo.mock.calls.length;
  await act(async () => { screen.getByTestId(testId).click(); });
  await waitFor(() => expect(toastInfo.mock.calls.length).toBe(before + 1));
}

async function draftFor(path: string): Promise<WorkerOperation> {
  const record = (await readWorkerOutbox(SCOPES)).find((item) => item.path === path);
  expect(record, path).toBeDefined();
  return record!;
}

/** The title a duty's card on this page shows. */
const shownTitle = (id: number) =>
  within(screen.getByTestId(`offline-duty-${id}`)).getByRole("heading").textContent ?? "";

it("each draft keeps the title and due date its own card showed, and its request is the action and when it was recorded", async () => {
  await openOfflinePage();
  const before = Date.now();
  await tap("offline-complete-41");
  await tap("offline-skip-42");
  const after = Date.now();

  const done = await draftFor("/api/tasks/41/complete");
  const skip = await draftFor("/api/tasks/42/skip");
  expect(done.display).toEqual({ title: shownTitle(41), dueDate: "2026-12-16" });
  expect(skip.display).toEqual({ title: shownTitle(42), dueDate: "2026-12-15" });
  expect(skip.display?.title).toBe(TELUGU_SPRAY);
  // The requests are the action, a Skip's reason and (duties-02) the moment
  // each was recorded on this page, nothing else.
  const doneBody = JSON.parse(done.body!) as { performed_at: string };
  const skipBody = JSON.parse(skip.body!) as { reason: string; performed_at: string };
  expect(doneBody).toEqual({ performed_at: expect.any(String) });
  expect(skipBody).toEqual({ reason: en["worker.skipReason"], performed_at: expect.any(String) });
  for (const recorded of [doneBody.performed_at, skipBody.performed_at]) {
    expect(Date.parse(recorded)).toBeGreaterThanOrEqual(before);
    expect(Date.parse(recorded)).toBeLessThanOrEqual(after);
  }
  for (const record of [done, skip]) {
    expect(record).toMatchObject({ ...SCOPES, state: "review", reason: "offline-untrusted", origin: "offline-draft" });
    expect(workerReceiptLabel(record).offlineDraft).toBe(true);
  }
  expect(workerReceiptLabel(done).kind).toBe("complete");
  expect(workerReceiptLabel(skip).kind).toBe("skip");
  // The page still says each one waits for review.
  expect(within(screen.getByTestId("offline-duty-41")).getByRole("status")).toHaveTextContent(en["worker.receipts.review"]);
  expect(toastError).not.toHaveBeenCalled();
});

it("a sent-back duty's draft keeps its title, not the verifier's note, and no draft holds another duty or the shift's names", async () => {
  await openOfflinePage();
  await tap("offline-complete-41");
  await tap("offline-complete-43");

  const records = await readWorkerOutbox(SCOPES);
  expect(records).toHaveLength(2);
  const text = JSON.stringify(records);
  for (const leaked of [NOTE, TELUGU_SPRAY, "Lakshmi", "East Farm", "canComplete", "sentBackNote", "workerName"]) {
    expect(text, leaked).not.toContain(leaked);
  }
});

it("a due date the saved shift holds in another shape is left out; the draft is still saved with its title", async () => {
  await openOfflinePage();
  await tap("offline-complete-43");

  const draft = await draftFor("/api/tasks/43/complete");
  expect(draft.display).toEqual({ title: "Sweep the kidding pen" });
  expect(workerReceiptLabel(draft)).toMatchObject({ title: "Sweep the kidding pen", dueDate: null, offlineDraft: true });
});

it("in Telugu, a Skip keeps the duty's title and the Telugu skip reason, and the page's own words are unchanged", async () => {
  await openOfflinePage("te");
  await tap("offline-skip-42");

  const skip = await draftFor("/api/tasks/42/skip");
  expect(skip.display).toEqual({ title: TELUGU_SPRAY, dueDate: "2026-12-15" });
  expect(JSON.parse(skip.body!)).toEqual({ reason: te["worker.skipReason"], performed_at: expect.any(String) });
  expect(toastInfo).toHaveBeenCalledWith(te["worker.offlineDraftSaved"]);
});
