/**
 * kidding-litter-and-colostrum independent verification (tester, round 1):
 * the health form opened from a kidding's vaccine duty.
 *
 * - A kid's early ET duty (register Q6) opened from its deep link prefills
 *   the ET target, says the booster is dated by the server when the next-due
 *   date is left empty, asks no combined-vial ticks (an ET-only vial closes
 *   it), and saves with no next-due date of its own, so the server dates the
 *   booster 28 days later.
 * - A tag that names another vaccine ("TT-2") never turns the kid's ET into
 *   a combined dose.
 * - The dam's "ET + TT after kidding" asks both ticks and shows no kid hint.
 * - The hint reads in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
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
const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";

function duty(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 901,
    title:
      "Early ET for a kid without colostral protection: TT-2 (G-1's litter), 7 days old — 2 ml under the skin; booster dated 28 days later",
    title_key: "kid_early_et",
    title_args: { tag: "TT-2", dam_tag: "G-1", due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category: "VACCINE",
    auto_generated: true,
    animal_id: 301,
    purchase_batch_id: null,
    breeding_record_id: 41,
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
    created_at: "2027-01-01T00:00:00Z",
    created_by_id: null,
    action_url: "/health/new?task_id=901&animal_id=301",
    ...overrides,
  };
}

const kidEarlyEt = duty({});
const damOwed = duty({
  id: 902,
  title:
    "ET + TT after kidding: G-1 — her ET course is not complete: one ET + TT dose, 2 ml under the skin",
  title_key: "post_kidding_et_tt",
  title_args: { tag: "G-1", kidding_date: TODAY, due_date: TODAY },
  animal_id: 300,
  action_url: "/health/new?task_id=902&animal_id=300",
});

let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
  const tasks = [kidEarlyEt, damOwed];
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () =>
      HttpResponse.json({
        animals: [
          { id: 300, tag_number: "G-1", name: null, current_bucket: "RECOVERY" },
          { id: 301, tag_number: "TT-2", name: null, current_bucket: "RECOVERY" },
        ],
        total: 2,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: tasks,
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
      const found = tasks.find((task) => String(task.id) === params.taskId);
      return found ? HttpResponse.json(found) : new HttpResponse(null, { status: 404 });
    }),
    http.get("/api/health/events/et-repeat-check", () =>
      HttpResponse.json({ gives_et: true, recent_et_doses: [] }),
    ),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, "", "/health");
  document.documentElement.lang = "en";
});

function openFromDeepLink(task: TaskOut, language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  window.history.replaceState({}, "", `/health?task_id=${task.id}&animal_id=${task.animal_id}`);
  return renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
}

describe("a kid's early ET duty on the health form", () => {
  it("prefills ET, says the booster is dated for it, asks no ticks and sends no next-due date", async () => {
    const user = userEvent.setup();
    openFromDeepLink(kidEarlyEt);
    const dialog = await screen.findByRole("dialog");
    const hint = await within(dialog).findByTestId("health-kid-early-et-next-due-hint");
    expect(hint).toHaveTextContent(translate("en", "health.form.kidEarlyEtNextDueHint"));
    const nextDue = within(dialog).getByLabelText("Next due date");
    expect(nextDue.getAttribute("aria-describedby") ?? "").toContain(hint.id);
    expect(nextDue).toHaveValue("");
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Disease target")).toHaveValue(ET),
    );
    // An ET-only vial closes it: no combined ET + TT ticks, whatever the tag says.
    expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 301,
      task_id: 901,
      type: "VACCINE",
      disease_target: ET,
      next_due_date: null,
    });
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });

  it("reads the hint in Telugu", async () => {
    openFromDeepLink(kidEarlyEt, "te");
    const dialog = await screen.findByRole("dialog");
    const hint = await within(dialog).findByTestId("health-kid-early-et-next-due-hint");
    expect(hint).toHaveTextContent(te["health.form.kidEarlyEtNextDueHint"] as string);
  });
});

describe("the dam's ET + TT after kidding on the health form", () => {
  it("asks both vaccines of the one vial and shows no kid hint", async () => {
    openFromDeepLink(damOwed);
    const dialog = await screen.findByRole("dialog");
    const group = await within(dialog).findByTestId("health-schedule-components");
    await waitFor(() => expect(within(group).getByRole("checkbox", { name: ET })).toBeChecked());
    expect(within(group).getByRole("checkbox", { name: TT })).toBeChecked();
    expect(within(dialog).queryByTestId("health-kid-early-et-next-due-hint")).toBeNull();
  });
});

/*
 * Verification round 2 (tester): the round-1 repair dates a kid's early ET
 * booster on every path, so the hint now follows the chosen animal's PENDING
 * early-ET duty, whatever board tab it is on (the vet often records a day
 * late: overdue; or a pen dose comes before the 7th day: upcoming), and only
 * while that duty is pending.
 */
function boardWith(tabs: { today?: TaskOut[]; overdue?: TaskOut[]; upcoming?: TaskOut[] }) {
  server.use(
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: tabs.today ?? [],
        overdue: tabs.overdue ?? [],
        upcoming: tabs.upcoming ?? [],
        awaiting: [],
        completed: [],
        completed_total: 0,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
  );
}

async function openUnlinkedFormFor(tag: RegExp) {
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await user.click(await screen.findByRole("button", { name: translate("en", "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByLabelText("Type"));
  await user.click(await screen.findByRole("option", { name: "Vaccination" }));
  await user.click(
    within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
  );
  await user.click(await screen.findByRole("option", { name: tag }));
  return dialog;
}

const YESTERDAY = (() => {
  const day = new Date(`${TODAY}T00:00:00Z`);
  day.setUTCDate(day.getUTCDate() - 1);
  return day.toISOString().slice(0, 10);
})();
const IN_FOUR_DAYS = (() => {
  const day = new Date(`${TODAY}T00:00:00Z`);
  day.setUTCDate(day.getUTCDate() + 4);
  return day.toISOString().slice(0, 10);
})();

describe("round 2: the early-ET hint on an unlinked record", () => {
  it("shows for a kid whose early-ET duty is overdue", async () => {
    boardWith({ overdue: [duty({ due_date: YESTERDAY })] });
    const dialog = await openUnlinkedFormFor(/TT-2/);
    const hint = await within(dialog).findByTestId("health-kid-early-et-next-due-hint");
    expect(hint).toHaveTextContent(translate("en", "health.form.kidEarlyEtNextDueHint"));
  });

  it("shows for a kid whose early-ET duty is still upcoming", async () => {
    boardWith({ upcoming: [duty({ due_date: IN_FOUR_DAYS })] });
    const dialog = await openUnlinkedFormFor(/TT-2/);
    expect(await within(dialog).findByTestId("health-kid-early-et-next-due-hint")).toBeVisible();
  });

  it("stays hidden once the kid's early-ET duty is no longer pending", async () => {
    boardWith({ today: [duty({ status: "SKIPPED" }), damOwed] });
    const dialog = await openUnlinkedFormFor(/TT-2/);
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
      ).toHaveTextContent("TT-2"),
    );
    expect(within(dialog).queryByTestId("health-kid-early-et-next-due-hint")).toBeNull();
  });
});
