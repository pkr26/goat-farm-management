"use client";

/** Kidding — parity with v1's kidding/list.html (overdue/upcoming/history) + new as a dialog. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Baby, CalendarClock, Plus, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Controller, useFieldArray, useForm, useWatch, type FieldErrors } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  kiddingPregnanciesApiKiddingPregnanciesGet,
  useCreateKiddingApiKiddingPost,
  useKiddingPregnancyApiKiddingPregnanciesBreedingRecordIdGet,
  useKiddingListApiKiddingGet,
} from "@/api/generated/endpoints";
import type { BreedingRecordOut, KiddingRecordOut } from "@/api/generated/models";
import { BackLink } from "@/components/back-link";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { CoccidiosisConfirmationDialog } from "@/components/coccidiosis-confirmation-dialog";
import { PregnancyLossDialog } from "@/components/pregnancy-loss-dialog";
import {
  RemotePicker,
  type RemotePickerLoadArgs,
  type RemotePickerPage,
} from "@/components/remote-picker";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PageSkeleton } from "@/components/skeletons";
import { farmVocabulary, type FarmVocabulary } from "@/lib/farm-vocabulary";
import { PaginationControls } from "@/components/pagination-controls";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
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
import { ApiError} from "@/lib/api-client";
import { useBackLinkLabel } from "@/lib/back-link";
import { enumLabel } from "@/lib/enum-labels";
import { useLanguage, useT, type Language, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { useMutationError } from "@/lib/mutations";
import { addDays, daysBetween, farmToday, formatDate } from "@/lib/format";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { permittedAppPath } from "@/lib/permission-navigation";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";

/** Deep-link ids arrive as raw query strings; anything that is not a positive
 * safe integer is ignored. */
function parsePositiveId(raw: string | null): number | null {
  if (raw === null || !/^\d+$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}



const EASES = ["NORMAL", "ASSISTED", "DIFFICULT", "CAESAREAN"] as const;
const KID_STATUSES = ["ALIVE", "STILLBORN", "DIED"] as const;
/** Tri-state yes/no facts (colostrum, navel dip, placenta): "unrecorded"
 * maps to null on the wire — the backend reads null as "not captured",
 * never as a false care metric. */
const TRI_STATES = ["yes", "no", "unrecorded"] as const;
/** Tri-state select value → label map, resolved per language. */
const triStateItems = (t: TFn): Record<string, string> => ({
  yes: t("common.yes"),
  no: t("common.no"),
  unrecorded: t("kidding.form.notRecorded"),
});
/** value → label maps for the root `items` prop: without them, Base UI's
 * Select.Value renders the raw value in the closed trigger. */
const easeItems = (language: Language): Record<string, string> =>
  Object.fromEntries(EASES.map((e) => [e, enumLabel("ease", e, language)]));
const kidStatusItems = (language: Language): Record<string, string> =>
  Object.fromEntries(KID_STATUSES.map((s) => [s, enumLabel("kidStatus", s, language)]));
const kidSexItems = (language: Language): Record<string, string> => ({
  F: enumLabel("sex", "F", language),
  M: enumLabel("sex", "M", language),
});
const KIDDING_HISTORY_LIMIT = 50;
const DUE_LIST_LIMIT = 25;

/** Per-kid schema, built per farm: the backend rejects a recorded birth
 * weight outside the species' credible newborn band (birth_weight_kg_range —
 * goat 0.5–8 kg), so mirror the bounds inline instead of
 * bouncing the whole kidding with an opaque server 422. The messages resolve
 * through the i18n catalog, so the factory takes the caller's `t` (health
 * page precedent). */
const buildKidSchema = (t: TFn, vocabulary: FarmVocabulary) =>
  z.object({
    tag: z.string().max(50, t("kidding.validation.tagMax", { max: 50 })).optional(),
    // breeding-04 (UI-024): "" until the worker chooses. A kid's sex cannot
    // be edited after the save, so nothing is pre-selected.
    sex: z.enum(["", "M", "F"]),
    birth_weight: z
      .number()
      .min(
        vocabulary.facts.birthWeightKg.min,
        t("kidding.validation.birthWeightMin", {
          young: t("kidding.noun.young"),
          min: vocabulary.facts.birthWeightKg.min,
        }),
      )
      .max(
        vocabulary.facts.birthWeightKg.max,
        t("kidding.validation.birthWeightMax", {
          young: t("kidding.noun.young"),
          max: vocabulary.facts.birthWeightKg.max,
        }),
      )
      .nullish(),
    status: z.enum(["", ...KID_STATUSES]),
    // Required exactly when the kid died, mirroring KidIn (schemas/kidding.py).
    mortality_reported_at: z.string().optional(),
    // Neonatal care facts; "unrecorded" → null (KidIn colostrum_within_2h /
    // navel_dipped). STILLBORN rows keep the defaults and omit the keys.
    colostrum: z.enum(TRI_STATES),
    navel: z.enum(TRI_STATES),
    dam_rejected: z.boolean(),
  });
/** The farm vocabulary threads the species numbers through every validation
 * message, and the i18n catalog threads the nouns, so the schema is built per
 * farm per language. Exported for direct schema-level testing of the inline
 * gates. */
export function buildKiddingSchema(
  t: TFn,
  vocabulary: FarmVocabulary,
  { futureMessage }: { futureMessage?: string } = {},
) {
  return z
    .object({
      date: z
        .string()
        .regex(
          /^\d{4}-\d{2}-\d{2}$/,
          t("kidding.validation.dateInvalid"),
        )
        // breeding-fu-02: an estimated-date pregnancy's form says why in its
        // own window's terms (buildKiddingSchemaFor).
        .refine(
          (s) => s <= farmToday(),
          futureMessage ?? t("kidding.validation.dateFuture"),
        ),
      // breeding-04 (UI-024): "" until the worker chooses.
      ease: z.enum(["", ...EASES]),
      // Postpartum care facts, mirroring KiddingCreateIn: placenta_passed is
      // tri-state ("unrecorded" → null); mastitis_suspected defaults false.
      placenta: z.enum(TRI_STATES),
      mastitis_suspected: z.boolean(),
      // Backend KiddingCreateIn caps free text at MAX_FREE_TEXT_LENGTH (4000);
      // an over-long pasted note should fail inline like the pregnancy-loss
      // dialog's notes rather than only as a server 422 on submit.
      notes: z
        .string()
        .max(4_000, t("kidding.validation.notesTooLong", { max: 4_000 }))
        .optional(),
      kids: z
        .array(buildKidSchema(t, vocabulary))
        .min(
          1,
          t("kidding.validation.youngMin", { young: t("kidding.noun.young") }),
        )
        // Species litter cap (goat ≤4) mirrors
        // SpeciesProfile.max_litter_size — LitterSizeError on the server.
        // The wire schema's own ceiling (10) is looser on purpose.
        .max(
          vocabulary.facts.maxLitterSize,
          t("kidding.validation.litterMax", {
            parturition: t("kidding.noun.parturition"),
            max: vocabulary.facts.maxLitterSize,
            youngPlural: t("kidding.noun.youngPlural"),
          }),
        ),
    })
    .superRefine((values, ctx) => {
      // breeding-04 (UI-024): a kidding record cannot be edited, so the ease
      // and each kid's sex and status are explicit choices.
      if (values.ease === "") {
        ctx.addIssue({ code: "custom", path: ["ease"], message: t("kidding.easeRequired") });
      }
      values.kids.forEach((kid, index) => {
        if (kid.sex === "") {
          ctx.addIssue({
            code: "custom",
            path: ["kids", index, "sex"],
            message: t("kidding.kid.sexRequired"),
          });
        }
        if (kid.status === "") {
          ctx.addIssue({
            code: "custom",
            path: ["kids", index, "status"],
            message: t("kidding.kid.statusRequired"),
          });
        }
      });
      // Mirrors services/kidding.py: a died kid needs a mortality date that is on
      // or after the kidding date and not in the future.
      values.kids.forEach((kid, index) => {
        if (kid.status !== "DIED") return;
        const reported = kid.mortality_reported_at?.trim();
        const path = ["kids", index, "mortality_reported_at"];
        if (!reported) {
          ctx.addIssue({
            code: "custom",
            path,
            message: t("kidding.validation.mortalityRequired"),
          });
        } else if (reported < values.date) {
          ctx.addIssue({
            code: "custom",
            path,
            message: t("kidding.validation.mortalityBeforeParturition", {
              parturition: t("kidding.noun.parturition"),
            }),
          });
        } else if (reported > farmToday()) {
          ctx.addIssue({
            code: "custom",
            path,
            message: t("kidding.validation.dateFuture"),
          });
        }
      });
    });
}
type KiddingValues = z.infer<ReturnType<typeof buildKiddingSchema>>;

/** The kidding date's floor depends on the pregnancy being closed, so it is
 * layered on per record: record_kidding() rejects both a gestation below the
 * species minimum and a delivery predating its own confirmation scan. The
 * band is species-specific (goats 100–200 days) and comes
 * from the farm vocabulary, mirroring backend/app/models/species.py.
 * Catching violations here saves the operator from entering every kid row
 * first. */
function buildKiddingSchemaFor(
  t: TFn,
  vocabulary: FarmVocabulary,
  earliestDate: string,
  latestDate: string,
  estimated: boolean,
) {
  // breeding-fu-02: a pregnancy recorded from an estimated service date is
  // anchored on its confirmation, so a refused late date says so ("200 days
  // after the pregnancy was confirmed, or today"), never "gestation over 200
  // days" from a service date that is only an estimate. Its latest date is
  // never after today, so the same sentence answers a future date too.
  const afterWindow = estimated
    ? t("kidding.validation.dateAfterWindowEstimated", {
        date: formatDate(latestDate),
        days: vocabulary.facts.gestationWindowDays.max,
      })
    : t("kidding.validation.dateAfterWindow", {
        parturition: t("kidding.noun.parturitionCap"),
        date: formatDate(latestDate),
        days: vocabulary.facts.gestationWindowDays.max,
      });
  return buildKiddingSchema(
    t,
    vocabulary,
    estimated ? { futureMessage: afterWindow } : {},
  ).superRefine((values, ctx) => {
    if (values.date && values.date < earliestDate) {
      ctx.addIssue({
        code: "custom",
        path: ["date"],
        message: t("kidding.validation.dateBeforeWindow", {
          parturition: t("kidding.noun.parturitionCap"),
          date: formatDate(earliestDate),
        }),
      });
    }
    if (values.date && values.date > latestDate) {
      ctx.addIssue({
        code: "custom",
        path: ["date"],
        message: afterWindow,
      });
    }
  });
}

/** True when the kid row at `index` is in the DIED state. Extracted so the
 * watched-values chain lives in statement context. */
/** A kid-row field error message. Every call site renders behind a guard that
 *  establishes the field error exists, so the chains cannot dereference null.
 *  Extracted so that invariant can be disabled in statement context. */
function kidErrorMessage(
  errors: FieldErrors<KiddingValues>,
  index: number,
  field: "tag" | "sex" | "status" | "birth_weight" | "mortality_reported_at",
): string | undefined {
  return errors.kids?.[index]?.[field]?.message;
}

/** The post-save explainer under the kid rows. Hoisted so the species
 *  conditional lives in statement context.
 *
 *  breeding-01: it must say where the kids really go. A doe bought in kid can
 *  deliver during her purchase quarantine; she and her kids then stay in
 *  QUARANTINE until her batch's release moves them to RECOVERY together
 *  (backend record_kidding), and sending them to the recovery pen early would
 *  break the quarantine. A kid gets the herd buck as its sire only when the
 *  service names one (buck_id): an off-farm buck or an AI straw links the dam
 *  alone. */
function kiddingOutcomeNote(
  t: TFn,
  vocabulary: FarmVocabulary,
  breeding: BreedingRecordOut,
): string {
  const args = {
    youngPlural: t("kidding.noun.youngPlural"),
    parturition: t("kidding.noun.parturition"),
    days: vocabulary.facts.weaningDays,
    parents: t(
      breeding.buck_id !== null && breeding.buck_id !== undefined
        ? "kidding.dialog.parentsDamSire"
        : "kidding.dialog.parentsDamOnly",
    ),
  };
  if (breeding.doe_current_bucket === "QUARANTINE") {
    return t("kidding.dialog.outcomeNoteQuarantine", args);
  }
  return t(
    vocabulary.facts.youngStayWithDam
      ? "kidding.dialog.outcomeNoteWithDam"
      : "kidding.dialog.outcomeNotePens",
    args,
  );
}

function isDiedKid(
  values: KiddingValues["kids"] | undefined,
  index: number,
): boolean {
  return values?.[index]?.status === "DIED";
}

/** A new kid row: nothing about the kid is pre-selected (breeding-04). */
function emptyKid(): KiddingValues["kids"][number] {
  return {
    tag: "",
    sex: "",
    birth_weight: null,
    status: "",
    mortality_reported_at: "",
    colostrum: "unrecorded",
    navel: "unrecorded",
    dam_rejected: false,
  };
}

/** The kid rows a dialog opens with: as many as the scan saw (1-4), else
 * one (breeding-04; it used to pre-fill twins whatever the scan said). */
function initialKidRows(detected: number | null | undefined, maxLitterSize: number) {
  const rows =
    typeof detected === "number" && Number.isInteger(detected) && detected >= 1
      ? Math.min(detected, maxLitterSize)
      : 1;
  return Array.from({ length: rows }, emptyKid);
}

/** A choice the schema has already required (superRefine above). */
function chosen<T extends string>(value: T | ""): T {
  if (value === "") throw new Error("kidding: an unchosen value passed validation");
  return value;
}

/** Tri-state select value → wire boolean (null = not recorded). */
function triStateToBool(value: (typeof TRI_STATES)[number]): boolean | null {
  return value === "unrecorded" ? null : value === "yes";
}

function RecordKiddingDialog({
  breeding,
  onClose,
  onSaved,
  onRecordLoss,
}: {
  breeding: BreedingRecordOut;
  onClose: () => void;
  onSaved: () => void;
  /** duties-06: the form a duty link opened leaves the page when it closes,
   * so it offers the pregnancy's loss itself (she aborted unseen): this
   * hands over to the loss dialog without leaving. */
  onRecordLoss?: () => void;
}) {
  const mutation = useCreateKiddingApiKiddingPost();
  const createFlight = useSingleFlight();
  const { language } = useLanguage();
  const t = useT();
  const mutationErrorMessage = useMutationError();
  const vocabulary = farmVocabulary;
  const femaleNounCap = t("kidding.noun.femaleCap");
  const youngNounCap = t("kidding.noun.youngCap");
  const triItems = triStateItems(t);
  const [formError, setFormError] = useState<string | null>(null);
  // Computed per render, NOT memoized: the ceiling `min(gestation max, farmToday())`
  // rolls forward at midnight, and a memo whose deps omit "today" kept a dialog held
  // open across midnight on the old ceiling in both the schema and the input's min/max.
  // addDays string math is trivial, and the dialog remounts per record
  // (key={activeRecord.id}) so the default date stays mount-fresh.
  // breeding-01: a pregnancy recorded from an off-farm or unrecorded service
  // has an estimated service date, often weeks off. Its window is anchored on
  // the confirmation instead (record_kidding): from the confirmation day to
  // the longest gestation after it.
  const confirmationAnchor =
    breeding.service_date_estimated && breeding.ultrasound_result_date
      ? breeding.ultrasound_result_date
      : null;
  const earliestKiddingDate = (() => {
    if (confirmationAnchor !== null) return confirmationAnchor;
    const minGestationDate = addDays(
      breeding.breeding_date,
      vocabulary.facts.gestationWindowDays.min,
    );
    return breeding.ultrasound_result_date && breeding.ultrasound_result_date > minGestationDate ? breeding.ultrasound_result_date : minGestationDate;
  })();
  const latestKiddingDate = (() => {
    const maxGestationDate = addDays(
      confirmationAnchor ?? breeding.breeding_date,
      vocabulary.facts.gestationWindowDays.max,
    );
    const today = farmToday();
    return maxGestationDate < today ? maxGestationDate : today;
  })();
  const estimatedWindow = confirmationAnchor !== null;
  const resolver = useMemo(
    () =>
      zodResolver(
        buildKiddingSchemaFor(
          t,
          vocabulary,
          earliestKiddingDate,
          latestKiddingDate,
          estimatedWindow,
        ),
      ),
    [t, vocabulary, earliestKiddingDate, latestKiddingDate, estimatedWindow],
  );
  const {
    control,
    register,
    handleSubmit,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<KiddingValues>({
    resolver,
    defaultValues: {
      // A long-running pregnancy can reach its species' gestation ceiling
      // before the operator opens this dialog. Defaulting to today in that
      // case immediately made the untouched form invalid, even though the
      // input itself correctly advertised the earlier ceiling.
      date: latestKiddingDate,
      // breeding-04 (UI-024): no pre-selected ease; it is the worker's answer.
      ease: "",
      placenta: "unrecorded",
      mastitis_suspected: false,
      notes: "",
      // As many rows as the scan saw (1-4), else one; never pre-filled twins.
      kids: initialKidRows(breeding.kid_count_detected, vocabulary.facts.maxLitterSize),
    },
  });
  const { fields, append, remove } = useFieldArray({ control, name: "kids" });
  const kiddingDate = useWatch({ control, name: "date" });
  const kidValues = useWatch({ control, name: "kids" });

  async function onSubmit(values: KiddingValues) {
    await createFlight.run(async () => {
      setFormError(null);
      // Same-farm fence: the write keeps its captured X-Farm-Id, but this
      // continuation must not touch another farm's UI (M-2).
      const stillOwnsFarm = captureFarmScope();
      try {
        await mutation.mutateAsync({
          data: {
            breeding_record_id: breeding.id,
            date: values.date,
            ease: chosen(values.ease),
            placenta_passed: triStateToBool(values.placenta),
            mastitis_suspected: values.mastitis_suspected,
          notes: values.notes?.trim() ? values.notes.trim() : null,
            kids: values.kids.map((k) => {
              // KidIn forbids the neonatal-care keys entirely for a
              // stillborn kid (_stillborn_takes_no_neonatal_care), so they
              // are omitted rather than nulled on that arm.
              if (k.status === "STILLBORN") {
                return {
                  tag: k.tag?.trim() ? k.tag.trim() : null,
                  sex: chosen(k.sex),
                  birth_weight: k.birth_weight ?? null,
                  status: k.status,
                  mortality_reported_at: null,
                };
              }
              return {
                tag: k.tag?.trim() ? k.tag.trim() : null,
                sex: chosen(k.sex),
                birth_weight: k.birth_weight ?? null,
                status: chosen(k.status),
                // KidIn forbids the date unless the kid died, so never send a stale one.
                mortality_reported_at:
                  k.status === "DIED" ? (k.mortality_reported_at ?? null) : null,
                colostrum_within_2h: triStateToBool(k.colostrum),
                navel_dipped: triStateToBool(k.navel),
                dam_rejected: k.dam_rejected,
              };
            }),
          },
        });
        if (!stillOwnsFarm()) return;
        toast.success(t("kidding.toast.recorded"), { scope: `kidding:${breeding.id}` });
        onClose();
        onSaved();
      } catch (err) {
        // L-26: after a farm switch this stale failure must not paint another farm's
        // dialog or toast its error.
        if (!stillOwnsFarm()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        // ui-bug-02-fu: this pregnancy's kidding saved on a later try settles
        // this failure.
        toast.error(message, { scope: `kidding:${breeding.id}` });
      }
    });
  }

  return (
    <Dialog
      open
    onOpenChange={(open) => !open && !isSubmitting && !createFlight.pending && onClose()}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {t("kidding.record", { parturition: t("kidding.noun.parturition") })}
          </DialogTitle>
          <DialogDescription>
            {t("kidding.dialog.description", {
              female: femaleNounCap,
              doeTag: breeding.doe_tag || `#${breeding.doe_id}`,
              date: formatDate(breeding.expected_kidding_date),
            })}
            {breeding.kid_count_detected
              ? t("kidding.dialog.detectedSuffix", { count: breeding.kid_count_detected })
              : ""}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="kidding_date">
                {t("kidding.dialog.dateLabel", { parturition: t("kidding.noun.parturitionCap") })}
              </Label>
              <Input
                id="kidding_date"
                type="date"
                disabled={isSubmitting || createFlight.pending}
                min={earliestKiddingDate}
                max={latestKiddingDate}
                aria-invalid={Boolean(errors.date) || undefined}
                aria-describedby={
                  errors.date
                    ? "kidding-date-error"
                    : confirmationAnchor !== null
                      ? "kidding-estimated-window"
                      : undefined
                }
                {...register("date")}
              />
              {confirmationAnchor !== null && (
                <p
                  id="kidding-estimated-window"
                  data-testid="kidding-estimated-window"
                  className="text-xs text-muted-foreground"
                >
                  {/* breeding-fu-02: the last day the form accepts (the
                      confirmation + 200 days, or today if sooner), not a
                      date months ahead it would refuse. */}
                  {t("kidding.dialog.estimatedWindow", {
                    from: formatDate(earliestKiddingDate, language),
                    to: formatDate(latestKiddingDate, language),
                  })}
                </p>
              )}
              {errors.date && (
                <p id="kidding-date-error" role="alert" className="text-sm text-destructive">
                  {errors.date.message}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="kidding-ease">{t("kidding.form.ease")}</Label>
              <Controller
                control={control}
                name="ease"
                render={({ field }) => (
                  <Select
                    value={field.value || null}
                    disabled={isSubmitting || createFlight.pending}
                    onValueChange={field.onChange}
                    items={easeItems(language)}
                  >
                    <SelectTrigger
                      id="kidding-ease"
                      className="w-full"
                      aria-invalid={Boolean(errors.ease) || undefined}
                      aria-describedby={errors.ease ? "kidding-ease-error" : undefined}
                    >
                      <SelectValue placeholder={t("kidding.form.choose")} />
                    </SelectTrigger>
                    <SelectContent>
                      {EASES.map((e) => (
                        <SelectItem key={e} value={e}>
                          {easeItems(language)[e]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
              {errors.ease && (
                <p id="kidding-ease-error" role="alert" className="text-sm text-destructive">
                  {errors.ease.message}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="kidding-placenta">{t("kidding.form.placenta")}</Label>
              <Controller
                control={control}
                name="placenta"
                render={({ field }) => (
                  <Select
                    value={field.value}
                    disabled={isSubmitting || createFlight.pending}
                    onValueChange={field.onChange}
                    items={triItems}
                  >
                    <SelectTrigger id="kidding-placenta" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TRI_STATES.map((v) => (
                        <SelectItem key={v} value={v}>
                          {triItems[v]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Controller
              control={control}
              name="mastitis_suspected"
              render={({ field }) => (
                <Checkbox
                  id="kidding-mastitis"
                  checked={field.value}
                  disabled={isSubmitting || createFlight.pending}
                  onCheckedChange={(checked) => field.onChange(checked === true)}
                />
              )}
            />
            <Label htmlFor="kidding-mastitis" className="font-normal">
              {t("kidding.form.mastitis")}
            </Label>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="kidding_notes">{t("kidding.form.notes")}</Label>
            <Textarea
              id="kidding_notes"
              disabled={isSubmitting || createFlight.pending}
              rows={2}
              maxLength={4_000}
              aria-invalid={Boolean(errors.notes) || undefined}
              aria-describedby={errors.notes ? "kidding-notes-error" : undefined}
              {...register("notes")}
            />
            {errors.notes && (
              <p id="kidding-notes-error" role="alert" className="text-sm text-destructive">
                {errors.notes.message}
              </p>
            )}
          </div>

          {/* handleSubmit freezes `values` at click time, so a kid row added
              or removed while the POST is in flight is silently dropped from
              the request — and the dialog then closes showing the edited list
              as though it had been saved. Alive kids auto-create animals, so
              that divergence is durable. Bounded by the api-client request
              timeout, this can never stay disabled. */}
          <fieldset
            className="space-y-2"
            aria-labelledby="kidding-kids-label"
            disabled={isSubmitting || createFlight.pending}
          >
            <div className="flex items-center justify-between">
              <span id="kidding-kids-label" className="text-sm font-medium">
                {t("kidding.noun.youngPluralCap")}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={fields.length >= vocabulary.facts.maxLitterSize}
                onClick={() => append(emptyKid())}
              >
                <Plus />
                {t("kidding.dialog.addYoung", { young: t("kidding.noun.young") })}
              </Button>
            </div>
            {fields.map((field, index) => (
              <div
                key={field.id}
                className="grid grid-cols-2 gap-2 rounded-lg border p-3 sm:grid-cols-[1fr_90px_110px_120px_auto] sm:items-end sm:border-0 sm:p-0"
              >
                <div className="col-span-2 space-y-1 sm:col-span-1">
                  <Label htmlFor={`kid-${field.id}-tag`} className="text-xs">
                    {t("kidding.dialog.youngTagLabel", { young: youngNounCap, index: index + 1 })}
                  </Label>
                  <Input
                    id={`kid-${field.id}-tag`}
                    aria-invalid={Boolean(errors.kids?.[index]?.tag) || undefined}
                    aria-describedby={
                      errors.kids?.[index]?.tag ? `kid-${field.id}-tag-error` : undefined
                    }
                    {...register(`kids.${index}.tag`)}
                    placeholder={t("kidding.dialog.tagPlaceholder")}
                  />
                  {errors.kids?.[index]?.tag && (
                    <p
                      id={`kid-${field.id}-tag-error`}
                      role="alert"
                      className="text-sm text-destructive"
                    >
                      {kidErrorMessage(errors, index, "tag")}
                    </p>
                  )}
                </div>
                <div className="space-y-1">
                  <Label htmlFor={`kid-${field.id}-sex`} className="text-xs">
                    {t("kidding.dialog.youngSexLabel", { young: youngNounCap, index: index + 1 })}
                  </Label>
                  <Controller
                    control={control}
                    name={`kids.${index}.sex`}
                    render={({ field: f }) => (
                      <Select
                        value={f.value || null}
                        onValueChange={f.onChange}
                        items={kidSexItems(language)}
                      >
                        <SelectTrigger
                          id={`kid-${field.id}-sex`}
                          size="sm"
                          aria-invalid={Boolean(errors.kids?.[index]?.sex) || undefined}
                          aria-describedby={
                            errors.kids?.[index]?.sex ? `kid-${field.id}-sex-error` : undefined
                          }
                        >
                          <SelectValue placeholder={t("kidding.form.choose")} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="M">{kidSexItems(language).M}</SelectItem>
                          <SelectItem value="F">{kidSexItems(language).F}</SelectItem>
                        </SelectContent>
                      </Select>
                    )}
                  />
                  {errors.kids?.[index]?.sex && (
                    <p
                      id={`kid-${field.id}-sex-error`}
                      role="alert"
                      className="text-sm text-destructive"
                    >
                      {kidErrorMessage(errors, index, "sex")}
                    </p>
                  )}
                </div>
                <div className="space-y-1">
                  <Label htmlFor={`kid-${field.id}-weight`} className="text-xs">
                    {t("kidding.dialog.youngWeightLabel", {
                      young: youngNounCap,
                      index: index + 1,
                    })}
                  </Label>
                  <Input
                    id={`kid-${field.id}-weight`}
                    type="number"
                    step="0.1"
                    min="0"
                    max="1000"
                    aria-invalid={Boolean(errors.kids?.[index]?.birth_weight) || undefined}
                    aria-describedby={
                      errors.kids?.[index]?.birth_weight
                        ? `kid-${field.id}-weight-error`
                        : undefined
                    }
                    {...register(`kids.${index}.birth_weight`, {
                      setValueAs: (v) => (v === "" || v == null ? null : Number(v)),
                    })}
                  />
                  {errors.kids?.[index]?.birth_weight && (
                    <p
                      id={`kid-${field.id}-weight-error`}
                      role="alert"
                      className="text-sm text-destructive"
                    >
                      {kidErrorMessage(errors, index, "birth_weight")}
                    </p>
                  )}
                </div>
                <div className="space-y-1">
                  <Label htmlFor={`kid-${field.id}-status`} className="text-xs">
                    {t("kidding.dialog.youngStatusLabel", {
                      young: youngNounCap,
                      index: index + 1,
                    })}
                  </Label>
                  <Controller
                    control={control}
                    name={`kids.${index}.status`}
                    render={({ field: f }) => (
                      <Select
                        value={f.value || null}
                        onValueChange={(v) => {
                          f.onChange(v);
                          // Only a died kid may carry a mortality date.
                          if (v !== "DIED") {
                            setValue(`kids.${index}.mortality_reported_at`, "", {
                              shouldValidate: true,
                            });
                          }
                          // KidIn forbids neonatal-care facts on a stillborn
                          // kid, so returning to that status drops them.
                          if (v === "STILLBORN") {
                            setValue(`kids.${index}.colostrum`, "unrecorded");
                            setValue(`kids.${index}.navel`, "unrecorded");
                            setValue(`kids.${index}.dam_rejected`, false);
                          }
                        }}
                        items={kidStatusItems(language)}
                      >
                        <SelectTrigger
                          id={`kid-${field.id}-status`}
                          size="sm"
                          aria-invalid={Boolean(errors.kids?.[index]?.status) || undefined}
                          aria-describedby={
                            errors.kids?.[index]?.status
                              ? `kid-${field.id}-status-error`
                              : undefined
                          }
                        >
                          <SelectValue placeholder={t("kidding.form.choose")} />
                        </SelectTrigger>
                        <SelectContent>
                          {KID_STATUSES.map((s) => (
                            <SelectItem key={s} value={s}>
                              {kidStatusItems(language)[s]}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                  />
                  {errors.kids?.[index]?.status && (
                    <p
                      id={`kid-${field.id}-status-error`}
                      role="alert"
                      className="text-sm text-destructive"
                    >
                      {kidErrorMessage(errors, index, "status")}
                    </p>
                  )}
                </div>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  aria-label={t("kidding.dialog.removeYoung", {
                    young: t("kidding.noun.young"),
                    index: index + 1,
                  })}
                  disabled={fields.length <= 1}
                  onClick={() => remove(index)}
                  className="justify-self-end"
                >
                  <X />
                </Button>
                {/* Neonatal care applies to live (and died) kids only — a
                    stillborn never nursed, was never navel-dipped and cannot
                    be rejected by the dam, so the fields disappear with the
                    status and their keys stay off the wire. */}
                {kidValues?.[index]?.status !== "STILLBORN" && (
                  <div className="col-span-2 grid gap-2 sm:col-span-5 sm:grid-cols-[1fr_1fr_auto] sm:items-center">
                    <div className="space-y-1">
                      <Label htmlFor={`kid-${field.id}-colostrum`} className="text-xs">
                        {t("kidding.dialog.colostrumLabel", {
                          young: youngNounCap,
                          index: index + 1,
                        })}
                      </Label>
                      <Controller
                        control={control}
                        name={`kids.${index}.colostrum`}
                        render={({ field: f }) => (
                          <Select
                            value={f.value}
                            onValueChange={f.onChange}
                            items={triItems}
                          >
                            <SelectTrigger id={`kid-${field.id}-colostrum`} size="sm">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {TRI_STATES.map((v) => (
                                <SelectItem key={v} value={v}>
                                  {triItems[v]}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        )}
                      />
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor={`kid-${field.id}-navel`} className="text-xs">
                        {t("kidding.dialog.navelLabel", { young: youngNounCap, index: index + 1 })}
                      </Label>
                      <Controller
                        control={control}
                        name={`kids.${index}.navel`}
                        render={({ field: f }) => (
                          <Select
                            value={f.value}
                            onValueChange={f.onChange}
                            items={triItems}
                          >
                            <SelectTrigger id={`kid-${field.id}-navel`} size="sm">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              {TRI_STATES.map((v) => (
                                <SelectItem key={v} value={v}>
                                  {triItems[v]}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        )}
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <Controller
                        control={control}
                        name={`kids.${index}.dam_rejected`}
                        render={({ field: f }) => (
                          <Checkbox
                            id={`kid-${field.id}-dam-rejected`}
                            checked={f.value}
                            onCheckedChange={(checked) => f.onChange(checked === true)}
                          />
                        )}
                      />
                      <Label htmlFor={`kid-${field.id}-dam-rejected`} className="text-xs font-normal">
                        {t("kidding.dialog.damRejectedLabel", {
                          young: youngNounCap,
                          index: index + 1,
                        })}
                      </Label>
                    </div>
                  </div>
                )}
                {isDiedKid(kidValues, index) && (
                  <div className="col-span-2 space-y-1 sm:col-span-5">
                    <Label htmlFor={`kid-${field.id}-mortality`} className="text-xs">
                      {t("kidding.dialog.mortalityLabel", {
                        young: youngNounCap,
                        index: index + 1,
                      })}
                    </Label>
                    <Input
                      id={`kid-${field.id}-mortality`}
                      type="date"
                      min={kiddingDate}
                      max={farmToday()}
                      aria-invalid={
                        Boolean(errors.kids?.[index]?.mortality_reported_at) || undefined
                      }
                      aria-describedby={
                        errors.kids?.[index]?.mortality_reported_at
                          ? `kid-${field.id}-mortality-error`
                          : undefined
                      }
                      {...register(`kids.${index}.mortality_reported_at`)}
                    />
                    {errors.kids?.[index]?.mortality_reported_at && (
                      <p
                        id={`kid-${field.id}-mortality-error`}
                        role="alert"
                        className="text-sm text-destructive"
                      >
                        {kidErrorMessage(errors, index, "mortality_reported_at")}
                      </p>
                    )}
                  </div>
                )}
              </div>
            ))}
            <p className="text-xs text-muted-foreground" aria-live="polite">
              {t("kidding.dialog.listedCount", {
                count: fields.length,
                noun:
                  fields.length === 1 ? t("kidding.noun.young") : t("kidding.noun.youngPlural"),
              })}
              {breeding.kid_count_detected !== null &&
                breeding.kid_count_detected !== undefined &&
                breeding.kid_count_detected !== fields.length &&
                t("kidding.dialog.detectedMismatch", { count: breeding.kid_count_detected })}
            </p>
            {/* kidding-litter-and-colostrum (register Q6): what the colostrum
                answer decides for each kid's ET. */}
            <p className="text-xs text-muted-foreground" data-testid="kidding-colostrum-hint">
              {t("kidding.dialog.colostrumHint")}
            </p>
          </fieldset>

          <p
            className="text-sm text-muted-foreground"
            data-testid="kidding-outcome-note"
            data-quarantine={breeding.doe_current_bucket === "QUARANTINE" || undefined}
          >
            {kiddingOutcomeNote(t, vocabulary, breeding)}
          </p>
          <DialogFooter>
            {onRecordLoss && (
              <Button
                variant="destructive"
                type="button"
                className="sm:mr-auto"
                data-testid="kidding-record-loss"
                onClick={onRecordLoss}
                disabled={isSubmitting || createFlight.pending}
              >
                {t("kidding.row.recordLoss")}
              </Button>
            )}
            <Button
              variant="outline"
              type="button"
              onClick={onClose}
              disabled={isSubmitting || createFlight.pending}
            >
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={isSubmitting || createFlight.pending}>
              {isSubmitting || createFlight.pending
                ? t("kidding.form.saving")
                : formError
                  ? t("kidding.dialog.retrySubmit", {
                      parturition: t("kidding.noun.parturition"),
                    })
                  : t("kidding.dialog.submit", { parturition: t("kidding.noun.parturition") })}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Kids of a kidding record, inline: "tag (sex, status), …" with animal links.
 *  Recorded neonatal care follows the status in the same parentheses — only
 *  captured facts appear, so pre-care fixtures stay terse. */
function KidsCell({
  kidding,
  canViewAnimals,
}: {
  kidding: KiddingRecordOut;
  canViewAnimals: boolean;
}) {
  const { language } = useLanguage();
  const t = useT();
  const kids = kidding.kids ?? [];
  if (kids.length === 0) return <span>—</span>;
  return (
    <span>
      {kids.map((kid, i) => (
        <span key={kid.id}>
          {i > 0 && ", "}
          {kid.animal_id && canViewAnimals ? (
            <Link href={`/animals/${kid.animal_id}`} className="text-primary underline">
              {kid.tag || t("kidding.noun.young")}
            </Link>
          ) : (
            (kid.tag || t("kidding.noun.young"))
          )}{" "}
          (
          {[
            enumLabel("sex", kid.sex, language),
            kidStatusItems(language)[kid.status] ?? kid.status,
            kid.colostrum_within_2h === null
              ? null
              : t(
                  kid.colostrum_within_2h
                    ? "kidding.history.colostrumYes"
                    : "kidding.history.colostrumNo",
                ),
            kid.navel_dipped === null
              ? null
              : t(kid.navel_dipped ? "kidding.history.navelYes" : "kidding.history.navelNo"),
            kid.dam_rejected ? t("kidding.history.damRejected") : null,
            // kidding-litter-and-colostrum: the kid's colostral ET protection
            // as the kidding stored it (none for a stillborn kid).
            kid.colostral_et_protected === true
              ? t("kidding.history.etProtected")
              : kid.colostral_et_protected === false
                ? t("kidding.history.etUnprotected")
                : null,
          ]
            .filter(Boolean)
            .join(", ")}
          )
        </span>
      ))}
    </span>
  );
}

/** Postpartum facts under the ease badge: parity (server-derived), placenta
 *  and the mastitis flag — only what was recorded, kept on one muted line. */
function kiddingCareFacts(kidding: KiddingRecordOut, t: TFn): string | null {
  const facts = [
    kidding.parity !== null ? t("kidding.history.parityFact", { value: kidding.parity }) : null,
    kidding.placenta_passed === null
      ? null
      : t(kidding.placenta_passed ? "kidding.history.placentaYes" : "kidding.history.placentaNo"),
    kidding.mastitis_suspected ? t("kidding.history.mastitisFact") : null,
    // kidding-litter-and-colostrum (register Q4, H06-PARTIAL): the dam's ET
    // and tetanus status at this kidding, and a confirmed coccidiosis case.
    kidding.dam_et_status === "BOOSTED"
      ? t("kidding.history.damEtBoosted")
      : kidding.dam_et_status === "NOT_BOOSTED"
        ? t("kidding.history.damEtNotBoosted")
        : null,
    kidding.dam_tt_status === "BOOSTED"
      ? t("kidding.history.damTtBoosted")
      : kidding.dam_tt_status === "NOT_BOOSTED"
        ? t("kidding.history.damTtNotBoosted")
        : null,
    kidding.coccidiosis_confirmed_on
      ? t("kidding.history.coccidiosisConfirmed", {
          date: formatDate(kidding.coccidiosis_confirmed_on),
        })
      : null,
  ].filter(Boolean);
  return facts.length > 0 ? facts.join(" · ") : null;
}

/** The header's "Record kidding" (ui-bug-08): a picker of every confirmed
 * pregnancy still waiting for its kidding, whatever its expected date
 * (GET /api/kidding/pregnancies), so a doe that kids before she enters the
 * 30-day Upcoming queue can still be recorded. Each option shows the tag, the
 * expected date and the gestation day; the page opens the dialog for the
 * chosen pregnancy through its ?breeding_id= deep link. */
function RecordKiddingPicker({ onChoose }: { onChoose: (breedingId: number) => void }) {
  // One language for the catalog text and the dates inside it.
  const { t, language } = useLanguage();
  const femaleNounCap = t("kidding.noun.femaleCap");

  async function loadPage({
    query,
    offset,
    limit,
    signal,
  }: RemotePickerLoadArgs): Promise<RemotePickerPage> {
    const response = await kiddingPregnanciesApiKiddingPregnanciesGet(
      { q: query || undefined, limit, offset },
      { signal },
    );
    if (response.status !== 200) throw new Error("Could not load confirmed pregnancies.");
    // Gestation day on the farm's calendar: days since the (recorded or
    // estimated) service, the same count record_kidding checks the band on.
    const today = farmToday();
    return {
      options: response.data.pregnancies.map((r) => ({
        value: String(r.id),
        label: r.doe_tag || `${femaleNounCap} #${r.doe_id}`,
        description: `${t("kidding.table.expected")} ${formatDate(r.expected_kidding_date, language)} · ${t(
          "kidding.picker.gestationDay",
          { day: daysBetween(r.breeding_date, today) },
        )}`,
      })),
      total: response.data.total,
      nextOffset: offset + response.data.pregnancies.length,
    };
  }

  return (
    <RemotePicker
      id="kidding-record-picker"
      appearance="action"
      icon={<Baby />}
      // An action, not a field: it never holds a choice, so it always reads
      // "Record kidding" and the page acts on each pick.
      value=""
      onValueChange={(value) => {
        const breedingId = parsePositiveId(value);
        if (breedingId !== null) onChoose(breedingId);
      }}
      placeholder={t("kidding.header.record")}
      dialogTitle={t("kidding.picker.title")}
      dialogDescription={t("picker.animal.dialogDescription")}
      searchLabel={t("picker.animal.searchLabel")}
      searchPlaceholder={t("picker.animal.searchPlaceholder")}
      searchMaxLength={60}
      emptyMessage={t("kidding.picker.empty")}
      sourcePath="/api/kidding/pregnancies"
      // The option text is built in the reader's language.
      cacheKey={["kidding-pregnancy-picker", language]}
      loadPage={loadPage}
    />
  );
}

function KiddingPageContent({ perms }: { perms: PermissionsState }) {
  const queryClient = useQueryClient();
  const { language } = useLanguage();
  const t = useT();
  const femaleNounCap = t("kidding.noun.femaleCap");
  const { can } = perms;
  const allowed = can("kidding.view");
  const canManage = can("kidding.manage");
  // POST /api/breeding/{id}/abort is guarded by breeding.manage, not a
  // kidding permission: only offer the loss where it can be saved.
  const canRecordLoss = can("breeding.manage");
  // kidding-litter-and-colostrum: a litter's confirmed coccidiosis is a
  // clinical fact, POST /api/kidding/{id}/coccidiosis needs health.manage.
  const canConfirmCoccidiosis = can("health.manage");
  const [coccidiosisFor, setCoccidiosisFor] = useState<KiddingRecordOut | null>(null);
  const canViewAnimals = can("animals.view");
  const canViewBreeding = can("breeding.view");
  const [recordFor, setRecordFor] = useState<BreedingRecordOut | null>(null);
  const [lossFor, setLossFor] = useState<BreedingRecordOut | null>(null);
  const router = useRouter();
  // Scope dismissal to one URL intent. A query-only navigation can reuse this
  // component for a different pregnancy and must still open its dialog.
  const [dismissedPrefillId, setDismissedPrefillId] = useState<number | null>(null);
  // Read from the router, not window.location: Next commits the browser URL in
  // an insertion effect, after this component has already rendered.
  const searchParams = useSearchParams();
  const requestedBreedingId = parsePositiveId(searchParams.get("breeding_id"));
  // duties-06 (fe-livestock-3, product-ux-gaps-2): a duty link (the tablet
  // board, the duty board, the dashboard's Record) names the page it came
  // from. As on the health page, only an app path this operator may open is
  // honoured; anything else is ignored, never followed.
  const returnTo = permittedAppPath(searchParams.get("returnTo"), can);
  const backLabel = useBackLinkLabel(returnTo);
  const backLink =
    returnTo !== null && backLabel !== null ? <BackLink href={returnTo} label={backLabel} /> : null;
  // The header picker reuses ?breeding_id= to open its choice. A doe chosen
  // there is a dialog opened by hand: it never leaves the page.
  const [pickedBreedingId, setPickedBreedingId] = useState<number | null>(null);
  /** The pregnancy the duty link opened, whose form goes back to returnTo
   * when it is saved or closed; null when there is nowhere to go back to. */
  const returnsFromRecord =
    returnTo !== null && requestedBreedingId !== null && requestedBreedingId !== pickedBreedingId
      ? requestedBreedingId
      : null;
  // The pregnancy the page last went back for. Its dialog reports a save by
  // closing and then saving, and one visit must navigate once.
  const leftForRecord = useRef<number | null>(null);
  function leaveDeepLink(recordId: number) {
    if (returnTo === null || leftForRecord.current === recordId) return;
    leftForRecord.current = recordId;
    router.push(returnTo);
  }
  const [historyOffset, setHistoryOffset] = useState(0);
  const [upcomingOffset, setUpcomingOffset] = useState(0);
  const [overdueOffset, setOverdueOffset] = useState(0);
  const query = useKiddingListApiKiddingGet(
    {
      limit: KIDDING_HISTORY_LIMIT,
      offset: historyOffset,
      upcoming_limit: DUE_LIST_LIMIT,
      upcoming_offset: upcomingOffset,
      overdue_limit: DUE_LIST_LIMIT,
      overdue_offset: overdueOffset,
    },
    { query: { enabled: allowed, placeholderData: (previous) => previous } },
  );
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const queuesSettling = query.isPlaceholderData;
  const pagedPrefillRecord = payload
    ? [...payload.overdue, ...payload.upcoming].find(
        (record) => record.id === requestedBreedingId,
      )
    : undefined;
  const prefillRecordQuery = useKiddingPregnancyApiKiddingPregnanciesBreedingRecordIdGet(
    requestedBreedingId ?? 0,
    {
      query: {
        enabled:
          canManage &&
          requestedBreedingId !== null &&
          payload !== undefined &&
          pagedPrefillRecord === undefined,
      },
    },
  );
  const fetchedPrefillRecord =
    prefillRecordQuery.data?.status === 200 ? prefillRecordQuery.data.data : undefined;
  const requestedRecord = pagedPrefillRecord ?? fetchedPrefillRecord;
  // A 404 from the pregnancy endpoint IS the stale-link case: the record was resolved
  // to another outcome or removed, so no explainer record can ever load. Treating it as
  // a load error produced a destructive banner whose Retry could never succeed.
  const deepLinkNotFound =
    prefillRecordQuery.isError &&
    prefillRecordQuery.error instanceof ApiError &&
    prefillRecordQuery.error.status === 404;
  const deepLinkedRecord =
    canManage &&
    // A deep link that resolves while the loss dialog is open waits for it
    // to close rather than stacking a second dialog on top.
    lossFor === null &&
    dismissedPrefillId !== requestedBreedingId &&
    requestedRecord?.outcome === "CONFIRMED_PREGNANT" &&
    !requestedRecord.has_kidding
      ? requestedRecord
      : null;
  const activeRecord = recordFor ?? deepLinkedRecord;
  // A deep link that resolved to a pregnancy that can no longer be recorded
  // used to vanish silently; keep the operator informed until cleared (L18).
  const staleDeepLink =
    canManage &&
    requestedBreedingId !== null &&
    dismissedPrefillId !== requestedBreedingId &&
    (deepLinkNotFound ||
      (requestedRecord !== undefined &&
        (requestedRecord.outcome !== "CONFIRMED_PREGNANT" || requestedRecord.has_kidding)));

  useEffect(() => {
    // Scope dismissal to one continuous URL intent. Query-only navigation can
    // clear the link and later revisit the same pregnancy without remounting
    // this page; retaining the old id forever would suppress that new visit.
    if (requestedBreedingId === null && dismissedPrefillId !== null) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- URL intent teardown
      setDismissedPrefillId(null);
    }
    if (requestedBreedingId === null && pickedBreedingId !== null) {
      setPickedBreedingId(null);
    }
    // A later link to the same pregnancy is a new visit, with its own way back.
    if (requestedBreedingId === null) leftForRecord.current = null;
  }, [dismissedPrefillId, pickedBreedingId, requestedBreedingId]);

  useEffect(() => {
    if (!payload) return;
    const lastHistoryOffset =
      payload.total === 0 ? 0 : Math.floor((payload.total - 1) / payload.limit) * payload.limit;
    const lastUpcomingOffset =
      payload.upcoming_total === 0
        ? 0
        : Math.floor((payload.upcoming_total - 1) / payload.upcoming_limit) *
          payload.upcoming_limit;
    const lastOverdueOffset =
      payload.overdue_total === 0
        ? 0
        : Math.floor((payload.overdue_total - 1) / payload.overdue_limit) * payload.overdue_limit;
    // Recording a kidding can remove the last pregnancy from a due page.
    // Re-home only the queue whose exact total no longer contains its offset.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (historyOffset > lastHistoryOffset) setHistoryOffset(lastHistoryOffset);
    if (upcomingOffset > lastUpcomingOffset) setUpcomingOffset(lastUpcomingOffset);
    if (overdueOffset > lastOverdueOffset) setOverdueOffset(lastOverdueOffset);
  }, [historyOffset, overdueOffset, payload, upcomingOffset]);

  function refresh() {
    invalidateFarmData(queryClient);
  }

  /** The header picker's choice goes through the deep link (?breeding_id=),
   * which opens the dialog whether or not the pregnancy is on a loaded page. */
  function openPregnancy(breedingId: number) {
    // The same doe chosen again after her dialog was cancelled: the URL does
    // not change, so lift the dismissal. Another doe's id is a new intent and
    // leaves it alone (clearing it first would flash the old doe's dialog).
    if (breedingId === dismissedPrefillId) setDismissedPrefillId(null);
    // duties-06: a doe chosen here keeps the way back (the back link) but
    // never takes the operator away when her form is saved or closed.
    setPickedBreedingId(breedingId);
    const params = new URLSearchParams(searchParams.toString());
    params.set("breeding_id", String(breedingId));
    router.replace(`/kidding?${params.toString()}`, { scroll: false });
  }

  if (query.isLoading || !payload) {
    if (query.isError) {
      return (
        <div className="space-y-3">
          {backLink}
          <div className="space-y-3" role="alert">
            <p className="text-sm text-destructive">
              {query.error instanceof ApiError
                ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
                : t("kidding.error.loadFailed", { parturition: t("kidding.noun.parturition") })}
            </p>
            <Button type="button" variant="outline" onClick={() => void query.refetch()}>
              {t("kidding.error.retry", { parturition: t("kidding.noun.parturition") })}
            </Button>
          </div>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <div>
          {backLink}
          <PageHeader
            title={t("kidding.title")}
            description={t("kidding.description", { parturition: t("kidding.noun.parturition") })}
          />
        </div>
        <div role="status" aria-live="polite">
          <span className="sr-only">
            {t("kidding.loading", { parturition: t("kidding.noun.parturition") })}
          </span>
          <PageSkeleton cards={2} />
        </div>
      </div>
    );
  }

  // "Xd late" compares against the active farm's calendar day.
  const today = farmToday();

  function recordButton(r: BreedingRecordOut, touch = false) {
    if (!canManage) return null;
    return (
      <Button
        variant="outline"
        size="sm"
        // ≥44px on the below-md cards — the phone is the worker's primary
        // device and 36px sm buttons sit under every mobile touch guideline.
        className={touch ? "h-11 px-4" : undefined}
        disabled={queuesSettling}
        onClick={() => setRecordFor(r)}
      >
        {t("kidding.record", { parturition: t("kidding.noun.parturition") })}
      </Button>
    );
  }

  /** An overdue doe has often aborted unseen (ui-bug-08): record the loss
   * here instead of hunting for her in the Breeding register. */
  function lossButton(r: BreedingRecordOut, touch = false) {
    if (!canRecordLoss) return null;
    return (
      <Button
        variant="destructive"
        size="sm"
        className={touch ? "h-11 px-4" : undefined}
        disabled={queuesSettling}
        onClick={() => setLossFor(r)}
      >
        {t("kidding.row.recordLoss")}
      </Button>
    );
  }

  /** Doe link-or-text, shared by the below-md cards (the tables inline the
   * same link). */
  function doeCell(doeId: number, doeTag: string | null | undefined) {
    return canViewAnimals ? (
      <Link href={`/animals/${doeId}`} className="text-primary underline">
        {doeTag || `${femaleNounCap} #${doeId}`}
      </Link>
    ) : (
      (doeTag || `${femaleNounCap} #${doeId}`)
    );
  }

  return (
    <div className="space-y-6">
      {query.isError && <StaleDataNotice onRetry={() => void query.refetch()} />}
      <div>
        {backLink}
        <PageHeader
          title={t("kidding.title")}
          description={t("kidding.description", { parturition: t("kidding.noun.parturition") })}
          actions={canManage ? <RecordKiddingPicker onChoose={openPregnancy} /> : undefined}
        />
      </div>

      {queuesSettling && (
        <p role="status" className="text-sm text-muted-foreground">
          {t("kidding.updating", { parturition: t("kidding.noun.parturition") })}
        </p>
      )}

      {staleDeepLink && (
        <div role="status" className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">
            {deepLinkNotFound
              ? t("kidding.deepLink.notFound", {
                  id: requestedBreedingId ?? 0,
                })
              : requestedRecord?.has_kidding
                ? t("kidding.deepLink.alreadyRecorded", {
                    id: requestedBreedingId ?? 0,
                    parturition: t("kidding.noun.parturition"),
                  })
                : t("kidding.deepLink.notConfirmed", {
                    id: requestedBreedingId ?? 0,
                    parturition: t("kidding.noun.parturition"),
                  })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setDismissedPrefillId(requestedBreedingId)}
          >
            {t("kidding.deepLink.clear")}
          </Button>
        </div>
      )}

      {prefillRecordQuery.isError && !deepLinkNotFound && (
        <div className="flex flex-wrap items-center gap-2" role="alert">
          <span className="text-sm text-destructive">
            {prefillRecordQuery.error instanceof ApiError
              ? mapServerError(t, prefillRecordQuery.error.detail, prefillRecordQuery.error.status, prefillRecordQuery.error.code)
              : t("kidding.error.loadLinkedFailed")}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void prefillRecordQuery.refetch()}
          >
            {t("kidding.error.retryLinked")}
          </Button>
        </div>
      )}
      {payload.overdue_total > 0 && (
        <DataTableCard
          className="border-destructive/30 bg-destructive/[0.04]"
          title={
            <span className="flex items-center gap-2 text-destructive">
              <AlertTriangle className="size-4" />
              {t("kidding.overdue.title", { parturition: t("kidding.noun.parturition") })}
            </span>
          }
          description={t("kidding.overdue.description", { count: payload.overdue_total })}
        >
          {/* Below md the overdue queue becomes a card per pregnancy — the
           * Record action is the whole point of this list, so it must be a
           * thumb-reachable 44px target, not a pan-and-squint table cell. */}
          <div className="space-y-2 md:hidden">
            {payload.overdue.map((r) => (
              <div key={r.id} className="space-y-2 rounded-xl border bg-card p-3 shadow-xs">
                <p className="font-medium">{doeCell(r.doe_id, r.doe_tag)}</p>
                <p className="text-xs text-muted-foreground">
                  {t("kidding.overdue.wasDue", { date: formatDate(r.expected_kidding_date) })}{" "}
                  {r.expected_kidding_date && (
                    <span className="text-destructive">
                      {t("kidding.overdue.daysLate", {
                        days: daysBetween(r.expected_kidding_date, today),
                      })}
                    </span>
                  )}
                </p>
                {(canManage || canRecordLoss) && (
                  <div className="flex flex-wrap gap-2">
                    {recordButton(r, true)}
                    {lossButton(r, true)}
                  </div>
                )}
              </div>
            ))}
          </div>
          <div className="hidden md:block">
          <Table className="min-w-[560px]">
            <TableHeader className="sr-only">
              <TableRow>
                <th scope="col">{femaleNounCap}</th>
                <th scope="col">{t("kidding.overdue.wasDueHead")}</th>
                <th scope="col">
                  {t("kidding.record", { parturition: t("kidding.noun.parturition") })}
                </th>
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.overdue.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>
                    {canViewAnimals ? (
                      <Link
                        href={`/animals/${r.doe_id}`}
                        className="text-primary underline"
                      >
                        {r.doe_tag || `${femaleNounCap} #${r.doe_id}`}
                      </Link>
                    ) : (
                      r.doe_tag || `${femaleNounCap} #${r.doe_id}`
                    )}
                  </TableCell>
                  <TableCell>
                    {t("kidding.overdue.wasDue", { date: formatDate(r.expected_kidding_date) })}{" "}
                    {r.expected_kidding_date && (
                      <span className="text-destructive">
                        {t("kidding.overdue.daysLate", {
                          days: daysBetween(r.expected_kidding_date, today),
                        })}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex flex-wrap items-center justify-end gap-2">
                      {recordButton(r)}
                      {lossButton(r)}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </div>
          <PaginationControls
            total={payload.overdue_total}
            limit={payload.overdue_limit}
            offset={payload.overdue_offset}
            onOffsetChange={setOverdueOffset}
            label={t("kidding.overdue.paginationLabel")}
            disabled={queuesSettling}
          />
        </DataTableCard>
      )}

      <DataTableCard
        title={t("kidding.upcoming.title")}
        description={t("kidding.upcoming.description", { count: payload.upcoming_total })}
      >
        {payload.upcoming.length === 0 ? (
          <EmptyState
            icon={CalendarClock}
            title={t("kidding.upcoming.emptyTitle")}
            description={t("kidding.upcoming.emptyDescription")}
          >
            {canViewBreeding && (
              <Link
                href="/breeding"
                className={buttonVariants({ variant: "default", size: "sm" })}
              >
                {t("kidding.upcoming.goToBreeding")}
              </Link>
            )}
          </EmptyState>
        ) : (
          <>
          {/* Below md the 6-column queue becomes a card per pregnancy. */}
          <div className="space-y-2 md:hidden">
            {payload.upcoming.map((r) => (
              <div key={r.id} className="space-y-2 rounded-xl border bg-card p-3 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">{doeCell(r.doe_id, r.doe_tag)}</span>
                  {r.expected_kidding_date && (
                    <Badge variant="secondary">
                      {t("kidding.upcoming.daysLeft", {
                        days: daysBetween(today, r.expected_kidding_date),
                      })}
                    </Badge>
                  )}
                </div>
                <p className="text-xs text-muted-foreground tabular-nums">
                  {t("kidding.upcoming.cardLine", {
                    bred: formatDate(r.breeding_date),
                    expected: formatDate(r.expected_kidding_date),
                    young: t("kidding.noun.youngPluralCap"),
                    count: r.kid_count_detected ?? "—",
                  })}
                </p>
                {recordButton(r, true)}
              </div>
            ))}
          </div>
          <div className="hidden md:block">
          <Table className="min-w-[720px]">
            <TableHeader>
              <TableRow>
                <TableHead>{femaleNounCap}</TableHead>
                <TableHead>{t("kidding.table.bred")}</TableHead>
                <TableHead>{t("kidding.table.expected")}</TableHead>
                <TableHead>{t("kidding.table.daysLeft")}</TableHead>
                <TableHead>
                  {t("kidding.table.youngDetected", {
                    young: t("kidding.noun.youngPluralCap"),
                  })}
                </TableHead>
                {canManage && <TableHead className="text-right" />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.upcoming.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>
                    {canViewAnimals ? (
                      <Link
                        href={`/animals/${r.doe_id}`}
                        className="text-primary underline"
                      >
                        {r.doe_tag || `${femaleNounCap} #${r.doe_id}`}
                      </Link>
                    ) : (
                      r.doe_tag || `${femaleNounCap} #${r.doe_id}`
                    )}
                  </TableCell>
                  <TableCell>{formatDate(r.breeding_date)}</TableCell>
                  <TableCell>{formatDate(r.expected_kidding_date)}</TableCell>
                  <TableCell>
                    {r.expected_kidding_date
                      ? daysBetween(today, r.expected_kidding_date)
                      : "—"}
                  </TableCell>
                  <TableCell>{r.kid_count_detected ?? "—"}</TableCell>
                  {canManage && (
                    <TableCell className="text-right">{recordButton(r)}</TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </div>
          </>
        )}
        <PaginationControls
          total={payload.upcoming_total}
          limit={payload.upcoming_limit}
          offset={payload.upcoming_offset}
          onOffsetChange={setUpcomingOffset}
          label={t("kidding.upcoming.paginationLabel")}
          disabled={queuesSettling}
        />
      </DataTableCard>

      <DataTableCard
        title={t("kidding.history.title", { parturitions: t("kidding.noun.parturitionPlural") })}
        description={t("kidding.history.description", {
          parturitions: t("kidding.noun.parturitionPlural"),
          youngPlural: t("kidding.noun.youngPlural"),
        })}
      >
        {payload.records.length === 0 ? (
          <EmptyState
            icon={Baby}
            title={t("kidding.history.emptyTitle", {
              parturitions: t("kidding.noun.parturitionPlural"),
            })}
            description={t("kidding.history.emptyDescription", {
              parturition: t("kidding.noun.parturition"),
              female: t("kidding.noun.female"),
            })}
          />
        ) : (
          <>
          {/* Below md the 5-column history becomes a card per recorded
           * birth — ease, young outcomes and care facts stay on the phone. */}
          <div className="space-y-2 md:hidden">
            {payload.records.map((k) => (
              <div key={k.id} className="space-y-1.5 rounded-xl border bg-card p-3 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">{formatDate(k.date)}</span>
                  <StatusBadge status={k.ease}>{easeItems(language)[k.ease] ?? k.ease}</StatusBadge>
                </div>
                <p className="text-sm">{doeCell(k.doe_id, k.doe_tag)}</p>
                {kiddingCareFacts(k, t) && (
                  <p className="text-xs text-muted-foreground">{kiddingCareFacts(k, t)}</p>
                )}
                <p className="text-xs text-muted-foreground">
                  {t("kidding.noun.youngPluralCap")}:{" "}
                  <KidsCell kidding={k} canViewAnimals={canViewAnimals} />
                </p>
                {k.notes && <p className="text-xs text-muted-foreground">{k.notes}</p>}
                {canConfirmCoccidiosis && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-testid={`kidding-coccidiosis-card-${k.id}`}
                    onClick={() => setCoccidiosisFor(k)}
                  >
                    {t("kidding.coccidiosis.open")}
                  </Button>
                )}
              </div>
            ))}
          </div>
          <div className="hidden md:block">
          <Table className="min-w-[720px]">
            <TableHeader>
              <TableRow>
                <TableHead>{t("kidding.history.tableDate")}</TableHead>
                <TableHead>{femaleNounCap}</TableHead>
                <TableHead>{t("kidding.form.ease")}</TableHead>
                <TableHead>{t("kidding.noun.youngPluralCap")}</TableHead>
                <TableHead>{t("kidding.form.notes")}</TableHead>
                {canConfirmCoccidiosis && <TableHead className="text-right" />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.records.map((k) => (
                <TableRow key={k.id}>
                  <TableCell>{formatDate(k.date)}</TableCell>
                  <TableCell>
                    {canViewAnimals ? (
                      <Link
                        href={`/animals/${k.doe_id}`}
                        className="text-primary underline"
                      >
                        {k.doe_tag || `${femaleNounCap} #${k.doe_id}`}
                      </Link>
                    ) : (
                      k.doe_tag || `${femaleNounCap} #${k.doe_id}`
                    )}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={k.ease}>{easeItems(language)[k.ease] ?? k.ease}</StatusBadge>
                    {kiddingCareFacts(k, t) && (
                      <span className="block text-xs text-muted-foreground">
                        {kiddingCareFacts(k, t)}
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    <KidsCell kidding={k} canViewAnimals={canViewAnimals} />
                  </TableCell>
                  <TableCell>{k.notes ?? ""}</TableCell>
                  {canConfirmCoccidiosis && (
                    <TableCell className="text-right">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        data-testid={`kidding-coccidiosis-${k.id}`}
                        onClick={() => setCoccidiosisFor(k)}
                      >
                        {t("kidding.coccidiosis.open")}
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </div>
          </>
        )}
        <PaginationControls
          total={payload.total}
          limit={payload.limit}
          offset={payload.offset}
          onOffsetChange={setHistoryOffset}
          label={t("kidding.history.paginationLabel", {
            parturition: t("kidding.noun.parturition"),
          })}
          disabled={queuesSettling}
        />
      </DataTableCard>

      {activeRecord && (
        <RecordKiddingDialog
          key={activeRecord.id}
          breeding={activeRecord}
          onClose={() => {
            // Only the deep-linked record's OWN dismissal retires the deep
            // link — this handler also serves rows opened by hand while the
            // deep-linked record was still loading, and latching there
            // silently dropped the task the operator arrived from.
            if (activeRecord.id === requestedBreedingId) {
              setDismissedPrefillId(requestedBreedingId);
            }
            // duties-06: the dialog closes before it reports a save, so this
            // takes the operator back after a save as well as a dismissal.
            if (activeRecord.id === returnsFromRecord) leaveDeepLink(returnsFromRecord);
            setRecordFor(null);
          }}
          onSaved={refresh}
          onRecordLoss={
            canRecordLoss && activeRecord.id === returnsFromRecord
              ? () => {
                  // Neither a dismissal nor a save: the kidding form steps
                  // aside for the loss and comes back if the loss is
                  // cancelled (the deep link waits while lossFor is set).
                  setRecordFor(null);
                  setLossFor(activeRecord);
                }
              : undefined
          }
        />
      )}
      {lossFor && (
        <PregnancyLossDialog
          key={lossFor.id}
          record={lossFor}
          onClose={() => setLossFor(null)}
          onSaved={() => {
            refresh();
            // duties-06: the loss settles the pregnancy the duty link named,
            // so the operator goes back where the link came from.
            if (lossFor.id === returnsFromRecord) {
              setDismissedPrefillId(returnsFromRecord);
              leaveDeepLink(returnsFromRecord);
            }
          }}
        />
      )}
      {coccidiosisFor && (
        <CoccidiosisConfirmationDialog
          key={coccidiosisFor.id}
          kidding={coccidiosisFor}
          onClose={() => setCoccidiosisFor(null)}
          onSaved={refresh}
        />
      )}
    </div>
  );
}

export default function KiddingPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("common.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="kidding.view"
        label={t("kidding.title")}
        description={t("kidding.description", { parturition: t("kidding.noun.parturition") })}
        cards={2}
      >
        <KiddingPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
