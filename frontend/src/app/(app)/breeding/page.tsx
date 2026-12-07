"use client";

/** Breeding records — parity with v1's breeding/list.html (+ new/ultrasound as dialogs). */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Baby, CircleCheckBig, Clock, HeartHandshake, Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Controller, useForm, useWatch, type FieldPath } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  useAbortPregnancyApiBreedingRecordIdAbortPost,
  useBreedingListApiBreedingGet,
  useCreateBreedingApiBreedingPost,
  useGetBreedingRecordApiBreedingRecordIdGet,
  useSubmitUltrasoundApiBreedingRecordIdUltrasoundPost,
} from "@/api/generated/endpoints";
import {
  PregnancyLossInCause,
  UltrasoundInResult,
  type BreedingCandidateAvailabilityOut,
  type BreedingRecordOut,
  type UltrasoundIn,
} from "@/api/generated/models";
import { BreedingCandidatePicker, departedOnOf } from "@/components/breeding-candidate-picker";
import type { RemotePickerOption } from "@/components/remote-picker";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PaginationControls } from "@/components/pagination-controls";
import { StatusBadge } from "@/components/status-badge";
import {
  UnrecordedPregnancyDialog,
  type PregnancyDoePrefill,
} from "@/components/unrecorded-pregnancy-dialog";
import { Badge } from "@/components/ui/badge";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError,
  apiValidationErrors,
  applyApiValidationToForm,
  } from "@/lib/api-client";
import { semenSireName, sireDisplay } from "@/lib/breeding-sire";
import { enumLabel } from "@/lib/enum-labels";
import { useLanguage, useT, type Language, type MessageKey, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { useMutationError } from "@/lib/mutations";
import { addDays, daysBetween, farmToday, formatDate } from "@/lib/format";
import {
  gestationCeiling,
  latestPregnancyFactDate,
  latestPregnantScanDate,
  pastGestationCeiling,
} from "@/lib/gestation-ceiling";
import { GESTATION_DAYS } from "@/lib/pregnancy-estimate";
import {
  RECHECK_DEFAULT_DAYS,
  RECHECK_LATEST_GESTATION_DAY,
  defaultRecheckDate,
  firstPlannedCheckDate,
  latestRecheckDate,
  plannedCheckDate,
} from "@/lib/pregnancy-recheck";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";
import { PageSkeleton } from "@/components/skeletons";

/** Deep-link ids arrive as raw query strings; anything that is not a positive
 * safe integer is ignored. */
function parsePositiveId(raw: string | null): number | null {
  if (raw === null || !/^\d+$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}



/** Mirrors services/breeding.py: standing heat ends within ~1 day of the
 * service and the next heat cannot return before ~18 days, so a not-pregnant
 * result dated strictly between them reports an unobservable event. */
const STANDING_HEAT_DAYS = 1;
const EARLIEST_RETURN_TO_HEAT_DAYS = 18;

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

function OutcomeBadge({ outcome, language }: { outcome: string; language: Language }) {
  return (
    <StatusBadge status={outcome}>
      {enumLabel("outcome", outcome, language)}
    </StatusBadge>
  );
}

/** breeding-01: a pregnancy recorded from an off-farm or unrecorded service
 * carries an estimated service date, not an observed one. */
function EstimatedDateBadge({ record }: { record: BreedingRecordOut }) {
  const t = useT();
  if (!record.service_date_estimated) return null;
  return (
    <Badge
      variant="secondary"
      data-testid="breeding-estimated-badge"
      title={t("breeding.pregnancy.estimatedBadgeHint")}
      className="ml-1.5"
    >
      {t("breeding.pregnancy.estimatedBadge")}
    </Badge>
  );
}

/** The register's cycle cell: an estimated pregnancy is no herd heat cycle. */
function cycleText(record: BreedingRecordOut): string {
  return record.service_date_estimated ? "—" : String(record.heat_cycle_number);
}

/** breeding-09 (fe-livestock-7): the register's sire. Only a herd buck has a
 * profile to link; a legacy AI service shows its semen buck (or that none was
 * recorded) and an off-farm service says so, as plain text, so no record reads
 * "Buck #null" or links /animals/null. A non-natural service also carries its
 * method chip. */
function SireLabel({
  record,
  canViewAnimals,
}: {
  record: BreedingRecordOut;
  canViewAnimals: boolean;
}) {
  const t = useT();
  const { language } = useLanguage();
  const sire = sireDisplay(record, t, language);
  return (
    <span
      data-testid="breeding-sire"
      data-sire-kind={sire.kind}
      className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-1"
    >
      {sire.href !== null && canViewAnimals ? (
        <Link href={sire.href} className="text-primary underline">
          {sire.label}
        </Link>
      ) : (
        sire.label
      )}
      {sire.methodLabel !== null && (
        <Badge variant="secondary" data-testid="breeding-method-chip" data-method={record.method}>
          {sire.methodLabel}
        </Badge>
      )}
    </span>
  );
}

/** Exported for direct schema-level testing of the inline gates. The
 * messages resolve through the i18n catalog, so the factory takes the
 * caller's `t` and the mounted dialog rebuilds it whenever the active
 * language changes (health.buildEventSchema precedent). */
export const buildBreedingSchema = (t: TFn) =>
  z
  .object({
    doe_id: z
      .string()
      .min(1, t("breeding.validation.selectFemale", { noun: t("breeding.noun.female") })),
    // Buck is required for natural service; AI methods name a semen bull.
    buck_id: z.string(),
    method: z.enum(["NATURAL", "AI", "AI_SEXED"]),
    semen_sire_name: z.string().trim().max(120).optional(),
    breeding_date: z
      .string()
      .regex(
        /^\d{4}-\d{2}-\d{2}$/,
        t("breeding.validation.dateInvalid"),
      )
      .refine((s) => s <= farmToday(), t("breeding.validation.dateFuture")),
  })
  .superRefine((values, ctx) => {
    if (values.method === "NATURAL" && !values.buck_id) {
      ctx.addIssue({
        code: "custom",
        path: ["buck_id"],
        message: t("breeding.validation.selectMaleNatural", { noun: t("breeding.noun.male") }),
      });
    }
  });
type BreedingValues = z.infer<ReturnType<typeof buildBreedingSchema>>;

function breedingDefaults(): BreedingValues {
  return {
    doe_id: "",
    buck_id: "",
    method: "NATURAL",
    semen_sire_name: "",
    breeding_date: farmToday(),
  };
}

/** The dialog's registered field names — the 422 mapper maps loc tails
 * against these and falls through anything else to the banner. */
const BREEDING_FORM_FIELDS: readonly string[] = Object.keys(breedingDefaults());

/** The candidate pickers' as_of for a typed breeding date (breeding-02): an
 * earlier day inside the window the server accepts. Today, an empty or
 * malformed value, or a day outside the window gives undefined, and the
 * pickers judge eligibility on the farm's today as before. */
function candidateAsOf(breedingDate: string, today: string = farmToday()): string | undefined {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(breedingDate)) return undefined;
  if (breedingDate >= today) return undefined;
  // GET /api/breeding/candidates accepts an as_of at most max_gestation_days
  // before the farm's today (the vocabulary's pinned mirror of it).
  if (breedingDate < addDays(today, -farmVocabulary.facts.gestationWindowDays.max)) {
    return undefined;
  }
  return breedingDate;
}

function NewBreedingDialog({
  open,
  onOpenChange,
  candidateAvailability,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  candidateAvailability: BreedingCandidateAvailabilityOut | null;
  onSaved: () => void;
}) {
  const createMutation = useCreateBreedingApiBreedingPost();
  const createFlight = useSingleFlight();
  const { language } = useLanguage();
  const t = useT();
  const mutationErrorMessage = useMutationError();
  const vocabulary = farmVocabulary;
  const femaleNoun = t("breeding.noun.female");
  const femaleNounCap = t("breeding.noun.femaleCap");
  const maleNoun = t("breeding.noun.male");
  const maleNounCap = t("breeding.noun.maleCap");
  const [formError, setFormError] = useState<string | null>(null);
  // RemotePicker resolves a selected label from its loaded page, then this
  // prop, then its own state — and that state dies with the picker when the
  // dialog unmounts its content, while react-hook-form deliberately keeps the
  // id. Holding the labels here (the dialog outlives the picker) keeps the
  // trigger showing the chosen animal instead of falling back to "Select doe".
  const [doeOption, setDoeOption] = useState<RemotePickerOption | null>(null);
  const [buckOption, setBuckOption] = useState<RemotePickerOption | null>(null);
  // Set when a date change took off a buck who had left the herd by then.
  const [departedBuckCleared, setDepartedBuckCleared] = useState(false);
  const eligibleDoeCount = candidateAvailability?.eligible_doe_count ?? null;
  const eligibleBuckCount = candidateAvailability?.eligible_buck_count ?? null;
  const localizedSchema = useMemo(() => buildBreedingSchema(t), [t]);
  const {
    control,
    register,
    handleSubmit,
    reset,
    resetField,
    setError,
    setValue,
    getValues,
    formState: { errors, isSubmitting, dirtyFields },
  } = useForm<BreedingValues>({
    resolver: zodResolver(localizedSchema),
    defaultValues: breedingDefaults(),
  });
  const method = useWatch({ control, name: "method" });
  const breedingDate = useWatch({ control, name: "breeding_date" });
  // breeding-02: both pickers judge eligibility on the service date, so a
  // buck sold or dead since can still be picked for his earlier services.
  const asOf = candidateAsOf(breedingDate);
  // The availability counts describe today. For an earlier service date the
  // buck picker stays open and shows that day's bucks (its own empty message
  // covers a day with none), so the farm's only buck, sold since, can still
  // be picked for the services he gave.
  const hasEligibleBuckToday = eligibleBuckCount !== null && eligibleBuckCount > 0;
  const canPickBuck = hasEligibleBuckToday || asOf !== undefined;

  function dropBuckWhoLeftBy(nextDate: string) {
    // A buck listed for an earlier day can be recorded only for services
    // dated before he left: once the date reaches his exit, take him off
    // rather than submit a guaranteed refusal or keep a stale choice.
    const departedOn = departedOnOf(buckOption);
    if (departedOn === null || buckOption?.value !== getValues("buck_id")) return;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(nextDate) || nextDate < departedOn) return;
    setValue("buck_id", "", { shouldDirty: true });
    setBuckOption(null);
    setDepartedBuckCleared(true);
  }

  // Read during render so RHF's formState proxy subscribes to dirty tracking.
  const breedingDateTouched = Boolean(dirtyFields.breeding_date);
  useEffect(() => {
    // The mount-time date default goes stale at midnight, but a full
    // reset() here discarded in-progress doe/buck selections whenever the
    // dialog was accidentally dismissed and reopened. Refresh only the
    // untouched date; everything else is reset after a successful save.
    if (open && !breedingDateTouched) {
      resetField("breeding_date", { defaultValue: breedingDefaults().breeding_date });
    }
  }, [open, breedingDateTouched, resetField]);

  async function onSubmit(values: BreedingValues) {
    await createFlight.run(async () => {
      setFormError(null);
        // Same-farm fence: the write keeps its captured X-Farm-Id, but this
      // continuation must not touch another farm's UI (M-2).
      const semenSirePayload = values.method !== "NATURAL" ? { method: values.method, semen_sire_name: values.semen_sire_name?.trim() || null } : {};
      const stillOwnsFarm = captureFarmScope();
      try {
        await createMutation.mutateAsync({
          data: {
            doe_id: Number(values.doe_id),
            ...(values.method === "NATURAL" ? { buck_id: Number(values.buck_id) } : {}),
            ...semenSirePayload,
            breeding_date: values.breeding_date,
          },
        });
        // The write belongs to the farm it was addressed to; the completion
        // must not toast/close/invalidate on a different farm's UI (M-2).
        if (!stillOwnsFarm()) return;
        toast.success(t("breeding.toast.saved"), { scope: `breeding:create:${values.doe_id}` });
        reset(breedingDefaults());
        // Clear the lifted labels alongside the form values, or the next
        // breeding would open showing the animals this one used.
        setDoeOption(null);
        setBuckOption(null);
        setDepartedBuckCleared(false);
        onOpenChange(false);
        onSaved();
      } catch (err) {
        // L-26: after a farm switch this stale failure must not paint another farm's
        // form (inline or banner) or toast.
        if (!stillOwnsFarm()) return;
        // A 422's per-field issues land inline on their inputs (the dialog
        // already renders field-level errors with aria wiring); only issues
        // that match no form field degrade to the banner + toast.
        const unmapped = applyApiValidationToForm(
          err,
          (field, message) =>
            setError(field as FieldPath<BreedingValues>, { type: "server", message }),
          BREEDING_FORM_FIELDS,
        );
        // ui-bug-02-fu: this doe's breeding saved on a later try settles this
        // failure; another doe's does not.
        if (unmapped.length === apiValidationErrors(err).length) {
          const message = mutationErrorMessage(err);
          setFormError(message);
          toast.error(message, { scope: `breeding:create:${values.doe_id}` });
        } else if (unmapped.length > 0) {
          const message = unmapped.map((issue) => issue.msg).join("; ");
          setFormError(message);
          toast.error(message, { scope: `breeding:create:${values.doe_id}` });
        }
      }
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
  if (!nextOpen && (isSubmitting || createFlight.pending)) return;
        if (!nextOpen) {
          setFormError(null);
          setDepartedBuckCleared(false);
        }
        onOpenChange(nextOpen);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("breeding.add")}</DialogTitle>
          <DialogDescription>
            {t("breeding.dialog.description", { days: vocabulary.facts.pregnancyCheckDays })}
          </DialogDescription>
        </DialogHeader>
        {candidateAvailability === null ? (
          <p role="alert" className="text-destructive">
            {t("breeding.dialog.availabilityUnavailable")}
          </p>
        ) : eligibleDoeCount === 0 ? (
          <p className="text-muted-foreground">
            {t("breeding.dialog.noEligibleFemales")}{" "}
            {t("breeding.dialog.gateCopy", {
              female: femaleNoun,
              femaleMonths: vocabulary.breedingEntry.female.minMonths,
              femaleWeight: vocabulary.breedingEntry.female.minWeightKg,
              males: t("breeding.noun.malePlural"),
              maleMonths: vocabulary.breedingEntry.male.minMonths,
              maleWeight: vocabulary.breedingEntry.male.minWeightKg,
            })}
          </p>
        ) : (
          <form onSubmit={handleSubmit(onSubmit)} noValidate>
            <fieldset
              disabled={isSubmitting || createFlight.pending}
              className="space-y-4"
            >
            {formError && (
              <p role="alert" className="text-sm text-destructive">
                {formError}
              </p>
            )}
            {/* The date comes first: both pickers below are judged on it
                (breeding-02). */}
            <div className="space-y-1.5">
              <Label htmlFor="breeding_date">{t("breeding.form.dateLabel")}</Label>
              <Input
                id="breeding_date"
                type="date"
                max={farmToday()}
                aria-invalid={Boolean(errors.breeding_date) || undefined}
                // The error, when there is one, is what the field announces;
                // otherwise the as-of hint.
                aria-describedby={errors.breeding_date ? "breeding-date-error" : "breeding-date-hint"}
                {...register("breeding_date", {
                  onChange: (event: { target: { value: string } }) =>
                    dropBuckWhoLeftBy(event.target.value),
                })}
              />
              <p
                id="breeding-date-hint"
                data-testid="breeding-date-as-of-hint"
                className="text-xs text-muted-foreground"
              >
                {t("breeding.form.dateAsOfHint", { noun: maleNoun })}
              </p>
              {errors.breeding_date && (
                <p id="breeding-date-error" role="alert" className="text-sm text-destructive">
                  {errors.breeding_date.message}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="breeding-doe">
                {t("breeding.form.femaleLabel", { noun: femaleNounCap })}
              </Label>
              <Controller
                control={control}
                name="doe_id"
                render={({ field }) => (
                  <BreedingCandidatePicker
                    id="breeding-doe"
                    kind="doe"
                    asOf={asOf}
                    value={field.value}
                    onValueChange={field.onChange}
                    onOptionChange={setDoeOption}
                selectedOption={doeOption?.value === field.value ? doeOption : null}
                    placeholder={t("breeding.form.selectFemalePlaceholder", { noun: femaleNoun })}
                    dialogTitle={t("breeding.form.chooseFemaleTitle", { noun: femaleNoun })}
                    aria-invalid={Boolean(errors.doe_id) || undefined}
                    aria-describedby={errors.doe_id ? "breeding-doe-error" : undefined}
                  />
                )}
              />
              {errors.doe_id && (
                <p id="breeding-doe-error" role="alert" className="text-sm text-destructive">{errors.doe_id.message}</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label>{t("breeding.form.methodLabel")}</Label>
              <div
                role="radiogroup"
                aria-label={t("breeding.form.methodAria")}
                className="grid gap-2 sm:grid-cols-3"
              >
                {/* AI / AI_SEXED are part of the wire contract (legacy
                    records render them) but the goat protocol rejects the
                    write unconditionally (services/breeding — "AI and
                    sexed-semen services are not part of the goat protocol",
                    409). Offering the radios only produced guaranteed
                    failures after the operator filled the form. */}
                {(
                  [
                    ["NATURAL", enumLabel("method", "NATURAL", language), t("breeding.form.methodNaturalHint", { noun: maleNoun })],
                  ] as const
                ).map(([value, title, hint]) => (
                  <label
                    key={value}
                    className="flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 text-left transition has-[input:checked]:border-primary"
                  >
                    <input
                      type="radio"
                      value={value}
                      {...register("method")}
                      className="mt-1 accent-primary"
                    />
                    <span>
                      <span className="block text-sm font-medium">{title}</span>
                      <span className="block text-xs text-muted-foreground">{hint}</span>
                    </span>
                  </label>
                ))}
              </div>
              <p className="text-xs text-muted-foreground">
                {t("breeding.form.methodNote", { noun: maleNoun })}
              </p>
            </div>
            {method === "NATURAL" ? (
              <div className="space-y-1.5">
                <Label htmlFor="breeding-buck">
                  {t("breeding.form.maleLabel", { noun: maleNounCap })}
                </Label>
                <Controller
                  control={control}
                  name="buck_id"
                  render={({ field }) => (
                    <BreedingCandidatePicker
                      id="breeding-buck"
                      kind="buck"
                      asOf={asOf}
                      value={field.value}
                      onValueChange={field.onChange}
                      onOptionChange={(option) => {
                        setBuckOption(option);
                        setDepartedBuckCleared(false);
                      }}
                    selectedOption={buckOption?.value === field.value ? buckOption : null}
                      placeholder={t("breeding.form.selectMalePlaceholder", { noun: maleNoun })}
                      dialogTitle={
                        asOf
                          ? t("breeding.form.chooseMaleTitleOnDate", {
                              noun: maleNoun,
                              date: formatDate(asOf, language),
                            })
                          : t("breeding.form.chooseMaleTitle", { noun: maleNoun })
                      }
                      disabled={!canPickBuck}
                      aria-invalid={Boolean(errors.buck_id) || undefined}
                      aria-describedby={errors.buck_id ? "breeding-buck-error" : undefined}
                    />
                  )}
                />
                {errors.buck_id && (
                  <p id="breeding-buck-error" role="alert" className="text-sm text-destructive">{errors.buck_id.message}</p>
                )}
                {departedBuckCleared && (
                  <p
                    role="status"
                    data-testid="breeding-departed-buck-cleared"
                    className="text-sm text-destructive"
                  >
                    {t("breeding.form.departedBuckCleared", { noun: maleNoun })}
                  </p>
                )}
                {!canPickBuck && (
                  <p className="text-sm text-destructive">
                    {t("breeding.form.noEligibleMales", {
                      nouns: t("breeding.noun.malePlural"),
                      nounsCap: t("breeding.noun.malePluralCap"),
                    })}
                  </p>
                )}
              </div>
            ) : (
              <div className="space-y-1.5">
                <Label htmlFor="breeding-semen-sire">
                  {t("breeding.form.semenSireLabel", { noun: maleNoun })}
                </Label>
                <Input
                  id="breeding-semen-sire"
                  maxLength={120}
                  placeholder={t("breeding.form.semenSirePlaceholder", { noun: maleNounCap })}
                  aria-describedby="breeding-semen-sire-hint"
                  {...register("semen_sire_name")}
                />
                <p id="breeding-semen-sire-hint" className="text-xs text-muted-foreground">
                  {t("breeding.form.semenSireHint", { noun: femaleNoun })}
                </p>
              </div>
            )}
            <DialogFooter>
              <Button
                type="submit"
                disabled={
                  isSubmitting ||
                  createFlight.pending ||
                  (method === "NATURAL" && !canPickBuck)
                }
              >
                {/* react-hook-form's isSubmitting spans the entire submit
                    window (the flight starts inside the handler). */}
                {isSubmitting
                  ? t("breeding.form.saving")
                  : formError
                    ? t("breeding.form.retrySave")
                    : t("breeding.form.submit")}
              </Button>
            </DialogFooter>
            </fieldset>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** breeding-04 (UI-024): the three answers of a pregnancy check. Nothing is
 * pre-selected (GOV.UK Design System, Radios): a pre-filled answer saved
 * unread becomes a permanent record — "not pregnant" closes the service
 * FAILED, runs the cull check and reopens the doe for breeding. */
const SCAN_RESULTS = [
  { value: UltrasoundInResult.PREGNANT, labelKey: "breeding.scan.result.pregnant" },
  { value: UltrasoundInResult.NOT_PREGNANT, labelKey: "breeding.scan.result.notPregnant" },
  { value: UltrasoundInResult.INCONCLUSIVE, labelKey: "breeding.scan.result.notSure" },
] as const satisfies readonly { value: string; labelKey: MessageKey }[];
type ScanResult = (typeof SCAN_RESULTS)[number]["value"];

interface ScanValues {
  /** "" (or null, a radio group with nothing checked) until the worker chooses. */
  result: ScanResult | "" | null;
  date: string;
  /** "1".."4", only for Pregnant; "" or null until chosen. */
  kidCount: string | null;
  /** Only for Not sure: the day to check again. */
  recheckOn: string;
}

/** The scan dialog's rules, mirroring record_ultrasound_result() and
 * schedule_recheck() (services/breeding.py). Exported for direct testing. */
export function buildScanSchema(t: TFn, record: BreedingRecordOut, maxLitterSize: number) {
  return z
    .object({
      // A radio group with nothing checked reads as null.
      result: z
        .enum(["", ...SCAN_RESULTS.map((option) => option.value)] as ["", ...ScanResult[]])
        .nullable(),
      date: z.string(),
      kidCount: z.string().nullable(),
      recheckOn: z.string(),
    })
    .superRefine((values, ctx) => {
      const issue = (path: keyof ScanValues, message: string) =>
        ctx.addIssue({ code: "custom", path: [path], message });
      if (!values.result) issue("result", t("breeding.scan.result.required"));
      // Every answer falls on/after the breeding date and on/before today.
      if (!values.date) {
        issue("date", t("breeding.ultrasound.validation.required"));
        return;
      }
      // breeding-05: and on/before the service + 200 days (the longest goat
      // gestation): record_ultrasound_result() refuses a later result. Read
      // at validation time, so a dialog held open across midnight checks
      // against the farm's new day.
      if (values.date > latestPregnancyFactDate(record.breeding_date)) {
        issue(
          "date",
          pastGestationCeiling(record.breeding_date)
            ? t("breeding.ultrasound.validation.afterCeiling", {
                date: formatDate(gestationCeiling(record.breeding_date)),
                days: farmVocabulary.facts.gestationWindowDays.max,
              })
            : t("breeding.ultrasound.validation.future"),
        );
        return;
      }
      if (values.date < record.breeding_date) {
        issue(
          "date",
          t("breeding.ultrasound.validation.tooEarly", { date: formatDate(record.breeding_date) }),
        );
        return;
      }
      // Pregnant and Not sure wait for the service's first planned check
      // (day 32): before it no scan can see a pregnancy. A "not sure" recheck
      // moves the planned check later, never this floor.
      const firstCheck = firstPlannedCheckDate(record);
      if (values.result === UltrasoundInResult.PREGNANT) {
        // breeding-05: past day 200 she can no longer be carrying, so a
        // Pregnant answer is an old scan entered late, and the date box only
        // holds the last day a result can be dated. Her kidding cannot be
        // recorded before the confirmation (record_kidding()), so a Pregnant
        // result dated after her expected kidding day would pin her kids'
        // birth to that late day: ask for the day she was really scanned.
        const latestPregnant = latestPregnantScanDate(record.breeding_date);
        if (firstCheck !== null && values.date < firstCheck) {
          issue(
            "date",
            t("breeding.ultrasound.validation.tooEarly", { date: formatDate(firstCheck) }),
          );
        } else if (values.date > latestPregnant) {
          issue(
            "date",
            t("breeding.ultrasound.validation.pregnantAfterDue", {
              date: formatDate(latestPregnant),
              dueDay: GESTATION_DAYS,
            }),
          );
        }
        const count = Number(values.kidCount);
        if (!Number.isInteger(count) || count < 1 || count > maxLitterSize) {
          issue(
            "kidCount",
            t("breeding.ultrasound.validation.youngCount", { young: t("breeding.noun.young") }),
          );
        }
      } else if (values.result === UltrasoundInResult.NOT_PREGNANT) {
        // A negative is observable on the service day or the day after (the
        // service failed in front of the crew), or from ~day 18 (back in
        // heat) — never in the gap between (the server 409s it).
        const gapDays = daysBetween(record.breeding_date, values.date);
        if (gapDays > STANDING_HEAT_DAYS && gapDays < EARLIEST_RETURN_TO_HEAT_DAYS) {
          issue(
            "date",
            t("breeding.ultrasound.validation.unobservable", {
              days: gapDays,
              earliest: EARLIEST_RETURN_TO_HEAT_DAYS,
            }),
          );
        }
      } else if (values.result === UltrasoundInResult.INCONCLUSIVE) {
        const latest = latestRecheckDate(record.breeding_date);
        const notSureFloor = firstCheck ?? plannedCheckDate(record.breeding_date);
        if (values.date < notSureFloor) {
          // The planned check is itself the "check again": a "not sure" before
          // it would close that check unperformed (the server 422s it).
          issue(
            "result",
            t("breeding.scan.validation.notSureTooEarly", {
              date: formatDate(notSureFloor),
              days: daysBetween(record.breeding_date, notSureFloor),
            }),
          );
        } else if (values.date >= latest) {
          issue(
            "result",
            t("breeding.scan.validation.recheckClosed", { days: RECHECK_LATEST_GESTATION_DAY }),
          );
        } else if (!values.recheckOn) {
          issue("recheckOn", t("breeding.scan.validation.recheckRequired"));
        } else if (values.recheckOn <= values.date) {
          issue("recheckOn", t("breeding.scan.validation.recheckAfterScan"));
        } else if (values.recheckOn > latest) {
          issue(
            "recheckOn",
            t("breeding.scan.validation.recheckTooLate", {
              date: formatDate(latest),
              days: RECHECK_LATEST_GESTATION_DAY,
            }),
          );
        }
      }
    });
}

/** PENDING → record the pregnancy check: Pregnant (with the kid count), Not
 * pregnant, or Not sure — check again (with the day to check again). */
function UltrasoundDialog({
  record,
  onClose,
  onSaved,
}: {
  record: BreedingRecordOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const vocabulary = farmVocabulary;
  const t = useT();
  const { language } = useLanguage();
  const mutationErrorMessage = useMutationError();
  // breeding-09: a herd buck keeps the sentence it always had; an AI service
  // names its semen buck (or says none was recorded) and an off-farm service
  // says so, never "#null".
  const sire = sireDisplay(record, t, language);
  const herdBuckTag = record.buck_tag ?? `#${record.buck_id}`;
  const serviceDescription =
    sire.methodLabel !== null
      ? t("breeding.ultrasound.descriptionSemen", {
          female: t("breeding.noun.femaleCap"),
          doeTag: record.doe_tag ?? `#${record.doe_id}`,
          method: sire.methodLabel,
          date: formatDate(record.breeding_date),
          noun: t("breeding.noun.male"),
          sire:
            sire.kind === "herd"
              ? herdBuckTag
              : (semenSireName(record) ?? t("breeding.sire.notRecorded")),
        })
      : t("breeding.ultrasound.description", {
          female: t("breeding.noun.femaleCap"),
          doeTag: record.doe_tag ?? `#${record.doe_id}`,
          date: formatDate(record.breeding_date),
          buck:
            sire.kind === "herd"
              ? herdBuckTag
              : t("breeding.sire.offFarmPhrase", { noun: t("breeding.noun.male") }),
        });
  const [saving, setSaving] = useState(false);
  const saveLock = useRef(false);
  const [formError, setFormError] = useState<string | null>(null);
  const mutation = useSubmitUltrasoundApiBreedingRecordIdUltrasoundPost();
  // Species litter cap (goat scans reach 4) mirrors
  // backend SpeciesProfile.max_litter_size — the server 422s past the cap.
  const maxLitterSize = vocabulary.facts.maxLitterSize;
  const detectedOptions = Array.from({ length: maxLitterSize }, (_, index) => String(index + 1));
  const resolver = useMemo(
    () => zodResolver(buildScanSchema(t, record, maxLitterSize)),
    [t, record, maxLitterSize],
  );
  const {
    register,
    handleSubmit,
    control,
    getValues,
    setValue,
    formState: { errors, dirtyFields },
  } = useForm<ScanValues>({
    resolver,
    // No error on open: a field is checked once it is left, or on Save.
    mode: "onTouched",
    // breeding-05: a service past day 200 opens on its last possible day,
    // not on a today the server always refuses (as RecordKiddingDialog).
    defaultValues: {
      result: "",
      date: latestPregnancyFactDate(record.breeding_date),
      kidCount: "",
      recheckOn: "",
    },
  });
  const result = useWatch({ control, name: "result" });
  const scanDate = useWatch({ control, name: "date" });
  const latestRecheck = latestRecheckDate(record.breeding_date);
  // Pregnant and Not sure wait for the first planned check (as the schema).
  const firstCheck = firstPlannedCheckDate(record);
  const scanDateMin =
    result === UltrasoundInResult.PREGNANT
      ? (firstCheck ?? record.breeding_date)
      : result === UltrasoundInResult.INCONCLUSIVE
        ? (firstCheck ?? plannedCheckDate(record.breeding_date))
        : record.breeding_date;
  const idPrefix = `ultrasound-${record.id}`;
  // breeding-05: computed on every render, never memoised on the day the
  // dialog opened, so the cap moves with the farm's day across midnight and
  // stops at the service + 200 days.
  // A Pregnant answer past day 200 stops at her expected kidding day (as the
  // schema): the picker must not offer the placeholder it opened on.
  const latestScanDate =
    result === UltrasoundInResult.PREGNANT
      ? latestPregnantScanDate(record.breeding_date)
      : latestPregnancyFactDate(record.breeding_date);
  const scanPastCeiling = pastGestationCeiling(record.breeding_date);
  const scanDateDescribedBy =
    [
      errors.date
        ? `ultrasound-result-date-${record.id}-error`
        : result === UltrasoundInResult.NOT_PREGNANT
          ? `${idPrefix}-negative-explainer`
          : null,
      scanPastCeiling ? `${idPrefix}-ceiling-hint` : null,
    ]
      .filter(Boolean)
      .join(" ") || undefined;

  /** Not sure: the day to check again follows the scan date (14 days on,
   *  capped at day 60) until the worker picks one. */
  function followScanDate(nextResult: string | null, scanDate: string) {
    if (nextResult !== UltrasoundInResult.INCONCLUSIVE || !scanDate) return;
    if (dirtyFields.recheckOn) return;
    setValue("recheckOn", defaultRecheckDate(record.breeding_date, scanDate));
  }

  /** A new answer: a kid count belongs to Pregnant only, so leaving it
   *  clears the count instead of keeping a hidden choice that would come
   *  back if Pregnant is chosen again. */
  function answerChanged(nextResult: string) {
    if (nextResult !== UltrasoundInResult.PREGNANT) setValue("kidCount", "");
    followScanDate(nextResult, getValues("date"));
  }

  async function submitScan(values: ScanValues) {
    if (!values.result || saveLock.current) return;
    saveLock.current = true;
    setSaving(true);
    setFormError(null);
    // Same-farm fence: the write keeps its captured X-Farm-Id, but this
    // continuation must not touch another farm's UI (M-2).
    const stillOwnsFarm = captureFarmScope();
    const data: UltrasoundIn =
      values.result === UltrasoundInResult.PREGNANT
        ? { result: values.result, date: values.date, kid_count: Number(values.kidCount) }
        : values.result === UltrasoundInResult.INCONCLUSIVE
          ? { result: values.result, date: values.date, recheck_on: values.recheckOn }
          : { result: values.result, date: values.date };
    try {
      await mutation.mutateAsync({ recordId: record.id, data });
      if (!stillOwnsFarm()) return;
      toast.success(
        values.result === UltrasoundInResult.INCONCLUSIVE
          ? t("breeding.toast.recheckPlanned", { date: formatDate(values.recheckOn) })
          : t("breeding.toast.ultrasoundSaved"),
        { scope: `breeding:ultrasound:${record.id}` },
      );
      onClose();
      onSaved();
    } catch (err) {
      // L-26: after a farm switch this stale failure must not paint another farm's
      // dialog or toast its error.
      if (!stillOwnsFarm()) return;
      const message = mutationErrorMessage(err);
      setFormError(message);
      // ui-bug-02-fu: this scan saved on a later try settles this failure.
      toast.error(message, { scope: `breeding:ultrasound:${record.id}` });
    } finally {
      saveLock.current = false;
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("breeding.ultrasound.title")}</DialogTitle>
          <DialogDescription>
            {serviceDescription}
            {record.ultrasound_date
              ? t("breeding.ultrasound.plannedScanSuffix", {
                  date: formatDate(record.ultrasound_date),
                })
              : ""}
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(submitScan)(event)}
          noValidate
          className="space-y-4"
        >
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          {/* Disabled while the save is in flight: handleSubmit froze the
              values at the click, so a change made now would not be in the
              request, yet the dialog would close showing it. */}
          <fieldset disabled={saving} className="space-y-4">
            <fieldset
              className="space-y-2"
              aria-describedby={errors.result ? `${idPrefix}-result-error` : undefined}
            >
              <legend className="mb-2 text-sm font-medium">
                {t("breeding.scan.result.legend")}
              </legend>
              <div className="grid gap-2 sm:grid-cols-3">
                {SCAN_RESULTS.map(({ value, labelKey }) => (
                  <label
                    key={value}
                    className="flex min-h-11 cursor-pointer items-center gap-2 rounded-lg border p-2.5 text-sm font-medium transition has-[input:checked]:border-primary has-[input:checked]:bg-primary/5"
                  >
                    <input
                      type="radio"
                      value={value}
                      data-testid={`scan-result-${value}`}
                      className="accent-primary"
                      {...register("result", {
                        onChange: (event: { target: { value: string } }) =>
                          answerChanged(event.target.value),
                      })}
                    />
                    {t(labelKey)}
                  </label>
                ))}
              </div>
              {errors.result && (
                <p id={`${idPrefix}-result-error`} role="alert" className="text-sm text-destructive">
                  {errors.result.message}
                </p>
              )}
            </fieldset>
            {result === UltrasoundInResult.PREGNANT && (
              <fieldset
                className="space-y-2"
                aria-describedby={errors.kidCount ? `${idPrefix}-kid-count-error` : undefined}
              >
                <legend className="mb-2 text-sm font-medium">
                  {t("breeding.ultrasound.youngCountLabel", {
                    young: t("breeding.noun.youngCap"),
                  })}
                </legend>
                <div className="flex gap-2">
                  {detectedOptions.map((count) => (
                    <label
                      key={count}
                      className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-3 text-sm font-medium tabular-nums has-[input:checked]:border-primary has-[input:checked]:bg-primary/5"
                    >
                      <input
                        type="radio"
                        value={count}
                        data-testid={`scan-kid-count-${count}`}
                        className="accent-primary"
                        {...register("kidCount")}
                      />
                      {count}
                    </label>
                  ))}
                </div>
                {errors.kidCount && (
                  <p
                    id={`${idPrefix}-kid-count-error`}
                    role="alert"
                    className="text-sm text-destructive"
                  >
                    {errors.kidCount.message}
                  </p>
                )}
              </fieldset>
            )}
            <div className="space-y-1.5">
              <Label htmlFor={`ultrasound-result-date-${record.id}`}>
                {t("breeding.ultrasound.resultDateLabel")}
              </Label>
              <Input
                id={`ultrasound-result-date-${record.id}`}
                type="date"
                min={scanDateMin}
                max={latestScanDate}
                required
                aria-invalid={Boolean(errors.date) || undefined}
                aria-describedby={scanDateDescribedBy}
                {...register("date", {
                  onChange: (event: { target: { value: string } }) =>
                    followScanDate(getValues("result"), event.target.value),
                })}
              />
              {errors.date && (
                <p
                  id={`ultrasound-result-date-${record.id}-error`}
                  role="alert"
                  className="text-sm text-destructive"
                >
                  {errors.date.message}
                </p>
              )}
              {scanPastCeiling && (
                <p
                  id={`${idPrefix}-ceiling-hint`}
                  data-testid="scan-ceiling-hint"
                  className="text-xs text-muted-foreground"
                >
                  {result === UltrasoundInResult.PREGNANT
                    ? t("breeding.ultrasound.ceilingHintPregnant", {
                        date: formatDate(latestScanDate),
                        dueDay: GESTATION_DAYS,
                        max: farmVocabulary.facts.gestationWindowDays.max,
                      })
                    : t("breeding.ultrasound.ceilingHint", {
                        date: formatDate(gestationCeiling(record.breeding_date)),
                        days: farmVocabulary.facts.gestationWindowDays.max,
                      })}
                </p>
              )}
              {result === UltrasoundInResult.NOT_PREGNANT && (
                <p
                  id={`${idPrefix}-negative-explainer`}
                  data-testid="scan-negative-explainer"
                  className="text-xs text-muted-foreground"
                >
                  {t("breeding.ultrasound.dateExplainer", {
                    date: formatDate(record.ultrasound_date),
                    days: EARLIEST_RETURN_TO_HEAT_DAYS,
                    female: t("breeding.noun.female"),
                  })}
                </p>
              )}
            </div>
            {result === UltrasoundInResult.INCONCLUSIVE && (
              <div className="space-y-1.5">
                <Label htmlFor={`${idPrefix}-recheck-on`}>{t("breeding.scan.recheckOn")}</Label>
                <Input
                  id={`${idPrefix}-recheck-on`}
                  type="date"
                  min={scanDate ? addDays(scanDate, 1) : undefined}
                  max={latestRecheck}
                  required
                  aria-invalid={Boolean(errors.recheckOn) || undefined}
                  aria-describedby={
                    errors.recheckOn
                      ? `${idPrefix}-recheck-on-error ${idPrefix}-recheck-hint`
                      : `${idPrefix}-recheck-hint`
                  }
                  {...register("recheckOn")}
                />
                {errors.recheckOn && (
                  <p
                    id={`${idPrefix}-recheck-on-error`}
                    role="alert"
                    className="text-sm text-destructive"
                  >
                    {errors.recheckOn.message}
                  </p>
                )}
                <p id={`${idPrefix}-recheck-hint`} className="text-xs text-muted-foreground">
                  {t("breeding.scan.recheckHint", {
                    days: RECHECK_DEFAULT_DAYS,
                    date: formatDate(latestRecheck),
                    max: RECHECK_LATEST_GESTATION_DAY,
                  })}
                </p>
              </div>
            )}
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={saving}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={saving}>
              {saving
                ? t("breeding.form.saving")
                : formError
                  ? t("breeding.ultrasound.retrySubmit")
                  : t("breeding.ultrasound.submit")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function PregnancyLossDialog({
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
      <DialogContent>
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

function BreedingPageContent({ perms }: { perms: PermissionsState }) {
  const queryClient = useQueryClient();
  const { language } = useLanguage();
  const t = useT();
  const vocabulary = farmVocabulary;
  const femaleNounCap = t("breeding.noun.femaleCap");
  const maleNounCap = t("breeding.noun.maleCap");
  const { can } = perms;
  const allowed = can("breeding.view");
  const canManage = can("breeding.manage");
  const canViewAnimals = can("animals.view");
  const [newOpen, setNewOpen] = useState(false);
  const [pregnancyOpen, setPregnancyOpen] = useState(false);
  const [ultrasoundFor, setUltrasoundFor] = useState<BreedingRecordOut | null>(null);
  const [lossFor, setLossFor] = useState<BreedingRecordOut | null>(null);
  // Remember which URL intent was dismissed, not a page-lifetime boolean:
  // Next reuses this page for query-only navigation to another record.
  const [dismissedPrefillId, setDismissedPrefillId] = useState<number | null>(null);
  // Read from the router, not window.location: Next commits the browser URL
  // in an insertion effect, i.e. after this component has already rendered, so
  // a router.replace("/breeding?ultrasound_id=…") redirect is still invisible
  // to window.location during the first render.
  const searchParams = useSearchParams();
  const requestedUltrasoundId = parsePositiveId(searchParams.get("ultrasound_id"));
  // breeding-01: the animal profile's "record pregnancy" link names the doe.
  const requestedPregnancyDoeId = parsePositiveId(searchParams.get("record_pregnancy"));
  const requestedPregnancyTag = searchParams.get("tag")?.trim() ?? "";
  const pregnancyPrefill: PregnancyDoePrefill | null =
    requestedPregnancyDoeId !== null && requestedPregnancyTag
      ? { id: requestedPregnancyDoeId, tag: requestedPregnancyTag }
      : null;
  const [dismissedPregnancyLink, setDismissedPregnancyLink] = useState<number | null>(null);
  const pregnancyLinkOpen =
    canManage &&
    pregnancyPrefill !== null &&
    dismissedPregnancyLink !== pregnancyPrefill.id &&
    !newOpen &&
    !ultrasoundFor &&
    !lossFor;
  const [offset, setOffset] = useState(0);
  const limit = 50;
  const query = useBreedingListApiBreedingGet(
    { limit, offset },
    {
      query: {
        enabled: allowed,
        // Keep the previous page rendered while a page turn settles (M-12).
        placeholderData: (previous) => previous,
      },
    },
  );
  const listSettling = query.isPlaceholderData;
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const candidateAvailability = payload?.candidate_availability ?? null;
  const pagedPrefillRecord = payload?.records.find(
    (record) => record.id === requestedUltrasoundId,
  );
  const prefillRecordQuery = useGetBreedingRecordApiBreedingRecordIdGet(
    requestedUltrasoundId ?? 0,
    {
      query: {
        enabled:
          canManage &&
          requestedUltrasoundId !== null &&
          payload !== undefined &&
          pagedPrefillRecord === undefined,
      },
    },
  );
  const fetchedPrefillRecord =
    prefillRecordQuery.data?.status === 200 ? prefillRecordQuery.data.data : undefined;
  const requestedRecord = pagedPrefillRecord ?? fetchedPrefillRecord;
  // PENDING is the whole gate, exactly like the per-row action: the dialog
  // itself decides which results the planned scan date still constrains.
  // Wait for the screen to be free. The deep-linked record can resolve long
  // after arrival (it needs its own fetch whenever it is off the current list
  // page), and mounting it then would drop a second modal on top of a
  // half-filled loss or new-breeding form and move the focus trap into it
  // mid-typing. Once the other dialog closes this re-evaluates and the deep
  // link opens — then latches on its own id.
  const deepLinkedUltrasound =
    canManage &&
    dismissedPrefillId !== requestedUltrasoundId &&
    !lossFor &&
    !newOpen &&
    !pregnancyOpen &&
    requestedRecord?.outcome === "PENDING"
      ? requestedRecord
      : null;
  const activeUltrasound = ultrasoundFor ?? deepLinkedUltrasound;
  // A deep link that resolved to a record which is no longer PENDING used to
  // vanish silently; keep the operator informed until they clear it (L18).
  const staleDeepLink =
    canManage &&
    requestedUltrasoundId !== null &&
    dismissedPrefillId !== requestedUltrasoundId &&
    !lossFor &&
    !newOpen &&
    requestedRecord !== undefined &&
    requestedRecord.outcome !== "PENDING";

  useEffect(() => {
    // Dismissal belongs to one continuous URL intent, not to this page's
    // lifetime. Next can keep the page mounted while the query is cleared and
    // later navigate back to the same task URL. Without releasing the latch in
    // that gap, the second visit to the same record stayed silently dismissed.
    if (requestedUltrasoundId === null && dismissedPrefillId !== null) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- URL intent teardown
      setDismissedPrefillId(null);
    }
  }, [dismissedPrefillId, requestedUltrasoundId]);

  function refresh() {
    invalidateFarmData(queryClient);
  }

  /** Per-record management actions, shared by the desktop row and the
   * below-md card. `touch` lifts the buttons to ≥44px (h-11) for the phone
   * card list — 36px sm buttons sit under every mobile touch guideline once
   * the row's compact table context is gone (same pattern as tasks). */
  function recordActions(r: BreedingRecordOut, touch = false) {
    const actionClass = touch ? "h-11 px-4" : undefined;
    return (
      <div
        className={
          touch
            ? "flex flex-wrap items-center gap-2"
            : "flex flex-wrap items-center justify-end gap-2"
        }
      >
        {/* A not-pregnant result is recordable before the planned
            scan (doe back in heat), so the action stays open for
            every PENDING record; the plan is only a hint. */}
        {r.outcome === "PENDING" && r.ultrasound_date && r.ultrasound_date > farmToday() && (
          <span className="text-xs text-muted-foreground">
            {t("breeding.actions.scanPlanned", { date: formatDate(r.ultrasound_date) })}
          </span>
        )}
        {r.outcome === "PENDING" && (
          <Button
            variant="outline"
            size="sm"
            className={actionClass}
            onClick={() => setUltrasoundFor(r)}
          >
            {t("breeding.ultrasound.title")}
          </Button>
        )}
        {r.outcome === "CONFIRMED_PREGNANT" && !r.has_kidding && (
          <Button
            variant="destructive"
            size="sm"
            className={actionClass}
            onClick={() => setLossFor(r)}
          >
            {t("breeding.actions.recordLoss")}
          </Button>
        )}
        {r.has_kidding && (
          <span className="text-muted-foreground">
            {t("breeding.noun.parturitionPastCap")}
          </span>
        )}
      </div>
    );
  }

  if (query.isLoading || !payload) {
    if (query.isError) {
      return (
        <div className="space-y-3" role="alert">
          <p className="text-sm text-destructive">
            {query.error instanceof ApiError
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
              : t("breeding.error.loadFailed")}
          </p>
          <Button type="button" variant="outline" onClick={() => void query.refetch()}>
            {t("breeding.error.retry")}
          </Button>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("breeding.title")}
          description={t("breeding.description")}
        />
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("breeding.loading")}</span>
          <PageSkeleton stats={3} cards={1} />
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {query.isError && <StaleDataNotice onRetry={() => void query.refetch()} />}
      <PageHeader
        title={t("breeding.title")}
        description={t("breeding.description")}
        actions={
          canManage ? (
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                data-testid="record-pregnancy-open"
                onClick={() => setPregnancyOpen(true)}
              >
                <Baby />
                {t("breeding.pregnancy.open")}
              </Button>
              <Button onClick={() => setNewOpen(true)}>
                <Plus />
                {t("breeding.add")}
              </Button>
            </div>
          ) : undefined
        }
      />

      {staleDeepLink && requestedRecord && (
        <div role="status" className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">
            {t("breeding.deepLink.notAwaiting", {
              id: requestedUltrasoundId ?? 0,
              outcome: enumLabel("outcome", requestedRecord.outcome, language),
            })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setDismissedPrefillId(requestedUltrasoundId)}
          >
            {t("breeding.deepLink.clear")}
          </Button>
        </div>
      )}

      {prefillRecordQuery.isError && (
        <div className="flex flex-wrap items-center gap-2" role="alert">
          <span className="text-sm text-destructive">
            {prefillRecordQuery.error instanceof ApiError
              ? mapServerError(t, prefillRecordQuery.error.detail, prefillRecordQuery.error.status, prefillRecordQuery.error.code)
              : t("breeding.error.loadLinkedFailed")}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void prefillRecordQuery.refetch()}
          >
            {t("breeding.error.retryLinked")}
          </Button>
        </div>
      )}

      {payload.records.length === 0 ? (
        <EmptyState
          icon={HeartHandshake}
          title={t("breeding.empty.title")}
          description={t("breeding.empty.description", {
            parturition: t("breeding.noun.parturition"),
          })}
        >
          {canManage && (
            <Button size="sm" onClick={() => setNewOpen(true)}>
              <Plus />
              {t("breeding.add")}
            </Button>
          )}
        </EmptyState>
      ) : (
        <DataTableCard
          title={t("breeding.list.title")}
          description={t("breeding.list.description", {
            days: vocabulary.facts.pregnancyCheckDays,
            parturition: t("breeding.noun.parturition"),
          })}
        >
          {/* Below md the 9-column register becomes a card per breeding —
           * panning a 900px table inside a 390px phone is not a register,
           * it's a scroll toy (same pattern as the tasks board). */}
          <div className="space-y-2 md:hidden">
            {payload.records.map((r) => (
              <div key={r.id} className="space-y-2 rounded-xl border bg-card p-3 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">
                    {formatDate(r.breeding_date)}
                    <EstimatedDateBadge record={r} />
                  </span>
                  <OutcomeBadge outcome={r.outcome} language={language} />
                </div>
                <p className="text-sm">
                  {canViewAnimals ? (
                    <Link href={`/animals/${r.doe_id}`} className="text-primary underline">
                      {r.doe_tag ?? `${femaleNounCap} #${r.doe_id}`}
                    </Link>
                  ) : (
                    (r.doe_tag ?? `${femaleNounCap} #${r.doe_id}`)
                  )}
                  {" × "}
                  <SireLabel record={r} canViewAnimals={canViewAnimals} />
                </p>
                <p className="text-xs text-muted-foreground tabular-nums">
                  {t("breeding.card.cycle", { number: cycleText(r) })} ·{" "}
                  {r.ultrasound_done ? (
                    <>{t("breeding.card.ultrasoundDone")}</>
                  ) : r.ultrasound_date ? (
                    <>
                      {t("breeding.card.ultrasoundDue", { date: formatDate(r.ultrasound_date) })}
                    </>
                  ) : (
                    <>{t("breeding.card.noUltrasound")}</>
                  )}
                  {" · "}
                  {t("breeding.card.youngDetected", {
                    young: t("breeding.noun.youngPluralCap"),
                    count: r.kid_count_detected ?? "—",
                  })}
                </p>
                <p className="text-xs text-muted-foreground">
                  {t("breeding.card.expectedParturition", {
                    parturition: t("breeding.noun.parturition"),
                    date: formatDate(r.expected_kidding_date),
                  })}
                </p>
                {r.outcome === "ABORTED" && r.loss_date && (
                  <div className="text-xs text-muted-foreground">
                    <p>
                      {formatDate(r.loss_date)} ·{" "}
                      {enumLabel("lossCause", r.loss_cause ?? "UNKNOWN")}
                    </p>
                    {r.loss_notes && (
                      <details>
                        <summary className="cursor-pointer">
                          {t("breeding.card.lossNotes")}
                        </summary>
                        <p className="whitespace-pre-wrap break-words">{r.loss_notes}</p>
                      </details>
                    )}
                  </div>
                )}
                {canManage && recordActions(r, true)}
              </div>
            ))}
          </div>
          <div className="hidden md:block">
          <Table className="min-w-[900px]">
            <TableHeader>
              <TableRow>
                <TableHead>{t("breeding.table.bred")}</TableHead>
                <TableHead>{femaleNounCap}</TableHead>
                <TableHead>{maleNounCap}</TableHead>
                <TableHead>{t("breeding.table.cycle")}</TableHead>
                <TableHead>{t("breeding.table.ultrasound")}</TableHead>
                <TableHead>{t("breeding.noun.youngPluralCap")}</TableHead>
                <TableHead>
                  {t("breeding.table.expectedParturition", {
                    parturition: t("breeding.noun.parturition"),
                  })}
                </TableHead>
                <TableHead>{t("breeding.table.outcome")}</TableHead>
                {canManage && (
                  <TableHead className="text-right">{t("breeding.table.actions")}</TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.records.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>
                    {formatDate(r.breeding_date)}
                    <EstimatedDateBadge record={r} />
                  </TableCell>
                  <TableCell>
                    {canViewAnimals ? (
                      <Link href={`/animals/${r.doe_id}`} className="text-primary underline">
                        {r.doe_tag ?? `${femaleNounCap} #${r.doe_id}`}
                      </Link>
                    ) : (
                      r.doe_tag ?? `${femaleNounCap} #${r.doe_id}`
                    )}
                  </TableCell>
                  <TableCell>
                    <SireLabel record={r} canViewAnimals={canViewAnimals} />
                  </TableCell>
                  <TableCell>{cycleText(r)}</TableCell>
                  <TableCell>
                    {r.ultrasound_done ? (
                      <span className="inline-flex items-center gap-1 text-success">
                        <CircleCheckBig aria-hidden="true" className="size-3.5" />
                        {t("breeding.table.ultrasoundDone")}
                      </span>
                    ) : r.ultrasound_date ? (
                      <span className="inline-flex items-center gap-1 text-warning-tint-foreground">
                        <Clock aria-hidden="true" className="size-3.5" />
                        {t("breeding.table.ultrasoundDue", {
                          date: formatDate(r.ultrasound_date),
                        })}
                      </span>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell>{r.kid_count_detected ?? "—"}</TableCell>
                  <TableCell>{formatDate(r.expected_kidding_date)}</TableCell>
                  <TableCell>
                    <OutcomeBadge outcome={r.outcome} language={language} />
                    {r.outcome === "ABORTED" && r.loss_date && (
                      <div className="mt-1 text-xs text-muted-foreground">
                        <p>
                          {formatDate(r.loss_date)} ·{" "}
                          {enumLabel("lossCause", r.loss_cause ?? "UNKNOWN", language)}
                        </p>
                        {r.loss_notes && (
                          <details>
                            <summary className="cursor-pointer">
                              {t("breeding.card.lossNotes")}
                            </summary>
                            <p className="max-w-80 whitespace-pre-wrap break-words">{r.loss_notes}</p>
                          </details>
                        )}
                      </div>
                    )}
                  </TableCell>
                  {canManage && (
                    <TableCell className="text-right">
                      {recordActions(r)}
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </div>
          {listSettling && (
            <p role="status" className="pt-3 text-sm text-muted-foreground">
              {t("breeding.updating")}
            </p>
          )}
          <PaginationControls
            total={payload.total}
            limit={payload.limit}
            offset={payload.offset}
            onOffsetChange={setOffset}
            label={t("breeding.list.paginationLabel")}
            disabled={listSettling}
          />
        </DataTableCard>
      )}

      {canManage && (
        <UnrecordedPregnancyDialog
          key={pregnancyLinkOpen ? `link-${pregnancyPrefill?.id}` : "header"}
          open={pregnancyOpen || pregnancyLinkOpen}
          onOpenChange={(open) => {
            setPregnancyOpen(open);
            if (!open && pregnancyPrefill !== null) setDismissedPregnancyLink(pregnancyPrefill.id);
          }}
          isOwner={perms.isOwner}
          prefill={pregnancyLinkOpen ? pregnancyPrefill : null}
          onSaved={refresh}
        />
      )}
      {canManage && (
        <NewBreedingDialog
          open={newOpen}
          onOpenChange={setNewOpen}
          candidateAvailability={candidateAvailability}
          onSaved={refresh}
        />
      )}
      {activeUltrasound && (
        <UltrasoundDialog
          key={activeUltrasound.id}
          record={activeUltrasound}
          onClose={() => {
            // Only the deep-linked record's OWN dismissal may retire the deep
            // link. This handler also serves rows the operator opened by hand
            // while the deep-linked record was still being fetched; latching
            // there silently dropped the task they arrived from, leaving
            // ?ultrasound_id= in the address bar with no UI trace and no way
            // back short of a reload.
            if (activeUltrasound.id === requestedUltrasoundId) {
              setDismissedPrefillId(requestedUltrasoundId);
            }
            setUltrasoundFor(null);
          }}
          onSaved={refresh}
        />
      )}
      {lossFor && (
        <PregnancyLossDialog
          key={lossFor.id}
          record={lossFor}
          onClose={() => setLossFor(null)}
          onSaved={refresh}
        />
      )}
    </div>
  );
}

export default function BreedingPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("common.loading")}</span>
          <PageSkeleton stats={3} cards={1} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="breeding.view"
        label={t("breeding.title")}
        description={t("breeding.description")}
        stats={3}
        cards={1}
        announce
      >
        <BreedingPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
