/**
 * ui-bug-09: the tablet's farm choice after another sign-in has replaced the
 * setup manager's session.
 *
 * The farm choice waits for the server's answer on tablet sign-in before it
 * offers a farm, so a tablet is never pinned on a server with sign-in off.
 * Only the setup's own session needs that wait: once another sign-in has
 * replaced it, a tap pins nothing (pinFarm abandons the setup and revokes the
 * manager's grant), so the picker keeps its farms while the new session's
 * permissions read is still on its way. Before this, the picker swapped its
 * farms for "Loading…" until that read answered, and the replaced-picker race
 * in page.races.test.tsx failed whenever the answer came after the sign-in.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TokenOut } from "@/api/generated/models";
import { authSessionEpochValue, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth, type AuthState } from "@/lib/auth-context";
import { LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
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
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const ALICE: TokenOut = {
  access_token: "alice-grant",
  token_type: "bearer",
  user: { id: 11, email: "alice@farm.in", name: "Alice", must_change_password: false },
};
const BOB: TokenOut = {
  access_token: "bob-grant",
  token_type: "bearer",
  user: { id: 12, email: "bob@farm.in", name: "Bob", must_change_password: false },
};
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const TABLET_FARM_KEY = "herdly.tabletFarm";
const LOADING = translate("en", "common.loading");

let auth: AuthState | null = null;
let revocations: { bearer: string | null; credentials: RequestCredentials }[];
/** Bearers whose permissions read has reached the server. */
let permissionReads: (string | null)[];
/** Permissions answers held back, per bearer, until the test releases them. */
let heldAnswers: Map<string, Promise<void>>;
let releases: (() => void)[];

function AuthProbe() {
  const state = useAuth();
  useEffect(() => {
    auth = state;
  }, [state]);
  return <span data-testid="current-worker">{state.user?.name ?? "signed out"}</span>;
}

/** Hold this bearer's permissions answer until the returned function runs. */
function holdPermissionsAnswer(bearer: string): () => void {
  let release!: () => void;
  heldAnswers.set(bearer, new Promise<void>((resolve) => {
    release = resolve;
  }));
  releases.push(release);
  return release;
}

beforeEach(() => {
  localStorage.clear();
  // The worker shell switches a fresh tablet to Telugu; these tests read English.
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  setAccessToken(null);
  setCurrentFarmId(null);
  auth = null;
  revocations = [];
  permissionReads = [];
  heldAnswers = new Map();
  releases = [];
  replace.mockClear();
  server.use(
    // The tablet starts with nobody signed in.
    http.post("/api/auth/refresh", () => HttpResponse.json({ detail: "No session" }, { status: 401 })),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.post("/api/auth/login", () => HttpResponse.json(ALICE)),
    http.get("/api/auth/permissions", async ({ request }) => {
      const bearer = request.headers.get("Authorization");
      permissionReads.push(bearer);
      await heldAnswers.get(bearer ?? "");
      // Tablet sign-in is on: the only reason to withhold a farm is an
      // answer that has not arrived yet.
      return HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS, capabilities: TEST_CAPABILITIES });
    }),
    http.post("/api/auth/logout-session", ({ request }) => {
      revocations.push({ bearer: request.headers.get("Authorization"), credentials: request.credentials });
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

afterEach(() => {
  for (const release of releases) release();
});

async function managerSetup() {
  const view = renderWithProviders(
    <>
      <AuthProbe />
      <WorkerShell>
        <WorkerLoginPage />
      </WorkerShell>
    </>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  const user = userEvent.setup();
  await user.click(await screen.findByTestId("worker-setup-start"));
  await user.type(screen.getByLabelText("Email"), "alice@farm.in");
  await user.type(screen.getByLabelText("Password"), "manager-password-1234");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  return user;
}

/** Bob signs in while Alice's farm choice is open, and his permissions read
 *  reaches the server but has not answered. */
async function replaceSetupSession() {
  await act(async () => {
    await auth!.signIn(BOB.access_token, BOB.user);
  });
  await waitFor(() => expect(permissionReads).toContain("Bearer bob-grant"));
  return authSessionEpochValue();
}

/** The replaced picker's farm tap ends only the setup: Alice's grant is
 *  revoked, Bob stays signed in and nothing is pinned. */
async function expectTapEndsOnlyTheSetup(bobEpoch: number) {
  await waitFor(() =>
    expect(revocations).toContainEqual({ bearer: "Bearer alice-grant", credentials: "omit" }),
  );
  expect(authSessionEpochValue()).toBe(bobEpoch);
  expect(screen.getByTestId("current-worker")).toHaveTextContent("Bob");
  expect(localStorage.getItem(TABLET_FARM_KEY)).toBeNull();
  expect(revocations.some((item) => item.bearer === "Bearer bob-grant")).toBe(false);
  expect(replace).not.toHaveBeenCalled();
}

describe("The farm choice of a setup another sign-in replaced (ui-bug-09)", () => {
  it("keeps its farms while the new session's read is on its way, and a tap pins nothing", async () => {
    holdPermissionsAnswer("Bearer bob-grant");
    const user = await managerSetup();
    // The setup's own answer says tablet sign-in is on, so the farm is offered.
    await screen.findByRole("button", { name: "Tablet Farm" });

    const bobEpoch = await replaceSetupSession();
    replace.mockClear();
    expect(screen.getByTestId("worker-setup-farms")).not.toHaveTextContent(LOADING);
    await user.click(screen.getByRole("button", { name: "Tablet Farm" }));
    await expectTapEndsOnlyTheSetup(bobEpoch);
  });

  it("keeps them even when the setup's own read had not answered before the other sign-in", async () => {
    holdPermissionsAnswer("Bearer alice-grant");
    holdPermissionsAnswer("Bearer bob-grant");
    const user = await managerSetup();
    // While the setup's own session is current it offers no farm before the
    // server has answered.
    const farmChoice = await screen.findByTestId("worker-setup-farms");
    await waitFor(() => expect(permissionReads).toContain("Bearer alice-grant"));
    expect(farmChoice).toHaveTextContent(LOADING);
    expect(screen.queryByRole("button", { name: "Tablet Farm" })).not.toBeInTheDocument();

    // Replaced, it has nothing left to wait for: no tap on it can pin.
    const bobEpoch = await replaceSetupSession();
    replace.mockClear();
    expect(screen.getByTestId("worker-setup-farms")).not.toHaveTextContent(LOADING);
    await user.click(screen.getByRole("button", { name: "Tablet Farm" }));
    await expectTapEndsOnlyTheSetup(bobEpoch);
  });
});
