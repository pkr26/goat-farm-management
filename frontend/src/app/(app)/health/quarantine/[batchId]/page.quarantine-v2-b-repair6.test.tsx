/**
 * quarantine-v2 round B, repair 6: the batch's quarantine page and a goat left
 * out of the shed's skin treatment (R58).
 *
 * - The dialog says what an empty day does at that step: at the shed's first
 *   treatment, the repeat asks about her again 14 days later; at the repeat, she
 *   is not treated for this finding. It never promises 'not at all' for both.
 * - The repeat's row says that she was left out last time, when and why; left
 *   out there too, the reason of last time is filled in, and may be changed.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut, QuarantineGoatOut, QuarantineStepOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { capabilitiesHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BatchPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ batchId: "7" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const YOUNG = "Too young for the drug's label";
const KID = { animal_id: 13, tag: "B7-03", reason: YOUNG, on: "2027-03-01" };

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

function goat(id: number): QuarantineGoatOut {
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
  };
}

function step(key: string, more: Record<string, unknown> = {}): QuarantineStepOut {
  return {
    id: 91,
    title_key: key,
    title: "[Batch #7] skin",
    category: "QUARANTINE",
    status: "PENDING",
    due_date: farmToday(),
    title_args: {
      batch_id: 7,
      animal_ids: [11, 12, 13],
      tags: ["B7-01", "B7-02", "B7-03"],
      sources: ["inspection:5"],
      ...more,
    },
    animal_ids: [11, 12, 13],
    treatment_record_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE&duty=91",
  };
}

let current: QuarantineBatchOut;
let posted: Record<string, unknown>[];

beforeEach(() => {
  posted = [];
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
    capabilitiesHandler({}),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(current)),
    http.post("/api/quarantine/steps/:taskId/leave-out", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(current.steps![0]);
    }),
  );
});

async function dialogOf(key: string, more: Record<string, unknown> = {}) {
  current = { ...current, steps: [step(key, more)] };
  const user = userEvent.setup();
  renderWithProviders(<BatchPage />);
  await user.click(await screen.findByTestId("step-leave-out-91"));
  return { user, dialog: await screen.findByTestId("leave-out-dialog") };
}

describe("repair 6: what an empty day means", () => {
  it.each([
    ["quarantine_skin_treatment", "quarantine.leaveOut.repeatHint"],
    ["quarantine_skin_repeat", "quarantine.leaveOut.neverHint"],
    ["quarantine_skin_repeat_late", "quarantine.leaveOut.neverHint"],
    ["quarantine_mange_treatment", "quarantine.leaveOut.neverHint"],
  ] as const)("at %s the dialog says it", async (key, hint) => {
    const { user, dialog } = await dialogOf(key);
    const said = within(dialog).getByTestId("leave-out-hint");
    expect(said).toHaveTextContent(EN(hint));
    // With a day typed, they are only put off.
    await user.type(within(dialog).getByTestId("leave-out-again"), addDays(farmToday(), 4));
    expect(said).toHaveTextContent(EN("quarantine.leaveOut.againHint"));
    expect(dialog).not.toHaveTextContent(/not at all/i);
  });
});

describe("repair 6: the repeat asks about a goat left out of the first treatment", () => {
  it("shows when and why on the step, and starts with that reason when she is left out again", async () => {
    const { user, dialog } = await dialogOf("quarantine_skin_repeat", { left_out_before: [KID] });
    const row = screen.getByTestId("step-left-out-before-91-13");
    expect(row).toHaveTextContent(
      EN("quarantine.leaveOut.before", { tag: "B7-03", date: formatDate(KID.on), reason: YOUNG }),
    );
    expect(row).toHaveAttribute("data-tone", "warning");
    const reason = within(dialog).getByTestId("leave-out-reason");
    // Another goat brings no reason of hers.
    await user.click(within(dialog).getByTestId("leave-out-goat-11"));
    expect(reason).toHaveValue("");
    await user.click(within(dialog).getByTestId("leave-out-goat-11"));
    await user.click(within(dialog).getByTestId("leave-out-goat-13"));
    expect(reason).toHaveValue(YOUNG);
    await user.click(within(dialog).getByTestId("leave-out-confirm"));
    await waitFor(() => expect(posted).toEqual([{ animal_ids: [13], reason: YOUNG }]));
  });

  it("keeps a reason typed first", async () => {
    const { user, dialog } = await dialogOf("quarantine_skin_repeat", { left_out_before: [KID] });
    const reason = within(dialog).getByTestId("leave-out-reason");
    await user.type(reason, "The vet's word");
    await user.click(within(dialog).getByTestId("leave-out-goat-13"));
    expect(reason).toHaveValue("The vet's word");
  });
});
