/**
 * UI-069 (ui-bug-02): on the shared tablet a board that failed to load must
 * never look like "no duties". The failure is a red alert with its own title,
 * a no-signal icon and a large Retry; the friendly empty state stays reserved
 * for a board that loaded and is genuinely empty. (Since ui-bug-02-fu R1 the
 * no-signal copy is for a request that never reached the server; a server
 * that answered with an error is covered in page.ui-bug-02-fu.test.tsx.)
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const EMPTY_BOARD = {
  today: [],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 0, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

let reads: number;

beforeEach(() => {
  window.localStorage.clear();
  reads = 0;
});

function failFirstRead() {
  server.use(
    http.get("/api/tasks", () => {
      reads += 1;
      // The first read never reaches the server (the signal dropped).
      return reads === 1 ? HttpResponse.error() : HttpResponse.json(EMPTY_BOARD);
    }),
  );
}

describe("worker board load failure", () => {
  it("is a red alert with Retry, never the 'no duties' state", async () => {
    failFirstRead();
    const user = userEvent.setup();
    renderWithProviders(<WorkerBoardPage />, createTestQueryClient());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent("Duties could not load");
    expect(alert).toHaveTextContent("This is not an empty list.");
    // The tablet's failure icon says "no signal", not the duty clipboard the
    // empty state uses.
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();
    expect(alert.querySelector("svg.lucide-clipboard-list")).toBeNull();
    expect(screen.queryByText("No duties right now")).not.toBeInTheDocument();

    const retry = screen.getByRole("button", { name: "Retry" });
    // The worker surface's touch floor: at least h-11 (44 px).
    expect(retry.className).toMatch(/(^|\s)(h-11|h-14|min-h-11)(\s|$)/);
    await user.click(retry);

    // Retry refetches; the board that now loads empty shows the friendly state.
    await waitFor(() => expect(reads).toBe(2));
    expect(await screen.findByText("No duties right now")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("speaks Telugu on the Telugu-first tablet", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    failFirstRead();
    renderWithProviders(
      <LanguageProvider>
        <WorkerBoardPage />
      </LanguageProvider>,
      createTestQueryClient(),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("పనులు లోడ్ కాలేదు");
    expect(alert).toHaveTextContent("ఇది ఖాళీ జాబితా కాదు.");
    expect(screen.getByRole("button", { name: "మళ్ళీ ప్రయత్నించు" })).toBeInTheDocument();
    expect(screen.queryByText("ప్రస్తుతం పనులు లేవు")).not.toBeInTheDocument();
  });
});
