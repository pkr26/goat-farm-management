"use client";

/**
 * Void a wrong health record (hfu-09). A record is never edited or deleted:
 * POST /api/health/events/{event_id}/void stamps it voided with a reason, and
 * no dose, withdrawal, schedule or round reads it any more.
 *
 * The dialog never predicts the void itself (the parked version did, with a
 * different rule from the server's, and promised duties the void then did
 * not issue): on opening, and again whenever the scope changes, it asks POST
 * /void-preview, which runs the real void and rolls it back. What it shows
 * before the confirmation is what the void will do: the catch-up duty (the
 * ask-again box appears only when there is one, ticked), each dose no duty
 * will ask for and why, the ET vet checks it closes, the movement
 * restriction that stays, and an expense left as booked. A record still
 * holding a medicine withdrawal needs the confirmation that the medicine
 * was not given. After the void it says what the server did.
 *
 * medicine-fu-01: a voided pen tick treatment voids its tick check, skips its
 * recheck, re-treat and buy duties and may move the farm's tick drug back; a
 * voided record given without its prescription skips the vet's review. The
 * preview and the result say so.
 *
 * quarantine-v2 round B, repair 5 (EC18): what the quarantine asks for again
 * (a drench, a tick, mange or tick-fever treatment) is listed the same way,
 * each duty with its goats and its day, before the void and after it; with
 * the ask-again box unticked it is not asked, now or by a later sweep.
 */

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  usePreviewVoidEventApiHealthEventsEventIdVoidPreviewPost,
  useVoidEventApiHealthEventsEventIdVoidPost,
} from "@/api/generated/endpoints";
import type {
  HealthEventOut,
  HealthEventUnaskedOut,
  HealthEventVoidOut,
  HealthEventVoidPreviewOut,
  HealthVoidClosedDutyOut,
  HealthVoidQuarantineDutyOut,
} from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { formatDate } from "@/lib/format";
import { unaskedMessageKey } from "@/lib/health-void";
import { useLanguage, useT, type Language, type TFn } from "@/lib/i18n";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError } from "@/lib/server-error-phrases";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";
import { toast } from "@/lib/toast";
import { useSingleFlight } from "@/lib/use-single-flight";

type VoidScope = "event" | "entry";

/** A voided dose's programme in the worker's language (deworming included;
 * a vaccine on no programme keeps the name the server reports, and a vaccine
 * record that names nothing is "Vaccine"). */
export function voidComponentLabel(name: string, language: Language): string {
  if (name === "Deworming") return enumLabel("eventType", "DEWORMING", language);
  if (name === "VACCINE") return enumLabel("eventType", "VACCINE", language);
  return programmeLabel(name, language);
}

function UnaskedLines({
  lines,
  language,
  t,
}: {
  lines: readonly HealthEventUnaskedOut[];
  language: Language;
  t: TFn;
}) {
  return (
    <>
      {lines.map((row) => (
        <p
          key={`${row.animal_id}-${row.component}-${row.reason}`}
          data-testid={`health-void-unasked-${row.animal_id}`}
          data-reason={row.reason}
          className="text-amber-700 dark:text-amber-300"
        >
          {t(unaskedMessageKey(row.reason), {
            component: voidComponentLabel(row.component, language),
            tag: row.animal_tag,
          })}
        </p>
      ))}
    </>
  );
}

const TICK_DRUG_LABEL = {
  PYRETHROID: "tickCheck.drug.PYRETHROID",
  AMITRAZ: "tickCheck.drug.AMITRAZ",
  VET: "tickCheck.drug.VET",
} as const;

function tickDrugLabel(t: TFn, drug: string | null | undefined): string | null {
  return drug === "PYRETHROID" || drug === "AMITRAZ" || drug === "VET" ? t(TICK_DRUG_LABEL[drug]) : null;
}

/** medicine-fu-01: what a void does to tick checks, their duties, the
 *  farm's tick drug and a prescription review. */
function TickVoidLines({
  outcome,
  t,
}: {
  outcome: Pick<
    HealthEventVoidPreviewOut,
    "tick_checks_voided" | "tick_duties_closed" | "prescription_reviews_closed" | "tick_drug_before" | "tick_drug_after"
  >;
  t: TFn;
}) {
  const checks = outcome.tick_checks_voided ?? [];
  const duties = outcome.tick_duties_closed ?? [];
  const reviews = outcome.prescription_reviews_closed ?? [];
  const before = tickDrugLabel(t, outcome.tick_drug_before);
  const after = tickDrugLabel(t, outcome.tick_drug_after);
  return (
    <>
      {checks.length > 0 ? (
        <p data-testid="health-void-tick-checks">{t("health.void.tickChecksVoided", { count: checks.length })}</p>
      ) : null}
      {duties.length > 0 ? (
        <p data-testid="health-void-tick-duties">{t("health.void.tickDutiesClosed", { count: duties.length })}</p>
      ) : null}
      {before !== null && after !== null && outcome.tick_drug_before !== outcome.tick_drug_after ? (
        <p data-testid="health-void-tick-drug" data-tone="info">
          {t("health.void.tickDrug", { before, after })}
        </p>
      ) : null}
      {reviews.length > 0 ? (
        <p data-testid="health-void-prescription-reviews">{t("health.void.prescriptionReviewsClosed")}</p>
      ) : null}
    </>
  );
}

/** The quarantine duties a void asks for (repair 5): what, whom and when. */
function QuarantineDutyLines({
  duties,
  language,
  t,
}: {
  duties: readonly HealthVoidQuarantineDutyOut[];
  language: Language;
  t: TFn;
}) {
  if (duties.length === 0) return null;
  return (
    <div data-testid="health-void-quarantine-duties">
      <p>{t("quarantine.void.asks")}</p>
      <ul className="list-disc space-y-1 pl-5">
        {duties.map((duty, index) => {
          const said = resolveTaskTitle(
            {
              title: duty.title,
              title_key: duty.title_key ?? null,
              title_args: (duty.title_args ?? {}) as Record<string, unknown>,
              purchase_batch_id: null,
            },
            language,
          );
          const date = formatDate(duty.due_date, language);
          const tags = duty.animal_tags ?? [];
          return (
            <li key={`${duty.title_key ?? duty.title}-${index}`}>
              {tags.every((tag) => said.includes(tag))
                ? t("quarantine.void.askNamed", { duty: said, date })
                : t("quarantine.void.ask", { duty: said, date, tags: tags.join(", ") })}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function VetCheckLines({ duties, t }: { duties: readonly HealthVoidClosedDutyOut[]; t: TFn }) {
  return (
    <>
      {duties.map((duty) => (
        <p key={duty.task_id} data-testid={`health-void-vet-check-${duty.task_id}`}>
          {t("health.void.vetCheckClosed", { tag: duty.animal_tag })}
        </p>
      ))}
    </>
  );
}

export function HealthEventVoidDialog({
  event,
  tag,
  onClose,
}: {
  /** The record to void; the dialog is open while it is set. */
  event: HealthEventOut | null;
  /** The record's animal as the page names it (tag, or a batch label). */
  tag: string;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={event !== null}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
    >
      {event !== null && (
        // Keyed by record: every open starts from a blank form.
        <VoidForm key={event.id} event={event} tag={tag} onClose={onClose} />
      )}
    </Dialog>
  );
}

function VoidForm({
  event,
  tag,
  onClose,
}: {
  event: HealthEventOut;
  tag: string;
  onClose: () => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const queryClient = useQueryClient();
  const previewMutation = usePreviewVoidEventApiHealthEventsEventIdVoidPreviewPost();
  const voidMutation = useVoidEventApiHealthEventsEventIdVoidPost();
  const flight = useSingleFlight();

  const [scope, setScope] = useState<VoidScope>("event");
  const [preview, setPreview] = useState<HealthEventVoidPreviewOut | null>(null);
  const [previewScope, setPreviewScope] = useState<VoidScope | null>(null);
  const [previewFailed, setPreviewFailed] = useState<string | null>(null);
  /** The live records of the entry, from the first preview (scope event). */
  const [entryCount, setEntryCount] = useState<number>(0);
  const [reason, setReason] = useState("");
  const [reasonTouched, setReasonTouched] = useState(false);
  const [askAgain, setAskAgain] = useState(true);
  const [withdrawalConfirmed, setWithdrawalConfirmed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<HealthEventVoidOut | null>(null);

  const { mutateAsync: requestPreview } = previewMutation;
  const runPreview = useCallback(
    async (wanted: VoidScope) => {
      setPreview(null);
      setPreviewScope(null);
      setPreviewFailed(null);
      // A confirmation is a statement about what this preview shows: "not
      // given to {tag}" never stands for the whole entry's goats, and the
      // ask-again choice is made again for the catch-up this scope issues.
      // Every new preview (a scope change, a retry) starts both afresh.
      setWithdrawalConfirmed(false);
      setAskAgain(true);
      const stillOwnsFarm = captureFarmScope();
      try {
        const response = await requestPreview({ eventId: event.id, data: { scope: wanted } });
        if (!stillOwnsFarm()) return;
        if (response.status !== 200) {
          setPreviewFailed(t("health.void.previewFailed"));
          return;
        }
        setPreview(response.data);
        setPreviewScope(wanted);
        if (wanted === "event") setEntryCount(response.data.entry_live_count ?? 0);
      } catch (err) {
        if (!stillOwnsFarm()) return;
        setPreviewFailed(
          err instanceof ApiError && (err.status === 403 || err.status === 409)
            ? mapServerError(t, err.detail, err.status, err.code)
            : t("health.void.previewFailed"),
        );
      }
    },
    [event.id, requestPreview, t],
  );

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the preview is the server's answer for this scope
    void runPreview(scope);
  }, [runPreview, scope]);

  const offersEntry = event.entry_id != null && entryCount > 1;
  const ready = preview !== null && previewScope === scope;
  const asksDuties = ready ? (preview.quarantine_duties ?? []) : [];
  const keepsDuties = ready ? (preview.quarantine_duties_without_ask_again ?? []) : [];
  const offersCatchUp = ready && preview.catch_ups.length > 0;
  const offersAskAgain = offersCatchUp || asksDuties.length > keepsDuties.length;
  const holdsWithdrawal = ready && preview.withdrawal_until != null;
  const reasonMissing = reason.trim() === "";
  const canConfirm =
    ready && !reasonMissing && (!holdsWithdrawal || withdrawalConfirmed) && !flight.pending;
  const askedComponents = ready
    ? [...new Set(preview.catch_ups.flatMap((row) => row.components))]
    : [];

  async function submit() {
    if (!canConfirm || preview === null) return;
    setError(null);
    await flight.run(async () => {
      const stillOwnsFarm = captureFarmScope();
      try {
        const response = await voidMutation.mutateAsync({
          eventId: event.id,
          data: {
            reason: reason.trim(),
            scope,
            ask_again: askAgain,
            lift_withdrawal_acknowledged: holdsWithdrawal && withdrawalConfirmed,
          },
        });
        if (!stillOwnsFarm()) return;
        if (response.status !== 200) return;
        const voided = response.data.voided.length;
        toast.success(
          voided === 1 ? t("health.void.toastOne") : t("health.void.toast", { count: voided }),
        );
        invalidateFarmData(queryClient);
        setResult(response.data);
      } catch (err) {
        if (!stillOwnsFarm()) return;
        setError(
          err instanceof ApiError
            ? mapServerError(t, err.detail, err.status, err.code)
            : t("serverErrors.validationRejected"),
        );
      }
    });
  }

  if (result !== null) {
    const ledgerUnchanged = !result.ledger_adjusted && event.cost != null;
    return (
      <DialogContent className="sm:max-w-lg" data-testid="health-void-dialog">
        <DialogHeader>
          <DialogTitle>{t("health.void.title")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 text-sm" data-testid="health-void-result">
          {(result.catch_ups ?? []).map((row) => (
            <p key={row.task_id ?? row.components.join("+")} data-testid="health-void-catch-up">
              {t("health.void.catchUpCreated", {
                components: row.components
                  .map((name) => voidComponentLabel(name, language))
                  .join(", "),
              })}{" "}
              {row.task_id != null && (
                <Link href={`/health/new?task_id=${row.task_id}`} className="text-primary underline">
                  {t("health.void.catchUpLink")}
                </Link>
              )}
            </p>
          ))}
          <QuarantineDutyLines duties={result.quarantine_duties ?? []} language={language} t={t} />
          <UnaskedLines lines={result.unasked} language={language} t={t} />
          <VetCheckLines duties={result.vet_checks_closed ?? []} t={t} />
          <TickVoidLines outcome={result} t={t} />
          {result.restriction_kept_animal_ids.length > 0 && (
            <p data-testid="health-void-restriction-kept">{t("health.void.restrictionStays")}</p>
          )}
          {ledgerUnchanged && (
            <p data-testid="health-void-ledger-unchanged">{t("health.void.ledgerUnchanged")}</p>
          )}
          <DialogFooter>
            <Button type="button" onClick={onClose}>
              {t("common.close")}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    );
  }

  return (
    <DialogContent className="sm:max-w-lg" data-testid="health-void-dialog">
      <DialogHeader>
        <DialogTitle>{t("health.void.title")}</DialogTitle>
        <DialogDescription>
          {`${formatDate(event.date)} · ${enumLabel("eventType", event.type, language)} · ${tag}`}
          {event.product_name ? ` · ${event.product_name}` : ""}
        </DialogDescription>
      </DialogHeader>
      <form
        noValidate
        className="space-y-4"
        onSubmit={(submitEvent) => {
          submitEvent.preventDefault();
          void submit();
        }}
      >
        <fieldset disabled={flight.pending} className="contents">
          <div className="space-y-1.5">
            <Label htmlFor="health-void-reason">{t("health.void.reasonLabel")}</Label>
            <Textarea
              id="health-void-reason"
              data-testid="health-void-reason"
              value={reason}
              maxLength={255}
              rows={2}
              aria-invalid={(reasonTouched && reasonMissing) || undefined}
              aria-describedby={reasonTouched && reasonMissing ? "health-void-reason-error" : undefined}
              onChange={(change) => setReason(change.target.value)}
              onBlur={() => setReasonTouched(true)}
            />
            {reasonTouched && reasonMissing && (
              <p id="health-void-reason-error" role="alert" className="text-sm text-destructive">
                {t("health.void.reasonRequired")}
              </p>
            )}
          </div>
          {offersEntry && (
            <fieldset className="space-y-1.5">
              <legend className="text-sm font-medium">{t("health.void.scopeLegend")}</legend>
              <Label className="flex items-center gap-2 font-normal">
                <input
                  type="radio"
                  name="health-void-scope"
                  value="event"
                  data-testid="health-void-scope-event"
                  checked={scope === "event"}
                  onChange={() => setScope("event")}
                />
                {t("health.void.scopeEvent", { tag })}
              </Label>
              <Label className="flex items-center gap-2 font-normal">
                <input
                  type="radio"
                  name="health-void-scope"
                  value="entry"
                  data-testid="health-void-scope-entry"
                  checked={scope === "entry"}
                  onChange={() => setScope("entry")}
                />
                {t("health.void.scopeEntry", { count: entryCount })}
              </Label>
            </fieldset>
          )}
          {!ready && previewFailed === null && (
            <p role="status" className="text-sm text-muted-foreground" data-testid="health-void-preview-loading">
              {t("health.void.previewLoading")}
            </p>
          )}
          {previewFailed !== null && (
            <div className="space-y-2" data-testid="health-void-preview-failed">
              <p role="alert" className="text-sm text-destructive">
                {previewFailed}
              </p>
              <Button type="button" size="sm" variant="outline" onClick={() => void runPreview(scope)}>
                {t("common.retry")}
              </Button>
            </div>
          )}
          {ready && (
            <div className="space-y-2 text-sm" data-testid="health-void-preview">
              {offersAskAgain && (
                <div className="space-y-1">
                  <div className="flex items-start gap-2">
                    <Checkbox
                      id="health-void-ask-again"
                      data-testid="health-void-ask-again"
                      checked={askAgain}
                      onCheckedChange={(checked) => setAskAgain(checked === true)}
                    />
                    <Label htmlFor="health-void-ask-again" className="font-normal">
                      {offersCatchUp
                        ? t("health.void.askAgain", {
                            component: askedComponents
                              .map((name) => voidComponentLabel(name, language))
                              .join(", "),
                          })
                        : t("quarantine.void.askAgain")}
                    </Label>
                  </div>
                  <p className="pl-6 text-xs text-muted-foreground">
                    {t(offersCatchUp ? "health.void.askAgainHint" : "quarantine.void.askAgainHint")}
                  </p>
                </div>
              )}
              <QuarantineDutyLines
                duties={askAgain ? asksDuties : keepsDuties}
                language={language}
                t={t}
              />
              <UnaskedLines
                lines={askAgain ? preview.unasked : preview.unasked_without_ask_again}
                language={language}
                t={t}
              />
              <VetCheckLines duties={preview.vet_checks_closed} t={t} />
              <TickVoidLines outcome={preview} t={t} />
              {preview.restriction_kept_animal_ids.length > 0 && (
                <p data-testid="health-void-restriction-kept">{t("health.void.restrictionStays")}</p>
              )}
              {!preview.ledger_adjusted && event.cost != null && (
                <p data-testid="health-void-ledger-unchanged">{t("health.void.ledgerUnchanged")}</p>
              )}
              {holdsWithdrawal && (
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="health-void-withdrawal"
                    data-testid="health-void-withdrawal-confirm"
                    checked={withdrawalConfirmed}
                    onCheckedChange={(checked) => setWithdrawalConfirmed(checked === true)}
                  />
                  <Label htmlFor="health-void-withdrawal" className="font-normal">
                    {scope === "entry"
                      ? t("health.void.withdrawalConfirmEntry", {
                          date: formatDate(preview.withdrawal_until),
                          count: preview.target_count,
                        })
                      : t("health.void.withdrawalConfirm", {
                          date: formatDate(preview.withdrawal_until),
                          tag,
                        })}
                  </Label>
                </div>
              )}
            </div>
          )}
          {error !== null && (
            <p role="alert" className="text-sm text-destructive" data-testid="health-void-error">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t("health.void.keep")}
            </Button>
            <Button
              type="submit"
              variant="destructive"
              data-testid="health-void-submit"
              disabled={!canConfirm}
            >
              {flight.pending ? t("health.void.voiding") : t("health.void.action")}
            </Button>
          </DialogFooter>
        </fieldset>
      </form>
    </DialogContent>
  );
}
