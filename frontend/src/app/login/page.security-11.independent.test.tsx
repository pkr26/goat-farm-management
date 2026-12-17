/**
 * security-11 on the sign-in page, independent verification: the plain
 * password path (the implementer tested the recovery-code path), a 429 from
 * the edge's shared /api/auth limit after an authenticator code, and the
 * server's refusal, which must still revoke the new session and say so.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import LoginPage from "./page";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/login",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const SESSION = {
  access_token: "owner-session",
  token_type: "bearer",
  user: { id: 4, email: "owner@nizamabad.farm", name: "Owner", totp_state: "NONE" },
};
const LONG = 15_000;

function SessionProbe() {
  const { user, farmsError } = useAuth();
  return <span data-testid="session">{`${user?.email ?? "none"}|${farmsError ?? "none"}`}</span>;
}

let calls: { farms: number; logout: number; logoutSession: number; permissions: number };

function farmsAnswer(failure: () => Response) {
  server.use(
    http.get("/api/auth/farms", () => {
      calls.farms += 1;
      return failure();
    }),
  );
}

async function signInWithPassword(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/email/i), "owner@nizamabad.farm");
  await user.type(screen.getByLabelText(/password/i), "a-long-password-1");
  await user.click(screen.getByRole("button", { name: /sign in/i }));
}

beforeEach(() => {
  pushMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
  calls = { farms: 0, logout: 0, logoutSession: 0, permissions: 0 };
  server.use(
    http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })),
    http.post("/api/auth/login", () => HttpResponse.json(SESSION)),
    http.post("/api/auth/logout", () => {
      calls.logout += 1;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("/api/auth/logout-session", () => {
      calls.logoutSession += 1;
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("/api/auth/permissions", () => {
      calls.permissions += 1;
      return HttpResponse.json({ detail: "X-Farm-Id required" }, { status: 422 });
    }),
  );
});

describe("LoginPage when the farm list fails after the sign-in (security-11)", () => {
  it("a password sign-in followed by two 503s keeps the session and goes to the farm picker", async () => {
    farmsAnswer(() => HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 }));
    const user = userEvent.setup();
    const view = renderWithProviders(<><SessionProbe /><LoginPage /></>);
    await view.waitForAuthIdle();

    await signInWithPassword(user);

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/farm-select"), { timeout: 5000 });
    expect(calls.farms).toBe(2);
    expect(screen.getByTestId("session")).toHaveTextContent("owner@nizamabad.farm|unavailable");
    await settle(50);
    expect(calls.logout + calls.logoutSession).toBe(0);
    // A list that could not be read is not a farmless account's 422 either.
    expect(calls.permissions).toBe(0);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  }, LONG);

  it("an authenticator code followed by the edge's 429 keeps the session too", async () => {
    server.use(
      http.post("/api/auth/login", () => HttpResponse.json({ mfa_token: "mfa-1", access_token: null, user: null })),
      http.post("/api/auth/totp/challenge", () => HttpResponse.json(SESSION)),
    );
    farmsAnswer(() => HttpResponse.json({ detail: "Too Many Requests" }, { status: 429, headers: { "Retry-After": "1" } }));
    const user = userEvent.setup();
    const view = renderWithProviders(<><SessionProbe /><LoginPage /></>);
    await view.waitForAuthIdle();

    await signInWithPassword(user);
    await user.type(await screen.findByLabelText(/authenticator code/i), "123456");
    await user.click(screen.getByRole("button", { name: /^verify code$/i }));

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/farm-select"), { timeout: 5000 });
    expect(screen.getByTestId("session")).toHaveTextContent("owner@nizamabad.farm|unavailable");
    await settle(50);
    expect(calls.logout + calls.logoutSession).toBe(0);
  }, LONG);

  it("the server refusing the farm list (403) still revokes the new session and keeps the person on the form", async () => {
    farmsAnswer(() => HttpResponse.json({ detail: "Forbidden" }, { status: 403 }));
    const user = userEvent.setup();
    const view = renderWithProviders(<><SessionProbe /><LoginPage /></>);
    await view.waitForAuthIdle();

    await signInWithPassword(user);

    expect(await screen.findByRole("alert", {}, { timeout: 5000 })).toBeInTheDocument();
    await waitFor(() => expect(calls.logout).toBe(1));
    expect(screen.getByTestId("session")).toHaveTextContent("none|none");
    expect(pushMock).not.toHaveBeenCalled();
  }, LONG);
});
