/**
 * ui-bug-01-port, independent tester (round 1): the owner's Plan and Money
 * notice on the Team page, aimed at what page.role-change-notice.test.tsx
 * does not pin:
 *
 * - a Give back refused as stale (another tab pressed Keep as is, which
 *   raises the role's revision) refetches, and a second Give back is built
 *   from the refreshed role: its expected_revision, not the old one;
 * - the title follows the role's current name (a renamed Farm Manager), in
 *   English and Telugu;
 * - Give back and Keep as is share one flight: a Keep pressed while a Give
 *   back is in flight sends nothing;
 * - a server failure (the API's opaque 500) never reports success, shows
 *   one message inline and as the scoped error toast, and leaves the buttons
 *   usable for a retry.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { FARM_MANAGER_PRESET, PLAN_AND_MONEY } from "@/test/fixtures/farm-manager-preset";
import { server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

import TeamPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  setCurrentFarmId(null);
});

const AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties";
const NEW_TEXT = `${AREAS}, and sees the whole team's duties. No money, planning or team admin.`;
const GIVE_BACK_TEXT = `${AREAS}, and sees the whole team's duties. Also sees money and planning; no team admin.`;
const STALE = "This role changed since you opened it; refresh before saving.";

const MANAGER = {
  id: 21,
  code: "MANAGER",
  name: "Farm Manager",
  description: NEW_TEXT,
  permissions: [...FARM_MANAGER_PRESET],
  revision: 3,
  member_count: 1,
};
const NOTICE = {
  notice_id: 501,
  role_id: MANAGER.id,
  kind: "manager_plan_and_money" as const,
  removed_permissions: [...PLAN_AND_MONEY],
  missing_permissions: [...PLAN_AND_MONEY],
  give_back_description: GIVE_BACK_TEXT,
};

function payload(role: typeof MANAGER, notices: (typeof NOTICE)[]) {
  return {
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
    roles: [role],
    permission_groups: [
      { group: "Finance", codes: ["finance.view"] },
      { group: "Simulation", codes: ["simulation.view"] },
    ],
    permission_labels: {
      "finance.view": "View transactions & P&L",
      "simulation.view": "View & run simulations",
    },
    role_changes: notices,
  };
}

async function renderLoaded(language: "en" | "te" = "en") {
  const user = userEvent.setup();
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <TeamPage />
      </LanguageProvider>,
    );
  } else {
    renderWithProviders(<TeamPage />);
  }
  await screen.findAllByText(TEST_USER.email);
  await waitFor(() =>
    expect(screen.getByTestId(`role-change-keep-${NOTICE.notice_id}`)).toBeEnabled(),
  );
  return { user };
}

function region(): HTMLElement {
  return screen.getByTestId(`role-change-notice-${NOTICE.notice_id}`);
}

describe("a stale Give back is retried from the refreshed role", () => {
  it("sends the refreshed revision on the second try and only then reports success", async () => {
    // Another tab pressed Keep as is? No: here a team admin's rename raised
    // the revision; the notice is still open and Give back must work again.
    let role = { ...MANAGER };
    let open = true;
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/team", () => HttpResponse.json(payload(role, open ? [NOTICE] : []))),
      http.put("/api/team/roles/:roleId", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        if (body.expected_revision !== role.revision) {
          return HttpResponse.json(
            { detail: STALE, code: "STALE_STATE_CONFLICT" },
            { status: 409 },
          );
        }
        role = {
          ...role,
          permissions: body.permissions as string[],
          description: String(body.description),
          revision: role.revision + 1,
        };
        open = false;
        return HttpResponse.json(role);
      }),
    );
    const { user } = await renderLoaded();
    // The server moved on after the page loaded.
    role = { ...role, name: "Supervisor", revision: role.revision + 1 };

    await user.click(within(region()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`));
    await within(region()).findByRole("alert");
    expect(toast.success).not.toHaveBeenCalled();
    // The refetch shows the role as it is now (its new name) before a retry.
    await screen.findByRole("region", { name: "Supervisor no longer sees Plan or Money" });
    await waitFor(() =>
      expect(within(region()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`)).toBeEnabled(),
    );

    await user.click(within(region()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`));
    await waitFor(() =>
      expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument(),
    );
    expect(bodies).toHaveLength(2);
    expect(bodies[0].expected_revision).toBe(MANAGER.revision);
    expect(bodies[1]).toEqual({
      name: "Supervisor",
      description: GIVE_BACK_TEXT,
      permissions: [...FARM_MANAGER_PRESET, ...PLAN_AND_MONEY],
      expected_revision: MANAGER.revision + 1,
    });
    expect(toast.success).toHaveBeenCalledTimes(1);
    expect(toast.success).toHaveBeenCalledWith(
      "Supervisor can see Plan and Money again.",
      scoped("team:roleChange:501"),
    );
  });
});

describe("the title follows the role's current name", () => {
  it.each([
    ["en", "Supervisor no longer sees Plan or Money", "Keep as is"],
    ["te", "Supervisor పాత్రకు ఇక ప్లాన్, డబ్బు లెక్కలు కనిపించవు", "ఇలాగే ఉంచండి"],
  ] as const)("names a renamed Farm Manager (%s)", async (language, title, keepLabel) => {
    server.use(
      http.get("/api/team", () =>
        HttpResponse.json(payload({ ...MANAGER, name: "Supervisor" }, [NOTICE])),
      ),
    );
    await renderLoaded(language);
    const found = screen.getByRole("region", { name: title });
    expect(within(found).getByRole("heading", { level: 2 })).toHaveTextContent(title);
    expect(within(found).getByRole("button", { name: keepLabel })).toBeEnabled();
    expect(found.textContent).not.toContain("Farm Manager");
  });
});

describe("Give back and Keep as is share one flight", () => {
  it("sends no dismiss while a Give back is in flight", async () => {
    let release: () => void = () => {};
    let puts = 0;
    let dismisses = 0;
    let open = true;
    server.use(
      http.get("/api/team", () => HttpResponse.json(payload(MANAGER, open ? [NOTICE] : []))),
      http.put("/api/team/roles/:roleId", async () => {
        puts += 1;
        await new Promise<void>((resolve) => (release = resolve));
        open = false;
        return HttpResponse.json({ ...MANAGER, revision: MANAGER.revision + 1 });
      }),
      http.post("/api/team/role-changes/:noticeId/dismiss", () => {
        dismisses += 1;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { user } = await renderLoaded();
    await user.click(within(region()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`));
    await waitFor(() => expect(puts).toBe(1));
    const keepButton = within(region()).getByTestId(`role-change-keep-${NOTICE.notice_id}`);
    expect(keepButton).toBeDisabled();
    await user.click(keepButton);
    await act(async () => release());
    await waitFor(() =>
      expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument(),
    );
    expect(dismisses).toBe(0);
    expect(puts).toBe(1);
    expect(toast.success).toHaveBeenCalledTimes(1);
  });
});

describe("a server failure", () => {
  it.each(["en", "te"] as const)(
    "never reports success and leaves Keep as is usable for a retry (%s)",
    async (language) => {
      let dismisses = 0;
      server.use(
        http.get("/api/team", () => HttpResponse.json(payload(MANAGER, [NOTICE]))),
        http.post("/api/team/role-changes/:noticeId/dismiss", () => {
          dismisses += 1;
          // The API's opaque 500 body (backend app/main.py).
          return HttpResponse.json({ detail: "Internal server error" }, { status: 500 });
        }),
      );
      const { user } = await renderLoaded(language);
      await user.click(within(region()).getByTestId(`role-change-keep-${NOTICE.notice_id}`));
      const alert = await within(region()).findByRole("alert");
      expect(alert.textContent?.trim()).not.toBe("");
      expect(toast.error).toHaveBeenCalledWith(alert.textContent, scoped("team:roleChange:501"));
      expect(toast.success).not.toHaveBeenCalled();
      await waitFor(() =>
        expect(within(region()).getByTestId(`role-change-keep-${NOTICE.notice_id}`)).toBeEnabled(),
      );
      await user.click(within(region()).getByTestId(`role-change-keep-${NOTICE.notice_id}`));
      await waitFor(() => expect(dismisses).toBe(2));
    },
  );
});
