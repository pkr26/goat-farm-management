/**
 * quarantine-v2 round B, repair 4 (R57, R58 (3)): the quarantine shed's skin
 * treatment lists every goat in the shed, whichever batch the duty is booked
 * under, and holds every batch's release. The server lists it on each of
 * their pages: this batch's page shows it with the number of the batch whose
 * duty it is, its late-pregnancy rule, and the link to record it.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BatchPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({ batchId: "7" }),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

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
      samples: [],
      bars: [],
      investigation: null,
    },
  ],
  inspections: [],
  pooled_samples: [],
  steps: [
    {
      id: 91,
      title_key: "quarantine_skin_repeat",
      title: "[Batch #3] the payload's title",
      category: "QUARANTINE",
      status: "PENDING",
      due_date: "2027-03-16",
      title_args: { batch_id: 3, day: 16, due_date: "2027-03-16", sources: ["step:90"] },
      animal_ids: [],
      action_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE",
    },
  ],
};

beforeEach(() => {
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(BATCH)),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("repair 4: the shed's treatment on every batch's page", () => {
  it.each<Language>(["en", "te"])("names the batch whose duty it is, and opens its form (%s)", async (language) => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
    renderWithProviders(
      <LanguageProvider>
        <BatchPage />
      </LanguageProvider>,
    );
    const row = await screen.findByTestId("quarantine-step-91");
    expect(row).toHaveTextContent(
      translate(language, "tasks.batchDutyTitle", {
        batch_id: 3,
        title: translate(language, "taskGen.quarantine_skin_repeat"),
      }),
    );
    expect(screen.getByRole("link", { name: translate(language, "quarantine.batch.open") })).toHaveAttribute(
      "href",
      expect.stringContaining("bucket=QUARANTINE"),
    );
  });
});
