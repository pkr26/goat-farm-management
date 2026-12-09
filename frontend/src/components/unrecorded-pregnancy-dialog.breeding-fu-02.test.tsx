/**
 * breeding-fu-02: the "record a pregnancy from an off-farm or unrecorded
 * service" dialog.
 *
 * - The sire choice that names no herd buck covers a farm buck the app has no
 *   record of (sold before go-live) as well as an off-farm one.
 * - When her expected kidding date has already passed, the preview says so:
 *   her kidding-due duty is dated on it and shows as overdue at once.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { clearIdempotencyRequestState } from "@/lib/idempotent-request";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { UnrecordedPregnancyDialog } from "./unrecorded-pregnancy-dialog";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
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

const TODAY = farmToday();

/** On the farm since before go-live: no purchase date on record. */
const HOME_DOE = {
  id: 22,
  tag_number: "F-22",
  name: null,
  age_months: 40,
  latest_weight_kg: 31,
  purchase_date: null,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  effective_dob: addDays(TODAY, -1200),
};

describe("UnrecordedPregnancyDialog (breeding-fu-02)", () => {
  beforeEach(() => {
    clearIdempotencyRequestState();
    server.use(
      http.get("/api/breeding/candidates", ({ request }) => {
        const kind = new URL(request.url).searchParams.get("kind");
        const rows = kind === "pregnancy_record" ? [HOME_DOE] : [];
        return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
      }),
    );
  });

  afterEach(() => {
    clearIdempotencyRequestState();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function renderDialog(language: "en" | "te" = "en") {
    const dialog = (
      <UnrecordedPregnancyDialog
        open
        onOpenChange={vi.fn()}
        isOwner
        prefill={null}
        onSaved={vi.fn()}
      />
    );
    if (language === "te") {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      renderWithProviders(<LanguageProvider>{dialog}</LanguageProvider>);
    } else {
      renderWithProviders(dialog);
    }
    return userEvent.setup();
  }

  async function dialogIn(language: "en" | "te" = "en") {
    return screen.findByRole("dialog", { name: translate(language, "breeding.pregnancy.title") });
  }

  function setServiceDate(dialog: HTMLElement, value: string) {
    fireEvent.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));
    fireEvent.change(within(dialog).getByTestId("pregnancy-service-date"), {
      target: { value },
    });
  }

  it("offers the no-herd-buck choice for a buck not in the app too", async () => {
    renderDialog();
    const dialog = await dialogIn();
    const option = within(dialog).getByTestId("pregnancy-sire-offfarm").closest("label");
    expect(option).toHaveTextContent("An off-farm buck, or one not in the app");
    expect(option).not.toHaveTextContent("neighbour");
  });

  it("says when her expected kidding date has already passed", async () => {
    renderDialog();
    const dialog = await dialogIn();
    // Day 160 today: her expected kidding was ten days ago.
    const estimate = addDays(TODAY, -160);
    setServiceDate(dialog, estimate);
    const preview = within(dialog).getByTestId("pregnancy-preview");
    const ekd = addDays(estimate, 150);
    expect(within(preview).getByTestId("pregnancy-ekd-passed")).toHaveTextContent(
      `Her expected kidding date (${formatDate(ekd)}) has passed; the kidding-due duty shows as overdue.`,
    );
  });

  it("says nothing of it while her expected kidding is today or ahead", async () => {
    renderDialog();
    const dialog = await dialogIn();
    setServiceDate(dialog, addDays(TODAY, -150));
    expect(within(dialog).getByTestId("pregnancy-preview")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("pregnancy-ekd-passed")).not.toBeInTheDocument();
    setServiceDate(dialog, addDays(TODAY, -60));
    expect(within(dialog).queryByTestId("pregnancy-ekd-passed")).not.toBeInTheDocument();
  });

  it("reads the choice and the passed date in Telugu", async () => {
    renderDialog("te");
    const dialog = await dialogIn("te");
    const male = translate("te", "breeding.noun.male");
    expect(within(dialog).getByTestId("pregnancy-sire-offfarm").closest("label")).toHaveTextContent(
      `బయటి ${male}, లేదా యాప్‌లో లేనిది`,
    );
    const estimate = addDays(TODAY, -170);
    setServiceDate(dialog, estimate);
    expect(within(dialog).getByTestId("pregnancy-ekd-passed")).toHaveTextContent(
      `దీని అంచనా ఈత తేదీ (${formatDate(addDays(estimate, 150), "te")}) దాటిపోయింది; ఈత పని గడువు మీరినట్టు కనిపిస్తుంది.`,
    );
  });
});
