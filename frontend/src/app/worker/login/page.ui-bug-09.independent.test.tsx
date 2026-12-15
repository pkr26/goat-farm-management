/**
 * ui-bug-09, independent tests (tester): the shared tablet on a server with
 * tablet sign-in switched off, driven through the REAL AuthProvider and the
 * real worker shell rather than a mocked useAuth.
 *
 * What the implementer's tests leave out: the farm the setup sign-in really
 * selects (so the capabilities read carries the manager's bearer and a farm),
 * the TOTP path, no farm being offered before the server has answered, a
 * failed capabilities read leaving the setup as it was before the fix, no
 * permissions read from the PIN door after pinning, and a pinned tablet on a
 * switched-off server that can still be unpinned.
 */

import { QueryClient } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TokenOut } from "@/api/generated/models";
import { authSessionEpochValue, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth, type AuthState } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { ALL_PERMISSIONS, server, TEST_CAPABILITIES } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "../layout";
import WorkerLoginPage from "./page";

const { replace, router } = vi.hoisted(() => {
  const replace = vi.fn();
  return { replace, router: { replace, push: vi.fn(), prefetch: vi.fn() } };
});
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

type Lang = "en" | "te";

const MANAGER: TokenOut = {
  access_token: "manager-grant",
  token_type: "bearer",
  user: { id: 11, email: "manager@farm.in", name: "Manager", must_change_password: false },
};
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const TABLET_FARM_KEY = "herdly.tabletFarm";

let permissionReads: { bearer: string | null; farm: string | null }[];
let revocations: (string | null)[];

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

function permissionsAnswer(roster: boolean) {
  return {
    is_owner: true,
    permissions: ALL_PERMISSIONS,
    capabilities: { ...TEST_CAPABILITIES, worker_roster: roster },
  };
}

/** The permissions read, recording who asked and for which farm. */
function permissionsHandler(answer: (request: Request) => Promise<Response> | Response) {
  return http.get("/api/auth/permissions", ({ request }) => {
    permissionReads.push({
      bearer: request.headers.get("Authorization"),
      farm: request.headers.get("X-Farm-Id"),
    });
    return answer(request);
  });
}

beforeEach(() => {
  localStorage.clear();
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  permissionReads = [];
  revocations = [];
  server.use(
    // The tablet starts with nobody signed in.
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.post("/api/auth/login", () => HttpResponse.json(MANAGER)),
    http.post("/api/auth/totp/challenge", () => HttpResponse.json(MANAGER)),
    http.post("/api/auth/logout-session", ({ request }) => {
      revocations.push(request.headers.get("Authorization"));
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({
        items: [{ membership_id: 21, display_name: "Lakshmi" }],
        next_after_membership_id: null,
      }),
    ),
  );
});

async function renderTablet(language: Lang = "en") {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <WorkerShell>
        <WorkerLoginPage />
      </WorkerShell>
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

async function managerSetup(language: Lang, mode: "password" | "mfa" = "password") {
  if (mode === "mfa") {
    server.use(http.post("/api/auth/login", () => HttpResponse.json({ mfa_token: "manager-challenge" })));
  }
  await renderTablet(language);
  const user = userEvent.setup();
  await user.click(await screen.findByTestId("worker-setup-start"));
  await user.type(screen.getByLabelText(translate(language, "worker.setup.email")), "manager@farm.in");
  await user.type(
    screen.getByLabelText(translate(language, "worker.setup.password")),
    "manager-password-1234",
  );
  await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
  if (mode === "mfa") {
    await user.type(
      await screen.findByLabelText(translate(language, "worker.setup.code")),
      "123456",
    );
    await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
  }
  return user;
}

describe("Set up this tablet through a real manager sign-in (ui-bug-09)", () => {
  it.each([
    ["en", "password"],
    ["te", "mfa"],
  ] as const)(
    "on a server with tablet sign-in off: stops before pinning, and Cancel ends the setup grant (%s, %s)",
    async (language, mode) => {
      server.use(permissionsHandler(() => HttpResponse.json(permissionsAnswer(false))));
      const user = await managerSetup(language, mode);

      const refusal = await screen.findByTestId("worker-setup-roster-disabled");
      expect(refusal).toHaveTextContent(translate(language, "worker.roster.disabled"));
      expect(refusal).toHaveAttribute("role", "alert");
      expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
      expect(screen.queryByTestId("setup-farm-3")).not.toBeInTheDocument();
      // The read went out as the setup manager, for the farm the sign-in selected.
      expect(permissionReads).toContainEqual({ bearer: "Bearer manager-grant", farm: "3" });
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();

      await user.click(screen.getByRole("button", { name: translate(language, "common.cancel") }));
      await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
      expect(await screen.findByTestId("worker-setup-start")).toBeInTheDocument();
    },
  );

  it("offers no farm before the server has answered, then pins once it says sign-in is on", async () => {
    const answer = deferred<void>();
    server.use(
      permissionsHandler(async () => {
        await answer.promise;
        return HttpResponse.json(permissionsAnswer(true));
      }),
    );
    const user = await managerSetup("en");

    await screen.findByTestId("worker-setup-farms");
    await waitFor(() => expect(permissionReads.length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
    expect(screen.getByTestId("worker-setup-farms")).toHaveTextContent(translate("en", "common.loading"));

    answer.resolve();
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });

  it("offers no farm while a slow answer turns out to be 'off'", async () => {
    const answer = deferred<void>();
    server.use(
      permissionsHandler(async () => {
        await answer.promise;
        return HttpResponse.json(permissionsAnswer(false));
      }),
    );
    await managerSetup("en");
    await screen.findByTestId("worker-setup-farms");
    await waitFor(() => expect(permissionReads.length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();

    answer.resolve();
    expect(await screen.findByTestId("worker-setup-roster-disabled")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
  });

  it("keeps the setup as it was before the fix when the capabilities read fails", async () => {
    server.use(
      permissionsHandler(() => HttpResponse.json({ detail: "Unavailable" }, { status: 503 })),
    );
    const user = await managerSetup("en");

    // Nothing says sign-in is off, so the farms are offered and pinning works.
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    expect(screen.queryByTestId("worker-setup-roster-disabled")).not.toBeInTheDocument();
  });

  it("asks nothing of the permissions endpoint from the PIN door after pinning", async () => {
    server.use(permissionsHandler(() => HttpResponse.json(permissionsAnswer(true))));
    const user = await managerSetup("en");
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    const readsAtPin = permissionReads.length;
    // Every read so far was the setup manager's; none came without a session.
    expect(permissionReads.every((read) => read.bearer === "Bearer manager-grant")).toBe(true);

    await user.click(screen.getByRole("button", { name: "Lakshmi" }));
    await screen.findByTestId("worker-pin-pad");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(permissionReads.length).toBe(readsAtPin);
  });
});

describe("A pinned tablet on a server with tablet sign-in off (ui-bug-09)", () => {
  it.each(["en", "te"] as const)(
    "says so instead of a connection error, and can still be unpinned (%s)",
    async (language) => {
      localStorage.setItem(TABLET_FARM_KEY, "3");
      let rosterReads = 0;
      server.use(
        http.get("/api/auth/worker-roster", () => {
          rosterReads += 1;
          return HttpResponse.json(
            { detail: "Worker roster is disabled.", code: "FEATURE_DISABLED" },
            { status: 404 },
          );
        }),
      );
      await renderTablet(language);

      const disabled = await screen.findByTestId("worker-roster-disabled");
      expect(disabled).toHaveTextContent(translate(language, "worker.roster.disabled"));
      expect(screen.queryByText(translate(language, "worker.login.loadFailed"))).not.toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: translate(language, "worker.login.retry") }),
      ).not.toBeInTheDocument();
      // No name to tap and no pager over a list that is not there.
      expect(screen.queryByTestId("worker-roster")).not.toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: translate(language, "pagination.next") }),
      ).not.toBeInTheDocument();
      expect(rosterReads).toBe(1);
      // No session on the PIN door, so no permissions read either.
      expect(permissionReads).toEqual([]);

      // Re-baselined for security-02 (UI-046): unpinning is a manager's act.
      // The manager link stays on a server with tablet sign-in off; a manager
      // of the farm signs in, the farm is released, and Cancel at the farm
      // choice leaves the tablet unpinned.
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: translate(language, "worker.manageTablet") }));
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
      await user.type(screen.getByLabelText(translate(language, "worker.setup.email")), "manager@farm.in");
      await user.type(
        screen.getByLabelText(translate(language, "worker.setup.password")),
        "manager-password-1234",
      );
      await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
      await screen.findByTestId("worker-setup-farms");
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
      await user.click(screen.getByRole("button", { name: translate(language, "common.cancel") }));
      expect(await screen.findByTestId("worker-setup-start")).toBeInTheDocument();
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
      await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    },
  );

  it("gives an empty roster its own words in the real shell", async () => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    server.use(
      http.get("/api/auth/worker-roster", () =>
        HttpResponse.json({ items: [], next_after_membership_id: null }),
      ),
    );
    await renderTablet("en");
    expect(await screen.findByTestId("worker-roster-empty")).toHaveTextContent(
      "No workers have a tablet PIN yet — a manager can set PINs on the Team page.",
    );
    expect(screen.queryByText("No farm on this tablet")).not.toBeInTheDocument();
    expect(screen.queryByText("Could not load the worker list. Check your connection.")).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-disabled")).not.toBeInTheDocument();
  });
});

// --- round 2 ------------------------------------------------------------------
//
// What round 1 left out: the TOTP path while the server's answer is still on
// its way, a manager with more than one farm, an older server's answer that
// carries no capabilities, a setup that another sign-in replaced on a server
// with tablet sign-in off, and a pinned tablet under the app's real query
// settings (one retry, 15 s fresh) rather than the test client's none.

const TWO_FARMS = [
  ...FARMS,
  { id: 4, name: "Hill Farm", location: null, timezone: "Asia/Kolkata", role: null },
];
const WORKER: TokenOut = {
  access_token: "worker-grant",
  token_type: "bearer",
  user: { id: 12, email: "worker@farm.in", name: "Bob", must_change_password: false },
};

let auth: AuthState | null = null;

/** Hands the test the provider's sign-in, as another tap on the tablet would. */
function AuthProbe() {
  const state = useAuth();
  useEffect(() => {
    auth = state;
  }, [state]);
  return <span data-testid="current-user">{state.user?.name ?? "signed out"}</span>;
}

describe("Set up this tablet: the cases round 1 left out (ui-bug-09)", () => {
  it("offers no farm on the TOTP path before the server has answered, then pins on 'on'", async () => {
    const answer = deferred<void>();
    server.use(
      permissionsHandler(async () => {
        await answer.promise;
        return HttpResponse.json(permissionsAnswer(true));
      }),
    );
    const user = await managerSetup("en", "mfa");

    const choice = await screen.findByTestId("worker-setup-farms");
    await waitFor(() => expect(permissionReads.length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
    expect(choice).toHaveTextContent(translate("en", "common.loading"));
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();

    answer.resolve();
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
  });

  it("offers neither of a manager's two farms on a server with tablet sign-in off (te)", async () => {
    server.use(
      http.get("/api/auth/farms", () => HttpResponse.json(TWO_FARMS)),
      permissionsHandler(() => HttpResponse.json(permissionsAnswer(false))),
    );
    await managerSetup("te");

    const refusal = await screen.findByTestId("worker-setup-roster-disabled");
    expect(refusal).toHaveTextContent(translate("te", "worker.roster.disabled"));
    // The screen is titled as the setup, not as a farm choice with nothing in it.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      translate("te", "worker.setup.title"),
    );
    expect(screen.queryByText(translate("te", "worker.setup.chooseFarm"))).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hill Farm" })).not.toBeInTheDocument();
    // One read answers for the whole server: it went out for the farm the
    // sign-in selected, and none was needed for the second farm.
    expect(permissionReads.length).toBeGreaterThan(0);
    expect(permissionReads.every((read) => read.farm === "3")).toBe(true);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
  });

  it("pins the farm the manager taps, not the one the sign-in selected, when sign-in is on", async () => {
    server.use(
      http.get("/api/auth/farms", () => HttpResponse.json(TWO_FARMS)),
      permissionsHandler(() => HttpResponse.json(permissionsAnswer(true))),
    );
    const user = await managerSetup("en");

    await user.click(await screen.findByRole("button", { name: "Hill Farm" }));
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("4"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(screen.queryByTestId("worker-setup-roster-disabled")).not.toBeInTheDocument();
  });

  it("treats an older server's answer without capabilities as before the fix: the farms are offered", async () => {
    server.use(
      permissionsHandler(() => HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS })),
    );
    const user = await managerSetup("en");

    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    expect(screen.queryByTestId("worker-setup-roster-disabled")).not.toBeInTheDocument();
  });

  it("pins nothing and signs nobody else out when another sign-in replaced a refused setup", async () => {
    // The replacing session's own read is held, so its choice shows farms
    // (as before ui-bug-09) and the tap below really happens.
    const workerAnswer = deferred<void>();
    server.use(
      permissionsHandler(async (request) => {
        if (request.headers.get("Authorization") === "Bearer worker-grant") {
          await workerAnswer.promise;
        }
        return HttpResponse.json(permissionsAnswer(false));
      }),
    );
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    const view = renderWithProviders(
      <LanguageProvider>
        <AuthProbe />
        <WorkerShell>
          <WorkerLoginPage />
        </WorkerShell>
      </LanguageProvider>,
      createTestQueryClient(),
    );
    await view.waitForAuthIdle();
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "manager@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByTestId("worker-setup-roster-disabled");

    // Another sign-in lands on the tablet while the refusal is on screen.
    await act(async () => {
      await auth!.signIn(WORKER.access_token, WORKER.user);
    });
    const workerEpoch = authSessionEpochValue();
    await waitFor(() => expect(screen.getByTestId("current-user")).toHaveTextContent("Bob"));
    await waitFor(() =>
      expect(permissionReads.map((read) => read.bearer)).toContain("Bearer worker-grant"),
    );
    // The replaced choice offers the farms again; a tap on one pins nothing:
    // the setup is abandoned and only the manager's grant is revoked.
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(revocations).toContain("Bearer manager-grant"));
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(authSessionEpochValue()).toBe(workerEpoch);
    expect(screen.getByTestId("current-user")).toHaveTextContent("Bob");
    expect(revocations).not.toContain("Bearer worker-grant");

    // The replacing session's answer (sign-in off) arrives later: still nothing pinned.
    workerAnswer.resolve();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(screen.getByTestId("current-user")).toHaveTextContent("Bob");
  });
});

describe("A pinned tablet under the app's own query settings (ui-bug-09)", () => {
  /** providers.tsx: one retry, 15 s fresh, no refetch on focus. */
  function appQueryClient() {
    return new QueryClient({
      defaultOptions: {
        queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 },
        mutations: { retry: false },
      },
    });
  }

  it("says tablet sign-in is off once its one retry has had the same answer", async () => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    server.use(
      http.get("/api/auth/worker-roster", () =>
        HttpResponse.json(
          { detail: "Worker roster is disabled.", code: "FEATURE_DISABLED" },
          { status: 404 },
        ),
      ),
    );
    const view = renderWithProviders(
      <LanguageProvider>
        <WorkerShell>
          <WorkerLoginPage />
        </WorkerShell>
      </LanguageProvider>,
      appQueryClient(),
    );
    await view.waitForAuthIdle();

    const disabled = await screen.findByTestId("worker-roster-disabled", {}, { timeout: 5_000 });
    expect(disabled).toHaveTextContent("Tablet sign-in is off on this server. Ask the manager.");
    expect(screen.queryByText("Could not load the worker list. Check your connection.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(permissionReads).toEqual([]);
  });
});
