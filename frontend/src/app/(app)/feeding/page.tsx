"use client";

/** Feeding — today's 3-shift plan + dispensing log (parity with v1 feeding/plan.html). */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Check, Wheat } from "lucide-react";
import Link from "next/link";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  useDispenseApiFeedingDispensePost,
  useFeedingHistoryApiFeedingRecordsGet,
  useFeedingTodayApiFeedingPlanGet,
  useListRecipesApiFeedingRecipesGet,
  useResetSettingApiFeedingSettingsBucketDelete,
  useSaveSettingApiFeedingSettingsPost,
} from "@/api/generated/endpoints";
import {
  DispenseInBucket,
  DispenseInShift,
  PlanLineOutBasis,
  PlanLineOutSegment,
  PlanLineOutSettingSource,
  type FeedSettingInBucket,
  type PlanLineOut,
} from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PaginationControls, sanitizeOffset } from "@/components/pagination-controls";
import { InlineLoading, PageSkeleton } from "@/components/skeletons";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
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
import { ApiError } from "@/lib/api-client";
import { useMutationError } from "@/lib/mutations";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate, formatNumber } from "@/lib/format";
import { useLanguage, useT, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { invalidateFarmData } from "@/lib/query-invalidation";
import {
  formatPersistedKg,
  MIN_PERSISTED_KG,
} from "@/lib/persisted-numbers";
import { FEEDING_TABS, SectionNav } from "@/components/section-nav";
import { enumLabel } from "@/lib/enum-labels";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";
import { MAX_PAGE_OFFSET, useUrlState, type UrlStateUpdate } from "@/lib/use-url-state";

/** Explicit virtual recipe used by quarantine animals on days 1–3. */
const DRY_ROUGHAGE = "DRY_ROUGHAGE_ONLY";

type ShiftCell = { shift: string; kg: number; time: string };

/** A URL date param is only honoured when it is a well-formed ISO date —
 * garbage in a hand-edited or truncated link must not reach the API as a
 * 422; it falls back to "no filter" instead. */
function urlDate(value: string | null): string {
  return value !== null && /^\d{4}-\d{2}-\d{2}$/.test(value) && formatDate(value, "en") !== "—" ? value : "";
}

function allocationShiftKey(bucket: string, recipe: string, shift: string): string {
  return JSON.stringify([bucket, recipe, shift]);
}

function planAllocationId(line: PlanLineOut): string {
  // Dispensing identifies a physical ration by bucket and recipe, regardless
  // of the external IDs assigned to its separate sex/age-band segments.
  return JSON.stringify([line.bucket, line.recipe_code]);
}

function planLineId(line: PlanLineOut): string {
  return (
    line.line_id ||
    `${planAllocationId(line)}:${line.segment ?? line.creep_band ?? line.note ?? line.heads}`
  );
}

function segmentLabel(line: PlanLineOut, language: "en" | "te", t: TFn): string {
  if (line.segment === "FEMALE") return enumLabel("sex", "F", language);
  if (line.segment === "MALE") return enumLabel("sex", "M", language);
  if (line.segment === "CREEP_BAND") {
    return line.creep_band || t("feeding.plan.segmentAll");
  }
  if (line.creep_band) return line.creep_band;
  return t("feeding.plan.segmentAll");
}

/** Quantities are stored to 3 decimals; tolerate floating-point addition at
 * half of the smallest persisted unit when comparing actual with planned. */
function meetsPlannedQuantity(actual: number, planned: number): boolean {
  return actual + 0.0005 >= planned;
}

/** Below this share of a line's dry-matter need a FIXED farm amount is
 *  flagged: the fixed amount does not follow growth or a heavier pen. */
const BELOW_NEED_SHARE_PCT = 85;

/** Kid creep lines follow the age ramp; they never read the bucket's farm
 *  ration, so they are neither edited nor changed by it. */
function followsBucketRation(line: PlanLineOut): boolean {
  return line.segment !== PlanLineOutSegment.CREEP_BAND && line.recipe_code !== "CREEP";
}

/** Only a bucket-rate line's own kg/head IS the bucket's ration (the API's
 *  `editable`): a creep line shows the age-ramp allowance and the buck line
 *  base + supplement. A payload without the flag gets the same segment rule. */
function isEditableLine(line: PlanLineOut): boolean {
  return line.editable ?? (followsBucketRation(line) && line.segment !== PlanLineOutSegment.MALE);
}

function isFixedLine(line: PlanLineOut): boolean {
  return line.setting_source === PlanLineOutSettingSource.override;
}

function positive(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value) && value > 0;
}

/** Round to whole grams, the precision every ration is stored at. */
function grams(value: number): number {
  return Math.round(value * 1000) / 1000;
}

/** kg of dry matter a head on this line needs per day: the weighed line's
 *  intake target, otherwise the dry matter of the automatic amount (sized for
 *  the bucket's typical animal). The buck supplement is excluded. */
function dryMatterNeedKg(line: PlanLineOut): number | null {
  if (positive(line.dmi_target_kg_per_head)) return line.dmi_target_kg_per_head;
  const automatic = line.automatic_kg_per_head;
  if (!positive(line.recipe_dm_pct) || automatic == null) return null;
  const base = automatic - (line.supplement_kg ?? 0);
  return base > 0 ? (base * line.recipe_dm_pct) / 100 : null;
}

/** % of the line's dry-matter need that `baseKg` as fed (supplement
 *  excluded) supplies, or null when the need is unknown. */
function dryMatterSharePct(line: PlanLineOut, baseKg: number): number | null {
  const need = dryMatterNeedKg(line);
  if (need == null || !positive(line.recipe_dm_pct)) return null;
  return ((baseKg * line.recipe_dm_pct) / 100 / need) * 100;
}

/** On a line the farm fixed: the % of the dry-matter need it supplies when
 *  that is under BELOW_NEED_SHARE_PCT, else null. */
function fixedBelowNeedPct(line: PlanLineOut): number | null {
  if (!isFixedLine(line)) return null;
  const base = line.setting_kg_per_head ?? line.kg_per_head - (line.supplement_kg ?? 0);
  const pct = dryMatterSharePct(line, base);
  return pct != null && pct < BELOW_NEED_SHARE_PCT ? pct : null;
}

/** Everything the bucket's "Daily ration" editor needs, from its plan lines. */
type BucketRation = {
  bucket: string;
  /** Lines whose amount follows the bucket ration (adults and bucks). */
  lines: PlanLineOut[];
  heads: number;
  /** A bucket-rate line exists — or the bucket is fixed and must stay resettable. */
  editable: boolean;
  hasCreep: boolean;
  supplementKg: number | null;
  fixedKg: number | null;
  fixedSince: string | null;
  archivedKg: number | null;
  /** The fixed amount, else the adult amount of the bucket's largest
   *  editable line — never a creep allowance or the buck's supplemented kg. */
  prefillKg: number;
};

function bucketRations(lines: PlanLineOut[]): Map<string, BucketRation> {
  const byBucket = new Map<string, PlanLineOut[]>();
  for (const line of lines) {
    byBucket.set(line.bucket, [...(byBucket.get(line.bucket) ?? []), line]);
  }
  const rations = new Map<string, BucketRation>();
  for (const [bucket, bucketLines] of byBucket) {
    const following = bucketLines.filter(followsBucketRation);
    if (following.length === 0) continue;
    const fixedLine = following.find(isFixedLine);
    const fixedKg = fixedLine
      ? (fixedLine.setting_kg_per_head ??
        grams(fixedLine.kg_per_head - (fixedLine.supplement_kg ?? 0)))
      : null;
    const editableLines = following.filter(isEditableLine);
    const largest = [...editableLines].sort((a, b) => b.heads - a.heads)[0];
    const buck = following.find((line) => line.segment === PlanLineOutSegment.MALE);
    const adultKg = largest
      ? largest.kg_per_head
      : grams(following[0].kg_per_head - (following[0].supplement_kg ?? 0));
    const archived = following.find((line) => positive(line.archived_setting_kg_per_head));
    rations.set(bucket, {
      bucket,
      lines: following,
      heads: following.reduce((sum, line) => sum + line.heads, 0),
      editable: editableLines.length > 0 || fixedLine !== undefined,
      hasCreep: bucketLines.some((line) => !followsBucketRation(line)),
      supplementKg: positive(buck?.supplement_kg) ? buck.supplement_kg : null,
      fixedKg,
      fixedSince: fixedLine?.setting_updated_at ?? null,
      archivedKg: fixedLine ? null : (archived?.archived_setting_kg_per_head ?? null),
      prefillKg: fixedKg ?? adultKg,
    });
  }
  return rations;
}

/** What the API will actually store for a typed kg value.
 *
 * `POST /api/feeding/settings` answers 204, so a confirmation can only be
 * truthful by applying the server's own rounding — schemas/common.py does
 * `Decimal(str(value)).quantize("0.001", ROUND_HALF_UP)`. That rounds the
 * decimal the operator typed, not the binary double, so `toFixed(3)` is not
 * equivalent: it reports 1.2345 as 1.234 where the server stores 1.235. */
function quantizePersistedKg(value: number): number {
  const match = /^(-?)(\d+)\.(\d+)$/.exec(String(value));
  if (!match) return value;
  const [, sign, whole, fraction] = match;
  if (fraction.length <= 3) return value;
  const magnitude = (Number(whole + fraction.slice(0, 3)) + (fraction[3] >= "5" ? 1 : 0)) / 1000;
  return sign === "-" ? -magnitude : magnitude;
}

/** The generated PlanLineOutShiftsItem is schema-less ({[key: string]:
 *  unknown}), so validate the fields the plan table renders instead of
 *  casting. Malformed cells degrade to visible placeholders rather than
 *  crashing the row or shifting the Morning/Afternoon/Night columns. */
function toShiftCell(raw: unknown): ShiftCell {
  const cell = (raw ?? {}) as Record<string, unknown>;
  return {
    shift: typeof cell.shift === "string" ? cell.shift : "?",
    kg: typeof cell.kg === "number" ? cell.kg : 0,
    time: typeof cell.time === "string" ? cell.time : "",
  };
}

/** The dry matter a line's as-fed ration carries ("approx. 0.90 kg dry
 *  matter, 3.0% of body weight"). Rations are planned on dry matter: the wet
 *  TMR's kg alone hides how much of it is water. The share of body weight is
 *  shown only when the line has a recorded mean weight. */
function dryMatterNote(line: PlanLineOut, t: TFn): string | null {
  const dmKg = line.dm_kg_per_head;
  if (dmKg == null || !Number.isFinite(dmKg) || dmKg <= 0) return null;
  const kg = formatNumber(dmKg, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // A weighed line the farm fixed still reports its mean weight: the share
  // of body weight is exactly what shows a fixed amount falling short.
  const meanKg = line.mean_weight_kg;
  if (meanKg != null && Number.isFinite(meanKg) && meanKg > 0) {
    const pct = formatNumber((dmKg / meanKg) * 100, {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });
    return t("feeding.plan.dryMatterPctBw", { kg, pct });
  }
  return t("feeding.plan.dryMatter", { kg });
}

/** Sub-label notes of a plan line: a "scaled from mean" hint when the ration
 *  is weight-based, the dry matter it carries, and the plan note when
 *  present. Only captured facts render — a line without them stays as terse
 *  as before. The creep band joins the recipe label itself (see the label
 *  render sites). The overdue-weaning creep line is flagged by the API and
 *  localized here: its English `note` would be unreadable to a Telugu
 *  feeding crew, and the note is what sends them to the late weaning duty. */
function planLineNotes(line: PlanLineOut, t: TFn): string[] {
  return [
    line.basis === PlanLineOutBasis.weight && line.mean_weight_kg != null
      ? t("feeding.plan.scaledFromMean", { kg: formatPersistedKg(line.mean_weight_kg) })
      : null,
    dryMatterNote(line, t),
    line.weaning_overdue
      ? t("feeding.plan.weaningOverdue")
      : positive(line.supplement_kg)
        ? t("feeding.plan.buckSupplement", { kg: formatNumber(line.supplement_kg) })
        : (line.note ?? null),
  ].filter((note): note is string => note !== null && note.trim() !== "");
}

/** "Fixed by farm" — the line's amount is the farm's fixed bucket ration. */
function RationFixedBadge({ t }: { t: TFn }) {
  return (
    <Badge variant="info" className="ml-2" data-fixed="true" data-testid="ration-fixed">
      {t("feeding.plan.fixedBadge")}
    </Badge>
  );
}

/** A fixed amount under BELOW_NEED_SHARE_PCT of the line's dry-matter need. */
function RationBelowNeed({ line, t }: { line: PlanLineOut; t: TFn }) {
  const pct = fixedBelowNeedPct(line);
  if (pct == null) return null;
  return (
    <span
      data-testid="ration-below-need"
      data-tone="warning"
      className="mt-1 block text-xs font-medium text-warning-tint-foreground"
    >
      {t("feeding.plan.belowNeed", { pct: formatNumber(Math.round(pct)) })}
    </span>
  );
}

/** A creep row has no editor: its allowance follows the age ramp. */
function RationCreepRamp({ t }: { t: TFn }) {
  return (
    <span data-testid="ration-creep-ramp" className="block text-xs text-muted-foreground">
      {t("feeding.plan.creepRamp")}
    </span>
  );
}



const buildSettingSchema = (t: TFn) =>
  z.object({
    daily_kg_per_head: z.coerce
      .number()
      .positive(t("feeding.validation.kgPerHeadPositive"))
      .min(MIN_PERSISTED_KG, t("feeding.validation.kgMin"))
      // FeedSettingIn caps a daily ration at 50 kg/head; dispensing uses
      // the separate QuantityKgFloat ceiling below.
      .max(50, t("simulation.input.atMost", { value: 50 })),
  });
type SettingInput = z.input<ReturnType<typeof buildSettingSchema>>;
type SettingValues = z.output<ReturnType<typeof buildSettingSchema>>;

function rationLineLabel(line: PlanLineOut, language: "en" | "te", t: TFn): string {
  return `${line.recipe_name} (${segmentLabel(line, language, t)})`;
}

/** The bucket's farm ration (feeding.manage): fix one per-head amount for
 *  every adult animal of the bucket, or reset it to automatic. Lives on the
 *  bucket card, never on a plan line — a line's own kg/head is not the
 *  bucket's ration on creep or buck lines. */
function BucketRationDialog({ ration }: { ration: BucketRation }) {
  const mutationErrorMessage = useMutationError();
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();
  const t = useT();
  const { language } = useLanguage();
  const saveMutation = useSaveSettingApiFeedingSettingsPost();
  const resetMutation = useResetSettingApiFeedingSettingsBucketDelete();
  const rationFlight = useSingleFlight();
  const bucketLabel = enumLabel("bucket", ration.bucket, language);
  const settingSchema = useMemo(() => buildSettingSchema(t), [t]);
  const prefillKg = ration.prefillKg;
  const {
    register,
    handleSubmit,
    reset,
    setValue,
    control,
    formState: { errors, isSubmitting },
  } = useForm<SettingInput, unknown, SettingValues>({
    resolver: zodResolver(settingSchema),
    defaultValues: { daily_kg_per_head: prefillKg },
  });
  const draft = useWatch({ control, name: "daily_kg_per_head" });

  useEffect(() => {
    // A background plan refetch may carry another operator's new value. Keep
    // the live draft authoritative while this dialog is open. The close
    // handler below adopts the latest server value for the next open.
    if (!open) reset({ daily_kg_per_head: prefillKg });
    // `open` is deliberately not a dependency: a successful save resets to
    // the confirmed value and then closes while the plan still contains the
    // old pre-invalidation payload. Re-running solely because open became
    // false would immediately restore that stale value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefillKg, reset]);

  async function onSubmit(values: SettingValues) {
    await rationFlight.run(async () => {
      const farmScope = captureFarmScope();
      try {
        await saveMutation.mutateAsync({
          data: {
            bucket: ration.bucket as FeedSettingInBucket,
            daily_kg_per_head: values.daily_kg_per_head,
          },
        });
        if (!farmScope()) return;
        const stored = quantizePersistedKg(values.daily_kg_per_head);
        toast.success(
          t("feeding.ration.savedToast", {
            kg: formatPersistedKg(stored),
            bucket: bucketLabel,
            count: ration.heads,
          }),
        );
        reset({ daily_kg_per_head: stored });
        invalidateFarmData(queryClient);
        setOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")));
      }
    });
  }

  async function onReset() {
    await rationFlight.run(async () => {
      const farmScope = captureFarmScope();
      try {
        await resetMutation.mutateAsync({ bucket: ration.bucket as FeedSettingInBucket });
        if (!farmScope()) return;
        toast.success(
          t("feeding.ration.resetToast", { bucket: bucketLabel, count: ration.heads }),
        );
      } catch (err) {
        if (!farmScope()) return;
        // Another operator reset it first: the bucket is where this one
        // wanted it, so refresh instead of reporting a failure.
        if (!(err instanceof ApiError && err.status === 404)) {
          toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")));
          return;
        }
        toast.success(t("feeding.ration.alreadyAutomatic", { bucket: bucketLabel }));
      }
      invalidateFarmData(queryClient);
      setOpen(false);
    });
  }

  const typedKg = Number(draft);
  const previewKg = Number.isFinite(typedKg) && typedKg > 0 ? quantizePersistedKg(typedKg) : null;
  let previewDelta = 0;
  const preview =
    previewKg == null
      ? []
      : ration.lines.map((line) => {
          const toKg = grams(previewKg + (line.supplement_kg ?? 0));
          previewDelta += line.heads * (toKg - line.kg_per_head);
          const share = dryMatterSharePct(line, previewKg);
          return {
            line,
            toKg,
            belowNeed: share != null && share < BELOW_NEED_SHARE_PCT,
          };
        });
  const delta = grams(previewDelta);
  const deltaText = `${delta > 0 ? "+" : delta < 0 ? "−" : "±"}${formatPersistedKg(Math.abs(delta))}`;
  const fixed = ration.fixedKg != null;
  const busy = isSubmitting || rationFlight.pending;

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !rationFlight.pending) {
          reset({ daily_kg_per_head: prefillKg });
        }
        setOpen(nextOpen);
      }}
    >
      <Button
        size="sm"
        variant="outline"
        aria-label={t("feeding.dailyRation", { bucket: bucketLabel })}
        data-testid={`ration-edit-${ration.bucket}`}
        disabled={rationFlight.pending}
        onClick={() => setOpen(true)}
      >
        {t("feeding.ration.open")}
      </Button>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("feeding.dailyRation", { bucket: bucketLabel })}</DialogTitle>
          <DialogDescription>
            {[
              t("feeding.ration.scope", { bucket: bucketLabel }),
              ration.hasCreep ? t("feeding.ration.scopeCreep") : null,
              ration.supplementKg != null
                ? t("feeding.ration.scopeBuck", { kg: formatNumber(ration.supplementKg) })
                : null,
            ]
              .filter((sentence): sentence is string => sentence !== null)
              .join(" ")}
          </DialogDescription>
        </DialogHeader>
        <p
          className="text-sm"
          data-testid="ration-status"
          data-fixed={fixed ? "true" : "false"}
        >
          {fixed
            ? t("feeding.ration.statusFixed", {
                kg: formatPersistedKg(ration.fixedKg ?? 0),
                date: formatDate(ration.fixedSince, language),
              })
            : t("feeding.ration.statusAutomatic")}
        </p>
        <div className="space-y-1 text-xs text-muted-foreground tabular-nums">
          <p className="font-medium text-foreground">{t("feeding.ration.automaticTitle")}</p>
          {ration.lines.map((line) => {
            const automaticKg = line.automatic_kg_per_head ?? line.kg_per_head;
            const dmKg = positive(line.recipe_dm_pct)
              ? formatNumber((automaticKg * line.recipe_dm_pct) / 100, {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })
              : "—";
            const vars = {
              label: rationLineLabel(line, language, t),
              kg: formatPersistedKg(automaticKg),
              dm: dmKg,
            };
            return (
              <p key={planLineId(line)}>
                {positive(line.mean_weight_kg)
                  ? t("feeding.ration.automaticLineWeighed", {
                      ...vars,
                      weight: formatPersistedKg(line.mean_weight_kg),
                    })
                  : t("feeding.ration.automaticLine", vars)}
              </p>
            );
          })}
        </div>
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          <fieldset disabled={busy} className="contents">
          {ration.archivedKg != null && (
            <div
              data-testid="ration-archived"
              data-tone="warning"
              className="space-y-2 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
            >
              <p>
                {t("feeding.ration.archived", { kg: formatPersistedKg(ration.archivedKg) })}
              </p>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  setValue("daily_kg_per_head", ration.archivedKg ?? prefillKg, {
                    shouldValidate: true,
                    shouldDirty: true,
                  })
                }
              >
                {t("feeding.ration.useArchived", { kg: formatPersistedKg(ration.archivedKg) })}
              </Button>
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor={`kg-${ration.bucket}`}>{t("feeding.kgPerHead")}</Label>
            <Input
              id={`kg-${ration.bucket}`}
              type="number"
              step="0.05"
              min="0.05"
              max="50"
              aria-invalid={Boolean(errors.daily_kg_per_head) || undefined}
              aria-describedby={
                errors.daily_kg_per_head ? `kg-${ration.bucket}-error` : undefined
              }
              {...register("daily_kg_per_head")}
            />
            {errors.daily_kg_per_head && (
              <p
                id={`kg-${ration.bucket}-error`}
                role="alert"
                className="text-sm text-destructive"
              >
                {errors.daily_kg_per_head.message}
              </p>
            )}
          </div>
          {preview.length > 0 && (
            <div
              data-testid="ration-preview"
              className="space-y-1 rounded-lg bg-muted/60 p-3 text-xs tabular-nums"
            >
              <p className="font-medium">{t("feeding.ration.previewTitle")}</p>
              {preview.map(({ line, toKg, belowNeed }) => (
                <p key={planLineId(line)} data-tone={belowNeed ? "warning" : undefined}>
                  {t("feeding.ration.previewLine", {
                    label: rationLineLabel(line, language, t),
                    heads: line.heads,
                    from: formatPersistedKg(line.kg_per_head),
                    to: formatPersistedKg(toKg),
                  })}
                  {belowNeed && (
                    <span className="font-medium text-warning-tint-foreground">
                      {" — "}
                      {t("feeding.ration.belowNeedMark")}
                    </span>
                  )}
                </p>
              ))}
              <p className="font-medium">
                {t("feeding.ration.previewTotal", { bucket: bucketLabel, delta: deltaText })}
              </p>
            </div>
          )}
          <DialogFooter>
            {fixed && (
              <Button type="button" variant="outline" disabled={busy} onClick={() => void onReset()}>
                {resetMutation.isPending ? t("feeding.ration.resetting") : t("feeding.ration.reset")}
              </Button>
            )}
            <Button type="submit" disabled={busy}>
              {isSubmitting || saveMutation.isPending ? t("feeding.saving") : t("feeding.save")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const buildDispenseSchema = (t: TFn) =>
  z.object({
    // Derived from the generated enums so a new contract bucket/shift is
    // accepted the moment the selects offer it (was hand-copied — L20).
    bucket: z.enum([
      DispenseInBucket.QUARANTINE,
      DispenseInBucket.FOUNDATION,
      DispenseInBucket.BREEDING,
      DispenseInBucket.PREGNANCY_EARLY,
      DispenseInBucket.PREGNANCY_LATE,
      DispenseInBucket.DELIVERY,
      DispenseInBucket.RECOVERY,
      DispenseInBucket.RESTING,
      DispenseInBucket.MALE_KIDS,
      DispenseInBucket.FEMALE_KIDS,
    ]),
    shift: z.enum([
      DispenseInShift.MORNING,
      DispenseInShift.AFTERNOON,
      DispenseInShift.NIGHT,
    ]),
    recipe_code: z.string().min(1, t("feeding.validation.pickRecipe")),
    qty_kg: z.coerce
      .number()
      .positive(t("feeding.validation.qtyPositive"))
      .min(MIN_PERSISTED_KG, t("feeding.validation.kgMin"))
      // Mirrors QuantityKgFloat (le=1_000_000, schemas/common.py): a fat-fingered
      // quantity should fail inline instead of as an opaque server 422.
      .max(1_000_000, t("feeding.validation.qtyMax")),
    date: z
      .string()
      .min(1, t("feeding.validation.dateRequired"))
      .refine((s) => s <= farmToday(), t("feeding.validation.dateFuture")),
  });
type DispenseInput = z.input<ReturnType<typeof buildDispenseSchema>>;
type DispenseValues = z.output<ReturnType<typeof buildDispenseSchema>>;

function FeedingPageContent({ perms }: { perms: PermissionsState }) {
  const mutationErrorMessage = useMutationError();
  const { can } = perms;
  const t = useT();
  const { language } = useLanguage();
  const allowed = can("feeding.view");
  const canManage = can("feeding.manage");
  const canCreateAnimals = can("animals.create");
  const queryClient = useQueryClient();
  /** value → label maps for the root `items` prop: without them, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const bucketItems: Record<string, string> = Object.fromEntries(
    Object.values(DispenseInBucket).map((b) => [b, enumLabel("bucket", b, language)]),
  );
  const shiftItems: Record<string, string> = Object.fromEntries(
    Object.values(DispenseInShift).map((s) => [s, enumLabel("shift", s, language)]),
  );

  // F-7: the dispensing-history window lives in the URL, so refresh and
  // shared links reopen the same slice of the ledger. State stays the source
  // of truth; edits write through with defaults stripped so a bare /feeding
  // URL stays bare. The URL is only ever replaced (never pushed), and any
  // params change this page did not itself write — a sidebar link back to
  // bare /feeding, or the browser restoring an entry — re-seeds the local
  // mirrors from the URL.
  const { get: getUrl, getNumber: getUrlNumber, set: setUrlState, searchParams } =
    useUrlState();
  const [dispenseOpen, setDispenseOpen] = useState(false);
  const [historyOffset, setHistoryOffset] = useState(() =>
    getUrlNumber("offset", 0, 0, MAX_PAGE_OFFSET),
  );
  const [dateFrom, setDateFrom] = useState(() => urlDate(getUrl("date_from")));
  const [dateTo, setDateTo] = useState(() => urlDate(getUrl("date_to")));
  const paramsKey = searchParams.toString();
  const lastWrittenParamsRef = useRef(paramsKey);
  // Latest-ref the URL readers: adoption must key on the params string
  // itself changing, not on the reader identities (which churn every render
  // when a navigation mock hands out fresh params objects).
  const getUrlRef = useRef(getUrl);
  const getUrlNumberRef = useRef(getUrlNumber);
  useEffect(() => {
    getUrlRef.current = getUrl;
    getUrlNumberRef.current = getUrlNumber;
  });
  useEffect(() => {
    if (lastWrittenParamsRef.current === paramsKey) return;
    lastWrittenParamsRef.current = paramsKey;
    setHistoryOffset(getUrlNumberRef.current("offset", 0, 0, MAX_PAGE_OFFSET));
    setDateFrom(urlDate(getUrlRef.current("date_from")));
    setDateTo(urlDate(getUrlRef.current("date_to")));
  }, [paramsKey]);
  /** Write-through that remembers which params string this page authored,
   * so the adopt-effect above only fires for external URL changes. */
  const writeUrlState = useCallback(
    (updates: UrlStateUpdate) => {
      const qs = setUrlState(updates);
      if (qs !== null) lastWrittenParamsRef.current = qs;
    },
    [setUrlState],
  );
  const historyLimit = 50;
  const invalidHistoryRange = Boolean(dateFrom && dateTo && dateFrom > dateTo);

  function changeDateFrom(value: string) {
    const normalized = urlDate(value);
    setDateFrom(normalized);
    setHistoryOffset(0);
    writeUrlState({ date_from: normalized || null, offset: null });
  }

  function changeDateTo(value: string) {
    const normalized = urlDate(value);
    setDateTo(normalized);
    setHistoryOffset(0);
    writeUrlState({ date_to: normalized || null, offset: null });
  }

  /** One-shot reset shared by the toolbar control and the empty-state CTA. */
  function clearHistoryDates() {
    setDateFrom("");
    setDateTo("");
    setHistoryOffset(0);
    writeUrlState({ date_from: null, date_to: null, offset: null });
  }

  const changeHistoryOffset = useCallback(
    (next: number) => {
      const offset = Math.min(sanitizeOffset(next), MAX_PAGE_OFFSET);
      setHistoryOffset(offset);
      writeUrlState({ offset: offset || null });
    },
    [writeUrlState],
  );

  const query = useFeedingTodayApiFeedingPlanGet({ query: { enabled: allowed } });
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const historyQuery = useFeedingHistoryApiFeedingRecordsGet(
    {
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      limit: historyLimit,
      offset: historyOffset,
    },
    {
      query: {
        enabled: allowed && !invalidHistoryRange,
        // Keep the previous page rendered while an offset/date change settles.
        placeholderData: (previous) => previous,
      },
    },
  );
  const history =
    historyQuery.data?.status === 200 ? historyQuery.data.data : undefined;

  // A stale or hand-edited offset beyond the last page (the ledger shrank,
  // or a shared link was trimmed) must not dead-end on a false "no records"
  // state — re-home it to the real last page, exactly as the scenario pager
  // does after deletions.
  useEffect(() => {
    if (!history || historyOffset === 0) return;
    if (historyOffset < history.total) return;
    const lastOffset =
      history.total === 0
        ? 0
        : Math.floor((history.total - 1) / historyLimit) * historyLimit;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    changeHistoryOffset(lastOffset);
  }, [history, historyOffset, changeHistoryOffset]);

  const recipesQuery = useListRecipesApiFeedingRecipesGet({ query: { enabled: canManage } });
  const recipes = recipesQuery.data?.status === 200 ? recipesQuery.data.data.recipes : [];
  const recipeOptions = new Map(recipes.map((recipe) => [recipe.code, recipe.name]));
  for (const line of payload?.lines ?? []) {
    recipeOptions.set(line.recipe_code, line.recipe_name);
  }
  // Virtual code (services/feeding.py): it has no feed_recipes row, so the
  // catalog never returns it, yet the API accepts it on any past date — offer
  // it unconditionally so a backdated dry-roughage ration can be recorded.
  recipeOptions.set(DRY_ROUGHAGE, t("feeding.dispense.dryRoughage"));
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const recipeItems: Record<string, string> = Object.fromEntries(recipeOptions);

  const dispenseMutation = useDispenseApiFeedingDispensePost();
  // The submit button's only guard was react-hook-form's `isSubmitting`, which
  // the header trigger's reset() clears mid-flight — and that reset also
  // re-seeds bucket/recipe, changing the request body enough to mint a NEW
  // Idempotency-Key. This ref-backed guard is outside react-hook-form, so a
  // reset cannot destroy it.
  const dispenseFlight = useSingleFlight();
  const dispenseSchema = useMemo(() => buildDispenseSchema(t), [t]);
  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<DispenseInput, unknown, DispenseValues>({
    resolver: zodResolver(dispenseSchema),
    defaultValues: { bucket: "QUARANTINE", shift: "MORNING", recipe_code: "", date: farmToday() },
  });
  const wBucket = useWatch({ control, name: "bucket" });
  const wRecipeCode = useWatch({ control, name: "recipe_code" });
  const wShift = useWatch({ control, name: "shift" });

  async function onDispense(values: DispenseValues) {
    await dispenseFlight.run(async () => {
      const farmScope = captureFarmScope();
      try {
        await dispenseMutation.mutateAsync({
          data: {
            bucket: values.bucket,
            shift: values.shift,
            recipe_code: values.recipe_code,
            qty_kg: values.qty_kg,
            date: values.date || null,
          },
        });
        if (!farmScope()) return;
        toast.success(t("feeding.dispensedToast"));
        invalidateFarmData(queryClient);
        setDispenseOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")));
      }
    });
  }

  if (query.isLoading || !payload) {
    if (query.isError) {
      return (
        <div
          role="alert"
          className="space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4"
        >
          <p className="text-sm text-destructive">
            {query.error instanceof ApiError
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
              : t("feeding.plan.loadFailed")}
          </p>
          <Button type="button" variant="outline" onClick={() => void query.refetch()}>
            {t("feeding.plan.retry")}
          </Button>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("feeding.plan.title")}
          description={t("feeding.plan.description")}
        />
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("feeding.plan.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      </div>
    );
  }

  const today = farmToday();
  const dispensedByAllocationShift = new Map<string, number>();
  const dispensedByBucket = new Map<string, number>();
  for (const total of payload.dispensed_totals) {
    if (total.recipe_code) {
      const key = allocationShiftKey(total.bucket, total.recipe_code, total.shift);
      dispensedByAllocationShift.set(
        key,
        (dispensedByAllocationShift.get(key) ?? 0) + total.qty_kg,
      );
    }
    dispensedByBucket.set(
      total.bucket,
      (dispensedByBucket.get(total.bucket) ?? 0) + total.qty_kg,
    );
  }
  const plannedByBucket = new Map<string, number>();
  const plannedByAllocationShift = new Map<string, number>();
  const plannedByAllocation = new Map<string, number>();
  const allocationLineCounts = new Map<string, number>();
  for (const line of payload.lines) {
    const allocationId = planAllocationId(line);
    plannedByAllocation.set(
      allocationId,
      (plannedByAllocation.get(allocationId) ?? 0) + line.daily_kg,
    );
    allocationLineCounts.set(
      allocationId,
      (allocationLineCounts.get(allocationId) ?? 0) + 1,
    );
    for (const shift of line.shifts.map(toShiftCell)) {
      const key = allocationShiftKey(line.bucket, line.recipe_code, shift.shift);
      plannedByAllocationShift.set(key, (plannedByAllocationShift.get(key) ?? 0) + shift.kg);
    }
  }
  const rationsByBucket = bucketRations(payload.lines);
  const bucketAllocationState = new Map<string, { complete: number; total: number }>();
  const countedAllocations = new Set<string>();
  for (const l of payload.lines) {
    plannedByBucket.set(l.bucket, (plannedByBucket.get(l.bucket) ?? 0) + l.daily_kg);
    const allocationId = planAllocationId(l);
    if (countedAllocations.has(allocationId)) continue;
    countedAllocations.add(allocationId);
    const shifts = l.shifts.map(toShiftCell);
    const allocationComplete =
      shifts.length > 0 &&
      shifts.every(
        (shift) => {
          const key = allocationShiftKey(l.bucket, l.recipe_code, shift.shift);
          return (
          meetsPlannedQuantity(
              dispensedByAllocationShift.get(key) ?? 0,
              plannedByAllocationShift.get(key) ?? 0,
            )
          );
        },
      );
    const current = bucketAllocationState.get(l.bucket) ?? { complete: 0, total: 0 };
    bucketAllocationState.set(l.bucket, {
      complete: current.complete + (allocationComplete ? 1 : 0),
      total: current.total + 1,
    });
  }

  return (
    <div className="space-y-6">
      {query.isError && <StaleDataNotice onRetry={() => void query.refetch()} />}
      <PageHeader
        title={t("feeding.plan.title")}
        description={t("feeding.plan.description")}
        actions={
          canManage && (
            <Button
              disabled={dispenseFlight.pending}
              onClick={() => {
                const firstLine = payload.lines[0];
                const firstRecipe = firstLine?.recipe_code ?? recipeOptions.keys().next().value ?? "";
                reset({
                  bucket: (firstLine?.bucket ?? "QUARANTINE") as DispenseValues["bucket"],
                  shift: "MORNING",
                  recipe_code: firstRecipe,
                  qty_kg: undefined,
                  date: farmToday(),
                });
                setDispenseOpen(true);
              }}
            >
              {t("feeding.recordDispensing")}
            </Button>
          )
        }
      />

      <SectionNav tabs={FEEDING_TABS} active="plan" ariaLabelKey="feeding.nav.aria" />

      {canManage && recipesQuery.isError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm"
        >
          <span>{t("feeding.plan.recipesLoadFailed")}</span>
          <Button type="button" size="sm" variant="outline" onClick={() => void recipesQuery.refetch()}>
            {t("feeding.plan.retryRecipes")}
          </Button>
        </div>
      )}

      <DataTableCard
        title={t("feeding.plan.cardTitle")}
        description={t("feeding.plan.cardDescription")}
      >
        {payload.lines.length === 0 ? (
          <EmptyState
            icon={Wheat}
            title={t("feeding.plan.empty.title")}
            description={t("feeding.plan.empty.description")}
          >
            {canCreateAnimals && (
              <Link href="/animals/new" className={buttonVariants({ variant: "outline", size: "sm" })}>
                {t("feeding.plan.empty.addAnimals")}
              </Link>
            )}
          </EmptyState>
        ) : (
          <div className="space-y-4">
            {payload.records.length < payload.records_total && (
              <p
                role="status"
                className="rounded-lg border border-warning/40 bg-warning-tint/50 px-3 py-2 text-sm text-warning-tint-foreground"
              >
                {t("feeding.plan.logTruncatedNotice", {
                  total: payload.records_total,
                  shown: payload.records.length,
                  limit: payload.records_limit,
                })}
              </p>
            )}
            <div>
              <p className="mb-2 text-xs text-muted-foreground">
                {t("feeding.plan.bucketTotalsHint")}
              </p>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {[...plannedByBucket].map(([bucketName, planned]) => {
                  const recorded = dispensedByBucket.get(bucketName) ?? 0;
                  const allocation = bucketAllocationState.get(bucketName) ?? {
                    complete: 0,
                    total: 0,
                  };
                  const complete =
                    allocation.total > 0 && allocation.complete === allocation.total;
                  const ration = rationsByBucket.get(bucketName);
                  return (
                    <div
                      key={bucketName}
                      className="rounded-xl bg-card p-4 shadow-xs ring-1 ring-foreground/[0.07]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium">
                          {enumLabel("bucket", bucketName, language)}
                        </span>
                        <Badge variant={complete ? "default" : "secondary"}>
                          {complete
                            ? t("feeding.plan.complete")
                            : t("feeding.plan.rationsProgress", {
                                complete: allocation.complete,
                                total: allocation.total,
                              })}
                        </Badge>
                      </div>
                      <p className="mt-1 tabular-nums">
                        {t("feeding.plan.bucketRecorded", {
                          recorded: formatPersistedKg(recorded),
                          planned: formatPersistedKg(planned),
                        })}
                      </p>
                      {/* The bucket's ration is edited here, per bucket — a
                       * plan line's own kg/head is not the bucket's ration on
                       * creep or buck lines. Works on phones too: the cards
                       * render at every width. */}
                      {canManage && ration?.editable && (
                        <div className="mt-2">
                          <BucketRationDialog ration={ration} />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
            {/* Below md the 9-column plan table becomes a card per ration —
             * panning an 860px table inside a 390px phone is not a plan, it's
             * a scroll toy. */}
            <div className="space-y-2 md:hidden">
              {payload.lines.map((line) => {
                const shifts = line.shifts.map(toShiftCell);
                let dispensed = 0;
                let allocationComplete = shifts.length > 0;
                for (const shift of shifts) {
                  const key = allocationShiftKey(line.bucket, line.recipe_code, shift.shift);
                  const recorded =
                    dispensedByAllocationShift.get(key) ?? 0;
                  dispensed += recorded;
                  allocationComplete =
                    allocationComplete &&
                    meetsPlannedQuantity(recorded, plannedByAllocationShift.get(key) ?? 0);
                }
                const allocationId = planAllocationId(line);
                const allocationPlanned = plannedByAllocation.get(allocationId) ?? 0;
                const allocationSegments = allocationLineCounts.get(allocationId) ?? 1;
                return (
                  <div
                    key={planLineId(line)}
                    className="rounded-xl border bg-card p-3 shadow-xs"
                  >
                    <p className="font-medium">
                      {enumLabel("bucket", line.bucket, language)} — {line.recipe_name}
                      <span className="font-normal text-muted-foreground">
                        {" "}({segmentLabel(line, language, t)})
                      </span>
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                      {t("feeding.plan.lineMeta", {
                        heads: line.heads,
                        kgPerHead: line.kg_per_head,
                        dailyKg: formatPersistedKg(line.daily_kg),
                      })}
                      {isFixedLine(line) && <RationFixedBadge t={t} />}
                    </p>
                    {!followsBucketRation(line) && <RationCreepRamp t={t} />}
                    <RationBelowNeed line={line} t={t} />
                    {planLineNotes(line, t).map((note) => (
                      <p key={note} className="mt-1 text-xs text-muted-foreground tabular-nums">
                        {note}
                      </p>
                    ))}
                    <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                      {t("feeding.plan.recordedAllocation", {
                        dispensed: formatPersistedKg(dispensed),
                        daily: formatPersistedKg(allocationPlanned),
                      })}
                      {allocationSegments > 1
                        ? ` · ${t("feeding.plan.sharedSegments", { count: allocationSegments })}`
                        : ""}
                      {allocationComplete ? t("feeding.plan.doneSuffix") : ""}
                    </p>
                  </div>
                );
              })}
            </div>
            <div className="hidden md:block">
            <Table className="min-w-[860px]">
            <TableHeader>
              <TableRow>
                <TableHead>{t("feeding.plan.col.bucket")}</TableHead>
                <TableHead>{t("feeding.plan.col.recipeToday")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.heads")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.kgPerHeadDay")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.dailyKg")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.morning")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.afternoon")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.night")}</TableHead>
                <TableHead className="text-right">{t("feeding.plan.col.recipeTotal")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.lines.map((line) => {
                const shifts = line.shifts.map(toShiftCell);
                const shiftProgress = shifts.map((shift) => ({
                  ...shift,
                  planned:
                    plannedByAllocationShift.get(
                      allocationShiftKey(line.bucket, line.recipe_code, shift.shift),
                    ) ?? 0,
                  dispensed:
                    dispensedByAllocationShift.get(
                      allocationShiftKey(line.bucket, line.recipe_code, shift.shift),
                    ) ?? 0,
                }));
                const dispensed = shiftProgress.reduce((sum, shift) => sum + shift.dispensed, 0);
                const allocationComplete =
                  shiftProgress.length > 0 &&
                  shiftProgress.every((shift) =>
                    meetsPlannedQuantity(shift.dispensed, shift.planned),
                  );
                const allocationId = planAllocationId(line);
                const allocationPlanned = plannedByAllocation.get(allocationId) ?? 0;
                const allocationSegments = allocationLineCounts.get(allocationId) ?? 1;
                return (
                  <TableRow key={planLineId(line)}>
                    <TableCell className="font-medium">
                      {enumLabel("bucket", line.bucket, language)}
                    </TableCell>
                    <TableCell>
                      {line.recipe_name}
                      <span className="text-xs text-muted-foreground">
                        {" "}({segmentLabel(line, language, t)})
                      </span>
                      {allocationSegments > 1 && (
                        <span className="block text-xs text-muted-foreground">
                          {t("feeding.plan.sharedSegments", { count: allocationSegments })}
                        </span>
                      )}
                      {planLineNotes(line, t).map((note) => (
                        <span key={note} className="block text-xs text-muted-foreground">
                          {note}
                        </span>
                      ))}
                      <RationBelowNeed line={line} t={t} />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{line.heads}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {line.kg_per_head}
                      {isFixedLine(line) && <RationFixedBadge t={t} />}
                      {!followsBucketRation(line) && <RationCreepRamp t={t} />}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{line.daily_kg}</TableCell>
                    {shiftProgress.map((s, index) => (
                      <TableCell
                        key={`${s.shift}:${index}`}
                        title={`${s.shift} ${s.time}`}
                        className="text-right tabular-nums"
                      >
                        {formatPersistedKg(s.dispensed)} / {formatPersistedKg(s.planned)} kg
                      </TableCell>
                    ))}
                    <TableCell className="text-right tabular-nums">
                      {formatPersistedKg(dispensed)} / {formatPersistedKg(allocationPlanned)} kg
                      {allocationComplete && (
                        <Badge variant="success" className="ml-2">
                          <Check aria-hidden="true" />
                          {t("feeding.plan.done")}
                        </Badge>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
            </Table>
            </div>
          </div>
        )}
        <p className="mt-3 text-sm text-muted-foreground">
          {t("feeding.shiftsLine", {
            morning: enumLabel("shift", "MORNING", language),
            afternoon: enumLabel("shift", "AFTERNOON", language),
            night: enumLabel("shift", "NIGHT", language),
          })}{" "}
          {/* MAINTENANCE/FLUSH and frame-builder/fattening are recipe names,
           * not herd buckets — they come from the catalog, not enumLabel. */}
          {t("feeding.rotationNote", {
            resting: enumLabel("bucket", "RESTING", language),
            maintenance: t("feeding.phase.maintenance"),
            flush: t("feeding.phase.flush"),
            maleKids: enumLabel("bucket", "MALE_KIDS", language),
            frameBuilder: t("feeding.frameBuilder"),
            fattening: t("feeding.fattening"),
          })}
        </p>
      </DataTableCard>

      <DataTableCard title={t("feeding.log.title", { total: payload.records_total })}>
        {payload.records.length === 0 ? (
          <EmptyState
            icon={Wheat}
            title={t("feeding.log.empty.title")}
            description={t("feeding.log.empty.description")}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("feeding.log.col.shift")}</TableHead>
                <TableHead>{t("feeding.log.col.bucket")}</TableHead>
                <TableHead>{t("feeding.log.col.recipe")}</TableHead>
                <TableHead className="text-right">{t("feeding.log.col.qty")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.records.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>{enumLabel("shift", r.shift, language)}</TableCell>
                  <TableCell>{enumLabel("bucket", r.bucket, language)}</TableCell>
                  <TableCell>{r.recipe_code || "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatPersistedKg(r.qty_kg)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {payload.records.length < payload.records_total && (
          <p className="mt-3 text-sm text-muted-foreground">
            {t("feeding.log.truncatedNotice", {
              shown: payload.records.length,
              total: payload.records_total,
            })}
          </p>
        )}
      </DataTableCard>

      <DataTableCard
        title={t("feeding.history.title")}
        description={t("feeding.history.description")}
      >
        <div className="mb-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
          <div className="space-y-1.5">
            <Label htmlFor="feeding-history-from">{t("feeding.history.fromDate")}</Label>
            <Input
              id="feeding-history-from"
              type="date"
              value={dateFrom}
              max={dateTo || today}
              aria-invalid={invalidHistoryRange || undefined}
              aria-describedby={invalidHistoryRange ? "feeding-history-range-error" : undefined}
              onChange={(event) => changeDateFrom(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="feeding-history-to">{t("feeding.history.toDate")}</Label>
            <Input
              id="feeding-history-to"
              type="date"
              value={dateTo}
              min={dateFrom || undefined}
              max={today}
              aria-invalid={invalidHistoryRange || undefined}
              aria-describedby={invalidHistoryRange ? "feeding-history-range-error" : undefined}
              onChange={(event) => changeDateTo(event.target.value)}
            />
          </div>
          <Button
            type="button"
            variant="outline"
            disabled={!dateFrom && !dateTo}
            onClick={clearHistoryDates}
          >
            {t("feeding.history.clearDates")}
          </Button>
        </div>
        {invalidHistoryRange && (
          <p id="feeding-history-range-error" role="alert" className="mb-3 text-sm text-destructive">
            {t("feeding.history.rangeError")}
          </p>
        )}
        {!invalidHistoryRange && historyQuery.isLoading && (
          <InlineLoading className="justify-center py-6">{t("feeding.history.loading")}</InlineLoading>
        )}
        {!invalidHistoryRange && historyQuery.isPlaceholderData && (
          <InlineLoading className="py-2">{t("feeding.history.updating")}</InlineLoading>
        )}
        {!invalidHistoryRange && historyQuery.isError && (
          <p role="alert" className="py-3 text-sm text-destructive">
            {historyQuery.error instanceof ApiError
              ? mapServerError(t, historyQuery.error.detail, historyQuery.error.status, historyQuery.error.code)
              : t("feeding.history.loadFailed")}
          </p>
        )}
        {!invalidHistoryRange && history && history.records.length === 0 && (
          <EmptyState
            icon={Wheat}
            title={t("feeding.history.empty.title")}
            description={t("feeding.history.empty.description")}
          >
            {(dateFrom || dateTo) && (
              <Button type="button" variant="outline" size="sm" onClick={clearHistoryDates}>
                {t("feeding.history.clearDates")}
              </Button>
            )}
          </EmptyState>
        )}
        {!invalidHistoryRange && history && history.records.length > 0 && (
          <>
            {/* Below md the 5-column history becomes a card per entry —
             * quantities stay right-aligned tabular-nums. */}
            <div className="space-y-2 md:hidden">
              {history.records.map((record) => (
                <div
                  key={record.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-3 shadow-xs"
                >
                  <div>
                    <p className="text-sm font-medium">{formatDate(record.date)}</p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {enumLabel("shift", record.shift, language)} ·{" "}
                      {enumLabel("bucket", record.bucket, language)} ·{" "}
                      {record.recipe_code || "—"}
                    </p>
                  </div>
                  <span className="tabular-nums font-medium">
                    {formatPersistedKg(record.qty_kg)} kg
                  </span>
                </div>
              ))}
            </div>
            <div className="hidden md:block">
            <Table className="min-w-[640px]">
              <TableHeader>
                <TableRow>
                  <TableHead>{t("feeding.history.col.date")}</TableHead>
                  <TableHead>{t("feeding.log.col.shift")}</TableHead>
                  <TableHead>{t("feeding.log.col.bucket")}</TableHead>
                  <TableHead>{t("feeding.log.col.recipe")}</TableHead>
                  <TableHead className="text-right">{t("feeding.log.col.qty")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {history.records.map((record) => (
                  <TableRow key={record.id}>
                    <TableCell>{formatDate(record.date)}</TableCell>
                    <TableCell>{enumLabel("shift", record.shift, language)}</TableCell>
                    <TableCell>{enumLabel("bucket", record.bucket, language)}</TableCell>
                    <TableCell>{record.recipe_code || "—"}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPersistedKg(record.qty_kg)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </div>
            <PaginationControls
              total={history.total}
              limit={history.limit}
              offset={history.offset}
              onOffsetChange={changeHistoryOffset}
              maxOffset={MAX_PAGE_OFFSET}
              label={t("feeding.history.paginationLabel")}
              disabled={historyQuery.isPlaceholderData}
            />
          </>
        )}
      </DataTableCard>

      <Dialog open={dispenseOpen} onOpenChange={setDispenseOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t("feeding.recordDispensing")}</DialogTitle>
          </DialogHeader>
          <form onSubmit={handleSubmit(onDispense)} className="space-y-4" noValidate>
            <fieldset disabled={isSubmitting || dispenseFlight.pending} className="contents">
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="dispense-bucket">{t("feeding.dispense.bucketLabel")}</Label>
                <Select
                  value={wBucket}
                  items={bucketItems}
                  onValueChange={(v) => {
                    setValue("bucket", v as DispenseValues["bucket"], { shouldValidate: true });
                    // A bucket split by age/day carries several plan lines;
                    // only prefill when the plan is unambiguous, otherwise the
                    // operator would silently debit the wrong ration.
                    const plannedRecipes = new Set(
                      payload.lines
                        .filter((line) => line.bucket === v)
                        .map((line) => line.recipe_code),
                    );
                    const [plannedRecipe] = plannedRecipes;
                    setValue("recipe_code", plannedRecipes.size === 1 ? plannedRecipe : "", {
                      shouldValidate: true,
                    });
                  }}
                >
                  <SelectTrigger id="dispense-bucket" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Object.values(DispenseInBucket).map((b) => (
                      <SelectItem key={b} value={b}>
                        {enumLabel("bucket", b, language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="dispense-shift">{t("feeding.dispense.shiftLabel")}</Label>
                <Select
                  value={wShift}
                  items={shiftItems}
                  onValueChange={(v) =>
                    setValue("shift", v as DispenseValues["shift"], { shouldValidate: true })
                  }
                >
                  <SelectTrigger id="dispense-shift" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Object.values(DispenseInShift).map((s) => (
                      <SelectItem key={s} value={s}>
                        {enumLabel("shift", s, language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="dispense-recipe">{t("feeding.dispense.recipeLabel")}</Label>
                <Select
                  value={wRecipeCode}
                  onValueChange={(v) => setValue("recipe_code", v, { shouldValidate: true })}
                  items={recipeItems}
                >
                  <SelectTrigger id="dispense-recipe" className="w-full">
                    <SelectValue placeholder={t("feeding.dispense.recipePlaceholder")} />
                  </SelectTrigger>
                  <SelectContent>
                    {[...recipeOptions].map(([code, name]) => (
                      <SelectItem key={code} value={code}>
                        {name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {errors.recipe_code && (
                  <p role="alert" className="text-sm text-destructive">
                    {errors.recipe_code.message}
                  </p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="qty_kg">{t("feeding.dispense.qtyLabel")}</Label>
                <Input
                  id="qty_kg"
                  type="number"
                  step="0.001"
                  min="0.0005"
                  max="1000000"
                  placeholder="kg"
                  aria-invalid={Boolean(errors.qty_kg) || undefined}
                  aria-describedby={errors.qty_kg ? "qty-kg-error" : undefined}
                  {...register("qty_kg")}
                />
                {errors.qty_kg && (
                  <p id="qty-kg-error" role="alert" className="text-sm text-destructive">
                    {errors.qty_kg.message}
                  </p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="dispense_date">{t("feeding.dispense.dateLabel")}</Label>
                <Input
                  id="dispense_date"
                  type="date"
                  max={today}
                  aria-invalid={Boolean(errors.date) || undefined}
                  aria-describedby={errors.date ? "dispense-date-error" : undefined}
                  {...register("date")}
                />
                {errors.date && (
                  <p id="dispense-date-error" role="alert" className="text-sm text-destructive">
                    {errors.date.message}
                  </p>
                )}
              </div>
            </div>
            <DialogFooter>
              <Button type="submit" disabled={isSubmitting || dispenseFlight.pending}>
                {isSubmitting || dispenseFlight.pending
                  ? t("feeding.recording")
                  : t("feeding.record")}
              </Button>
            </DialogFooter>
            </fieldset>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** Suspense boundary required because the content reads useSearchParams(). */
export default function FeedingPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div className="space-y-6">
          <PageHeader
            title={t("feeding.plan.suspenseTitle")}
            description={t("feeding.plan.suspenseDescription")}
          />
          <div role="status" aria-live="polite">
            <span className="sr-only">{t("feeding.plan.loading")}</span>
            <PageSkeleton cards={2} />
          </div>
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="feeding.view"
        label={t("feeding.plan.title")}
        description={t("feeding.plan.description")}
        cards={2}
      >
        <FeedingPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
