/**
 * duties-02 (x-time-money-units-4, fe-worker-offline-10) on the offline page: a
 * Done or Skip recorded here, with no server session, is a draft its worker
 * confirms after signing in again, often the next morning. Its body carries
 * the moment it was recorded on this page (`performed_at`), so once confirmed
 * and sent the server dates the work then, not at the confirmation.
 */

import { act, render, screen, waitFor } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { saveOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox, type WorkerOperation } from "@/lib/worker-outbox";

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
/** 17:40 and 17:55 in Nizamabad on 14 Dec 2026, in a shed with no signal. */
const DONE_RECORDED = new Date("2026-12-14T12:10:00.000Z");
const SKIP_RECORDED = new Date("2026-12-14T12:25:00.000Z");

const shift = {
  ...SCOPES, workerName: "Lakshmi", farmName: "East Farm",
  verifiedAt: Date.parse("2026-12-14T00:30:00.000Z"),
  tasks: [
    { id: 41, title: "Wean the kids of D-204", dueDate: "2026-12-14", canComplete: true, canSkip: false },
    { id: 42, title: "Clean the feed bunks", dueDate: "2026-12-14", canComplete: true, canSkip: true },
  ],
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-14T11:00:00.000Z"));
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  sessionStorage.clear(); localStorage.clear();
  replace.mockReset(); toastInfo.mockReset(); toastError.mockReset();
  auth.user = null; auth.loading = false;
  setAccessToken("worker-session", 7); setCurrentFarmId("3");
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.lang = "en";
});

async function openOfflinePage(language: "en" | "te") {
  await saveOfflineShift(shift); setAccessToken(null); setCurrentFarmId(null);
  localStorage.setItem("herdly.language", language);
  render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
  await screen.findByTestId("offline-duty-41");
}

async function recordAt(testId: string, at: Date): Promise<void> {
  vi.setSystemTime(at);
  const before = toastInfo.mock.calls.length;
  await act(async () => { screen.getByTestId(testId).click(); });
  await waitFor(() => expect(toastInfo.mock.calls.length).toBe(before + 1));
}

async function draftFor(path: string): Promise<WorkerOperation> {
  const record = (await readWorkerOutbox(SCOPES)).find((item) => item.path === path);
  expect(record, path).toBeDefined();
  return record!;
}

it.each(["en", "te"] as const)(
  "%s: each draft's body carries the moment it was recorded on this page, a Skip its reason too",
  async (language) => {
    await openOfflinePage(language);

    await recordAt("offline-complete-41", DONE_RECORDED);
    await recordAt("offline-skip-42", SKIP_RECORDED);

    const done = await draftFor("/api/tasks/41/complete");
    const skip = await draftFor("/api/tasks/42/skip");
    expect(done).toMatchObject({ state: "review", reason: "offline-untrusted", origin: "offline-draft" });
    expect(done.body).toBe(JSON.stringify({ performed_at: DONE_RECORDED.toISOString() }));
    expect(JSON.parse(skip.body!)).toEqual({
      reason: (language === "te" ? te : en)["worker.skipReason"],
      performed_at: SKIP_RECORDED.toISOString(),
    });
    // The time is the action's; the label and the shift stay off the wire.
    expect(skip.body).not.toContain("Clean the feed bunks");
    expect(skip.body).not.toContain("Lakshmi");
  },
);
