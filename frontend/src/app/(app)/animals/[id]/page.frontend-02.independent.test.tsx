/**
 * frontend-02, independent tester: the animal page's Change status (Record
 * sale) and Move dialogs keep the server's refusal in the dialog.
 *
 * The implementer's suite shows a withdrawal sale and an illegal move. These
 * cases aim at the rest of the spec and at the paths around it:
 * - a movement hold and a batchless quarantine sale in the status dialog, a
 *   batch quarantine and a missing pregnancy in the move dialog (en and te);
 * - a reason the client does not know shows the family sentence, inline;
 * - a refusal followed by a successful retry closes the dialog cleanly;
 * - a refusal landing after the dialog was dismissed still reaches the user
 *   (a toast), never vanishing into a closed dialog.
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

type Language = "en" | "te";

function animal(bucket: string, status = "ACTIVE") {
  return {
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
    current_bucket: bucket,
    status,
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
}

function profile(bucket: string) {
  return {
    animal: animal(bucket),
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
}

const RELEASE = "2027-01-14";
const UNTIL = "2026-12-15";

function conflict(body: Record<string, unknown>) {
  return HttpResponse.json({ code: "LIFECYCLE_CONFLICT", ...body }, { status: 409 });
}

function useProfile(bucket: string) {
  server.use(http.get("/api/animals/1", () => HttpResponse.json(profile(bucket))));
}

beforeEach(() => {
  vi.clearAllMocks();
  useProfile("FOUNDATION");
  server.use(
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

async function confirmStatus(user: ReturnType<typeof userEvent.setup>, language: Language) {
  const dialog = await openDialog(user, translate(language, "animalDetail.actions.changeStatus"));
  await user.click(
    within(dialog).getByRole("button", {
      name: translate(language, "animalDetail.statusDialog.confirm"),
    }),
  );
  return dialog;
}

async function submitMove(
  user: ReturnType<typeof userEvent.setup>,
  language: Language,
  to: string,
) {
  const dialog = await openDialog(user, translate(language, "animalDetail.actions.moveBucket"));
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: enumLabel("bucket", to, language) }));
  await user.click(
    within(dialog).getByRole("button", { name: translate(language, "animalDetail.moveDialog.submit") }),
  );
  return dialog;
}

describe.each(["en", "te"] as const)("status dialog refusals in place (%s)", (language) => {
  it("a movement hold says to record a health clearance, in the dialog", async () => {
    server.use(
      http.post("/api/animals/1/status", () =>
        conflict({
          detail:
            "Sale/cull is blocked by an active movement restriction; record an authorised health clearance first",
          reason: "MOVEMENT_RESTRICTED",
        }),
      ),
    );
    const user = await renderIn(language);
    const dialog = await confirmStatus(user, language);

    const alert = await within(dialog).findByTestId("status-server-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(translate(language, "serverErrors.movementRestricted"));
    expect(alert).not.toHaveTextContent(/Sale\/cull|authorised/);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("a batchless quarantine goat's sale says to move it out of quarantine first", async () => {
    useProfile("QUARANTINE");
    server.use(
      http.post("/api/animals/1/status", () =>
        conflict({
          detail:
            "G-001 is still in the 45-day quarantine protocol — complete or skip the protocol before selling",
          reason: "IN_QUARANTINE",
        }),
      ),
    );
    const user = await renderIn(language);
    const dialog = await confirmStatus(user, language);

    const alert = await within(dialog).findByTestId("status-server-error");
    expect(alert).toHaveTextContent(translate(language, "serverErrors.inQuarantinePen"));
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe.each(["en", "te"] as const)("move dialog refusals in place (%s)", (language) => {
  it("a batch quarantine goat names its release day through the farm date formatter", async () => {
    useProfile("QUARANTINE");
    server.use(
      http.post("/api/animals/1/move", () =>
        conflict({
          detail:
            "Purchased quarantine animals must leave quarantine through the guarded batch task",
          reason: "IN_QUARANTINE",
          params: { release_date: RELEASE },
        }),
      ),
    );
    const user = await renderIn(language);
    const dialog = await submitMove(user, language, "FOUNDATION");

    const alert = await within(dialog).findByTestId("move-server-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(
      translate(language, "serverErrors.inQuarantine", {
        release_date: formatDate(RELEASE, language),
      }),
    );
    expect(alert).not.toHaveTextContent(RELEASE);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("a pregnancy-pen move without a pregnancy says the doe has none", async () => {
    useProfile("PREGNANCY_EARLY");
    server.use(
      http.post("/api/animals/1/move", () =>
        conflict({ detail: "Pregnancy movement requires a live pregnancy", reason: "NOT_PREGNANT" }),
      ),
    );
    const user = await renderIn(language);
    const dialog = await submitMove(user, language, "PREGNANCY_LATE");

    const alert = await within(dialog).findByTestId("move-server-error");
    expect(alert).toHaveTextContent(translate(language, "serverErrors.notPregnant"));
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("around the inline refusal", () => {
  it("a reason the client does not know shows the family sentence in the dialog", async () => {
    server.use(
      http.post("/api/animals/1/move", () =>
        conflict({ detail: "Close kin cannot be paired", reason: "CLOSE_KIN", params: { tag: "G-9" } }),
      ),
    );
    const user = await renderIn("en");
    const dialog = await submitMove(user, "en", "BREEDING");

    const alert = await within(dialog).findByTestId("move-server-error");
    expect(alert).toHaveTextContent(translate("en", "serverErrors.lifecycleConflict"));
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("a refused sale followed by a successful one closes the dialog with no alert left", async () => {
    let posts = 0;
    server.use(
      http.post("/api/animals/1/status", () => {
        posts += 1;
        if (posts === 1) {
          return conflict({
            detail: `Sale/cull is blocked by medicine withdrawal through ${UNTIL}`,
            reason: "WITHDRAWAL",
            params: { until: UNTIL },
          });
        }
        return HttpResponse.json(animal("FOUNDATION", "SOLD"));
      }),
    );
    const user = await renderIn("en");
    const dialog = await confirmStatus(user, "en");
    await within(dialog).findByTestId("status-server-error");

    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(posts).toBe(2);
    expect(screen.queryByTestId("status-server-error")).not.toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("a refusal that lands after the dialog was dismissed still says why, in a toast", async () => {
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/animals/1/status", async () => {
        await gate;
        return conflict({
          detail: `Sale/cull is blocked by medicine withdrawal through ${UNTIL}`,
          reason: "WITHDRAWAL",
          params: { until: UNTIL },
        });
      }),
    );
    const user = await renderIn("en");
    await confirmStatus(user, "en");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    release?.();

    const expected = translate("en", "serverErrors.withdrawal", { until: formatDate(UNTIL, "en") });
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expected));
  });
});
