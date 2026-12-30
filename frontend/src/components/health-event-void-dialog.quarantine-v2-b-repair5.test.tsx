/**
 * quarantine-v2 round B, repair 5 (EC18): voiding a quarantine drench or
 * treatment names the duty it asks for again, with its goats and its day, the
 * same before the void and in its answer, in English and in Telugu. With 'ask
 * again' off nothing is asked, and the void says so to the server; what the
 * quarantine still asks for whatever the answer keeps standing there.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthEventOut,
  HealthEventVoidPreviewOut,
  HealthVoidQuarantineDutyOut,
} from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LanguageProvider, translate, type Language } from "@/lib/i18n";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthEventVoidDialog } from "./health-event-void-dialog";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const REDRENCH: HealthVoidQuarantineDutyOut = {
  task_id: null,
  title: "Drench again the goats whose worm count stayed high: B7-01, B7-02",
  title_key: "quarantine_redrench",
  title_args: { batch_id: 7, day: 21, due_date: "2027-03-21", tags: ["B7-01", "B7-02"], animal_ids: [11, 12] },
  due_date: "2027-03-21",
  animal_ids: [11, 12],
  animal_tags: ["B7-01", "B7-02"],
};
/** A duty whose text names no goat. */
const SKIN: HealthVoidQuarantineDutyOut = {
  task_id: null,
  title: "Ticks, lice or mange found: treat every goat in the quarantine shed",
  title_key: "quarantine_skin_treatment",
  title_args: { batch_id: 7, day: 1, due_date: "2027-03-20" },
  due_date: "2027-03-20",
  animal_ids: [13],
  animal_tags: ["B7-03"],
};

const RECORD = {
  id: 21, animal_id: 11, purchase_batch_id: 7, date: "2027-03-20", type: "DEWORMING",
  product_name: "Fenbendazole", route: "ORAL", suspected_scheduled_disease: false,
  created_at: "2027-03-20T05:00:00", animal_tag: "B7-01", created_by_id: 1, entry_id: 21,
} as unknown as HealthEventOut;

let asked: HealthVoidQuarantineDutyOut[];
let kept: HealthVoidQuarantineDutyOut[];
let voids: Record<string, unknown>[];

beforeEach(() => {
  asked = [REDRENCH];
  kept = [];
  voids = [];
  const rest = {
    catch_ups: [], unasked: [], vet_checks_closed: [], restriction_kept_animal_ids: [], ledger_adjusted: false,
  };
  server.use(
    http.post("/api/health/events/:eventId/void-preview", () =>
      HttpResponse.json({
        ...rest,
        scope: "event", target_count: 1, entry_live_count: 1, withdrawal_until: null,
        unasked_without_ask_again: [],
        quarantine_duties: asked,
        quarantine_duties_without_ask_again: kept,
      } satisfies HealthEventVoidPreviewOut),
    ),
    http.post("/api/health/events/:eventId/void", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voids.push(body);
      return HttpResponse.json({
        ...rest,
        voided: [{ ...RECORD, voided_at: "2027-03-21T05:00:00", void_reason: body.reason }],
        catch_up_task_id: null,
        quarantine_duties: body.ask_again === false ? kept : asked,
      });
    }),
  );
});

function open(language: Language) {
  return renderWithProviders(
    <LanguageProvider initialLanguage={language}>
      <HealthEventVoidDialog event={RECORD} tag="B7-01" onClose={vi.fn()} />
    </LanguageProvider>,
  );
}

function said(duty: HealthVoidQuarantineDutyOut, language: Language): string {
  const title = resolveTaskTitle(
    { title: duty.title, title_key: duty.title_key ?? null, title_args: duty.title_args ?? {}, purchase_batch_id: null },
    language,
  );
  const date = formatDate(duty.due_date, language);
  return duty.animal_tags.every((tag) => title.includes(tag))
    ? translate(language, "quarantine.void.askNamed", { duty: title, date })
    : translate(language, "quarantine.void.ask", { duty: title, date, tags: duty.animal_tags.join(", ") });
}

describe("repair 5: what a void asks of the quarantine", () => {
  it.each<Language>(["en", "te"])("names the same duty before and after it (%s)", async (language) => {
    asked = [REDRENCH, SKIN];
    const user = userEvent.setup();
    open(language);
    const preview = await screen.findByTestId("health-void-preview");
    const lines = await within(preview).findByTestId("health-void-quarantine-duties");
    for (const duty of asked) {
      expect(lines).toHaveTextContent(said(duty, language));
      for (const tag of duty.animal_tags) expect(lines).toHaveTextContent(tag);
    }
    await user.type(screen.getByTestId("health-void-reason"), "Wrong goat");
    await user.click(screen.getByTestId("health-void-submit"));
    const result = await screen.findByTestId("health-void-result");
    for (const duty of asked) expect(result).toHaveTextContent(said(duty, language));
    expect(voids).toEqual([expect.objectContaining({ ask_again: true, reason: "Wrong goat" })]);
  });

  it("asks nothing with the box off, and sends that", async () => {
    const user = userEvent.setup();
    open("en");
    const preview = await screen.findByTestId("health-void-preview");
    await within(preview).findByTestId("health-void-quarantine-duties");
    const box = screen.getByRole("checkbox", { name: translate("en", "quarantine.void.askAgain") });
    expect(box).toBeChecked();
    await user.click(box);
    await waitFor(() =>
      expect(within(preview).queryByTestId("health-void-quarantine-duties")).not.toBeInTheDocument(),
    );
    await user.type(screen.getByTestId("health-void-reason"), "Entered twice");
    await user.click(screen.getByTestId("health-void-submit"));
    const result = await screen.findByTestId("health-void-result");
    expect(within(result).queryByTestId("health-void-quarantine-duties")).not.toBeInTheDocument();
    expect(voids).toEqual([expect.objectContaining({ ask_again: false })]);
  });

  it("offers no box when the quarantine asks for the same duty either way", async () => {
    kept = asked;
    open("en");
    const preview = await screen.findByTestId("health-void-preview");
    expect(await within(preview).findByTestId("health-void-quarantine-duties")).toHaveTextContent(
      said(REDRENCH, "en"),
    );
    expect(
      screen.queryByRole("checkbox", { name: translate("en", "quarantine.void.askAgain") }),
    ).not.toBeInTheDocument();
  });

  it("says nothing of the quarantine for a record it asks nothing for", async () => {
    asked = [];
    open("en");
    expect(await screen.findByTestId("health-void-preview")).toBeInTheDocument();
    expect(screen.queryByTestId("health-void-quarantine-duties")).not.toBeInTheDocument();
  });
});
