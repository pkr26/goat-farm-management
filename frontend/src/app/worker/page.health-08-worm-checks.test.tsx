/**
 * health-08-worm-checks, verification round 1 repair: a FAMACHA duty on the
 * worker tablet.
 *
 * A FAMACHA duty is a plain duty with no form and no guide: its title is the
 * only instruction the scorer sees, so the card shows the register's nose
 * rule (a runny nose with fever is possible PPR: isolate the goat and tell
 * the owner) in the tablet's language, from the catalog alone, with no
 * request, and keeps its Done and Skip (CAL-FAMACHA).
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";

import { DutyCard } from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const NOSE = {
  en: "runny nose + fever: isolate, report",
  te: "ముక్కు కారుతూ జ్వరం ఉంటే: ఆ మేకను వెంటనే విడదీసి, యజమానికి చెప్పండి",
} as const;

const DUE = new Date().toISOString().slice(0, 10);

const famachaDuty: TaskOut = {
  id: 71,
  title: "FAMACHA and Five Point Check (stored English title)",
  title_key: "famacha_wet_season_round",
  title_args: { due_date: DUE },
  due_date: DUE,
  status: "PENDING",
  category: "FAMACHA",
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
  created_at: "2027-07-15T00:30:00Z",
  created_by_id: null,
  action_url: null,
  requires_form: false,
};

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("a FAMACHA duty card on the tablet (CAL-FAMACHA)", () => {
  for (const language of ["te", "en"] as const) {
    it(`shows the nose rule in ${language}, with Done and Skip, and asks the server nothing`, async () => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
      const requests: string[] = [];
      const onRequest = ({ request }: { request: Request }) => {
        requests.push(request.url);
      };
      server.events.on("request:start", onRequest);
      try {
        render(
          <LanguageProvider>
            <ul>
              <DutyCard
                task={famachaDuty}
                canComplete
                canOpenAction={() => false}
                staleBoard={false}
                busy={false}
                onComplete={vi.fn()}
                onSkip={vi.fn()}
              />
            </ul>
          </LanguageProvider>,
        );
        const card = await screen.findByTestId("worker-duty-71");
        await vi.waitFor(() => expect(card.textContent).toContain(NOSE[language]));
        expect(card.textContent).not.toContain("stored English title");
        expect(screen.getByTestId("complete-71")).toBeEnabled();
        expect(screen.getByTestId("skip-71")).toBeEnabled();
        expect(requests).toEqual([]);
      } finally {
        server.events.removeListener("request:start", onRequest);
      }
    });
  }
});
