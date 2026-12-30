/**
 * quarantine-v2 round B, repair 7: the batch's quarantine page once a goat is left
 * out of a treatment (R58, R59, R61).
 *
 * - A duty whose every goat was left out closes at once, so the page lists who
 *   is left out, of which treatment, since when and why, and when the app asks
 *   about her again. There a wrong leave-out is taken back, today included.
 * - Mange and tick fever are the owner's to leave out, and to take back.
 * - Nobody is offered to be left out of a treatment she already had.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  QuarantineBatchOut,
  QuarantineGoatOut,
  QuarantineStepOut,
  StandingLeaveOutOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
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

const KID: StandingLeaveOutOut = {
  animal_id: 13,
  tag: "B7-03",
  task_id: 91,
  title_key: "quarantine_skin_treatment",
  reason: YOUNG,
  on: "2027-03-01",
  asked_on: "2027-03-15",
};
const MANGY: StandingLeaveOutOut = {
  animal_id: 12,
  tag: "B7-02",
  task_id: 92,
  title_key: "quarantine_mange_treatment",
  reason: "The vet says no",
  on: "2027-03-02",
  asked_on: null,
};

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

function step(more: Record<string, unknown> = {}): QuarantineStepOut {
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
      ...more,
    },
    animal_ids: [11, 12, 13],
    treatment_record_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE&duty=91",
  };
}

let current: QuarantineBatchOut;
let posted: { task: string; body: Record<string, unknown> }[];
let refusal: { status: number; body: Record<string, unknown> } | null;

beforeEach(() => {
  posted = [];
  refusal = null;
  current = {
    batch_id: 7,
    purchase_date: "2027-03-01",
    sex: "F",
    purpose: "FATTENING",
    goats: [goat(11), goat(12), goat(13)],
    inspections: [],
    pooled_samples: [],
    steps: [],
    left_out: [KID, MANGY],
  };
  server.use(
    capabilitiesHandler({}),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(current)),
    http.post("/api/quarantine/steps/:taskId/leave-out", async ({ request, params }) => {
      posted.push({ task: String(params.taskId), body: (await request.json()) as Record<string, unknown> });
      if (refusal !== null) return HttpResponse.json(refusal.body, { status: refusal.status });
      current = { ...current, left_out: [] };
      return HttpResponse.json(step());
    }),
  );
});

function shown(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider initialLanguage={language}>
      <BatchPage />
    </LanguageProvider>,
  );
  return user;
}

describe("repair 7: who is left out of a treatment", () => {
  it("names her, the treatment, the day, the reason, and when the app asks again", async () => {
    shown();
    const kid = await screen.findByTestId("left-out-91-13");
    expect(kid).toHaveTextContent(
      EN("quarantine.leftOutList.row", {
        tag: "B7-03",
        treatment: EN("quarantine.leftOutList.skin"),
        date: formatDate(KID.on),
        reason: YOUNG,
      }),
    );
    expect(kid).toHaveTextContent(EN("quarantine.leftOutList.askedOn", { date: formatDate("2027-03-15") }));
    const mangy = screen.getByTestId("left-out-92-12");
    expect(mangy).toHaveTextContent(EN("quarantine.leftOutList.mange"));
    expect(mangy).not.toHaveTextContent(/asks about her again/);
  });

  it("says it in Telugu", async () => {
    shown("te");
    const kid = await screen.findByTestId("left-out-91-13");
    expect(kid).toHaveTextContent("షెడ్డు చర్మ చికిత్స");
    expect(kid).toHaveTextContent("వదిలేశారు");
    expect(kid).toHaveTextContent(YOUNG);
  });

  it("is not there when nobody is left out", async () => {
    current = { ...current, left_out: [], steps: [step()] };
    shown();
    await screen.findByTestId("quarantine-step-91");
    expect(screen.queryByTestId("quarantine-left-out")).not.toBeInTheDocument();
  });

  it("takes her back in from today, with the reason, on the duty she was left out of", async () => {
    const user = shown();
    await user.click(await screen.findByTestId("take-back-91-13"));
    const dialog = await screen.findByTestId("take-back-dialog");
    expect(dialog).toHaveTextContent(EN("quarantine.takeBack.why", { date: formatDate(KID.on), reason: YOUNG }));
    const day = within(dialog).getByTestId("take-back-day");
    expect(day).toHaveValue(farmToday());
    expect(day).toHaveAttribute("min", farmToday());
    expect(day).toHaveAttribute("max", addDays(farmToday(), 60));
    const save = within(dialog).getByTestId("take-back-confirm");
    expect(save).toBeDisabled();
    await user.type(within(dialog).getByTestId("take-back-reason"), "Left out by mistake");
    await user.click(save);
    await waitFor(() =>
      expect(posted).toEqual([
        { task: "91", body: { animal_ids: [13], reason: "Left out by mistake", again_on: farmToday() } },
      ]),
    );
    await waitFor(() => expect(screen.queryByTestId("quarantine-left-out")).not.toBeInTheDocument());
  });

  it("keeps the dialog with the refusal's words", async () => {
    refusal = { status: 409, body: { detail: "This duty is not pending", code: "LIFECYCLE_CONFLICT" } };
    const user = shown();
    await user.click(await screen.findByTestId("take-back-91-13"));
    const dialog = await screen.findByTestId("take-back-dialog");
    await user.type(within(dialog).getByTestId("take-back-reason"), "Left out by mistake");
    await user.click(within(dialog).getByTestId("take-back-confirm"));
    expect(await within(dialog).findByTestId("take-back-error")).not.toBeEmptyDOMElement();
    expect(screen.getByTestId("take-back-dialog")).toBeInTheDocument();
  });

  it("leaves mange to the owner, and everything to who manages health", async () => {
    server.use(capabilitiesHandler({}, ["health.view", "health.manage"], false));
    shown();
    await screen.findByTestId("left-out-92-12");
    await waitFor(() => expect(screen.getByTestId("take-back-91-13")).toBeInTheDocument());
    expect(screen.queryByTestId("take-back-92-12")).not.toBeInTheDocument();
  });

  it("offers nothing to a reader", async () => {
    server.use(capabilitiesHandler({}, ["health.view"], false));
    shown();
    await screen.findByTestId("left-out-91-13");
    expect(screen.queryByTestId("take-back-91-13")).not.toBeInTheDocument();
  });
});

describe("repair 7: leaving out of a step under way", () => {
  it("offers only the goats still to be treated", async () => {
    current = { ...current, left_out: [], steps: [step({ treated_ids: [11], some_goats: true })] };
    const user = shown();
    expect(await screen.findByTestId("quarantine-step-91")).toHaveTextContent(/B7-02, B7-03/);
    expect(screen.getByTestId("quarantine-step-91")).not.toHaveTextContent("B7-01");
    await user.click(screen.getByTestId("step-leave-out-91"));
    const dialog = await screen.findByTestId("leave-out-dialog");
    expect(within(dialog).queryByTestId("leave-out-goat-11")).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("leave-out-goat-12")).toBeInTheDocument();
    expect(within(dialog).getByTestId("leave-out-goat-13")).toBeInTheDocument();
  });

  it("offers nobody once every goat is recorded: only its Done is missing", async () => {
    current = { ...current, left_out: [], steps: [{ ...step({ treated_ids: [11, 12, 13] }), treatment_record_url: null }] };
    shown();
    expect(await screen.findByTestId("quarantine-step-91")).toHaveTextContent(EN("taskGen.quarantine_recorded"));
    expect(screen.queryByTestId("step-leave-out-91")).not.toBeInTheDocument();
    expect(screen.queryByTestId("step-open-91")).not.toBeInTheDocument();
  });
});
