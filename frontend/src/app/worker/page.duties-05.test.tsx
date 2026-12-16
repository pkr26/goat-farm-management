/**
 * duties-05 (fe-worker-offline-3, product-ux-gaps-1, UI-012): a duty that
 * closes only through its record form never shows a bare Done on the tablet.
 *
 * The server refuses a bare complete of a vaccination, deworming, pregnancy
 * scan or kidding duty (409), and says so on every duty as
 * `requires_form`. The card showed Done and Skip for them anyway, plus a weak
 * outlined "Open form": a vet who tapped Done got a guaranteed refusal and a
 * stuck "needs review" receipt, and offline the tablet said "Saved" while no
 * health record or withdrawal date was ever written, so a goat could be sold
 * inside its withdrawal. Now such a card has one large button that names the
 * job, or a sentence that says why it has none, and the board never saves a
 * Done for one.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import type { TaskOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import WorkerBoardPage from "./page";

const { toastInfo, toastError, toastSuccess } = vi.hoisted(() => ({
  toastInfo: vi.fn(),
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: toastSuccess, info: toastInfo, error: toastError },
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function duty(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title: `Duty ${id}`,
    title_key: null,
    title_args: {},
    due_date: today(),
    status: "PENDING",
    category: "OTHER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 4,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-12-01T00:30:00Z",
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

// The four form duties of the plan, as GET /api/tasks?view=worker sends them.
const ANIMAL_VACCINE = duty(31, {
  title: "Pre-kidding ET + TT booster: D-501",
  category: "VACCINE",
  animal_id: 5,
  action_url: "/health/new?task_id=31&animal_id=5",
  requires_form: true,
});
const BATCH_DEWORMING = duty(32, {
  title: "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
  category: "DEWORMING",
  purchase_batch_id: 4,
  action_url: "/health/new?task_id=32&purchase_batch_id=4",
  requires_form: true,
});
const HERD_VACCINE = duty(33, {
  title: "CCPP round (2027)",
  category: "VACCINE",
  action_url: "/health/new?task_id=33",
  requires_form: true,
});
const SCAN = duty(34, {
  title: "Pregnancy check: D-502",
  category: "ULTRASOUND",
  animal_id: 6,
  breeding_record_id: 9,
  action_url: "/breeding/9/ultrasound",
  requires_form: true,
});
const KIDDING = duty(35, {
  title: "Kidding due: D-503",
  category: "KIDDING_DUE",
  animal_id: 7,
  breeding_record_id: 10,
  action_url: "/kidding/new?breeding_id=10",
  requires_form: true,
});
// A generated kidding duty that lost its link: the server still marks it.
const UNLINKED_KIDDING = duty(36, {
  title: "Kidding due",
  category: "KIDDING_DUE",
  requires_form: true,
});
const FORM_DUTIES = [ANIMAL_VACCINE, BATCH_DEWORMING, HERD_VACCINE, SCAN, KIDDING, UNLINKED_KIDDING];

// Duties the plain Done still closes.
const CLEANING = duty(37, { title: "Scrub the kidding pen", category: "CLEANING", auto_generated: false });
const WEIGHING = duty(38, {
  title: "Monthly weighing round — record weights; grow-out buckets first",
  category: "WEIGHING",
});

const EVERY_PERMISSION = ["tasks.view", "tasks.complete", "health.manage", "breeding.manage", "kidding.manage"];

let board: TaskOut[] = [];
let completePosts: string[] = [];

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  toastInfo.mockClear();
  toastError.mockClear();
  toastSuccess.mockClear();
  board = [...FORM_DUTIES, CLEANING, WEIGHING];
  completePosts = [];
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(EVERY_PERMISSION),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: board,
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        today_total: board.length,
        today_offset: 0,
        overdue_total: 0,
        overdue_offset: 0,
      }),
    ),
    // The server refuses a bare complete of a form duty; with no signal the
    // request never arrives at all.
    http.post("/api/tasks/:id/complete", ({ params }) => {
      completePosts.push(String(params.id));
      return HttpResponse.error();
    }),
  );
});

function renderBoard(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function card(id: number): Promise<HTMLElement> {
  return screen.findByTestId(`worker-duty-${id}`);
}

/** jsdom applies no Tailwind: the classes that give a >=44px hit area, as
 * page.touch-targets.test.tsx checks for every button. */
const FORTY_FOUR_PX = /(^|\s)(min-h-11|min-h-\[(?:4[4-9]|[5-9][0-9])px\]|h-11)(\s|$)/;

describe("form duties on the tablet (duties-05)", () => {
  it("shows no Done and no Skip on a form duty, only a Record button that names the job", async () => {
    renderBoard("en");
    const expected: [TaskOut, string, string][] = [
      [ANIMAL_VACCINE, "Record vaccination", "/health/new?task_id=31&animal_id=5&returnTo=%2Fworker"],
      [BATCH_DEWORMING, "Record deworming", "/health/new?task_id=32&purchase_batch_id=4&returnTo=%2Fworker"],
      [HERD_VACCINE, "Record vaccination", "/health/new?task_id=33&returnTo=%2Fworker"],
      [SCAN, "Record scan result", "/breeding/9/ultrasound?returnTo=%2Fworker"],
      [KIDDING, "Record kidding", "/kidding/new?breeding_id=10&returnTo=%2Fworker"],
    ];
    for (const [task, label, href] of expected) {
      const item = await card(task.id);
      expect(within(item).queryByTestId(`complete-${task.id}`), label).not.toBeInTheDocument();
      expect(within(item).queryByTestId(`skip-${task.id}`), label).not.toBeInTheDocument();
      expect(within(item).queryAllByRole("button"), label).toEqual([]);
      // The one action is the Record button (WCAG 2.2 SC 2.4.6: its label
      // says what it does), still under its stable test hook.
      const record = within(item).getByRole("link", { name: label });
      expect(record).toBe(within(item).getByTestId(`open-form-${task.id}`));
      expect(record).toHaveAttribute("href", href);
      expect(record.className).toMatch(FORTY_FOUR_PX);
      expect(within(item).getAllByRole("link")).toHaveLength(1);
    }
    // The plain duties keep their Done and Skip, and have no Record button.
    for (const task of [CLEANING, WEIGHING]) {
      const item = await card(task.id);
      expect(within(item).getByTestId(`complete-${task.id}`)).toBeEnabled();
      expect(within(item).getByTestId(`skip-${task.id}`)).toBeEnabled();
      expect(within(item).queryByTestId(`open-form-${task.id}`)).not.toBeInTheDocument();
    }
  });

  it("says why a form duty with no link has no button, and offers no Done for it", async () => {
    renderBoard("en");
    const item = await card(UNLINKED_KIDDING.id);
    expect(within(item).getByTestId("form-hint-36")).toHaveTextContent("No form is linked to this duty.");
    expect(within(item).queryByTestId("complete-36")).not.toBeInTheDocument();
    expect(within(item).queryByTestId("skip-36")).not.toBeInTheDocument();
    expect(within(item).queryByTestId("open-form-36")).not.toBeInTheDocument();
    expect(within(item).queryAllByRole("button")).toEqual([]);
  });

  it("names the job in Telugu, with the glossary's deworming word", async () => {
    renderBoard("te");
    const labels: [TaskOut, string][] = [
      [ANIMAL_VACCINE, "టీకా నమోదు చేయండి"],
      [BATCH_DEWORMING, `${TE_CORE_TERMS.deworm.word} నమోదు చేయండి`],
      [HERD_VACCINE, "టీకా నమోదు చేయండి"],
      [SCAN, "స్కాన్ ఫలితం నమోదు చేయండి"],
      [KIDDING, "ఈత నమోదు చేయండి"],
    ];
    for (const [task, label] of labels) {
      const item = await card(task.id);
      await waitFor(() => expect(within(item).getByTestId(`open-form-${task.id}`)).toHaveTextContent(label));
      expect(within(item).getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(BATCH_DEWORMING.category).toBe("DEWORMING");
    expect(`${TE_CORE_TERMS.deworm.word} నమోదు చేయండి`).toBe("నులిపురుగుల మందు నమోదు చేయండి");
    const unlinked = await card(UNLINKED_KIDDING.id);
    expect(within(unlinked).getByText("ఈ పనికి వివరాలు నమోదు చేసే లింక్ లేదు.")).toBeInTheDocument();
  });

  it("falls back to 'Record details' for a form duty of any other kind", async () => {
    board = [
      duty(39, {
        title: "Kid coccidiosis check: NZB-014's litter",
        category: "HEALTH_CHECK",
        action_url: "/health/new?task_id=39",
        requires_form: true,
      }),
    ];
    const view = renderBoard("en");
    const item = await card(39);
    expect(within(item).getByRole("link", { name: "Record details" })).toHaveAttribute(
      "href",
      "/health/new?task_id=39&returnTo=%2Fworker",
    );
    expect(within(item).queryByTestId("complete-39")).not.toBeInTheDocument();
    view.unmount();

    renderBoard("te");
    const telugu = await card(39);
    await waitFor(() =>
      expect(within(telugu).getByTestId("open-form-39")).toHaveTextContent(TE_CORE_TERMS.recordDetails.word),
    );
  });

  it("shows the hint, never Done or Skip, to a worker who may not record the form", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    renderBoard("en");
    for (const task of [ANIMAL_VACCINE, BATCH_DEWORMING, HERD_VACCINE, SCAN, KIDDING]) {
      const item = await card(task.id);
      await waitFor(() =>
        expect(within(item).getByText("Linked form unavailable with your permissions.")).toBeInTheDocument(),
      );
      expect(within(item).queryByTestId(`complete-${task.id}`)).not.toBeInTheDocument();
      expect(within(item).queryByTestId(`skip-${task.id}`)).not.toBeInTheDocument();
      expect(within(item).queryByTestId(`open-form-${task.id}`)).not.toBeInTheDocument();
    }
    // The plain duties are unchanged.
    expect(within(await card(CLEANING.id)).getByTestId("complete-37")).toBeEnabled();
  });

  it("treats a duty with a form link as a form duty even when the answer has no flag", async () => {
    // An answer from before requires_form (the field is optional): the link
    // itself still means the server refuses a bare Done.
    const legacy: TaskOut = { ...ANIMAL_VACCINE };
    delete legacy.requires_form;
    board = [legacy, CLEANING];
    renderBoard("en");
    const item = await card(ANIMAL_VACCINE.id);
    expect(within(item).getByRole("link", { name: "Record vaccination" })).toBeInTheDocument();
    expect(within(item).queryByTestId("complete-31")).not.toBeInTheDocument();
    expect(within(item).queryByTestId("skip-31")).not.toBeInTheDocument();
  });

  it("never saves a Done for a form duty: no outbox record, no 'Saved' toast", async () => {
    // A Cleaner-role worker (tasks.complete only) vaccinating in a shed with
    // no signal: the finding's failure scenario.
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    const user = userEvent.setup();
    renderBoard("en");
    for (const task of FORM_DUTIES) {
      const item = await card(task.id);
      // Whatever completion control the card offers, tap it.
      const done = within(item).queryByTestId(`complete-${task.id}`);
      if (done !== null) await user.click(done);
    }
    await settle(50);
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toEqual([]);
    expect(completePosts).toEqual([]);
    expect(toastInfo).not.toHaveBeenCalled();
    expect(toastSuccess).not.toHaveBeenCalled();
    for (const task of FORM_DUTIES) {
      expect(screen.queryByTestId(`complete-${task.id}`)).not.toBeInTheDocument();
    }
  });

  it("still saves a plain duty's Done to the outbox when there is no signal", async () => {
    const user = userEvent.setup();
    renderBoard("en");
    await user.click(within(await card(CLEANING.id)).getByTestId("complete-37"));
    await waitFor(async () =>
      expect((await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).map((record) => record.path)).toEqual([
        "/api/tasks/37/complete",
      ]),
    );
    await waitFor(() => expect(toastInfo).toHaveBeenCalledWith("Saved — will send when online.", expect.anything()));
  });

  it("keeps every form duty out of the offline shift's Done and Skip", async () => {
    renderBoard("en");
    await waitFor(async () => {
      const shift = await readOfflineShift();
      expect(shift?.tasks).toHaveLength(board.length);
    });
    const shift = await readOfflineShift();
    for (const task of FORM_DUTIES) {
      const saved = shift?.tasks.find((item) => item.id === task.id);
      expect(saved, String(task.id)).toMatchObject({ canComplete: false, canSkip: false });
    }
    for (const task of [CLEANING, WEIGHING]) {
      const saved = shift?.tasks.find((item) => item.id === task.id);
      expect(saved, String(task.id)).toMatchObject({ canComplete: true, canSkip: true });
    }
  });
});
