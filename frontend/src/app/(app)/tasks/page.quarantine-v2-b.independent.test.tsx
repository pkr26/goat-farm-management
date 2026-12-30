/**
 * quarantine-v2 round B: an independent tester's cases for the Duties page
 * (verification round 5).
 *
 * The batch's release waits for every result at the lab and for every step a
 * finding or result asked for. These tests hold the screens to that: once the
 * samples of a duty are saved the duty is done, and the lab answers days
 * later, so something the crew can see must still open that duty's results
 * form; and the owner's skip of a conditional or goat-list step (R38 (2): a
 * smear ordered for the wrong goat, the presumptive fluke drench) must be
 * offered where the server takes it.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { capabilitiesHandler, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BatchPage from "../health/quarantine/[batchId]/page";
import TasksPage from "./page";

const { search } = vi.hoisted(() => ({ search: { value: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({ batchId: "7" }),
}));

const TODAY = farmToday();
const RESULTS_FORM = "/health/samples?task_id=33";

/** A batch step as the server sends it (api/_shared.task_out). */
function batchStep(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 33,
    title: "[Batch #7] Vet: blood smear for tick fever: B7-01",
    title_key: "quarantine_blood_smear",
    title_args: { batch_id: 7, day: 1, due_date: TODAY, animal_ids: [11], tags: ["B7-01"], sources: ["inspection:5"] },
    due_date: TODAY,
    status: "PENDING",
    category: "QUARANTINE",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: 7,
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
    created_at: "2027-03-01T00:00:00Z",
    created_by_id: null,
    action_url: RESULTS_FORM,
    requires_form: true,
    treatment_record_url: null,
    ...overrides,
  } as TaskOut;
}

function board(lists: { today?: TaskOut[]; awaiting?: TaskOut[]; completed?: TaskOut[] }) {
  return {
    today: lists.today ?? [],
    overdue: [],
    upcoming: [],
    awaiting: lists.awaiting ?? [],
    completed: lists.completed ?? [],
    today_total: lists.today?.length ?? 0,
    today_offset: 0,
    overdue_total: 0,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: lists.awaiting?.length ?? 0,
    awaiting_offset: 0,
    active_limit: 50,
    completed_total: lists.completed?.length ?? 0,
    completed_limit: 50,
    completed_offset: 0,
  };
}

/** The batch: her smear was taken through duty 33, and the lab has it. */
const BATCH: QuarantineBatchOut = {
  batch_id: 7,
  purchase_date: "2027-03-01",
  sex: "F",
  purpose: "FATTENING",
  goats: [
    {
      animal_id: 11,
      tag: "B7-01",
      sex: "F",
      status: "ACTIVE",
      current_bucket: "QUARANTINE",
      age_known: true,
      estimated_dob: "2025-05-01",
      in_brucellosis_cohort: true,
      findings: [],
      samples: [
        {
          id: 501,
          animal_id: 11,
          animal_tag: "B7-01",
          purchase_batch_id: 7,
          task_id: 33,
          kind: "BLOOD_SMEAR",
          sampled_on: "2027-03-01",
          tests_requested: ["BLOOD_SMEAR"],
          recorded_at: "2027-03-01T05:00:00",
          results: [],
        },
      ],
      bars: [],
      investigation: null,
    },
  ],
  inspections: [],
  pooled_samples: [],
  steps: [],
};

let current: ReturnType<typeof board>;

beforeEach(() => {
  search.value = "";
  current = board({});
  server.use(
    permissionsHandler([
      "health.view", "health.manage", "tasks.view", "tasks.view_all", "tasks.complete", "tasks.verify",
    ]),
    http.get("/api/tasks", () => HttpResponse.json(current)),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(BATCH)),
  );
});

function hrefs(): string[] {
  return screen.queryAllByRole("link").map((link) => link.getAttribute("href") ?? "");
}

/** The two kinds of sample duty: a goat-list step, whose form link is its
 * action_url, and the scheduled day-30 visit, whose link is its
 * treatment_record_url (api/_shared, while the visit is pending). */
const FINISHED: Readonly<Record<string, Partial<TaskOut>>> = {
  "a smear": {},
  "the day-30 visit": {
    title: "[Batch #7] Day 30",
    title_key: "quarantine_vet_visit",
    title_args: { batch_id: 7, day: 30, due_date: TODAY },
    action_url: null,
    requires_form: false,
    treatment_record_url: RESULTS_FORM,
  },
};

describe("quarantine-v2 round B: results that come days after the samples", () => {
  it.each(Object.keys(FINISHED))(
    "still opens a finished duty's results form from a screen the vet has: %s",
    async (duty) => {
      // The samples form closed the duty (POST /samples answers DONE); the
      // lab's answer comes days later and is entered on the same sample.
      // Either the Duties page's finished row or the batch's page has to lead
      // back to the form: until the result is in, the release is refused.
      const done = batchStep({
        ...FINISHED[duty],
        status: "DONE",
        completed_by_id: 1,
        completed_at: "2027-03-01T05:00:00Z",
      });
      current = board({ awaiting: [done], completed: [done] });
      const found: string[] = [];
      for (const tab of ["awaiting", "completed"]) {
        search.value = `tab=${tab}`;
        const page = renderWithProviders(<TasksPage />);
        expect((await screen.findAllByText(/#7/)).length).toBeGreaterThan(0);
        found.push(...hrefs());
        page.unmount();
      }
      search.value = "";
      const batchPage = renderWithProviders(<BatchPage />);
      expect(await screen.findByTestId("quarantine-goat-11")).toBeInTheDocument();
      found.push(...hrefs());
      batchPage.unmount();
      expect(
        found.filter((href) => href.includes(RESULTS_FORM)),
        "no screen leads back to a finished sample duty's results form",
      ).not.toEqual([]);
    },
  );
});

describe("quarantine-v2 round B: the owner's skip (R38 (2))", () => {
  it("offers the owner a skip on a goat-list step, never on a scheduled one", async () => {
    // POST /api/tasks/{id}/skip takes the owner's skip of a conditional or
    // goat-list step with a reason, and refuses every scheduled one. A smear
    // booked for the wrong goat, or a step whose last goat died, has no other
    // way to end: the step holds the batch's release until it does.
    server.use(capabilitiesHandler({})); // the farm's owner
    const smear = batchStep({});
    const scheduled = batchStep({
      id: 34,
      title: "[Batch #7] Day 5",
      title_key: "quarantine_liver_tonic",
      title_args: { batch_id: 7, day: 5, due_date: TODAY },
      action_url: null,
      requires_form: false,
    });
    const plain = batchStep({
      id: 35,
      title: "Mend the fence",
      title_key: null,
      title_args: undefined,
      category: "OTHER",
      auto_generated: false,
      purchase_batch_id: null,
      action_url: null,
      requires_form: false,
    });
    current = board({ today: [smear, scheduled, plain] });
    renderWithProviders(<TasksPage />);
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    const rowOf = (text: RegExp) => {
      const row = rows.find((item) => text.test(item.textContent ?? ""));
      expect(row, String(text)).toBeDefined();
      return row!;
    };
    const skip = { name: translate("en", "tasks.skip") };
    // The same member is offered a skip where the client allows one.
    expect(within(rowOf(/Mend the fence/)).queryByRole("button", skip)).not.toBeNull();
    expect(within(rowOf(/liver tonic/i)).queryByRole("button", skip)).toBeNull();
    expect(
      within(rowOf(/B7-01/)).queryByRole("button", skip),
      "the owner is never offered the skip the server takes",
    ).not.toBeNull();
  });
});
