/**
 * medicine-register on the web duty board: a FAMACHA, external-parasite or
 * litter-check duty treats goats with no record form of its own, so a
 * pending one carries 'Record a treatment' (TaskOut.treatment_record_url):
 * the health record with its type preset, for a health.manage holder only,
 * with the hint that the duty is still completed on its own. A duty without
 * the link, a done one, or a viewer without health.manage shows none.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = "2026-12-15";

function duty(id: number, title: string, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title,
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "OTHER",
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
    created_at: `${TODAY}T00:30:00Z`,
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

const FAMACHA = duty(61, "FAMACHA scoring round", {
  category: "FAMACHA",
  treatment_record_url: "/health/new?create=1&type=DEWORMING",
});
const LITTER = duty(62, "Coccidiosis check: K-501 litter", {
  category: "HEALTH_CHECK",
  treatment_record_url: "/health/new?create=1&type=TREATMENT&programme=Anti-coccidial%20drench",
});
const PLAIN = duty(63, "Fix the gate", { auto_generated: false, treatment_record_url: null });

function board(today: TaskOut[]): TaskTabsOut {
  return {
    today,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: today.length,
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

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-15T04:00:00Z"));
  window.localStorage.clear();
  server.use(http.get("/api/tasks", () => HttpResponse.json(board([FAMACHA, LITTER, PLAIN]))));
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
}

async function row(title: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(title);
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for ${title}`);
  return found;
}

describe("'Record a treatment' on the web duty board (medicine-register)", () => {
  it("opens the health record with the type preset, and keeps the duty's own Complete", async () => {
    await renderIn("en");
    const famacha = await row(FAMACHA.title);
    const link = within(famacha).getByTestId("treat-61");
    expect(link).toHaveTextContent(translate("en", "tasks.recordTreatment"));
    expect(link.getAttribute("href")).toMatch(/^\/health\/new\?create=1&type=DEWORMING&returnTo=/);
    expect(within(famacha).getByTestId("treat-hint-61")).toHaveTextContent(
      translate("en", "tasks.recordTreatmentHint"),
    );
    const litter = await row(LITTER.title);
    const href = new URL(within(litter).getByTestId("treat-62").getAttribute("href") ?? "", "https://farm.invalid");
    expect(href.pathname).toBe("/health/new");
    expect(href.searchParams.get("create")).toBe("1");
    expect(href.searchParams.get("type")).toBe("TREATMENT");
    expect(href.searchParams.get("programme")).toBe("Anti-coccidial drench");
    expect(within(await row(PLAIN.title)).queryByTestId("treat-63")).not.toBeInTheDocument();
  });

  it("reads in Telugu", async () => {
    await renderIn("te");
    const famacha = await row(FAMACHA.title);
    expect(within(famacha).getByTestId("treat-61")).toHaveTextContent(translate("te", "tasks.recordTreatment"));
  });

  it("offers no link to a viewer without health.manage", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete", "health.view"]));
    await renderIn("en");
    const famacha = await row(FAMACHA.title);
    expect(within(famacha).queryByTestId("treat-61")).not.toBeInTheDocument();
  });
});
