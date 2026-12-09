/**
 * duties-03, independent tester (round 1): "See the whole team's duties"
 * (tasks.view_all) is an action on the duty view in the role editor, like
 * Create/Complete/Verify. Ticking it on a role ticks "View assigned duties"
 * and holds it; the owner can take the team view off the Farm Manager and
 * keep his own duty board, which is what the server stores.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TeamPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

// The server's labels (app/permissions.py PERMISSIONS).
const LABELS = {
  "tasks.view": "View assigned duties",
  "tasks.view_all": "See the whole team's duties",
  "tasks.create": "Create & assign duties",
  "tasks.complete": "Complete duties",
};

function role(id: number, code: string | null, name: string, permissions: string[]) {
  return { id, code, name, description: null, permissions, revision: 4, member_count: 1 };
}

const MANAGER = role(21, "MANAGER", "Farm Manager", [
  "tasks.view",
  "tasks.view_all",
  "tasks.create",
  "tasks.complete",
]);
const CLEANER = role(22, "CLEANER", "Cleaner", ["tasks.view", "tasks.complete"]);

const MEMBER_SELF = {
  id: 1,
  user_id: TEST_USER.id,
  email: TEST_USER.email,
  name: TEST_USER.name,
  role_id: null,
  role_name: null,
  is_active: true,
  can_reset_password: false,
  reset_password_block_reason: "This account must use self-service password recovery.",
};

const MEMBER_RAJU = {
  id: 2,
  user_id: 31,
  email: "raju@example.com",
  name: "Raju",
  role_id: 21,
  role_name: "Farm Manager",
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
};

let putBody: Record<string, unknown> | null;

beforeEach(() => {
  putBody = null;
  server.use(
    http.get("/api/team", () =>
      HttpResponse.json({
        memberships: [MEMBER_SELF, MEMBER_RAJU],
        roles: [MANAGER, CLEANER],
        permission_groups: [{ group: "Tasks / duties", codes: Object.keys(LABELS) }],
        permission_labels: LABELS,
      }),
    ),
    http.put("/api/team/roles/:roleId", async ({ request, params }) => {
      putBody = (await request.json()) as Record<string, unknown>;
      const base = Number(params.roleId) === MANAGER.id ? MANAGER : CLEANER;
      return HttpResponse.json({ ...base, ...putBody, revision: 5 });
    }),
  );
});

async function openEditor(roleName: string) {
  const user = userEvent.setup();
  renderWithProviders(<TeamPage />);
  expect((await screen.findAllByText(MEMBER_RAJU.email)).length).toBeGreaterThan(0);
  const card = screen
    .getAllByText(roleName)
    .map((el) => el.closest("div.rounded-xl") as HTMLElement | null)
    .find((el) => el && within(el).queryByRole("button", { name: "Edit" })) as HTMLElement;
  await user.click(within(card).getByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog");
  const box = (code: keyof typeof LABELS) =>
    within(dialog).getByRole("checkbox", { name: LABELS[code] });
  return { user, dialog, box };
}

describe("duties-03 independent: the team view in the role editor", () => {
  it("holds the duty view on while the Farm Manager keeps the team view", async () => {
    const { dialog, box } = await openEditor("Farm Manager");
    expect(box("tasks.view_all")).toBeChecked();
    expect(box("tasks.view")).toBeChecked();
    expect(box("tasks.view")).toHaveAttribute("aria-disabled", "true");
    expect(dialog).toHaveTextContent("See the whole team's duties");
  });

  it("ticks the duty view when the team view is given to a role", async () => {
    const { user, box } = await openEditor("Cleaner");
    expect(box("tasks.view_all")).not.toBeChecked();
    await user.click(box("tasks.complete"));
    await user.click(box("tasks.view"));
    expect(box("tasks.view")).not.toBeChecked();
    await user.click(box("tasks.view_all"));
    expect(box("tasks.view_all")).toBeChecked();
    expect(box("tasks.view")).toBeChecked();
    expect(box("tasks.view")).toHaveAttribute("aria-disabled", "true");
  });

  it("takes the team view off the Farm Manager and keeps his own duty board", async () => {
    const { user, dialog, box } = await openEditor("Farm Manager");
    await user.click(box("tasks.view_all"));
    expect(box("tasks.view_all")).not.toBeChecked();
    expect(box("tasks.view")).toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: /save/i }));
    await waitFor(() => expect(putBody).not.toBeNull());
    const sent = (putBody?.permissions as string[]).slice().sort();
    expect(sent).toEqual(["tasks.complete", "tasks.create", "tasks.view"]);
  });
});
