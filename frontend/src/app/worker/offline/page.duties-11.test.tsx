/**
 * duties-11 (fe-worker-offline-9): a Done or Skip recorded on the offline page
 * is saved with the duty's title and due date from the saved shift, marked as
 * recorded offline, so the worker who signs in later can see what each draft
 * is before confirming it. Only the worker and farm scope is stored with the
 * action, not the saved shift itself.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LanguageProvider } from "@/lib/i18n";
import { saveOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox } from "@/lib/worker-outbox";

import OfflineWorkerPage from "./page";

const { replace, auth, toastInfo } = vi.hoisted(() => ({
  replace: vi.fn(),
  auth: { user: null as { id: number } | null, loading: false },
  toastInfo: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => auth }));
vi.mock("@/lib/toast", () => ({ toast: { info: toastInfo, error: vi.fn() } }));

const SCOPES = { actorScope: "7", farmScope: "3" };
const TELUGU_TITLE = "పిల్ల K-17 కి పాలు మాన్పించి పిల్లల దొడ్డిలోకి మార్చండి";

const shift = {
  ...SCOPES, workerName: "Lakshmi", farmName: "East Farm",
  tasks: [
    { id: 41, title: "Clean water troughs", dueDate: "2026-12-14", canComplete: true, canSkip: true },
    { id: 42, title: TELUGU_TITLE, dueDate: "2026-12-01", canComplete: true, canSkip: true },
  ],
};

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  sessionStorage.clear(); localStorage.clear(); localStorage.setItem("herdly.language", "en");
  replace.mockReset(); toastInfo.mockReset();
  auth.user = null; auth.loading = false;
  setAccessToken("worker-session", 7); setCurrentFarmId("3");
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

async function recordOffline(testId: string) {
  await saveOfflineShift(shift); setAccessToken(null); setCurrentFarmId(null);
  render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
  fireEvent.click(await screen.findByTestId(testId));
  await waitFor(() => expect(toastInfo).toHaveBeenCalledTimes(1));
  const records = await readWorkerOutbox(SCOPES);
  expect(records).toHaveLength(1);
  return records[0]!;
}

it("saves a Done with the saved shift's title and due date, marked as recorded offline", async () => {
  const draft = await recordOffline("offline-complete-41");
  expect(draft).toMatchObject({
    path: "/api/tasks/41/complete", state: "review", reason: "offline-untrusted", origin: "offline-draft",
    display: { title: "Clean water troughs", dueDate: "2026-12-14" },
  });
});

it("saves a Skip with its title, as the shift showed it", async () => {
  const draft = await recordOffline("offline-skip-42");
  expect(draft).toMatchObject({
    path: "/api/tasks/42/skip", state: "review", reason: "offline-untrusted", origin: "offline-draft",
    display: { title: TELUGU_TITLE, dueDate: "2026-12-01" },
  });
  expect(JSON.parse(draft.body!)).toHaveProperty("reason");
});

it("stores the worker and farm with the draft, never the saved shift", async () => {
  const draft = await recordOffline("offline-complete-41");
  expect(draft).toMatchObject(SCOPES);
  for (const key of ["tasks", "workerName", "farmName", "verifiedAt", "expiresAt", "version"]) {
    expect(draft, key).not.toHaveProperty(key);
  }
  // The other duty's title is not stored with this action.
  expect(JSON.stringify(draft)).not.toContain(TELUGU_TITLE);
});
