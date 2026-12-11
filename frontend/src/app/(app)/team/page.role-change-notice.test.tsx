/**
 * ui-bug-01 (F1-F7, F12): the farm owner's one-time notice after data
 * migration b5d7f9a1c3e6 took Plan (simulation.view) and Money
 * (finance.view) off an unedited Farm Manager role.
 *
 * - Give back re-adds what the role still lacks through the ordinary role
 *   update (PUT /api/team/roles/{id}), with the server's true description and
 *   the role's current revision; Keep as is answers the notice (POST
 *   /api/team/role-changes/{notice_id}/dismiss). Both refetch the team.
 * - The words follow what is still missing: Plan and Money, only Plan, or
 *   only Money (a team admin may have given one back).
 * - Every refusal reads in the owner's language (useMutationError); a 404 or
 *   409 refetches first.
 * - Delegated team managers never see it, nor does a role that is gone, a
 *   notice of another kind, or one with nothing left to give back.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { FARM_MANAGER_PRESET, PLAN_AND_MONEY } from "@/test/fixtures/farm-manager-preset";
import { permissionsHandler, server, TEST_USER } from "@/test/msw-server";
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

const ROLE_MANAGER = {
  id: 13,
  code: "MANAGER",
  name: "Farm Manager",
  description: NEW_TEXT,
  permissions: [...FARM_MANAGER_PRESET],
  revision: 4,
  member_count: 1,
};
const ROLE_HELPER = {
  id: 11,
  code: null,
  name: "Helper",
  description: null,
  permissions: ["animals.view"],
  revision: 1,
  member_count: 0,
};
const NOTICE = {
  notice_id: 77,
  role_id: ROLE_MANAGER.id,
  kind: "manager_plan_and_money" as const,
  removed_permissions: [...PLAN_AND_MONEY],
  missing_permissions: [...PLAN_AND_MONEY],
  give_back_description: GIVE_BACK_TEXT,
};

const BODY_EN =
  "Planner, Simulation, Ops Simulation and Finance are no longer in this role's menu. " +
  "The farm's plans and money stay with you unless this role's work needs them.";
const SETTLED = "This role-change notice was already answered or no longer applies.";
const NOT_FOUND = "Role-change notice not found.";
const OWNER_ONLY = "Only the farm owner can answer role-change notices.";
const STALE = "This role changed since you opened it; refresh before saving.";
const CLOSED_EN =
  "This notice was already answered or no longer applies. The page now shows the role as it is.";
const CLOSED_TE =
  "ఈ పాత్ర మార్పుపై ఇప్పటికే నిర్ణయం తీసుకున్నారు, లేదా అది ఇక వర్తించదు. పాత్ర ఇప్పుడు ఎలా ఉందో పేజీ చూపిస్తుంది.";

function teamPayload(overrides: Record<string, unknown> = {}) {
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
    roles: [ROLE_HELPER, ROLE_MANAGER],
    permission_groups: [
      { group: "Animals", codes: ["animals.view"] },
      { group: "Finance", codes: ["finance.view"] },
      { group: "Simulation", codes: ["simulation.view"] },
    ],
    permission_labels: {
      "animals.view": "View animals",
      "finance.view": "View transactions & P&L",
      "simulation.view": "View & run simulations",
    },
    role_changes: [NOTICE],
    ...overrides,
  };
}

/** GET /api/team answers with the notice until `settled` flips; counts calls. */
function teamHandler(state: { settled: boolean; gets: number }, notice = NOTICE) {
  return http.get("/api/team", () => {
    state.gets += 1;
    return HttpResponse.json(
      state.settled
        ? teamPayload({
            role_changes: [],
            roles: [ROLE_HELPER, { ...ROLE_MANAGER, revision: ROLE_MANAGER.revision + 1 }],
          })
        : teamPayload({ role_changes: [notice] }),
    );
  });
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

function notice(): HTMLElement {
  return screen.getByTestId(`role-change-notice-${NOTICE.notice_id}`);
}

describe("F1/F2: the owner answers the notice", () => {
  it("shows what changed, by the role's own name, and Give back re-adds Plan and Money", async () => {
    const state = { settled: false, gets: 0 };
    let body: Record<string, unknown> | null = null;
    let roleId: string | null = null;
    let dismissed = false;
    server.use(
      teamHandler(state),
      http.put("/api/team/roles/:roleId", async ({ request, params }) => {
        roleId = String(params.roleId);
        body = (await request.json()) as Record<string, unknown>;
        state.settled = true;
        return HttpResponse.json({ ...ROLE_MANAGER, revision: ROLE_MANAGER.revision + 1 });
      }),
      http.post("/api/team/role-changes/:noticeId/dismiss", () => {
        dismissed = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { user } = await renderLoaded();

    const region = screen.getByRole("region", { name: "Farm Manager no longer sees Plan or Money" });
    expect(region).toBe(notice());
    expect(within(region).getByText(BODY_EN)).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: "Keep as is" })).toBeEnabled();
    expect(within(region).getByRole("button", { name: "Give back" })).toBeEnabled();

    await user.click(within(region).getByRole("button", { name: "Give back" }));
    await waitFor(() => expect(body).not.toBeNull());
    expect(roleId).toBe(String(ROLE_MANAGER.id));
    expect(body).toEqual({
      name: ROLE_MANAGER.name,
      description: GIVE_BACK_TEXT,
      permissions: [...FARM_MANAGER_PRESET, ...PLAN_AND_MONEY],
      expected_revision: ROLE_MANAGER.revision,
    });
    await waitFor(() =>
      expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument(),
    );
    expect(dismissed).toBe(false);
    expect(toast.success).toHaveBeenCalledWith(
      "Farm Manager can see Plan and Money again.",
      scoped("team:roleChange:77"),
    );
  });

  it("Keep as is answers the notice without touching the role", async () => {
    const state = { settled: false, gets: 0 };
    let dismissed: string | null = null;
    let put = false;
    server.use(
      teamHandler(state),
      http.post("/api/team/role-changes/:noticeId/dismiss", ({ params }) => {
        dismissed = String(params.noticeId);
        state.settled = true;
        return new HttpResponse(null, { status: 204 });
      }),
      http.put("/api/team/roles/:roleId", () => {
        put = true;
        return HttpResponse.json(ROLE_MANAGER);
      }),
    );
    const { user } = await renderLoaded();
    await user.click(within(notice()).getByRole("button", { name: "Keep as is" }));
    await waitFor(() => expect(dismissed).toBe(String(NOTICE.notice_id)));
    await waitFor(() =>
      expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument(),
    );
    expect(put).toBe(false);
    expect(toast.success).toHaveBeenCalledWith(
      "Farm Manager stays as it is now.",
      scoped("team:roleChange:77"),
    );
  });
});

describe("F3: a Telugu screen", () => {
  it("speaks Telugu end to end", async () => {
    const state = { settled: false, gets: 0 };
    server.use(
      teamHandler(state),
      http.post("/api/team/role-changes/:noticeId/dismiss", () => {
        state.settled = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { user } = await renderLoaded("te");
    const region = notice();
    expect(
      within(region).getByRole("heading", {
        name: "Farm Manager పాత్రకు ఇక ప్లాన్, డబ్బు లెక్కలు కనిపించవు",
      }),
    ).toBeInTheDocument();
    const body = within(region).getByText(/మెనూలో ఉండవు/);
    for (const word of ["ప్లానర్", "సిమ్యులేషన్", "ఆప్స్ సిమ్యులేషన్", "ఆర్థికం"]) {
      expect(body.textContent).toContain(word);
    }
    expect(within(region).getByRole("button", { name: "తిరిగి ఇవ్వండి" })).toBeInTheDocument();
    await user.click(within(region).getByRole("button", { name: "ఇలాగే ఉంచండి" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Farm Manager పాత్ర ఇప్పుడు ఉన్నట్టే ఉంటుంది.",
        scoped("team:roleChange:77"),
      ),
    );
  });

  it("says Give back's confirmation in Telugu", async () => {
    const state = { settled: false, gets: 0 };
    server.use(
      teamHandler(state),
      http.put("/api/team/roles/:roleId", () => {
        state.settled = true;
        return HttpResponse.json({ ...ROLE_MANAGER, revision: ROLE_MANAGER.revision + 1 });
      }),
    );
    const { user } = await renderLoaded("te");
    await user.click(within(notice()).getByRole("button", { name: "తిరిగి ఇవ్వండి" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Farm Manager పాత్రకు ప్లాన్, డబ్బు లెక్కలు మళ్లీ కనిపిస్తాయి.",
        scoped("team:roleChange:77"),
      ),
    );
  });
});

describe("F4/F5: refusals read in the owner's language", () => {
  it.each([
    ["en", 409, { detail: SETTLED, code: "LIFECYCLE_CONFLICT" }, CLOSED_EN, true],
    ["te", 409, { detail: SETTLED, code: "LIFECYCLE_CONFLICT" }, CLOSED_TE, true],
    ["en", 404, { detail: NOT_FOUND }, CLOSED_EN, true],
    ["te", 404, { detail: NOT_FOUND }, CLOSED_TE, true],
    ["en", 403, { detail: OWNER_ONLY, code: "PERMISSION_DENIED" }, "Only the farm owner can answer this notice.", false],
    [
      "te",
      403,
      { detail: OWNER_ONLY, code: "PERMISSION_DENIED" },
      "ఈ పాత్ర మార్పుపై ఫారం యజమాని మాత్రమే నిర్ణయం తీసుకోగలరు.",
      false,
    ],
  ] as const)(
    "Keep as is answered %s %s shows the mapped sentence inline and as a toast",
    async (language, status, payload, sentence, refetches) => {
      const state = { settled: false, gets: 0 };
      server.use(
        teamHandler(state),
        http.post("/api/team/role-changes/:noticeId/dismiss", () =>
          HttpResponse.json(payload, { status }),
        ),
      );
      const { user } = await renderLoaded(language);
      const before = state.gets;
      await user.click(within(notice()).getByTestId(`role-change-keep-${NOTICE.notice_id}`));
      expect(await within(notice()).findByText(sentence)).toHaveAttribute("role", "alert");
      expect(toast.error).toHaveBeenCalledWith(sentence, scoped("team:roleChange:77"));
      if (refetches) await waitFor(() => expect(state.gets).toBeGreaterThan(before));
      expect(toast.success).not.toHaveBeenCalled();
    },
  );

  it.each([
    ["en", "This changed elsewhere — reload the latest version and try again."],
    ["te", null],
  ] as const)(
    "a stale Give back (another tab kept it) shows the stale-state sentence (%s)",
    async (language, english) => {
      const state = { settled: false, gets: 0 };
      server.use(
        teamHandler(state),
        http.put("/api/team/roles/:roleId", () =>
          HttpResponse.json({ detail: STALE, code: "STALE_STATE_CONFLICT" }, { status: 409 }),
        ),
      );
      const { user } = await renderLoaded(language);
      const before = state.gets;
      await user.click(within(notice()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`));
      const alert = await within(notice()).findByRole("alert");
      expect(alert.textContent).not.toBe(STALE);
      if (english !== null) expect(alert.textContent).toBe(english);
      else expect(alert.textContent).toMatch(/[ఀ-౿]/);
      await waitFor(() => expect(state.gets).toBeGreaterThan(before));
      expect(toast.success).not.toHaveBeenCalled();
    },
  );
});

describe("F6: who and what never gets the notice", () => {
  it("is never shown to a delegated team manager", async () => {
    server.use(
      teamHandler({ settled: false, gets: 0 }),
      permissionsHandler([...FARM_MANAGER_PRESET, "team.manage"]),
    );
    renderWithProviders(<TeamPage />);
    await screen.findAllByText(TEST_USER.email);
    expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument();
  });

  it("renders a payload without role_changes", async () => {
    const payload: Record<string, unknown> = teamPayload();
    delete payload.role_changes;
    server.use(http.get("/api/team", () => HttpResponse.json(payload)));
    renderWithProviders(<TeamPage />);
    await screen.findAllByText(TEST_USER.email);
    expect(screen.queryByText(/no longer sees/)).not.toBeInTheDocument();
  });

  it("renders nothing for a role that is gone, another kind, or nothing missing", async () => {
    server.use(
      http.get("/api/team", () =>
        HttpResponse.json(
          teamPayload({
            role_changes: [
              { ...NOTICE, notice_id: 78, role_id: 999 },
              { ...NOTICE, notice_id: 79, kind: "some_other_kind" },
              { ...NOTICE, notice_id: 80, missing_permissions: [] },
              { ...NOTICE, notice_id: 81, missing_permissions: ["feeding.manage"] },
            ],
          }),
        ),
      ),
    );
    renderWithProviders(<TeamPage />);
    await screen.findAllByText(TEST_USER.email);
    for (const id of [78, 79, 80, 81]) {
      expect(screen.queryByTestId(`role-change-notice-${id}`)).not.toBeInTheDocument();
    }
  });

  it("keeps both buttons disabled while the team refetches", async () => {
    let release: () => void = () => {};
    let first = true;
    server.use(
      http.get("/api/team", async () => {
        if (!first) await new Promise<void>((resolve) => (release = resolve));
        first = false;
        return HttpResponse.json(teamPayload());
      }),
      http.put("/api/team/roles/:roleId", () =>
        HttpResponse.json({ detail: STALE, code: "STALE_STATE_CONFLICT" }, { status: 409 }),
      ),
    );
    const { user } = await renderLoaded();
    await user.click(within(notice()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`));
    await waitFor(() =>
      expect(within(notice()).getByTestId(`role-change-keep-${NOTICE.notice_id}`)).toBeDisabled(),
    );
    expect(within(notice()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`)).toBeDisabled();
    await act(async () => release());
    await waitFor(() =>
      expect(within(notice()).getByTestId(`role-change-keep-${NOTICE.notice_id}`)).toBeEnabled(),
    );
  });
});

describe("F7: double taps and farm switches", () => {
  it("sends one Give back for a double tap", async () => {
    const state = { settled: false, gets: 0 };
    let puts = 0;
    server.use(
      teamHandler(state),
      http.put("/api/team/roles/:roleId", async () => {
        puts += 1;
        await new Promise((resolve) => setTimeout(resolve, 30));
        state.settled = true;
        return HttpResponse.json({ ...ROLE_MANAGER, revision: ROLE_MANAGER.revision + 1 });
      }),
    );
    const { user } = await renderLoaded();
    const button = within(notice()).getByTestId(`role-change-give-back-${NOTICE.notice_id}`);
    await user.dblClick(button);
    await waitFor(() =>
      expect(screen.queryByTestId(`role-change-notice-${NOTICE.notice_id}`)).not.toBeInTheDocument(),
    );
    expect(puts).toBe(1);
  });

  it.each(["giveBack", "keep"] as const)(
    "says nothing on the new farm after a switch while %s is in flight",
    async (action) => {
      const state = { settled: false, gets: 0 };
      let release: () => void = () => {};
      let started = false;
      const hold = async () => {
        started = true;
        await new Promise<void>((resolve) => (release = resolve));
        return HttpResponse.json({ detail: SETTLED, code: "LIFECYCLE_CONFLICT" }, { status: 409 });
      };
      server.use(
        teamHandler(state),
        http.put("/api/team/roles/:roleId", hold),
        http.post("/api/team/role-changes/:noticeId/dismiss", hold),
      );
      const { user } = await renderLoaded();
      const testId =
        action === "giveBack"
          ? `role-change-give-back-${NOTICE.notice_id}`
          : `role-change-keep-${NOTICE.notice_id}`;
      await user.click(within(notice()).getByTestId(testId));
      await waitFor(() => expect(started).toBe(true));
      setCurrentFarmId("2");
      await act(async () => release());
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(toast.error).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    },
  );
});

describe("F12: a partly re-granted role", () => {
  it.each([
    [
      "Plan",
      ["simulation.view"],
      "Farm Manager no longer sees Plan",
      "Planner, Simulation and Ops Simulation are no longer in this role's menu. The farm's plans stay with you unless this role's work needs them.",
      "Farm Manager పాత్రకు ఇక ప్లాన్ పేజీలు కనిపించవు",
      "Finance",
    ],
    [
      "Money",
      ["finance.view"],
      "Farm Manager no longer sees Money",
      "Finance is no longer in this role's menu. The farm's money stays with you unless this role's work needs it.",
      "Farm Manager పాత్రకు ఇక డబ్బు లెక్కలు కనిపించవు",
      "Planner",
    ],
  ] as const)(
    "words the notice for %s only and gives back just that",
    async (_what, missing, title, body, teluguTitle, absent) => {
      const held = PLAN_AND_MONEY.filter((code) => !missing.includes(code as never));
      const partial = {
        ...NOTICE,
        missing_permissions: [...missing],
      };
      const role = { ...ROLE_MANAGER, permissions: [...FARM_MANAGER_PRESET, ...held] };
      let sent: Record<string, unknown> | null = null;
      const state = { settled: false, gets: 0 };
      server.use(
        http.get("/api/team", () =>
          HttpResponse.json(
            state.settled
              ? teamPayload({ role_changes: [], roles: [ROLE_HELPER, role] })
              : teamPayload({ role_changes: [partial], roles: [ROLE_HELPER, role] }),
          ),
        ),
        http.put("/api/team/roles/:roleId", async ({ request }) => {
          sent = (await request.json()) as Record<string, unknown>;
          state.settled = true;
          return HttpResponse.json(role);
        }),
      );
      const { user } = await renderLoaded();
      const region = screen.getByRole("region", { name: title });
      expect(within(region).getByText(body)).toBeInTheDocument();
      expect(region.textContent).not.toContain(absent);
      await user.click(within(region).getByRole("button", { name: "Give back" }));
      await waitFor(() => expect(sent).not.toBeNull());
      expect(sent!.permissions).toEqual([...FARM_MANAGER_PRESET, ...held, ...missing]);
      expect(new Set(sent!.permissions as string[]).size).toBe((sent!.permissions as string[]).length);
      expect(teluguTitle).toBeTruthy();
    },
  );

  it.each([
    [["simulation.view"], "Farm Manager పాత్రకు ఇక ప్లాన్ పేజీలు కనిపించవు", "ఆర్థికం"],
    [["finance.view"], "Farm Manager పాత్రకు ఇక డబ్బు లెక్కలు కనిపించవు", "ప్లానర్"],
  ] as const)("says the partial notice in Telugu (%s)", async (missing, title, absent) => {
    server.use(
      http.get("/api/team", () =>
        HttpResponse.json(teamPayload({ role_changes: [{ ...NOTICE, missing_permissions: [...missing] }] })),
      ),
    );
    await renderLoaded("te");
    const region = screen.getByRole("region", { name: title });
    expect(region.textContent).toContain("మెనూలో");
    expect(region.textContent).not.toContain(absent);
  });
});
