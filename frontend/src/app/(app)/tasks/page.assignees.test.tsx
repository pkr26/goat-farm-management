/**
 * duties-03 (be-tasks-2, fe-operations-4, UI-070): the New-duty dialog always
 * offers the role and worker pickers from GET /api/tasks/assignees, for every
 * duty creator. The Farm Manager (tasks.create, no team.manage) used to get no
 * pickers and a duty that silently became the owner's own to-do, so it never
 * reached a tablet.
 *
 * - The category preselects the role its generated duties route to (Cleaning
 *   → Cleaner, Feeding → Feeder) until the user picks one; Other has none.
 * - Anyone but the owner must choose a role or a worker: the dialog says so
 *   before the submit and blocks it.
 * - The owner who leaves both empty is told "Only you will see this duty".
 * - Roles (and workers in roles) that cannot complete duties are greyed out.
 * - The success toast names who the duty went to.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { toast } from "@/lib/toast";
import { farmToday } from "@/lib/format";
import { mapServerError } from "@/lib/server-error-phrases";
import { translate, type TFn } from "@/lib/i18n";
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
  // jsdom lacks the pointer-capture / observer APIs Base UI Select relies on.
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

type User = ReturnType<typeof userEvent.setup>;

/** The Farm Manager preset's duty rights: no team.manage. */
const MANAGER_PERMISSIONS = [
  "dashboard.view",
  "tasks.view",
  "tasks.view_all",
  "tasks.create",
  "tasks.complete",
  "tasks.verify",
];

const EMPTY_BOARD = {
  today: [],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  today_total: 0,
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

function createdTask(body: Record<string, unknown>): TaskOut {
  const roleId = body.assigned_role_id as number | null;
  const userId = body.assigned_user_id as number | null;
  const member = TASK_ASSIGNEES.members.find((m) => m.user_id === userId);
  const role = TASK_ASSIGNEES.roles.find((r) => r.id === (roleId ?? member?.role_id));
  return {
    id: 70,
    title: String(body.title),
    title_key: null,
    title_args: {},
    due_date: farmToday(),
    status: "PENDING",
    category: body.category as TaskOut["category"],
    auto_generated: false,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: role?.id ?? null,
    assigned_user_id: userId,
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
    assigned_role_name: role?.name ?? null,
    assigned_user_name: member?.label ?? null,
    action_url: null,
  };
}

let createBody: Record<string, unknown> | null;
let teamCalls: number;

beforeEach(() => {
  createBody = null;
  teamCalls = 0;
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(EMPTY_BOARD)),
    http.get("/api/team", () => {
      teamCalls += 1;
      return HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 });
    }),
    http.get("/api/animals", () => HttpResponse.json({ animals: [], total: 0 })),
    http.post("/api/tasks", async ({ request }) => {
      createBody = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(createdTask(createBody), { status: 201 });
    }),
  );
});

async function openDialog() {
  const user = userEvent.setup();
  renderWithProviders(<TasksPage />);
  await screen.findByRole("tab", { name: "Today (0)" });
  await user.click(screen.getByRole("button", { name: "New duty" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByLabelText("Assign to role");
  return { user, dialog };
}

const roleSelect = (dialog: HTMLElement) =>
  within(dialog).getByRole("combobox", { name: /assign to role/i });
const workerSelect = (dialog: HTMLElement) =>
  within(dialog).getByRole("combobox", { name: /assign to worker/i });
const categorySelect = (dialog: HTMLElement) =>
  within(dialog).getByRole("combobox", { name: "Category" });

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("New duty as the Farm Manager (no team.manage)", () => {
  beforeEach(() => {
    server.use(permissionsHandler(MANAGER_PERMISSIONS));
  });

  it("shows the role and worker pickers from the duty directory, never /api/team", async () => {
    const { dialog } = await openDialog();
    expect(roleSelect(dialog)).toBeInTheDocument();
    expect(workerSelect(dialog)).toBeInTheDocument();
    expect(teamCalls).toBe(0);
  });

  it("preselects the Cleaner for a cleaning duty and posts that role", async () => {
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Clean kidding pens");
    await pickOption(user, categorySelect(dialog), "Cleaning");

    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("Cleaner"));
    expect(within(dialog).queryByTestId("duty-assignment-required")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create duty" }));

    await waitFor(() => expect(createBody).not.toBeNull());
    expect(createBody).toMatchObject({
      category: "CLEANING",
      assigned_role_id: 13,
      assigned_user_id: null,
    });
    // The toast names who the duty went to.
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Duty created for Cleaner."),
    );
  });

  it("follows the category until the user picks a role", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, categorySelect(dialog), "Feeding");
    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("Feeder"));
    // Other routes nowhere: the role goes back to none.
    await pickOption(user, categorySelect(dialog), "Other");
    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("— none —"));

    // Once the user chooses, the category no longer moves the role.
    await pickOption(user, roleSelect(dialog), "Farm Manager");
    await pickOption(user, categorySelect(dialog), "Cleaning");
    expect(roleSelect(dialog)).toHaveTextContent("Farm Manager");
  });

  it("blocks a manager's Other duty with nobody assigned and says why before the submit", async () => {
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Fix water trough float");

    // Category Other has no role: the dialog asks for one up front.
    expect(categorySelect(dialog)).toHaveTextContent("Other");
    expect(roleSelect(dialog)).toHaveTextContent("— none —");
    expect(within(dialog).getByTestId("duty-assignment-required")).toHaveTextContent(
      "Choose a role or a worker for this duty.",
    );
    expect(within(dialog).queryByTestId("duty-owner-only-note")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Create duty" }));
    expect(
      await within(dialog).findByRole("alert"),
    ).toHaveTextContent("Choose a role or a worker for this duty.");
    expect(createBody).toBeNull();

    // Naming a worker clears it and the duty goes to him.
    await pickOption(user, workerSelect(dialog), "Sravan (Cleaner)");
    expect(within(dialog).queryByTestId("duty-assignment-required")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create duty" }));
    await waitFor(() => expect(createBody).not.toBeNull());
    expect(createBody).toMatchObject({ assigned_role_id: null, assigned_user_id: 22 });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Duty created for Sravan."),
    );
  });

  it("greys out the read-only role and its worker", async () => {
    const { user, dialog } = await openDialog();
    await user.click(roleSelect(dialog));
    const auditor = await screen.findByRole("option", { name: /Auditor \(read-only\)/ });
    expect(auditor).toHaveAttribute("aria-disabled", "true");
    expect(auditor).toHaveTextContent("This role cannot complete duties.");
    expect(screen.getByRole("option", { name: "Cleaner" })).not.toHaveAttribute(
      "aria-disabled",
      "true",
    );
    await user.keyboard("{Escape}");

    await user.click(workerSelect(dialog));
    const lakshmi = await screen.findByRole("option", { name: /Lakshmi/ });
    expect(lakshmi).toHaveAttribute("aria-disabled", "true");
  });
});

describe("New duty as the owner", () => {
  it("tells the owner that a duty nobody is assigned stays theirs alone", async () => {
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText("Title *"), "Call the bank");

    expect(within(dialog).getByTestId("duty-owner-only-note")).toHaveTextContent(
      "Only you will see this duty. It will not reach any tablet.",
    );
    expect(within(dialog).queryByTestId("duty-assignment-required")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Create duty" }));
    await waitFor(() => expect(createBody).not.toBeNull());
    expect(createBody).toMatchObject({ assigned_role_id: null, assigned_user_id: null });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Duty created."));
  });

  it("hides the note once a role is preselected by the category", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, categorySelect(dialog), "Cleaning");
    await waitFor(() => expect(roleSelect(dialog)).toHaveTextContent("Cleaner"));
    expect(within(dialog).queryByTestId("duty-owner-only-note")).not.toBeInTheDocument();
  });
});

describe("the API's assignment refusals read in the worker's language", () => {
  it.each([
    ["Choose a role or a worker for this duty", "tasks.form.assignmentRequired"],
    ["This role cannot complete duties", "tasks.form.cannotComplete"],
  ] as const)("maps %j", (detail, key) => {
    const te: TFn = (k, vars) => translate("te", k, vars);
    expect(mapServerError(te, detail, 400)).toBe(te(key));
    expect(te(key)).not.toBe(translate("en", key));
  });
});
