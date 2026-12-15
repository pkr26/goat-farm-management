/**
 * platform-01, independent tester: a weight refused by the write limit.
 *
 * The finding's own path: an owner works through the monthly weighing round
 * on the animal pages, one keyed weight POST per goat. The server used to
 * refuse the 1,000th weight of the week (and every save after it) with 409
 * STANDING_QUOTA_CONFLICT, which read "A limit for this farm is full —
 * finish or clear existing items first". It now refuses only past the
 * hourly write limit, with 429 RATE_LIMITED, reason TOO_MANY_SAVES,
 * params.minutes and Retry-After, and the refused save did not run.
 *
 * On the page, in English and Telugu:
 * - the toast says the weight was not saved and how many minutes to wait
 *   (singular for one minute), never the old farm-full advice;
 * - the dialog stays open with the typed weight, so nothing is retyped;
 * - the retry sends the same weight under the same Idempotency-Key (a key
 *   whose claim the server discarded), and saves once.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "1" }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

type Language = "en" | "te";

const ANIMAL = {
  id: 1,
  tag_number: "G-001",
  name: "Lakshmi",
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2025-05-10",
  estimated_dob: null,
  birth_type: "TWIN",
  source: "BORN",
  dam_id: null,
  sire_id: null,
  birth_weight: 2.4,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  sale_price_per_kg: null,
  purchase_date: null,
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  movement_restricted: false,
  restriction_reason: null,
  suspected_scheduled_disease: false,
  suspected_disease: null,
  authority_notified_at: null,
  restriction_cleared_at: null,
  restriction_cleared_by_id: null,
  restriction_clearance_reference: null,
  restriction_version: 0,
  mortality_cause: null,
  mortality_cause_code: null,
  disposal_method: null,
  necropsy_done: false,
  necropsy_findings: null,
  mortality_reported_at: null,
  notes: null,
  created_at: "2026-01-01T05:30:00Z",
  age_months: 19,
  latest_weight_kg: 32.5,
  days_in_current_bucket: 12,
};

const PROFILE = {
  animal: ANIMAL,
  kids: [],
  kids_total: 0,
  kids_offset: 0,
  weights: [],
  weights_total: 0,
  weights_offset: 0,
  moves: [],
  moves_total: 0,
  moves_offset: 0,
  health_events: [],
  health_events_total: 0,
  health_events_offset: 0,
  breedings: [],
  breedings_total: 0,
  breedings_offset: 0,
  history_limit: 25,
};

const DETAIL =
  "This account made more than 2000 protected saves on this farm in the last hour; " +
  "nothing was saved — retry in 12 minutes";

type Posted = { key: string | null; body: unknown };

function weighing(refusals: Array<{ minutes: number; retryAfter: string }>): Posted[] {
  const posted: Posted[] = [];
  server.use(
    http.post("/api/animals/1/weight", async ({ request }) => {
      posted.push({ key: request.headers.get("Idempotency-Key"), body: await request.json() });
      const refusal = refusals[posted.length - 1];
      if (refusal !== undefined) {
        return HttpResponse.json(
          {
            detail: DETAIL,
            code: "RATE_LIMITED",
            reason: "TOO_MANY_SAVES",
            params: { minutes: refusal.minutes },
          },
          { status: 429, headers: { "Retry-After": refusal.retryAfter } },
        );
      }
      return HttpResponse.json(
        { id: 99, date: "2026-12-12", weight_kg: 30, bcs: null, notes: null },
        { status: 201 },
      );
    }),
  );
  return posted;
}

beforeEach(() => {
  vi.clearAllMocks();
  server.use(
    http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
    http.get("/api/health/restrictions/1", () =>
      HttpResponse.json({
        animal_id: 1,
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: 25,
        offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openWeightDialog(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <AnimalProfilePage />
    </LanguageProvider>,
  );
  await screen.findByRole("heading", { level: 1, name: /G-001/ });
  await user.click(
    await screen.findByRole("button", {
      name: translate(language, "animalDetail.actions.recordWeight"),
    }),
  );
  const dialog = await screen.findByRole("dialog");
  const weight = within(dialog).getByLabelText(
    translate(language, "animalDetail.weightDialog.weightLabel"),
  );
  fireEvent.change(weight, { target: { value: "30" } });
  const save = within(dialog).getByRole("button", { name: translate(language, "common.save") });
  return { user, dialog, weight, save };
}

describe.each(["en", "te"] as const)("a weight refused by the write limit (%s)", (language) => {
  it("names the wait, keeps the typed weight, and the retry saves it once under the same key", async () => {
    const posted = weighing([{ minutes: 12, retryAfter: "690" }]);
    const { user, dialog, weight, save } = await openWeightDialog(language);

    await user.click(save);
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const shown = vi.mocked(toast.error).mock.calls[0]?.[0];
    expect(shown).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 12 }));
    expect(shown).not.toBe(translate(language, "serverErrors.quotaExceeded"));
    expect(shown).not.toBe(DETAIL);
    expect(shown).not.toMatch(/[{}]/);
    expect(toast.success).not.toHaveBeenCalled();
    // Still open, with the weight the owner typed.
    expect(dialog).toBeInTheDocument();
    expect(weight).toHaveValue(30);

    await user.click(save);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        translate(language, "animalDetail.toast.weightRecorded"),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(posted).toHaveLength(2);
    expect(posted[0]?.key).toEqual(expect.any(String));
    expect(posted[1]?.key).toBe(posted[0]?.key);
    expect(posted[1]?.body).toEqual(posted[0]?.body);
    expect(posted[0]?.body).toMatchObject({ weight_kg: 30 });
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it("a one-minute wait reads in the singular", async () => {
    weighing([{ minutes: 1, retryAfter: "30" }]);
    const { user, save } = await openWeightDialog(language);

    await user.click(save);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(translate(language, "serverErrors.tooManySaves_one")),
    );
    const shown = vi.mocked(toast.error).mock.calls[0]?.[0];
    expect(shown).toContain(language === "en" ? "1 minute," : "1 నిమిషం ఆగి");
    expect(shown).not.toContain(language === "en" ? "1 minutes" : "1 నిమిషాలు");
  });
});
