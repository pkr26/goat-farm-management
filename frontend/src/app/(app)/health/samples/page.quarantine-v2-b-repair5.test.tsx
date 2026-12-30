/**
 * quarantine-v2 round B, repair 5: the samples and results page.
 *
 * - Without a duty it is "Waiting for the lab": every sample of the farm whose
 *   result is not in, a dead goat's and a herd goat's included, each with its
 *   result form (R1).
 * - The asks follow the sampling day; what is typed survives every reload; a
 *   409 says who left the list and who joined it (F8, S7). A goat that left
 *   since that day starts un-ticked and never holds Save (EC15, ECm10).
 * - The form stays open while a sample just saved waits for its result.
 * - A pool of the drench day says whether it was taken before the drench.
 * - "Is 35 right?" for a gestation day much earlier than her record (RR4).
 * - The day-30 visit takes the eyelid colour and the body score (RC15); a
 *   voided answer of it is put right alone (V14, EC16).
 * - The owner alone pools 2 to 5 goats' dung for one Johne's test (RR9).
 * - Offline, the form says that it needs a connection (IR38).
 * - A duty the app closed because its goat died or left still takes a sample
 *   taken before, and "Waiting for the lab" lists it (F8, IR35).
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { LabResultsPageOut, LabSampleOut, SampleAskOut } from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { capabilitiesHandler, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TestResultsPage from "./page";

const { nav } = vi.hoisted(() => ({ nav: { search: "task_id=41", push: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const TODAY = farmToday();
const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);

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

function sample(overrides: Partial<LabSampleOut> = {}): LabSampleOut {
  return {
    id: 601,
    animal_id: 11,
    animal_tag: "B7-01",
    purchase_batch_id: 7,
    task_id: 41,
    kind: "SERUM",
    sampled_on: "2027-03-31",
    pool_animal_ids: [],
    tests_requested: ["RBPT"],
    recorded_at: "2027-03-31T05:00:00",
    results: [],
    ...overrides,
  };
}

function ask(animalId: number, overrides: Partial<SampleAskOut> = {}): SampleAskOut {
  return {
    animal_id: animalId,
    tag: `B7-${String(animalId - 10).padStart(2, "0")}`,
    kind: "SERUM",
    tests: ["RBPT"],
    ...overrides,
  };
}

function page(overrides: Partial<LabResultsPageOut> = {}): LabResultsPageOut {
  const asks = overrides.open_asks ?? [];
  return {
    task_id: 41,
    task_status: "PENDING",
    title_key: "quarantine_brucellosis_rbpt",
    purchase_batch_id: 7,
    asks,
    open_asks: asks,
    needs_sexes_apart: false,
    samples: [],
    ...overrides,
  };
}

type Saved = { rows: Record<string, unknown>[] } & Record<string, unknown>;

/** What the server answers for one sampling day ("" = no day chosen). */
let answer: (on: string) => LabResultsPageOut;
let reads: URLSearchParams[];
let saved: Saved[];
let saveAnswer: () => Response;

beforeEach(() => {
  nav.search = "task_id=41";
  nav.push.mockClear();
  answer = () => page();
  reads = [];
  saved = [];
  saveAnswer = () =>
    HttpResponse.json({ task_id: 41, task_status: "DONE", samples: [], created_task_ids: [] });
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", ({ request }) => {
      const params = new URL(request.url).searchParams;
      reads.push(params);
      return HttpResponse.json(answer(params.get("on") ?? ""));
    }),
    http.post("/api/health/test-results/samples", async ({ request }) => {
      saved.push((await request.json()) as Saved);
      return saveAnswer();
    }),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({
        batches: [{ id: 7, active_quarantine_animal_count: 12 }], total: 1, limit: 50, offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

async function save(user: ReturnType<typeof userEvent.setup>): Promise<Saved> {
  const count = saved.length;
  const button = await screen.findByTestId("lab-results-save");
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await waitFor(() => expect(saved.length).toBe(count + 1));
  return saved[count]!;
}

describe("repair 5: Waiting for the lab", () => {
  it("lists a dead goat's and a herd goat's sample, each with its result form", async () => {
    nav.search = "";
    answer = () =>
      page({
        task_id: null,
        task_status: null,
        title_key: null,
        purchase_batch_id: null,
        samples: [
          sample({ id: 601, animal_tag: "B7-DEAD" }),
          sample({ id: 602, animal_id: 90, animal_tag: "HERD-1", purchase_batch_id: null, task_id: 77 }),
        ],
      });
    const bodies: unknown[] = [];
    server.use(
      http.post("/api/health/test-results/samples/:sampleId/results", async ({ request, params }) => {
        bodies.push([params.sampleId, await request.json()]);
        return HttpResponse.json({ sample: sample(), created_task_ids: [] });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("lab-waiting-page")).toBeInTheDocument();
    expect(await screen.findByTestId("sample-601")).toHaveTextContent("B7-DEAD");
    const herd = screen.getByTestId("result-form-602");
    expect(screen.getByTestId("sample-602")).toHaveTextContent("HERD-1");
    expect(reads.at(-1)!.get("waiting")).toBe("true");
    expect(reads.at(-1)!.get("task_id")).toBeNull();
    await user.click(within(herd).getByTestId("result-602-result"));
    await user.click(await screen.findByRole("option", { name: EN("labTest.result.NEGATIVE") }));
    await user.click(within(herd).getByTestId("result-602-save"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual(["602", { results: [{ test: "RBPT", result: "NEGATIVE" }] }]);
  });

  it("says so when nothing is waiting, and still leads to each batch in quarantine", async () => {
    nav.search = "";
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByText(EN("labTest.page.waitingNone"))).toBeInTheDocument();
    const batch = await screen.findByTestId("lab-quarantine-batch-7");
    expect(batch).toHaveAttribute("href", "/health/quarantine/7?returnTo=%2Fhealth%2Fsamples");
    expect(batch).toHaveTextContent("12");
  });
});

describe("repair 5: a sample taken before the goat died is still entered (IR35)", () => {
  it("lists the duties the app closed when their goat left, each with its form", async () => {
    nav.search = "";
    answer = () =>
      page({
        task_id: null,
        task_status: null,
        title_key: null,
        late_duties: [
          {
            task_id: 41,
            title: "Vet: blood",
            title_key: "quarantine_brucellosis_confirm",
            title_args: { batch_id: 7, animal_ids: [11], tags: ["B7-01"] },
            due_date: "2027-03-31",
            until: "2027-04-02",
          },
        ],
      });
    renderWithProviders(<TestResultsPage />);
    const list = await screen.findByTestId("lab-late-duties");
    expect(list).toHaveTextContent(EN("labTest.page.lateHint"));
    expect(list).toHaveTextContent("B7-01");
    expect(list).toHaveTextContent(EN("labTest.page.lateBy", { date: formatDate("2027-04-02") }));
    expect(within(list).getByTestId("lab-late-41")).toHaveAttribute(
      "href",
      "/health/samples?task_id=41&returnTo=%2Fhealth%2Fsamples",
    );
  });

  it("opens the closed duty for the day she left, un-ticked, and sends that day", async () => {
    answer = () =>
      page({
        task_status: "SKIPPED",
        late_until: "2027-04-02",
        open_asks: [ask(11, { left: true })],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("lab-late-until")).toHaveTextContent(formatDate("2027-04-02"));
    expect(screen.queryByTestId("lab-results-closed")).not.toBeInTheDocument();
    expect(screen.getByTestId("lab-sampled-on")).toHaveValue("2027-04-02");
    expect(screen.getByTestId("lab-sampled-on")).toHaveAttribute("max", "2027-04-02");
    expect(screen.getByTestId("ask-include-0")).not.toBeChecked();
    expect(screen.getByTestId("lab-results-save")).toBeDisabled();
    await user.click(screen.getByTestId("ask-include-0"));
    const body = await save(user);
    expect(body.sampled_on).toBe("2027-04-02");
    expect(body.rows).toEqual([{ animal_id: 11, kind: "SERUM", tests: ["RBPT"] }]);
  });

  it("a duty a person finished takes no more", async () => {
    answer = () => page({ task_status: "DONE", open_asks: [ask(11)] });
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("lab-results-closed")).toBeInTheDocument();
    expect(screen.queryByTestId("lab-results-save")).not.toBeInTheDocument();
  });
});

describe("repair 5: the list follows the sampling day and keeps what is typed", () => {
  it("reads the goats of the chosen day again, and what was typed stays", async () => {
    answer = (on) =>
      page({
        open_asks: on === "2027-03-31" ? [ask(11), ask(12, { left: true })] : [ask(11)],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await user.type(await screen.findByTestId("ask-pot-0"), "P-17");
    await user.type(screen.getByTestId("lab-sampled-on"), "2027-03-31");
    // She was in the shed that day and left since: listed, un-ticked.
    expect(await screen.findByTestId("ask-left-1")).toBeInTheDocument();
    expect(reads.at(-1)!.get("on")).toBe("2027-03-31");
    expect(screen.getByTestId("ask-include-1")).not.toBeChecked();
    expect(screen.getByTestId("ask-pot-0")).toHaveValue("P-17");
    const body = await save(user);
    expect(body.sampled_on).toBe("2027-03-31");
    expect(body.rows).toEqual([{ animal_id: 11, kind: "SERUM", tests: ["RBPT"], pot_number: "P-17" }]);
  });

  it("names who left and who joined after a 409, with the typed rows still there", async () => {
    let changed = false;
    answer = () =>
      page({ open_asks: changed ? [ask(11), ask(13)] : [ask(11), ask(12)] });
    saveAnswer = () => {
      changed = true;
      return HttpResponse.json(
        {
          detail: "This duty no longer asks that sample of B7-02",
          code: "LIFECYCLE_CONFLICT",
          reason: "SAMPLE_LIST_CHANGED",
          params: { tags: ["B7-02"] },
        },
        { status: 409 },
      );
    };
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await user.type(await screen.findByTestId("ask-pot-0"), "P-17");
    await save(user);
    expect(await screen.findByTestId("list-change-left")).toHaveTextContent("B7-02");
    expect(screen.getByTestId("list-change-joined")).toHaveTextContent("B7-03");
    expect(screen.getByTestId("ask-pot-0")).toHaveValue("P-17");
    expect(screen.getByTestId("lab-results-error")).toHaveTextContent(
      EN("serverErrors.sampleListChanged", { tags: "B7-02" }),
    );
  });

  it("a goat that left is never in the pool's first ticks", async () => {
    answer = () =>
      page({
        title_key: "quarantine_dung_sample",
        open_asks: [
          ask(0, {
            animal_id: null,
            tag: "",
            kind: "FEC_POOLED",
            tests: ["FEC"],
            pool_candidates: [11, 12, 13],
            pool_tags: ["B7-01", "B7-02", "B7-03"],
            pool_left: [11],
            pool_size: 2,
          }),
        ],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-pool-0-11")).not.toBeChecked();
    expect(screen.getByTestId("ask-pool-0-12")).toBeChecked();
    expect(screen.getByTestId("ask-pool-0-13")).toBeChecked();
    const body = await save(user);
    expect(body.rows[0]).toMatchObject({ animal_id: null, pool_animal_ids: [12, 13] });
  });

  it("shows a goat whose day has not come, with her date, and does not send her", async () => {
    answer = () =>
      page({ open_asks: [ask(11)], not_due: [ask(12, { not_before: "2027-04-14" })] });
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("lab-not-due")).toHaveTextContent("B7-02");
    expect(screen.getByTestId("lab-not-due")).toHaveTextContent(formatDate("2027-04-14"));
  });
});

describe("repair 5: after the samples are saved", () => {
  it.each([
    ["stays while a result is waited for", [sample()], false],
    ["goes back when nothing waits", [sample({ no_sample_reason: "not drinking" })], true],
  ])("%s", async (_name, samples, leaves) => {
    nav.search = "task_id=41&returnTo=%2Ftasks";
    answer = () => page({ open_asks: [ask(11)] });
    saveAnswer = () =>
      HttpResponse.json({ task_id: 41, task_status: "DONE", samples, created_task_ids: [] });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    await save(user);
    if (leaves) {
      await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/tasks"));
    } else {
      expect(await screen.findByTestId("lab-saved-waiting")).toBeInTheDocument();
      expect(nav.push).not.toHaveBeenCalled();
    }
  });
});

describe("repair 5: a pool taken on the drench day", () => {
  const pool = (drenchOn: string) =>
    page({
      title_key: "quarantine_dung_sample",
      open_asks: [
        ask(0, {
          animal_id: null,
          tag: "",
          kind: "FEC_POOLED",
          tests: ["FEC"],
          pool_candidates: [11, 12],
          pool_tags: ["B7-01", "B7-02"],
          pool_size: 2,
          drench_on: drenchOn,
        }),
      ],
    });

  it.each([
    ["yes", true],
    ["no", false],
  ])("is saved only with its answer: %s", async (choice, sent) => {
    answer = () => pool(TODAY);
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-before-drench-0")).toBeInTheDocument();
    expect(screen.getByTestId("lab-results-save")).toBeDisabled();
    await user.click(screen.getByTestId(`ask-before-drench-0-${choice}`));
    const body = await save(user);
    expect(body.rows[0]).toMatchObject({ kind: "FEC_POOLED", taken_before_drench: sent });
  });

  it("asks nothing of a pool of the days before", async () => {
    answer = () => pool("2099-01-01");
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-pool-0")).toBeInTheDocument();
    expect(screen.queryByTestId("ask-before-drench-0")).not.toBeInTheDocument();
    expect(screen.getByTestId("lab-results-save")).toBeEnabled();
  });
});

describe("repair 5: is this gestation day right?", () => {
  const scanAsk = (below: number | null) =>
    page({
      title_key: "quarantine_vet_visit",
      open_asks: [ask(11, { kind: "PREGNANCY_SCAN", tests: ["PREGNANCY_SCAN"], confirm_below_day: below })],
    });

  async function pregnant(user: ReturnType<typeof userEvent.setup>, days: string) {
    await user.click(await screen.findByTestId("ask-scan-result-0"));
    await user.click(await screen.findByRole("option", { name: EN("labTest.result.PREGNANT") }));
    await user.click(screen.getByTestId("ask-scan-route-0"));
    await user.click(
      await screen.findByRole("option", { name: EN("labTest.route.TRANSABDOMINAL") }),
    );
    await user.type(screen.getByTestId("ask-gestation-0"), days);
  }

  it("asks it for a day much earlier than her record, and sends the yes", async () => {
    answer = () => scanAsk(105);
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await pregnant(user, "35");
    expect(screen.getByTestId("ask-gestation-question-0")).toHaveTextContent(
      EN("labTest.page.gestationQuestion", { days: "35" }),
    );
    await user.click(screen.getByTestId("ask-gestation-question-0-yes"));
    const body = await save(user);
    expect(body.rows[0]).toMatchObject({
      results: [{ test: "PREGNANCY_SCAN", result: "PREGNANT", gestation_day: 35, gestation_confirmed: true }],
    });
  });

  it("saves it unanswered, and then says that the day dates nothing", async () => {
    answer = () => scanAsk(105);
    saveAnswer = () =>
      HttpResponse.json({
        task_id: 41,
        task_status: "PENDING",
        samples: [],
        confirm_gestation: [
          { animal_id: 11, animal_tag: "B7-01", result_id: 9, gestation_day: 35, confirm_below_day: 105 },
        ],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await pregnant(user, "35");
    const body = await save(user);
    expect(body.rows[0]).toMatchObject({ results: [{ gestation_day: 35 }] });
    expect(JSON.stringify(body)).not.toContain("gestation_confirmed");
    expect(await screen.findByTestId("lab-unconfirmed")).toHaveTextContent(
      EN("labTest.page.gestationUnconfirmed", { tag: "B7-01", days: 35 }),
    );
  });

  it.each([
    ["a day as far on as her record", 105, "118"],
    ["a doe with no record", null, "35"],
  ])("asks nothing for %s", async (_name, below, days) => {
    answer = () => scanAsk(below);
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await pregnant(user, days);
    expect(screen.queryByTestId("ask-gestation-question-0")).not.toBeInTheDocument();
  });
});

describe("repair 5: the vet's visit of day 30", () => {
  it("sends each goat's eyelid colour and body score, asked once per goat", async () => {
    answer = () =>
      page({
        title_key: "quarantine_vet_visit",
        needs_sexes_apart: true,
        open_asks: [
          ask(11),
          ask(11, { kind: "PREGNANCY_SCAN", tests: ["PREGNANCY_SCAN"] }),
          ask(12),
        ],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-scores-0")).toBeInTheDocument();
    expect(screen.queryByTestId("ask-scores-1")).not.toBeInTheDocument();
    expect(screen.getByTestId("ask-scores-2")).toBeInTheDocument();
    await user.click(screen.getByTestId("ask-include-1"));
    await user.click(screen.getByTestId("lab-sexes-apart-yes"));
    await user.type(screen.getByTestId("ask-famacha-0"), "7");
    expect(screen.getByTestId("ask-famacha-0-invalid")).toBeInTheDocument();
    expect(screen.getByTestId("lab-results-save")).toBeDisabled();
    await user.clear(screen.getByTestId("ask-famacha-0"));
    await user.type(screen.getByTestId("ask-famacha-0"), "4");
    await user.type(screen.getByTestId("ask-bcs-0"), "2.0");
    const body = await save(user);
    expect(body.scores).toEqual([{ animal_id: 11, famacha: 4, bcs: "2.0" }]);
    expect(body.sexes_apart).toBe(true);
  });

  it("puts a voided answer right alone, for that visit's own day", async () => {
    answer = () =>
      page({
        title_key: "quarantine_vet_visit",
        needs_sexes_apart: true,
        visit_on: "2027-03-30",
        open_asks: [],
      });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("lab-visit-on")).toHaveTextContent(formatDate("2027-03-30"));
    expect(screen.getByTestId("lab-results-save")).toBeDisabled();
    await user.click(screen.getByTestId("lab-sexes-apart-no"));
    const body = await save(user);
    expect(body.rows).toEqual([]);
    expect(body.sexes_apart).toBe(false);
  });
});

describe("repair 5: the owner's pool for the Johne's test", () => {
  const dung = () =>
    page({
      title_key: "quarantine_dung_sample",
      open_asks: [11, 12, 13].map((id) =>
        ask(id, { kind: "JOHNES_FAECES", tests: ["JOHNES_PCR"] }),
      ),
    });

  it("sends one pooled row for the goats the owner ticks, never one goat alone", async () => {
    server.use(capabilitiesHandler({}));
    answer = dung;
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("lab-johnes-pool");
    await user.click(screen.getByTestId("lab-johnes-pool-11"));
    expect(screen.getByTestId("lab-johnes-pool-one")).toBeInTheDocument();
    expect(screen.getByTestId("lab-results-save")).toBeDisabled();
    await user.click(screen.getByTestId("lab-johnes-pool-13"));
    expect(screen.getByTestId("ask-in-pool-0")).toBeInTheDocument();
    const body = await save(user);
    expect(body.rows).toEqual([
      { animal_id: 12, kind: "JOHNES_FAECES", tests: ["JOHNES_PCR"] },
      { animal_id: null, kind: "JOHNES_FAECES", tests: ["JOHNES_PCR"], pool_animal_ids: [11, 13] },
    ]);
  });

  it("is not offered to a manager", async () => {
    answer = dung;
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-0")).toBeInTheDocument();
    expect(screen.queryByTestId("lab-johnes-pool")).not.toBeInTheDocument();
  });
});

describe("repair 5: offline", () => {
  it("says that the form needs a connection, and stops saying it once back", async () => {
    const online = vi.spyOn(window.navigator, "onLine", "get").mockReturnValue(true);
    answer = () => page({ open_asks: [ask(11)] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    expect(screen.queryByTestId("needs-connection")).not.toBeInTheDocument();
    online.mockReturnValue(false);
    act(() => void window.dispatchEvent(new Event("offline")));
    expect(screen.getByTestId("needs-connection")).toHaveTextContent(EN("common.needsConnection"));
    online.mockReturnValue(true);
    act(() => void window.dispatchEvent(new Event("online")));
    expect(screen.queryByTestId("needs-connection")).not.toBeInTheDocument();
  });
});
