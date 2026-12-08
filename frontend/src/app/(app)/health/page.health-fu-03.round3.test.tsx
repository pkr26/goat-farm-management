/**
 * health-fu-03, round 3: a one-animal ET dose is checked before it is saved,
 * and a dose already given is recorded truthfully.
 *
 * Linking a doe's pre-kidding ET + TT duty (or typing an ET vaccine for one
 * animal) asks GET /api/health/events/et-repeat-check. When she had an ET
 * dose within 14 days, the form names it and offers two answers before
 * anyone doses: "The vet ordered another ET dose" (et_repeat_acknowledged)
 * or "Already given, not on the vet's order" (et_repeat_already_given: saved,
 * and the vet gets a check duty). Save waits for one of them.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { EtDoseOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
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
const ROUND_DAY = addDays(TODAY, -5);

const preKidding: TaskOut = {
  id: 610, title: "Pre-kidding ET+TT vaccine: G-003", title_key: "pre_kidding_vaccine",
  title_args: { tag: "G-003", due_date: TODAY, recent_et_dose: ROUND_DAY },
  due_date: TODAY, status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: 3,
  purchase_batch_id: null, breeding_record_id: 40, assigned_role_id: null, assigned_user_id: null,
  recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
  verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
  skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
  created_at: "2026-01-01T00:00:00Z", created_by_id: null,
  action_url: "/health/new?task_id=610&animal_id=3",
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

let found: EtDoseOut[];
let checks: URLSearchParams[];
let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  found = [];
  checks = [];
  posted = [];
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "PREGNANCY_EARLY" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [preKidding], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", () => HttpResponse.json(preKidding)),
    http.get("/api/health/events/et-repeat-check", ({ request }) => {
      const params = new URL(request.url).searchParams;
      checks.push(params);
      return HttpResponse.json({ gives_et: true, recent_et_doses: found });
    }),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDialog(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}

async function linkPreKidding(language: "en" | "te") {
  const { user, dialog } = await openDialog(language);
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(preKidding, language);
  const option = (await screen.findAllByRole("option")).find((item) => (item.textContent ?? "").startsWith(title));
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  return { user, dialog };
}

describe("a one-animal ET dose is checked before it is saved (health-fu-03 round 3)", () => {
  it("names her recent ET dose on her pre-kidding duty before anyone doses, and saves it as already given", async () => {
    found = [{ animal_id: 3, animal_tag: "G-003", date: ROUND_DAY }];
    const { user, dialog } = await linkPreKidding("en");
    // The duty itself says so on the board and in the picker.
    expect(resolveTaskTitle(preKidding, "en")).toContain(
      `(had ET on ${formatDate(ROUND_DAY, "en")}: ask the vet first)`,
    );
    expect(await within(dialog).findByTestId("health-et-check-3")).toHaveTextContent(
      `Had an ET dose on ${formatDate(ROUND_DAY, "en")}: no second ET dose unless the vet orders it.`,
    );
    const asked = checks.at(-1);
    expect(asked?.get("animal_id")).toBe("3");
    expect(asked?.get("task_id")).toBe(String(preKidding.id));
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute("aria-describedby", expect.stringContaining("et-repeat-given-label"));

    const ordered = within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" });
    const given = within(dialog).getByRole("checkbox", {
      name: "Already given, not on the vet's order: save it and ask the vet to check",
    });
    await user.click(ordered);
    expect(ordered).toBeChecked();
    // One answer at a time.
    await user.click(given);
    expect(given).toBeChecked();
    expect(ordered).not.toBeChecked();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal", animal_id: 3, task_id: preKidding.id, et_repeat_already_given: true,
    });
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
  });

  it("sends the vet's order when that box is ticked", async () => {
    found = [{ animal_id: 3, animal_tag: "G-003", date: ROUND_DAY }];
    const { user, dialog } = await linkPreKidding("en");
    await user.click(await within(dialog).findByRole("checkbox", { name: "The vet ordered another ET dose" }));
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ animal_id: 3, et_repeat_acknowledged: true });
    expect(posted[0]).not.toHaveProperty("et_repeat_already_given");
  });

  it("asks nothing when she had no ET dose within 14 days", async () => {
    const { user, dialog } = await linkPreKidding("en");
    await waitFor(() => expect(checks.length).toBeGreaterThan(0));
    expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("et_repeat_acknowledged");
    expect(posted[0]).not.toHaveProperty("et_repeat_already_given");
  });

  it("checks a typed ET vaccine for one animal, and checks again for another date", async () => {
    found = [{ animal_id: 3, animal_tag: "G-003", date: ROUND_DAY }];
    const { user, dialog } = await openDialog("en");
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    fireEvent.change(within(dialog).getByLabelText("Product name"), { target: { value: "Raksha ET" } });
    expect(await within(dialog).findByTestId("health-et-check-3")).toBeInTheDocument();
    expect(checks.at(-1)?.get("product_name")).toBe("Raksha ET");
    await user.click(within(dialog).getByRole("checkbox", { name: "The vet ordered another ET dose" }));

    found = [];
    fireEvent.change(within(dialog).getByLabelText("Date (defaults to today)"), {
      target: { value: addDays(TODAY, -30) },
    });
    await waitFor(() => expect(checks.at(-1)?.get("on")).toBe(addDays(TODAY, -30)));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-et-repeat")).not.toBeInTheDocument());
  });

  it("says it in Telugu", async () => {
    found = [{ animal_id: 3, animal_tag: "G-003", date: ROUND_DAY }];
    const { dialog } = await linkPreKidding("te");
    expect(await within(dialog).findByTestId("health-et-check-3")).toHaveTextContent(
      fill(te["health.review.recentEt"] ?? "", { date: formatDate(ROUND_DAY, "te") }),
    );
    expect(
      within(dialog).getByRole("checkbox", { name: te["health.form.etRepeatGiven"] ?? "" }),
    ).not.toBeChecked();
    expect(resolveTaskTitle(preKidding, "te")).toContain(
      fill(te["taskGen.pre_kidding_vaccine_recent_et"] ?? "", { date: formatDate(ROUND_DAY, "te") }).trim(),
    );
  });
});

describe("the vet's check duty for an ET dose already given (health-fu-03 round 3)", () => {
  const duty = {
    title: "Vet check: G-003 had an ET dose on 2026-12-07 not ordered by the vet, within 14 days of the ET dose on 2026-12-02",
    title_key: "et_repeat_vet_check",
    title_args: { tag: "G-003", dose_date: "2026-12-07", other_date: "2026-12-02" },
  };

  it("renders in English and Telugu with both dates", () => {
    expect(resolveTaskTitle(duty, "en")).toBe(
      `Vet check: G-003 had an ET dose on ${formatDate("2026-12-07", "en")} not ordered by the vet, `
        + `within 14 days of the ET dose on ${formatDate("2026-12-02", "en")}`,
    );
    expect(resolveTaskTitle(duty, "te")).toBe(
      fill(te["taskGen.et_repeat_vet_check"] ?? "", {
        tag: "G-003",
        dose_date: formatDate("2026-12-07", "te"),
        other_date: formatDate("2026-12-02", "te"),
      }),
    );
  });
});
