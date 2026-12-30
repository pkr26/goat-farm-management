/**
 * quarantine-v2 round B, repair 5: the arrival check.
 *
 * - After a void the form starts from the voided check: every value, tick,
 *   answer and the date, so a correction changes only what was wrong (V7).
 * - A goat that left since that day may be entered, never must be (S7).
 * - A 409 that the shed changed names who left and who joined, and keeps every
 *   typed row (F8, S7).
 * - A 'No' to either question says which duty it makes (EC2, F9).
 * - Every tick of the form is one the server takes.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  GoatArrivalInFindingsItem,
  type InspectionOut,
  type QuarantineBatchOut,
  type QuarantineGoatOut,
} from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import ArrivalPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7/arrival",
  useSearchParams: () => new URLSearchParams("task_id=31"),
  useParams: () => ({ batchId: "7" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);

function goat(id: number, overrides: Partial<QuarantineGoatOut> = {}): QuarantineGoatOut {
  return {
    animal_id: id,
    tag: `B7-${String(id - 10).padStart(2, "0")}`,
    sex: "F",
    status: "ACTIVE",
    current_bucket: "QUARANTINE",
    age_known: false,
    findings: [],
    samples: [],
    bars: [],
    ...overrides,
  };
}

function batch(overrides: Partial<QuarantineBatchOut> = {}): QuarantineBatchOut {
  return {
    batch_id: 7,
    purchase_date: "2027-03-01",
    sex: "F",
    purpose: "FATTENING",
    goats: [goat(11), goat(12)],
    inspections: [],
    pooled_samples: [],
    steps: [],
    ...overrides,
  };
}

const VOIDED: InspectionOut = {
  id: 5,
  purchase_batch_id: 7,
  kind: "ARRIVAL",
  inspected_on: "2027-03-01",
  footbath_done: false,
  sexes_apart: true,
  recorded_at: "2027-03-01T05:00:00",
  voided_at: "2027-03-02T05:00:00",
  void_reason: "her weight was misread",
  note: "long road, two stops",
  checks: [
    {
      animal_id: 11,
      temperature_c: "40.60",
      recheck_temperature_c: "39.20",
      famacha: 3,
      bcs: "2.50",
      weight_kg: "24.50",
      weight_confirmed: true,
      age_months: "18.0",
      nursing_count: 1,
      visibly_late_pregnant: true,
      hold_signs: ["FAST_BREATHING"],
      note: "old ear cut",
    },
    { animal_id: 12, temperature_c: "39.10", famacha: 2, bcs: "3.00", weight_kg: "21.00", hold_signs: [] },
  ],
};

let current: QuarantineBatchOut;
let posted: ({ goats: Record<string, unknown>[] } & Record<string, unknown>)[];
let answers: (() => Response)[];

beforeEach(() => {
  current = batch();
  posted = [];
  answers = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(current)),
    http.post("/api/quarantine/batches/:batchId/arrival-inspection", async ({ request }) => {
      posted.push((await request.json()) as (typeof posted)[number]);
      const answer = answers.shift();
      if (answer) return answer();
      return HttpResponse.json({ inspection: { ...VOIDED, id: 6 }, findings: [], created_task_ids: [] });
    }),
  );
});

async function fill(user: ReturnType<typeof userEvent.setup>, id: number, weight: string) {
  await user.type(await screen.findByTestId(`arrival-${id}-temperature`), "39.1");
  await user.type(screen.getByTestId(`arrival-${id}-weight`), weight);
  await user.type(screen.getByTestId(`arrival-${id}-famacha`), "2");
  await user.type(screen.getByTestId(`arrival-${id}-bcs`), "3");
}

describe("repair 5: a corrected arrival check", () => {
  it("starts from the voided one, and sends only what was changed differently", async () => {
    current = batch({
      voided_arrival: VOIDED,
      voided_findings: [
        { id: 1, animal_id: 11, inspection_id: 5, kind: "TICKS", found_on: "2027-03-01" },
        { id: 2, animal_id: 11, inspection_id: 5, kind: "LATE_PREGNANT", found_on: "2027-03-01" },
      ],
    });
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    expect(await screen.findByTestId("arrival-from-voided")).toHaveTextContent(formatDate("2027-03-01"));
    expect(screen.getByTestId("arrival-11-temperature")).toHaveValue("40.6");
    expect(screen.getByTestId("arrival-11-recheck")).toHaveValue("39.2");
    expect(screen.getByTestId("arrival-11-weight")).toHaveValue("24.5");
    expect(screen.getByTestId("arrival-11-famacha")).toHaveValue("3");
    expect(screen.getByTestId("arrival-11-bcs")).toHaveValue("2.5");
    expect(screen.getByTestId("arrival-11-age")).toHaveValue("18");
    expect(screen.getByTestId("arrival-11-nursing")).toHaveValue("1");
    expect(screen.getByTestId("arrival-11-late-pregnant")).toBeChecked();
    expect(screen.getByTestId("arrival-11-sign-FAST_BREATHING")).toBeChecked();
    expect(screen.getByTestId("arrival-11-finding-TICKS")).toBeChecked();
    expect(screen.getByTestId("arrival-footbath-no")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("arrival-sexes-apart-yes")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("arrival-on")).toHaveValue("2027-03-01");
    expect(screen.getByTestId("arrival-11-note")).toHaveValue("old ear cut");
    expect(screen.getByTestId("arrival-note")).toHaveValue("long road, two stops");

    // Only goat 12's weight was wrong.
    await user.clear(screen.getByTestId("arrival-12-weight"));
    await user.type(screen.getByTestId("arrival-12-weight"), "22");
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      task_id: 31,
      inspected_on: "2027-03-01",
      footbath_done: false,
      sexes_apart: true,
      note: "long road, two stops",
      goats: [
        {
          animal_id: 11,
          temperature_c: "40.6",
          recheck_temperature_c: "39.2",
          weight_kg: "24.5",
          // The voided check had it confirmed: it is not asked about again.
          weight_confirmed: true,
          famacha: 3,
          bcs: "2.5",
          age_months: "18",
          nursing_count: 1,
          visibly_late_pregnant: true,
          hold_signs: ["FAST_BREATHING"],
          findings: ["TICKS"],
          note: "old ear cut",
        },
        { animal_id: 12, weight_kg: "22" },
      ],
    });
  });

  it("starts empty once the corrected check is on file or none was voided", async () => {
    renderWithProviders(<ArrivalPage />);
    expect(await screen.findByTestId("arrival-11-weight")).toHaveValue("");
    expect(screen.queryByTestId("arrival-from-voided")).not.toBeInTheDocument();
  });
});

describe("repair 5: the shed changed", () => {
  it("offers a goat that left since that day, and never requires her", async () => {
    current = batch({
      goats: [
        goat(11),
        goat(12, { status: "DEAD", current_bucket: "QUARANTINE", left_on: "2099-01-01" }),
        goat(13, { status: "SOLD", current_bucket: "QUARANTINE", left_on: "2020-01-01" }),
      ],
    });
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await fill(user, 11, "24");
    const left = screen.getByTestId("arrival-left-since");
    expect(left).toHaveTextContent("B7-02");
    expect(left).not.toHaveTextContent("B7-03");
    expect(screen.queryByTestId("arrival-goat-12")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    expect(screen.getByTestId("arrival-save")).toBeEnabled();
    await user.click(within(left).getByTestId("arrival-enter-left-12"));
    expect(screen.getByTestId("arrival-goat-12")).toBeInTheDocument();
    expect(screen.getByTestId("arrival-save")).toBeDisabled();
    await fill(user, 12, "20");
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]!.goats.map((row) => row.animal_id)).toEqual([11, 12]);
  });

  it("keeps the typed rows after a 409 and names who left and who joined", async () => {
    answers.push(() => {
      current = batch({ goats: [goat(11), goat(14)] });
      return HttpResponse.json(
        {
          detail: "The goats in quarantine changed",
          code: "LIFECYCLE_CONFLICT",
          reason: "QUARANTINE_LIST_CHANGED",
          params: { left: ["B7-02"], joined: ["B7-04"] },
        },
        { status: 409 },
      );
    });
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await fill(user, 11, "24");
    await fill(user, 12, "20");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await user.click(screen.getByTestId("arrival-save"));
    expect(await screen.findByTestId("list-change-left")).toHaveTextContent("B7-02");
    expect(screen.getByTestId("list-change-joined")).toHaveTextContent("B7-04");
    expect(await screen.findByTestId("arrival-goat-14")).toBeInTheDocument();
    expect(screen.queryByTestId("arrival-goat-12")).not.toBeInTheDocument();
    expect(screen.getByTestId("arrival-11-weight")).toHaveValue("24");
    expect(screen.getByTestId("arrival-error")).toHaveTextContent(
      EN("serverErrors.quarantineListChanged"),
    );
  });
});

describe("repair 5: the two questions and the ticks", () => {
  it("says which duty a 'No' makes", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await user.click(await screen.findByTestId("arrival-footbath-no"));
    expect(screen.getByTestId("arrival-footbath-duty")).toHaveTextContent(
      EN("quarantine.arrival.footbathDuty"),
    );
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    expect(screen.queryByTestId("arrival-footbath-duty")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("arrival-sexes-apart-no"));
    expect(screen.getByTestId("arrival-sexes-duty")).toHaveTextContent(
      EN("quarantine.arrival.sexesApartDuty"),
    );
  });

  it("offers exactly the findings the server takes", async () => {
    renderWithProviders(<ArrivalPage />);
    const row = await screen.findByTestId("arrival-goat-11");
    const offered = within(row)
      .getAllByRole("checkbox")
      .map((box) => box.getAttribute("data-testid") ?? "")
      .filter((id) => id.startsWith("arrival-11-finding-"))
      .map((id) => id.slice("arrival-11-finding-".length));
    expect(offered.sort()).toEqual(Object.values(GoatArrivalInFindingsItem).sort());
  });
});
