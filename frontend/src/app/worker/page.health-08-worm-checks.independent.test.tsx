/**
 * health-08-worm-checks independent verification (round 3): every duty kind
 * this cluster issues, on the worker tablet's duty card.
 *
 * Written by the cluster's independent tester from the register (Q8,
 * CAL-DEWORMING, CAL-FAMACHA, CAL-ECTOPARASITE, LITTER-CHECKS):
 * - the three worm checks (the June-October check of every pen, the
 *   1 February pre-kidding check and the kid-pen count) are herd rounds that
 *   close only through the health form: the card offers its Record button
 *   and no Done or Skip, and names the check in the tablet's language,
 *   month included;
 * - the three FAMACHA kinds and the external-parasite check are plain
 *   duties whose title is the crew's only instruction: the card offers Done
 *   and Skip and shows the whole rule in the tablet's language (the nose
 *   rule, the does' pens' levamisole ban, the sprayer's label cautions).
 * The cards are read from the catalog alone: no request is made. The
 * Telugu strings await the owner's native-speaker review.
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";

import { DutyCard } from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

const DUE = new Date().toISOString().slice(0, 10);

function duty(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title: `Stored English title ${id}`,
    title_key: null,
    title_args: { due_date: DUE },
    due_date: DUE,
    status: "PENDING",
    category: "OTHER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 4,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2027-08-01T00:30:00Z",
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

/** A herd worm check as GET /api/tasks?view=worker sends it. */
function wormCheck(id: number, titleKey: string, month: string): TaskOut {
  return duty(id, {
    title_key: titleKey,
    title_args: { month, year: 2027, due_date: DUE },
    category: "DEWORMING",
    action_url: `/health/new?task_id=${id}`,
    requires_form: true,
  });
}

const MONTHS = {
  August: { en: "August", te: "ఆగస్టు" },
  February: { en: "February", te: "ఫిబ్రవరి" },
  April: { en: "April", te: "ఏప్రిల్" },
} as const;

const WORM_CHECKS = [
  { id: 81, key: "deworming_round", month: "August" },
  { id: 82, key: "prekidding_worm_check", month: "February" },
  { id: 83, key: "kid_pen_worm_count", month: "April" },
] as const;

const NOSE = {
  en: "runny nose + fever: isolate, report",
  te: "ముక్కు కారుతూ జ్వరం ఉంటే: ఆ మేకను వెంటనే విడదీసి, యజమానికి చెప్పండి",
} as const;

const PLAIN = [
  {
    id: 91,
    key: "famacha_round",
    category: "FAMACHA",
    must: { en: [NOSE.en, "from 2 months"], te: [NOSE.te, "2 నెలలు నిండిన"] },
  },
  {
    id: 92,
    key: "famacha_wet_season_round",
    category: "FAMACHA",
    must: { en: [NOSE.en, "from 1 month"], te: [NOSE.te, "1 నెల నిండిన"] },
  },
  {
    id: 93,
    key: "famacha_doe_pens_round",
    category: "FAMACHA",
    must: {
      en: [NOSE.en, "no levamisole near kidding"],
      te: [NOSE.te, "ఈతకు దగ్గరలో ఉన్న తల్లులకు లెవామిసోల్ వద్దు"],
    },
  },
  {
    id: 94,
    key: "ectoparasite_check_round",
    category: "SPRAYING",
    must: {
      en: ["ticks, lice and mange", "9-11 am", "not sick/thirsty", "late-pregnant does: spot only"],
      te: ["9-11 గంటల మధ్య", "జబ్బుగా ఉన్న, దాహంతో ఉన్న మేకలకు ఈ మందు వద్దు"],
    },
  },
] as const;

function renderCard(task: TaskOut, language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return render(
    <LanguageProvider>
      <ul>
        <DutyCard
          task={task}
          canComplete
          canOpenAction={(permission) => permission === "health.manage"}
          staleBoard={false}
          busy={false}
          onComplete={vi.fn()}
          onSkip={vi.fn()}
        />
      </ul>
    </LanguageProvider>,
  );
}

function withNoRequests<T>(run: () => Promise<T>): Promise<{ result: T; requests: string[] }> {
  const requests: string[] = [];
  const onRequest = ({ request }: { request: Request }) => {
    requests.push(request.url);
  };
  server.events.on("request:start", onRequest);
  return run()
    .then((result) => ({ result, requests }))
    .finally(() => server.events.removeListener("request:start", onRequest));
}

describe("a worm check on the tablet is recorded through its form (round 3)", () => {
  for (const language of ["te", "en"] as const) {
    it.each(WORM_CHECKS)(`$key: Record, no Done or Skip, its title and month in ${language}`, async ({ id, key, month }) => {
      const task = wormCheck(id, key, month);
      const { requests } = await withNoRequests(async () => {
        renderCard(task, language);
        const card = await screen.findByTestId(`worker-duty-${id}`);
        await vi.waitFor(() => expect(card.textContent).toContain(MONTHS[month][language]));
        const title = resolveTaskTitle(task, language);
        expect(card.textContent).toContain(title);
        expect(card.textContent).not.toContain("Stored English title");
        const catalog = language === "te" ? te : en;
        const template = catalog[`taskGen.${key}` as keyof typeof en];
        expect(template, key).toBeTruthy();
        // The whole catalog text renders: the part after the month and year.
        expect(title).toContain(String(template).split("— ")[1]);
        const record = screen.getByTestId(`open-form-${id}`);
        expect(record.getAttribute("href")).toContain(`/health/new?task_id=${id}`);
        expect(record.textContent).toContain(
          language === "te" ? te["worker.recordDeworming"] : en["worker.recordDeworming"],
        );
        expect(screen.queryByTestId(`complete-${id}`)).toBeNull();
        expect(screen.queryByTestId(`skip-${id}`)).toBeNull();
      });
      expect(requests).toEqual([]);
    });
  }
});

describe("the plain parasite duties carry their whole rule on the tablet (round 3)", () => {
  for (const language of ["te", "en"] as const) {
    it.each(PLAIN)(`$key: Done and Skip, and its rule in ${language}`, async ({ id, key, category, must }) => {
      const task = duty(id, {
        title_key: key,
        title_args:
          key === "ectoparasite_check_round" ? { month: "October", year: 2027, due_date: DUE } : { due_date: DUE },
        category,
      });
      const { requests } = await withNoRequests(async () => {
        renderCard(task, language);
        const card = await screen.findByTestId(`worker-duty-${id}`);
        await vi.waitFor(() => expect(card.textContent).toContain(must[language][0]));
        for (const phrase of must[language]) {
          expect(card.textContent, phrase).toContain(phrase);
        }
        expect(card.textContent).toContain(resolveTaskTitle(task, language));
        expect(card.textContent).not.toContain("Stored English title");
        expect(screen.getByTestId(`complete-${id}`)).toBeEnabled();
        expect(screen.getByTestId(`skip-${id}`)).toBeEnabled();
        expect(screen.queryByTestId(`open-form-${id}`)).toBeNull();
      });
      expect(requests).toEqual([]);
    });
  }
});
