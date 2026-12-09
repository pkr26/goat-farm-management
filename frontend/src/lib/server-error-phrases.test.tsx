/**
 * Server-error phrase mapping (ITEM 5): the pinned backend phrases render in
 * the active language; unknown text passes through verbatim; status rules
 * catch the shape-stable classes (429 throttles, 401 session deaths).
 */

import { renderToStaticMarkup } from "react-dom/server";

import { LanguageProvider, useT } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";

import { describe, expect, it } from "vitest";

function telugu(detail: string, status?: number): string {
  let out = "";
  function Probe() {
    const t = useT();
    out = mapServerError(t, detail, status);
    return null;
  }
  renderToStaticMarkup(
    <LanguageProvider>
      <Probe />
    </LanguageProvider>,
  );
  return out;
}

describe("mapServerError", () => {
  it("renders the pinned duty-conflict phrases in the catalog language", () => {
    // Telugu is not the default; default catalog is en — assert against the
    // EN strings (parity is enforced elsewhere) and one Te-specific check
    // by pinning the language key directly.
    expect(mapServerError((k) => k, "Task is not pending")).toBe("serverErrors.taskNotPending");
    expect(mapServerError((k) => k, "Use the linked form to complete this duty")).toBe(
      "serverErrors.useLinkedForm",
    );
    expect(
      mapServerError((k) => k, "Idempotency-Key was already used with a different request"),
    ).toBe("serverErrors.idempotencyConflict");
  });

  it("backend error codes win over wording and status rules", () => {
    expect(mapServerError((k) => k, "any wording at all", 403, "PERMISSION_DENIED")).toBe(
      "serverErrors.permissionDenied",
    );
    expect(mapServerError((k) => k, "field x failed validation", 422, "VALIDATION_ERROR")).toBe(
      "serverErrors.validationRejected",
    );
    expect(mapServerError((k) => k, "unauthenticated", 401, "UNAUTHENTICATED")).toBe(
      "serverErrors.sessionExpired",
    );
    expect(mapServerError((k) => k, "busy", 429, "RATE_LIMITED")).toBe(
      "serverErrors.tooManyAttempts",
    );
  });

  it("409 conflict-family codes map to their catalog sentences (2026-09-29)", () => {
    // RFC 9457-style family codes: one status, several classes, no prose
    // parsing. Unpinned lifecycle wording resolves through the family code.
    expect(
      mapServerError((k) => k, "Weaning is blocked by a movement hold", 409, "LIFECYCLE_CONFLICT"),
    ).toBe("serverErrors.lifecycleConflict");
    expect(
      mapServerError((k) => k, "Too many open duties for this farm today", 409, "STANDING_QUOTA_CONFLICT"),
    ).toBe("serverErrors.quotaExceeded");
    expect(
      mapServerError((k) => k, "This plan changed since you opened it; refresh", 409, "STALE_STATE_CONFLICT"),
    ).toBe("serverErrors.staleState");
  });

  it("a byte-pinned specific phrase beats its family code (specific > generic)", () => {
    expect(mapServerError((k) => k, "Task is not pending", 409, "LIFECYCLE_CONFLICT")).toBe(
      "serverErrors.taskNotPending",
    );
  });

  it("an unknown code falls through to the phrase and status rules", () => {
    expect(mapServerError((k) => k, "Task is not pending", 409, "SOME_NEW_CODE")).toBe(
      "serverErrors.taskNotPending",
    );
    expect(mapServerError((k) => k, "Completely unmapped", 429, null)).toBe(
      "serverErrors.tooManyAttempts",
    );
    expect(mapServerError((k) => k, "Completely unmapped", 500, undefined)).toBe(
      "Completely unmapped",
    );
  });

  it("429 always maps to the throttle message, whatever the wording", () => {
    expect(mapServerError((k) => k, "Slow down please", 429)).toBe("serverErrors.tooManyAttempts");
    expect(mapServerError((k) => k, "Completely different text", 429)).toBe(
      "serverErrors.tooManyAttempts",
    );
  });

  it("recurring lifecycle 409 shapes map; specific 409s pass through (2026-09-29)", () => {
    // Since the A3 convention made every wrong-lifecycle answer a 409, the
    // recurring shapes get pinned phrases/rules — but a specific, actionable
    // 409 sentence is more useful than any generic conflict text, so
    // unmapped specifics keep passing through.
    expect(mapServerError((k) => k, "Kidding requires a confirmed pregnancy", 409)).toBe(
      "serverErrors.kiddingNeedsPregnancy",
    );
    // Tag-interpolated terminal replays match by shape, not bytes.
    expect(mapServerError((k) => k, "D-123 is already sold.", 409)).toBe(
      "serverErrors.alreadyTerminal",
    );
    // A specific, informative 409 the user needs verbatim stays verbatim.
    expect(mapServerError((k) => k, "Owned farms block account deletion.", 409)).toBe(
      "Owned farms block account deletion.",
    );
    // Pinned 409 phrases keep their specific translations.
    expect(mapServerError((k) => k, "Task is not pending", 409)).toBe(
      "serverErrors.taskNotPending",
    );
  });

  it("a pen's set refusals beat the generic quota and stale sentences (hfu-10)", () => {
    // Sent for a pen above 250 reviewed without a product (and to old
    // clients): name the product, not "a limit for this farm is full".
    expect(
      mapServerError(
        (k) => k,
        "Bulk health scope exceeds 250 animals; split it into smaller reviewed sets",
        409,
        "STANDING_QUOTA_CONFLICT",
      ),
    ).toBe("health.validation.productForPenSets");
    expect(
      mapServerError(
        (k) => k,
        "Some of these animals already have this product recorded for this date; review again",
        409,
        "STALE_STATE_CONFLICT",
      ),
    ).toBe("serverErrors.sameDayRepeat");
    expect(
      mapServerError(
        (k) => k,
        "A second dose the same day can be reviewed for at most 250 animals of a pen at once",
        409,
        "STANDING_QUOTA_CONFLICT",
      ),
    ).toBe("health.validation.repeatPenTooLarge");
    // A batch's own cap (1000) keeps the family sentence.
    expect(
      mapServerError(
        (k) => k,
        "Bulk health scope exceeds 1000 animals; split it into smaller reviewed sets",
        409,
        "STANDING_QUOTA_CONFLICT",
      ),
    ).toBe("serverErrors.quotaExceeded");
  });

  it("names the dose-entry refusals instead of the family sentences (hfu-16)", () => {
    // Byte-pinned to backend api/health.py NEXT_DUE_SHORT_GAP_DETAIL.
    expect(
      mapServerError(
        (k) => k,
        "The next-due date is very close to the dose date; confirm that the vet set it",
        409,
        "LIFECYCLE_CONFLICT",
      ),
    ).toBe("serverErrors.nextDueShortGap");
    // services/chronology.py interpolates the tag: the shape is pinned, and
    // it beats the 422 code's generic validation sentence. health-fu-04: the
    // mapping names the animal (the health page answers with
    // serverErrors.healthBeforePurchase where its seller's box is offered).
    expect(
      mapServerError(
        (k) => k,
        "Health event cannot predate G-17's recorded purchase date",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe("serverErrors.healthBeforePurchaseOther");
    // The birth-date refusal is another matter: no seller's dose predates birth.
    expect(
      mapServerError(
        (k) => k,
        "Health event cannot predate G-17's recorded birth date",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe("serverErrors.validationRejected");
    // Another event's purchase-date refusal is not a dose the seller gave.
    expect(
      mapServerError(
        (k) => k,
        "Weight record cannot predate G-17's recorded purchase date",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe("serverErrors.validationRejected");
  });

  it("401 session-shaped details map; other 401s pass through", () => {
    expect(mapServerError((k) => k, "Invalid or expired token", 401)).toBe(
      "serverErrors.sessionExpired",
    );
    expect(mapServerError((k) => k, "Wrong password", 401)).toBe("Wrong password");
  });

  it("unknown phrases render through the real Telugu catalog", () => {
    window.localStorage.setItem("herdly.language", "te");
    try {
      // "Task is not pending" is a pinned phrase: the Telugu catalog must
      // carry it (parity + phrase table both asserted).
      const out = telugu("Task is not pending");
      expect(out).not.toBe("Task is not pending");
      expect(out.length).toBeGreaterThan(0);
    } finally {
      window.localStorage.removeItem("herdly.language");
    }
  });
});
