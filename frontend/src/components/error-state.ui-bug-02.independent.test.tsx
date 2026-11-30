/**
 * ui-bug-02 independent verification (round 3): the shared ErrorState and
 * two of the inline load-error sites the spec lists (the herd round panel
 * and the screening review history).
 *
 * The implementer pinned the component's tone, icon and Retry. These cases
 * aim at what a shared state can break where it is dropped in: a Retry that
 * submits the form around it, a heading that skips a level under the page
 * h1, the server render, and the inline sites' Retry actually reloading
 * (or staying disabled while the panel is locked).
 */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { ErrorState } from "./error-state";
import { HealthRoundProgress } from "./health-round-progress";
import { ScreeningReviewHistory } from "./screening-review-history";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("ErrorState where it is dropped in (ui-bug-02 independent, round 3)", () => {
  it("never submits a form it sits inside when Retry is pressed", async () => {
    const onSubmit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
    const onRetry = vi.fn();
    const user = userEvent.setup();
    render(
      <form onSubmit={onSubmit}>
        <ErrorState title="Something went wrong" description="Could not load the bucket list." onRetry={onRetry} />
      </form>,
    );

    const retry = screen.getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("type", "button");
    await user.click(retry);
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("adds no heading, so it never breaks the page's heading order", () => {
    render(
      <main>
        <h1>Feeding — today</h1>
        <ErrorState title="Something went wrong" description="Could not load the feeding plan." onRetry={vi.fn()} />
      </main>,
    );
    expect(screen.getAllByRole("heading")).toHaveLength(1);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Could not load the feeding plan.");
  });

  it("is a single announced alert with its own Retry in the compact inline row", () => {
    render(<ErrorState variant="inline" title="Something went wrong" onRetry={vi.fn()} />);
    const alerts = screen.getAllByRole("alert");
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toHaveAttribute("data-tone", "error");
    expect(alerts[0]).toHaveAttribute("data-variant", "inline");
    // The inline Retry keeps the 44px floor of the panel's.
    expect(within(alerts[0]).getByRole("button", { name: "Retry" })).toHaveClass("h-11");
  });

  it("renders on the server as a failure, with the warning icon and no no-signal icon", () => {
    const html = renderToString(<ErrorState title="Something went wrong" onRetry={() => {}} />);
    expect(html).toContain('role="alert"');
    expect(html).toContain('data-tone="error"');
    expect(html).toContain("lucide-triangle-alert");
    expect(html).not.toContain("lucide-wifi-off");
  });

  it("shows a zero description rather than dropping it", () => {
    render(<ErrorState title="Stock count failed" description={0} />);
    expect(screen.getByRole("alert")).toHaveTextContent("0");
    expect(screen.queryByRole("button")).toBeNull();
  });
});

const ROUND: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-11-20T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 4,
  excluded_targets: 1,
  covered_targets: 2,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [],
};

describe("inline load errors (ui-bug-02 independent, round 3)", () => {
  it("herd round panel: a failed read is an error whose Retry reloads the round", async () => {
    let available = false;
    let reads = 0;
    server.use(
      http.get("/api/health/rounds/91", () => {
        reads += 1;
        return available ? HttpResponse.json(ROUND) : HttpResponse.json({ detail: "busy" }, { status: 503 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );

    const panel = await screen.findByRole("region", { name: "Herd round progress" });
    const alert = await within(panel).findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent("Something went wrong");

    available = true;
    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    expect(await within(panel).findByText(/2 of 4 targets covered/)).toBeInTheDocument();
    expect(within(panel).queryByRole("alert")).toBeNull();
  });

  it("herd round panel: Retry stays disabled while the panel is locked, in Telugu too", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/health/rounds/91", () => HttpResponse.error()));
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress
          taskId={91}
          component=""
          onComponentChange={vi.fn()}
          onCohortChange={vi.fn()}
          disabled
        />
      </LanguageProvider>,
    );

    const panel = await screen.findByRole("region", { name: "మంద ఆరోగ్య రౌండ్ పురోగతి" });
    const alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("ఏదో తప్పు జరిగింది.");
    expect(within(alert).getByRole("button", { name: "మళ్ళీ ప్రయత్నించు" })).toBeDisabled();
  });

  it("screening review history: a failed read is an error whose Retry loads the history", async () => {
    let available = false;
    let reads = 0;
    server.use(
      http.get("/api/screening/findings/7/reviews", () => {
        reads += 1;
        return available
          ? HttpResponse.json({
              finding_id: 7,
              review_revision: 0,
              legacy_review: false,
              reviews: [],
              total: 0,
              limit: 10,
              offset: 0,
            })
          : HttpResponse.error();
      }),
    );
    const user = userEvent.setup();
    const view = renderWithProviders(
      <LanguageProvider>
        <ScreeningReviewHistory findingId={7} />
      </LanguageProvider>,
    );

    const details = view.container.querySelector("details");
    expect(details).not.toBeNull();
    (details as HTMLDetailsElement).open = true;
    fireEvent(details as HTMLDetailsElement, new Event("toggle"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveTextContent("Something went wrong");
    // A failure is never the "no decisions yet" state.
    expect(screen.queryByText("No review decisions recorded yet.")).toBeNull();

    available = true;
    const before = reads;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    expect(await screen.findByText("No review decisions recorded yet.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
