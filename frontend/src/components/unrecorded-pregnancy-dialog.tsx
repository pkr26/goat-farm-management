"use client";

/**
 * breeding-01: record a pregnancy from an off-farm or unrecorded service.
 *
 * A doe bought already pregnant at the market, or covered by the seller's or
 * a neighbour's buck, never had a service the farm could record. This dialog
 * records her pregnancy as confirmed from an estimated service date
 * (POST /api/breeding/unrecorded-service). The crew rarely knows that date,
 * so the helper turns what they do know (the service date, the seller's
 * "months pregnant", an expected kidding date or a scan's foetal age) into
 * it, and shows the expected kidding, her gestation day today and where she
 * goes before anything is saved.
 *
 * A manager may record it only for a doe bought already pregnant (an estimate
 * before her purchase date) with no herd buck named; anything else is the
 * owner's decision, which the server enforces too.
 *
 * breeding-fu-01: the owner names the herd sire from every male in the herd
 * on the estimated service date (kind "herd_sire_of_record"), not through
 * the mating picker, whose weight and pen gates hid an onboarded buck weighed
 * only at the import; a doe under about 5 months old on the estimate asks for
 * a check before saving; and the POST carries an Idempotency-Key, so a retry
 * replays the first record.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  breedingCandidatesApiBreedingCandidatesGet,
  useRecordUnrecordedServiceApiBreedingUnrecordedServicePost,
} from "@/api/generated/endpoints";
import {
  BreedingCandidatePicker,
  departedOnOf,
  effectiveDobOf,
  looksLatePregnantOf,
  pregnancyFactsOf,
  tagNumberOf,
} from "@/components/breeding-candidate-picker";
import type { RemotePickerOption } from "@/components/remote-picker";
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { enumLabel } from "@/lib/enum-labels";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { farmToday, formatDate } from "@/lib/format";
import { useLanguage, useT } from "@/lib/i18n";
import { useMutationError } from "@/lib/mutations";
import {
  ESTIMATE_MODES,
  MAX_GESTATION_DAYS,
  MIN_CONFIRMATION_GESTATION_DAYS,
  estimateProblem,
  estimateServiceDate,
  expectedKiddingFrom,
  gestationDayOn,
  needsOwner,
  pregnancyBucketFor,
  youngDoeMonthsOn,
  type EstimateMode,
} from "@/lib/pregnancy-estimate";
import { toast } from "@/lib/toast";
import { useSingleFlight } from "@/lib/use-single-flight";

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** A doe the page asks the dialog to start with (the animal profile's link). */
export interface PregnancyDoePrefill {
  id: number;
  tag: string;
}

type SireMode = "offFarm" | "herd";

/** quarantine-v2 round B, repair 5 (IR39): whose word the stage rests on. Only
 * the vet's own look or a scan ends the arrival check's "late in pregnancy"
 * look (no PPR vaccine, no levamisole); the seller's word never does. */
const CONFIRMED_BY = ["SELLER_WORD", "VET", "SCAN"] as const;
type ConfirmedBy = (typeof CONFIRMED_BY)[number];

export function UnrecordedPregnancyDialog({
  open,
  onOpenChange,
  isOwner,
  prefill,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  isOwner: boolean;
  prefill: PregnancyDoePrefill | null;
  onSaved: () => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const mutationErrorMessage = useMutationError();
  const mutation = useRecordUnrecordedServiceApiBreedingUnrecordedServicePost();
  const flight = useSingleFlight();
  const femaleNoun = t("breeding.noun.female");
  const maleNoun = t("breeding.noun.male");
  const today = farmToday();

  const [doeOption, setDoeOption] = useState<RemotePickerOption | null>(null);
  const [doeId, setDoeId] = useState("");
  const [mode, setMode] = useState<EstimateMode>("monthsPregnant");
  const [serviceDate, setServiceDate] = useState("");
  const [months, setMonths] = useState("");
  const [expectedKidding, setExpectedKidding] = useState("");
  const [foetalAge, setFoetalAge] = useState("");
  const [confirmedOn, setConfirmedOn] = useState(today);
  const [kidCount, setKidCount] = useState("");
  const [confirmedBy, setConfirmedBy] = useState<ConfirmedBy | null>(null);
  const [sireMode, setSireMode] = useState<SireMode>("offFarm");
  const [sireNote, setSireNote] = useState("");
  const [sireBreed, setSireBreed] = useState("");
  const [buckId, setBuckId] = useState("");
  const [buckOption, setBuckOption] = useState<RemotePickerOption | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // breeding-fu-01: the young-doe check is ticked for one doe and one
  // estimate; choosing another of either asks again.
  const [youngDoeCheckedFor, setYoungDoeCheckedFor] = useState<string | null>(null);

  // The profile's link names the doe; her purchase date and pen come from the
  // same candidate list the picker reads, so an ineligible doe is not offered.
  const prefillQuery = useQuery({
    queryKey: ["pregnancy-record-prefill", prefill?.id ?? null, prefill?.tag ?? null],
    enabled: open && prefill !== null && doeId === "",
    queryFn: async () => {
      if (prefill === null) return null;
      const response = await breedingCandidatesApiBreedingCandidatesGet({
        kind: "pregnancy_record",
        q: prefill.tag.slice(0, 60),
        limit: 50,
        offset: 0,
      });
      if (response.status !== 200) throw new Error("Could not load the doe.");
      return response.data.candidates.find((candidate) => candidate.id === prefill.id) ?? null;
    },
  });
  const prefillCandidate = prefillQuery.data ?? null;
  const prefillOption: RemotePickerOption | null =
    prefillCandidate !== null
      ? ({
          value: String(prefillCandidate.id),
          label: prefillCandidate.tag_number,
          purchaseDate: prefillCandidate.purchase_date ?? null,
          currentBucket: prefillCandidate.current_bucket ?? null,
          effectiveDob: prefillCandidate.effective_dob ?? null,
          looksLatePregnant: prefillCandidate.looks_late_pregnant === true,
        } as RemotePickerOption)
      : null;
  const effectiveDoeId = doeId || (prefillOption?.value ?? "");
  const effectiveDoeOption =
    doeOption?.value === effectiveDoeId ? doeOption : (prefillOption ?? doeOption);
  const prefillIneligible =
    prefill !== null && doeId === "" && prefillQuery.isSuccess && prefillCandidate === null;
  const { purchaseDate, currentBucket, effectiveDob: doeDob } = pregnancyFactsOf(effectiveDoeOption);
  const inQuarantine = currentBucket === "QUARANTINE";

  const estimate = estimateServiceDate(mode, {
    confirmedOn,
    serviceDate,
    monthsPregnant: months.trim() === "" ? null : Number(months),
    expectedKidding,
    foetalAgeDays: foetalAge.trim() === "" ? null : Number(foetalAge),
  });
  const confirmedValid = ISO_DATE.test(confirmedOn);
  const problem =
    estimate !== null && confirmedValid
      ? estimateProblem(estimate, confirmedOn, today, purchaseDate)
      : null;
  const namesHerdBuck = isOwner && sireMode === "herd";
  const ownerOnly = effectiveDoeId !== "" && needsOwner(estimate, purchaseDate, namesHerdBuck);
  const blockedForManager = ownerOnly && !isOwner;

  const modeInputError = (() => {
    if (estimate !== null) return null;
    if (mode === "monthsPregnant") return t("breeding.pregnancy.validation.months");
    if (mode === "foetalAge") return t("breeding.pregnancy.validation.foetalAge");
    return t("breeding.pregnancy.validation.dateRequired");
  })();
  const estimateError = (() => {
    switch (problem) {
      case "afterConfirmation":
        return t("breeding.pregnancy.validation.afterConfirmation");
      case "tooSoonToConfirm":
        return t("breeding.pregnancy.validation.tooSoonToConfirm", {
          days: MIN_CONFIRMATION_GESTATION_DAYS,
        });
      case "tooLongAgo":
        return t("breeding.pregnancy.validation.tooLongAgo", { days: MAX_GESTATION_DAYS });
      default:
        return null;
    }
  })();
  const confirmedError = !confirmedValid
    ? t("breeding.pregnancy.validation.dateRequired")
    : problem === "confirmedInFuture"
      ? t("breeding.pregnancy.validation.future")
      : problem === "confirmedBeforePurchase" && purchaseDate !== null
        ? t("breeding.pregnancy.validation.confirmedBeforePurchase", {
            date: formatDate(purchaseDate, language),
          })
        : null;
  const doeError =
    effectiveDoeId === "" ? t("breeding.pregnancy.validation.selectDoe", { noun: femaleNoun }) : null;
  // breeding-fu-01: a buck picked for one estimate may fall outside his time
  // in the herd once the estimate moves (born on or after it, or gone by it);
  // the server refuses him (409, serverErrors.sireNotInHerd), so say it here.
  const pickedBuck = buckOption?.value === buckId ? buckOption : null;
  const buckDepartedOn = departedOnOf(pickedBuck);
  const buckDob = effectiveDobOf(pickedBuck);
  const buckOutsideHerd =
    namesHerdBuck &&
    pickedBuck !== null &&
    estimate !== null &&
    ((buckDepartedOn !== null && buckDepartedOn <= estimate) ||
      (buckDob !== null && buckDob >= estimate));
  const buckError =
    namesHerdBuck && buckId === ""
      ? t("breeding.pregnancy.validation.selectBuck", { noun: maleNoun })
      : buckOutsideHerd
        ? t("serverErrors.sireNotInHerd", { tag: tagNumberOf(pickedBuck) ?? pickedBuck?.label ?? "" })
        : null;
  // breeding-fu-01: how old she was on the estimate, when under about 5
  // months: a soft check the owner ticks before saving.
  const youngDoeMonths = effectiveDoeId !== "" ? youngDoeMonthsOn(doeDob, estimate) : null;
  const youngDoeKey = youngDoeMonths !== null ? `${effectiveDoeId}:${estimate}` : null;
  const youngDoeChecked = youngDoeKey !== null && youngDoeCheckedFor === youngDoeKey;
  const youngDoeUnchecked = youngDoeKey !== null && !youngDoeChecked;
  // Repair 5 (IR39): while her arrival look stands, whose word her stage is
  // decides whether the look ends, so it is never left unsaid.
  const wordError =
    looksLatePregnantOf(effectiveDoeOption) && confirmedBy === null
      ? t("breeding.pregnancy.validation.confirmedBy")
      : null;
  const hasErrors = Boolean(
    doeError || modeInputError || estimateError || confirmedError || buckError || wordError || youngDoeUnchecked,
  );

  const preview =
    estimate !== null && problem === null
      ? (() => {
          const day = gestationDayOn(estimate, today);
          return {
            estimate,
            expectedKidding: expectedKiddingFrom(estimate),
            day,
            bucket: pregnancyBucketFor(day),
          };
        })()
      : null;

  function reset() {
    setDoeOption(null);
    setDoeId("");
    setMode("monthsPregnant");
    setServiceDate("");
    setMonths("");
    setExpectedKidding("");
    setFoetalAge("");
    setConfirmedOn(farmToday());
    setKidCount("");
    setConfirmedBy(null);
    setSireMode("offFarm");
    setSireNote("");
    setSireBreed("");
    setBuckId("");
    setBuckOption(null);
    setSubmitted(false);
    setFormError(null);
    setYoungDoeCheckedFor(null);
  }

  async function onSubmit() {
    setSubmitted(true);
    if (hasErrors || blockedForManager || estimate === null) return;
    await flight.run(async () => {
      setFormError(null);
      const stillOwnsFarm = captureFarmScope();
      try {
        await mutation.mutateAsync({
          data: {
            doe_id: Number(effectiveDoeId),
            estimated_service_date: estimate,
            confirmed_on: confirmedOn,
            ...(kidCount ? { kid_count: Number(kidCount) } : {}),
            ...(confirmedBy !== null ? { confirmed_by: confirmedBy } : {}),
            ...(namesHerdBuck
              ? { buck_id: Number(buckId) }
              : {
                  ...(sireNote.trim() ? { external_sire_note: sireNote.trim() } : {}),
                  ...(sireBreed.trim() ? { external_sire_breed: sireBreed.trim() } : {}),
                }),
          },
        });
        if (!stillOwnsFarm()) return;
        toast.success(t("breeding.pregnancy.toast"), { scope: `breeding:pregnancy:${effectiveDoeId}` });
        reset();
        onOpenChange(false);
        onSaved();
      } catch (err) {
        if (!stillOwnsFarm()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        // ui-bug-02-fu: this doe's pregnancy saved on a later try settles this
        // failure; another doe's does not.
        toast.error(message, { scope: `breeding:pregnancy:${effectiveDoeId}` });
      }
    });
  }

  const saving = flight.pending;
  const shown = (error: string | null) => (submitted ? error : null);
  const modeInputId = `pregnancy-${mode}`;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && saving) return;
        if (!next) setFormError(null);
        onOpenChange(next);
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl" data-testid="pregnancy-dialog">
        <DialogHeader>
          <DialogTitle>{t("breeding.pregnancy.title")}</DialogTitle>
          <DialogDescription>{t("breeding.pregnancy.description")}</DialogDescription>
        </DialogHeader>
        <form
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void onSubmit();
          }}
        >
          <fieldset disabled={saving} className="space-y-4">
            {formError && (
              <p role="alert" className="text-sm text-destructive">
                {formError}
              </p>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="pregnancy-doe">
                {t("breeding.pregnancy.doeLabel", { noun: t("breeding.noun.femaleCap") })}
              </Label>
              <BreedingCandidatePicker
                id="pregnancy-doe"
                kind="pregnancy_record"
                value={effectiveDoeId}
                onValueChange={setDoeId}
                onOptionChange={setDoeOption}
                selectedOption={
                  effectiveDoeOption?.value === effectiveDoeId ? effectiveDoeOption : null
                }
                placeholder={t("breeding.form.selectFemalePlaceholder", { noun: femaleNoun })}
                dialogTitle={t("breeding.pregnancy.doeTitle", { noun: femaleNoun })}
                aria-invalid={Boolean(shown(doeError)) || undefined}
                aria-describedby={shown(doeError) ? "pregnancy-doe-error" : undefined}
              />
              {prefillIneligible && (
                <p data-testid="pregnancy-prefill-ineligible" className="text-sm text-muted-foreground">
                  {t("breeding.pregnancy.prefillIneligible", {
                    noun: femaleNoun,
                    tag: prefill?.tag ?? "",
                  })}
                </p>
              )}
              {shown(doeError) && (
                <p id="pregnancy-doe-error" role="alert" className="text-sm text-destructive">
                  {doeError}
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="pregnancy-confirmed-on">{t("breeding.pregnancy.confirmedOnLabel")}</Label>
              <Input
                id="pregnancy-confirmed-on"
                data-testid="pregnancy-confirmed-on"
                type="date"
                max={today}
                min={purchaseDate ?? undefined}
                value={confirmedOn}
                onChange={(event) => setConfirmedOn(event.target.value)}
                aria-invalid={Boolean(shown(confirmedError)) || undefined}
                aria-describedby="pregnancy-confirmed-on-hint"
              />
              <p id="pregnancy-confirmed-on-hint" className="text-xs text-muted-foreground">
                {t("breeding.pregnancy.confirmedOnHint")}
              </p>
              {shown(confirmedError) && (
                <p role="alert" className="text-sm text-destructive">
                  {confirmedError}
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label>{t("breeding.pregnancy.confirmedByLabel")}</Label>
              <div
                role="radiogroup"
                aria-label={t("breeding.pregnancy.confirmedByLabel")}
                aria-describedby="pregnancy-confirmed-by-hint"
                className="grid gap-2 sm:grid-cols-3"
              >
                {CONFIRMED_BY.map((value) => (
                  <label
                    key={value}
                    className="flex cursor-pointer items-center gap-2 rounded-lg border p-2.5 text-sm transition has-[input:checked]:border-primary"
                  >
                    <input
                      type="radio"
                      name="pregnancy-confirmed-by"
                      value={value}
                      data-testid={`pregnancy-confirmed-by-${value}`}
                      checked={confirmedBy === value}
                      onChange={() => setConfirmedBy(value)}
                      className="accent-primary"
                    />
                    {t(`breeding.pregnancy.confirmedBy.${value}`)}
                  </label>
                ))}
              </div>
              <p id="pregnancy-confirmed-by-hint" className="text-xs text-muted-foreground">
                {t("breeding.pregnancy.confirmedByHint")}
              </p>
              {shown(wordError) && (
                <p role="alert" data-testid="pregnancy-confirmed-by-error" className="text-sm text-destructive">
                  {wordError}
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label>{t("breeding.pregnancy.modeLabel")}</Label>
              <div
                role="radiogroup"
                aria-label={t("breeding.pregnancy.modeLabel")}
                className="grid gap-2 sm:grid-cols-2"
              >
                {ESTIMATE_MODES.map((value) => (
                  <label
                    key={value}
                    className="flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 text-left transition has-[input:checked]:border-primary"
                  >
                    <input
                      type="radio"
                      name="pregnancy-mode"
                      value={value}
                      data-testid={`pregnancy-mode-${value}`}
                      checked={mode === value}
                      onChange={() => setMode(value)}
                      className="mt-1 accent-primary"
                    />
                    <span>
                      <span className="block text-sm font-medium">
                        {t(`breeding.pregnancy.mode.${value}`)}
                      </span>
                      <span className="block text-xs text-muted-foreground">
                        {t(`breeding.pregnancy.mode.${value}Hint`)}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            </div>

            <div className="space-y-1.5">
              {mode === "serviceDate" && (
                <>
                  <Label htmlFor={modeInputId}>{t("breeding.pregnancy.serviceDateLabel")}</Label>
                  <Input
                    id={modeInputId}
                    data-testid="pregnancy-service-date"
                    type="date"
                    max={today}
                    value={serviceDate}
                    onChange={(event) => setServiceDate(event.target.value)}
                  />
                </>
              )}
              {mode === "monthsPregnant" && (
                <>
                  <Label htmlFor={modeInputId}>{t("breeding.pregnancy.monthsLabel")}</Label>
                  <Input
                    id={modeInputId}
                    data-testid="pregnancy-months"
                    type="number"
                    inputMode="decimal"
                    min="0.5"
                    max="6"
                    step="0.5"
                    value={months}
                    onChange={(event) => setMonths(event.target.value)}
                  />
                </>
              )}
              {mode === "expectedKidding" && (
                <>
                  <Label htmlFor={modeInputId}>{t("breeding.pregnancy.expectedKiddingLabel")}</Label>
                  <Input
                    id={modeInputId}
                    data-testid="pregnancy-expected-kidding"
                    type="date"
                    value={expectedKidding}
                    onChange={(event) => setExpectedKidding(event.target.value)}
                  />
                </>
              )}
              {mode === "foetalAge" && (
                <>
                  <Label htmlFor={modeInputId}>{t("breeding.pregnancy.foetalAgeLabel")}</Label>
                  <Input
                    id={modeInputId}
                    data-testid="pregnancy-foetal-age"
                    type="number"
                    inputMode="numeric"
                    min="1"
                    max="160"
                    step="1"
                    value={foetalAge}
                    onChange={(event) => setFoetalAge(event.target.value)}
                  />
                </>
              )}
              {(shown(modeInputError) ?? estimateError) && (
                <p role="alert" data-testid="pregnancy-estimate-error" className="text-sm text-destructive">
                  {shown(modeInputError) ?? estimateError}
                </p>
              )}
            </div>

            {preview && (
              <div
                data-testid="pregnancy-preview"
                data-bucket={inQuarantine ? "QUARANTINE" : preview.bucket}
                className="space-y-1 rounded-lg border bg-muted/40 p-3 text-sm"
              >
                <p className="font-medium">{t("breeding.pregnancy.preview.title")}</p>
                <p data-testid="pregnancy-estimate">
                  {t("breeding.pregnancy.preview.estimate", {
                    date: formatDate(preview.estimate, language),
                  })}
                </p>
                <p data-testid="pregnancy-ekd">
                  {t("breeding.pregnancy.preview.expectedKidding", {
                    date: formatDate(preview.expectedKidding, language),
                  })}
                </p>
                {/* breeding-fu-02: her kidding-due duty keeps the expected
                    kidding date (pre-kidding duties move up to today; it
                    does not), so it opens already overdue. */}
                {preview.expectedKidding < today && (
                  <p
                    data-testid="pregnancy-ekd-passed"
                    data-tone="warning"
                    className="font-medium text-warning-tint-foreground"
                  >
                    {t("breeding.pregnancy.preview.ekdPassed", {
                      date: formatDate(preview.expectedKidding, language),
                    })}
                  </p>
                )}
                <p data-testid="pregnancy-gestation-day" className="tabular-nums">
                  {t("breeding.pregnancy.preview.gestationDay", { day: preview.day })}
                </p>
                {effectiveDoeId !== "" && (
                  <p data-testid="pregnancy-placement">
                    {inQuarantine
                      ? t("breeding.pregnancy.preview.staysInQuarantine")
                      : t("breeding.pregnancy.preview.movesTo", {
                          bucket: enumLabel("bucket", preview.bucket, language),
                        })}
                  </p>
                )}
                <p className="text-muted-foreground">{t("breeding.pregnancy.preview.duties")}</p>
              </div>
            )}

            {youngDoeMonths !== null && youngDoeKey !== null && (
              <div
                data-testid="pregnancy-young-doe"
                data-tone="warning"
                aria-live="polite"
                className="space-y-2 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                <p id="pregnancy-young-doe-warning" className="font-medium">
                  {t("breeding.pregnancy.youngDoeConfirm", { months: youngDoeMonths })}
                </p>
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="pregnancy-young-doe-confirm"
                    data-testid="pregnancy-young-doe-confirm"
                    checked={youngDoeChecked}
                    aria-describedby="pregnancy-young-doe-warning"
                    aria-invalid={(submitted && youngDoeUnchecked) || undefined}
                    onCheckedChange={(checked) =>
                      setYoungDoeCheckedFor(checked === true ? youngDoeKey : null)
                    }
                  />
                  <Label htmlFor="pregnancy-young-doe-confirm" className="font-normal">
                    {t("breeding.pregnancy.youngDoeChecked")}
                  </Label>
                </div>
              </div>
            )}

            <div className="space-y-1.5">
              <Label htmlFor="pregnancy-kid-count">{t("breeding.pregnancy.kidCountLabel")}</Label>
              <select
                id="pregnancy-kid-count"
                data-testid="pregnancy-kid-count"
                value={kidCount}
                onChange={(event) => setKidCount(event.target.value)}
                className="h-9 w-full rounded-md border bg-background px-3 text-sm"
              >
                <option value="">{t("breeding.pregnancy.kidCountUnknown")}</option>
                {Array.from({ length: farmVocabulary.facts.maxLitterSize }, (_, index) => (
                  <option key={index + 1} value={String(index + 1)}>
                    {index + 1}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1.5">
              <Label>{t("breeding.pregnancy.sireLabel")}</Label>
              <div role="radiogroup" aria-label={t("breeding.pregnancy.sireLabel")} className="grid gap-2 sm:grid-cols-2">
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 has-[input:checked]:border-primary">
                  <input
                    type="radio"
                    name="pregnancy-sire"
                    data-testid="pregnancy-sire-offfarm"
                    checked={sireMode === "offFarm"}
                    onChange={() => setSireMode("offFarm")}
                    className="mt-1 accent-primary"
                  />
                  <span className="text-sm">{t("breeding.pregnancy.sireOffFarm", { noun: maleNoun })}</span>
                </label>
                {isOwner && (
                  <label className="flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 has-[input:checked]:border-primary">
                    <input
                      type="radio"
                      name="pregnancy-sire"
                      data-testid="pregnancy-sire-herd"
                      checked={sireMode === "herd"}
                      onChange={() => setSireMode("herd")}
                      className="mt-1 accent-primary"
                    />
                    <span className="text-sm">{t("breeding.pregnancy.sireHerd", { noun: maleNoun })}</span>
                  </label>
                )}
              </div>
            </div>

            {namesHerdBuck ? (
              <div className="space-y-1.5">
                <Label htmlFor="pregnancy-buck">{t("breeding.pregnancy.buckLabel", { noun: maleNoun })}</Label>
                <BreedingCandidatePicker
                  id="pregnancy-buck"
                  kind="herd_sire_of_record"
                  asOf={preview?.estimate ?? undefined}
                  value={buckId}
                  onValueChange={setBuckId}
                  onOptionChange={setBuckOption}
                  selectedOption={pickedBuck}
                  placeholder={t("breeding.form.selectMalePlaceholder", { noun: maleNoun })}
                  dialogTitle={t("breeding.pregnancy.herdSireTitle", {
                    date: preview ? formatDate(preview.estimate, language) : "",
                  })}
                  disabled={preview === null}
                  aria-invalid={Boolean(buckOutsideHerd ? buckError : shown(buckError)) || undefined}
                  aria-describedby={
                    (buckOutsideHerd ? buckError : shown(buckError)) ? "pregnancy-buck-error" : undefined
                  }
                />
                <p className="text-xs text-muted-foreground">{t("breeding.pregnancy.buckHint", { noun: maleNoun })}</p>
                {(buckOutsideHerd ? buckError : shown(buckError)) && (
                  <p
                    id="pregnancy-buck-error"
                    role="alert"
                    data-testid="pregnancy-buck-error"
                    className="text-sm text-destructive"
                  >
                    {buckError}
                  </p>
                )}
              </div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="pregnancy-sire-note">
                    {t("breeding.pregnancy.sireNoteLabel", { noun: maleNoun })}
                  </Label>
                  <Input
                    id="pregnancy-sire-note"
                    data-testid="pregnancy-sire-note"
                    maxLength={120}
                    placeholder={t("breeding.pregnancy.sireNotePlaceholder")}
                    value={sireNote}
                    onChange={(event) => setSireNote(event.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="pregnancy-sire-breed">
                    {t("breeding.pregnancy.sireBreedLabel", { noun: maleNoun })}
                  </Label>
                  <Input
                    id="pregnancy-sire-breed"
                    data-testid="pregnancy-sire-breed"
                    maxLength={80}
                    placeholder={farmVocabulary.defaultBreed}
                    value={sireBreed}
                    onChange={(event) => setSireBreed(event.target.value)}
                  />
                </div>
              </div>
            )}

            {blockedForManager && (
              <p role="status" data-testid="pregnancy-owner-only" className="text-sm text-destructive">
                {t("breeding.pregnancy.ownerOnly")}
              </p>
            )}

            <DialogFooter>
              <Button
                type="submit"
                data-testid="pregnancy-submit"
                disabled={saving || blockedForManager}
              >
                {saving
                  ? t("breeding.form.saving")
                  : formError
                    ? t("breeding.pregnancy.retry")
                    : t("breeding.pregnancy.submit")}
              </Button>
            </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}
