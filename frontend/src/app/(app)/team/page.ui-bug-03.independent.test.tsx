/**
 * ui-bug-03, independent tester: the role editor treats feeding.rations as a
 * feeding action that needs the feeding view, both ways.
 *
 * The implementer's case ticks rations on a NEW role. Here an EXISTING role
 * is edited: while rations is held the feeding view is locked on and says
 * which actions need it, it unlocks only once both actions are gone, and an
 * owner can take rations off a Farm Manager while he keeps the crew's
 * feeding work.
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

// The server's catalogue labels (feed-reorder-fu-01: feeding.rations names
// alert levels and the void's real rule).
const LABELS = {
  "feeding.view": "View feeding plan, recipes, inventory",
  "feeding.manage": "Record dispensing, mix batches, receive stock",
  "feeding.rations":
    "Set pen daily rations and feed-stock alert levels; with Record dispensing, correct any feeding entry",
};

const ROLE_MANAGER = {
  id: 21,
  code: "MANAGER",
  name: "Farm Manager",
  description: "Runs day-to-day operations end to end.",
  permissions: ["feeding.view", "feeding.manage", "feeding.rations"],
  revision: 6,
  member_count: 1,
};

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

const MEMBER_RAMESH = {
  id: 2,
  user_id: 31,
  email: "ramesh@example.com",
  name: "Ramesh",
  role_id: 21,
  role_name: "Farm Manager",
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
};

const TEAM = {
  memberships: [MEMBER_SELF, MEMBER_RAMESH],
  roles: [ROLE_MANAGER],
  permission_groups: [{ group: "Feeding", codes: Object.keys(LABELS) }],
  permission_labels: LABELS,
};

let putBody: Record<string, unknown> | null;

beforeEach(() => {
  putBody = null;
  server.use(
    http.get("/api/team", () => HttpResponse.json(TEAM)),
    http.put("/api/team/roles/:roleId", async ({ request }) => {
      putBody = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ ...ROLE_MANAGER, ...putBody, revision: 7 });
    }),
  );
});

async function openManagerEditor() {
  const user = userEvent.setup();
  renderWithProviders(<TeamPage />);
  expect((await screen.findAllByText(MEMBER_RAMESH.email)).length).toBeGreaterThan(0);
  const card = screen
    .getAllByText("Farm Manager")
    .map((el) => el.closest("div.rounded-xl") as HTMLElement | null)
    .find((el) => el && within(el).queryByRole("button", { name: "Edit" })) as HTMLElement;
  await user.click(within(card).getByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog");
  const box = (code: keyof typeof LABELS) =>
    within(dialog).getByRole("checkbox", { name: LABELS[code] });
  return { user, dialog, box };
}

// Base UI's checkbox is a span with role="checkbox": disabled is aria-disabled.

describe("ui-bug-03 independent: editing a role that sets rations", () => {
  it("locks the feeding view while rations or crew work need it", async () => {
    const { user, dialog, box } = await openManagerEditor();

    expect(box("feeding.rations")).toBeChecked();
    expect(box("feeding.view")).toBeChecked();
    expect(box("feeding.view")).toHaveAttribute("aria-disabled", "true");
    expect(dialog).toHaveTextContent(
      `Required by Record dispensing, mix batches, receive stock, ${LABELS["feeding.rations"]}.`,
    );

    // Crew work off: rations alone still holds the view.
    await user.click(box("feeding.manage"));
    expect(box("feeding.view")).toHaveAttribute("aria-disabled", "true");
    expect(dialog).toHaveTextContent(`Required by ${LABELS["feeding.rations"]}.`);

    // Rations off too: the view is free.
    await user.click(box("feeding.rations"));
    expect(box("feeding.view")).not.toHaveAttribute("aria-disabled", "true");
  });

  it("takes rations off the Farm Manager and keeps his crew feeding work", async () => {
    const { user, dialog, box } = await openManagerEditor();

    await user.click(box("feeding.rations"));
    expect(box("feeding.rations")).not.toBeChecked();
    expect(box("feeding.manage")).toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Save role" }));

    await waitFor(() => expect(putBody).not.toBeNull());
    const permissions = (putBody as { permissions: string[] } | null)?.permissions ?? [];
    expect([...permissions].sort()).toEqual(["feeding.manage", "feeding.view"]);
    expect(putBody).toMatchObject({ expected_revision: ROLE_MANAGER.revision });
  });
});
