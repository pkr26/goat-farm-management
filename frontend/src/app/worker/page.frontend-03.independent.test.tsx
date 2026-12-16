/**
 * frontend-03 independent verification (round 1): the worker tablet, end to
 * end from the board payload.
 *
 * The tablet is Telugu-first. Its button for a form-linked duty said 'ఫారం
 * తెరవండి', the owner console's 'Open farm' word for word, and its heading and
 * empty state said విధులు while the rest of the app said పనులు. The card's
 * link must now be an action ('వివరాలు నమోదు చేయండి') that still opens the
 * linked form, the board must say పనులు, and generated duty titles must use
 * the glossary words for heat (ఎద) and the pen.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { TE_CORE_TERMS, TE_PEN } from "@/lib/i18n/te-glossary";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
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

const TAG = "NZB-031";
// Fixed, far-future dates: the assertions never depend on today.
const DUE = "2030-02-11";
const VACCINE_FORM = "/health/new?task_id=51&animal_id=70&event_type=VACCINE";

function duty(id: number, overrides: Record<string, unknown>) {
  return {
    id,
    title: "fallback",
    due_date: DUE,
    category: "OTHER",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: true,
    action_url: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    rejected_by_id: null,
    rejected_at: null,
    skip_reason: null,
    skipped_by_id: null,
    skipped_at: null,
    created_at: "2030-02-01T00:30:00Z",
    updated_at: "2030-02-01T00:30:00Z",
    title_key: null,
    title_args: {},
    ...overrides,
  };
}

const BOARD = {
  today: [
    duty(51, {
      title: `PPR vaccine: ${TAG}`,
      category: "VACCINE",
      animal_id: 70,
      animal_tag: TAG,
      action_url: VACCINE_FORM,
    }),
    duty(52, {
      title: `Return-to-heat watch: ${TAG} — days 18–21 post-service; a standing heat means the service failed; record the observation early`,
      category: "HEAT_WATCH",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "return_to_heat_watch",
      title_args: { tag: TAG, due_date: DUE },
    }),
    duty(53, {
      title: `Move ${TAG} to DELIVERY (kidding in ~2 weeks)`,
      category: "BUCKET_MOVE",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "move_to_delivery",
      title_args: { tag: TAG, kidding_date: "2030-02-25", due_date: DUE },
    }),
  ],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 3, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

const EMPTY_BOARD = {
  today: [],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 0, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

function useBoard(board: typeof BOARD, permissions: string[]) {
  server.use(
    permissionsHandler(permissions),
    http.get("/api/tasks", () => HttpResponse.json(board)),
  );
}

function renderBoardIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function cardTitle(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  const title = within(card).getAllByText((_, element) => element?.tagName === "P")[0];
  return title.textContent ?? "";
}

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  vi.unstubAllGlobals();
});

describe("worker tablet words (frontend-03, independent round 1)", () => {
  it("offers a form-linked duty as an action that cannot be read as 'Open farm', and still opens the form", async () => {
    useBoard(BOARD, ["tasks.view", "tasks.complete", "health.manage"]);
    renderBoardIn("te");

    const link = await screen.findByTestId("open-form-51");
    // duties-05 (UI-012): the button now names the job, a vaccination here,
    // still with the record word and never ఫారం.
    expect(link).toHaveTextContent("టీకా నమోదు చేయండి");
    expect(link.textContent).toContain("నమోదు చేయండి");
    expect(link.textContent).not.toMatch(/ఫార/u);
    expect(link.textContent?.trim()).not.toBe(translate("te", "owner.overview.open"));
    // The action still deep-links to the linked health form and back.
    const href = link.getAttribute("href") ?? "";
    expect(href.startsWith("/health/new?")).toBe(true);
    expect(href).toContain("task_id=51");
    expect(href).toContain("returnTo=%2Fworker");
    // Only the form-linked duty offers it.
    expect(screen.queryByTestId("open-form-52")).not.toBeInTheDocument();
    expect(screen.queryByTestId("open-form-53")).not.toBeInTheDocument();
  });

  it("heads the board with పనులు and renders heat and pen duties in the glossary words", async () => {
    useBoard(BOARD, ["tasks.view", "tasks.complete", "health.manage"]);
    renderBoardIn("te");

    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
      `నా ${TE_CORE_TERMS.duty.many}`,
    );
    const heat = await cardTitle(52);
    expect(heat).toContain(`మళ్లీ ${TE_CORE_TERMS.heat.word}కు`);
    expect(heat).toContain(TAG);
    expect(heat).toContain("18–21");
    expect(heat).not.toMatch(/తప్తు/u);
    expect(await cardTitle(53)).toBe(`${TAG} ను ప్రసూతి ${TE_PEN.to} మార్చండి (సుమారు 2 వారాల్లో ప్రసవం)`);
    expect(document.body.textContent).not.toMatch(/విధు|విధి|పెంట|బకెట్|ఫారం తెరవండి/u);
  });

  it("says there are no duties with పనులు on an empty board", async () => {
    useBoard(EMPTY_BOARD, ["tasks.view", "tasks.complete"]);
    renderBoardIn("te");
    expect(await screen.findByText(`ప్రస్తుతం ${TE_CORE_TERMS.duty.many} లేవు`)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/విధులు/u);
  });

  it("names the English action by the job (duties-05: 'Record vaccination') and keeps its link", async () => {
    useBoard(BOARD, ["tasks.view", "tasks.complete", "health.manage"]);
    renderBoardIn("en");
    const link = await screen.findByTestId("open-form-51");
    expect(link).toHaveTextContent("Record vaccination");
    expect((link.getAttribute("href") ?? "").startsWith("/health/new?")).toBe(true);
  });
});
