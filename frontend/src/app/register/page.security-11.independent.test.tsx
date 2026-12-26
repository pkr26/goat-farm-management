/**
 * security-11 on registration, independent verification. The account and its
 * session are created by POST /api/auth/register; a farm list that then fails
 * for want of signal used to revoke that session and show the raw error, so
 * the new owner, told it failed, tried again and met "Email already
 * registered". The session must stay and the farm picker take over.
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

import RegisterPage from "./page";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/register",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function SessionProbe() {
  const { user, farmsError } = useAuth();
  return <span data-testid="session">{`${user?.email ?? "none"}|${farmsError ?? "none"}`}</span>;
}

beforeEach(() => {
  pushMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
});

describe("RegisterPage when the farm list fails right after registering (security-11)", () => {
  it("keeps the new owner's session, revokes nothing and goes to the farm picker", async () => {
    const calls = { register: 0, farms: 0, logout: 0 };
    server.use(
      http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })),
      http.post("/api/auth/register", () => {
        calls.register += 1;
        return HttpResponse.json({
          access_token: "new-owner-token",
          token_type: "bearer",
          user: { id: 31, email: "new.owner@nizamabad.farm", name: null },
        });
      }),
      http.get("/api/auth/farms", () => {
        calls.farms += 1;
        return HttpResponse.error();
      }),
      http.post("/api/auth/logout", () => {
        calls.logout += 1;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = userEvent.setup();
    const view = renderWithProviders(<><SessionProbe /><RegisterPage /></>);
    await view.waitForAuthIdle();

    await user.type(screen.getByLabelText(/email/i), "new.owner@nizamabad.farm");
    await user.type(screen.getByLabelText(/password/i), "secret123456");
    await user.click(screen.getByRole("button", { name: /create account/i }));

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/farm-select"), { timeout: 5000 });
    expect(calls.register).toBe(1);
    expect(calls.farms).toBe(2);
    expect(screen.getByTestId("session")).toHaveTextContent("new.owner@nizamabad.farm|unavailable");
    await settle(50);
    expect(calls.logout).toBe(0);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  }, 15_000);
});
