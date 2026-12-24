/**
 * medicine-fu-01 (F16): voiding a pen tick treatment says, before and after,
 * that its tick check is voided, its duties skipped and the farm's tick drug
 * moves back; voiding a record given without its prescription says the vet's
 * review is skipped. In English and in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut, HealthEventVoidOut, HealthEventVoidPreviewOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LanguageProvider, translate } from "@/lib/i18n";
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

function record(): HealthEventOut {
  return {
    id: 21, animal_id: 3, purchase_batch_id: null, date: today, type: "TREATMENT",
    product_name: "Butox", disease_target: null, dose: null, route: "TOPICAL",
    vet_name: null, cost: null, next_due_date: null, schedule_template_name: null,
    next_due_authority: null, product_lot: null, product_manufactured_on: null,
    product_expires_on: null, vaccine_valid_until: null, certificate_number: null,
    official_tag_number: null, administered_by: null, withdrawal_until: null,
    suspected_scheduled_disease: false, authority_notified_at: null, isolation_started_at: null,
    notes: null, created_at: new Date().toISOString().replace("Z", ""), animal_tag: "T-3",
    created_by_id: 1, voided_at: null, void_reason: null, voided_by_id: null, entry_id: 21,
  };
}

const OUTCOME: Pick<
  HealthEventVoidPreviewOut,
  "tick_checks_voided" | "tick_duties_closed" | "prescription_reviews_closed" | "tick_drug_before" | "tick_drug_after"
> = {
  tick_checks_voided: [4],
  tick_duties_closed: [31, 32],
  prescription_reviews_closed: [40],
  tick_drug_before: "AMITRAZ",
  tick_drug_after: "PYRETHROID",
};

beforeEach(() => {
  const preview: HealthEventVoidPreviewOut = {
    scope: "event", target_count: 1, entry_live_count: 1, withdrawal_until: null,
    catch_ups: [], unasked: [], unasked_without_ask_again: [], vet_checks_closed: [],
    restriction_kept_animal_ids: [], ledger_adjusted: false, ...OUTCOME,
  };
  const result: HealthEventVoidOut = {
    voided: [{ ...record(), voided_at: "2027-04-10T05:00:00", void_reason: "Wrong pen" }],
    catch_up_task_id: null, catch_ups: [], unasked: [], vet_checks_closed: [],
    restriction_kept_animal_ids: [], ledger_adjusted: false, ...OUTCOME,
  };
  server.use(
    http.post("/api/health/events/:eventId/void-preview", () => HttpResponse.json(preview)),
    http.post("/api/health/events/:eventId/void", () => HttpResponse.json(result)),
  );
});

function expectLines(scope: HTMLElement, language: "en" | "te") {
  const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate(language, key, vars);
  expect(within(scope).getByTestId("health-void-tick-checks")).toHaveTextContent(t("health.void.tickChecksVoided", { count: 1 }));
  expect(within(scope).getByTestId("health-void-tick-duties")).toHaveTextContent(t("health.void.tickDutiesClosed", { count: 2 }));
  expect(within(scope).getByTestId("health-void-tick-drug")).toHaveTextContent(
    t("health.void.tickDrug", { before: t("tickCheck.drug.AMITRAZ"), after: t("tickCheck.drug.PYRETHROID") }),
  );
  expect(within(scope).getByTestId("health-void-prescription-reviews")).toHaveTextContent(
    t("health.void.prescriptionReviewsClosed"),
  );
}

describe("F16: the void's tick and prescription lines", () => {
  it("previews and reports each line in English", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthEventVoidDialog event={record()} tag="T-3" onClose={vi.fn()} />);
    const preview = await screen.findByTestId("health-void-preview");
    expectLines(preview, "en");
    await user.type(screen.getByTestId("health-void-reason"), "Wrong pen");
    await user.click(screen.getByTestId("health-void-submit"));
    const result = await screen.findByTestId("health-void-result");
    expectLines(result, "en");
  });

  it("previews each line in Telugu", async () => {
    renderWithProviders(
      <LanguageProvider initialLanguage="te">
        <HealthEventVoidDialog event={record()} tag="T-3" onClose={vi.fn()} />
      </LanguageProvider>,
    );
    const preview = await screen.findByTestId("health-void-preview");
    await waitFor(() => expectLines(preview, "te"));
  });
});
