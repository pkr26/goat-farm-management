/**
 * quarantine-v2 round B, repair 5: the batch's quarantine page.
 *
 * - A sample whose result is awaited has the way to enter it, on its duty's
 *   form or, with no duty, in "Waiting for the lab", for a dead goat's too (R1).
 * - A treatment step opens its record, and leaves goats out with one reason,
 *   for good or until a day; the owner alone for mange and tick fever (R10,
 *   T12, R58).
 * - The 'late in pregnancy' look: the vet clears it, says how far on she is,
 *   or that the estimate was wrong (EC10, VR9).
 * - "Johne's suspect", a goat that left, the visit's scores, and the goat the
 *   duty named (?goat=) are shown (RR8, S7, RC15, ECm8).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  LabSampleOut,
  QuarantineBatchOut,
  QuarantineGoatOut,
  QuarantineStepOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { capabilitiesHandler, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BatchPage from "./page";

const { nav } = vi.hoisted(() => ({ nav: { search: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7",
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ batchId: "7" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const HERE = "returnTo=%2Fhealth%2Fquarantine%2F7";

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

function sample(id: number, overrides: Partial<LabSampleOut> = {}): LabSampleOut {
  return {
    id,
    animal_id: 11,
    animal_tag: "B7-01",
    purchase_batch_id: 7,
    task_id: 33,
    kind: "SERUM",
    sampled_on: "2027-03-31",
    tests_requested: ["RBPT"],
    recorded_at: "2027-03-31T05:00:00",
    results: [],
    ...overrides,
  };
}

function goat(id: number, overrides: Partial<QuarantineGoatOut> = {}): QuarantineGoatOut {
  return {
    animal_id: id,
    tag: `B7-${String(id - 10).padStart(2, "0")}`,
    sex: "F",
    status: "ACTIVE",
    current_bucket: "QUARANTINE",
    age_known: true,
    findings: [],
    samples: [],
    bars: [],
    ...overrides,
  };
}

function step(overrides: Partial<QuarantineStepOut> = {}): QuarantineStepOut {
  return {
    id: 91,
    title_key: "quarantine_skin_treatment",
    title: "[Batch #7] skin",
    category: "QUARANTINE",
    status: "PENDING",
    due_date: farmToday(),
    title_args: {
      batch_id: 7,
      animal_ids: [11, 12, 13],
      tags: ["B7-01", "B7-02", "B7-03"],
      sources: ["inspection:5"],
    },
    animal_ids: [11, 12, 13],
    treatment_record_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE&duty=91",
    ...overrides,
  };
}

let current: QuarantineBatchOut;
let left: { step: string; body: Record<string, unknown> }[];

beforeEach(() => {
  nav.search = "";
  left = [];
  current = {
    batch_id: 7,
    purchase_date: "2027-03-01",
    sex: "F",
    purpose: "FATTENING",
    goats: [goat(11), goat(12), goat(13)],
    inspections: [],
    pooled_samples: [],
    steps: [],
  };
  server.use(
    permissionsHandler(["health.view", "health.manage", "breeding.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(current)),
    http.post("/api/quarantine/steps/:taskId/leave-out", async ({ request, params }) => {
      const body = (await request.json()) as Record<string, unknown>;
      left.push({ step: String(params.taskId), body });
      const ids = body.animal_ids as number[];
      current = {
        ...current,
        steps: [
          step({
            title_args: {
              batch_id: 7,
              animal_ids: [11, 12, 13],
              tags: ["B7-01", "B7-02", "B7-03"],
              left_out: ids.map((id) => ({
                animal_id: id,
                tag: `B7-${String(id - 10).padStart(2, "0")}`,
                reason: body.reason,
                ...(body.again_on ? { again_on: body.again_on } : {}),
              })),
            },
          }),
        ],
      };
      return HttpResponse.json({ task_id: 91, left_out: [], left_out_goats: [] });
    }),
  );
});

describe("repair 5: a result can always be entered", () => {
  it("leads from every awaited sample to its form, and from none that is read", async () => {
    current.goats = [
      goat(11, {
        samples: [
          sample(601),
          sample(602, {
            results: [
              { id: 1, sample_id: 602, test: "RBPT", result: "NEGATIVE", recorded_at: "2027-04-01T05:00:00" } as never,
            ],
          }),
          sample(603, { no_sample_reason: "she kicked" }),
        ],
      }),
      goat(12, {
        status: "DEAD",
        left_on: "2027-03-31",
        samples: [sample(604, { animal_id: 12, animal_tag: "B7-02", task_id: null })],
      }),
    ];
    current.pooled_samples = [
      sample(605, { animal_id: null, animal_tag: null, kind: "FEC_POOLED", tests_requested: ["FEC"], task_id: 30 }),
    ];
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("sample-enter-601")).toHaveAttribute(
      "href",
      `/health/samples?task_id=33&${HERE}`,
    );
    expect(screen.queryByTestId("sample-enter-602")).not.toBeInTheDocument();
    expect(screen.getByTestId("goat-sample-602")).toHaveTextContent(EN("labTest.result.NEGATIVE"));
    expect(screen.queryByTestId("sample-enter-603")).not.toBeInTheDocument();
    // The goat died; her blood is still at the laboratory.
    expect(screen.getByTestId("goat-left-12")).toHaveTextContent(formatDate("2027-03-31"));
    expect(screen.getByTestId("sample-enter-604")).toHaveAttribute("href", `/health/samples?${HERE}`);
    expect(screen.getByTestId("sample-enter-605")).toHaveAttribute(
      "href",
      `/health/samples?task_id=30&${HERE}`,
    );
  });

  it("only shows a reader that it is at the laboratory", async () => {
    server.use(permissionsHandler(["health.view"]));
    current.goats = [goat(11, { samples: [sample(601)] })];
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("goat-sample-601")).toHaveTextContent(EN("labTest.page.waiting"));
    expect(screen.queryByTestId("sample-enter-601")).not.toBeInTheDocument();
  });
});

describe("repair 5: a treatment step", () => {
  it("opens its record and leaves two goats out with one reason", async () => {
    current.steps = [step()];
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("step-open-91")).toHaveAttribute(
      "href",
      expect.stringContaining("duty=91"),
    );
    await user.click(screen.getByTestId("step-leave-out-91"));
    const dialog = await screen.findByTestId("leave-out-dialog");
    const confirm = within(dialog).getByTestId("leave-out-confirm");
    await user.click(within(dialog).getByTestId("leave-out-goat-11"));
    await user.click(within(dialog).getByTestId("leave-out-goat-13"));
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByTestId("leave-out-reason"), "under the label's age");
    await user.click(confirm);
    await waitFor(() => expect(left).toHaveLength(1));
    expect(left[0]).toEqual({
      step: "91",
      body: { animal_ids: [11, 13], reason: "under the label's age" },
    });
    // Both are shown as left out, and the form then lists only the third.
    expect(await screen.findByTestId("step-left-out-91-11")).toHaveTextContent("B7-01");
    expect(screen.getByTestId("step-left-out-91-13")).toHaveTextContent("under the label's age");
    await user.click(screen.getByTestId("step-leave-out-91"));
    const again = await screen.findByTestId("leave-out-dialog");
    expect(within(again).getByTestId("leave-out-goat-12")).toBeInTheDocument();
    expect(within(again).queryByTestId("leave-out-goat-11")).not.toBeInTheDocument();
  });

  it("puts a goat off to a day, and shows it", async () => {
    current.steps = [step()];
    const day = addDays(farmToday(), 3);
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    await user.click(await screen.findByTestId("step-leave-out-91"));
    await user.click(await screen.findByTestId("leave-out-goat-12"));
    await user.type(screen.getByTestId("leave-out-reason"), "weak today");
    await user.type(screen.getByTestId("leave-out-again"), day);
    await user.click(screen.getByTestId("leave-out-confirm"));
    await waitFor(() => expect(left).toHaveLength(1));
    expect(left[0]!.body).toEqual({ animal_ids: [12], reason: "weak today", again_on: day });
    expect(await screen.findByTestId("step-left-out-91-12")).toHaveTextContent(formatDate(day));
  });

  it("offers a goat whose day has come again: put off once more, or left out", async () => {
    const entry = { animal_id: 11, tag: "B7-01", reason: "too weak", again_on: farmToday() };
    const later = { animal_id: 12, tag: "B7-02", reason: "in late pregnancy", again_on: addDays(farmToday(), 5) };
    current.steps = [
      step({
        title_key: "quarantine_skin_repeat",
        title_args: { batch_id: 7, animal_ids: [11], tags: ["B7-01"], left_out: [entry, later] },
      }),
    ];
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    // Hers is asked today; the other's day is still ahead.
    expect(await screen.findByTestId("step-left-out-91-12")).toHaveTextContent("in late pregnancy");
    expect(screen.queryByTestId("step-left-out-91-11")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("step-leave-out-91"));
    expect(await screen.findByTestId("leave-out-goat-11")).toBeInTheDocument();
  });

  it("keeps the dialog and its answers when the server refuses", async () => {
    current.steps = [step()];
    server.use(
      http.post("/api/quarantine/steps/:taskId/leave-out", () =>
        HttpResponse.json({ detail: "Not allowed", code: "FORBIDDEN" }, { status: 403 }),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    await user.click(await screen.findByTestId("step-leave-out-91"));
    await user.click(await screen.findByTestId("leave-out-goat-12"));
    await user.type(screen.getByTestId("leave-out-reason"), "weak today");
    await user.click(screen.getByTestId("leave-out-confirm"));
    expect(await screen.findByTestId("leave-out-error")).not.toBeEmptyDOMElement();
    expect(screen.getByTestId("leave-out-reason")).toHaveValue("weak today");
  });

  it.each([
    ["the owner", true, true],
    ["a manager", false, false],
  ])("offers it for mange only to the owner: %s", async (_who, owner, offered) => {
    if (owner) server.use(capabilitiesHandler({}));
    current.steps = [
      step({ title_key: "quarantine_mange_treatment" }),
      step({ id: 92, title_key: "quarantine_skin_scraping", treatment_record_url: null }),
    ];
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("quarantine-step-91")).toBeInTheDocument();
    expect(screen.queryAllByTestId("step-leave-out-91")).toHaveLength(offered ? 1 : 0);
    // A sample step takes 'no sample today' on its form instead.
    expect(screen.queryByTestId("step-leave-out-92")).not.toBeInTheDocument();
  });
});

describe("repair 5: a doe seen late in pregnancy", () => {
  const look = { id: 71, animal_id: 12, animal_tag: "B7-02", kind: "LATE_PREGNANT", found_on: "2027-03-01" };

  it("holds until the vet clears it with a reference, or records how far on she is", async () => {
    current.goats = [goat(12, { findings: [look] })];
    const cleared: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/quarantine/findings/:findingId/clear", async ({ request, params }) => {
        cleared.push({ id: params.findingId, ...((await request.json()) as object) });
        return HttpResponse.json({ finding: { ...look, cleared_on: "2027-03-08" }, skipped_task_ids: [] });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("finding-71")).toHaveAttribute("data-awaiting-clearance", "true");
    expect(screen.getByTestId("goat-record-pregnancy-12")).toHaveAttribute(
      "href",
      `/breeding?record_pregnancy=12&${HERE}`,
    );
    await user.click(screen.getByTestId("finding-clear-71"));
    const dialog = await screen.findByTestId("finding-clear-dialog");
    expect(dialog).toHaveTextContent(EN("quarantine.batch.clearLookHint"));
    await user.type(within(dialog).getByTestId("finding-clear-reference"), "VN-9");
    await user.type(within(dialog).getByTestId("finding-clear-vet"), "Dr Rao");
    // Her visit was some days ago; the note is typed today.
    await user.type(within(dialog).getByTestId("finding-clear-on"), "2027-03-08");
    await user.click(within(dialog).getByTestId("finding-clear-confirm"));
    await waitFor(() => expect(cleared).toHaveLength(1));
    expect(cleared[0]).toEqual({
      id: "71", clearance_kind: "VET_NOTE", reference: "VN-9", vet_name: "Dr Rao", cleared_on: "2027-03-08",
    });
  });

  it.each([
    ["stage", { gestation_day: 118 }],
    ["not-pregnant", { not_pregnant: true }],
  ])("corrects the estimate on record: %s", async (answer, sent) => {
    current.goats = [goat(12, { estimated_pregnancy_id: 55, gestation_day: 62 })];
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/breeding/:recordId/correct-estimate", async ({ request, params }) => {
        bodies.push({ record: params.recordId, ...((await request.json()) as object) });
        return HttpResponse.json({ id: 55 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("goat-pregnant-12")).toHaveTextContent("62");
    await user.click(screen.getByTestId(`goat-${answer}-12`));
    const dialog = await screen.findByTestId("estimate-dialog");
    if (answer === "stage") await user.type(within(dialog).getByTestId("estimate-days"), "118");
    else expect(within(dialog).queryByTestId("estimate-days")).not.toBeInTheDocument();
    await user.type(within(dialog).getByTestId("estimate-vet"), "Dr Rao");
    expect(within(dialog).getByTestId("estimate-confirm")).toBeDisabled();
    await user.type(within(dialog).getByTestId("estimate-reason"), "Scanned again");
    await user.click(within(dialog).getByTestId("estimate-confirm"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      record: "55",
      seen_on: farmToday(),
      vet_name: "Dr Rao",
      reason: "Scanned again",
      ...sent,
    });
  });
});

describe("repair 5: what the page says of a goat", () => {
  it("shows a Johne's suspect, the notes, the visit's scores and the goat the duty named", async () => {
    nav.search = "goat=12";
    current.goats = [goat(11, { johnes_suspect: true }), goat(12)];
    current.inspections = [
      {
        id: 5,
        purchase_batch_id: 7,
        kind: "ARRIVAL",
        inspected_on: "2027-03-01",
        sexes_apart: true,
        note: "long road, two stops",
        recorded_at: "2027-03-01T05:00:00",
        checks: [{ animal_id: 11, note: "old ear cut" }, { animal_id: 12 }],
      },
      {
        id: 9,
        purchase_batch_id: 7,
        kind: "VET_VISIT",
        inspected_on: "2027-03-31",
        sexes_apart: true,
        recorded_at: "2027-03-31T05:00:00",
        checks: [{ animal_id: 11, famacha: 4, bcs: "2.0" }],
      },
    ];
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("goat-johnes-suspect-11")).toHaveTextContent(
      EN("quarantine.batch.johnesSuspect"),
    );
    expect(screen.queryByTestId("goat-johnes-suspect-12")).not.toBeInTheDocument();
    expect(screen.getByTestId("goat-scores-11")).toHaveTextContent(
      EN("quarantine.batch.visitScores", { famacha: 4, bcs: "2.0" }),
    );
    expect(screen.getByTestId("quarantine-arrival-note")).toHaveTextContent("long road, two stops");
    expect(screen.getByTestId("goat-arrival-note-11")).toHaveTextContent("old ear cut");
    expect(screen.queryByTestId("goat-arrival-note-12")).not.toBeInTheDocument();
    expect(screen.getByTestId("quarantine-goat-12")).toHaveAttribute("data-named", "true");
    expect(screen.getByTestId("quarantine-goat-11")).toHaveAttribute("data-named", "false");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });
});
