/**
 * breeding-04 phase A, independent tests (verification round 1): the health
 * form opens with no record type; only a linked VACCINE or DEWORMING duty
 * may choose one.
 *
 * Aims at what the implementer's file leaves out: a linked deworming duty
 * still pre-selects Deworming, a type the worker chose after linking a duty
 * survives unlinking it, choosing a type clears the error, and the Telugu
 * screen shows the Telugu placeholder and message.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

type User = ReturnType<typeof userEvent.setup>;

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();

function duty(id: number, category: "VACCINE" | "DEWORMING", title: string): TaskOut {
  return {
    id,
    title,
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category,
    auto_generated: true,
    animal_id: 3,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: null,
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
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
  };
}

const DEWORM_DUTY = duty(21, "DEWORMING", "Deworm — Albendazole: G-003");
const VACCINE_DUTY = duty(22, "VACCINE", "Vaccinate PPR: G-003");
const DUTIES = [DEWORM_DUTY, VACCINE_DUTY];

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("breeding-04 (independent): only a linked duty chooses the record type", () => {
  let posts: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    posts = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/health/animals", () =>
        HttpResponse.json({
          animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION" }],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: DUTIES,
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          completed_total: 0,
          completed_limit: 50,
          completed_offset: 0,
        }),
      ),
      http.get("/api/tasks/:taskId", ({ params }) => {
        const found = DUTIES.find((item) => String(item.id) === params.taskId);
        return found ? HttpResponse.json(found) : new HttpResponse(null, { status: 404 });
      }),
      http.post("/api/health/events", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 1 }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/health");
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("a linked deworming duty pre-selects Deworming", async () => {
    window.history.replaceState({}, "", `/health?task_id=${DEWORM_DUTY.id}&animal_id=3`);
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Deworming"),
    );
  });

  it("keeps a type the worker chose after linking a duty when the duty is unlinked", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), /Vaccinate PPR/);
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Vaccination"),
    );
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), "— none —");
    expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Treatment");
  });

  it("clears the missing-type message once a type is chosen", async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    expect(await within(dialog).findByText("Choose the type of record.")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Type")).toHaveAttribute("aria-invalid", "true");

    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await waitFor(() =>
      expect(within(dialog).queryByText("Choose the type of record.")).not.toBeInTheDocument(),
    );
    expect(posts).toEqual([]);
  });

  it("shows the Telugu placeholder and message on a Telugu screen", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    await screen.findByText(translate("te", "health.log.title"));
    await user.click(screen.getByRole("button", { name: translate("te", "health.addEvent") }));
    const dialog = await screen.findByRole("dialog");
    const type = within(dialog).getByLabelText(translate("te", "health.form.typeLabel"));
    expect(type).toHaveTextContent("రకం ఎంచుకోండి");
    expect(type).not.toHaveTextContent("టీకా");
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.save") }));
    expect(await within(dialog).findByText("నమోదు రకాన్ని ఎంచుకోండి.")).toBeInTheDocument();
    expect(posts).toEqual([]);
  });
});

/** Verification round 2: the next record after a save starts with no type,
 *  whether the worker or a linked duty chose the last one. */
describe("breeding-04 (independent, round 2): no type carries over to the next record", () => {
  let posts: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    posts = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/health/animals", () =>
        HttpResponse.json({
          animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION" }],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: DUTIES,
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          completed_total: 0,
          completed_limit: 50,
          completed_offset: 0,
        }),
      ),
      http.get("/api/tasks/:taskId", ({ params }) => {
        const found = DUTIES.find((item) => String(item.id) === params.taskId);
        return found ? HttpResponse.json(found) : new HttpResponse(null, { status: 404 });
      }),
      http.post("/api/health/events", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: posts.length }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/health");
  });

  async function openAgain(user: User) {
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Add event" }));
    return screen.findByRole("dialog");
  }

  it("after a treatment the worker chose, the next form asks for the type again", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Oxytetracycline");
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ type: "TREATMENT", animal_id: 3 });

    const next = await openAgain(user);
    const type = within(next).getByLabelText("Type");
    expect(type).toHaveTextContent("Choose the type");
    expect(type).not.toHaveTextContent("Treatment");
    await pickOption(user, within(next).getByRole("button", { name: "Animal *" }), /G-003/);
    await user.click(within(next).getByRole("button", { name: "Save event" }));
    expect(await within(next).findByText("Choose the type of record.")).toBeInTheDocument();
    expect(posts).toHaveLength(1);
  });

  it("after a linked deworming duty, the next form has neither the duty nor its type", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), /Deworm — Albendazole/);
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Deworming"),
    );
    await user.clear(within(dialog).getByLabelText("Product name"));
    await user.type(within(dialog).getByLabelText("Product name"), "Albendazole");
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ type: "DEWORMING", task_id: DEWORM_DUTY.id });

    const next = await openAgain(user);
    expect(within(next).getByLabelText("Type")).toHaveTextContent("Choose the type");
    expect(within(next).getByLabelText("Linked duty")).not.toHaveTextContent(/Deworm/);
  });
});
