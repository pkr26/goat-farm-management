/**
 * security-02: the Team page lists the farm's enrolled shared tablets and
 * revokes one.
 *
 * A tablet a manager set up at /worker/login keeps its own sign-in allowance
 * on the server, so traffic from elsewhere cannot stop its name list
 * loading. The owner sees each such tablet here (who set it up, when it was
 * last used, which one is this device) and revokes one no longer in use.
 * Revoking says what it does and what it does not: workers can still sign in
 * on that tablet with their PINs.
 */

import { configure, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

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
  configure({ asyncUtilTimeout: 3000 });
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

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
    },
  ],
  roles: [],
  permission_groups: [{ group: "Team", codes: ["team.manage"] }],
  permission_labels: { "team.manage": "Manage team, roles & passwords" },
};

type Tablet = {
  id: number;
  farm_id: number;
  label: string | null;
  created_at: string;
  created_by_name: string | null;
  last_seen_at: string | null;
  this_device: boolean;
};

const SHED: Tablet = {
  id: 7,
  farm_id: 1,
  label: "Shed tablet",
  created_at: "2026-12-01T05:30:00",
  created_by_name: "Test Owner",
  last_seen_at: "2026-12-10T02:00:00",
  this_device: false,
};
const KIDDING: Tablet = {
  id: 8,
  farm_id: 1,
  label: null,
  created_at: "2026-12-05T05:30:00",
  created_by_name: "Ravi Kumar",
  last_seen_at: null,
  this_device: true,
};

let tablets: Tablet[];
let revoked: string[];

beforeEach(() => {
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  tablets = [KIDDING, SHED];
  revoked = [];
  server.use(
    http.get("/api/team", () => HttpResponse.json(TEAM_PAYLOAD)),
    http.get("/api/team/tablets", () => HttpResponse.json({ items: tablets })),
    http.delete("/api/team/tablets/:id", ({ params }) => {
      revoked.push(String(params.id));
      tablets = tablets.filter((tablet) => String(tablet.id) !== String(params.id));
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

function renderTeam(language: "en" | "te" = "en") {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <TeamPage />
    </LanguageProvider>,
  );
}

describe("the Team page's tablets card (security-02)", () => {
  it.each(["en", "te"] as const)(
    "lists each enrolled tablet with who set it up, its last use and this device (%s)",
    async (language) => {
      renderTeam(language);
      const card = await screen.findByTestId("team-tablets");
      expect(card).toHaveTextContent(translate(language, "team.tablets.title"));
      const rows = await within(card).findAllByTestId(/^team-tablet-\d+$/);
      expect(rows.map((row) => row.getAttribute("data-testid"))).toEqual([
        "team-tablet-8",
        "team-tablet-7",
      ]);
      const kidding = within(card).getByTestId("team-tablet-8");
      expect(kidding).toHaveTextContent(translate(language, "team.tablets.name", { id: 8 }));
      expect(kidding).toHaveTextContent(translate(language, "team.tablets.thisDevice"));
      expect(kidding).toHaveTextContent(translate(language, "team.tablets.notUsedYet"));
      expect(kidding).toHaveTextContent("Ravi Kumar");
      const shed = within(card).getByTestId("team-tablet-7");
      expect(shed).toHaveTextContent("Shed tablet");
      expect(shed).toHaveTextContent("Test Owner");
      expect(shed).not.toHaveTextContent(translate(language, "team.tablets.thisDevice"));
      expect(shed).not.toHaveTextContent(translate(language, "team.tablets.notUsedYet"));
    },
  );

  it("revokes one tablet after a confirm that says PINs still work, then lists the rest", async () => {
    const user = userEvent.setup();
    renderTeam("en");
    const shed = await screen.findByTestId("team-tablet-7");
    await user.click(within(shed).getByRole("button", { name: "Revoke" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(translate("en", "team.tablets.revokeTitle"));
    expect(dialog).toHaveTextContent(translate("en", "team.tablets.revokeBody"));
    expect(revoked).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: translate("en", "team.tablets.revokeConfirm") }));

    await waitFor(() => expect(revoked).toEqual(["7"]));
    await waitFor(() => expect(screen.queryByTestId("team-tablet-7")).not.toBeInTheDocument());
    expect(screen.getByTestId("team-tablet-8")).toBeInTheDocument();
    expect(toast.success).toHaveBeenCalledWith(translate("en", "team.tablets.revoked"));
  });

  it("cancelling the confirm revokes nothing", async () => {
    const user = userEvent.setup();
    renderTeam("en");
    const shed = await screen.findByTestId("team-tablet-7");
    await user.click(within(shed).getByRole("button", { name: "Revoke" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(revoked).toEqual([]);
    expect(screen.getByTestId("team-tablet-7")).toBeInTheDocument();
  });

  it("says how to set one up when none is enrolled", async () => {
    tablets = [];
    renderTeam("en");
    const card = await screen.findByTestId("team-tablets");
    expect(await within(card).findByText(translate("en", "team.tablets.empty"))).toBeInTheDocument();
  });

  it("shows a failed load as an error with Retry, not as 'none set up'", async () => {
    let reads = 0;
    server.use(
      http.get("/api/team/tablets", () => {
        reads += 1;
        return reads === 1
          ? HttpResponse.json({ detail: "Service unavailable" }, { status: 503 })
          : HttpResponse.json({ items: [SHED] });
      }),
    );
    const user = userEvent.setup();
    renderTeam("en");
    const card = await screen.findByTestId("team-tablets");
    const alert = await within(card).findByRole("alert");
    expect(alert).toHaveTextContent(translate("en", "team.tablets.loadFailed"));
    expect(within(card).queryByText(translate("en", "team.tablets.empty"))).not.toBeInTheDocument();
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(card).findByTestId("team-tablet-7")).toBeInTheDocument();
  });
});
