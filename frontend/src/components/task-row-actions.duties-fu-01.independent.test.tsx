/**
 * duties-fu-01 independent verification (round 1): the monthly weighing
 * round on the web duty board (RowActions), where the weights can actually
 * be recorded.
 *
 * A bare Complete is refused by the server (409, backend api/tasks.py
 * WEIGHING_NEEDS_WEIGHTS_DETAIL). The row must come back open, the inline
 * error must say what to record first in the reader's language (never the
 * generic "refresh and try again" sentence, which sends the user round in a
 * loop), even when a proxy stripped the error code, and Skip with a typed
 * reason must still reach the server.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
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

/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
const TODAY = "2026-06-15";

const EN_INSTRUCTION =
  "Record the weights first: open each animal and use Record weight. If the round cannot be done, skip it with a reason.";
const TE_INSTRUCTION =
  'ముందు బరువులు నమోదు చేయండి: ప్రతి మేక పేజీ తెరిచి "బరువు నమోదు చేయండి" వాడండి. రౌండ్ చేయలేకపోతే, కారణం రాసి వదిలేయండి.';

function weighingRound(): TaskOut {
  return {
    id: 91,
    title: "Monthly weighing round — record weights; grow-out buckets first",
    title_key: "monthly_weighing_round",
    title_args: { due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category: "WEIGHING",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: null,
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
    created_at: `${TODAY}T00:35:00Z`,
    created_by_id: null,
    action_url: null,
  };
}

function board(): TaskTabsOut {
  return {
    today: [weighingRound()],
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: 1,
    today_offset: 0,
    overdue_total: 0,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: 0,
    awaiting_offset: 0,
    active_limit: 50,
    completed_total: 0,
    completed_limit: 50,
    completed_offset: 0,
  };
}

let completeCalls = 0;
let skipBodies: unknown[] = [];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // 08:30 in Nizamabad on weigh day.
  vi.setSystemTime(new Date("2026-06-15T03:00:00Z"));
  window.localStorage.clear();
  completeCalls = 0;
  skipBodies = [];
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function serveRefusal(withCode: boolean) {
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board())),
    http.post("/api/tasks/:id/complete", () => {
      completeCalls += 1;
      return HttpResponse.json(
        withCode ? { detail: DETAIL, code: "LIFECYCLE_CONFLICT" } : { detail: DETAIL },
        { status: 409 },
      );
    }),
    http.post("/api/tasks/:id/skip", async ({ request }) => {
      skipBodies.push(await request.json());
      return HttpResponse.json({
        ...weighingRound(),
        status: "SKIPPED",
        skip_reason: "Platform scale broken",
        skipped_by_id: 1,
        skipped_at: `${TODAY}T03:05:00Z`,
      });
    }),
  );
}

async function renderBoardIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

async function weighingRow(language: "en" | "te"): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const title = translate(language, "taskGen.monthly_weighing_round");
  const cell = await within(table).findByText(title);
  const row = cell.closest("tr");
  if (!row) throw new Error("no row for the weighing round");
  return row;
}

describe("the weighing round's bare Complete on the web board (duties-fu-01, independent round 1)", () => {
  it.each([
    ["te", TE_INSTRUCTION, true],
    ["en", EN_INSTRUCTION, true],
    ["te", TE_INSTRUCTION, false],
    ["en", EN_INSTRUCTION, false],
  ] as const)(
    "%s: says what to record first (code attached: %s / %s) and keeps the round open",
    async (language, instruction, withCode) => {
      serveRefusal(withCode);
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await renderBoardIn(language);
      const row = await weighingRow(language);

      await user.click(within(row).getByRole("button", { name: translate(language, "tasks.complete") }));

      const alert = await within(row).findByRole("alert");
      expect(alert.textContent).toContain(instruction);
      expect(alert.textContent).not.toContain(translate(language, "serverErrors.lifecycleConflict"));
      // The English server sentence never reaches a Telugu reader.
      if (language === "te") expect(alert.textContent).not.toContain("Record the weights");
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(instruction));
      expect(toast.success).not.toHaveBeenCalled();
      expect(completeCalls).toBe(1);
      // Rolled back: still actionable, Skip still offered. duties-fu-03: the
      // button keeps its Complete label (no "Retry"), and the inline error
      // leaves out "Review the duty, then try again.": trying again changes
      // nothing until a weight is recorded.
      expect(
        within(row).getByRole("button", { name: translate(language, "tasks.complete") }),
      ).toBeEnabled();
      expect(alert.textContent).not.toContain(translate(language, "tasks.actionErrorSuffix"));
      expect(within(row).getByRole("button", { name: translate(language, "tasks.skip") })).toBeEnabled();
    },
  );

  it("still skips the round with the reason the user typed", async () => {
    serveRefusal(true);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await weighingRow("en");
    await user.click(within(row).getByRole("button", { name: "Complete" }));
    await within(row).findByRole("alert");

    await user.click(within(row).getByRole("button", { name: "Skip" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(translate("en", "tasks.skip.reason")), "Platform scale broken");
    await user.click(within(dialog).getByRole("button", { name: translate("en", "tasks.skip.confirm") }));

    await waitFor(() => expect(skipBodies).toEqual([{ reason: "Platform scale broken" }]));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(translate("en", "tasks.toast.skipped")));
  });
});

describe("mapServerError for the weighing refusal (duties-fu-01, independent round 1)", () => {
  const en = (key: Parameters<typeof translate>[1]) => translate("en", key);
  const te = (key: Parameters<typeof translate>[1]) => translate("te", key);

  it("maps the exact detail with or without the family code, in both languages", () => {
    for (const code of ["LIFECYCLE_CONFLICT", null, undefined]) {
      expect(mapServerError(en, DETAIL, 409, code)).toBe(EN_INSTRUCTION);
      expect(mapServerError(te, DETAIL, 409, code)).toBe(TE_INSTRUCTION);
    }
  });

  it("names the animal page's Record weight action and the Skip wording the boards use", () => {
    expect(EN_INSTRUCTION).toContain(translate("en", "animalDetail.actions.recordWeight"));
    expect(TE_INSTRUCTION).toContain(`"${translate("te", "animalDetail.actions.recordWeight")}"`);
    // The instruction is not the generic conflict sentence in either language.
    expect(TE_INSTRUCTION).not.toBe(translate("te", "serverErrors.lifecycleConflict"));
    expect(translate("te", "serverErrors.weighingNeedsWeights")).toBe(TE_INSTRUCTION);
    expect(translate("en", "serverErrors.weighingNeedsWeights")).toBe(EN_INSTRUCTION);
  });

  it("leaves a look-alike sentence (ASCII '>' instead of '›') to the family code", () => {
    const lookAlike = DETAIL.replace("›", ">");
    expect(mapServerError(en, lookAlike, 409, "LIFECYCLE_CONFLICT")).toBe(
      en("serverErrors.lifecycleConflict"),
    );
  });
});
