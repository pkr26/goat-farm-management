/**
 * security-07: every sign-in form first tries to finish a pending End shift
 * revocation, so the old worker's refresh family is revoked on the server
 * before the new sign-in's cookie replaces it in the jar.
 *
 * Each case starts with a revocation the launch could not finish (the server
 * answered 503), then the server recovers. The form's submit must send the
 * bearer-less cookie logout BEFORE its own credentials, and a revocation that
 * still fails must never block the sign-in.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import LoginPage from "./login/page";
import RegisterPage from "./register/page";
import WorkerLoginPage from "./worker/login/page";

const { replace, push, navState } = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  navState: { pathname: "/login" },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push, prefetch: vi.fn() }),
  usePathname: () => navState.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const MARKER = "herdly.pendingRevocation.v1";
const SESSION = { access_token: "fresh-grant", token_type: "bearer", user: { id: 12, email: "bob@farm.in", name: "Bob", must_change_password: false } };
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];

let order: string[];
let logoutStatuses: number[];

function answerLogout(): Response {
  const status = logoutStatuses.shift() ?? 204;
  return status === 204
    ? new HttpResponse(null, { status })
    : HttpResponse.json({ detail: "Unavailable" }, { status });
}

beforeEach(() => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  localStorage.setItem(MARKER, JSON.stringify({ userId: 9, at: Date.now(), id: "end-shift" }));
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  push.mockClear();
  order = [];
  // The launch's own attempt fails; the server is back by the time a form
  // is submitted.
  logoutStatuses = [503];
  server.use(
    http.post("/api/auth/refresh", () => {
      order.push("refresh");
      return new HttpResponse(null, { status: 401 });
    }),
    http.post("/api/auth/logout", ({ request }) => {
      const answer = answerLogout();
      order.push(`logout:${request.headers.get("Authorization") ?? "cookie-only"}:${answer.status}`);
      return answer;
    }),
    http.post("/api/auth/logout-session", () => new HttpResponse(null, { status: 204 })),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({ items: [{ membership_id: 12, display_name: "Bob" }], next_after_membership_id: null }),
    ),
    http.post("/api/auth/worker-login", () => {
      order.push("worker-login");
      return HttpResponse.json(SESSION);
    }),
    http.post("/api/auth/login", async ({ request }) => {
      const body = (await request.json()) as { tablet_setup?: boolean };
      order.push(body.tablet_setup ? "tablet-setup-login" : "login");
      return HttpResponse.json(SESSION);
    }),
    http.post("/api/auth/register", () => {
      order.push("register");
      return HttpResponse.json(SESSION);
    }),
  );
});

async function launch(ui: ReactElement) {
  const view = renderWithProviders(ui, createTestQueryClient());
  await view.waitForAuthIdle();
  await waitFor(() => expect(order).toContain("logout:cookie-only:503"));
  expect(localStorage.getItem(MARKER)).not.toBeNull();
  return view;
}

async function enterPin(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Bob" }));
  for (const digit of "4321") await user.click(screen.getByTestId(`pin-key-${digit}`));
  await user.click(screen.getByTestId("pin-sign-in"));
}

describe("sign-in forms settle a pending revocation first (security-07)", () => {
  it("the worker PIN pad revokes the old cookie before it posts the PIN", async () => {
    navState.pathname = "/worker/login";
    localStorage.setItem("herdly.tabletFarm", "3");
    await launch(<WorkerLoginPage />);
    const user = userEvent.setup();
    await enterPin(user);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:204", "worker-login"]);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("the manager login revokes the old cookie before it posts the password", async () => {
    navState.pathname = "/login";
    await launch(<LoginPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/email/i), "bob@farm.in");
    await user.type(screen.getByLabelText(/password/i), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:204", "login"]);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("registration revokes the old cookie before it creates the account", async () => {
    navState.pathname = "/register";
    await launch(<RegisterPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/email/i), "bob@farm.in");
    await user.type(screen.getByLabelText(/password/i), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: /create account/i }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/farm-select"));
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:204", "register"]);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("the tablet setup revokes the old cookie before it posts the manager's password", async () => {
    navState.pathname = "/worker/login";
    await launch(<WorkerLoginPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "bob@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByTestId("worker-setup-farms");
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:204", "tablet-setup-login"]);
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("a revocation that still fails never blocks the PIN sign-in, and the new cookie ends it", async () => {
    navState.pathname = "/worker/login";
    localStorage.setItem("herdly.tabletFarm", "3");
    logoutStatuses = [503, 503];
    await launch(<WorkerLoginPage />);
    const user = userEvent.setup();
    await enterPin(user);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:503", "worker-login"]);
    // The PIN sign-in's Set-Cookie replaced the old cookie in the jar.
    expect(localStorage.getItem(MARKER)).toBeNull();
  });

  it("a cookie-free tablet setup keeps a revocation that still fails pending", async () => {
    navState.pathname = "/worker/login";
    logoutStatuses = [503, 503];
    await launch(<WorkerLoginPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("worker-setup-start"));
    await user.type(screen.getByLabelText("Email"), "bob@farm.in");
    await user.type(screen.getByLabelText("Password"), "manager-password-1234");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findByTestId("worker-setup-farms");
    expect(order).toEqual(["logout:cookie-only:503", "logout:cookie-only:503", "tablet-setup-login"]);
    expect(localStorage.getItem(MARKER)).not.toBeNull();
  });
});
