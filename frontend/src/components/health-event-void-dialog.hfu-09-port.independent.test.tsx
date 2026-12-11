/**
 * hfu-09-port, independent verification (round 1): the void dialog.
 *
 * Written by an independent tester. It aims at what the implementer's own
 * dialog tests leave out:
 *
 * - the medicine-withdrawal confirmation is a statement about specific goats
 *   ("this medicine was not given to {tag}" versus "... to them", the whole
 *   entry). A tick given for one goat must not stand as the confirmation for
 *   the whole entry after the scope changes;
 * - the dialog in Telugu: title, scope choice, ask-again with programme
 *   labels in Telugu, the quarantine line and the withdrawal confirmation;
 * - the result panel's catch-up link and the expense line for a record
 *   without a cost.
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
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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
const HS = "Haemorrhagic Septicaemia (HS)";

function record(overrides: Partial<HealthEventOut> = {}): HealthEventOut {
  return {
    id: 21,
    animal_id: 7,
    purchase_batch_id: null,
    date: today,
    type: "TREATMENT",
    product_name: "Oxytetracycline LA",
    disease_target: null,
    dose: null,
    route: null,
    vet_name: null,
    cost: null,
    next_due_date: null,
    schedule_template_name: null,
    next_due_authority: null,
    product_lot: null,
    product_manufactured_on: null,
    product_expires_on: null,
    vaccine_valid_until: null,
    certificate_number: null,
    official_tag_number: null,
    administered_by: null,
    withdrawal_until: null,
    suspected_scheduled_disease: false,
    authority_notified_at: null,
    isolation_started_at: null,
    notes: null,
    created_at: new Date().toISOString().replace("Z", ""),
    animal_tag: "W-7",
    created_by_id: 1,
    voided_at: null,
    void_reason: null,
    voided_by_id: null,
    entry_id: 21,
    ...overrides,
  };
}

function previewOf(overrides: Partial<HealthEventVoidPreviewOut> = {}): HealthEventVoidPreviewOut {
  return {
    scope: "event",
    target_count: 1,
    entry_live_count: 1,
    withdrawal_until: null,
    catch_ups: [],
    unasked: [],
    unasked_without_ask_again: [],
    vet_checks_closed: [],
    restriction_kept_animal_ids: [],
    ledger_adjusted: false,
    ...overrides,
  };
}

let previews: Record<string, HealthEventVoidPreviewOut>;
let voidBodies: Record<string, unknown>[];
let voidResult: HealthEventVoidOut;

beforeEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  previews = { event: previewOf() };
  voidBodies = [];
  voidResult = {
    voided: [record({ voided_at: "2026-12-10T05:00:00", void_reason: "Wrong pen" })],
    catch_up_task_id: null,
    catch_ups: [],
    unasked: [],
    vet_checks_closed: [],
    restriction_kept_animal_ids: [],
    ledger_adjusted: false,
  };
  server.use(
    http.post("/api/health/events/:eventId/void-preview", async ({ request }) => {
      const { scope } = (await request.json()) as { scope: string };
      const answer = previews[scope];
      if (answer === undefined) {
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
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

function open(event: HealthEventOut, { telugu = false }: { telugu?: boolean } = {}) {
  const onClose = vi.fn();
  const dialog = (
    <HealthEventVoidDialog event={event} tag={event.animal_tag ?? ""} onClose={onClose} />
  );
  renderWithProviders(telugu ? <LanguageProvider>{dialog}</LanguageProvider> : dialog);
  return onClose;
}

describe("the withdrawal confirmation names the goats it lifts", () => {
  it("does not carry a one-goat confirmation over to the whole entry", async () => {
    const until = addDays(today, 9);
    previews.event = previewOf({ withdrawal_until: until, entry_live_count: 5 });
    previews.entry = previewOf({
      scope: "entry",
      withdrawal_until: until,
      entry_live_count: 5,
      target_count: 5,
    });
    const user = userEvent.setup();
    open(record({ withdrawal_until: until }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Recorded on the wrong pen");
    const oneGoat = await within(dialog).findByTestId("health-void-withdrawal-confirm");
    expect(within(dialog).getByText(/I confirm this medicine was not given to W-7\./)).toBeInTheDocument();
    await user.click(oneGoat);
    expect(within(dialog).getByTestId("health-void-submit")).toBeEnabled();

    // The worker now chooses the whole entry: five goats' withdrawals would
    // be lifted. The confirmation they gave was about W-7 alone.
    await user.click(within(dialog).getByTestId("health-void-scope-entry"));
    expect(
      await within(dialog).findByText(/Voiding it lets its 5 animals be sold before then\./),
    ).toBeInTheDocument();
    const wholeEntry = within(dialog).getByTestId("health-void-withdrawal-confirm");
    expect(wholeEntry).not.toHaveAttribute("data-checked");
    expect(within(dialog).getByTestId("health-void-submit")).toBeDisabled();
    expect(voidBodies).toEqual([]);

    await user.click(wholeEntry);
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toEqual({
      reason: "Recorded on the wrong pen",
      scope: "entry",
      ask_again: true,
      lift_withdrawal_acknowledged: true,
    });
  });

  it("sends no acknowledgement when the chosen scope lifts no withdrawal", async () => {
    // The clicked record has no hold; nothing to confirm, nothing claimed.
    previews.event = previewOf({ entry_live_count: 1 });
    const user = userEvent.setup();
    open(record({ type: "VITAMIN", product_name: "B-complex", entry_id: null }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    expect(within(dialog).queryByTestId("health-void-withdrawal-confirm")).not.toBeInTheDocument();
    await user.type(within(dialog).getByTestId("health-void-reason"), "Duplicate");
    await user.click(within(dialog).getByTestId("health-void-submit"));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toMatchObject({ lift_withdrawal_acknowledged: false, scope: "event" });
  });
});

describe("in Telugu", () => {
  it("words the title, scope, ask-again, quarantine line and confirmation in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const until = addDays(today, 4);
    previews.event = previewOf({
      withdrawal_until: until,
      entry_live_count: 3,
      catch_ups: [
        { task_id: null, components: [ET, TT], herd_components: [], animal_ids: [7], animal_tags: ["W-7"] },
      ],
      unasked: [{ animal_id: 8, animal_tag: "Q-8", component: HS, reason: "QUARANTINE" }],
    });
    open(record({ type: "VACCINE", product_name: "Combined vial", withdrawal_until: until }), {
      telugu: true,
    });
    const dialog = await screen.findByTestId("health-void-dialog");
    expect(within(dialog).getByText("ఈ ఆరోగ్య నమోదును రద్దు చేయండి")).toBeInTheDocument();
    await within(dialog).findByTestId("health-void-preview");
    expect(within(dialog).getByText("W-7 మాత్రమే")).toBeInTheDocument();
    expect(within(dialog).getByText("మొత్తం నమోదు (3 మేకలు)")).toBeInTheDocument();
    const askAgain = within(dialog).getByText(/మళ్లీ పనుల బోర్డులో అడగండి/);
    expect(askAgain).toHaveTextContent("చిటుకు రోగం (ET)");
    expect(askAgain).toHaveTextContent("ధనుర్వాతం (TT)");
    expect(askAgain).not.toHaveTextContent("Enterotoxaemia");
    expect(askAgain).not.toHaveTextContent("Tetanus");
    const quarantine = within(dialog).getByTestId("health-void-unasked-8");
    expect(quarantine).toHaveTextContent("Q-8");
    expect(quarantine).toHaveTextContent("గొంతువాపు (HS)");
    expect(quarantine).not.toHaveTextContent("Haemorrhagic");
    expect(quarantine).not.toHaveTextContent("Record the dose");
    const confirm = within(dialog).getByText(/ఈ మందు W-7 కు ఇవ్వలేదని నేను నిర్ధారిస్తున్నాను/);
    expect(confirm).toBeInTheDocument();
    expect(within(dialog).getByTestId("health-void-submit")).toHaveTextContent("నమోదు రద్దు చేయండి");
  });
});

describe("after the void", () => {
  it("links each catch-up duty and says nothing about an expense the record never had", async () => {
    previews.event = previewOf({
      catch_ups: [
        { task_id: null, components: ["PPR"], herd_components: [], animal_ids: [7], animal_tags: ["W-7"] },
      ],
    });
    voidResult = {
      voided: [record({ type: "VACCINE", voided_at: "2026-12-10T05:00:00", void_reason: "Wrong goat" })],
      catch_up_task_id: 501,
      catch_ups: [
        { task_id: 501, components: ["PPR"], herd_components: [], animal_ids: [7], animal_tags: ["W-7"] },
      ],
      unasked: [],
      vet_checks_closed: [],
      restriction_kept_animal_ids: [],
      ledger_adjusted: false,
    };
    const user = userEvent.setup();
    open(record({ type: "VACCINE", product_name: "Raksha PPR", disease_target: "PPR" }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await within(dialog).findByTestId("health-void-preview");
    expect(within(dialog).queryByTestId("health-void-ledger-unchanged")).not.toBeInTheDocument();
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong goat");
    await user.click(within(dialog).getByTestId("health-void-submit"));
    const result = await within(dialog).findByTestId("health-void-result");
    expect(within(result).getByTestId("health-void-catch-up")).toHaveTextContent(
      "A catch-up round for PPR is on the duty board.",
    );
    expect(within(result).getByRole("link", { name: "Open the catch-up duty" })).toHaveAttribute(
      "href",
      "/health/new?task_id=501",
    );
    expect(within(result).queryByTestId("health-void-ledger-unchanged")).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// Verification round 2: the round-1 fix under out-of-order previews
// ---------------------------------------------------------------------------
describe("previews answering out of order (round 2)", () => {
  it("never sends a whole-entry void on a confirmation given for one goat", async () => {
    // The worker taps "The whole entry", changes their mind and taps "Only
    // W-7" before the slow entry preview answers, ticks the confirmation for
    // W-7, and only then does the entry preview arrive. Whatever the dialog
    // shows, the only void it may send is W-7's own, with W-7's confirmation.
    const until = addDays(today, 9);
    previews.event = previewOf({ withdrawal_until: until, entry_live_count: 5 });
    previews.entry = previewOf({
      scope: "entry",
      withdrawal_until: until,
      entry_live_count: 5,
      target_count: 5,
    });
    let releaseEntry: () => void = () => undefined;
    const entryHeld = new Promise<void>((resolve) => {
      releaseEntry = resolve;
    });
    server.use(
      http.post("/api/health/events/:eventId/void-preview", async ({ request }) => {
        const { scope } = (await request.json()) as { scope: string };
        if (scope === "entry") await entryHeld;
        return HttpResponse.json(previews[scope]);
      }),
    );
    const user = userEvent.setup();
    open(record({ withdrawal_until: until }));
    const dialog = await screen.findByTestId("health-void-dialog");
    await user.type(within(dialog).getByTestId("health-void-reason"), "Wrong goat");
    await within(dialog).findByTestId("health-void-withdrawal-confirm");

    await user.click(within(dialog).getByTestId("health-void-scope-entry"));
    await user.click(within(dialog).getByTestId("health-void-scope-event"));
    const oneGoat = await within(dialog).findByTestId("health-void-withdrawal-confirm");
    expect(within(dialog).getByText(/I confirm this medicine was not given to W-7\./)).toBeInTheDocument();
    await user.click(oneGoat);

    releaseEntry();
    // Let the held entry preview land.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(
      within(dialog).queryByText(/Voiding it lets its 5 animals be sold before then\./),
    ).not.toBeInTheDocument();
    const submit = within(dialog).getByTestId("health-void-submit");
    if (!submit.hasAttribute("disabled")) {
      await user.click(submit);
      await waitFor(() => expect(voidBodies).toHaveLength(1));
    }
    for (const body of voidBodies) {
      expect(body).toEqual({
        reason: "Wrong goat",
        scope: "event",
        ask_again: true,
        lift_withdrawal_acknowledged: true,
      });
    }
  });
});
