/**
 * Independent tests for breeding-01: the "record a pregnancy from an
 * off-farm or unrecorded service" dialog, rendered on its own.
 *
 * Aimed at what the page-level suite leaves open: the manager's boundary on
 * the purchase day itself (a service on the day she was bought is the
 * owner's call), the herd-buck picker asked for bucks as of the estimated
 * date, switching back from a herd buck to an off-farm one (no buck_id may
 * leak into the request), a refused save that keeps the dialog and the
 * typed facts, and the Telugu owner-only notice and preview.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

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
/** Bought at the Nizamabad shandy thirty days ago, still in quarantine. */
const BOUGHT = addDays(TODAY, -30);
const ARRIVAL = {
  id: 21,
  tag_number: "D-21",
  name: null,
  age_months: 24,
  latest_weight_kg: 27,
  purchase_date: BOUGHT,
  current_bucket: "QUARANTINE",
};
/** On the farm for years: no purchase date on record. */
const HOME_DOE = {
  id: 22,
  tag_number: "F-22",
  name: null,
  age_months: 40,
  latest_weight_kg: 31,
  purchase_date: null,
  current_bucket: "FOUNDATION",
};
const HERD_BUCK = { id: 40, tag_number: "B-40", name: null, age_months: 36, latest_weight_kg: 42 };

type User = ReturnType<typeof userEvent.setup>;

describe("UnrecordedPregnancyDialog (breeding-01, independent)", () => {
  let posts: Record<string, unknown>[];
  let buckAsOf: (string | null)[];
  let postStatus: number;

  beforeEach(() => {
    posts = [];
    buckAsOf = [];
    postStatus = 201;
    server.use(
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        const kind = params.get("kind");
        // breeding-fu-01: the herd-sire picker asks for every male in the
        // herd on the estimate (kind=herd_sire_of_record).
        if (kind === "herd_sire_of_record") buckAsOf.push(params.get("as_of"));
        const rows =
          kind === "pregnancy_record"
            ? [ARRIVAL, HOME_DOE]
            : kind === "herd_sire_of_record"
              ? [HERD_BUCK]
              : [];
        return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        if (postStatus !== 201) {
          return HttpResponse.json(
            { detail: "D-21 already has an unresolved breeding/pregnancy" },
            { status: postStatus },
          );
        }
        return HttpResponse.json({ id: 501 }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function renderDialog(isOwner: boolean, language: "en" | "te" = "en") {
    const onSaved = vi.fn();
    const onOpenChange = vi.fn();
    const dialog = (
      <UnrecordedPregnancyDialog
        open
        onOpenChange={onOpenChange}
        isOwner={isOwner}
        prefill={null}
        onSaved={onSaved}
      />
    );
    if (language === "te") {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      renderWithProviders(<LanguageProvider>{dialog}</LanguageProvider>);
    } else {
      renderWithProviders(dialog);
    }
    return { onSaved, onOpenChange, user: userEvent.setup() };
  }

  async function dialogIn(language: "en" | "te" = "en") {
    return screen.findByRole("dialog", { name: translate(language, "breeding.pregnancy.title") });
  }

  async function pickDoe(user: User, dialog: HTMLElement, tag: RegExp, label = "Doe *") {
    await user.click(within(dialog).getByRole("button", { name: label }));
    await user.click(await screen.findByRole("option", { name: tag }));
  }

  function set(dialog: HTMLElement, testId: string, value: string) {
    fireEvent.change(within(dialog).getByTestId(testId), { target: { value } });
  }

  it("leaves a service on the purchase day itself to the owner", async () => {
    const { user } = renderDialog(false);
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /D-21/);
    await user.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));

    // Served the day she was bought: the farm's own buck could have done it.
    set(dialog, "pregnancy-service-date", BOUGHT);
    expect(await within(dialog).findByTestId("pregnancy-owner-only")).toHaveTextContent(
      translate("en", "breeding.pregnancy.ownerOnly"),
    );
    expect(within(dialog).getByTestId("pregnancy-submit")).toBeDisabled();

    // The day before: she arrived carrying. The manager may record it, and
    // the request names no herd buck.
    set(dialog, "pregnancy-service-date", addDays(BOUGHT, -1));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("pregnancy-owner-only")).not.toBeInTheDocument(),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      doe_id: 21,
      estimated_service_date: addDays(BOUGHT, -1),
      confirmed_on: TODAY,
    });
  });

  it("asks for herd bucks as of the estimate and drops the buck when switched back", async () => {
    const { user, onSaved } = renderDialog(true);
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /F-22/);
    set(dialog, "pregnancy-months", "3");
    const estimate = addDays(TODAY, -91);

    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: "Herd buck *" }));
    await user.click(await screen.findByRole("option", { name: /B-40/ }));
    expect(buckAsOf.length).toBeGreaterThan(0);
    expect(buckAsOf.every((value) => value === estimate)).toBe(true);

    // The owner changes her mind: the seller's buck after all.
    await user.click(within(dialog).getByTestId("pregnancy-sire-offfarm"));
    set(dialog, "pregnancy-sire-note", "  Neighbour's white buck  ");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      doe_id: 22,
      estimated_service_date: estimate,
      confirmed_on: TODAY,
      external_sire_note: "Neighbour's white buck",
    });
    expect(posts[0]).not.toHaveProperty("buck_id");
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });

  it("keeps the dialog and what was typed when the farm refuses the record", async () => {
    postStatus = 409;
    const { user, onSaved, onOpenChange } = renderDialog(true);
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /D-21/);
    set(dialog, "pregnancy-confirmed-on", BOUGHT);
    set(dialog, "pregnancy-months", "2");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(
      await within(dialog).findByText("D-21 already has an unresolved breeding/pregnancy"),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(within(dialog).getByTestId("pregnancy-submit")).toHaveTextContent(
      translate("en", "breeding.pregnancy.retry"),
    );
    expect(within(dialog).getByTestId("pregnancy-months")).toHaveValue(2);
  });

  it("speaks Telugu for the manager's notice and the preview", async () => {
    const { user } = renderDialog(false, "te");
    const dialog = await dialogIn("te");
    const doeLabel = translate("te", "breeding.pregnancy.doeLabel", {
      noun: translate("te", "breeding.noun.femaleCap"),
    });
    await pickDoe(user, dialog, /F-22/, doeLabel);
    set(dialog, "pregnancy-months", "2");
    expect(await within(dialog).findByTestId("pregnancy-owner-only")).toHaveTextContent(
      translate("te", "breeding.pregnancy.ownerOnly"),
    );
    const estimate = addDays(TODAY, -61);
    expect(within(dialog).getByTestId("pregnancy-estimate")).toHaveTextContent(
      translate("te", "breeding.pregnancy.preview.estimate", {
        date: formatDate(estimate, "te"),
      }),
    );
    expect(within(dialog).getByTestId("pregnancy-gestation-day")).toHaveTextContent(
      translate("te", "breeding.pregnancy.preview.gestationDay", { day: 61 }),
    );
    expect(translate("te", "breeding.pregnancy.ownerOnly")).not.toBe(
      translate("en", "breeding.pregnancy.ownerOnly"),
    );
  });

  it.each(["en", "te"] as const)(
    "names each impossible date in %s and never posts it (round 3)",
    async (language) => {
      const { user } = renderDialog(true, language);
      const dialog = await dialogIn(language);
      const doeLabel = translate(language, "breeding.pregnancy.doeLabel", {
        noun: translate(language, "breeding.noun.femaleCap"),
      });
      await pickDoe(user, dialog, /D-21/, doeLabel);
      await user.click(within(dialog).getByTestId("pregnancy-mode-expectedKidding"));

      // A kidding expected 60 days ago puts the service 210 days back:
      // longer than any goat pregnancy.
      set(dialog, "pregnancy-expected-kidding", addDays(TODAY, -60));
      expect(await within(dialog).findByTestId("pregnancy-estimate-error")).toHaveTextContent(
        translate(language, "breeding.pregnancy.validation.tooLongAgo", { days: 200 }),
      );
      expect(within(dialog).queryByTestId("pregnancy-preview")).not.toBeInTheDocument();

      // A kidding expected 200 days ahead puts the service after the
      // confirmation (today).
      set(dialog, "pregnancy-expected-kidding", addDays(TODAY, 200));
      expect(await within(dialog).findByTestId("pregnancy-estimate-error")).toHaveTextContent(
        translate(language, "breeding.pregnancy.validation.afterConfirmation"),
      );

      // A sensible estimate, but confirmed the day before she was bought.
      set(dialog, "pregnancy-expected-kidding", addDays(TODAY, 60));
      set(dialog, "pregnancy-confirmed-on", addDays(BOUGHT, -1));
      await user.click(within(dialog).getByTestId("pregnancy-submit"));
      expect(
        await within(dialog).findByText(
          translate(language, "breeding.pregnancy.validation.confirmedBeforePurchase", {
            date: formatDate(BOUGHT, language),
          }),
        ),
      ).toBeInTheDocument();
      expect(within(dialog).queryByTestId("pregnancy-preview")).not.toBeInTheDocument();
      expect(posts).toHaveLength(0);
    },
  );
});
