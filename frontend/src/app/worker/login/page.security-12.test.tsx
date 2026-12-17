/**
 * security-12 repair: what the PIN pad shows when its sign-in waits out the
 * whole 62 s auth-cookie lock wait.
 *
 * Several tabs of one browser queuing sign-outs and sign-ins on a dead link
 * can hold the shared auth-cookie lock past a PIN sign-in's 62 s wait. The
 * sign-in then gives up without sending anything (ApiError 429, "Another
 * authentication change is still finishing"). The PIN pad must say so with
 * the server-error sentence for that answer, never "Wrong PIN", and let the
 * worker enter the PIN again, which signs in once the lock is free.
 *
 * navigator.locks is a Web Lock another tab holds: a waiter whose wait is
 * aborted leaves the queue and its callback never runs, as in a browser.
 */

import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import { mapServerError } from "@/lib/server-error-phrases";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerLoginPage from "./page";

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker/login",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const BOB = { id: 12, email: "bob@farm.in", name: "Bob", must_change_password: false };
const FARMS = [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }];
const BUSY = "Another authentication change is still finishing. Try again shortly.";

let logins = 0;
/** Whether the origin's auth-cookie lock is free (no other tab holds it). */
let lockFree = true;
let waiting: Array<() => void> = [];

function installWebLock(): void {
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: {
      request: (_name: string, options: LockOptions, callback: () => Promise<unknown>) =>
        new Promise((resolve, reject) => {
          const run = () => {
            Promise.resolve().then(callback).then(resolve, reject);
          };
          if (lockFree) {
            run();
            return;
          }
          waiting.push(run);
          options.signal?.addEventListener(
            "abort",
            () => {
              // A waiter that gives up leaves the queue: it never runs.
              waiting = waiting.filter((queued) => queued !== run);
              reject(new DOMException("The lock request was aborted.", "AbortError"));
            },
            { once: true },
          );
        }),
    },
  });
}

function press(pin: string): void {
  for (const digit of pin) fireEvent.click(screen.getByTestId(`pin-key-${digit}`));
}

beforeEach(() => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
  localStorage.setItem("herdly.tabletFarm", "3");
  setAccessToken(null);
  setCurrentFarmId(null);
  replace.mockClear();
  logins = 0;
  lockFree = true;
  waiting = [];
  installWebLock();
  server.use(
    // No session on the tablet: the PIN pad is showing.
    http.post("/api/auth/refresh", () => new HttpResponse(null, { status: 401 })),
    http.get("/api/auth/farms", () => HttpResponse.json(FARMS)),
    http.get("/api/auth/worker-roster", () =>
      HttpResponse.json({ items: [{ membership_id: 12, display_name: "Bob" }], next_after_membership_id: null }),
    ),
    http.post("/api/auth/worker-login", () => {
      logins += 1;
      return HttpResponse.json({ access_token: "bob-grant", token_type: "bearer", user: BOB });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "locks");
});

describe("a PIN sign-in past the 62 s auth-cookie lock wait (security-12)", () => {
  // T36
  it("shows the busy answer's sentence, not 'Wrong PIN', sends nothing, and a PIN entered again signs in", async () => {
    const busy = mapServerError(
      (key, vars) => translate("en", key, vars),
      BUSY,
      429,
      null,
      new ApiError(429, BUSY),
    );
    expect(busy).not.toBe(en["worker.login.wrongPin"]);
    expect(busy).not.toBe(en["worker.login.networkError"]);

    const view = renderWithProviders(<WorkerLoginPage />, createTestQueryClient());
    await view.waitForAuthIdle();
    fireEvent.click(await screen.findByRole("button", { name: "Bob" }));
    // Another tab now holds the lock past this sign-in's wait.
    lockFree = false;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    press("4321");
    fireEvent.click(screen.getByTestId("pin-sign-in"));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(61_999);
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByRole("alert")).toHaveTextContent(busy);
    expect(screen.getByTestId("pin-dots")).toHaveTextContent("—");
    expect(logins).toBe(0);
    expect(waiting).toEqual([]);

    // The keypad works again.
    press("4321");
    expect(screen.getByTestId("pin-dots")).toHaveTextContent("••••");
    expect(screen.getByTestId("pin-sign-in")).toBeEnabled();

    vi.useRealTimers();
    lockFree = true;
    fireEvent.click(screen.getByTestId("pin-sign-in"));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/worker"));
    expect(logins).toBe(1);
  });
});
