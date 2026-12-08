/**
 * breeding-fu-01: the "record a pregnancy from an off-farm or unrecorded
 * service" dialog.
 *
 * - The owner names the herd sire from every male in the herd on the
 *   estimated service date (GET /api/breeding/candidates?kind=
 *   herd_sire_of_record&as_of=<estimate>), not through the mating picker
 *   (kind=buck), whose weight and pen gates hid an onboarded buck weighed
 *   only at the import. Each row says whether he is still in the herd (and
 *   his pen) or when he was sold, died or was culled.
 * - A buck picked for one estimate who was gone by, or born after, a moved
 *   estimate is named, and nothing is posted; the server's 409 for him reads
 *   in the worker's language.
 * - A doe under about 5 months old on the estimate asks for a check before
 *   saving.
 * - The POST carries an Idempotency-Key, and a retry sends the same key, so
 *   the server replays the first 201 instead of answering "already has an
 *   unresolved breeding/pregnancy".
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { clearIdempotencyRequestState } from "@/lib/idempotent-request";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { wholeMonthsOn } from "@/lib/pregnancy-estimate";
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
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

/** On the farm for years: no purchase date on record. */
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
/** A doeling about 6.5 months old today. */
const DOELING = {
  id: 23,
  tag_number: "FK-23",
  name: null,
  age_months: 6,
  latest_weight_kg: 14,
  purchase_date: null,
  current_bucket: "FEMALE_KIDS",
  status: "ACTIVE",
  effective_dob: addDays(TODAY, -200),
};
/** The farm's buck since before go-live, weighed only at the import. */
const HERD_BUCK = {
  id: 40,
  tag_number: "B-40",
  name: null,
  age_months: 36,
  latest_weight_kg: null,
  cull_candidate: false,
  departed_on: null,
  purchase_date: null,
  current_bucket: "BREEDING",
  status: "ACTIVE",
  effective_dob: addDays(TODAY, -1100),
};
/** Sold 80 days ago: he can be the sire of a service before that. */
const SOLD_ON = addDays(TODAY, -80);
const SOLD_BUCK = {
  id: 41,
  tag_number: "B-41",
  name: null,
  age_months: 50,
  latest_weight_kg: 38,
  cull_candidate: false,
  departed_on: SOLD_ON,
  purchase_date: null,
  current_bucket: "BREEDING",
  status: "SOLD",
  effective_dob: addDays(TODAY, -1500),
};

type User = ReturnType<typeof userEvent.setup>;

describe("UnrecordedPregnancyDialog (breeding-fu-01)", () => {
  let posts: { body: Record<string, unknown>; key: string | null }[];
  let candidateCalls: { kind: string | null; asOf: string | null }[];
  let respond: (attempt: number) => Response;

  beforeEach(() => {
    clearIdempotencyRequestState();
    posts = [];
    candidateCalls = [];
    respond = () => HttpResponse.json({ id: 601 }, { status: 201 });
    server.use(
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        const kind = params.get("kind");
        candidateCalls.push({ kind, asOf: params.get("as_of") });
        const rows =
          kind === "pregnancy_record"
            ? [HOME_DOE, DOELING]
            : kind === "herd_sire_of_record"
              ? [HERD_BUCK, SOLD_BUCK]
              : [];
        return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        posts.push({
          body: (await request.json()) as Record<string, unknown>,
          key: request.headers.get("Idempotency-Key"),
        });
        return respond(posts.length);
      }),
    );
  });

  afterEach(() => {
    clearIdempotencyRequestState();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function renderDialog(language: "en" | "te" = "en") {
    const onSaved = vi.fn();
    const dialog = (
      <UnrecordedPregnancyDialog
        open
        onOpenChange={vi.fn()}
        isOwner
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

  it("lists every male in the herd on the estimate, with his status, and names the sire", async () => {
    const { user, onSaved } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /F-22/);
    set(dialog, "pregnancy-months", "3");
    const estimate = addDays(TODAY, -91);
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: "Herd buck *" }));

    const picker = await screen.findByRole("dialog", {
      name: translate("en", "breeding.pregnancy.herdSireTitle", { date: formatDate(estimate) }),
    });
    const inHerd = await within(picker).findByRole("option", { name: /B-40/ });
    expect(inHerd).toHaveTextContent("B-40 — 36 mo · Breeding — in the herd");
    expect(within(picker).getByRole("option", { name: /B-41/ })).toHaveTextContent(
      `B-41 — 50 mo — Sold on ${formatDate(SOLD_ON)}`,
    );
    const sireCalls = candidateCalls.filter((call) => call.kind === "herd_sire_of_record");
    expect(sireCalls.length).toBeGreaterThan(0);
    expect(sireCalls.every((call) => call.asOf === estimate)).toBe(true);
    // The mating picker is never asked.
    expect(candidateCalls.some((call) => call.kind === "buck")).toBe(false);

    await user.click(inHerd);
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toEqual({
      doe_id: 22,
      estimated_service_date: estimate,
      confirmed_on: TODAY,
      buck_id: 40,
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });

  it("names a picked buck gone by a moved estimate and posts nothing", async () => {
    const { user } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /F-22/);
    // Three months back: before B-41 was sold.
    set(dialog, "pregnancy-months", "3");
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await user.click(within(dialog).getByRole("button", { name: "Herd buck *" }));
    await user.click(await screen.findByRole("option", { name: /B-41/ }));
    expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument();

    // Two months back: he had been sold by then.
    set(dialog, "pregnancy-months", "2");
    expect(await within(dialog).findByTestId("pregnancy-buck-error")).toHaveTextContent(
      translate("en", "serverErrors.sireNotInHerd", { tag: "B-41" }),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(posts).toHaveLength(0);

    // Back before the sale: he can be saved.
    set(dialog, "pregnancy-months", "3");
    await waitFor(() =>
      expect(within(dialog).queryByTestId("pregnancy-buck-error")).not.toBeInTheDocument(),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toMatchObject({ buck_id: 41 });
  });

  it.each(["en", "te"] as const)(
    "reads the server's not-in-the-herd refusal in %s",
    async (language) => {
      respond = () =>
        HttpResponse.json(
          {
            detail: "B-40 was not in the herd on the estimated service date",
            code: "LIFECYCLE_CONFLICT",
          },
          { status: 409 },
        );
      const { user } = renderDialog(language);
      const dialog = await dialogIn(language);
      const doeLabel = translate(language, "breeding.pregnancy.doeLabel", {
        noun: translate(language, "breeding.noun.femaleCap"),
      });
      await pickDoe(user, dialog, /F-22/, doeLabel);
      set(dialog, "pregnancy-months", "3");
      await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
      const buckLabel = translate(language, "breeding.pregnancy.buckLabel", {
        noun: translate(language, "breeding.noun.male"),
      });
      await user.click(within(dialog).getByRole("button", { name: buckLabel }));
      await user.click(await screen.findByRole("option", { name: /B-40/ }));
      await user.click(within(dialog).getByTestId("pregnancy-submit"));
      await waitFor(() => expect(posts).toHaveLength(1));
      expect(
        await within(dialog).findByText(
          translate(language, "serverErrors.sireNotInHerd", { tag: "B-40" }),
        ),
      ).toBeInTheDocument();
    },
  );

  it("asks for a check when the doe was 3 months old on the estimate", async () => {
    const { user } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /FK-23/);
    set(dialog, "pregnancy-months", "3");
    const estimate = addDays(TODAY, -91);
    const months = wholeMonthsOn(DOELING.effective_dob, estimate);
    expect(months).toBe(3);
    const check = await within(dialog).findByTestId("pregnancy-young-doe");
    expect(check).toHaveTextContent(
      translate("en", "breeding.pregnancy.youngDoeConfirm", { months: 3 }),
    );

    // Not ticked: nothing is saved.
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(posts).toHaveLength(0);
    expect(within(dialog).getByTestId("pregnancy-young-doe-confirm")).toHaveAttribute(
      "aria-invalid",
      "true",
    );

    await user.click(
      within(dialog).getByRole("checkbox", {
        name: translate("en", "breeding.pregnancy.youngDoeChecked"),
      }),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toEqual({
      doe_id: 23,
      estimated_service_date: estimate,
      confirmed_on: TODAY,
    });
  });

  it("asks again for a new estimate, and not at all for a grown doe", async () => {
    const { user } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /FK-23/);
    set(dialog, "pregnancy-months", "3");
    await within(dialog).findByTestId("pregnancy-young-doe");
    await user.click(within(dialog).getByTestId("pregnancy-young-doe-confirm"));
    expect(within(dialog).getByTestId("pregnancy-young-doe-confirm")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    // A month further back she was younger still: the tick no longer holds.
    set(dialog, "pregnancy-months", "4");
    expect(within(dialog).getByTestId("pregnancy-young-doe")).toHaveTextContent(
      translate("en", "breeding.pregnancy.youngDoeConfirm", {
        months: wholeMonthsOn(DOELING.effective_dob, addDays(TODAY, -122)),
      }),
    );
    expect(within(dialog).getByTestId("pregnancy-young-doe-confirm")).toHaveAttribute(
      "aria-checked",
      "false",
    );

    await pickDoe(user, dialog, /F-22/);
    await waitFor(() =>
      expect(within(dialog).queryByTestId("pregnancy-young-doe")).not.toBeInTheDocument(),
    );
  });

  it("sends an Idempotency-Key and the same key on the network retry", async () => {
    respond = (attempt) =>
      attempt === 1 ? HttpResponse.error() : HttpResponse.json({ id: 601 }, { status: 201 });
    const { user, onSaved } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /F-22/);
    set(dialog, "pregnancy-months", "3");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]?.key).toMatch(UUID_V4);
    expect(posts[1]?.key).toBe(posts[0]?.key);
    expect(posts[1]?.body).toEqual(posts[0]?.body);
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });

  it("keeps the key for the owner's Retry after an unanswered save", async () => {
    respond = (attempt) =>
      attempt === 1
        ? HttpResponse.json({ detail: "Service unavailable" }, { status: 503 })
        : HttpResponse.json({ id: 601 }, { status: 201 });
    const { user, onSaved } = renderDialog();
    const dialog = await dialogIn();
    await pickDoe(user, dialog, /F-22/);
    set(dialog, "pregnancy-months", "3");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() =>
      expect(within(dialog).getByTestId("pregnancy-submit")).toHaveTextContent(
        translate("en", "breeding.pregnancy.retry"),
      ),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]?.key).toMatch(UUID_V4);
    expect(posts[1]?.key).toBe(posts[0]?.key);
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });
});
