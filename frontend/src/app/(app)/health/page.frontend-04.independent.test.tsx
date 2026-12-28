/**
 * frontend-04 independent verification (round 1): the health form's
 * "Linked duty" select must tell overlapping quarantine batches apart
 * (fe-i18n-telugu-1).
 *
 * Batches #12, #14 and #15 are all due their day-10 PPR vaccine today and
 * batch #13 its day-4 deworming. Before the fix the three PPR options read
 * identically, so the person recording the dose could not tell which duty
 * (and so which batch the form would pre-select) they were closing. Each
 * option must name its batch, and picking one must pre-select that same
 * batch as the event's target.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();
// quarantine-v2 re-baseline: the protocol v2's backend titles (the drench
// option shows the catalog's whole instruction, which the column shortens).
const PPR =
  "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises";
const DEWORM =
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel";
const DEWORM_SHOWN = `${DEWORM} (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)`;

function duty(id: number, batchId: number, key: string, day: number, english: string, category: TaskOut["category"]): TaskOut {
  return {
    id,
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category,
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: batchId,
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
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=${batchId}`,
  };
}

const DUTIES: [TaskOut, number][] = [
  [duty(71, 12, "quarantine_ppr_vaccine", 11, PPR, "VACCINE"), 12],
  [duty(72, 13, "quarantine_deworm", 4, DEWORM, "DEWORMING"), 13],
  [duty(74, 14, "quarantine_ppr_vaccine", 11, PPR, "VACCINE"), 14],
  [duty(75, 15, "quarantine_ppr_vaccine", 11, PPR, "VACCINE"), 15],
];

beforeEach(() => {
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({
        batches: [12, 13, 14, 15].map((id) => ({ id, active_quarantine_animal_count: 10 })),
        total: 4,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: DUTIES.map(([task]) => task),
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        completed_total: 0,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
    http.get("/api/tasks/:taskId", ({ params }) => {
      const task = DUTIES.find(([candidate]) => String(candidate.id) === params.taskId)?.[0];
      return task ? HttpResponse.json(task) : HttpResponse.json({ detail: "Task not found" }, { status: 404 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  window.history.replaceState({}, "", "/health");
});

const LABEL = { en: (id: number) => `[Batch #${id}] `, te: (id: number) => `[బ్యాచ్ #${id}] ` };

async function openLinkedDuties(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  const trigger = await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel"));
  await user.click(trigger);
  const options = (await screen.findAllByRole("option")).filter(
    (option) => option.textContent !== translate(language, "common.none"),
  );
  return { user, dialog, trigger, options };
}

describe("health form linked-duty select for overlapping batches (frontend-04, independent)", () => {
  it.each(["en", "te"] as const)("names each duty's batch, so the three PPR duties differ (%s)", async (language) => {
    const { options } = await openLinkedDuties(language);
    const names = options.map((option) => option.textContent ?? "");
    expect(names).toHaveLength(DUTIES.length);
    expect(new Set(names).size).toBe(DUTIES.length);
    const suffix = translate(language, "health.form.taskDueSuffix", { date: formatDate(TODAY) });
    for (const [task, batchId] of DUTIES) {
      const name = names.find((candidate) => candidate.startsWith(LABEL[language](batchId)));
      expect(name, `${task.id}`).toBeDefined();
      expect(name?.endsWith(suffix), name).toBe(true);
    }
    if (language === "en") {
      for (const [task, batchId] of DUTIES) {
        const shown = task.title_key === "quarantine_deworm" ? `[Batch #${batchId}] ${DEWORM_SHOWN}` : task.title;
        expect(names).toContain(`${shown} ${suffix}`);
      }
    } else {
      for (const name of names) expect(name).not.toMatch(/Batch|Day \d/);
    }
  });

  it("pre-selects the batch the picked duty names (English)", async () => {
    const { user, dialog, options } = await openLinkedDuties("en");
    const batch15 = options.find((option) => option.textContent?.startsWith(LABEL.en(15)));
    expect(batch15).toBeDefined();
    await user.click(batch15 as HTMLElement);

    expect(within(dialog).getByRole("radio", { name: translate("en", "health.form.scopeBatch") })).toBeChecked();
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: translate("en", "health.form.batchLabel") })).toHaveTextContent(
        "Batch #15",
      ),
    );
  });

  it("pre-selects the batch the picked duty names (Telugu)", async () => {
    const { user, dialog, options } = await openLinkedDuties("te");
    const batch14 = options.find((option) => option.textContent?.startsWith(LABEL.te(14)));
    expect(batch14).toBeDefined();
    await user.click(batch14 as HTMLElement);

    expect(within(dialog).getByRole("radio", { name: translate("te", "health.form.scopeBatch") })).toBeChecked();
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: translate("te", "health.form.batchLabel") })).toHaveTextContent(
        translate("te", "purchases.detail.title", { id: 14 }),
      ),
    );
  });
});
