/**
 * breeding-fu-01, independent tests (tester, round 1) for the "record a
 * pregnancy from an off-farm or unrecorded service" dialog.
 *
 * The implementer's tests drive the dialog in English with a months estimate
 * on the suite's real day. These pin the farm clock and use an exact service
 * date, and cover what they leave out:
 * - the herd-sire picker in Telugu (its title, a buck still in the herd and
 *   one who died, each with his own suffix);
 * - a buck born on or after a moved estimate is named inline and nothing is
 *   posted; a buck of unknown age never is;
 * - the young-doe check on its 5-month boundary, for a doe of unknown age,
 *   in Telugu, and for a manager;
 * - the server's not-in-the-herd refusal for a tag the client never saw
 *   (a stale list).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { clearIdempotencyRequestState } from "@/lib/idempotent-request";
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

/** Noon on 8 December 2026 at the farm (IST). */
const NOON = new Date("2026-12-08T06:30:00.000Z");
const TODAY = "2026-12-08";
/** The exact service date the owner types: day 98 today. */
const ESTIMATE = "2026-09-01";

type Language = "en" | "te";

function doe(id: number, tag: string, effectiveDob: string | null) {
  return {
    id,
    tag_number: tag,
    name: null,
    age_months: null,
    latest_weight_kg: null,
    purchase_date: null,
    current_bucket: "FEMALE_KIDS",
    status: "ACTIVE",
    effective_dob: effectiveDob,
  };
}

/** Exactly 5 months old on the estimate: no check. */
const FIVE_MONTHS = doe(31, "FK-31", "2026-04-01");
/** One day short of 5 months on the estimate: 4 whole months. */
const FOUR_MONTHS = doe(32, "FK-32", "2026-04-02");
/** Onboarded with no birth date at all. */
const UNKNOWN_AGE = doe(33, "F-33", null);

const HERD_BUCK = {
  id: 40,
  tag_number: "B-40",
  name: "Nawab",
  age_months: 30,
  latest_weight_kg: null,
  cull_candidate: false,
  departed_on: null,
  purchase_date: null,
  current_bucket: "MALE_KIDS",
  status: "ACTIVE",
  effective_dob: "2024-03-01",
};
const DIED_ON = "2026-10-15";
const DEAD_BUCK = {
  id: 41,
  tag_number: "B-41",
  name: null,
  age_months: 48,
  latest_weight_kg: 40,
  cull_candidate: false,
  departed_on: DIED_ON,
  purchase_date: null,
  current_bucket: "BREEDING",
  status: "DEAD",
  effective_dob: "2022-08-10",
};
/** A young male born 20 August 2026: he cannot have served on or before it. */
const YOUNG_MALE = {
  id: 42,
  tag_number: "MK-42",
  name: null,
  age_months: 0,
  latest_weight_kg: null,
  cull_candidate: false,
  departed_on: null,
  purchase_date: null,
  current_bucket: "MALE_KIDS",
  status: "ACTIVE",
  effective_dob: "2026-08-20",
};
/** Onboarded with no birth date: never refused on age. */
const AGELESS_BUCK = { ...HERD_BUCK, id: 43, tag_number: "B-43", name: null, effective_dob: null };

describe("UnrecordedPregnancyDialog (breeding-fu-01, independent)", () => {
  let posts: Record<string, unknown>[];
  let sireAsOf: (string | null)[];
  let respond: () => Response;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOON);
    clearIdempotencyRequestState();
    posts = [];
    sireAsOf = [];
    respond = () => HttpResponse.json({ id: 701 }, { status: 201 });
    server.use(
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        const kind = params.get("kind");
        if (kind === "herd_sire_of_record") sireAsOf.push(params.get("as_of"));
        const rows =
          kind === "pregnancy_record"
            ? [FIVE_MONTHS, FOUR_MONTHS, UNKNOWN_AGE]
            : kind === "herd_sire_of_record"
              ? [HERD_BUCK, DEAD_BUCK, YOUNG_MALE, AGELESS_BUCK]
              : [];
        return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        posts.push((await request.json()) as Record<string, unknown>);
        return respond();
      }),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    clearIdempotencyRequestState();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function renderDialog(language: Language = "en", isOwner = true) {
    const onSaved = vi.fn();
    const dialog = (
      <UnrecordedPregnancyDialog
        open
        onOpenChange={vi.fn()}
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
    return { onSaved, user: userEvent.setup() };
  }

  async function openDialog(language: Language = "en", isOwner = true) {
    const rendered = renderDialog(language, isOwner);
    const dialog = await screen.findByRole("dialog", {
      name: translate(language, "breeding.pregnancy.title"),
    });
    return { ...rendered, dialog };
  }

  function doeButtonName(language: Language) {
    return translate(language, "breeding.pregnancy.doeLabel", {
      noun: translate(language, "breeding.noun.femaleCap"),
    });
  }

  function buckButtonName(language: Language) {
    return translate(language, "breeding.pregnancy.buckLabel", {
      noun: translate(language, "breeding.noun.male"),
    });
  }

  async function pickDoe(
    user: ReturnType<typeof userEvent.setup>,
    dialog: HTMLElement,
    tag: RegExp,
    language: Language = "en",
  ) {
    await user.click(within(dialog).getByRole("button", { name: doeButtonName(language) }));
    await user.click(await screen.findByRole("option", { name: tag }));
  }

  async function serviceDate(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, iso: string) {
    await user.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));
    fireEvent.change(within(dialog).getByTestId("pregnancy-service-date"), {
      target: { value: iso },
    });
  }

  function moveEstimate(dialog: HTMLElement, iso: string) {
    fireEvent.change(within(dialog).getByTestId("pregnancy-service-date"), {
      target: { value: iso },
    });
  }

  it("shows the herd-sire picker in Telugu: its title, a buck in the herd and one who died", async () => {
    const { user, dialog } = await openDialog("te");
    await pickDoe(user, dialog, /F-33/, "te");
    await serviceDate(user, dialog, ESTIMATE);
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: buckButtonName("te") }));

    const picker = await screen.findByRole("dialog", {
      name: translate("te", "breeding.pregnancy.herdSireTitle", {
        date: formatDate(ESTIMATE, "te"),
      }),
    });
    const inHerd = await within(picker).findByRole("option", { name: /B-40/ });
    expect(inHerd).toHaveTextContent(
      `B-40 · Nawab — 30 mo · ${enumLabel("bucket", "MALE_KIDS", "te")}${translate(
        "te",
        "picker.candidates.sireInHerd",
      )}`,
    );
    expect(within(picker).getByRole("option", { name: /B-41/ })).toHaveTextContent(
      `B-41 — 48 mo${translate("te", "picker.candidates.sireLeft", {
        status: enumLabel("status", "DEAD", "te"),
        date: formatDate(DIED_ON, "te"),
      })}`,
    );
    // A Telugu row never falls back to English words.
    expect(within(picker).getByRole("option", { name: /B-41/ })).not.toHaveTextContent(/Dead|on /);
    expect(sireAsOf.length).toBeGreaterThan(0);
    expect(sireAsOf.every((asOf) => asOf === ESTIMATE)).toBe(true);

    // A buck who died after the service can be named: the record keeps him.
    await user.click(within(picker).getByRole("option", { name: /B-41/ }));
    expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      doe_id: 33,
      estimated_service_date: ESTIMATE,
      confirmed_on: TODAY,
      buck_id: 41,
    });
  });

  it("names a buck born on or after a moved estimate and posts nothing", async () => {
    const { user, dialog } = await openDialog();
    await pickDoe(user, dialog, /F-33/);
    await serviceDate(user, dialog, ESTIMATE);
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: "Herd buck *" }));
    await user.click(await screen.findByRole("option", { name: /MK-42/ }));
    expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument();

    // The estimate moves to his birth day: he cannot be the sire.
    moveEstimate(dialog, "2026-08-20");
    expect(await within(dialog).findByTestId("pregnancy-buck-error")).toHaveTextContent(
      translate("en", "serverErrors.sireNotInHerd", { tag: "MK-42" }),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(posts).toHaveLength(0);

    // A day after his birth he is acceptable again.
    moveEstimate(dialog, "2026-08-21");
    await waitFor(() =>
      expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument(),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ buck_id: 42, estimated_service_date: "2026-08-21" });
  });

  it("never refuses a buck of unknown age, whatever the estimate", async () => {
    const { user, dialog } = await openDialog();
    await pickDoe(user, dialog, /F-33/);
    await serviceDate(user, dialog, ESTIMATE);
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: "Herd buck *" }));
    await user.click(await screen.findByRole("option", { name: /B-43/ }));
    moveEstimate(dialog, "2026-06-20");
    expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ buck_id: 43, estimated_service_date: "2026-06-20" });
  });

  it("does not ask about a doe exactly 5 months old on the estimate, nor one of unknown age", async () => {
    const { user, dialog } = await openDialog();
    await pickDoe(user, dialog, /FK-31/);
    await serviceDate(user, dialog, ESTIMATE);
    expect(within(dialog).queryByTestId("pregnancy-young-doe")).not.toBeInTheDocument();
    await pickDoe(user, dialog, /F-33/);
    expect(within(dialog).queryByTestId("pregnancy-young-doe")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      doe_id: 33,
      estimated_service_date: ESTIMATE,
      confirmed_on: TODAY,
    });
  });

  it("asks about a doe one day short of 5 months, in Telugu, until it is ticked", async () => {
    const { user, dialog } = await openDialog("te");
    await pickDoe(user, dialog, /FK-32/, "te");
    await serviceDate(user, dialog, ESTIMATE);
    const check = await within(dialog).findByTestId("pregnancy-young-doe");
    expect(check).toHaveTextContent(
      translate("te", "breeding.pregnancy.youngDoeConfirm", { months: 4 }),
    );
    expect(check).toHaveAttribute("data-tone", "warning");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(posts).toHaveLength(0);

    await user.click(
      within(dialog).getByRole("checkbox", {
        name: translate("te", "breeding.pregnancy.youngDoeChecked"),
      }),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      doe_id: 32,
      estimated_service_date: ESTIMATE,
      confirmed_on: TODAY,
    });
  });

  it("asks a manager recording a young doe too", async () => {
    const { user, dialog } = await openDialog("en", false);
    expect(within(dialog).queryByTestId("pregnancy-sire-herd")).not.toBeInTheDocument();
    await pickDoe(user, dialog, /FK-32/);
    await serviceDate(user, dialog, ESTIMATE);
    expect(await within(dialog).findByTestId("pregnancy-young-doe")).toHaveTextContent(
      translate("en", "breeding.pregnancy.youngDoeConfirm", { months: 4 }),
    );
  });

  it("reads the refusal for a buck the list no longer shows (sold since it loaded)", async () => {
    respond = () =>
      HttpResponse.json(
        {
          detail: "B-40 was not in the herd on the estimated service date",
          code: "LIFECYCLE_CONFLICT",
        },
        { status: 409 },
      );
    const { user, dialog, onSaved } = await openDialog("te");
    await pickDoe(user, dialog, /F-33/, "te");
    await serviceDate(user, dialog, ESTIMATE);
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: buckButtonName("te") }));
    await user.click(await screen.findByRole("option", { name: /B-40/ }));
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(
      await within(dialog).findByText(
        translate("te", "serverErrors.sireNotInHerd", { tag: "B-40" }),
      ),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });
});
