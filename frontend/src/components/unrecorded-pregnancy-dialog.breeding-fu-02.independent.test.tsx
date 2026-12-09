/**
 * breeding-fu-02, independent checks (tester round 1): the pregnancy
 * dialog's "expected kidding date has passed" line at its boundary, through
 * the expected-kidding entry as well as the service-date one.
 *
 * - An expected kidding of yesterday says so; today says nothing (the
 *   kidding-due duty is due today, not overdue).
 * - An estimate the dialog refuses (more than 200 days ago) shows no preview,
 *   so no such line either.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { clearIdempotencyRequestState } from "@/lib/idempotent-request";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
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
const YESTERDAY = addDays(TODAY, -1);

describe("UnrecordedPregnancyDialog — breeding-fu-02 independent checks", () => {
  beforeEach(() => {
    clearIdempotencyRequestState();
    server.use(
      http.get("/api/breeding/candidates", () =>
        HttpResponse.json({ candidates: [], total: 0, limit: 50, offset: 0 }),
      ),
    );
  });

  afterEach(() => {
    clearIdempotencyRequestState();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function renderDialog() {
    renderWithProviders(
      <UnrecordedPregnancyDialog open onOpenChange={vi.fn()} isOwner prefill={null} onSaved={vi.fn()} />,
    );
    return screen.findByRole("dialog", { name: translate("en", "breeding.pregnancy.title") });
  }

  function setExpectedKidding(dialog: HTMLElement, value: string) {
    fireEvent.click(within(dialog).getByTestId("pregnancy-mode-expectedKidding"));
    fireEvent.change(within(dialog).getByTestId("pregnancy-expected-kidding"), {
      target: { value },
    });
  }

  function setServiceDate(dialog: HTMLElement, value: string) {
    fireEvent.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));
    fireEvent.change(within(dialog).getByTestId("pregnancy-service-date"), {
      target: { value },
    });
  }

  it("says an expected kidding of yesterday has passed, and of today has not", async () => {
    const dialog = await renderDialog();
    setExpectedKidding(dialog, YESTERDAY);
    expect(within(dialog).getByTestId("pregnancy-ekd")).toHaveTextContent(formatDate(YESTERDAY));
    expect(within(dialog).getByTestId("pregnancy-ekd-passed")).toHaveTextContent(
      `Her expected kidding date (${formatDate(YESTERDAY)}) has passed; the kidding-due duty shows as overdue.`,
    );
    expect(within(dialog).getByTestId("pregnancy-ekd-passed")).toHaveAttribute(
      "data-tone",
      "warning",
    );

    setExpectedKidding(dialog, TODAY);
    expect(within(dialog).getByTestId("pregnancy-preview")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("pregnancy-ekd-passed")).not.toBeInTheDocument();
  });

  it("says it for a service 151 days ago, not 150", async () => {
    const dialog = await renderDialog();
    setServiceDate(dialog, addDays(TODAY, -151));
    expect(within(dialog).getByTestId("pregnancy-ekd-passed")).toHaveTextContent(
      formatDate(YESTERDAY),
    );
    setServiceDate(dialog, addDays(TODAY, -150));
    expect(within(dialog).queryByTestId("pregnancy-ekd-passed")).not.toBeInTheDocument();
  });

  it("shows no such line for an estimate the dialog refuses", async () => {
    const dialog = await renderDialog();
    setServiceDate(dialog, addDays(TODAY, -201));
    expect(within(dialog).getByTestId("pregnancy-estimate-error")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("pregnancy-preview")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("pregnancy-ekd-passed")).not.toBeInTheDocument();
  });
});
