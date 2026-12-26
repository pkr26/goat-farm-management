/**
 * duties-10 (fe-worker-offline-8) on the real outbox: the finding's day, saved
 * in the tablet's IndexedDB store (fake-indexeddb), read back in sequence order
 * by the real shell. Yesterday's refused Done and an offline draft come before
 * 25 duties done online and accepted; the panel opens by itself with both
 * listed, and the draft's Confirm promotes that very draft to be sent.
 *
 * Before this the shell listed the last 20 records of any kind, so neither
 * old record, nor its buttons, was on the screen.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LanguageProvider } from "@/lib/i18n";
import {
  persistOfflineWorkerDraft,
  persistWorkerOperation,
  readWorkerOutbox,
  settleWorkerOperation,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "./layout";

const { success, error } = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: { success, error, info: vi.fn() } }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// The default test session: user 1 on farm 1 (test/msw-server.ts).
const SCOPE = { actorScope: "1", farmScope: "1" };

let online: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  localStorage.clear(); sessionStorage.clear(); localStorage.setItem("herdly.language", "en");
  // Signal for the sign-in; the test drops it once the worker is signed in.
  online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
  success.mockClear(); error.mockClear();
});

afterEach(() => {
  online.mockRestore(); setAccessToken(null); setCurrentFarmId(null);
  localStorage.clear(); sessionStorage.clear(); vi.unstubAllGlobals();
});

/** fe-worker-offline-8's day, as the tablet saved it. */
async function saveFindingDay(): Promise<{ refused: WorkerOperation; draft: WorkerOperation }> {
  const refused = await persistWorkerOperation("/api/tasks/104/complete", undefined, SCOPE);
  await settleWorkerOperation(refused.id, "review", "conflict", 409, "Task is not pending");
  const draft = await persistOfflineWorkerDraft("/api/tasks/105/complete", undefined, SCOPE);
  for (let task = 106; task <= 130; task++) {
    const done = await persistWorkerOperation(`/api/tasks/${task}/complete`, undefined, SCOPE);
    await settleWorkerOperation(done.id, "sent");
  }
  return { refused, draft };
}

it("lists yesterday's refused Done and the offline draft under 25 accepted receipts, open, and Confirm promotes that draft", async () => {
  const { refused, draft } = await saveFindingDay();
  const saved = await readWorkerOutbox(SCOPE);
  expect(saved).toHaveLength(27);
  expect(saved.slice(-20).map((record) => record.id)).not.toContain(draft.id);

  const client = createTestQueryClient();
  const view = renderWithProviders(
    <LanguageProvider><WorkerShell><p>Current duty board</p></WorkerShell></LanguageProvider>,
    client,
  );
  try {
    await view.waitForAuthIdle();
    // No signal from here on: the shell reads the outbox and sends nothing.
    // (Nothing waits to send at sign-in either: the saved duties are a
    // refusal, a draft and accepted receipts.)
    act(() => { online.mockReturnValue(false); window.dispatchEvent(new Event("offline")); });
    const title = await screen.findByText("Saved duties and delivery receipts");
    await waitFor(() => expect(title.closest("details")).toHaveAttribute("open"));

    const needsAction = screen.getByTestId("worker-receipts-needs-action");
    expect(within(needsAction).getAllByRole("listitem").map((item) => item.getAttribute("data-testid")))
      .toEqual([`worker-receipt-${refused.id}`, `worker-receipt-${draft.id}`]);
    for (const id of [
      `worker-retry-review-${refused.id}`, `worker-dismiss-review-${refused.id}`,
      `worker-confirm-offline-${draft.id}`, `worker-discard-offline-${draft.id}`,
    ]) {
      expect(screen.getByTestId(id), id).toBeVisible();
    }
    expect(within(screen.getByTestId("worker-receipts-accepted")).getAllByRole("listitem")).toHaveLength(20);
    expect(screen.getByTestId("worker-receipts-show-all-accepted")).toHaveTextContent("Show all 25 accepted receipts");

    await userEvent.setup().click(screen.getByTestId(`worker-confirm-offline-${draft.id}`));
    await waitFor(() => expect(success).toHaveBeenCalledWith("Offline action confirmed. It will send when connected."));
    const after = await readWorkerOutbox(SCOPE);
    expect(after.find((record) => record.id === draft.id)).toMatchObject({ state: "pending" });
    expect(after.find((record) => record.id === refused.id)).toMatchObject({ state: "review", status: 409 });
    expect(error).not.toHaveBeenCalled();
  } finally {
    view.unmount(); client.clear(); await readWorkerOutbox(SCOPE);
  }
});
