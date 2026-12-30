/**
 * quarantine-v2 round B, repair 1: the samples and results page.
 *
 * - RF-01: every count (the factor, the eggs counted, strongyle-type,
 *   Nematodirus, Trichuris, Moniezia, OPG, Fasciola, amphistome) reads
 *   '1,200', '1,20,000' and '12,34,567' and sends the number; '40 epg',
 *   '12.5', '1,2000', '0,500' and '00,123' show labTest.page.countInvalid
 *   under the field and keep Save disabled (IR14), in English and Telugu.
 * - RF-02: a kid count 'two' or a gestation '60 days' on the ask row's scan
 *   and on the result form is named and holds Save: nothing is sent without it.
 * - RF-03: a positive OPG shows the register's coccidiosis rule (toltrazuril,
 *   amprolium, fluids, the same-day sample, the whole pen, the 42-day heap).
 * - RF-04: an ask before its not_before shows labTest.page.notBefore with its
 *   inputs held and the other rows saved; the pooled ask past not_after shows
 *   labTest.page.notAfter and offers only 'no sample today' (IR5, IR20).
 * - RF-05: 'Void sample' (when can_void) asks a reason and posts it with an
 *   Idempotency-Key, then reloads; no button without can_void.
 * - RF-06: the keep-frozen box is the owner's only.
 * - RF-12: a positive smear offers the organism, sent as smear_organism.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { LabResultsPageOut, LabSampleOut, SampleAskOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import { ALL_PERMISSIONS, capabilitiesHandler, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TestResultsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams("task_id=41"),
  useParams: () => ({}),
}));
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), message: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMock }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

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
    kind: "FEC",
    sampled_on: "2027-03-18",
    pot_number: null,
    pool_animal_ids: [],
    tests_requested: ["FEC"],
    stored_frozen: false,
    no_sample_reason: null,
    outcome_note: null,
    recorded_at: "2027-03-18T05:00:00",
    voided_at: null,
    results: [],
    can_void: false,
    ...overrides,
  };
}

function ask(overrides: Partial<SampleAskOut> = {}): SampleAskOut {
  return {
    animal_id: 11,
    tag: "B7-01",
    kind: "FEC",
    tests: ["FEC"],
    choices: [],
    optional: [],
    pool_candidates: [],
    pool_tags: [],
    pool_size: 0,
    ...overrides,
  };
}

function page(overrides: Partial<LabResultsPageOut> = {}): LabResultsPageOut {
  return {
    task_id: 41,
    task_status: "PENDING",
    title_key: "quarantine_dung_counts",
    purchase_batch_id: 7,
    asks: [],
    open_asks: [],
    needs_sexes_apart: false,
    samples: [],
    ...overrides,
  };
}

let current: LabResultsPageOut;
let reads: number;
let sampleBodies: Record<string, unknown>[];
let resultBodies: { results: Record<string, unknown>[] }[];
let sampleVoids: { id: string; body: Record<string, unknown>; key: string | null }[];

beforeEach(() => {
  current = page();
  reads = 0;
  sampleBodies = [];
  resultBodies = [];
  sampleVoids = [];
  toastMock.success.mockClear();
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", () => {
      reads += 1;
      return HttpResponse.json(current);
    }),
    http.post("/api/health/test-results/samples", async ({ request }) => {
      sampleBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ task_id: 41, task_status: "PENDING", samples: [], notes: {}, created_task_ids: [] });
    }),
    http.post("/api/health/test-results/samples/:sampleId/results", async ({ request }) => {
      resultBodies.push((await request.json()) as { results: Record<string, unknown>[] });
      return HttpResponse.json({ sample: sample(), created_task_ids: [] });
    }),
    http.post("/api/health/test-results/samples/:sampleId/void", async ({ request, params }) => {
      sampleVoids.push({
        id: String(params.sampleId),
        body: (await request.json()) as Record<string, unknown>,
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json({ sample: sample({ voided_at: "2027-03-18T06:00:00" }), skipped_task_ids: [], created_task_ids: [] });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

async function pick(user: User, trigger: HTMLElement, name: string) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function countForm(user: User) {
  current = page({ samples: [sample()] });
  renderWithProviders(<TestResultsPage />);
  const form = await screen.findByTestId("result-form-601");
  await pick(user, within(form).getByTestId("result-601-method"), EN("labTest.method.MCMASTER"));
  await user.click(within(form).getByTestId("result-601-sedimentation"));
  return form;
}

const FIELDS = ["factor", "eggs", "strongyle", "nematodirus", "trichuris", "moniezia", "opg", "fasciola", "amphistome"] as const;
const BAD = ["40 epg", "12.5", "1,2000", "0,500", "00,123"] as const;

describe("RF-01: the count fields", () => {
  it("sends grouped counts as numbers", async () => {
    const user = userEvent.setup();
    const form = await countForm(user);
    const values: Record<(typeof FIELDS)[number], string> = {
      factor: "50",
      eggs: "24",
      strongyle: "1,200",
      nematodirus: "1,20,000",
      trichuris: "12,34,567",
      moniezia: "0",
      opg: "1,200",
      fasciola: "1,20,000",
      amphistome: "12,34,567",
    };
    for (const field of FIELDS) await user.type(within(form).getByTestId(`result-601-${field}`), values[field]);
    for (const field of FIELDS) expect(within(form).queryByTestId(`result-601-${field}-invalid`)).not.toBeInTheDocument();
    await user.click(within(form).getByTestId("result-601-save"));
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({
      test: "FEC",
      result: "POSITIVE",
      multiplication_factor: 50,
      eggs_counted: 24,
      strongyle_epg: 1200,
      nematodirus_epg: 120000,
      trichuris_epg: 1234567,
      moniezia_epg: 0,
      opg: 1200,
      sedimentation_done: true,
      fasciola_epg: 120000,
      amphistome_epg: 1234567,
    });
  });

  it("names an unreadable count under its field and holds Save, for every count", async () => {
    const user = userEvent.setup();
    const form = await countForm(user);
    const good: Record<(typeof FIELDS)[number], string> = {
      factor: "50",
      eggs: "0",
      strongyle: "0",
      nematodirus: "",
      trichuris: "",
      moniezia: "",
      opg: "",
      fasciola: "",
      amphistome: "",
    };
    for (const field of FIELDS) {
      if (good[field] !== "") await user.type(within(form).getByTestId(`result-601-${field}`), good[field]);
    }
    const save = within(form).getByTestId("result-601-save");
    expect(save).toBeEnabled();
    for (const [index, field] of FIELDS.entries()) {
      const input = within(form).getByTestId(`result-601-${field}`);
      const bad = BAD[index % BAD.length]!;
      await user.clear(input);
      await user.type(input, bad);
      expect(within(form).getByTestId(`result-601-${field}-invalid`), `${field} ${bad}`).toHaveTextContent(
        EN("labTest.page.countInvalid"),
      );
      expect(input).toHaveAttribute("aria-invalid", "true");
      expect(save, `${field} ${bad}`).toBeDisabled();
      await user.clear(input);
      if (good[field] !== "") await user.type(input, good[field]);
      expect(within(form).queryByTestId(`result-601-${field}-invalid`)).not.toBeInTheDocument();
    }
    // Every unreadable shape on one field.
    const fasciola = within(form).getByTestId("result-601-fasciola");
    for (const bad of BAD) {
      await user.clear(fasciola);
      await user.type(fasciola, bad);
      expect(save, bad).toBeDisabled();
    }
    expect(resultBodies).toHaveLength(0);
  });

  it("names it in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    current = page({ samples: [sample()] });
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    const form = await screen.findByTestId("result-form-601");
    await user.type(within(form).getByTestId("result-601-strongyle"), "40 epg");
    expect(within(form).getByTestId("result-601-strongyle-invalid")).toHaveTextContent(
      translate("te", "labTest.page.countInvalid"),
    );
  });
});

describe("RF-02: the scan's kid count and gestation day", () => {
  it("holds the ask row's scan until both read as numbers", async () => {
    const user = userEvent.setup();
    const scanAsk = ask({ kind: "PREGNANCY_SCAN", tests: ["PREGNANCY_SCAN"] });
    current = page({ title_key: "quarantine_rescan", asks: [scanAsk], open_asks: [scanAsk] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    await pick(user, screen.getByTestId("ask-scan-result-0"), EN("labTest.result.PREGNANT"));
    await pick(user, screen.getByTestId("ask-scan-route-0"), EN("labTest.route.TRANSABDOMINAL"));
    const save = screen.getByTestId("lab-results-save");
    await user.type(screen.getByTestId("ask-gestation-0"), "60 days");
    expect(screen.getByTestId("ask-gestation-0-invalid")).toHaveTextContent(EN("labTest.page.countInvalid"));
    expect(save).toBeDisabled();
    await user.clear(screen.getByTestId("ask-gestation-0"));
    await user.type(screen.getByTestId("ask-gestation-0"), "60");
    await user.type(screen.getByTestId("ask-kids-0"), "two");
    expect(screen.getByTestId("ask-kids-0-invalid")).toBeInTheDocument();
    expect(save).toBeDisabled();
    await user.clear(screen.getByTestId("ask-kids-0"));
    await user.type(screen.getByTestId("ask-kids-0"), "2");
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(sampleBodies).toHaveLength(1));
    expect((sampleBodies[0]!.rows as Record<string, unknown>[])[0]!.results).toEqual([
      { test: "PREGNANCY_SCAN", result: "PREGNANT", scan_route: "TRANSABDOMINAL", gestation_day: 60, kid_count: 2 },
    ]);
  });

  it("holds the result form's scan the same way", async () => {
    const user = userEvent.setup();
    current = page({
      title_key: "quarantine_rescan",
      samples: [sample({ id: 602, kind: "PREGNANCY_SCAN", tests_requested: ["PREGNANCY_SCAN"] })],
    });
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-602");
    await pick(user, within(form).getByTestId("result-602-result"), EN("labTest.result.PREGNANT"));
    await pick(user, within(form).getByTestId("result-602-route"), EN("labTest.route.TRANSABDOMINAL"));
    const save = within(form).getByTestId("result-602-save");
    await user.type(within(form).getByTestId("result-602-gestation"), "60 days");
    expect(within(form).getByTestId("result-602-gestation-invalid")).toBeInTheDocument();
    expect(save).toBeDisabled();
    await user.clear(within(form).getByTestId("result-602-gestation"));
    await user.type(within(form).getByTestId("result-602-gestation"), "60");
    await user.type(within(form).getByTestId("result-602-kids"), "two");
    expect(save).toBeDisabled();
    expect(resultBodies).toHaveLength(0);
  });
});

describe("RF-03: the coccidiosis rule", () => {
  it.each(["en", "te"] as const)("names the register's treatment with a positive OPG (%s)", async (language: Language) => {
    if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    current = page({
      samples: [
        sample({
          results: [
            {
              id: 71,
              sample_id: 601,
              test: "FEC",
              result: "NEGATIVE",
              resulted_on: "2027-03-20",
              strongyle_epg: 0,
              opg: 6000,
              recorded_at: "2027-03-20T05:00:00",
              can_void: false,
            },
          ],
        }),
      ],
    });
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    const card = await screen.findByTestId("sample-601");
    expect(card).toHaveTextContent(translate(language, "labTest.page.opgRule"));
    const rule = EN("labTest.page.opgRule");
    for (const words of ["toltrazuril 20 mg/kg", "amprolium 50 mg/kg", "fluids", "the same day", "whole pen", "42 days"]) {
      expect(rule, words).toContain(words);
    }
    expect(rule.toLowerCase()).not.toContain("the vet names");
  });
});

describe("RF-04: an ask's floor and the pooled window", () => {
  it("holds an ask before its first day and saves the others", async () => {
    const user = userEvent.setup();
    const early = ask({ not_before: "2027-03-20" });
    const due = ask({ animal_id: 12, tag: "B7-02" });
    current = page({ asks: [early, due], open_asks: [early, due] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    await user.type(screen.getByTestId("lab-sampled-on"), "2027-03-18");
    expect(screen.getByTestId("ask-not-before-0")).toHaveTextContent(
      EN("labTest.page.notBefore", { date: formatDate("2027-03-20") }),
    );
    expect(screen.getByTestId("ask-0")).toHaveAttribute("data-due", "false");
    expect(screen.getByTestId("ask-include-0")).toHaveAttribute("aria-disabled", "true");
    expect(screen.queryByTestId("ask-pot-0")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("lab-results-save"));
    await waitFor(() => expect(sampleBodies).toHaveLength(1));
    expect(sampleBodies[0]).toMatchObject({ task_id: 41, sampled_on: "2027-03-18" });
    expect(sampleBodies[0]!.rows).toEqual([{ animal_id: 12, kind: "FEC", tests: ["FEC"] }]);
  });

  it("offers only 'no sample today' for the pooled sample past its window", async () => {
    const user = userEvent.setup();
    const pooled = ask({
      animal_id: null,
      tag: undefined,
      kind: "FEC_POOLED",
      pool_candidates: [11, 12, 13],
      pool_tags: ["B7-01", "B7-02", "B7-03"],
      pool_size: 3,
      not_after: "2027-03-04",
    });
    current = page({ title_key: "quarantine_dung_sample", asks: [pooled], open_asks: [pooled] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    await user.type(screen.getByTestId("lab-sampled-on"), "2027-03-06");
    expect(screen.getByTestId("ask-not-after-0")).toHaveTextContent(
      EN("labTest.page.notAfter", { date: formatDate("2027-03-04") }),
    );
    expect(screen.getByTestId("ask-nosample-0")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("ask-nosample-0")).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByTestId("ask-pool-0")).not.toBeInTheDocument();
    const save = screen.getByTestId("lab-results-save");
    expect(save).toBeDisabled();
    await user.type(screen.getByTestId("ask-reason-0"), "Drenched before the dung was taken");
    await user.click(save);
    await waitFor(() => expect(sampleBodies).toHaveLength(1));
    expect(sampleBodies[0]!.rows).toEqual([
      { animal_id: null, kind: "FEC_POOLED", no_sample_reason: "Drenched before the dung was taken" },
    ]);
  });
});

describe("RF-05: voiding a sample", () => {
  it("asks a reason, posts it with an Idempotency-Key and reloads", async () => {
    const user = userEvent.setup();
    current = page({ samples: [sample({ id: 601, can_void: true }), sample({ id: 603, animal_tag: "B7-02", can_void: false })] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("sample-601");
    expect(screen.queryByTestId("sample-void-603")).not.toBeInTheDocument();
    const before = reads;
    await user.click(screen.getByTestId("sample-void-601"));
    const dialog = await screen.findByTestId("sample-void-dialog");
    const confirm = within(dialog).getByTestId("sample-void-confirm");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByTestId("sample-void-reason"), "The wrong goat's tube");
    await user.click(confirm);
    await waitFor(() => expect(sampleVoids).toHaveLength(1));
    expect(sampleVoids[0]).toMatchObject({ id: "601", body: { reason: "The wrong goat's tube" } });
    expect(sampleVoids[0]!.key).toBeTruthy();
    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith(EN("labTest.page.sampleVoidedToast")));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });
});

describe("RF-06: the keep-frozen box", () => {
  const johnes = ask({ kind: "JOHNES_FAECES", tests: ["JOHNES_PCR"] });

  it("shows for the owner", async () => {
    server.use(capabilitiesHandler({}, ALL_PERMISSIONS, true));
    current = page({ title_key: "quarantine_johnes_retest", asks: [johnes], open_asks: [johnes] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    expect(await screen.findByTestId("ask-frozen-0")).toBeInTheDocument();
  });

  it("is hidden from a vet", async () => {
    current = page({ title_key: "quarantine_johnes_retest", asks: [johnes], open_asks: [johnes] });
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    expect(screen.getByTestId("ask-pot-0")).toBeInTheDocument();
    expect(screen.queryByTestId("ask-frozen-0")).not.toBeInTheDocument();
  });
});

describe("RF-12: a positive smear's organism", () => {
  it("offers the organism and sends it", async () => {
    const user = userEvent.setup();
    current = page({
      title_key: "quarantine_blood_smear",
      samples: [sample({ id: 604, kind: "BLOOD_SMEAR", tests_requested: ["BLOOD_SMEAR"] })],
    });
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-604");
    expect(within(form).queryByTestId("result-604-organism")).not.toBeInTheDocument();
    await pick(user, within(form).getByTestId("result-604-result"), EN("labTest.result.POSITIVE"));
    await pick(user, within(form).getByTestId("result-604-organism"), EN("labTest.organism.THEILERIA"));
    await user.click(within(form).getByTestId("result-604-save"));
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({
      test: "BLOOD_SMEAR",
      result: "POSITIVE",
      smear_organism: "THEILERIA",
    });
    for (const code of ["THEILERIA", "BABESIA", "ANAPLASMA", "OTHER", "NONE"] as const) {
      expect(translate("te", `labTest.organism.${code}`)).not.toBe(EN(`labTest.organism.${code}`));
    }
  });
});
