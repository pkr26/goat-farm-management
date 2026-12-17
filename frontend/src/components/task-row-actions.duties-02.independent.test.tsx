/**
 * duties-02 independent verification (round 1), the web duty board.
 *
 * Only the worker tablet sends a device time: the web board acts online, so
 * its Done and Skip stay dated when they reach the server. The regenerated
 * Orval client now declares POST /api/tasks/{id}/complete's optional body;
 * the board must still send no body there (never the strings "undefined" or
 * "null", never a time), and its Skip exactly the reason the user typed.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn(), warning: vi.fn() },
}));

const TODAY = "2026-12-14";

function gateDuty(): TaskOut {
  return {
    id: 71, title: "Mend the paddock gate", title_key: null, title_args: {}, due_date: TODAY,
    status: "PENDING", category: "OTHER", auto_generated: false, animal_id: null,
    purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
    assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
    completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
    skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
    rejected_at: null, created_at: `${TODAY}T00:35:00Z`, created_by_id: 1, action_url: null,
  };
}

function board(): TaskTabsOut {
  return {
    today: [gateDuty()], overdue: [], upcoming: [], awaiting: [], completed: [],
    today_total: 1, today_offset: 0, overdue_total: 0, overdue_offset: 0,
    upcoming_total: 0, upcoming_offset: 0, awaiting_total: 0, awaiting_offset: 0,
    active_limit: 50, completed_total: 0, completed_limit: 50, completed_offset: 0,
  };
}

let requests: Array<{ action: string; body: string }>;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // 18:00 in Nizamabad.
  vi.setSystemTime(new Date(`${TODAY}T12:30:00Z`));
  window.localStorage.clear();
  requests = [];
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board())),
    http.post("/api/tasks/:id/:action", async ({ request, params }) => {
      const action = String(params.action);
      requests.push({ action, body: await request.text() });
      return HttpResponse.json({
        ...gateDuty(),
        ...(action === "skip"
          ? { status: "SKIPPED", skipped_by_id: 1, skipped_at: `${TODAY}T12:30:05Z`, skip_reason: "Gate replaced" }
          : { status: "DONE", completed_by_id: 1, completed_at: `${TODAY}T12:30:05Z` }),
      });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function gateRow(language: "en" | "te"): Promise<HTMLElement> {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText("Mend the paddock gate");
  const row = cell.closest("tr");
  if (!row) throw new Error("no row for the gate duty");
  return row;
}

describe("the web board sends no device time (duties-02, independent round 1)", () => {
  it.each(["en", "te"] as const)("%s: Complete sends no body at all", async (language) => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const row = await gateRow(language);

    await user.click(within(row).getByRole("button", { name: translate(language, "tasks.complete") }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate(language, "tasks.toast.completed")));
    expect(requests).toEqual([{ action: "complete", body: "" }]);
  });

  it("Skip sends exactly the reason the user typed, with no time", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const row = await gateRow("en");

    await user.click(within(row).getByRole("button", { name: translate("en", "tasks.skip") }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(translate("en", "tasks.skip.reason")), "Gate replaced");
    await user.click(within(dialog).getByRole("button", { name: translate("en", "tasks.skip.confirm") }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate("en", "tasks.toast.skipped")));
    expect(requests).toEqual([{ action: "skip", body: JSON.stringify({ reason: "Gate replaced" }) }]);
  });
});
