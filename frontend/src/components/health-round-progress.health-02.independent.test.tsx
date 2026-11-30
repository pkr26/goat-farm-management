/**
 * health-02 independent verification of the herd-round panel.
 *
 * The round now leaves purchase-batch quarantine animals to their protocol
 * (reported as `quarantine_animals`), marks doses credited from before the
 * snapshot (`earlier_dose_components`), shows each target's bucket, and
 * refuses to offer Start when nobody outside batch quarantine can join. The
 * crew reads it in English or Telugu; an older server without the new fields
 * must still render; a start that the server closes at once (every member
 * already covered) must not leave cohort-changing controls behind.
 */

import { fireEvent, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const target = {
  animal_id: 8,
  animal_tag: "GOAT-8",
  animal_status: "ACTIVE",
  current_bucket: "FOUNDATION",
  covered_components: ["Enterotoxaemia (ET)"],
  earlier_dose_components: ["Enterotoxaemia (ET)"],
  exclusion_reason: null,
  excluded_by_id: null,
  excluded_at: null,
  inclusion_reason: null,
  added_at: "2026-05-04T06:00:00Z",
};

const round = {
  task_id: 42,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-05-04T06:00:00Z",
  required_components: ["Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 4,
  // hfu-02: a whole-herd round, which the batch's release joins.
  quarantine_joins_on_release: true,
  limit: 50,
  offset: 0,
  targets: [target],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={42} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("HealthRoundProgress (health-02 independent)", () => {
  it("has real Telugu for every new round string, never the English text", () => {
    for (const key of [
      "health.round.quarantineNote",
      "health.round.nothingToStart",
      "health.round.bucket",
      "health.round.coveredEarlier",
    ] as const) {
      const telugu = te[key] ?? "";
      expect(telugu).not.toBe("");
      expect(telugu).not.toBe(en[key]);
      expect(telugu).toMatch(/[ఀ-౿]/);
      for (const placeholder of en[key].match(/\{[a-z]+\}/g) ?? []) {
        expect(telugu).toContain(placeholder);
      }
    }
  });

  it("renders the bucket, earlier-dose credit and quarantine note in Telugu", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(round)));
    renderPanel("te");
    const bucket = await screen.findByTestId("round-target-bucket-8");
    await waitFor(() =>
      expect(bucket).toHaveTextContent(
        fill(te["health.round.bucket"] ?? "", { bucket: enumLabel("bucket", "FOUNDATION", "te") }),
      ),
    );
    expect(bucket).toHaveTextContent("ఫౌండేషన్");
    // hfu-04 re-baseline: the component renders by its Telugu programme
    // label (taskGen.programme.et), no longer as the raw template name.
    expect(screen.getByTestId("round-target-earlier-8")).toHaveTextContent(
      fill(te["health.round.coveredEarlier"] ?? "", { components: te["taskGen.programme.et"] ?? "" }),
    );
    expect(screen.getByTestId("round-quarantine-note")).toHaveTextContent(
      fill(te["health.round.quarantineNote"] ?? "", { count: 4 }),
    );
    expect(screen.queryByText(/purchase-batch quarantine/)).not.toBeInTheDocument();
  });

  it("explains in Telugu why Start is unavailable for a quarantine-only farm", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round, initialized: false, snapshot_at: null, total_targets: 0, remaining_units: 0,
      targets: [], available_additions: 0, quarantine_animals: 3,
    })));
    renderPanel("te");
    const note = await screen.findByTestId("round-nothing-to-start");
    await waitFor(() => expect(note).toHaveTextContent(te["health.round.nothingToStart"] ?? ""));
    expect(screen.getByRole("button", { name: te["health.round.start"] ?? "" })).toBeDisabled();
  });

  it("still offers Start beside batch quarantine stock when other animals can join", async () => {
    let started = 0;
    server.use(
      http.get("/api/health/rounds/42", () => HttpResponse.json({
        ...round, initialized: started > 0, task_status: started > 0 ? "DONE" : "PENDING",
        available_additions: started > 0 ? 0 : 2, quarantine_animals: 1,
        targets: started > 0 ? [target] : [],
      })),
      http.post("/api/health/rounds/42/start", () => {
        started += 1;
        return HttpResponse.json({ ...round, task_status: "DONE", covered_targets: 1, remaining_units: 0 });
      }),
    );
    renderPanel();
    // hfu-02 re-baseline: one animal reads in the singular.
    expect(await screen.findByTestId("round-quarantine-note")).toHaveTextContent(
      fill(en["health.round.quarantineNoteOne"], { count: 1 }),
    );
    expect(screen.queryByTestId("round-nothing-to-start")).not.toBeInTheDocument();
    const start = screen.getByRole("button", { name: "Start herd round" });
    expect(start).toBeEnabled();
    fireEvent.click(start);
    await waitFor(() => expect(started).toBe(1));
    // The server closed the round from earlier doses: no cohort controls remain.
    expect(await screen.findByTestId("round-target-earlier-8")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Exclude selected targets" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add an animal to this round" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select GOAT-8 for exclusion" })).toBeDisabled();
  });

  it("renders an older server's payload without the new fields", async () => {
    const legacyTarget: Record<string, unknown> = { ...target };
    delete legacyTarget.earlier_dose_components;
    const legacy: Record<string, unknown> = { ...round, available_additions: 2, targets: [legacyTarget] };
    delete legacy.quarantine_animals;
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(legacy)));
    renderPanel();
    expect(await screen.findByTestId("round-target-bucket-8")).toHaveTextContent("Bucket: Foundation");
    expect(screen.queryByTestId("round-target-earlier-8")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-note")).not.toBeInTheDocument();
    expect(screen.getByText(/Recorded components: Enterotoxaemia \(ET\)/)).toBeInTheDocument();
  });

  it("shows no start hint on a duty that is no longer pending", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round, task_status: "SKIPPED", initialized: false, snapshot_at: null, total_targets: 0,
      remaining_units: 0, targets: [], available_additions: 0, quarantine_animals: 0,
    })));
    renderPanel();
    expect(await screen.findByRole("button", { name: "Start herd round" })).toBeDisabled();
    expect(screen.queryByTestId("round-nothing-to-start")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-note")).not.toBeInTheDocument();
  });
});

describe("HealthRoundProgress (health-02 independent, round 2)", () => {
  const arrival = {
    ...target,
    animal_id: 21,
    animal_tag: "B7-ARRIVAL-1",
    current_bucket: "QUARANTINE",
    covered_components: ["PPR"],
    earlier_dose_components: ["PPR"],
    inclusion_reason: "Vet wants this arrival on the round sheet",
  };
  const pprRound = {
    ...round,
    required_components: ["PPR"],
    total_targets: 2,
    covered_targets: 1,
    remaining_units: 1,
    quarantine_animals: 0,
    targets: [{ ...target, covered_components: [], earlier_dose_components: [] }, arrival],
  };

  it("labels an explicitly added quarantine arrival's bucket and earlier PPR credit in Telugu", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(pprRound)));
    renderPanel("te");
    const bucket = await screen.findByTestId("round-target-bucket-21");
    await waitFor(() =>
      expect(bucket).toHaveTextContent(
        fill(te["health.round.bucket"] ?? "", { bucket: enumLabel("bucket", "QUARANTINE", "te") }),
      ),
    );
    expect(bucket).toHaveTextContent("క్వారంటైన్");
    expect(screen.getByTestId("round-target-earlier-21")).toHaveTextContent(
      fill(te["health.round.coveredEarlier"] ?? "", { components: "PPR" }),
    );
    // The herd member dosed through nothing yet carries no earlier-dose line.
    expect(screen.queryByTestId("round-target-earlier-8")).not.toBeInTheDocument();
    // No arrival is left in quarantine, so no quarantine note is shown.
    expect(screen.queryByTestId("round-quarantine-note")).not.toBeInTheDocument();
  });

  it("lists every earlier-credited component of a combined round in English", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round,
      targets: [{
        ...target,
        covered_components: ["Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"],
        earlier_dose_components: ["Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"],
      }],
    })));
    renderPanel();
    expect(await screen.findByTestId("round-target-earlier-8")).toHaveTextContent(
      fill(en["health.round.coveredEarlier"], {
        components: "Enterotoxaemia (ET), Haemorrhagic Septicaemia (HS)",
      }),
    );
    expect(screen.getByTestId("round-target-bucket-8")).toHaveTextContent("Bucket: Foundation");
  });

  it("never shows the start hint once the cohort is declared, even with no additions left", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({
      ...round, available_additions: 0, quarantine_animals: 0,
    })));
    renderPanel();
    expect(await screen.findByTestId("round-target-bucket-8")).toBeInTheDocument();
    expect(screen.queryByTestId("round-nothing-to-start")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start herd round" })).not.toBeInTheDocument();
  });
});

describe("HealthRoundProgress (health-02 independent, round 3)", () => {
  // hfu-02 re-baseline: the release now lists the batch in the open round and
  // credits its protocol doses, and the booster detail moved to the docs
  // (booster rounds ask for the booster on its date), so the note no longer
  // explains boosters. What these cases guarded still holds: the note never
  // tells the crew to dose the batch early or promises a booster from this
  // round.
  it("tells the crew in Telugu the batch joins on release and must not be added before", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json(round)));
    renderPanel("te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() => expect(note).toHaveTextContent(fill(te["health.round.quarantineNote"] ?? "", { count: 4 })));
    const text = note.textContent ?? "";
    expect(text).toContain("4 మేకలు");
    expect(text).toContain("ఆటోమేటిక్‌గా చేరతాయి");
    expect(text).toContain("క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి");
    expect(text).toContain("విడుదలకు ముందు వాటిని చేర్చకండి");
    // The round-1 copy promised the booster from this round; it must be gone.
    expect(text).not.toContain("బూస్టర్ కూడా ఈ రౌండ్‌లోనే వేస్తారు");
    expect(text).not.toMatch(/[A-Za-z]{4,} [a-z]{3,} [a-z]{3,}/);
  });

  it("never promises in English that the round itself gives the quarantine booster", async () => {
    server.use(http.get("/api/health/rounds/42", () => HttpResponse.json({ ...round, quarantine_animals: 2 })));
    renderPanel();
    const note = await screen.findByTestId("round-quarantine-note");
    const text = note.textContent ?? "";
    expect(text).toContain("2 animals in purchase-batch quarantine are not on this list");
    expect(text).toContain("Do not add them before release");
    expect(text).not.toMatch(/round gives the rest|including the booster|booster/i);
  });
});
