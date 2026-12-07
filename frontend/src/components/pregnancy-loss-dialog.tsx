"use client";

/**
 * Record a pregnancy loss (abortion, resorption, or a pregnancy that never
 * was) for a confirmed pregnancy with no kidding: POST
 * /api/breeding/{id}/abort, which needs breeding.manage.
 *
 * Shared by the Breeding register's "Record loss" and, since ui-bug-08, by
 * the Kidding page's overdue rows, where a doe long past her date has often
 * aborted unseen.
 */

import { useState, type FormEvent } from "react";

import { useAbortPregnancyApiBreedingRecordIdAbortPost } from "@/api/generated/endpoints";
import { PregnancyLossInCause, type BreedingRecordOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { enumLabel } from "@/lib/enum-labels";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate } from "@/lib/format";
import {
  gestationCeiling,
  latestPregnancyFactDate,
  pastGestationCeiling,
} from "@/lib/gestation-ceiling";
import { useLanguage, useT, type Language } from "@/lib/i18n";
import { useMutationError } from "@/lib/mutations";
import { toast } from "@/lib/toast";
import { useSingleFlight } from "@/lib/use-single-flight";

/** value → label map for the root `items` prop: without it, Base UI's
 * Select.Value renders the raw enum value in the closed trigger. Labels come
 * from the shared enum-labels map (same vocabulary the record rows render),
 * so the write path never shows SCREAMING_SNAKE codes either. */
const lossCauseItems = (language: Language): Record<string, string> =>
  Object.fromEntries(
    Object.values(PregnancyLossInCause).map((value) => [value, enumLabel("lossCause", value, language)]),
  );
/** Options for the loss-cause select — same catalog as the items map. */
const lossCauseOptions = (language: Language) =>
  Object.values(PregnancyLossInCause).map((value) => ({
    value,
    label: enumLabel("lossCause", value, language),
  }));

export function PregnancyLossDialog({
  record,
  onClose,
  onSaved,
}: {
  record: BreedingRecordOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const mutation = useAbortPregnancyApiBreedingRecordIdAbortPost();
  const saveFlight = useSingleFlight();
  const { language } = useLanguage();
  const t = useT();
  const mutationErrorMessage = useMutationError();
  const earliestLossDate = record.ultrasound_result_date && record.ultrasound_result_date > record.breeding_date ? record.ultrasound_result_date : record.breeding_date;
  // breeding-05: mark_aborted() refuses a loss after the recorded service +
  // 200 days (an estimated service's too: breeding-01 anchors only its
  // kidding window on the confirmation). Computed on every render, never
  // memoised on the day the dialog opened, so the cap moves with the farm's
  // day across midnight; the default is the open day's latest date.
  const latestLossDate = latestPregnancyFactDate(record.breeding_date);
  const lossPastCeiling = pastGestationCeiling(record.breeding_date);
  // An estimated service date can be weeks off (a seller's "four months
  // pregnant"), so past day 200 from it she may still be carrying: her
  // kidding window runs to 200 days after the confirmation (record_kidding,
  // RecordKiddingDialog). Say so rather than "no pregnancy lasts longer".
  const kiddingWindowEnd =
    record.service_date_estimated && record.ultrasound_result_date
      ? gestationCeiling(record.ultrasound_result_date)
      : null;
  const mayStillKid = kiddingWindowEnd !== null && kiddingWindowEnd >= farmToday();
  const [lossDate, setLossDate] = useState(() => latestPregnancyFactDate(record.breeding_date));
  const [cause, setCause] = useState<PregnancyLossInCause>(PregnancyLossInCause.UNKNOWN);
  const [notes, setNotes] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const lossDateError = !lossDate
    ? t("breeding.loss.validation.required")
    : lossDate < earliestLossDate
      ? t("breeding.loss.validation.tooEarly", { date: formatDate(earliestLossDate) })
      : lossDate > latestLossDate
        ? lossPastCeiling
          ? t("breeding.loss.validation.afterCeiling", {
              date: formatDate(gestationCeiling(record.breeding_date)),
              days: farmVocabulary.facts.gestationWindowDays.max,
            })
          : t("breeding.loss.validation.future")
        : null;
  const lossDateDescribedBy =
    [
      lossDateError ? `pregnancy-loss-date-error-${record.id}` : null,
      lossPastCeiling ? `pregnancy-loss-ceiling-hint-${record.id}` : null,
    ]
      .filter(Boolean)
      .join(" ") || undefined;
  const notesError =
    notes.length > 4_000 ? t("breeding.loss.validation.notesTooLong", { max: 4_000 }) : null;
  const saving = mutation.isPending || saveFlight.pending;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lossDateError || notesError) return;
    await saveFlight.run(async () => {
      setFormError(null);
        // Same-farm fence: the write keeps its captured X-Farm-Id, but this
      // continuation must not touch another farm's UI (M-2).
      const stillOwnsFarm = captureFarmScope();
      try {
        await mutation.mutateAsync({
          recordId: record.id,
          data: {
            loss_date: lossDate,
            cause,
            notes: notes.trim() || null,
          },
        });
        if (!stillOwnsFarm()) return;
        toast.success(t("breeding.toast.lossRecorded"), { scope: `breeding:loss:${record.id}` });
        onClose();
        onSaved();
      } catch (err) {
        // L-26: after a farm switch this stale failure must not paint another farm's
        // dialog or toast its error.
        if (!stillOwnsFarm()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        // ui-bug-02-fu: this loss saved on a later try settles this failure.
        toast.error(message, { scope: `breeding:loss:${record.id}` });
      }
    });
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent data-testid="pregnancy-loss-dialog">
        <DialogHeader>
          <DialogTitle>{t("breeding.loss.title")}</DialogTitle>
          <DialogDescription>
            {t("breeding.loss.description", {
              female: t("breeding.noun.femaleCap"),
              doeTag: record.doe_tag ?? `#${record.doe_id}`,
              date: formatDate(record.breeding_date),
            })}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={onSubmit} noValidate>
          <fieldset disabled={saving} className="space-y-4">
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor={`pregnancy-loss-date-${record.id}`}>
              {t("breeding.loss.dateLabel")}
            </Label>
            <Input
              id={`pregnancy-loss-date-${record.id}`}
              type="date"
              min={earliestLossDate}
              max={latestLossDate}
              value={lossDate}
              aria-invalid={Boolean(lossDateError) || undefined}
              aria-describedby={lossDateDescribedBy}
              onChange={(event) => setLossDate(event.target.value)}
            />
            {lossDateError && (
              <p
                id={`pregnancy-loss-date-error-${record.id}`}
                role="alert"
                className="text-sm text-destructive"
              >
                {lossDateError}
              </p>
            )}
            {lossPastCeiling && (
              <p
                id={`pregnancy-loss-ceiling-hint-${record.id}`}
                data-testid="loss-ceiling-hint"
                className="text-xs text-muted-foreground"
              >
                {/* breeding-05: a pregnancy that never was (a false pregnancy)
                    is closed here today, with a note. When the owner's
                    "not pregnant" correction (breeding-04 phase B) lands,
                    point this hint at it instead. */}
                {mayStillKid
                  ? t("breeding.loss.ceilingHintEstimated", {
                      date: formatDate(gestationCeiling(record.breeding_date)),
                      days: farmVocabulary.facts.gestationWindowDays.max,
                      kiddingTo: formatDate(kiddingWindowEnd),
                    })
                  : t("breeding.loss.ceilingHint", {
                      date: formatDate(gestationCeiling(record.breeding_date)),
                      days: farmVocabulary.facts.gestationWindowDays.max,
                    })}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`pregnancy-loss-cause-${record.id}`}>
              {t("breeding.loss.causeLabel")}
            </Label>
            <Select
              value={cause}
              onValueChange={(value) => setCause(value as PregnancyLossInCause)}
              items={lossCauseItems(language)}
            >
              <SelectTrigger id={`pregnancy-loss-cause-${record.id}`} className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {lossCauseOptions(language).map(({ value, label }) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`pregnancy-loss-notes-${record.id}`}>
              {t("breeding.loss.notesLabel")}
            </Label>
            <Textarea
              id={`pregnancy-loss-notes-${record.id}`}
              value={notes}
              maxLength={4_000}
              aria-invalid={Boolean(notesError) || undefined}
              aria-describedby={notesError ? `pregnancy-loss-notes-error-${record.id}` : undefined}
              onChange={(event) => setNotes(event.target.value)}
            />
            {notesError && (
              <p
                id={`pregnancy-loss-notes-error-${record.id}`}
                role="alert"
                className="text-sm text-destructive"
              >
                {notesError}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={saving} onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              variant="destructive"
              disabled={saving || Boolean(lossDateError) || Boolean(notesError)}
            >
              {saving
                ? t("breeding.loss.recording")
                : formError
                  ? t("breeding.loss.retrySubmit")
                  : t("breeding.loss.title")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}
