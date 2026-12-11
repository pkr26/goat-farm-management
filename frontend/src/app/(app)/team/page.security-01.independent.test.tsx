/**
 * security-01, independent tester: the owner's tablet-PIN controls on the
 * Team page. A PIN is set only on an active member who is not the owner, so
 * the page must not offer it elsewhere; the dialog's help must describe the
 * new, farm-scoped sign-out in both languages; and a save on a member whose
 * account this farm does not control still reads as saved and refreshes the
 * roster.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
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

type Lang = "en" | "te";

const SELF_SERVICE = "This account must use self-service password recovery.";

const OWNER_ROW = {
  id: 1,
  user_id: TEST_USER.id,
  email: TEST_USER.email,
  name: TEST_USER.name,
  role_id: 10,
  role_name: "Night Watch",
  is_active: true,
  can_reset_password: false,
  reset_password_block_reason: SELF_SERVICE,
  pin_set: false,
};

/** Runs another farm too: this farm does not control the account. */
const ACTIVE_ROW = {
  id: 2,
  user_id: 22,
  email: "lakshmi@example.com",
  name: "Lakshmi Devi",
  role_id: 10,
  role_name: "Night Watch",
  is_active: true,
  can_reset_password: false,
  reset_password_block_reason: SELF_SERVICE,
  pin_set: true,
};

/** Left the farm: deactivated, so no tablet PIN until reactivated. */
const INACTIVE_ROW = {
  id: 3,
  user_id: 33,
  email: "srinu@example.com",
  name: "Srinu",
  role_id: 10,
  role_name: "Night Watch",
  is_active: false,
  can_reset_password: false,
  reset_password_block_reason: "Reactivate this membership before resetting the password.",
  pin_set: true,
};

function payload(memberships: readonly object[]) {
  return {
    memberships,
    roles: [
      {
        id: 10,
        code: null,
        name: "Night Watch",
        description: null,
        permissions: ["animals.view"],
        revision: 1,
        member_count: memberships.length,
      },
    ],
    permission_groups: [{ group: "Animals", codes: ["animals.view"] }],
    permission_labels: { "animals.view": "View animals" },
  };
}

let teamReads = 0;

beforeEach(() => {
  teamReads = 0;
  server.use(
    http.get("/api/team", () => {
      teamReads += 1;
      return HttpResponse.json(payload([OWNER_ROW, ACTIVE_ROW, INACTIVE_ROW]));
    }),
  );
});

function desktopRow(email: string): HTMLElement {
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  expect(table).not.toBeNull();
  const row = within(table).getByText(email).closest("tr");
  expect(row).not.toBeNull();
  return row as HTMLElement;
}

async function renderTeam(language: Lang) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <TeamPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText(ACTIVE_ROW.email)).length).toBeGreaterThan(0);
  return user;
}

function pinButtonNames(language: Lang) {
  return [translate(language, "team.pin.set"), translate(language, "team.pin.reset")];
}

describe("tablet-PIN controls on the Team page (security-01, independent)", () => {
  it.each(["en", "te"] as const)(
    "offers the PIN only on an active member who is not the owner (%s)",
    async (language) => {
      await renderTeam(language);
      const [setName, resetName] = pinButtonNames(language);
      // The owner's own row: never a PIN control (the server refuses it).
      const ownerRow = desktopRow(OWNER_ROW.email);
      expect(within(ownerRow).queryByRole("button", { name: setName })).toBeNull();
      expect(within(ownerRow).queryByRole("button", { name: resetName })).toBeNull();
      // A deactivated member: shown, but disabled until reactivated.
      const inactive = within(desktopRow(INACTIVE_ROW.email)).getByRole("button", {
        name: resetName,
      });
      expect(inactive).toBeDisabled();
      // An active member on another farm too: this farm may still rotate its PIN.
      const active = within(desktopRow(ACTIVE_ROW.email)).getByRole("button", {
        name: resetName,
      });
      expect(active).toBeEnabled();
    },
  );

  it("drops the old 'revokes every session' wording in both languages", () => {
    const en = translate("en", "team.pin.resetHelp");
    const te = translate("te", "team.pin.resetHelp");
    expect(en).not.toMatch(/revokes the worker's current sessions/);
    expect(te).not.toContain("ప్రస్తుత ప్రవేశ సెషన్‌లను రద్దు చేస్తుంది");
    // Both name the always-true scope (this farm's tablets) and the
    // conditional one (every device), in that order.
    expect(en.indexOf("this farm's tablets")).toBeGreaterThan(-1);
    expect(en.indexOf("every device")).toBeGreaterThan(en.indexOf("this farm's tablets"));
    expect(te.indexOf("ఈ ఫారం టాబ్లెట్‌లలో")).toBeGreaterThan(-1);
    expect(te.indexOf("అన్ని పరికరాల్లోనూ")).toBeGreaterThan(te.indexOf("ఈ ఫారం టాబ్లెట్‌లలో"));
    expect(te).not.toBe(en);
  });

  it.each(["en", "te"] as const)(
    "saves a PIN on a member this farm does not control, says so and refreshes the roster (%s)",
    async (language) => {
      const bodies: unknown[] = [];
      const paths: string[] = [];
      server.use(
        http.post("/api/team/workers/:membershipId/reset-pin", async ({ request, params }) => {
          bodies.push(await request.json());
          paths.push(String(params.membershipId));
          return HttpResponse.json({ ...ACTIVE_ROW, pin_set: true });
        }),
      );
      const user = await renderTeam(language);
      const [, resetName] = pinButtonNames(language);
      await user.click(
        within(desktopRow(ACTIVE_ROW.email)).getByRole("button", { name: resetName }),
      );
      const dialog = await screen.findByRole("dialog", {
        name: translate(language, "team.pin.title", { name: ACTIVE_ROW.name }),
      });
      expect(within(dialog).getByText(translate(language, "team.pin.resetHelp"))).toBeInTheDocument();
      const readsBefore = teamReads;
      await user.type(
        within(dialog).getByLabelText(translate(language, "team.pin.label")),
        "73915284",
      );
      await user.click(
        within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }),
      );
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(translate(language, "team.pin.saved")),
      );
      expect(toast.error).not.toHaveBeenCalled();
      expect(bodies).toEqual([{ pin: "73915284" }]);
      expect(paths).toEqual([String(ACTIVE_ROW.id)]);
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(teamReads).toBeGreaterThan(readsBefore));
    },
  );
});
