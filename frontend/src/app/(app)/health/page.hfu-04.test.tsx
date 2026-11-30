/**
 * hfu-04: the pen review warns before a second dose.
 *
 * KID-MAY is on the September PPR herd round and on the 3-month kids' round.
 * The vet doses it from the herd round's list in the morning; the record is
 * entered at night. In the afternoon the kids' round's PPR pen review still
 * listed KID-MAY with nothing to say it was already asked elsewhere, and it
 * got a second live PPR dose. Each reviewed row now names the other round
 * asking the animal for the same vaccine (target_animal_also_asked_by,
 * index-aligned with the reviewed animals), in every reviewed set.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, RoundAskOut, TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;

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

const kidsTask: TaskOut = {
  id: 12, title: "Kids' 3-month round", title_key: null, title_args: {}, due_date: farmToday(),
  status: "PENDING", category: "VACCINE", auto_generated: false, animal_id: null,
  purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
  assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
  completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
  skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
  rejected_at: null, created_at: "2026-01-01T00:00:00Z", created_by_id: null, action_url: null,
};

const herdPpr: RoundAskOut = {
  task_id: 40,
  title_key: "ppr_vaccination_round",
  title_args: { year: 2025 },
  title: "PPR annual vaccination round (2025)",
  component: "PPR",
};

describe("HealthPage pen review marks animals another round also asks (hfu-04)", () => {
  let allowPartial: unknown[];

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    allowPartial = [];
    server.use(
      http.get("/api/health/events", () =>
        HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.post("/api/health/events/preview", async ({ request }) => {
        const target = (await request.json()) as Record<string, unknown>;
        allowPartial.push(target.allow_partial);
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "MALE_KIDS", purchase_batch_id: null, task_id: 12,
          round_component: "PPR",
          target_animal_ids: [5, 6],
          target_animals: [
            { id: 5, tag_number: "KID-MAY", name: null },
            { id: 6, tag_number: "KID-AUG", name: null },
          ],
          target_animal_ages_months: [6, 3],
          target_count: 2, max_targets: 250, has_more: false, matching_count: 2,
          target_animal_also_asked_by: [[herdPpr], []],
        };
        return HttpResponse.json(preview);
      }),
      http.get("/api/health/rounds/12", () => HttpResponse.json({
        task_id: 12, task_status: "PENDING", initialized: true,
        snapshot_at: "2025-09-01T00:30:00Z", required_components: ["FMD", "PPR", "Goat Pox"],
        total_targets: 2, excluded_targets: 0, covered_targets: 0,
        remaining_units: 6, available_additions: 0, limit: 50, offset: 0,
        targets: [],
      })),
      http.get("/api/tasks", () => HttpResponse.json({
        today: [kidsTask], overdue: [], upcoming: [], awaiting: [], completed: [],
        completed_total: 0, completed_limit: 50, completed_offset: 0,
      })),
      http.get("/api/tasks/:taskId", () => HttpResponse.json(kidsTask)),
    );
  });

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  it("names the herd round on KID-MAY's row and nothing on KID-AUG's", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await pickOption(user, within(dialog).getByLabelText(/Linked duty/), /Kids' 3-month round/);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: "Component being recorded" }),
      { target: { value: "PPR" } });
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));

    const marker = await within(dialog).findByTestId("reviewed-also-asked-5");
    expect(marker).toHaveTextContent(
      `Also on “${resolveTaskTitle(herdPpr, "en")}” for PPR: give it once, record it in either round.`,
    );
    expect(marker).toHaveAttribute("data-tone", "warning");
    expect(within(dialog).queryByTestId("reviewed-also-asked-6")).not.toBeInTheDocument();
    const list = within(dialog).getByRole("list", { name: "Reviewed target animals" });
    expect(within(list).getAllByRole("listitem")[0]).toContainElement(marker);
    expect(allowPartial).toEqual([true]);
  });

  // hfu-17 R3: the marker reads in the worker's language too.
  it("names the herd round on KID-MAY's row in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    await screen.findByText(translate("te", "health.log.title"));
    await user.click(await screen.findByRole("button", { name: translate("te", "health.addEvent") }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: translate("te", "health.form.scopeBucket") }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: translate("te", "health.form.bucketLabel") }),
      enumLabel("bucket", "MALE_KIDS", "te"));
    await pickOption(user, within(dialog).getByLabelText(new RegExp(translate("te", "health.form.linkedDutyLabel"))),
      /Kids' 3-month round/);
    fireEvent.change(await within(dialog).findByRole("combobox", { name: translate("te", "health.round.component") }),
      { target: { value: "PPR" } });
    await user.click(within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }));

    const marker = await within(dialog).findByTestId("reviewed-also-asked-5");
    expect(marker).toHaveTextContent(
      (te["health.round.alsoAskedBy"] ?? "")
        .replace("{round}", resolveTaskTitle(herdPpr, "te"))
        .replace("{component}", te["taskGen.programme.ppr"] ?? ""),
    );
    expect(marker.textContent).toContain("ఒక్కసారే వేయండి");
    expect(marker.textContent).not.toContain("Also on");
  });
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});
