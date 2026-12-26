/**
 * health-05 independent verification (be-health-cadence-7, x-performance-1),
 * page level.
 *
 * A herd round's pen with more than 250 animals still needing the dose used
 * to dead-end on a 409. The dialog now asks a linked herd round's review for
 * one set at a time (allow_partial), names the set, and after a set is saved
 * stays open for the next one. These cases drive the real HealthPage against
 * MSW and aim at what the implementer's tests leave open: the deep link from
 * the duty board (no navigation until the pen's last set), a refused set save
 * (the typed cost must survive: nothing was booked), the Telugu copy, the
 * unlinked review that must stay a whole-pen snapshot, and the saved-set note
 * that must not outlive its component or its dialog.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

const { pushMock, replaceMock } = vi.hoisted(() => ({
  pushMock: vi.fn(),
  replaceMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;
type Body = Record<string, unknown>;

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

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-11-01T00:00:00Z", created_by_id: null, action_url: null,
};

/** 260 Breeding does on the round's list, still needing PPR: ids 1..260. */
const PEN = Array.from({ length: 260 }, (_, index) => index + 1);
/** A small pen reviewed without a duty (an ad-hoc treatment). */
const SMALL_PEN = [501, 502, 503];

const CHUNK_TE =
  `ఈ రౌండ్ లిస్టులో సంతానోత్పత్తి ${TE_PEN.in} ఇంకా PPR ఇవ్వాల్సిన మేకలు 260; ఈ విడతలో వాటిలో 250 మేకలు ఉన్నాయి. `
  + "ఈ విడతను నమోదు చేసి, తర్వాత మిగతా మేకలను సమీక్షించండి.";
const NOTE_TE =
  `250 మేకలకు నమోదు సేవ్ అయింది. ఈ రౌండ్ లిస్టులో సంతానోత్పత్తి ${TE_PEN.in} ఇంకా కొన్ని మేకలకు PPR ఇవ్వాలి: `
  + "తర్వాతి విడతను సమీక్షించండి.";
const COST_TE =
  "ఖర్చు స్థలాన్ని ఖాళీ చేశాం: తర్వాతి విడతకు అయిన ఖర్చు మాత్రమే రాయండి; "
  + "లేకపోతే ఇప్పటికే సేవ్ అయిన ఖర్చు రెండుసార్లు లెక్కలో పడుతుంది.";
const TOAST_TE =
  `250 మేకల కోసం ఆరోగ్య నమోదు సేవ్ అయింది. ఈ ${TE_PEN.in} లిస్టులోని ఇంకా కొన్ని మేకలకు ఇవ్వాల్సి ఉంది.`;

describe("HealthPage herd round recorded in sets, independent (health-05)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let recorded: Set<number>;
  /** When set, the next record POST is refused as a stale set. */
  let refuseNextRecord: boolean;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.error).mockClear();
    pushMock.mockClear();
    replaceMock.mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    previewBodies = [];
    recorded = new Set();
    refuseNextRecord = false;
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        if (refuseNextRecord) {
          refuseNextRecord = false;
          return HttpResponse.json({
            detail: "A selected round component is already recorded; review the remaining targets",
            code: "STALE_STATE_CONFLICT",
          }, { status: 409 });
        }
        const ids = body.expected_animal_ids as number[];
        ids.forEach((id) => recorded.add(id));
        return HttpResponse.json(ids.map((id) => ({ id: 1000 + id, animal_id: id })), {
          status: 201,
        });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        const linked = target.task_id === 12;
        const pool = linked ? PEN.filter((id) => !recorded.has(id)) : SMALL_PEN;
        // The real server returns sets only for an allow_partial round review.
        const ids = target.allow_partial === true ? pool.slice(0, 250) : pool;
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: (target.bucket ?? "BREEDING") as HealthBulkTargetPreviewOut["bucket"],
          purchase_batch_id: null, task_id: linked ? 12 : null,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `D-${id}`, name: null })),
          target_animal_ages_months: ids.map(() => 24),
          target_count: ids.length, max_targets: 250,
          has_more: target.allow_partial === true && pool.length > ids.length,
          matching_count: target.allow_partial === true ? pool.length : null,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        task_id: 12, task_status: "PENDING", initialized: true,
        snapshot_at: "2026-11-20T05:00:00Z", required_components: ["PPR"],
        total_targets: 260, excluded_targets: 0, covered_targets: recorded.size,
        remaining_units: 260 - recorded.size, available_additions: 0, limit: 50, offset: 0,
        targets: [],
      })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [herdTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(herdTask)),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
    window.history.replaceState({}, "", "/health");
  });

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  async function openDialog(user: User) {
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    // breeding-04: the record type is chosen (Vaccination was the old default).
    await chooseEventType(user, dialog);
    return dialog;
  }

  async function linkRound(user: User, dialog: HTMLElement) {
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } },
    );
  }

  async function review(user: User, dialog: HTMLElement, count: number) {
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const label = count === 1 ? "Confirm for 1 animal" : `Confirm for ${count} animals`;
    return within(dialog).findByRole("button", { name: label });
  }

  it("stays on the dialog for a deep-linked round until the pen's last set, then returns", async () => {
    window.history.replaceState({}, "", "/health?task_id=12&returnTo=%2Ftasks%3Ftab%3Doverdue");
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } },
    );

    await user.click(await review(user, dialog, 250));
    await within(dialog).findByTestId("health-chunk-next");
    expect(recordBodies).toHaveLength(1);
    expect(recordBodies[0]).toMatchObject({
      task_id: 12, bucket: "BREEDING", expected_animal_ids: PEN.slice(0, 250),
    });
    // The duty is not done yet: returning to the board now would strand the
    // remaining does with an open round and no dialog.
    expect(pushMock).not.toHaveBeenCalled();
    expect(replaceMock).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();

    await user.click(await review(user, dialog, 10));
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/tasks?tab=overdue"));
    expect(recordBodies).toHaveLength(2);
    expect(recordBodies[1]).toMatchObject({ task_id: 12, expected_animal_ids: PEN.slice(250) });
    expect(previewBodies.every((body) => body.allow_partial === true)).toBe(true);
  });

  it("keeps the typed cost when a set's save is refused, and books it on the retried set", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await linkRound(user, dialog);
    await user.type(within(dialog).getByLabelText(/^Total cost/), "2500");

    refuseNextRecord = true;
    await user.click(await review(user, dialog, 250));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    // Nothing was saved: no "set saved" toast or note, and the cost the
    // operator typed is still there (clearing it would lose the set's expense).
    await within(dialog).findByRole("button", { name: "Review target animals" });
    expect(toast.success).not.toHaveBeenCalled();
    expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText(/^Total cost/)).toHaveValue("2500");
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();

    await user.click(await review(user, dialog, 250));
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    expect(recordBodies[1]).toMatchObject({ cost: 2500, expected_animal_ids: PEN.slice(0, 250) });
    await within(dialog).findByTestId("health-chunk-next");
    expect(within(dialog).getByLabelText(/^Total cost/)).toHaveValue("");
  });

  it("carries the dose date, product and meat-withdrawal date into the next set", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await linkRound(user, dialog);
    const dosed = addDays(farmToday(), -1);
    const withdrawal = addDays(farmToday(), 20);
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: dosed },
    });
    await user.type(within(dialog).getByLabelText("Product name"), "Raksha PPR");
    await user.click(within(dialog).getByText("Advanced traceability & compliance"));
    fireEvent.change(within(dialog).getByLabelText("Withdrawal until"), {
      target: { value: withdrawal },
    });
    await user.type(within(dialog).getByLabelText("Administered by"), "Ramesh");

    // medicine-register repair (I24): a backdated record waits for the medicine check to settle.
    const first = await review(user, dialog, 250);
    await waitFor(() => expect(first).toBeEnabled());
    await user.click(first);
    await within(dialog).findByTestId("health-chunk-next");
    const second = await review(user, dialog, 10);
    await waitFor(() => expect(second).toBeEnabled());
    await user.click(second);
    await waitFor(() => expect(recordBodies).toHaveLength(2));
    const carried = {
      date: dosed, product_name: "Raksha PPR", withdrawal_until: withdrawal,
      administered_by: "Ramesh", disease_target: "PPR", type: "VACCINE", task_id: 12,
    };
    // Both sets were dosed together: a set saved without its withdrawal date
    // would let those does go to sale inside the withdrawal period.
    expect(recordBodies[0]).toMatchObject(carried);
    expect(recordBodies[1]).toMatchObject(carried);
  });

  it("names the set, the saved note and the toast in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?task_id=12");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: "ఆరోగ్య నమోదు చేర్చు" });
    await pickOption(
      user, within(dialog).getByRole("combobox", { name: `${TE_PEN.one} *` }), "సంతానోత్పత్తి",
    );
    fireEvent.change(
      await within(dialog).findByRole("combobox", { name: "నమోదు చేస్తున్న భాగం" }),
      { target: { value: "PPR" } },
    );
    await user.type(within(dialog).getByLabelText(/^మొత్తం ఖర్చు/), "900");

    await user.click(within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" }));
    expect(await within(dialog).findByTestId("health-chunk-progress")).toHaveTextContent(CHUNK_TE);
    expect(within(dialog).queryByText(/Reviewing/)).toBeNull();

    await user.click(within(dialog).getByRole("button", { name: "250 మేకల కోసం నిర్ధారించండి" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(TOAST_TE));
    const note = await within(dialog).findByTestId("health-chunk-next");
    expect(note).toHaveTextContent(NOTE_TE);
    expect(note).toHaveTextContent(COST_TE);
    expect(note.textContent ?? "").not.toMatch(/Saved for|cost box/);
  });

  it("keeps an unlinked pen review a whole-pen snapshot that closes on save", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");

    await user.click(await review(user, dialog, 3));
    // herd-round-deferrals-and-spacing: an unlinked vaccine review says what the
    // record gives (here an unnamed vaccine on the date box), so it leaves out the
    // goats the one deferral rule defers.
    expect(previewBodies).toEqual([{ scope: "bucket", bucket: "BREEDING", vaccine: { date: farmToday() } }]);
    expect(within(dialog).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    expect(recordBodies[0]).toMatchObject({ expected_animal_ids: SMALL_PEN, task_id: null });
    expect(toast.success).toHaveBeenCalledWith("Health event recorded for 3 animals.");
  });

  it("drops the saved-set note when the component is cleared or the dialog is reopened", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await linkRound(user, dialog);
    await user.click(await review(user, dialog, 250));
    await within(dialog).findByTestId("health-chunk-next");

    // Another component (here: none chosen) is not the set that was saved.
    const component = within(dialog).getByRole("combobox", { name: "Component being recorded" });
    fireEvent.change(component, { target: { value: "" } });
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-chunk-next")).not.toBeInTheDocument());
    fireEvent.change(component, { target: { value: "PPR" } });
    // Coming back to the same component shows the still-true note again,
    // never a stale review: the next review is still required.
    expect(within(dialog).getByRole("button", { name: "Review target animals" })).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const reopened = await screen.findByRole("dialog", { name: "Add health event" });
    await linkRound(user, reopened);
    expect(within(reopened).queryByTestId("health-chunk-next")).not.toBeInTheDocument();
    expect(within(reopened).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    // The reopened dialog's first review is the next set of the pen.
    await review(user, reopened, 10);
    expect(within(reopened).queryByTestId("health-chunk-progress")).not.toBeInTheDocument();
    expect(previewBodies.at(-1)).toEqual({
      scope: "bucket", bucket: "BREEDING", task_id: 12, round_component: "PPR", allow_partial: true,
    });
  });
});
