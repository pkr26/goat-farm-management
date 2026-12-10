/**
 * hfu-09 (F04, F05): the void dialog says what the void will do before
 * anyone confirms, because it asks the server's own preview (POST
 * /void-preview runs the void and rolls it back), and says what it did after.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthEventOut,
  HealthEventVoidOut,
  HealthEventVoidPreviewOut,
} from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthEventVoidDialog } from "./health-event-void-dialog";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

const today = farmToday();
const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";

function record(overrides: Partial<HealthEventOut> = {}): HealthEventOut {
  return {
    id: 11, animal_id: 3, purchase_batch_id: null, date: today, type: "VACCINE",
    product_name: "Combined vial", disease_target: "ET + TT", dose: null, route: null,
    vet_name: null, cost: null, next_due_date: null, schedule_template_name: null,
    next_due_authority: null, product_lot: null, product_manufactured_on: null,
    product_expires_on: null, vaccine_valid_until: null, certificate_number: null,
    official_tag_number: null, administered_by: null, withdrawal_until: null,
    suspected_scheduled_disease: false, authority_notified_at: null, isolation_started_at: null,
    notes: null, created_at: new Date().toISOString().replace("Z", ""), animal_tag: "G-3",
    created_by_id: 1, voided_at: null, void_reason: null, voided_by_id: null, entry_id: 11,
    ...overrides,
  };
}

function previewOf(overrides: Partial<HealthEventVoidPreviewOut> = {}): HealthEventVoidPreviewOut {
  return {
    scope: "event", target_count: 1, entry_live_count: 1, withdrawal_until: null,
    catch_ups: [], unasked: [], unasked_without_ask_again: [], vet_checks_closed: [],
    restriction_kept_animal_ids: [], ledger_adjusted: false,
    ...overrides,
  };
}

let previews: Record<string, HealthEventVoidPreviewOut | "fail">;
let previewCalls: string[];
let voidBodies: Record<string, unknown>[];
let voidResult: HealthEventVoidOut;

beforeEach(() => {
  previews = { event: previewOf() };
  previewCalls = [];
  voidBodies = [];
  voidResult = {
    voided: [record({ voided_at: "2026-12-10T05:00:00", void_reason: "Wrong date" })],
    catch_up_task_id: null, catch_ups: [], unasked: [], vet_checks_closed: [],
    restriction_kept_animal_ids: [], ledger_adjusted: false,
  };
  server.use(
    http.post("/api/health/events/:eventId/void-preview", async ({ request }) => {
      const { scope } = (await request.json()) as { scope: string };
      previewCalls.push(scope);
      const answer = previews[scope];
      if (answer === "fail" || answer === undefined) {
        return HttpResponse.json({ detail: "boom", code: "INTERNAL" }, { status: 500 });
      }
      return HttpResponse.json(answer);
    }),
    http.post("/api/health/events/:eventId/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(voidResult);
    }),
  );
});

afterEach(() => {
  vi.mocked(toast.success).mockClear();
});

function open(event: HealthEventOut = record()) {
  const onClose = vi.fn();
  renderWithProviders(<HealthEventVoidDialog event={event} tag={event.animal_tag ?? ""} onClose={onClose} />);
  return onClose;
}

describe("before confirming (F04)", () => {
  it("waits for the preview, needs a reason, and sends exactly the four fields", async () => {
    previews.event = previewOf({
      catch_ups: [{ task_id: null, components: [ET, TT], herd_components: [], animal_ids: [3], animal_tags: ["G-3"] }],
      unasked_without_ask_again: [
        { animal_id: 3, animal_tag: "G-3", component: ET, reason: "ASK_AGAIN_OFF" },
        { animal_id: 3, animal_tag: "G-3", component: TT, reason: "ASK_AGAIN_OFF" },
      ],
    });
    const user = userEvent.setup();
    open();
    const dialog = await screen.findByTestId("health-void-dialog");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    expect(await within(dialog).findByTestId("health-void-preview")).toBeInTheDocument();
    // The ask-again box names the union of the catch-up's components and is ticked.
    expect(
      within(dialog).getByText(
        "Ask for Enterotoxaemia (ET), Tetanus (TT) again on the duty board",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-void-ask-again")).toHaveAttribute("data-checked");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    // Enter in the reason adds a line; it never submits.
    const reason = within(dialog).getByTestId("health-void-reason");
    await user.type(reason, "Wrong date{Enter}typed");
    expect(reason).toHaveValue("Wrong date\ntyped");
    expect(voidBodies).toEqual([]);
    // Unticking shows the lines the void would then report.
    await user.click(within(dialog).getByTestId("health-void-ask-again"));
    expect(within(dialog).getAllByTestId("health-void-unasked-3")).toHaveLength(2);
    await user.click(within(dialog).getByTestId("health-void-ask-again"));
    expect(within(dialog).queryByTestId("health-void-unasked-3")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Wrong date\ntyped",
      scope: "event",
      ask_again: true,
      lift_withdrawal_acknowledged: false,
    });
  });

  it("shows a blank reason's alert and a failed preview's retry", async () => {
    previews.event = "fail";
    const user = userEvent.setup();
    open();
    const dialog = await screen.findByTestId("health-void-dialog");
    expect(await within(dialog).findByTestId("health-void-preview-failed")).toBeInTheDocument();
    expect(within(dialog).getByText("Could not check what this void changes. Try again.")).toBeInTheDocument();
    previews.event = previewOf();
    await user.click(within(dialog).getByRole("button", { name: "Retry" }));
    expect(await within(dialog).findByTestId("health-void-preview")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("health-void-reason"));
    await user.tab();
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Write why this record is wrong.");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
  });

  it("offers the whole entry only for an entry with other live records, and previews each scope", async () => {
    previews.event = previewOf({ entry_live_count: 4 });
    previews.entry = previewOf({ scope: "entry", entry_live_count: 4, target_count: 4 });
    const user = userEvent.setup();
    open(record({ entry_id: 11 }));
    const dialog = await screen.findByTestId("health-void-dialog");
    expect(await within(dialog).findByText("The whole entry (4 animals)")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("health-void-scope-entry"));
    await waitFor(() => expect(previewCalls).toEqual(["event", "entry"]));
    await user.type(within(dialog).getByTestId("health-void-reason"), "Pen entered twice");
    await within(dialog).findByTestId("health-void-preview");
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toMatchObject({ scope: "entry" });
  });

  it("offers no scope choice for a record without an entry or alone in it", async () => {
    previews.event = previewOf({ entry_live_count: 1 });
    open(record({ entry_id: null }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    expect(within(dialog).queryByTestId("health-void-scope-entry")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-void-ask-again")).not.toBeInTheDocument();
  });

  it("words quarantine and age lines without telling the crew to dose now", async () => {
    previews.event = previewOf({
      unasked: [
        { animal_id: 3, animal_tag: "G-3", component: "Haemorrhagic Septicaemia (HS)", reason: "QUARANTINE" },
        { animal_id: 4, animal_tag: "K-4", component: "Goat Pox", reason: "AGE" },
        { animal_id: 5, animal_tag: "R-5", component: "Rabies", reason: "NOT_ASKED_AGAIN" },
      ],
      vet_checks_closed: [{ task_id: 77, animal_id: 3, animal_tag: "G-3" }],
      restriction_kept_animal_ids: [3],
    });
    open(record({ cost: 40 }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    const quarantine = within(dialog).getByTestId("health-void-unasked-3");
    expect(quarantine).toHaveAttribute("data-reason", "QUARANTINE");
    expect(quarantine).toHaveTextContent("Do not give it before the release unless the vet says so.");
    expect(quarantine).not.toHaveTextContent("Record the dose when it is given");
    const age = within(dialog).getByTestId("health-void-unasked-4");
    expect(age).toHaveTextContent("K-4 is too young for it");
    expect(age).not.toHaveTextContent("Record the dose when it is given");
    expect(within(dialog).getByTestId("health-void-unasked-5")).toHaveTextContent(
      "No duty now asks for Rabies for R-5. Record the dose when it is given, or ask the vet.",
    );
    expect(within(dialog).getByTestId("health-void-vet-check-77")).toHaveTextContent(
      "The vet check about two close ET doses for G-3 is closed",
    );
    expect(within(dialog).getByTestId("health-void-restriction-kept")).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-void-ledger-unchanged")).toBeInTheDocument();
  });

  it("requires the withdrawal confirmation, for one animal or the entry", async () => {
    const until = addDays(today, 10);
    previews.event = previewOf({ withdrawal_until: until, entry_live_count: 3 });
    previews.entry = previewOf({ scope: "entry", withdrawal_until: until, target_count: 3 });
    const user = userEvent.setup();
    open(record({ type: "TREATMENT", withdrawal_until: until }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-withdrawal-confirm");
    expect(within(dialog).getByText(/I confirm this medicine was not given to G-3\./)).toBeInTheDocument();
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong goat");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    await user.click(within(dialog).getByTestId("health-void-scope-entry"));
    expect(
      await within(dialog).findByText(/Voiding it lets its 3 animals be sold before then\./),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("health-void-withdrawal-confirm"));
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Wrong goat",
      scope: "entry",
      ask_again: true,
      lift_withdrawal_acknowledged: true,
    });
  });

  it("starts the confirmation and the ask-again choice afresh on each scope's preview", async () => {
    // Round-1 review: a tick for "not given to G-3" must never stand for the
    // whole entry, nor the entry's tick for G-3 alone; the ask-again choice
    // is made again for the catch-up the new scope issues.
    const until = addDays(today, 10);
    const catchUp = {
      task_id: null,
      components: [ET],
      herd_components: [],
      animal_ids: [3],
      animal_tags: ["G-3"],
    };
    previews.event = previewOf({ withdrawal_until: until, entry_live_count: 3, catch_ups: [catchUp] });
    previews.entry = previewOf({
      scope: "entry",
      withdrawal_until: until,
      target_count: 3,
      catch_ups: [{ ...catchUp, animal_ids: [3, 4, 5], animal_tags: ["G-3", "G-4", "G-5"] }],
    });
    const user = userEvent.setup();
    open(record({ withdrawal_until: until }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong pen");
    await user.click(await within(dialog).findByTestId("health-void-withdrawal-confirm"));
    await user.click(within(dialog).getByTestId("health-void-ask-again"));
    expect(within(dialog).getByTestId("health-void-ask-again")).not.toHaveAttribute("data-checked");
    expect(within(dialog).getByTestId("health-void-submit")).toBeEnabled();

    await user.click(within(dialog).getByTestId("health-void-scope-entry"));
    await within(dialog).findByText(/Voiding it lets its 3 animals be sold before then\./);
    expect(within(dialog).getByTestId("health-void-withdrawal-confirm")).not.toHaveAttribute(
      "data-checked",
    );
    expect(within(dialog).getByTestId("health-void-ask-again")).toHaveAttribute("data-checked");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();

    await user.click(within(dialog).getByTestId("health-void-withdrawal-confirm"));
    await user.click(within(dialog).getByTestId("health-void-scope-event"));
    await within(dialog).findByText(/I confirm this medicine was not given to G-3\./);
    expect(within(dialog).getByTestId("health-void-withdrawal-confirm")).not.toHaveAttribute(
      "data-checked",
    );
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    expect(voidBodies).toEqual([]);
  });
});

describe("after the void (F05)", () => {
  it("toasts, links each catch-up and lists what no duty asks", async () => {
    voidResult = {
      ...voidResult,
      voided: [record(), record({ id: 12 })],
      catch_up_task_id: 90,
      catch_ups: [{ task_id: 90, components: [ET, TT], herd_components: [], animal_ids: [3], animal_tags: ["G-3"] }],
      unasked: [{ animal_id: 4, animal_tag: "K-4", component: "Anthrax", reason: "ASK_AGAIN_OFF" }],
      vet_checks_closed: [{ task_id: 77, animal_id: 3, animal_tag: "G-3" }],
      restriction_kept_animal_ids: [3],
      ledger_adjusted: false,
    };
    const user = userEvent.setup();
    open(record({ cost: 40 }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong date");
    await user.click(within(dialog).getByTestId("health-void-submit"));
    const result = await within(dialog).findByTestId("health-void-result");
    expect(toast.success).toHaveBeenCalledWith("Record voided for 2 animals.");
    expect(within(result).getByTestId("health-void-catch-up")).toHaveTextContent(
      "A catch-up round for Enterotoxaemia (ET), Tetanus (TT) is on the duty board.",
    );
    expect(within(result).getByRole("link", { name: "Open the catch-up duty" })).toHaveAttribute(
      "href",
      "/health/new?task_id=90",
    );
    expect(within(result).getByTestId("health-void-unasked-4")).toHaveTextContent(
      "No duty now asks for Anthrax for K-4.",
    );
    expect(within(result).getByTestId("health-void-vet-check-77")).toBeInTheDocument();
    expect(within(result).getByTestId("health-void-restriction-kept")).toBeInTheDocument();
    expect(within(result).getByTestId("health-void-ledger-unchanged")).toBeInTheDocument();
  });

  it("says one animal, and leaves out the expense line when the ledger was adjusted", async () => {
    voidResult = { ...voidResult, ledger_adjusted: true };
    const user = userEvent.setup();
    open(record({ cost: 40 }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong date");
    await user.click(within(dialog).getByTestId("health-void-submit"));
    const result = await within(dialog).findByTestId("health-void-result");
    expect(toast.success).toHaveBeenCalledWith("Record voided for 1 animal.");
    expect(within(result).queryByTestId("health-void-ledger-unchanged")).not.toBeInTheDocument();
  });
});
