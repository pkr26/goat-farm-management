/**
 * health-04 independent verification (fe-health-screening-1), page level.
 *
 * The herd-round cohort editor shares one "Reason for cohort change" field
 * between "Add an animal to this round" and "Exclude selected targets". It used to sit
 * inside the record <form>, so Enter there recorded the dose for every
 * reviewed goat, including the one being excluded. Health events cannot be
 * edited or deleted. These cases drive the real HealthPage against MSW and
 * aim at what the implementer's own tests leave open: the whole
 * exclude -> re-review -> record path, the addition and "both ready" Enter
 * cases on the page, a preview that lands after a cohort edit, a failed
 * exclusion, a tick inside the async validation window, holds that must not
 * outlive the panel (unlinked duty, closed dialog), and the Telugu hint.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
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

// hfu-12 re-baseline: the round panel repeats this hint beside Add and Exclude
// (round-pending-note), so a dialog-wide getByText finds two: the footer's
// copy is checked by its test id.
const HINT = "Finish or clear the change to the round list before recording.";
const HINT_TE = "నమోదు చేసే ముందు రౌండ్ లిస్టులో చేసిన మార్పును పూర్తి చేయండి లేదా తీసివేయండి.";

const herdTask: TaskOut = {
  id: 12, title: "Herd PPR round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-11-01T00:00:00Z", created_by_id: null, action_url: null,
};

function roundTarget(id: number, tag: string, excluded: string | null) {
  return {
    animal_id: id, animal_tag: tag, animal_status: "ACTIVE", current_bucket: "BREEDING",
    covered_components: [], earlier_dose_components: [], exclusion_reason: excluded,
    excluded_by_id: excluded ? 1 : null, excluded_at: excluded ? "2026-11-26T05:00:00Z" : null,
    inclusion_reason: null, added_at: "2026-11-20T05:00:00Z",
  };
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((finish) => { resolve = finish; });
  return { promise, resolve };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

describe("HealthPage herd-round cohort edits, independent (health-04)", () => {
  let recordBodies: Body[];
  let previewBodies: Body[];
  let exclusionBodies: Body[];
  let additionBodies: Body[];
  /** Server-side cohort state: excluded reasons by animal id, and added ids. */
  let exclusions: Map<number, string>;
  let additions: number[];
  let previewGate: Promise<void> | null;
  let exclusionGate: Promise<void> | null;
  let exclusionFails: boolean;
  /** Extra round fields (health-02/03 markers) a case adds to the response. */
  let roundExtras: Record<string, unknown>;
  let earlierDose: Record<number, string[]>;

  beforeEach(() => {
    recordBodies = [];
    previewBodies = [];
    exclusionBodies = [];
    additionBodies = [];
    exclusions = new Map();
    additions = [];
    previewGate = null;
    exclusionGate = null;
    exclusionFails = false;
    roundExtras = {};
    earlierDose = {};
    const cohort = () => [
      { id: 3, tag: "G-003" }, { id: 4, tag: "G-004" },
      ...additions.map((id) => ({ id, tag: `NEW-${id}` })),
    ];
    const round = () => ({
      task_id: 12, task_status: "PENDING", initialized: true, snapshot_at: "2026-11-20T05:00:00Z",
      required_components: ["PPR"], total_targets: cohort().length,
      excluded_targets: exclusions.size, covered_targets: 0,
      remaining_units: cohort().length - exclusions.size, available_additions: 0,
      limit: 50, offset: 0,
      targets: cohort().map(({ id, tag }) => ({
        ...roundTarget(id, tag, exclusions.get(id) ?? null),
        earlier_dose_components: earlierDose[id] ?? [],
      })),
      ...roundExtras,
    });
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events", async ({ request }) => {
        recordBodies.push((await request.json()) as Body);
        return HttpResponse.json([], { status: 201 });
      }),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Body;
        previewBodies.push(target);
        if (previewGate) await previewGate;
        // The server previews the cohort as it stands: excluded goats are out.
        const ids = cohort().map(({ id }) => id).filter((id) => !exclusions.has(id));
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "BREEDING", purchase_batch_id: null, task_id: 12,
          round_component: (target.round_component ?? null) as string | null,
          target_animal_ids: ids,
          target_animals: ids.map((id) => ({ id, tag_number: `G-00${id}`, name: null })),
          target_count: ids.length, max_targets: 250,
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", () => HttpResponse.json(round())),
      http.post("/api/health/rounds/12/exclusions", async ({ request }) => {
        const body = (await request.json()) as { animal_ids: number[]; reason: string };
        exclusionBodies.push(body);
        if (exclusionGate) await exclusionGate;
        if (exclusionFails) {
          return HttpResponse.json(
            { detail: "Only a pending health round can change" }, { status: 409 });
        }
        for (const id of body.animal_ids) exclusions.set(id, body.reason);
        return HttpResponse.json(round());
      }),
      http.post("/api/health/rounds/12/targets", async ({ request }) => {
        const body = (await request.json()) as { animal_ids: number[]; reason: string };
        additionBodies.push(body);
        additions.push(...body.animal_ids);
        return HttpResponse.json(round());
      }),
      http.get("/api/health/animals", () => HttpResponse.json({
        animals: [{ id: 31, tag_number: "NEW-31", name: null, current_bucket: "BREEDING" }],
        total: 1, limit: 50, offset: 0,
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

  /** The finding's setup: Whole bucket, Breeding, the herd PPR round, PPR. */
  async function linkRound() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    return { user, dialog };
  }

  async function review(user: User, dialog: HTMLElement, count: number) {
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const label = count === 1 ? "Confirm for 1 animal" : `Confirm for ${count} animals`;
    return within(dialog).findByRole("button", { name: label });
  }

  const tickBox = (dialog: HTMLElement, id: number) =>
    within(dialog).findByTestId(`round-target-${id}`);
  const reasonBox = (dialog: HTMLElement) => within(dialog).getByTestId("round-reason");
  const recordButton = (dialog: HTMLElement) =>
    within(dialog).getByRole("button", { name: /Review target animals|Confirm for|Reviewing targets/ });

  async function pickArrival(user: User, dialog: HTMLElement, name: string | RegExp) {
    await user.click(within(dialog).getByRole("button", { name: "Animal to add" }));
    await user.click(await screen.findByRole("option", { name }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Choose an animal" })).toBeNull());
  }

  it("excludes the sick goat on Enter, then a fresh review records the dose for G-003 only", async () => {
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);

    await user.click(await tickBox(dialog, 4));
    await user.type(reasonBox(dialog), "Sick - vet deferred{Enter}");
    await waitFor(() =>
      expect(exclusionBodies).toEqual([{ animal_ids: [4], reason: "Sick - vet deferred" }]));
    // The server now lists G-004 as excluded, and its box is locked.
    await waitFor(() => expect(within(dialog).getByText(/Exclusion reason/)).toBeInTheDocument());
    expect(await tickBox(dialog, 4)).toBeDisabled();
    expect(recordBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);

    // The old "Confirm for 2" is gone: a new review describes the new cohort.
    const confirm = await review(user, dialog, 1);
    expect(previewBodies).toHaveLength(2);
    await user.click(confirm);
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket", bucket: "BREEDING", task_id: 12, expected_animal_ids: [3],
    });
  });

  it("runs only the addition on Enter with an arrival chosen, and records nothing", async () => {
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);
    await pickArrival(user, dialog, /NEW-31/);
    // A chosen arrival alone already drops the snapshot and holds the record.
    expect(within(dialog).queryByRole("button", { name: /Confirm for/ })).toBeNull();
    expect(recordButton(dialog)).toBeDisabled();

    await user.type(reasonBox(dialog), "Bought at Bodhan shandy, quarantine done{Enter}");
    await waitFor(() => expect(additionBodies).toEqual([
      { animal_ids: [31], reason: "Bought at Bodhan shandy, quarantine done" },
    ]));
    await settle();
    expect(exclusionBodies).toEqual([]);
    expect(recordBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);
    // Saved: the hold lifts, and the button asks for a fresh review.
    await waitFor(() => expect(recordButton(dialog)).toBeEnabled());
    expect(recordButton(dialog)).toHaveTextContent("Review target animals");
    expect(within(dialog).queryByText(HINT)).toBeNull();
  });

  it("does nothing on Enter when a tick and an arrival share the reason, and keeps the record held", async () => {
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);
    await user.click(await tickBox(dialog, 4));
    await pickArrival(user, dialog, /NEW-31/);
    await user.type(reasonBox(dialog), "Mixed change{Enter}");
    await user.keyboard("{Enter}");
    await settle();

    expect(exclusionBodies).toEqual([]);
    expect(additionBodies).toEqual([]);
    expect(recordBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);
    expect(recordButton(dialog)).toBeDisabled();
    expect(recordButton(dialog)).toHaveTextContent("Review target animals");
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
    // The operator's edit is kept for them to resolve.
    expect(reasonBox(dialog)).toHaveValue("Mixed change");
    expect(await tickBox(dialog, 4)).toBeChecked();
  });

  it("treats a typed reason with nothing ticked as pending and never records on Enter", async () => {
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);
    await user.type(reasonBox(dialog), "Checking pen{Enter}");
    await user.keyboard("{Enter}");
    await settle();

    expect(recordBodies).toEqual([]);
    expect(exclusionBodies).toEqual([]);
    expect(additionBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);
    expect(recordButton(dialog)).toBeDisabled();
    expect(recordButton(dialog)).toHaveAccessibleDescription(HINT);
  });

  it("drops a preview that lands after a cohort edit, so a stale 'Confirm for 2' never returns", async () => {
    const gate = deferred();
    previewGate = gate.promise;
    const { user, dialog } = await linkRound();
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await waitFor(() => expect(previewBodies).toHaveLength(1));
    expect(recordButton(dialog)).toHaveTextContent("Reviewing targets");

    // The operator ticks G-004 while the review is still on the wire.
    await user.click(await tickBox(dialog, 4));
    gate.resolve();
    await settle();

    expect(within(dialog).queryByRole("button", { name: /Confirm for/ })).toBeNull();
    expect(recordButton(dialog)).toHaveTextContent("Review target animals");
    expect(recordButton(dialog)).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);

    // Unticking releases the button, but only for a fresh review.
    await user.click(await tickBox(dialog, 4));
    expect(recordButton(dialog)).toBeEnabled();
    expect(recordButton(dialog)).toHaveTextContent("Review target animals");
    previewGate = null;
    await review(user, dialog, 2);
    expect(previewBodies).toHaveLength(2);
    expect(recordBodies).toEqual([]);
  });

  it("keeps the record held after a failed exclusion until the edit is cleared", async () => {
    exclusionFails = true;
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);
    await user.click(await tickBox(dialog, 4));
    await user.type(reasonBox(dialog), "Sick{Enter}");
    await waitFor(() => expect(exclusionBodies).toHaveLength(1));
    // The panel reports the failure; the operator's edit survives it.
    await waitFor(() =>
      expect(within(dialog).getAllByRole("alert").length).toBeGreaterThan(0));
    expect(reasonBox(dialog)).toHaveValue("Sick");
    expect(await tickBox(dialog, 4)).toBeChecked();
    expect(recordButton(dialog)).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
    expect(recordBodies).toEqual([]);

    await user.click(await tickBox(dialog, 4));
    expect(recordButton(dialog)).toBeDisabled();
    await user.clear(reasonBox(dialog));
    expect(recordButton(dialog)).toBeEnabled();
    expect(recordButton(dialog)).toHaveTextContent("Review target animals");
    expect(within(dialog).queryByText(HINT)).toBeNull();
    expect(recordBodies).toEqual([]);
  });

  it("refuses the record when a goat is ticked while the confirm click is still validating", async () => {
    const { user, dialog } = await linkRound();
    const confirm = await review(user, dialog, 2);
    const box = await tickBox(dialog, 4);
    // Confirm, then tick before react-hook-form's async validation resolves:
    // the submit closure still holds the reviewed [3, 4] snapshot.
    fireEvent.click(confirm);
    fireEvent.click(box);
    await settle();

    expect(recordBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);
    expect(box).toBeChecked();
    expect(recordButton(dialog)).toBeDisabled();
    expect(screen.getByRole("dialog", { name: "Add health event" })).toBeInTheDocument();
  });

  it("refuses Enter in a record field and a direct submit while a reviewed cohort has a pending tick", async () => {
    const { user, dialog } = await linkRound();
    await review(user, dialog, 2);
    await user.click(await tickBox(dialog, 4));
    await user.type(within(dialog).getByLabelText(/^Product name/), "Raksha PPR{Enter}");
    fireEvent.submit(within(dialog).getByLabelText(/^Product name/).closest("form")!);
    await settle();

    expect(recordBodies).toEqual([]);
    expect(previewBodies).toHaveLength(1);
    expect(exclusionBodies).toEqual([]);
  });

  it("lifts the hold when the round duty is unlinked, and a relinked round starts clean", async () => {
    const { user, dialog } = await linkRound();
    await user.click(await tickBox(dialog, 4));
    await user.type(reasonBox(dialog), "Lame");
    expect(recordButton(dialog)).toBeDisabled();

    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), "— none —");
    await waitFor(() => expect(within(dialog).queryByTestId("round-reason")).toBeNull());
    expect(within(dialog).queryByText(HINT)).toBeNull();
    expect(within(dialog).queryByTestId("round-pending-hint")).toBeNull();
    const button = within(dialog).getByRole("button", { name: /Review target animals|Save event/ });
    expect(button).toBeEnabled();

    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Herd PPR round/);
    expect(await tickBox(dialog, 4)).not.toBeChecked();
    expect(reasonBox(dialog)).toHaveValue("");
    expect(within(dialog).queryByText(HINT)).toBeNull();
    expect(recordBodies).toEqual([]);
    expect(exclusionBodies).toEqual([]);
  });

  it("does not carry a pending hold into the next dialog session", async () => {
    const { user, dialog } = await linkRound();
    await user.click(await tickBox(dialog, 4));
    await user.type(reasonBox(dialog), "Too young");
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add health event" })).toBeNull());

    await user.click(screen.getByRole("button", { name: "Add event" }));
    const next = await screen.findByRole("dialog", { name: "Add health event" });
    expect(within(next).queryByText(HINT)).toBeNull();
    await user.click(within(next).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(next).getByRole("combobox", { name: "Bucket *" }), "Breeding");
    await pickOption(user, within(next).getByLabelText(/Linked duty/), /Herd PPR round/);
    expect(await tickBox(next, 4)).not.toBeChecked();
    expect(within(next).queryByText(HINT)).toBeNull();
    expect(recordButton(next)).toBeEnabled();
    expect(recordBodies).toEqual([]);
    expect(exclusionBodies).toEqual([]);
  });

  it("renders the whole round panel outside every form and fieldset of the dialog", async () => {
    const { dialog } = await linkRound();
    const panel = within(dialog).getByRole("region", { name: "Herd round progress" });
    expect(panel.closest("form")).toBeNull();
    expect(panel.closest("fieldset")).toBeNull();
    for (const control of [
      await tickBox(dialog, 3), await tickBox(dialog, 4), reasonBox(dialog),
      within(dialog).getByTestId("round-add"), within(dialog).getByTestId("round-exclude"),
    ]) {
      expect(panel).toContainElement(control);
      expect(control.closest("form")).toBeNull();
    }
    // The form's only submit button stays the record button.
    const form = recordButton(dialog).closest("form")!;
    expect(form.querySelectorAll("button[type='submit']")).toHaveLength(1);
  });

  it("keeps the health-02/03 round markers in the moved panel and holds the record from it", async () => {
    roundExtras = { quarantine_animals: 2, quarantine_joins_on_release: true, young_stock_animals: 3 };
    earlierDose = { 3: ["PPR"] };
    const { user, dialog } = await linkRound();
    const panel = within(dialog).getByRole("region", { name: "Herd round progress" });
    // hfu-02 re-baseline: the rewritten note (the release joins the batch).
    expect(within(panel).getByTestId("round-quarantine-note")).toHaveTextContent(
      "2 animals in purchase-batch quarantine are not on this list");
    expect(within(panel).getByTestId("round-young-stock-note")).toBeInTheDocument();
    expect(within(panel).getByTestId("round-target-earlier-3")).toHaveTextContent(
      "Covered by an earlier dose: PPR");
    expect(within(panel).queryByTestId("round-target-earlier-4")).toBeNull();
    expect(within(panel).getByTestId("round-target-bucket-4")).toHaveTextContent("Bucket: Breeding");

    await review(user, dialog, 2);
    await user.click(await tickBox(dialog, 4));
    expect(recordButton(dialog)).toBeDisabled();
    expect(within(dialog).getByTestId("round-pending-hint")).toHaveTextContent(HINT);
  });

  it("shows the hold in Telugu on a deep-linked round and keeps the record disabled", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    window.history.replaceState({}, "", "/health?task_id=12");
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog", { name: "ఆరోగ్య నమోదు చేర్చు" });
    const box = await within(dialog).findByTestId("round-target-4");
    expect(box).toHaveAccessibleName("మినహాయించడానికి G-004 ఎంచుకోండి");
    expect(within(dialog).queryByText(HINT_TE)).toBeNull();

    fireEvent.click(box);
    // hfu-12 re-baseline: the panel repeats the hint beside Add and Exclude,
    // so the footer's copy is found by its test id.
    const hint = await within(dialog).findByTestId("round-pending-hint");
    expect(hint).toHaveTextContent(HINT_TE);
    expect(within(dialog).queryByText(HINT)).toBeNull();
    const record = within(dialog).getByRole("button", { name: "లక్ష్య మేకలను సమీక్షించండి" });
    expect(record).toBeDisabled();
    expect(record).toHaveAccessibleDescription(HINT_TE);

    fireEvent.click(box);
    await waitFor(() => expect(within(dialog).queryByText(HINT_TE)).toBeNull());
    expect(record).toBeEnabled();
    expect(recordBodies).toEqual([]);
  });
});
