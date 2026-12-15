/**
 * security-01: the owner's tablet-PIN dialog. A PIN rotation now signs the
 * worker out of this farm's tablets, and out of every device only when this
 * farm created the account and it has no other farm; the dialog's help says
 * so. A tablet PIN is set only on an active member who is not the owner: the
 * server's two refusals read as sentences in the owner's language, never as
 * the backend's English.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import {
  PIN_RESET_INACTIVE_DETAIL,
  PIN_RESET_OWNER_DETAIL,
} from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TeamPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.clearAllMocks();
});

const MEMBER_RAVI = {
  id: 2,
  user_id: 22,
  email: "ravi@example.com",
  name: "Ravi Kumar",
  role_id: 10,
  role_name: "Night Watch",
  is_active: true,
  can_reset_password: false,
  reset_password_block_reason: "This account must use self-service password recovery.",
  pin_set: true,
};

const TEAM_PAYLOAD = {
  memberships: [
    {
      id: 1,
      user_id: TEST_USER.id,
      email: TEST_USER.email,
      name: TEST_USER.name,
      role_id: null,
      role_name: null,
      is_active: true,
      can_reset_password: false,
      reset_password_block_reason: "This account must use self-service password recovery.",
      pin_set: false,
    },
    MEMBER_RAVI,
  ],
  roles: [
    {
      id: 10,
      code: null,
      name: "Night Watch",
      description: null,
      permissions: ["animals.view"],
      revision: 1,
      member_count: 1,
    },
  ],
  permission_groups: [{ group: "Animals", codes: ["animals.view"] }],
  permission_labels: { "animals.view": "View animals" },
};

type Lang = "en" | "te";

beforeEach(() => {
  server.use(http.get("/api/team", () => HttpResponse.json(TEAM_PAYLOAD)));
});

function raviRow(): HTMLElement {
  // The desktop table; the below-md card list repeats the same content.
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  const row = within(table).getByText(MEMBER_RAVI.email).closest("tr");
  expect(row).not.toBeNull();
  return row as HTMLElement;
}

async function openPinDialog(language: Lang) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <TeamPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText(MEMBER_RAVI.email)).length).toBeGreaterThan(0);
  await user.click(
    within(raviRow()).getByRole("button", { name: translate(language, "team.pin.reset") }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: translate(language, "team.pin.title", { name: MEMBER_RAVI.name }),
  });
  return { user, dialog };
}

describe("the tablet-PIN dialog (security-01)", () => {
  it("says the rotation reaches every device only for an account this farm controls", async () => {
    const { dialog } = await openPinDialog("en");
    expect(
      within(dialog).getByText(
        "This replaces the worker's tablet PIN for this farm and signs them out of this farm's tablets. " +
          "If this farm created their account and they have no other farm, it also signs them out " +
          "on every device. An active role is required for tablet sign-in. Workers still awaiting " +
          "their first password change must complete it before using a PIN. Share the new PIN privately.",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/revokes the worker's current sessions/)).toBeNull();
  });

  it.each([
    ["en", PIN_RESET_INACTIVE_DETAIL, "serverErrors.pinMembershipInactive"],
    ["te", PIN_RESET_INACTIVE_DETAIL, "serverErrors.pinMembershipInactive"],
    ["en", PIN_RESET_OWNER_DETAIL, "serverErrors.pinFarmOwner"],
    ["te", PIN_RESET_OWNER_DETAIL, "serverErrors.pinFarmOwner"],
  ] as const)(
    "shows a refused PIN in the owner's language (%s: %s)",
    async (language, detail, key) => {
      let calls = 0;
      server.use(
        http.post("/api/team/workers/:membershipId/reset-pin", () => {
          calls += 1;
          return HttpResponse.json({ detail }, { status: 400 });
        }),
      );
      const { user, dialog } = await openPinDialog(language);
      expect(within(dialog).getByText(translate(language, "team.pin.resetHelp"))).toBeInTheDocument();
      await user.type(
        within(dialog).getByLabelText(translate(language, "team.pin.label")),
        "84619372",
      );
      await user.click(
        within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }),
      );
      const sentence = translate(language, key);
      expect(await within(dialog).findByRole("alert")).toHaveTextContent(sentence);
      expect(within(dialog).queryByText(detail)).toBeNull();
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence));
      expect(toast.success).not.toHaveBeenCalled();
      expect(calls).toBe(1);
    },
  );
});
