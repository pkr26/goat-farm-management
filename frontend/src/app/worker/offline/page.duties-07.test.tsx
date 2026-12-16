/**
 * duties-07 (UI-053): the saved shift keeps the verifier's note on a duty
 * that was sent back, and the offline page shows it with the 'Sent back'
 * badge, so a cleaner working with no signal still sees what to fix.
 */

import { render, screen, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LanguageProvider } from "@/lib/i18n";
import { saveOfflineShift } from "@/lib/worker-offline-shift";

import OfflineWorkerPage from "./page";

const { replace, auth } = vi.hoisted(() => ({
  replace: vi.fn(),
  auth: { user: null as { id: number } | null, loading: false },
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => auth }));
vi.mock("@/lib/toast", () => ({ toast: { info: vi.fn(), error: vi.fn() } }));

const NOTE = "Trough still dirty – scrub and refill";

const shift = {
  actorScope: "7", farmScope: "3", workerName: "Lakshmi", farmName: "East Farm",
  tasks: [
    { id: 41, title: "Clean water troughs", dueDate: "2026-12-16", canComplete: true, canSkip: true, sentBackNote: NOTE },
    { id: 42, title: "Sweep the kidding pen", dueDate: "2026-12-16", canComplete: true, canSkip: true },
  ],
};

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  sessionStorage.clear(); localStorage.clear();
  replace.mockReset();
  auth.user = null; auth.loading = false;
  setAccessToken("worker-session", 7); setCurrentFarmId("3");
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.lang = "en";
});

function mount(language: "en" | "te") {
  localStorage.setItem("herdly.language", language);
  return render(<LanguageProvider><OfflineWorkerPage /></LanguageProvider>);
}

it("shows the verifier's note and the badge on a sent-back duty in the saved shift", async () => {
  await saveOfflineShift(shift); setAccessToken(null); setCurrentFarmId(null);
  mount("en");

  const sentBack = await screen.findByTestId("offline-duty-41");
  expect(within(sentBack).getByTestId("offline-sent-back-41")).toHaveTextContent(`Sent back: ${NOTE}`);
  expect(within(sentBack).getByTestId("offline-sent-back-badge-41")).toHaveTextContent("Sent back");
  // The duty can still be redone offline, as a draft for the worker to confirm.
  expect(within(sentBack).getByTestId("offline-complete-41")).toBeEnabled();

  const fresh = screen.getByTestId("offline-duty-42");
  expect(within(fresh).queryByTestId("offline-sent-back-42")).toBeNull();
  expect(fresh).not.toHaveTextContent("Sent back");
});

it("shows the note in Telugu words around the verifier's own text", async () => {
  await saveOfflineShift(shift); setAccessToken(null); setCurrentFarmId(null);
  mount("te");

  const sentBack = await screen.findByTestId("offline-duty-41");
  expect(within(sentBack).getByTestId("offline-sent-back-41")).toHaveTextContent(`తిరిగి పంపారు: ${NOTE}`);
});
