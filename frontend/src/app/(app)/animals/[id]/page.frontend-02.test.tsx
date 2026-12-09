/**
 * frontend-02 (UI-025): the Change status (Record sale) and Move dialogs show
 * the server's refusal in the dialog, as an alert, in the active language.
 *
 * A sale blocked by a medicine withdrawal used to toast "This action no longer
 * matches the current state — refresh and try again" and vanish: the owner
 * retried a sale that could never succeed and never learned the date. The
 * refusal now carries a reason code with its parameters, and the dialog that
 * was refused keeps the sentence next to the form (WCAG 2.2 SC 3.3.1, 3.3.3).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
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

const UNTIL = "2026-12-15";
const WITHDRAWAL_BODY = {
  detail: `Sale/cull is blocked by medicine withdrawal through ${UNTIL}`,
  code: "LIFECYCLE_CONFLICT",
  reason: "WITHDRAWAL",
  params: { until: UNTIL },
};
const ILLEGAL_MOVE_BODY = {
  detail:
    "Illegal lifecycle transition FOUNDATION → DELIVERY; use the required breeding, health, kidding or quarantine workflow",
  code: "LIFECYCLE_CONFLICT",
  reason: "ILLEGAL_MOVE",
  params: { from: "FOUNDATION", to: "DELIVERY", allowed: ["BREEDING"] },
};

let statusPosts = 0;

beforeEach(() => {
  statusPosts = 0;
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
    http.post("/api/animals/1/status", () => {
      statusPosts += 1;
      return HttpResponse.json(WITHDRAWAL_BODY, { status: 409 });
    }),
    http.post("/api/animals/1/move", () => HttpResponse.json(ILLEGAL_MOVE_BODY, { status: 409 })),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type Language = "en" | "te";

async function renderIn(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <AnimalProfilePage />
    </LanguageProvider>,
  );
  await screen.findByRole("heading", { level: 1, name: /G-001/ });
  return user;
}

async function openDialog(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByRole("button", { name }));
  return await screen.findByRole("dialog");
}

describe.each(["en", "te"] as const)("refusals in the dialog (%s)", (language) => {
  it("a sale inside withdrawal shows the reason and the date in the dialog, not a toast", async () => {
    const user = await renderIn(language);
    const dialog = await openDialog(user, translate(language, "animalDetail.actions.changeStatus"));
    await user.click(
      within(dialog).getByRole("button", { name: translate(language, "animalDetail.statusDialog.confirm") }),
    );

    const expected = translate(language, "serverErrors.withdrawal", {
      until: formatDate(UNTIL, language),
    });
    const alert = await within(dialog).findByTestId("status-server-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(expected);
    expect(alert).not.toHaveTextContent(translate(language, "serverErrors.lifecycleConflict"));
    expect(alert).not.toHaveTextContent(/Sale\/cull|2026-12-15/);
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(statusPosts).toBe(1);
  });

  it("an illegal move names the pens and the allowed one in the dialog", async () => {
    const user = await renderIn(language);
    const dialog = await openDialog(user, translate(language, "animalDetail.actions.moveBucket"));
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(
      await screen.findByRole("option", { name: enumLabel("bucket", "DELIVERY", language) }),
    );
    await user.click(
      within(dialog).getByRole("button", { name: translate(language, "animalDetail.moveDialog.submit") }),
    );

    const alert = await within(dialog).findByTestId("move-server-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(
      translate(language, "serverErrors.illegalMove", {
        from: enumLabel("bucket", "FOUNDATION", language),
        to: enumLabel("bucket", "DELIVERY", language),
        allowed: enumLabel("bucket", "BREEDING", language),
      }),
    );
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("the dialog's refusal does not outlive the dialog", () => {
  it("is cleared when the dialog closes and opens again", async () => {
    const user = await renderIn("en");
    let dialog = await openDialog(user, "Change status");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await within(dialog).findByTestId("status-server-error");

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    dialog = await openDialog(user, "Change status");
    expect(within(dialog).queryByTestId("status-server-error")).not.toBeInTheDocument();
  });

  it("a dropped connection still says so in a toast", async () => {
    server.use(http.post("/api/animals/1/status", () => HttpResponse.error()));
    const user = await renderIn("en");
    const dialog = await openDialog(user, "Change status");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Something went wrong"));
    expect(within(dialog).queryByTestId("status-server-error")).not.toBeInTheDocument();
  });
});
