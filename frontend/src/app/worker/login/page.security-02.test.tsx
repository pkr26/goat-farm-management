/**
 * security-02 on the shared tablet's sign-in page, driven through the real
 * AuthProvider and worker shell.
 *
 * UI-047: each roster failure says what happened. The last good name list is
 * saved on the tablet, so a throttled roster (429) or no signal (network or a
 * 5xx) still shows the names and the PIN pad stays one tap away.
 *
 * UI-046: the roster's one-tap "Change farm" is gone. A small link at the
 * bottom, "Manager: set this tablet up for another farm", opens the same
 * manager sign-in as setup; only the owner or a team manager of the tablet's
 * farm can finish, and finishing revokes this tablet's device on the server
 * before the tablet forgets its farm. Cancelling changes nothing.
 *
 * Setup enrols the tablet (POST /api/team/tablets) for the chosen farm before
 * the temporary manager session ends.
 */

import { onlineManager, QueryClient } from "@tanstack/react-query";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TokenOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import { WorkerShell } from "../layout";
import WorkerLoginPage from "./page";

const { replace, router, toastMock } = vi.hoisted(() => {
  const replace = vi.fn();
  return {
    replace,
    router: { replace, push: vi.fn(), prefetch: vi.fn() },
    toastMock: { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() },
  };
});
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: toastMock }));

type Lang = "en" | "te";

const TABLET_FARM_KEY = "herdly.tabletFarm";
const ROSTER = {
  items: [
    { membership_id: 21, display_name: "Lakshmi" },
    { membership_id: 22, display_name: "Ravi" },
  ],
  next_after_membership_id: null,
};
const MANAGER: TokenOut = {
  access_token: "manager-grant",
  token_type: "bearer",
  user: { id: 11, email: "manager@farm.in", name: "Manager", must_change_password: false },
};
const FARMS = [
  { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null },
  { id: 4, name: "Hill Farm", location: null, timezone: "Asia/Kolkata", role: null },
];

type Call = { method: string; path: string; bearer: string | null; farm: string | null };
let calls: Call[];
let revocations: (string | null)[];
let pinnedAtDelete: (string | null)[];

function record(request: Request) {
  calls.push({
    method: request.method,
    path: new URL(request.url).pathname,
    bearer: request.headers.get("Authorization"),
    farm: request.headers.get("X-Farm-Id"),
  });
}

function device(id: number, thisDevice: boolean, farmId = 3) {
  return {
    id,
    farm_id: farmId,
    label: null,
    created_at: "2026-12-01T05:00:00",
    created_by_name: "Manager",
    last_seen_at: null,
    this_device: thisDevice,
  };
}

function rosterAnswers(...answers: (() => Response)[]) {
  let index = 0;
  server.use(
    http.get("/api/auth/worker-roster", () => {
      const answer = answers[Math.min(index, answers.length - 1)];
      index += 1;
      return answer();
    }),
  );
}

const ok = () => HttpResponse.json(ROSTER);
const throttled = (retryAfter: string | null = "300") =>
  HttpResponse.json(
    { detail: "Too many attempts — please try again later." },
    { status: 429, headers: retryAfter === null ? {} : { "Retry-After": retryAfter } },
  );
const offline = () => HttpResponse.error();
const unavailable = () => HttpResponse.json({ detail: "Service unavailable" }, { status: 503 });

beforeEach(() => {
  localStorage.clear();
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  for (const fn of Object.values(toastMock)) fn.mockClear();
  calls = [];
  revocations = [];
  pinnedAtDelete = [];
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.post("/api/auth/login", () => HttpResponse.json(MANAGER)),
    http.post("/api/auth/totp/challenge", () => HttpResponse.json(MANAGER)),
    http.post("/api/auth/logout-session", ({ request }) => {
      revocations.push(request.headers.get("Authorization"));
      record(request);
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("/api/team/tablets", ({ request }) => {
      record(request);
      return HttpResponse.json({ items: [device(7, true), device(8, false)] });
    }),
    http.delete("/api/team/tablets/:id", ({ request }) => {
      record(request);
      pinnedAtDelete.push(localStorage.getItem(TABLET_FARM_KEY));
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/team/tablets", ({ request }) => {
      record(request);
      return HttpResponse.json(device(9, true, Number(request.headers.get("X-Farm-Id"))), {
        status: 201,
      });
    }),
  );
});

async function renderTablet(language: Lang = "en", queryClient: QueryClient = createTestQueryClient()) {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <WorkerShell>
        <WorkerLoginPage />
      </WorkerShell>
    </LanguageProvider>,
    queryClient,
  );
  await view.waitForAuthIdle();
  return view;
}

/** The tablet loaded its names once, earlier: the list it saved then. */
async function loadNamesOnce() {
  rosterAnswers(ok);
  const view = await renderTablet();
  expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  view.unmount();
}

describe("roster failures each say what happened (UI-047)", () => {
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
  });

  it.each(["en", "te"] as const)(
    "a 429 shows the saved names with the wait from Retry-After, and a saved name opens the PIN pad (%s)",
    async (language) => {
      await loadNamesOnce();
      rosterAnswers(() => throttled("300"));
      await renderTablet(language);

      const notice = await screen.findByTestId("worker-roster-notice");
      expect(notice).toHaveTextContent(translate(language, "worker.roster.rateLimited", { minutes: 5 }));
      expect(notice).toHaveAttribute("data-kind", "rateLimited");
      expect(screen.queryByText(translate(language, "common.somethingWentWrong"))).not.toBeInTheDocument();
      const list = screen.getByTestId("worker-roster");
      expect(within(list).getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
      expect(within(list).getByRole("button", { name: "Ravi" })).toBeInTheDocument();

      await userEvent.setup().click(within(list).getByRole("button", { name: "Lakshmi" }));
      expect(await screen.findByTestId("worker-pin-pad")).toHaveTextContent("Lakshmi");
    },
  );

  it("a 429 with no saved names says how long to wait and offers Retry", async () => {
    rosterAnswers(() => throttled("120"), ok);
    await renderTablet("en");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many tries — wait 2 minutes.");
    expect(screen.queryByTestId("worker-roster")).not.toBeInTheDocument();
    await userEvent.setup().click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });

  it.each([
    ["60", "Too many tries — wait 1 minute."],
    ["61", "Too many tries — wait 2 minutes."],
    [null, "Too many tries — wait 5 minutes."],
  ] as const)("reads Retry-After %s as '%s'", async (retryAfter, words) => {
    rosterAnswers(() => throttled(retryAfter));
    await renderTablet("en");
    expect(await screen.findByRole("alert")).toHaveTextContent(words);
  });

  it.each([
    ["no signal", offline],
    ["a server error", unavailable],
  ] as const)("%s shows the saved names under 'No signal — showing saved names'", async (_label, failure) => {
    await loadNamesOnce();
    rosterAnswers(failure);
    await renderTablet("en");

    const notice = await screen.findByTestId("worker-roster-notice");
    expect(notice).toHaveTextContent("No signal — showing saved names.");
    expect(notice).toHaveAttribute("data-kind", "offline");
    expect(within(screen.getByTestId("worker-roster")).getByRole("button", { name: "Ravi" })).toBeInTheDocument();
  });

  it.each([
    ["no signal", offline],
    ["a server error", unavailable],
  ] as const)("%s with no saved names says they will load once online, with Retry", async (_label, failure) => {
    rosterAnswers(failure, ok);
    await renderTablet("en");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No signal — names will load when the tablet is back online.");
    expect(alert).not.toHaveTextContent("Something went wrong");
    const retry = within(alert).getByRole("button", { name: "Retry" });
    expect(retry.className.split(/\s+/)).toContain("h-14");
    await userEvent.setup().click(retry);
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });

  it("speaks Telugu for no signal without saved names", async () => {
    rosterAnswers(offline);
    await renderTablet("te");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("te", "worker.roster.offlineNone"),
    );
  });

  it("keeps tablet sign-in off and the empty roster as they were, saved names or not", async () => {
    await loadNamesOnce();
    rosterAnswers(() =>
      HttpResponse.json({ detail: "Worker roster is disabled.", code: "FEATURE_DISABLED" }, { status: 404 }),
    );
    let view = await renderTablet("en");
    expect(await screen.findByTestId("worker-roster-disabled")).toHaveTextContent(
      "Tablet sign-in is off on this server. Ask the manager.",
    );
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
    view.unmount();

    // An empty answer replaces the saved list: a later failure shows no names.
    rosterAnswers(() => HttpResponse.json({ items: [], next_after_membership_id: null }));
    view = await renderTablet("en");
    expect(await screen.findByTestId("worker-roster-empty")).toBeInTheDocument();
    view.unmount();
    rosterAnswers(offline);
    await renderTablet("en");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No signal — names will load when the tablet is back online.",
    );
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
  });

  it("never shows another farm's saved names", async () => {
    await loadNamesOnce();
    localStorage.setItem(TABLET_FARM_KEY, "4");
    rosterAnswers(offline);
    await renderTablet("en");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No signal — names will load when the tablet is back online.",
    );
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
  });

  it("keeps the old message for a failure that is neither throttling nor no signal", async () => {
    rosterAnswers(() => HttpResponse.json({ detail: "Not Found" }, { status: 404 }));
    await renderTablet("en");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Could not load the worker list. Check your connection.");
  });
});

describe("no signal the browser already knows about, and the read after it (UI-047)", () => {
  // A shed tablet that lost its signal: the browser fired 'offline', so
  // TanStack Query pauses the name list's read (or its retry) instead of
  // failing it, and resumes it once the signal is back. End shift brings
  // the tablet back to the names in exactly that state.
  const SAVED_ONE = {
    items: [
      { membership_id: 21, display_name: "Lakshmi" },
      { membership_id: 22, display_name: "Ravi" },
    ],
    next_after_membership_id: 22,
  };
  const SAVED_TWO = {
    items: [{ membership_id: 23, display_name: "Sita" }],
    next_after_membership_id: null,
  };
  // The live list once the signal is back: Gopal got a PIN meanwhile.
  const LIVE = {
    items: [...SAVED_ONE.items, { membership_id: 24, display_name: "Gopal" }],
    next_after_membership_id: null,
  };

  let rosterRequests: number;
  let gate: ReturnType<typeof deferred> | null;

  function deferred() {
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    return { held, release };
  }

  /** The roster as the network answers it: a read sent while the browser
   * is offline fails like a fetch with no signal, and an answer can be held
   * back to watch the screen while the read is on its way. */
  function rosterOnTheNetwork(answer: (request: Request) => Response) {
    server.use(
      http.get("/api/auth/worker-roster", async ({ request }) => {
        rosterRequests += 1;
        if (!onlineManager.isOnline()) return HttpResponse.error();
        if (gate !== null) await gate.held;
        return answer(request);
      }),
    );
  }

  /** Earlier, with signal: both pages loaded once and were saved. */
  async function saveBothPages() {
    rosterOnTheNetwork((request) =>
      HttpResponse.json(
        new URL(request.url).searchParams.get("after_membership_id") === "22" ? SAVED_TWO : SAVED_ONE,
      ),
    );
    const view = await renderTablet("en");
    await screen.findByRole("button", { name: "Lakshmi" });
    await userEvent.setup().click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("button", { name: "Sita" })).toBeInTheDocument();
    view.unmount();
    rosterRequests = 0;
  }

  async function release() {
    const held = gate;
    if (held === null) return;
    await act(async () => {
      held.release();
      await held.held;
    });
  }

  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    onlineManager.setOnline(true);
    rosterRequests = 0;
    gate = null;
  });
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  it("shows the saved names at once without sending the read, and keeps them until the live names replace them", async () => {
    await saveBothPages();
    rosterOnTheNetwork(() => HttpResponse.json(LIVE));
    gate = deferred();
    onlineManager.setOnline(false);
    await renderTablet("en");

    const notice = await screen.findByTestId("worker-roster-notice");
    expect(notice).toHaveTextContent("No signal — showing saved names.");
    expect(notice).toHaveAttribute("data-kind", "offline");
    expect(within(screen.getByTestId("worker-roster")).getByRole("button", { name: "Ravi" })).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
    // The read waits for the signal: nothing was sent.
    expect(rosterRequests).toBe(0);
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();

    // The signal returns and the read goes out (paging waits for it). The
    // saved names stay under their notice the whole time it is on its way:
    // a worker reaching for a name never meets "Loading…".
    act(() => onlineManager.setOnline(true));
    await waitFor(() => expect(screen.getByRole("button", { name: "Next" })).toBeDisabled());
    await waitFor(() => expect(rosterRequests).toBe(1));
    expect(screen.getByTestId("worker-roster-notice")).toHaveTextContent("No signal — showing saved names.");
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();

    await release();
    expect(await screen.findByRole("button", { name: "Gopal" })).toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument();
    expect(rosterRequests).toBe(1);
  });

  it("pages through the saved names while offline without sending a read, and a saved name opens the PIN pad", async () => {
    await saveBothPages();
    rosterOnTheNetwork(() => HttpResponse.json(LIVE));
    onlineManager.setOnline(false);
    await renderTablet("en");
    const user = userEvent.setup();

    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      "No signal — showing saved names.",
    );
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("button", { name: "Sita" })).toBeInTheDocument();
    expect(screen.getByTestId("worker-roster-notice")).toHaveTextContent("No signal — showing saved names.");
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await user.click(await screen.findByRole("button", { name: "Ravi" }));
    expect(await screen.findByTestId("worker-pin-pad")).toHaveTextContent("Ravi");
    expect(rosterRequests).toBe(0);
  });

  it("a retry held back by a lost signal shows the saved names too (the app retries a read once)", async () => {
    await saveBothPages();
    rosterOnTheNetwork(() => HttpResponse.json(LIVE));
    // The first read fails as the signal drops, and the browser then says so:
    // the app's one retry waits for the signal instead of going out.
    server.use(
      http.get("/api/auth/worker-roster", () => {
        rosterRequests += 1;
        onlineManager.setOnline(false);
        return HttpResponse.error();
      }, { once: true }),
    );
    await renderTablet(
      "en",
      new QueryClient({
        defaultOptions: { queries: { retry: 1, retryDelay: 10, refetchOnWindowFocus: false } },
      }),
    );

    const notice = await screen.findByTestId("worker-roster-notice");
    expect(notice).toHaveTextContent("No signal — showing saved names.");
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(rosterRequests).toBe(1);

    act(() => onlineManager.setOnline(true));
    expect(await screen.findByRole("button", { name: "Gopal" })).toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument();
    expect(rosterRequests).toBe(2);
  });

  it("with nothing saved, says the names will load once the tablet is back online, and they do by themselves", async () => {
    rosterOnTheNetwork(() => HttpResponse.json(LIVE));
    onlineManager.setOnline(false);
    await renderTablet("en");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No signal — names will load when the tablet is back online.");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
    expect(rosterRequests).toBe(0);

    act(() => onlineManager.setOnline(true));
    expect(await screen.findByRole("button", { name: "Gopal" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps a throttled tablet's saved names and its wait on screen while a reconnect reads the list again", async () => {
    await saveBothPages();
    let answer: () => Response = () => throttled("300");
    rosterOnTheNetwork(() => answer());
    await renderTablet("en");
    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      "Too many tries — wait 5 minutes.",
    );

    // The signal drops and comes back: the list is read again.
    answer = () => HttpResponse.json(LIVE);
    gate = deferred();
    act(() => {
      onlineManager.setOnline(false);
      onlineManager.setOnline(true);
    });
    await waitFor(() => expect(screen.getByRole("button", { name: "Next" })).toBeDisabled());
    await waitFor(() => expect(rosterRequests).toBe(2));
    expect(screen.getByTestId("worker-roster-notice")).toHaveTextContent("Too many tries — wait 5 minutes.");
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();

    await release();
    expect(await screen.findByRole("button", { name: "Gopal" })).toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument();
  });

  it("a failure with no saved names shows 'Loading…' while its Retry is on its way", async () => {
    let answer: () => Response = offline;
    rosterOnTheNetwork(() => answer());
    await renderTablet("en");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No signal — names will load when the tablet is back online.");

    answer = () => HttpResponse.json(LIVE);
    gate = deferred();
    await userEvent.setup().click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Loading…")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    await release();
    expect(await screen.findByRole("button", { name: "Gopal" })).toBeInTheDocument();
  });
});

async function openManagerLink(language: Lang = "en") {
  const user = userEvent.setup();
  await screen.findByRole("button", { name: "Lakshmi" });
  await user.click(
    screen.getByRole("button", { name: translate(language, "worker.manageTablet") }),
  );
  return user;
}

async function managerSignIn(
  user: ReturnType<typeof userEvent.setup>,
  language: Lang,
  mode: "password" | "mfa",
) {
  if (mode === "mfa") {
    server.use(http.post("/api/auth/login", () => HttpResponse.json({ mfa_token: "manager-challenge" })));
  }
  await user.type(screen.getByLabelText(translate(language, "worker.setup.email")), "manager@farm.in");
  await user.type(
    screen.getByLabelText(translate(language, "worker.setup.password")),
    "manager-password-1234",
  );
  await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
  if (mode === "mfa") {
    await user.type(await screen.findByLabelText(translate(language, "worker.setup.code")), "123456");
    await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
  }
}

describe("only a manager can take the tablet off its farm (UI-046)", () => {
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    rosterAnswers(ok);
  });

  it.each(["en", "te"] as const)(
    "the roster has no one-tap Change farm, only the manager link at the bottom (%s)",
    async (language) => {
      await renderTablet(language);
      await screen.findByRole("button", { name: "Lakshmi" });
      expect(screen.queryByRole("button", { name: "Change farm" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "ఫారం మార్చు" })).not.toBeInTheDocument();
      expect(screen.queryByTestId("worker-unpin-confirm")).not.toBeInTheDocument();
      const link = screen.getByTestId("worker-manage-tablet");
      expect(link).toHaveTextContent(translate(language, "worker.manageTablet"));
      const buttons = screen.getAllByRole("button");
      expect(buttons.at(-1)).toBe(link);
    },
  );

  it("a worker tapping the farm control without manager credentials leaves the tablet's farm in place", async () => {
    await renderTablet("en");
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Lakshmi" });
    // Before the fix: 'Change farm' then 'Yes, change farm' cleared the farm.
    const control =
      screen.queryByRole("button", { name: "Change farm" }) ?? screen.getByTestId("worker-manage-tablet");
    await user.click(control);
    const confirm = screen.queryByTestId("worker-unpin-confirm");
    if (confirm !== null) await user.click(confirm);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(screen.queryByTestId("worker-setup-start")).not.toBeInTheDocument();
  });

  it("a worker who opens the link and cancels finds the roster unchanged", async () => {
    await renderTablet("en");
    const user = await openManagerLink();
    expect(await screen.findByTestId("worker-setup-credentials")).toHaveTextContent(
      translate("en", "worker.manageTablet.description"),
    );
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(calls.filter((call) => call.path.startsWith("/api/team/tablets"))).toEqual([]);
  });

  it("a signed-in worker without team.manage cannot unpin: the farm stays and the grant ends", async () => {
    server.use(
      http.get("/api/team/tablets", ({ request }) => {
        record(request);
        return HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 });
      }),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await managerSignIn(user, "en", "password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("en", "worker.manageTablet.refused"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    // Cancel goes back to the roster, still pinned.
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
  });

  it("a manager of another farm only cannot unpin it either", async () => {
    server.use(http.get("/api/auth/farms", () => HttpResponse.json([FARMS[1]])));
    await renderTablet("en");
    const user = await openManagerLink();
    await managerSignIn(user, "en", "password");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("en", "worker.manageTablet.refused"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(calls.some((call) => call.path.startsWith("/api/team/tablets"))).toBe(false);
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
  });

  it.each([
    ["en", "password"],
    ["te", "mfa"],
  ] as const)(
    "the manager's sign-in revokes this device on the server, then clears the farm and offers the farms (%s, %s)",
    async (language, mode) => {
      await renderTablet(language);
      const user = await openManagerLink(language);
      await managerSignIn(user, language, mode);

      await screen.findByTestId("worker-setup-farms");
      const deletes = calls.filter((call) => call.method === "DELETE");
      expect(deletes).toEqual([
        { method: "DELETE", path: "/api/team/tablets/7", bearer: "Bearer manager-grant", farm: "3" },
      ]);
      expect(pinnedAtDelete).toEqual(["3"]);
      expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
      expect(revocations).toEqual([]);

      // The same manager picks the new farm: it is enrolled there, then the grant ends.
      await user.click(await screen.findByRole("button", { name: "Hill Farm" }));
      await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("4"));
      await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
      const enrol = calls.find((call) => call.method === "POST" && call.path === "/api/team/tablets");
      expect(enrol).toEqual({
        method: "POST",
        path: "/api/team/tablets",
        bearer: "Bearer manager-grant",
        farm: "4",
      });
    },
  );

  it("a revocation that fails keeps the tablet on its farm", async () => {
    server.use(
      http.delete("/api/team/tablets/:id", ({ request }) => {
        record(request);
        return HttpResponse.json({ detail: "Service unavailable" }, { status: 503 });
      }),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await managerSignIn(user, "en", "password");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("en", "worker.manageTablet.failed"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
  });

  it("forgets the saved names of the farm it leaves", async () => {
    await renderTablet("en");
    const user = await openManagerLink();
    await managerSignIn(user, "en", "password");
    await screen.findByTestId("worker-setup-farms");
    expect(Object.keys(localStorage).filter((key) => key.startsWith("herdly.tabletRoster"))).toEqual([]);
  });
});

describe("Set up this tablet enrols it (security-02)", () => {
  beforeEach(() => {
    rosterAnswers(ok);
  });

  async function setUp(farmName: string) {
    await renderTablet("en");
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await managerSignIn(user, "en", "password");
    await user.click(await screen.findByRole("button", { name: farmName }));
    return user;
  }

  it("enrols the chosen farm with the setup bearer before the setup session ends", async () => {
    await setUp("Hill Farm");
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("4"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    const order = calls.map((call) => `${call.method} ${call.path}`);
    expect(order.indexOf("POST /api/team/tablets")).toBeGreaterThan(-1);
    expect(order.indexOf("POST /api/team/tablets")).toBeLessThan(
      order.indexOf("POST /api/auth/logout-session"),
    );
    expect(calls.find((call) => call.path === "/api/team/tablets")?.farm).toBe("4");
    expect(toastMock.success).toHaveBeenCalledWith(translate("en", "worker.setup.pinnedToast"));
    expect(toastMock.warning).not.toHaveBeenCalled();
  });

  it("still pins the tablet when the setup account may not enrol it, and says so", async () => {
    server.use(
      http.post("/api/team/tablets", ({ request }) => {
        record(request);
        return HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 });
      }),
    );
    await setUp("Tablet Farm");
    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(toastMock.warning).toHaveBeenCalledWith(translate("en", "worker.setup.enrollFailed"));
    expect(toastMock.success).not.toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });

  it("pins nothing when the setup is cancelled while the enrolment is on its way", async () => {
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/team/tablets", async ({ request }) => {
        record(request);
        await held;
        return HttpResponse.json(device(9, true), { status: 201 });
      }),
    );
    await renderTablet("en");
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await managerSignIn(user, "en", "password");
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(calls.some((call) => call.path === "/api/team/tablets")).toBe(true));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await act(async () => {
      release();
      await held;
    });
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(await screen.findByTestId("worker-setup-start")).toBeInTheDocument();
  });
});
