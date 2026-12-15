/**
 * security-02, independent tests of the shared tablet's sign-in page
 * (UI-046, UI-047), driven through the real AuthProvider and worker shell.
 *
 * Written by an independent tester, aimed at what the implementer's tests
 * leave out:
 * - UI-046 on a tablet with no device of its own (set up before this
 *   release): the server's list still has to answer before the farm is
 *   forgotten, and no DELETE is invented;
 * - a manager whose farm list puts another farm first: the check and the
 *   revoke still name the tablet's farm;
 * - Cancel at the code step, a wrong password, and Cancel while the server
 *   check is on its way all leave the tablet on its farm;
 * - a refused DELETE (Telugu), and the same farm chosen again after a
 *   release;
 * - the tablet is never sent to the worker board in the middle of it;
 * - UI-047: saved names page by page, a one-minute wait in Telugu, a
 *   corrupted saved list, and a 400 that must not show saved names;
 * - setup: an enrolment that never reaches the server, and a second tap
 *   while the first enrolment is on its way.
 *
 * Round 2 adds the transitions between failures while saved names are on
 * screen (the signal returns to a throttle or a server failure, with no
 * "Loading…" on the way), Retry with no signal and nothing saved, the
 * manager link on a tablet with no signal (Cancel, and a sign-in that cannot
 * go out), a worker's refused try followed by the manager on the same
 * screen, an empty list replacing the saved names, and Telugu saved names
 * after a server failure.
 */

import { onlineManager } from "@tanstack/react-query";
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
const SAVED_ROSTER_KEY = "herdly.tabletRoster.v1";
const PAGE_ONE = {
  items: [
    { membership_id: 21, display_name: "Lakshmi" },
    { membership_id: 22, display_name: "Ravi" },
  ],
  next_after_membership_id: 22,
};
const PAGE_TWO = {
  items: [{ membership_id: 23, display_name: "Sita" }],
  next_after_membership_id: null,
};
const MANAGER: TokenOut = {
  access_token: "manager-grant",
  token_type: "bearer",
  user: { id: 11, email: "manager@farm.in", name: "Manager", must_change_password: false },
};
const TABLET_FARM = { id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null };
const HILL_FARM = { id: 4, name: "Hill Farm", location: null, timezone: "Asia/Kolkata", role: null };

type Call = { method: string; path: string; bearer: string | null; farm: string | null };
let calls: Call[];
let revocations: (string | null)[];
let farmsAnswer: (typeof TABLET_FARM)[];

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

function deferred() {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { held, release };
}

/** Pages by cursor: page one, then page two after membership 22. */
const pagedRoster = ({ request }: { request: Request }) =>
  HttpResponse.json(
    new URL(request.url).searchParams.get("after_membership_id") === "22" ? PAGE_TWO : PAGE_ONE,
  );
const offline = () => HttpResponse.error();

function rosterAlways(answer: (info: { request: Request }) => Response) {
  server.use(http.get("/api/auth/worker-roster", answer));
}

beforeEach(() => {
  localStorage.clear();
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  for (const fn of Object.values(toastMock)) fn.mockClear();
  calls = [];
  revocations = [];
  farmsAnswer = [TABLET_FARM, HILL_FARM];
  server.use(
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
    http.get("/api/auth/farms", () => HttpResponse.json(farmsAnswer)),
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
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/team/tablets", ({ request }) => {
      record(request);
      return HttpResponse.json(device(9, true, Number(request.headers.get("X-Farm-Id"))), {
        status: 201,
      });
    }),
  );
  rosterAlways(pagedRoster);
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

async function openManagerLink(language: Lang = "en") {
  const user = userEvent.setup();
  await screen.findByRole("button", { name: "Lakshmi" });
  await user.click(screen.getByTestId("worker-manage-tablet"));
  expect(await screen.findByTestId("worker-setup-credentials")).toHaveTextContent(
    translate(language, "worker.manageTablet.description"),
  );
  return user;
}

async function typeCredentials(user: ReturnType<typeof userEvent.setup>, language: Lang) {
  await user.type(screen.getByLabelText(translate(language, "worker.setup.email")), "manager@farm.in");
  await user.type(
    screen.getByLabelText(translate(language, "worker.setup.password")),
    "manager-password-1234",
  );
  await user.click(screen.getByRole("button", { name: translate(language, "worker.setup.continue") }));
}

const teamCalls = () => calls.filter((call) => call.path.startsWith("/api/team/tablets"));
const sentToBoard = () => replace.mock.calls.some(([path]) => path === "/worker");

describe("the manager link (UI-046), beyond the implementer's cases", () => {
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
  });

  it("releases a tablet with no device of its own only after the server's check, and sends no DELETE", async () => {
    server.use(
      http.get("/api/team/tablets", ({ request }) => {
        record(request);
        // Set up before this release: the farm's other tablet is listed, this one is not.
        return HttpResponse.json({ items: [device(8, false)] });
      }),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");

    await screen.findByTestId("worker-setup-farms");
    expect(teamCalls()).toEqual([
      { method: "GET", path: "/api/team/tablets", bearer: "Bearer manager-grant", farm: "3" },
    ]);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(localStorage.getItem(SAVED_ROSTER_KEY)).toBeNull();
    expect(sentToBoard()).toBe(false);
  });

  it("checks and revokes on the tablet's farm even when the manager's farm list puts another farm first", async () => {
    farmsAnswer = [HILL_FARM, TABLET_FARM];
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");

    await screen.findByTestId("worker-setup-farms");
    expect(teamCalls()).toEqual([
      { method: "GET", path: "/api/team/tablets", bearer: "Bearer manager-grant", farm: "3" },
      { method: "DELETE", path: "/api/team/tablets/7", bearer: "Bearer manager-grant", farm: "3" },
    ]);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
  });

  it("Cancel at the code step goes back to the names with the farm in place", async () => {
    server.use(http.post("/api/auth/login", () => HttpResponse.json({ mfa_token: "manager-challenge" })));
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");
    expect(await screen.findByTestId("worker-setup-code")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(teamCalls()).toEqual([]);
    expect(revocations).toEqual([]);
  });

  it("a wrong password leaves the farm, and Cancel goes back to the names", async () => {
    server.use(
      http.post("/api/auth/login", () =>
        HttpResponse.json({ detail: "Invalid email or password." }, { status: 401 }),
      ),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");

    expect(await screen.findByRole("alert")).toHaveTextContent(translate("en", "worker.setup.failed"));
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(teamCalls()).toEqual([]);
  });

  it("Cancel while the server check is on its way keeps the farm and ends the manager's session", async () => {
    const gate = deferred();
    server.use(
      http.get("/api/team/tablets", async ({ request }) => {
        record(request);
        await gate.held;
        return HttpResponse.json({ items: [device(7, true)] });
      }),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");
    await waitFor(() => expect(teamCalls()).toHaveLength(1));

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await act(async () => {
      gate.release();
      await gate.held;
    });

    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(teamCalls().some((call) => call.method === "DELETE")).toBe(false);
    expect(screen.queryByTestId("worker-setup-farms")).not.toBeInTheDocument();
    expect(sentToBoard()).toBe(false);
  });

  it("a revoke the server refuses keeps the farm and says so in Telugu", async () => {
    server.use(
      http.delete("/api/team/tablets/:id", ({ request }) => {
        record(request);
        return HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 });
      }),
    );
    await renderTablet("te");
    const user = await openManagerLink("te");
    await typeCredentials(user, "te");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("te", "worker.manageTablet.refused"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(sentToBoard()).toBe(false);
    await user.click(screen.getByRole("button", { name: translate("te", "common.cancel") }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });

  it("after the release the same farm can be chosen again: it is enrolled there and pinned", async () => {
    await renderTablet("en");
    const user = await openManagerLink();
    await typeCredentials(user, "en");
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));

    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    const methods = teamCalls().map((call) => `${call.method} ${call.path} ${call.farm}`);
    expect(methods).toEqual([
      "GET /api/team/tablets 3",
      "DELETE /api/team/tablets/7 3",
      "POST /api/team/tablets 3",
    ]);
    expect(toastMock.success).toHaveBeenCalledWith(translate("en", "worker.setup.pinnedToast"));
    expect(toastMock.warning).not.toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
  });
});

describe("saved names and failure words (UI-047), beyond the implementer's cases", () => {
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
  });

  it("pages through the saved names when the list cannot load", async () => {
    // Earlier, with signal: both pages loaded once and were saved.
    let view = await renderTablet("en");
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Lakshmi" });
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("button", { name: "Sita" })).toBeInTheDocument();
    view.unmount();

    rosterAlways(offline);
    view = await renderTablet("en");
    const notice = await screen.findByTestId("worker-roster-notice");
    expect(notice).toHaveTextContent("No signal — showing saved names.");
    expect(screen.getByRole("button", { name: "Ravi" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("button", { name: "Sita" })).toBeInTheDocument();
    expect(screen.getByTestId("worker-roster-notice")).toHaveTextContent("No signal — showing saved names.");
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();

    // A saved name on the second page still opens the PIN pad.
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await screen.findByRole("button", { name: "Sita" }));
    expect(await screen.findByTestId("worker-pin-pad")).toHaveTextContent("Sita");
    view.unmount();
  });

  it("a wait under a minute reads as one minute, in Telugu", async () => {
    rosterAlways(() =>
      HttpResponse.json(
        { detail: "Too many attempts — please try again later." },
        { status: 429, headers: { "Retry-After": "45" } },
      ),
    );
    await renderTablet("te");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(translate("te", "worker.roster.rateLimited_one"));
    expect(alert).toHaveTextContent("చాలా ప్రయత్నాలు — 1 నిమిషం ఆగండి.");
    expect(within(alert).getByRole("button", { name: translate("te", "worker.login.retry") })).toBeInTheDocument();
  });

  it.each([
    ["not JSON", "{not json"],
    ["a name that is not text", JSON.stringify({ v: 1, farmId: 3, pages: { "0": { items: [{ membership_id: 21, display_name: 5 }], next_after_membership_id: null } } })],
    ["another version", JSON.stringify({ v: 2, farmId: 3, pages: { "0": PAGE_ONE } })],
  ])("a corrupted saved list (%s) reads as no saved names and never breaks the page", async (_label, raw) => {
    localStorage.setItem(SAVED_ROSTER_KEY, raw);
    rosterAlways(offline);
    await renderTablet("en");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No signal — names will load when the tablet is back online.",
    );
    expect(screen.queryByTestId("worker-roster")).not.toBeInTheDocument();
    expect(screen.getByTestId("worker-manage-tablet")).toBeInTheDocument();
  });

  it("a refusal that is neither throttling nor no signal never shows the saved names", async () => {
    let view = await renderTablet("en");
    await screen.findByRole("button", { name: "Lakshmi" });
    view.unmount();

    rosterAlways(() => HttpResponse.json({ detail: "Bad request" }, { status: 400 }));
    view = await renderTablet("en");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument();
    view.unmount();
  });
});

describe("no signal the browser already knows about (UI-047)", () => {
  // A shed tablet that lost its signal during the shift: the browser fired
  // 'offline', so TanStack Query pauses the name list's read instead of
  // failing it (networkMode 'online'). End shift then brings the tablet back
  // to this page. The worker board already treats such a paused read as no
  // signal (ui-bug-02-fu); the names page must too, or the saved names never
  // show and the screen says "Loading…" until the signal returns.
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    onlineManager.setOnline(true);
  });
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  it("shows the saved names under 'No signal — showing saved names' while the read waits for the signal", async () => {
    let view = await renderTablet("en");
    await screen.findByRole("button", { name: "Lakshmi" });
    view.unmount();

    // While the browser is offline the network really is down: a read that
    // is sent anyway fails like a fetch with no signal.
    rosterAlways((info) => (onlineManager.isOnline() ? pagedRoster(info) : offline()));
    onlineManager.setOnline(false);
    view = await renderTablet("en");

    const notice = await screen.findByTestId("worker-roster-notice", {}, { timeout: 1500 });
    expect(notice).toHaveTextContent("No signal — showing saved names.");
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();

    // The signal returns: the live names replace the saved ones.
    act(() => onlineManager.setOnline(true));
    await waitFor(() => expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    view.unmount();
  });

  it("says the names will load once the tablet is back online when nothing is saved", async () => {
    rosterAlways((info) => (onlineManager.isOnline() ? pagedRoster(info) : offline()));
    onlineManager.setOnline(false);
    await renderTablet("te");
    const alert = await screen.findByRole("alert", {}, { timeout: 1500 });
    expect(alert).toHaveTextContent(translate("te", "worker.roster.offlineNone"));
    expect(screen.queryByText(translate("te", "common.loading"))).not.toBeInTheDocument();
  });
});

describe("Set up this tablet enrols it, beyond the implementer's cases", () => {
  async function startSetup() {
    await renderTablet("en");
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await typeCredentials(user, "en");
    return user;
  }

  it("an enrolment that never reaches the server still pins the farm, warns, and ends the manager session", async () => {
    server.use(
      http.post("/api/team/tablets", ({ request }) => {
        record(request);
        return HttpResponse.error();
      }),
    );
    const user = await startSetup();
    await user.click(await screen.findByRole("button", { name: "Hill Farm" }));

    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("4"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(toastMock.warning).toHaveBeenCalledWith(translate("en", "worker.setup.enrollFailed"));
    expect(toastMock.success).not.toHaveBeenCalled();
  });

  it("a second tap while the enrolment is on its way sends no second enrolment", async () => {
    const gate = deferred();
    server.use(
      http.post("/api/team/tablets", async ({ request }) => {
        record(request);
        await gate.held;
        return HttpResponse.json(device(9, true, 3), { status: 201 });
      }),
    );
    const user = await startSetup();
    await user.click(await screen.findByRole("button", { name: "Tablet Farm" }));
    await waitFor(() => expect(teamCalls()).toHaveLength(1));
    const again = screen.queryByRole("button", { name: "Tablet Farm" });
    if (again !== null) await user.click(again);
    const other = screen.queryByRole("button", { name: "Hill Farm" });
    if (other !== null) await user.click(other);
    await act(async () => {
      gate.release();
      await gate.held;
    });

    await waitFor(() => expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3"));
    await waitFor(() => expect(revocations).toEqual(["Bearer manager-grant"]));
    expect(teamCalls().filter((call) => call.method === "POST")).toHaveLength(1);
    expect(toastMock.success).toHaveBeenCalledTimes(1);
  });
});

describe("round 2: no signal, throttling and the manager link together", () => {
  // Round 2 of the independent tests: the transitions between failures while
  // saved names are on screen, the manager link on a tablet with no signal,
  // a refused try followed by the real manager on the same screen, and a
  // name the server stopped listing.
  beforeEach(() => {
    localStorage.setItem(TABLET_FARM_KEY, "3");
    onlineManager.setOnline(true);
  });
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  /** Earlier, with signal: page one loaded once and was saved. */
  async function saveNamesOnce() {
    const view = await renderTablet("en");
    await screen.findByRole("button", { name: "Lakshmi" });
    view.unmount();
  }

  /** Records every "Loading…" the page puts on screen, however briefly. */
  async function watchLoading() {
    const seen: string[] = [];
    const observer = new MutationObserver((records) => {
      for (const entry of records) {
        for (const node of Array.from(entry.addedNodes)) {
          if (node.textContent?.includes("Loading…")) seen.push(node.textContent);
        }
        if (entry.type === "characterData" && entry.target.textContent?.includes("Loading…")) {
          seen.push(entry.target.textContent);
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    // The watcher must see a flash that is gone again at once, or an empty
    // record below would prove nothing.
    const probe = document.createElement("span");
    probe.textContent = "Loading… (probe)";
    document.body.append(probe);
    probe.remove();
    await waitFor(() => expect(seen).toEqual(["Loading… (probe)"]));
    seen.length = 0;
    return {
      seen,
      stop: async () => {
        // Deliver what is still queued before reading the record.
        await act(async () => {
          await Promise.resolve();
        });
        observer.disconnect();
      },
    };
  }

  function rosterBehindTheSignal(answer: () => Response, gate: ReturnType<typeof deferred> | null) {
    let sent = 0;
    server.use(
      http.get("/api/auth/worker-roster", async () => {
        if (!onlineManager.isOnline()) return HttpResponse.error();
        sent += 1;
        if (gate !== null) await gate.held;
        return answer();
      }),
    );
    return () => sent;
  }

  it.each([
    [
      "a throttle",
      () =>
        HttpResponse.json(
          { detail: "Too many attempts — please try again later." },
          { status: 429, headers: { "Retry-After": "120" } },
        ),
      "rateLimited",
      "Too many tries — wait 2 minutes.",
    ],
    [
      "a server failure",
      () => HttpResponse.json({ detail: "Service unavailable" }, { status: 503 }),
      "offline",
      "No signal — showing saved names.",
    ],
  ] as const)(
    "when the signal returns to %s, the saved names stay on screen and take that failure's words",
    async (_label, answer, kind, words) => {
      await saveNamesOnce();
      const gate = deferred();
      const sent = rosterBehindTheSignal(answer, gate);
      onlineManager.setOnline(false);
      await renderTablet("en");
      expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
        "No signal — showing saved names.",
      );
      expect(sent()).toBe(0);

      const loading = await watchLoading();
      act(() => onlineManager.setOnline(true));
      await waitFor(() => expect(sent()).toBe(1));
      expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
      await act(async () => {
        gate.release();
        await gate.held;
      });
      await waitFor(() =>
        expect(screen.getByTestId("worker-roster-notice")).toHaveAttribute("data-kind", kind),
      );
      expect(screen.getByTestId("worker-roster-notice")).toHaveTextContent(words);
      await loading.stop();
      // A worker reaching for a name never met "Loading…" on the way.
      expect(loading.seen).toEqual([]);

      await userEvent.setup().click(screen.getByRole("button", { name: "Ravi" }));
      expect(await screen.findByTestId("worker-pin-pad")).toHaveTextContent("Ravi");
    },
  );

  it("the manager link with no signal: Cancel finds the same saved names under the same notice, and nothing went out", async () => {
    await saveNamesOnce();
    const sent = rosterBehindTheSignal(() => HttpResponse.json(PAGE_ONE), null);
    onlineManager.setOnline(false);
    await renderTablet("en");
    const user = userEvent.setup();
    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      "No signal — showing saved names.",
    );

    await user.click(screen.getByTestId("worker-manage-tablet"));
    expect(await screen.findByTestId("worker-setup-credentials")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      "No signal — showing saved names.",
    );
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(localStorage.getItem(SAVED_ROSTER_KEY)).not.toBeNull();
    expect(sent()).toBe(0);
    expect(calls).toEqual([]);
    expect(revocations).toEqual([]);
  });

  it("the manager link with no signal: a sign-in that cannot go out keeps the farm and its saved names (Telugu)", async () => {
    await saveNamesOnce();
    rosterBehindTheSignal(() => HttpResponse.json(PAGE_ONE), null);
    server.use(http.post("/api/auth/login", () => HttpResponse.error()));
    onlineManager.setOnline(false);
    await renderTablet("te");
    const user = userEvent.setup();
    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      translate("te", "worker.roster.offlineSaved"),
    );

    await user.click(screen.getByTestId("worker-manage-tablet"));
    await typeCredentials(user, "te");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("te", "worker.login.networkError"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    expect(teamCalls()).toEqual([]);
    expect(sentToBoard()).toBe(false);

    await user.click(screen.getByRole("button", { name: translate("te", "common.cancel") }));
    expect(await screen.findByTestId("worker-roster-notice")).toHaveTextContent(
      translate("te", "worker.roster.offlineSaved"),
    );
    expect(screen.getByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(localStorage.getItem(SAVED_ROSTER_KEY)).not.toBeNull();
  });

  it("after a worker's refused try, the manager signs in on the same screen and the tablet is released", async () => {
    const WORKER: TokenOut = {
      access_token: "worker-grant",
      token_type: "bearer",
      user: { id: 12, email: "feeder@farm.in", name: "Feeder", must_change_password: false },
    };
    server.use(
      http.post("/api/auth/login", async ({ request }) => {
        const body = (await request.json()) as { email?: string };
        return HttpResponse.json(body.email === "feeder@farm.in" ? WORKER : MANAGER);
      }),
      http.get("/api/team/tablets", ({ request }) => {
        record(request);
        return request.headers.get("Authorization") === "Bearer manager-grant"
          ? HttpResponse.json({ items: [device(7, true), device(8, false)] })
          : HttpResponse.json({ detail: "Missing permission: team.manage" }, { status: 403 });
      }),
    );
    await renderTablet("en");
    const user = await openManagerLink();
    await user.type(screen.getByLabelText("Email"), "feeder@farm.in");
    await user.type(screen.getByLabelText("Password"), "feeder-password-1");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      translate("en", "worker.manageTablet.refused"),
    );
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBe("3");
    await waitFor(() => expect(revocations).toEqual(["Bearer worker-grant"]));

    // The manager comes over and signs in on the same screen.
    const email = screen.getByLabelText("Email");
    await user.clear(email);
    await user.type(email, "manager@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByTestId("worker-setup-farms")).toBeInTheDocument();
    expect(teamCalls()).toEqual([
      { method: "GET", path: "/api/team/tablets", bearer: "Bearer worker-grant", farm: "3" },
      { method: "GET", path: "/api/team/tablets", bearer: "Bearer manager-grant", farm: "3" },
      { method: "DELETE", path: "/api/team/tablets/7", bearer: "Bearer manager-grant", farm: "3" },
    ]);
    expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
    expect(sentToBoard()).toBe(false);
  });

  it("a list that comes back empty replaces the saved names: a later throttle never brings back a name the server stopped listing", async () => {
    let view = await renderTablet("en");
    await screen.findByRole("button", { name: "Lakshmi" });
    view.unmount();

    rosterAlways(() => HttpResponse.json({ items: [], next_after_membership_id: null }));
    view = await renderTablet("en");
    expect(await screen.findByTestId("worker-roster-empty")).toBeInTheDocument();
    view.unmount();

    rosterAlways(() =>
      HttpResponse.json(
        { detail: "Too many attempts — please try again later." },
        { status: 429, headers: { "Retry-After": "300" } },
      ),
    );
    view = await renderTablet("en");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many tries — wait 5 minutes.");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lakshmi" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("worker-roster-notice")).not.toBeInTheDocument();
    view.unmount();
  });

  it("Retry with no signal and nothing saved keeps saying so and sends nothing until the signal returns", async () => {
    const sent = rosterBehindTheSignal(() => HttpResponse.json(PAGE_ONE), null);
    onlineManager.setOnline(false);
    await renderTablet("en");
    const user = userEvent.setup();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No signal — names will load when the tablet is back online.");

    const loading = await watchLoading();
    for (let tap = 0; tap < 2; tap += 1) {
      await user.click(screen.getByRole("button", { name: "Retry" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(
        "No signal — names will load when the tablet is back online.",
      );
    }
    await loading.stop();
    expect(loading.seen).toEqual([]);
    expect(sent()).toBe(0);

    act(() => onlineManager.setOnline(true));
    expect(await screen.findByRole("button", { name: "Lakshmi" })).toBeInTheDocument();
    expect(sent()).toBe(1);
  });

  it("Telugu: a server failure shows the saved names under the Telugu no-signal notice, and a saved name opens the PIN pad", async () => {
    await saveNamesOnce();
    rosterAlways(() => HttpResponse.json({ detail: "Bad gateway" }, { status: 502 }));
    await renderTablet("te");
    const notice = await screen.findByTestId("worker-roster-notice");
    expect(notice).toHaveTextContent("సిగ్నల్ లేదు — సేవ్ చేసిన పేర్లు చూపిస్తున్నాం.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Lakshmi" }));
    expect(await screen.findByTestId("worker-pin-pad")).toHaveTextContent("Lakshmi");
  });
});
