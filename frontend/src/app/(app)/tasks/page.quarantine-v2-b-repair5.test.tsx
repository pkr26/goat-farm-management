/**
 * quarantine-v2 round B, repair 5: the Duties page.
 *
 * - The owner is offered Skip on a quarantine duty the arrival check, the
 *   counts or the laboratory made; nobody on a scheduled step, a brucellosis
 *   or Johne's test, the vet's look or a report; a manager on none (R10).
 * - The first skin treatment's skip says that its repeat is not asked either.
 * - A finished sample duty leads to its results form, for whoever may enter
 *   them (R1).
 * - A repeat treatment says from which day it can be recorded.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { capabilitiesHandler, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

const { nav } = vi.hoisted(() => ({ nav: { search: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const TODAY = farmToday();
const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const MANAGER = [
  "health.view", "health.manage", "tasks.view", "tasks.view_all", "tasks.complete", "tasks.verify",
];

function duty(id: number, key: string, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id,
    title: `[Batch #7] ${key}`,
    title_key: key,
    title_args: { batch_id: 7, day: 1, due_date: TODAY, animal_ids: [11], tags: [`T-${id}`] },
    due_date: TODAY,
    status: "PENDING",
    category: "QUARANTINE",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: 7,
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
    created_at: "2027-03-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
    requires_form: false,
    treatment_record_url: null,
    ...overrides,
  } as TaskOut;
}

let lists: { today: TaskOut[]; upcoming: TaskOut[]; completed: TaskOut[] };

beforeEach(() => {
  nav.search = "";
  lists = { today: [], upcoming: [], completed: [] };
  server.use(
    permissionsHandler(MANAGER),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: lists.today,
        overdue: [],
        upcoming: lists.upcoming,
        awaiting: [],
        completed: lists.completed,
        today_total: lists.today.length,
        today_offset: 0,
        overdue_total: 0,
        overdue_offset: 0,
        upcoming_total: lists.upcoming.length,
        upcoming_offset: 0,
        awaiting_total: 0,
        awaiting_offset: 0,
        active_limit: 50,
        completed_total: lists.completed.length,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
  );
});

/** Each duty by what it asks, and whether its owner may skip it. */
const SKIPS: readonly (readonly [string, Partial<TaskOut>, boolean])[] = [
  ["quarantine_blood_smear", {}, true],
  ["quarantine_fluke_drench", {}, true],
  ["quarantine_skin_treatment", {}, true],
  ["quarantine_footbath", {}, true],
  ["quarantine_deworm", {}, false],
  ["quarantine_release", {}, false],
  ["quarantine_brucellosis_rbpt", {}, false],
  ["quarantine_brucellosis_retest", {}, false],
  ["quarantine_johnes_retest", {}, false],
  ["quarantine_finding_vet", { purchase_batch_id: null, animal_id: 11 }, false],
  ["brucellosis_dvo_report", { purchase_batch_id: null, animal_id: 11 }, false],
  // A sample taken again follows the test it takes again.
  ["quarantine_resample", { title_args: { batch_id: 7, tags: ["x"], tests: ["RBPT"] } }, false],
  ["quarantine_resample", { title_args: { batch_id: 7, tags: ["x"], tests: ["BLOOD_SMEAR"] } }, true],
  // A herd goat's sample follows the step it stands for.
  [
    "herd_test_sample",
    { purchase_batch_id: null, animal_id: 11, title_args: { tag: "x", ask_key: "quarantine_brucellosis_confirm" } },
    false,
  ],
  [
    "herd_test_sample",
    { purchase_batch_id: null, animal_id: 11, title_args: { tag: "x", ask_key: "quarantine_skin_scraping" } },
    true,
  ],
];

/** The Skip buttons of the only duty on the board. */
async function skipButtons(): Promise<number> {
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("row").length).toBeGreaterThan(1);
  return within(table).queryAllByRole("button", { name: EN("tasks.skip") }).length;
}

describe("repair 5: who may skip a quarantine duty", () => {
  it.each(SKIPS)("%s %o: the owner %s", async (key, overrides, owner) => {
    server.use(capabilitiesHandler({}));
    lists.today = [duty(51, key, overrides)];
    const page = renderWithProviders(<TasksPage />);
    expect(await skipButtons()).toBe(owner ? 1 : 0);
    page.unmount();
    server.use(permissionsHandler(MANAGER));
    renderWithProviders(<TasksPage />);
    expect(await skipButtons(), "a manager").toBe(0);
  });

  it("warns that a skipped first skin treatment asks no repeat, and sends the reason", async () => {
    server.use(capabilitiesHandler({}));
    lists.today = [duty(51, "quarantine_skin_treatment")];
    const sent: unknown[] = [];
    server.use(
      http.post("/api/tasks/:taskId/skip", async ({ request, params }) => {
        sent.push([params.taskId, await request.json()]);
        return HttpResponse.json(duty(51, "quarantine_skin_treatment", { status: "SKIPPED" }));
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<TasksPage />);
    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: EN("tasks.skip") }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("skip-skin-hint-51")).toHaveTextContent(
      EN("tasks.skip.skinTreatmentHint"),
    );
    await user.type(within(dialog).getByLabelText(EN("tasks.skip.reason")), "no drug on the farm");
    await user.click(within(dialog).getByRole("button", { name: EN("tasks.skip.confirm") }));
    await waitFor(() => expect(sent).toEqual([["51", { reason: "no drug on the farm" }]]));
  });

  it("gives no such warning for another duty", async () => {
    server.use(capabilitiesHandler({}));
    lists.today = [duty(51, "quarantine_blood_smear")];
    const user = userEvent.setup();
    renderWithProviders(<TasksPage />);
    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: EN("tasks.skip") }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByTestId("skip-skin-hint-51")).not.toBeInTheDocument();
  });
});

describe("repair 5: a finished sample duty", () => {
  const done = (overrides: Partial<TaskOut> = {}) =>
    duty(33, "quarantine_blood_smear", {
      status: "DONE",
      completed_by_id: 1,
      completed_at: "2027-03-01T05:00:00Z",
      action_url: "/health/samples?task_id=33",
      requires_form: true,
      ...overrides,
    });

  it.each([
    ["done", done()],
    ["verified", done({ status: "VERIFIED" })],
  ])("leads to its results form, and back: %s", async (_name, task) => {
    nav.search = "tab=completed";
    lists.completed = [task];
    renderWithProviders(<TasksPage />);
    const links = await screen.findAllByTestId("results-33");
    expect(links[0]).toHaveTextContent(EN("tasks.results"));
    expect(links[0]).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/health\/samples\?task_id=33&returnTo=/),
    );
  });

  it("offers nothing to a member who may not enter a result, nor on a duty with no samples", async () => {
    nav.search = "tab=completed";
    server.use(permissionsHandler(["tasks.view", "tasks.view_all", "tasks.verify"]));
    lists.completed = [done(), done({ id: 34, action_url: null })];
    renderWithProviders(<TasksPage />);
    expect((await screen.findAllByText(/#7/)).length).toBeGreaterThan(0);
    expect(screen.queryByTestId("results-33")).not.toBeInTheDocument();
    expect(screen.queryByTestId("results-34")).not.toBeInTheDocument();
  });
});

describe("repair 5: a repeat treatment before its day", () => {
  it("says from which day it can be recorded, and opens its form on that day", async () => {
    const link = "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE&duty=61";
    const due = addDays(TODAY, 3);
    nav.search = "tab=upcoming";
    lists.upcoming = [
      duty(61, "quarantine_skin_repeat", { due_date: due, treatment_record_url: link }),
    ];
    const page = renderWithProviders(<TasksPage />);
    expect((await screen.findAllByTestId("treat-opens-61"))[0]).toHaveTextContent(formatDate(due));
    expect(screen.queryByTestId("treat-61")).not.toBeInTheDocument();
    page.unmount();
    nav.search = "";
    lists.today = [duty(61, "quarantine_skin_repeat", { treatment_record_url: link })];
    renderWithProviders(<TasksPage />);
    expect((await screen.findAllByTestId("treat-61"))[0]).toHaveAttribute(
      "href",
      expect.stringContaining("duty=61"),
    );
  });
});
