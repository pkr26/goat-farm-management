/**
 * security-11 on the farm picker, independent verification: the 'Couldn't
 * load your farms' panel under repeated taps, a server refusal on Retry, a
 * revoke tombstone, the way on into the app after Retry, and the corner Sign
 * out. The owner must never be offered "create your first farm" while the
 * list is merely unreadable.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentRequestScope, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import FarmSelectPage from "./page";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/farm-select",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const FARMS = [
  { id: 1, name: "Nizamabad Main", location: "Nizamabad", timezone: "Asia/Kolkata", role: null },
  { id: 2, name: "Armoor Unit", location: null, timezone: "Asia/Kolkata", role: "Farm Manager" },
];
const EMPTY_STATE = "No farms yet — create your first one below.";
const LONG = 15_000;

/** The reload's two reads fail (503); `afterLoad` answers every later read. */
function farmsFailOnLoad(afterLoad: () => Response | Promise<Response>) {
  const state = { calls: 0 };
  server.use(
    http.get("/api/auth/farms", () => {
      state.calls += 1;
      return state.calls <= 2
        ? HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 })
        : afterLoad();
    }),
  );
  return state;
}

function countLogouts() {
  const calls = { cookie: 0 };
  server.use(
    http.post("/api/auth/logout", () => {
      calls.cookie += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return calls;
}

async function findPanel(): Promise<HTMLElement> {
  return await screen.findByTestId("farms-unavailable", {}, { timeout: 5000 });
}

beforeEach(() => {
  pushMock.mockClear();
  replaceMock.mockClear();
  setAccessToken(null);
  setCurrentFarmId(null);
  localStorage.clear();
});

afterEach(() => {
  localStorage.clear();
});

describe("FarmSelectPage 'Couldn't load your farms', independently (security-11)", () => {
  it("two quick taps on Retry send one read; the button says Loading… and is disabled meanwhile", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const farms = farmsFailOnLoad(async () => {
      await gate;
      return HttpResponse.json(FARMS);
    });
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();
    const retry = within(panel).getByRole("button", { name: "Retry" });

    await user.click(retry);
    await waitFor(() => expect(within(screen.getByTestId("farms-unavailable")).getByRole("button", { name: "Loading…" })).toBeDisabled());
    await user.click(within(screen.getByTestId("farms-unavailable")).getByRole("button", { name: "Loading…" }));
    await settle(50);
    expect(farms.calls).toBe(3);

    release();
    expect(await screen.findByText("Armoor Unit")).toBeInTheDocument();
    expect(farms.calls).toBe(3);
  }, LONG);

  it("a Retry the server refuses (403) keeps the panel and the session: no sign-out, no create form", async () => {
    farmsFailOnLoad(() => HttpResponse.json({ detail: "Forbidden" }, { status: 403 }));
    const logouts = countLogouts();
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(within(screen.getByTestId("farms-unavailable")).getByRole("button", { name: "Retry" })).toBeEnabled(),
    );
    expect(screen.queryByText("Create a farm")).not.toBeInTheDocument();
    expect(screen.queryByText(EMPTY_STATE)).not.toBeInTheDocument();
    await settle(50);
    expect(logouts.cookie).toBe(0);
    expect(replaceMock).not.toHaveBeenCalledWith("/login");
  }, LONG);

  it("after a revoke tombstone, Retry lists the farms with none marked current and lets the owner choose", async () => {
    localStorage.setItem("goatfarm.farmId", "revoked:2");
    farmsFailOnLoad(() => HttpResponse.json(FARMS));
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));

    const main = await screen.findByText("Nizamabad Main");
    expect(screen.queryByText("current")).not.toBeInTheDocument();
    expect(screen.queryByText(EMPTY_STATE)).not.toBeInTheDocument();
    expect(currentRequestScope()).toBeNull();

    await user.click(main);
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/dashboard"));
    expect(currentRequestScope()?.farmScope).toBe("1");
    expect(localStorage.getItem("goatfarm.farmId")).toBe("1");
  }, LONG);

  it("Retry, then the remembered farm, goes on into the app on that farm", async () => {
    localStorage.setItem("goatfarm.farmId", "2");
    farmsFailOnLoad(() => HttpResponse.json(FARMS));
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();

    await user.click(within(panel).getByRole("button", { name: "Retry" }));
    const armoor = await screen.findByText("Armoor Unit");
    await user.click(armoor);

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/dashboard"));
    expect(currentRequestScope()?.farmScope).toBe("2");
  }, LONG);

  it("the corner Sign out also works from the panel screen", async () => {
    farmsFailOnLoad(() => HttpResponse.json(FARMS));
    const logouts = countLogouts();
    const user = userEvent.setup();
    renderWithProviders(<FarmSelectPage />);
    const panel = await findPanel();
    const signOuts = screen.getAllByRole("button", { name: "Sign out" });
    expect(signOuts).toHaveLength(2);
    const corner = signOuts.find((button) => !panel.contains(button));
    expect(corner).toBeDefined();

    await user.click(corner as HTMLElement);

    await waitFor(() => expect(logouts.cookie).toBe(1));
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
  }, LONG);
});
