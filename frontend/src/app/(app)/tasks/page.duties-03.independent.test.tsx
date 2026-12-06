/**
 * duties-03, independent tester (round 1): the New-duty dialog names who does
 * the duty (UI-070) and the Farm Manager's board is the whole team's (UI-003).
 *
 * The implementer's cases pin the English dialog with a working directory.
 * These aim at what they leave open:
 * - Telugu: the manager's required-assignee message (inline and after a
 *   blocked submit), the owner's "only you" note, the greyed-out role, and the
 *   success toast naming who got the duty;
 * - a directory that fails to load: the manager still cannot send a duty
 *   nobody gets, while the owner's own to-do still goes through;
 * - a category whose crew cannot complete duties preselects nothing;
 * - an owner who clears the preselected role keeps the duty for himself, and
 *   a later category change does not move it back;
 * - reopening the dialog (after Escape, after a create) preselects again;
 * - the server's 400 for a role made read-only meanwhile reads in the dialog;
 * - the manager's board says whose each team duty is.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { permissionsHandler, server, TASK_ASSIGNEES } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(""),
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

type Lang = "en" | "te";
type User = ReturnType<typeof userEvent.setup>;

const MANAGER_PERMISSIONS = [
  "dashboard.view",
  "tasks.view",
  "tasks.view_all",
  "tasks.create",
  "tasks.complete",
  "tasks.verify",
];

function board(today: TaskOut[] = []) {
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

function taskRow(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 501,
    title: "Scrub the kidding pens",
    title_key: null,
    title_args: {},
    due_date: farmToday(),
    status: "PENDING",
    category: "CLEANING",
    auto_generated: false,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 13,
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
    created_at: "2026-12-01T00:00:00Z",
    created_by_id: 1,
    assigned_role_name: "Cleaner",
    assigned_user_name: null,
    action_url: null,
    ...overrides,
  };
}

/** What POST /api/tasks stores for a body, named as the server names it. */
function stored(body: Record<string, unknown>): TaskOut {
  const userId = (body.assigned_user_id as number | null) ?? null;
  const member = TASK_ASSIGNEES.members.find((m) => m.user_id === userId);
  const roleId = (body.assigned_role_id as number | null) ?? member?.role_id ?? null;
  const role = TASK_ASSIGNEES.roles.find((r) => r.id === roleId);
  return taskRow({
    id: 777,
    title: String(body.title),
    category: body.category as TaskOut["category"],
    assigned_role_id: roleId,
    assigned_user_id: userId,
    assigned_role_name: role?.name ?? null,
    assigned_user_name: member?.label ?? null,
  });
}

let posts: Record<string, unknown>[];

beforeEach(() => {
  posts = [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board())),
    http.get("/api/team", () =>
      HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 }),
    ),
    http.get("/api/animals", () => HttpResponse.json({ animals: [], total: 0 })),
    http.post("/api/tasks", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push(body);
      return HttpResponse.json(stored(body), { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

const tr = (language: Lang, key: Parameters<typeof translate>[1], vars?: Record<string, string>) =>
  translate(language, key, vars);

async function openDialog(language: Lang = "en", waitForPickers = true) {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
  await user.click(await screen.findByRole("button", { name: tr(language, "tasks.newDuty") }));
  const dialog = await screen.findByRole("dialog");
  if (waitForPickers) {
    await within(dialog).findByRole("combobox", { name: tr(language, "tasks.form.assignToRole") });
  }
  return { user, dialog };
}

const roleSelect = (dialog: HTMLElement, language: Lang = "en") =>
  within(dialog).getByRole("combobox", { name: tr(language, "tasks.form.assignToRole") });
const workerSelect = (dialog: HTMLElement, language: Lang = "en") =>
  within(dialog).getByRole("combobox", { name: tr(language, "tasks.form.assignToWorker") });
const categorySelect = (dialog: HTMLElement, language: Lang = "en") =>
  within(dialog).getByRole("combobox", { name: tr(language, "tasks.form.categoryLabel") });
const createButton = (dialog: HTMLElement, language: Lang = "en") =>
  within(dialog).getByRole("button", { name: tr(language, "tasks.form.create") });

async function pick(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("duties-03 independent: the dialog in Telugu", () => {
  it("tells the manager to choose, blocks the submit, then preselects the Cleaner and names it", async () => {
    server.use(permissionsHandler(MANAGER_PERMISSIONS));
    const { user, dialog } = await openDialog("te");
    const required = "ఈ పనికి ఒక పాత్ర లేదా కార్మికుడిని ఎంచుకోండి.";
    expect(tr("te", "tasks.form.assignmentRequired")).toBe(required);
    expect(within(dialog).getByTestId("duty-assignment-required")).toHaveTextContent(required);
    expect(within(dialog).queryByTestId("duty-owner-only-note")).not.toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(tr("te", "tasks.form.titleLabel")), "దొడ్డి శుభ్రం");
    await user.click(createButton(dialog, "te"));
    await waitFor(() =>
      expect(within(dialog).getByTestId("duty-assignment-required")).toHaveAttribute(
        "role",
        "alert",
      ),
    );
    expect(posts).toHaveLength(0);

    await pick(user, categorySelect(dialog, "te"), enumLabel("taskCategory", "CLEANING", "te"));
    await waitFor(() => expect(roleSelect(dialog, "te")).toHaveTextContent("Cleaner"));
    expect(within(dialog).queryByTestId("duty-assignment-required")).not.toBeInTheDocument();
    await user.click(createButton(dialog, "te"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      category: "CLEANING",
      assigned_role_id: 13,
      assigned_user_id: null,
    });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Cleaner కోసం పని సృష్టించబడింది."),
    );
  });

  it("shows the owner the 'only you' note and greys out the read-only role in Telugu", async () => {
    const { user, dialog } = await openDialog("te");
    expect(within(dialog).getByTestId("duty-owner-only-note")).toHaveTextContent(
      "ఈ పని మీకు మాత్రమే కనిపిస్తుంది. ఏ టాబ్లెట్‌కూ వెళ్లదు.",
    );
    expect(within(dialog).queryByTestId("duty-assignment-required")).not.toBeInTheDocument();

    await user.click(roleSelect(dialog, "te"));
    const auditor = await screen.findByRole("option", { name: /Auditor \(read-only\)/ });
    expect(auditor).toHaveAttribute("aria-disabled", "true");
    expect(auditor).toHaveTextContent("ఈ పాత్ర పనులను పూర్తి చేయలేదు.");
  });
});

describe("duties-03 independent: a directory that fails to load", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/tasks/assignees", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
  });

  it("never lets the manager send a duty nobody gets, and recovers on retry", async () => {
    server.use(permissionsHandler(MANAGER_PERMISSIONS));
    const { user, dialog } = await openDialog("en", false);
    const retry = await within(dialog).findByRole("button", { name: "Retry assignments" });
    expect(within(dialog).queryByRole("combobox", { name: "Assign to role" })).toBeNull();
    expect(within(dialog).getByTestId("duty-assignment-required")).toHaveTextContent(
      "Choose a role or a worker for this duty.",
    );

    await user.type(within(dialog).getByLabelText("Title *"), "Mend the fence");
    await user.click(createButton(dialog));
    await waitFor(() =>
      expect(within(dialog).getByTestId("duty-assignment-required")).toHaveAttribute(
        "role",
        "alert",
      ),
    );
    expect(posts).toHaveLength(0);

    server.use(http.get("/api/tasks/assignees", () => HttpResponse.json(TASK_ASSIGNEES)));
    await user.click(retry);
    await within(dialog).findByRole("combobox", { name: "Assign to role" });
    await pick(user, workerSelect(dialog), "Ravi (Feeder)");
    await user.click(createButton(dialog));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ assigned_role_id: null, assigned_user_id: 21 });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Duty created for Ravi."));
  });

  it("still lets the owner create his own to-do", async () => {
    const { user, dialog } = await openDialog("en", false);
    await within(dialog).findByRole("button", { name: "Retry assignments" });
    expect(within(dialog).getByTestId("duty-owner-only-note")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Title *"), "Visit the Bodhan market");
    await user.click(createButton(dialog));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ assigned_role_id: null, assigned_user_id: null });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Duty created."));
  });
});

describe("duties-03 independent: preselection", () => {
  it("preselects nothing when the category's crew cannot complete duties", async () => {
    server.use(
      permissionsHandler(MANAGER_PERMISSIONS),
      http.get("/api/tasks/assignees", () =>
        HttpResponse.json({
          ...TASK_ASSIGNEES,
          roles: TASK_ASSIGNEES.roles.map((r) =>
            r.code === "CLEANER" ? { ...r, can_complete: false } : r,
          ),
          category_roles: { FEED: 12 },
        }),
      ),
    );
    const { user, dialog } = await openDialog();
    await pick(user, categorySelect(dialog), "Cleaning");
    expect(roleSelect(dialog)).toHaveTextContent("— none —");
    expect(within(dialog).getByTestId("duty-assignment-required")).toBeInTheDocument();
    await user.click(roleSelect(dialog));
    expect(await screen.findByRole("option", { name: /^Cleaner/ })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    await user.keyboard("{Escape}");
    // Sravan works in the Cleaner role: he is greyed out as well.
    await user.click(workerSelect(dialog));
    expect(await screen.findByRole("option", { name: /Sravan/ })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });

  it("keeps a duty the owner deliberately left unassigned, whatever the category does next", async () => {
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Check the borewell pump");
    await pick(user, categorySelect(dialog), "Cleaning");
    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("Cleaner"));
    expect(within(dialog).queryByTestId("duty-owner-only-note")).not.toBeInTheDocument();

    await pick(user, roleSelect(dialog), "— none —");
    expect(within(dialog).getByTestId("duty-owner-only-note")).toBeInTheDocument();
    await pick(user, categorySelect(dialog), "Feeding");
    expect(roleSelect(dialog)).toHaveTextContent("— none —");

    await user.click(createButton(dialog));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      category: "FEED",
      assigned_role_id: null,
      assigned_user_id: null,
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Duty created."));
  });

  it("preselects again after the dialog is closed and reopened", async () => {
    server.use(permissionsHandler(MANAGER_PERMISSIONS));
    const { user, dialog } = await openDialog();
    await pick(user, roleSelect(dialog), "Farm Manager");
    await pick(user, categorySelect(dialog), "Cleaning");
    expect(roleSelect(dialog)).toHaveTextContent("Farm Manager");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await user.click(screen.getByRole("button", { name: "New duty" }));
    const reopened = await screen.findByRole("dialog");
    await within(reopened).findByRole("combobox", { name: "Assign to role" });
    expect(roleSelect(reopened)).toHaveTextContent("— none —");
    await pick(user, categorySelect(reopened), "Cleaning");
    await waitFor(() => expect(roleSelect(reopened)).toHaveTextContent("Cleaner"));
  });

  it("preselects again after a duty was created with a hand-picked worker", async () => {
    server.use(permissionsHandler(MANAGER_PERMISSIONS));
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Trim the buck's hooves");
    await pick(user, workerSelect(dialog), "Sravan (Cleaner)");
    await user.click(createButton(dialog));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(toast.success).toHaveBeenCalledWith("Duty created for Sravan.");

    await user.click(screen.getByRole("button", { name: "New duty" }));
    const reopened = await screen.findByRole("dialog");
    await within(reopened).findByRole("combobox", { name: "Assign to role" });
    expect(workerSelect(reopened)).toHaveTextContent("— none —");
    await pick(user, categorySelect(reopened), "Feeding");
    await waitFor(() => expect(roleSelect(reopened)).toHaveTextContent("Feeder"));
  });
});

describe("duties-03 independent: the server has the last word", () => {
  it("shows the refusal for a role made read-only after the dialog loaded", async () => {
    server.use(
      permissionsHandler(MANAGER_PERMISSIONS),
      http.post("/api/tasks", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ detail: "This role cannot complete duties" }, { status: 400 });
      }),
    );
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Sweep the feed store");
    await pick(user, categorySelect(dialog), "Cleaning");
    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("Cleaner"));
    await user.click(createButton(dialog));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(
      await within(dialog).findByText(
        "This role cannot complete duties. Check the duty details, then try again.",
      ),
    ).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledWith("This role cannot complete duties.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("duties-03 independent: the manager's team board", () => {
  it("says whose each team duty is", async () => {
    server.use(
      permissionsHandler(MANAGER_PERMISSIONS),
      http.get("/api/tasks", () =>
        HttpResponse.json(
          board([
            taskRow({}),
            taskRow({
              id: 502,
              title: "Fill the hay racks",
              category: "FEED",
              assigned_role_id: 12,
              assigned_role_name: "Feeder",
              assigned_user_id: 21,
              assigned_user_name: "Ravi",
            }),
          ]),
        ),
      ),
    );
    renderWithProviders(
      <LanguageProvider>
        <TasksPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    const cleaning = within(table).getByText("Scrub the kidding pens").closest("tr") as HTMLElement;
    expect(cleaning).toHaveTextContent("Cleaner");
    const feeding = within(table).getByText("Fill the hay racks").closest("tr") as HTMLElement;
    expect(feeding).toHaveTextContent("Ravi");
    expect(feeding).toHaveTextContent("Feeder");
  });
});
