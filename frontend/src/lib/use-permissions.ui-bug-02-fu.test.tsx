/**
 * usePermissions tells "the read answered" apart from "no answer yet"
 * (ui-bug-02-fu D2). TanStack Query pauses an offline read instead of failing
 * it, and in that state `loading` and `isError` are both false while the set
 * is empty: the worker board took that for "no duty access". `answered` is
 * true only once a permission set arrived; `waitingForNetwork` marks the
 * paused read.
 */

import { onlineManager, QueryClient } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useAuth } from "@/lib/auth-context";
import { usePermissions } from "@/lib/use-permissions";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function Probe() {
  const { loading, answered, waitingForNetwork, isError, can } = usePermissions();
  const { loading: authLoading } = useAuth();
  return (
    <div>
      <span data-testid="auth-loading">{String(authLoading)}</span>
      <span data-testid="loading">{String(loading)}</span>
      <span data-testid="answered">{String(answered)}</span>
      <span data-testid="waiting">{String(waitingForNetwork)}</span>
      <span data-testid="is-error">{String(isError)}</span>
      <span data-testid="can:tasks.view">{String(can("tasks.view"))}</span>
    </div>
  );
}

function state() {
  return {
    loading: screen.getByTestId("loading").textContent,
    answered: screen.getByTestId("answered").textContent,
    waiting: screen.getByTestId("waiting").textContent,
    isError: screen.getByTestId("is-error").textContent,
    tasksView: screen.getByTestId("can:tasks.view").textContent,
  };
}

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("usePermissions answered / waitingForNetwork (ui-bug-02-fu D2)", () => {
  it("is waiting, not loading and not answered, while an offline read is paused; answers when the signal returns", async () => {
    let reads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        reads += 1;
        return HttpResponse.json({ is_owner: false, permissions: ["tasks.view"] });
      }),
    );
    onlineManager.setOnline(false);
    renderWithProviders(<Probe />);

    await waitFor(() => expect(screen.getByTestId("auth-loading")).toHaveTextContent("false"));
    await waitFor(() => expect(screen.getByTestId("waiting")).toHaveTextContent("true"));
    expect(reads).toBe(0);
    expect(state()).toEqual({
      loading: "false",
      answered: "false",
      waiting: "true",
      isError: "false",
      tasksView: "false",
    });

    onlineManager.setOnline(true);
    await waitFor(() => expect(screen.getByTestId("answered")).toHaveTextContent("true"));
    expect(state()).toEqual({
      loading: "false",
      answered: "true",
      waiting: "false",
      isError: "false",
      tasksView: "true",
    });
  });

  it("is waiting while the retry of a read that lost the signal waits for it", async () => {
    let reads = 0;
    server.use(
      http.get("/api/auth/permissions", () => {
        reads += 1;
        if (reads === 1) {
          onlineManager.setOnline(false);
          return HttpResponse.error();
        }
        return HttpResponse.json({ is_owner: false, permissions: ["tasks.view"] });
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: 1, retryDelay: 10, refetchOnWindowFocus: false } },
    });
    renderWithProviders(<Probe />, queryClient);

    await waitFor(() => expect(screen.getByTestId("waiting")).toHaveTextContent("true"));
    expect(reads).toBe(1);
    expect(state()).toMatchObject({ loading: "false", answered: "false", isError: "false" });

    onlineManager.setOnline(true);
    await waitFor(() => expect(screen.getByTestId("answered")).toHaveTextContent("true"));
    expect(reads).toBe(2);
    expect(state()).toMatchObject({ waiting: "false", tasksView: "true" });
  });

  it("is answered by an empty set: that is a real denial", async () => {
    server.use(
      http.get("/api/auth/permissions", () => HttpResponse.json({ is_owner: false, permissions: [] })),
    );
    renderWithProviders(<Probe />);

    await waitFor(() => expect(screen.getByTestId("answered")).toHaveTextContent("true"));
    expect(state()).toEqual({
      loading: "false",
      answered: "true",
      waiting: "false",
      isError: "false",
      tasksView: "false",
    });
  });

  it("is not answered after a failed read, and not waiting", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );
    renderWithProviders(<Probe />);

    await waitFor(() => expect(screen.getByTestId("is-error")).toHaveTextContent("true"));
    expect(state()).toEqual({
      loading: "false",
      answered: "false",
      waiting: "false",
      isError: "true",
      tasksView: "false",
    });
  });
});
