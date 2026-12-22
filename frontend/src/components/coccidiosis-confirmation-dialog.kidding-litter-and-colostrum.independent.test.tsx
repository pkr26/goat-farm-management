/**
 * kidding-litter-and-colostrum independent verification (tester, round 1):
 * the litter's coccidiosis confirmation dialog (register LITTER-CHECKS).
 *
 * - It reads in Telugu: title, the litter it is about, the rule it sets off.
 * - A date after today is refused before anything is sent.
 * - The server's refusal stays in the dialog, which stays open and reports no
 *   save.
 * - Cancel sends nothing.
 * - A litter whose confirmation is recorded opens on that date and can be
 *   re-dated; one without offers no withdraw.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { KiddingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { CoccidiosisConfirmationDialog } from "./coccidiosis-confirmation-dialog";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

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
const BORN = addDays(TODAY, -20);
const TE = te as Partial<Record<keyof typeof en, string>>;

function litter(overrides: Partial<KiddingRecordOut> = {}): KiddingRecordOut {
  return {
    id: 88,
    doe_id: 9,
    date: BORN,
    breeding_record_id: 51,
    ease: "NORMAL",
    parity: 2,
    placenta_passed: true,
    mastitis_suspected: false,
    notes: null,
    created_at: "2027-01-01T00:00:00Z",
    dam_et_status: "NOT_BOOSTED",
    dam_tt_status: "NOT_BOOSTED",
    coccidiosis_confirmed_on: null,
    kids: [],
    doe_tag: "G-088",
    ...overrides,
  };
}

let posts: Record<string, unknown>[];
let reply: () => Response;

beforeEach(() => {
  posts = [];
  reply = () => HttpResponse.json(litter({ coccidiosis_confirmed_on: TODAY }));
  server.use(
    http.post("/api/kidding/:id/coccidiosis", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return reply();
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function open(record: KiddingRecordOut, language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const onClose = vi.fn();
  const onSaved = vi.fn();
  renderWithProviders(
    <LanguageProvider>
      <CoccidiosisConfirmationDialog kidding={record} onClose={onClose} onSaved={onSaved} />
    </LanguageProvider>,
  );
  return { onClose, onSaved };
}

describe("the coccidiosis confirmation dialog", () => {
  it("reads in Telugu with the litter's dam and birth date", async () => {
    open(litter(), "te");
    const dialog = await screen.findByRole("dialog", {
      name: TE["kidding.coccidiosis.title"] as string,
    });
    expect(dialog).toHaveTextContent("G-088");
    expect(dialog).toHaveTextContent(formatDate(BORN, "te"));
    expect(dialog).toHaveTextContent("20 మి.గ్రా.");
    expect(within(dialog).getByLabelText(TE["kidding.coccidiosis.dateLabel"] as string)).toHaveValue(
      TODAY,
    );
    expect(within(dialog).queryByTestId("coccidiosis-withdraw")).toBeNull();
  });

  it("refuses a date after today before anything is sent", async () => {
    const user = userEvent.setup();
    open(litter());
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    const input = within(dialog).getByLabelText(en["kidding.coccidiosis.dateLabel"]);
    await user.clear(input);
    await user.type(input, addDays(TODAY, 1));
    expect(within(dialog).getByText(en["kidding.coccidiosis.validation.future"])).toBeInTheDocument();
    expect(within(dialog).getByTestId("coccidiosis-save")).toBeDisabled();
    expect(posts).toEqual([]);
  });

  it("keeps the server's refusal in the open dialog and reports no save", async () => {
    reply = () =>
      HttpResponse.json(
        { detail: "Coccidiosis cannot be confirmed before the litter was born", code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    const user = userEvent.setup();
    const { onClose, onSaved } = open(litter());
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    await user.click(within(dialog).getByTestId("coccidiosis-save"));
    await waitFor(() => expect(posts).toEqual([{ confirmed_on: TODAY }]));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: en["kidding.coccidiosis.title"] })).toBeInTheDocument();
  });

  it("sends nothing on cancel", async () => {
    const user = userEvent.setup();
    const { onClose, onSaved } = open(litter());
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    await user.click(within(dialog).getByRole("button", { name: en["common.cancel"] }));
    expect(onClose).toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
    expect(posts).toEqual([]);
  });

  it("opens a recorded confirmation on its date and saves a corrected one", async () => {
    const recorded = addDays(TODAY, -5);
    const user = userEvent.setup();
    const { onSaved } = open(litter({ coccidiosis_confirmed_on: recorded }));
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    const input = within(dialog).getByLabelText(en["kidding.coccidiosis.dateLabel"]);
    expect(input).toHaveValue(recorded);
    expect(within(dialog).getByTestId("coccidiosis-withdraw")).toBeInTheDocument();
    const corrected = addDays(TODAY, -3);
    await user.clear(input);
    await user.type(input, corrected);
    await user.click(within(dialog).getByTestId("coccidiosis-save"));
    await waitFor(() => expect(posts).toEqual([{ confirmed_on: corrected }]));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });
});
