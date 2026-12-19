/**
 * health-07: the anti-coccidial drench is a TREATMENT programme (its
 * template's event_type), so a treatment record may cite it by its exact
 * name and the schedule counts it. The record form's free-text schedule box
 * for a treatment suggests the TREATMENT programmes, and still takes any other
 * text (a re-check schedule's name).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { SCHEDULE_TEMPLATES, server } from "@/test/msw-server";
import { chooseEventType } from "@/test/explicit-choices";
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

const DRENCH = "Anti-coccidial drench";
const ANIMALS = [{ id: 3, tag_number: "K-003", name: null, current_bucket: "FEMALE_KIDS" }];

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("a treatment cites the coccidiosis drench (health-07)", () => {
  let posted: Record<string, unknown> | null;

  beforeEach(() => {
    posted = null;
    server.use(
      http.get("/api/health/schedule-templates", () =>
        HttpResponse.json({
          templates: [
            ...SCHEDULE_TEMPLATES,
            {
              id: 13,
              name: DRENCH,
              timing_note: "Not a calendar dose",
              event_type: "TREATMENT",
              next_due_short_gap_days: 14,
              booster_round: false,
            },
          ],
        }),
      ),
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.post("/api/health/events", async ({ request }) => {
        posted = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json([], { status: 201 });
      }),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: 1, limit: 50, offset: 0 }),
      ),
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: [],
          overdue: [],
          upcoming: [],
          awaiting: [],
          completed: [],
          completed_total: 0,
          completed_limit: 50,
          completed_offset: 0,
        }),
      ),
    );
  });

  async function openTreatment() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Treatment");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    return { user, dialog };
  }

  it("suggests the treatment programmes and posts the drench's exact name", async () => {
    const { user, dialog } = await openTreatment();
    const schedule = within(dialog).getByLabelText("Schedule/template name");
    expect(schedule.tagName).toBe("INPUT");
    await waitFor(() => expect(schedule).toHaveAttribute("list", "treatment-schedule-templates"));
    const list = within(dialog).getByTestId("treatment-schedule-templates");
    const values = Array.from(list.querySelectorAll("option")).map((option) => option.value);
    // Only the TREATMENT programmes: no vaccine and no deworming name.
    expect(values).toEqual([DRENCH]);

    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /K-003/);
    await user.type(within(dialog).getByLabelText("Product name"), "Amprolium");
    await user.type(schedule, DRENCH);
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toMatchObject({ type: "TREATMENT", schedule_template_name: DRENCH });
  });

  it("offers no suggestion list for a vaccine, which keeps its programme select", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    expect(within(dialog).queryByTestId("treatment-schedule-templates")).toBeNull();
    const schedule = within(dialog).getByLabelText("Schedule/template name");
    await user.click(schedule);
    // The drench is no vaccine: the select lists the VACCINE programmes only.
    expect(screen.queryByRole("option", { name: new RegExp(DRENCH) })).toBeNull();
    expect(await screen.findByRole("option", { name: /^FMD/ })).toBeInTheDocument();
  });
});
