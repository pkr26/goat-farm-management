/**
 * breeding-04 phase A (UI-024): the health form opens with no record type.
 *
 * Before: Type started as Vaccination. Health records cannot be edited, so
 * an antibiotic treatment saved without touching the select became a
 * permanent "Vaccination" (and a vaccine record drives the herd rounds).
 * Now the type is required with nothing chosen; only a linked VACCINE or
 * DEWORMING duty may pre-select it (health/task-prefill.ts).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { farmToday } from "@/lib/format";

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

const VACCINE_DUTY: TaskOut = {
  id: 8,
  title: "Vaccinate PPR: G-003",
  title_key: null,
  title_args: {},
  due_date: TODAY,
  status: "PENDING",
  category: "VACCINE",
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

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("breeding-04: the health form has no default record type", () => {
  let posts: Record<string, unknown>[];

  beforeEach(() => {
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
          today: [VACCINE_DUTY],
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          completed_total: 0,
          completed_limit: 50,
          completed_offset: 0,
        }),
      ),
      http.get("/api/tasks/:taskId", ({ params }) =>
        params.taskId === String(VACCINE_DUTY.id)
          ? HttpResponse.json(VACCINE_DUTY)
          : new HttpResponse(null, { status: 404 }),
      ),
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

  it("opens with no type chosen and refuses to save until one is", async () => {
    const { user, dialog } = await openDialog();
    const type = within(dialog).getByLabelText("Type");
    expect(type).toHaveTextContent("Choose the type");
    expect(type).not.toHaveTextContent("Vaccination");

    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));

    expect(await within(dialog).findByText("Choose the type of record.")).toBeInTheDocument();
    expect(posts).toEqual([]);
  });

  it("a linked vaccine duty still pre-selects Vaccination", async () => {
    window.history.replaceState({}, "", "/health?task_id=8&animal_id=3");
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Vaccination"),
    );
  });

  it("unlinking the duty clears the type it chose", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), /Vaccinate PPR/);
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Vaccination"),
    );
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), "— none —");
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Choose the type"),
    );
  });
});
