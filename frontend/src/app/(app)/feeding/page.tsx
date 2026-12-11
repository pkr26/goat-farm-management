"use client";

/** Feeding — today's 3-shift plan + dispensing log (parity with v1 feeding/plan.html). */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Check, TriangleAlert, Wheat } from "lucide-react";
import Link from "next/link";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  useDispenseApiFeedingDispensePost,
  useFeedingHistoryApiFeedingRecordsGet,
  useFeedingTodayApiFeedingPlanGet,
  useListRecipesApiFeedingRecipesGet,
  useResetSettingApiFeedingSettingsBucketDelete,
  useSaveSettingApiFeedingSettingsPost,
  useVoidRecordApiFeedingRecordsRecordIdVoidPost,
} from "@/api/generated/endpoints";
import {
  DispenseInBucket,
  DispenseInShift,
  PlanLineOutBasis,
  PlanLineOutSegment,
  PlanLineOutSettingSource,
  type BucketRationSettingOut,
  type FeedingPlanOut,
  type FeedingRecordOut,
  type FeedSettingInBucket,
  type PlanLineOut,
} from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PaginationControls, sanitizeOffset } from "@/components/pagination-controls";
import { InlineLoading, PageSkeleton } from "@/components/skeletons";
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
import { ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useMutationError } from "@/lib/mutations";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate, formatNumber } from "@/lib/format";
import { useLanguage, useT, type MessageKey, type TFn } from "@/lib/i18n";
import { mapServerError, serverReasonMessage } from "@/lib/server-error-phrases";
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

import {
  acidifierAckText,
  classifySaveError,
  entryLabel,
  isAcidifierRefusal,
  overPlanQuestion,
  saveFailureMessage,
  type MessageContext,
  type SaveAction,
  type SaveFailure,
} from "./save-messages";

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

function acidifierPairKey(bucket: string, recipe: string): string {
  return JSON.stringify([bucket, recipe]);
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

/** feeding-fu-05: the label of a quarantined doe's amount-class line, by the
 *  pen whose amount she eats (one doe, then several). */
const AMOUNT_CLASS_LABEL_KEYS: Readonly<Record<string, readonly [MessageKey, MessageKey]>> = {
  RECOVERY: ["feeding.plan.segmentClass.RECOVERYOne", "feeding.plan.segmentClass.RECOVERY"],
  PREGNANCY_LATE: [
    "feeding.plan.segmentClass.PREGNANCY_LATEOne",
    "feeding.plan.segmentClass.PREGNANCY_LATE",
  ],
  DELIVERY: ["feeding.plan.segmentClass.DELIVERYOne", "feeding.plan.segmentClass.DELIVERY"],
};

/** The pen whose ration a line follows (feeding-fu-05): a quarantined doe
 *  nursing or late in pregnancy eats her amount class's ration, every other
 *  line its own pen's. */
function rationBucketOf(line: PlanLineOut): string {
  return line.segment === PlanLineOutSegment.AMOUNT_CLASS && line.amount_class
    ? line.amount_class
    : line.bucket;
}

function segmentLabel(line: PlanLineOut, language: "en" | "te", t: TFn): string {
  if (line.segment === PlanLineOutSegment.AMOUNT_CLASS && line.amount_class) {
    const pen = enumLabel("bucket", line.amount_class, language);
    const keys = Object.hasOwn(AMOUNT_CLASS_LABEL_KEYS, line.amount_class)
      ? AMOUNT_CLASS_LABEL_KEYS[line.amount_class]
      : undefined;
    return keys ? t(line.heads === 1 ? keys[0] : keys[1], { pen }) : pen;
  }
  if (line.segment === "FEMALE") return enumLabel("sex", "F", language);
  if (line.segment === "MALE") return enumLabel("sex", "M", language);
  if (line.segment === "CREEP_BAND") {
    return line.creep_band || t("feeding.plan.segmentAll");
  }
  // decision-7-extras: males moved into Male kids, on their first 14 days of
  // 60:40 before the finisher. Same ration (allocation) as the ALL line.
  if (line.segment === PlanLineOutSegment.STEP_UP) return t("feeding.plan.segmentStepUp");
  if (line.creep_band) return line.creep_band;
  return t("feeding.plan.segmentAll");
}

/** Quantities are stored to 3 decimals; tolerate floating-point addition at
 * half of the smallest persisted unit when comparing actual with planned. */
function meetsPlannedQuantity(actual: number, planned: number): boolean {
  return actual + 0.0005 >= planned;
}

/** Soft guard before recording (ui-bug-04; WCAG 2.2 SC 3.3.4 "checked"): an
 *  amount above this multiple of what the plan still asks for that ration and
 *  shift today needs a confirmation. The factor is a product choice. */
const OVER_PLAN_FACTOR = 1.5;

/** The over-plan check trusts a cached plan this long (feeding-fu-04); an
 *  older one is fetched again first, so an entry recorded moments ago on
 *  another device counts. */
const OVER_PLAN_FRESH_MS = 30_000;

/** How long the check waits for that fetch (or for a plan refresh already
 *  running) before it reads the cached plan instead: a slow, paused
 *  (offline) or hung fetch never holds the save. */
const OVER_PLAN_REFETCH_WAIT_MS = 5_000;

/** Whether a plan fetched at `updatedAt` (epoch ms) is recent enough for the
 *  over-plan check to read without fetching it again. Called from the save,
 *  never during render. */
function overPlanCacheIsFresh(updatedAt: number): boolean {
  return Date.now() - updatedAt <= OVER_PLAN_FRESH_MS;
}

/** kg the plan still asks for one ration (bucket + recipe) and shift today,
 *  from the full-day totals of the entries that still count; null when today's
 *  plan has no such shift. `excludingKg` leaves out an entry a correction is
 *  about to cancel. */
function remainingShiftPlanKg(
  payload: FeedingPlanOut | undefined,
  bucket: string,
  recipe: string,
  shift: string,
  excludingKg = 0,
): number | null {
  if (!payload) return null;
  let planned = 0;
  for (const line of payload.lines) {
    if (line.bucket !== bucket || line.recipe_code !== recipe) continue;
    for (const cell of line.shifts.map(toShiftCell)) {
      if (cell.shift === shift) planned += cell.kg;
    }
  }
  if (!(planned > 0)) return null;
  let recorded = 0;
  for (const total of payload.dispensed_totals) {
    if (total.bucket === bucket && total.recipe_code === recipe && total.shift === shift) {
      recorded += total.qty_kg;
    }
  }
  return Math.max(0, grams(planned - Math.max(0, recorded - excludingKg)));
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

/** Everything the bucket's "Daily ration" editor needs, from its plan lines
 *  (or, for a bucket with no animals today, from its ration setting). */
type BucketRation = {
  bucket: string;
  /** Lines whose amount follows the bucket ration (adults and bucks). */
  lines: PlanLineOut[];
  /** Heads on those lines, bucks included. */
  heads: number;
  /** Heads on the BREEDING buck line (they get the amount + supplement). */
  buckHeads: number;
  /** A bucket-rate line exists — or the bucket is fixed, or has an archived
   *  value, and must stay resettable / restorable (a buck-only bucket too). */
  editable: boolean;
  hasCreep: boolean;
  /** Some line's automatic amount follows a recorded mean weight. */
  weighed: boolean;
  supplementKg: number | null;
  fixedKg: number | null;
  fixedSince: string | null;
  archivedKg: number | null;
  /** The fixed amount, else the adult amount of the bucket's largest
   *  editable line — never a creep allowance or the buck's supplemented kg. */
  prefillKg: number;
  /** The adult automatic amount: what the editor re-opens on after a reset. */
  automaticKg: number;
  /** feeding-fu-05: the pens whose amount some of this pen's own animals eat
   *  instead (quarantined does nursing or late in pregnancy), so its ration
   *  does not reach them. */
  otherPenAmounts: string[];
};

/** Each pen's ration, from the lines that follow it: its own lines, and the
 *  quarantine amount-class lines of its class (feeding-fu-05: a fixed
 *  RECOVERY ration feeds a nursing doe in quarantine, so the RECOVERY dialog
 *  lists and previews her line, and the QUARANTINE dialog does not). A pen
 *  with no line that follows it (creep kids only) has no ration here. */
function bucketRations(lines: PlanLineOut[]): Map<string, BucketRation> {
  const byBucket = new Map<string, PlanLineOut[]>();
  const creepBuckets = new Set<string>();
  const otherPens = new Map<string, Set<string>>();
  for (const line of lines) {
    if (!followsBucketRation(line)) {
      creepBuckets.add(line.bucket);
      continue;
    }
    const rationBucket = rationBucketOf(line);
    if (rationBucket !== line.bucket) {
      otherPens.set(line.bucket, (otherPens.get(line.bucket) ?? new Set()).add(rationBucket));
    }
    byBucket.set(rationBucket, [...(byBucket.get(rationBucket) ?? []), line]);
  }
  const rations = new Map<string, BucketRation>();
  for (const [bucket, following] of byBucket) {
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
    const automaticKg = largest
      ? (largest.automatic_kg_per_head ?? largest.kg_per_head)
      : grams(
          (following[0].automatic_kg_per_head ?? following[0].kg_per_head) -
            (following[0].supplement_kg ?? 0),
        );
    const archived = following.find((line) => positive(line.archived_setting_kg_per_head));
    const archivedKg = fixedLine ? null : (archived?.archived_setting_kg_per_head ?? null);
    rations.set(bucket, {
      bucket,
      lines: following,
      heads: following.reduce((sum, line) => sum + line.heads, 0),
      buckHeads: buck?.heads ?? 0,
      // An amount-class line is not edited itself, but its class pen's
      // ration is what feeds it: that ration stays reachable.
      editable:
        editableLines.length > 0 ||
        following.some((line) => rationBucketOf(line) !== line.bucket) ||
        fixedLine !== undefined ||
        archivedKg != null,
      hasCreep: creepBuckets.has(bucket),
      weighed: following.some((line) => positive(line.mean_weight_kg)),
      supplementKg: positive(buck?.supplement_kg) ? buck.supplement_kg : null,
      fixedKg,
      fixedSince: fixedLine?.setting_updated_at ?? null,
      archivedKg,
      prefillKg: fixedKg ?? adultKg,
      automaticKg: fixedKg == null ? adultKg : automaticKg,
      otherPenAmounts: [...(otherPens.get(bucket) ?? [])].sort(),
    });
  }
  return rations;
}

/** The editor for a bucket that has a fixed or archived ration but no
 *  animals on today's plan: built from the plan's `ration_settings`. */
function idleBucketRation(row: BucketRationSettingOut): BucketRation {
  const fixedKg = positive(row.setting_kg_per_head) ? row.setting_kg_per_head : null;
  return {
    bucket: row.bucket,
    lines: [],
    heads: 0,
    buckHeads: 0,
    editable: true,
    hasCreep: false,
    weighed: false,
    supplementKg: positive(row.supplement_kg) ? row.supplement_kg : null,
    fixedKg,
    fixedSince: fixedKg != null ? (row.setting_updated_at ?? null) : null,
    archivedKg:
      fixedKg == null && positive(row.archived_setting_kg_per_head)
        ? row.archived_setting_kg_per_head
        : null,
    prefillKg: fixedKg ?? row.default_kg_per_head,
    automaticKg: row.default_kg_per_head,
    otherPenAmounts: [],
  };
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

/** A fixed amount under BELOW_NEED_SHARE_PCT of the line's dry-matter need.
 *  Only a feeding.rations holder can change the ration (feeding-fu-04): the
 *  crew is told to tell the farm manager instead of to check it. */
function RationBelowNeed({
  line,
  canSetRations,
  t,
}: {
  line: PlanLineOut;
  canSetRations: boolean;
  t: TFn;
}) {
  const pct = fixedBelowNeedPct(line);
  if (pct == null) return null;
  return (
    <span
      data-testid="ration-below-need"
      data-tone="warning"
      className="mt-1 block text-xs font-medium text-warning-tint-foreground"
    >
      {t(canSetRations ? "feeding.plan.belowNeed" : "feeding.plan.belowNeedCrew", {
        pct: formatNumber(Math.round(pct)),
      })}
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

/** feeding-fu-05 (D2): under the quarantine dry-stover line, the does on it
 *  at gestation day 100 or more. The rest days' stover is the protocol (the
 *  vet's call), so the crew is told what to watch for and whom to ask. */
function LatePregnantRest({ line, t }: { line: PlanLineOut; t: TFn }) {
  const count = line.late_pregnant_heads;
  if (!positive(count)) return null;
  return (
    <span
      data-testid="plan-late-pregnant-rest"
      data-tone="warning"
      className="mt-1 block text-xs font-medium text-warning-tint-foreground"
    >
      {t(count === 1 ? "feeding.plan.latePregnantRestOne" : "feeding.plan.latePregnantRest", {
        count,
      })}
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

/** A line in a pen's ration dialog. A quarantine amount-class line in its
 *  class pen's dialog (feeding-fu-05) names the pen it is fed in. */
function rationLineLabel(
  line: PlanLineOut,
  rationBucket: string,
  language: "en" | "te",
  t: TFn,
): string {
  const label = `${line.recipe_name} (${segmentLabel(line, language, t)})`;
  return line.bucket === rationBucket
    ? label
    : `${enumLabel("bucket", line.bucket, language)} — ${label}`;
}

/** The bucket's farm ration (feeding.rations): fix one per-head amount for
 *  every animal of the bucket that is not on creep feed, or reset it to
 *  automatic. Lives on the bucket card, never on a plan line — a line's own
 *  kg/head is not the bucket's ration on creep or buck lines. feeding-fu-05:
 *  the quarantine does nursing or late in pregnancy follow their class pen's
 *  ration, so they are in that pen's dialog (named with the pen they are in)
 *  and not in the quarantine pen's, which says so.
 *
 *  Saving is only possible once the amount differs from the current one (or
 *  the archived value was chosen): the input is pre-filled, so opening the
 *  dialog and pressing Save must never silently fix an automatic bucket. */
function BucketRationDialog({
  ration,
  showPen = false,
}: {
  ration: BucketRation;
  /** The button names its pen: the dialog of another pen's ration shown on
   *  this card (feeding-fu-05: the RECOVERY ration of a nursing doe in
   *  quarantine when no Recovery card is on the plan). */
  showPen?: boolean;
}) {
  const mutationErrorMessage = useMutationError();
  const [open, setOpen] = useState(false);
  // The archived legacy value was chosen on purpose: saving it is a real
  // choice even when it happens to equal today's automatic amount.
  const [restoreChosen, setRestoreChosen] = useState(false);
  const queryClient = useQueryClient();
  const t = useT();
  const { language } = useLanguage();
  const saveMutation = useSaveSettingApiFeedingSettingsPost();
  const resetMutation = useResetSettingApiFeedingSettingsBucketDelete();
  const rationFlight = useSingleFlight();
  const bucketLabel = enumLabel("bucket", ration.bucket, language);
  // ui-bug-02-fu: a save or a reset of this pen's ration settles its failure.
  const scope = `feeding:ration:${ration.bucket}`;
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

  const typedKg = Number(draft);
  const previewKg = Number.isFinite(typedKg) && typedKg > 0 ? quantizePersistedKg(typedKg) : null;
  const fixed = ration.fixedKg != null;
  // What saving would change: a typed amount other than the current one, or
  // the archived value deliberately restored. An entry that is not a valid
  // amount still counts, so Save can surface its validation message.
  const draftText = String(draft ?? "").trim();
  const changed =
    draftText !== "" &&
    (previewKg == null ||
      previewKg !== quantizePersistedKg(prefillKg) ||
      (restoreChosen &&
        ration.archivedKg != null &&
        previewKg === quantizePersistedKg(ration.archivedKg)));

  async function onSubmit(values: SettingValues) {
    if (!changed) return;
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
        const herdHeads = ration.heads - ration.buckHeads;
        const saved =
          herdHeads > 0
            ? t("feeding.ration.savedToast", {
                kg: formatPersistedKg(stored),
                bucket: bucketLabel,
                count: herdHeads,
              })
            : t("feeding.ration.savedToastEmpty", {
                kg: formatPersistedKg(stored),
                bucket: bucketLabel,
              });
        // Bucks get the typed amount PLUS their supplement: say what they eat.
        const bucks =
          ration.buckHeads > 0 && ration.supplementKg != null
            ? t("feeding.ration.toastBucks", {
                count: ration.buckHeads,
                kg: formatPersistedKg(grams(stored + ration.supplementKg)),
              })
            : null;
        toast.success(bucks ? `${saved} ${bucks}` : saved, { scope });
        reset({ daily_kg_per_head: stored });
        setRestoreChosen(false);
        invalidateFarmData(queryClient);
        setOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")), { scope });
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
          ration.heads > 0
            ? t("feeding.ration.resetToast", { bucket: bucketLabel, count: ration.heads })
            : t("feeding.ration.resetToastEmpty", { bucket: bucketLabel }),
          { scope },
        );
      } catch (err) {
        if (!farmScope()) return;
        // Another operator reset it first: the bucket is where this one
        // wanted it, so refresh instead of reporting a failure.
        if (!(err instanceof ApiError && err.status === 404)) {
          toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")), { scope });
          return;
        }
        toast.success(t("feeding.ration.alreadyAutomatic", { bucket: bucketLabel }), { scope });
      }
      // The bucket is automatic now: drop any typed draft, so the next open
      // shows the automatic amount even if the refetch leaves it unchanged.
      reset({ daily_kg_per_head: ration.automaticKg });
      setRestoreChosen(false);
      invalidateFarmData(queryClient);
      setOpen(false);
    });
  }

  let previewDelta = 0;
  const preview =
    previewKg == null
      ? []
      : ration.lines.map((line) => {
          const toKg = grams(previewKg + (line.supplement_kg ?? 0));
          previewDelta += line.heads * (toKg - line.kg_per_head);
          const share = dryMatterSharePct(line, previewKg);
          const change =
            toKg > line.kg_per_head ? "increase" : toKg < line.kg_per_head ? "decrease" : "none";
          return {
            line,
            toKg,
            change,
            belowNeed: share != null && share < BELOW_NEED_SHARE_PCT,
          };
        });
  const delta = grams(previewDelta);
  const deltaText = `${delta > 0 ? "+" : delta < 0 ? "−" : "±"}${formatPersistedKg(Math.abs(delta))}`;
  // One kg as fed goes to every recipe of the bucket (quarantine stover and
  // TMR, the RESTING flush, the male kids' two mixes): say so when it does.
  const mixedRecipes = new Set(ration.lines.map((line) => line.recipe_code)).size > 1;
  const busy = isSubmitting || rationFlight.pending;
  const showsCreepScope = ration.hasCreep || ration.bucket === "RECOVERY";

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !rationFlight.pending) {
          reset({ daily_kg_per_head: prefillKg });
          setRestoreChosen(false);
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
        {showPen ? t("feeding.dailyRation", { bucket: bucketLabel }) : t("feeding.ration.open")}
      </Button>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("feeding.dailyRation", { bucket: bucketLabel })}</DialogTitle>
          <DialogDescription>
            {[
              t("feeding.ration.scope", { bucket: bucketLabel }),
              showsCreepScope ? t("feeding.ration.scopeCreep") : null,
              ration.supplementKg != null
                ? t("feeding.ration.scopeBuck", { kg: formatNumber(ration.supplementKg) })
                : null,
              ration.otherPenAmounts.length > 0
                ? t("feeding.ration.scopeAmountClass", {
                    pens: ration.otherPenAmounts
                      .map((pen) => enumLabel("bucket", pen, language))
                      .join(", "),
                  })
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
            : ration.weighed
              ? t("feeding.ration.statusAutomaticWeighed")
              : t("feeding.ration.statusAutomatic")}
        </p>
        {ration.lines.length > 0 && (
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
                label: rationLineLabel(line, ration.bucket, language, t),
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
        )}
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
                onClick={() => {
                  setValue("daily_kg_per_head", ration.archivedKg ?? prefillKg, {
                    shouldValidate: true,
                    shouldDirty: true,
                  });
                  setRestoreChosen(true);
                }}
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
                errors.daily_kg_per_head
                  ? `kg-${ration.bucket}-error`
                  : !changed
                    ? `kg-${ration.bucket}-unchanged`
                    : undefined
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
            {!changed && !errors.daily_kg_per_head && (
              <p
                id={`kg-${ration.bucket}-unchanged`}
                data-testid="ration-unchanged"
                className="text-xs text-muted-foreground"
              >
                {fixed
                  ? t("feeding.ration.unchangedFixed")
                  : t("feeding.ration.unchangedAutomatic")}
              </p>
            )}
          </div>
          {changed && previewKg != null && (
            <div
              data-testid="ration-preview"
              className="space-y-1 rounded-lg bg-muted/60 p-3 text-xs tabular-nums"
            >
              <p className="font-medium">{t("feeding.ration.previewTitle")}</p>
              {!fixed && <p>{t("feeding.ration.previewFixes")}</p>}
              {mixedRecipes && (
                <p data-testid="ration-preview-same-kg" className="font-medium">
                  {t("feeding.ration.previewSameKg")}
                </p>
              )}
              {preview.length === 0 && (
                <p>{t("feeding.ration.previewNoAnimals", { bucket: bucketLabel })}</p>
              )}
              {preview.map(({ line, toKg, change, belowNeed }) => {
                const vars = {
                  label: rationLineLabel(line, ration.bucket, language, t),
                  heads: line.heads,
                  from: formatPersistedKg(line.kg_per_head),
                  to: formatPersistedKg(toKg),
                };
                return (
                  <p
                    key={planLineId(line)}
                    data-testid="ration-preview-line"
                    data-change={change}
                    data-tone={belowNeed ? "warning" : undefined}
                    className={change === "none" ? "text-muted-foreground" : "font-medium"}
                  >
                    {change === "none"
                      ? t("feeding.ration.previewLineUnchanged", vars)
                      : t("feeding.ration.previewLine", vars)}
                    {belowNeed && (
                      <span className="font-medium text-warning-tint-foreground">
                        {" — "}
                        {t("feeding.ration.belowNeedMark")}
                      </span>
                    )}
                  </p>
                );
              })}
              {preview.length > 0 && (
                <p className="font-medium">
                  {t("feeding.ration.previewTotal", { bucket: bucketLabel, delta: deltaText })}
                </p>
              )}
            </div>
          )}
          <DialogFooter>
            {fixed && (
              <Button type="button" variant="outline" disabled={busy} onClick={() => void onReset()}>
                {resetMutation.isPending ? t("feeding.ration.resetting") : t("feeding.ration.reset")}
              </Button>
            )}
            <Button type="submit" disabled={busy || !changed}>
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
    // Required only for an ammonium-chloride ration in a doe bucket; the
    // submit handler enforces it (the schema does not know the catalog).
    acidifier_acknowledged: z.boolean().optional(),
  });
type DispenseInput = z.input<ReturnType<typeof buildDispenseSchema>>;
type DispenseValues = z.output<ReturnType<typeof buildDispenseSchema>>;

/**
 * ui-bug-02-fu: the toast scope of one save, so a failure closes once the
 * same save goes through on a later try (lib/toast.ts). A new dispensing is
 * the ration, pen, shift and day it records: a fixed amount saved on the
 * retry settles it, while another pen's or ration's save leaves it open. An
 * Undo or a Correct is the entry it cancels.
 */
function dispenseScope(values: Pick<DispenseValues, "bucket" | "shift" | "recipe_code" | "date">): string {
  return `feeding:dispense:${values.date || farmToday()}:${values.shift}:${values.bucket}:${values.recipe_code}`;
}

function entryScope(entry: Pick<FeedingRecordOut, "id">): string {
  return `feeding:entry:${entry.id}`;
}

/** An over-plan question in the open dialog (feeding-fu-04): `key` pins it to
 *  the exact entry it was asked for, `plan` is what the shift's plan had
 *  left; the save it belongs to is kept so a dismissal can report it. */
type OverPlanQuestion = {
  key: string;
  plan: number;
  qty: number;
  action: SaveAction;
  values: DispenseValues;
};

function FeedingPageContent({ perms }: { perms: PermissionsState }) {
  const mutationErrorMessage = useMutationError();
  const { can } = perms;
  const t = useT();
  const { language } = useLanguage();
  const allowed = can("feeding.view");
  const canManage = can("feeding.manage");
  // Fixing a pen's ration is the manager's decision, split off the crew's
  // feeding.manage (ui-bug-03): the API refuses the rest with 403, so the
  // crew gets neither the Daily ration action nor the empty-pen list, only
  // the read-only "Fixed by farm" badge.
  const canSetRations = can("feeding.rations");
  const canCreateAnimals = can("animals.create");
  const { user } = useAuth();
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
  /** A dispense or correction refused for short ready-mixed stock
   *  (FEED_SHORTAGE, frontend-02 / UI-017), shown in the dialog with a way
   *  to mix more instead of a toast that vanishes. */
  const [dispenseShortage, setDispenseShortage] = useState<string | null>(null);
  /** Whether the dispense dialog is open when an answer lands: one closed
   *  mid-flight has nowhere to show the shortage or the over-plan question,
   *  so it toasts. A page left mid-flight counts as closed (feeding-fu-04):
   *  its dialog is gone too, while the one Toaster still shows. The dialog's
   *  onOpenChange(false) clears it synchronously, before anything else. */
  const dispenseOpenRef = useRef(false);
  useEffect(() => {
    dispenseOpenRef.current = dispenseOpen;
    return () => {
      dispenseOpenRef.current = false;
    };
  }, [dispenseOpen]);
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
  const recipeCatalog = recipesQuery.data?.status === 200 ? recipesQuery.data.data : undefined;
  const recipes = recipeCatalog?.recipes ?? [];
  const recipeOptions = new Map(recipes.map((recipe) => [recipe.code, recipe.name]));
  // Ammonium-chloride (urinary acidifier) rations and the buckets that may
  // hold a pregnant or lactating doe, both from the API (derived there from
  // the recipe lines and the bucket model). The API refuses such a dispense
  // without the acknowledgement either way.
  const acidifierCodes = new Set(
    recipes.filter((recipe) => recipe.urinary_acidifier === true).map((recipe) => recipe.code),
  );
  const acidifierCautionBuckets = new Set<string>(recipeCatalog?.acidifier_caution_buckets ?? []);
  /** Bucket + ration pairs the API refused (422 ACIDIFIER_FOR_DOES_DETAIL)
   *  for want of the acknowledgement. Without the catalog (it failed to
   *  load) the page cannot tell an acidifier ration, so the refusal itself
   *  brings the confirmation up: its toast asks for that tick. */
  const [refusedAcidifierPairs, setRefusedAcidifierPairs] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  for (const line of payload?.lines ?? []) {
    recipeOptions.set(line.recipe_code, line.recipe_name);
  }
  // Virtual code (services/feeding.py): it has no feed_recipes row, so the
  // catalog never returns it, yet the API accepts it on any past date — offer
  // it unconditionally so a backdated dry-roughage ration can be recorded.
  recipeOptions.set(DRY_ROUGHAGE, t("feeding.dispense.dryRoughage"));

  const dispenseMutation = useDispenseApiFeedingDispensePost();
  // Undo and Correct (ui-bug-04): a mistaken entry is cancelled (its stock
  // returned) and, for a correction, replaced in the same request. Entries
  // are never edited in place.
  const voidMutation = useVoidRecordApiFeedingRecordsRecordIdVoidPost();
  const voidFlight = useSingleFlight();
  /** The entry the dispense dialog is correcting; null while recording. */
  const [correcting, setCorrecting] = useState<FeedingRecordOut | null>(null);
  const [correctReason, setCorrectReason] = useState("");
  const [correctReasonMissing, setCorrectReasonMissing] = useState(false);
  const [onlyCancel, setOnlyCancel] = useState(false);
  /** The entry the Undo dialog is about to cancel. */
  const [undoing, setUndoing] = useState<FeedingRecordOut | null>(null);
  const [undoReason, setUndoReason] = useState("");
  const [undoReasonMissing, setUndoReasonMissing] = useState(false);
  /** An amount over OVER_PLAN_FACTOR x the shift's remaining plan, waiting for
   *  its Yes. `key` pins it to the exact entry it was shown for. */
  const [overPlan, setOverPlan] = useState<OverPlanQuestion | null>(null);
  /** The question a flight put into the open dialog and no press has answered
   *  yet (feeding-fu-04). Written in the same synchronous step as the
   *  question, so a dismissal a moment later (before React renders it) still
   *  sees it; cleared by the next flight, "Change the amount", a success and
   *  the dialog triggers. */
  const overPlanQuestionRef = useRef<OverPlanQuestion | null>(null);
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
    getValues,
    setValue,
    setError,
    clearErrors,
    formState: { errors, isSubmitting },
  } = useForm<DispenseInput, unknown, DispenseValues>({
    resolver: zodResolver(dispenseSchema),
    defaultValues: {
      bucket: "QUARANTINE",
      shift: "MORNING",
      recipe_code: "",
      date: farmToday(),
      acidifier_acknowledged: false,
    },
  });
  const wBucket = useWatch({ control, name: "bucket" });
  const wRecipeCode = useWatch({ control, name: "recipe_code" });
  const wShift = useWatch({ control, name: "shift" });
  const wQty = useWatch({ control, name: "qty_kg" });
  const wDate = useWatch({ control, name: "date" });
  const needsAcidifierAck = (bucket: string, recipeCode: string) =>
    (acidifierCautionBuckets.has(bucket) && acidifierCodes.has(recipeCode)) ||
    refusedAcidifierPairs.has(acidifierPairKey(bucket, recipeCode));
  // For a bucket that may hold pregnant or lactating does, the acidifier
  // rations go last and carry a warning in their label: those the catalog
  // flags, and (feeding-fu-04) one the API refused for this bucket, which
  // the page knows of only from that refusal when the catalog failed.
  const acidifierForBucket = (code: string) => needsAcidifierAck(wBucket, code);
  const orderedRecipeOptions = [...recipeOptions].sort(
    ([a], [b]) => Number(acidifierForBucket(a)) - Number(acidifierForBucket(b)),
  );
  const recipeOptionLabel = (code: string, name: string) =>
    acidifierForBucket(code) ? `${name} — ${t("feeding.dispense.acidifierTag")}` : name;
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const recipeItems: Record<string, string> = Object.fromEntries(
    orderedRecipeOptions.map(([code, name]) => [code, recipeOptionLabel(code, name)]),
  );
  const acidifierAckNeeded = needsAcidifierAck(wBucket, wRecipeCode);

  const recipeLabel = (code: string | null | undefined) =>
    code ? (recipeOptions.get(code) ?? code) : "—";
  /** "14.4 kg Maintenance 75:25 → Breeding, Morning": what an entry recorded. */
  const entryVars = (entry: { qty_kg: number; recipe_code?: string | null; bucket: string; shift: string }) => ({
    qty: formatPersistedKg(entry.qty_kg),
    mix: recipeLabel(entry.recipe_code),
    pen: enumLabel("bucket", entry.bucket, language),
    shift: enumLabel("shift", entry.shift, language),
  });
  const entrySummary = (entry: FeedingRecordOut) => t("feeding.entry.summary", entryVars(entry));

  /** Correct on a Dispensing history row (feeding-fu-03). Today's entries
   *  list only entries dated today, so an entry from an earlier day, or a
   *  backdated one, is corrected or cancelled here by whoever holds
   *  feeding.rations (the owner, the Farm Manager), as the API allows on any
   *  day. No Undo here: the author's same-day Undo is in Today's entries, and
   *  the API refuses the author on any other day. The correction is recorded
   *  for the entry's own date. */
  const canCorrectHistory = canManage && canSetRations;
  function historyCorrectButton(record: FeedingRecordOut, touch: boolean) {
    return (
      <Button
        type="button"
        size="sm"
        variant="outline"
        // ≥44px on the below-md cards; compact in the md table row.
        className={touch ? "min-h-11 px-4" : undefined}
        data-testid={`history-correct-${record.id}`}
        aria-label={`${t("feeding.entry.correct")}: ${entrySummary(record)}, ${formatDate(record.date, language)}`}
        disabled={voidFlight.pending || dispenseFlight.pending}
        onClick={() => openCorrect(record)}
      >
        {t("feeding.entry.correct")}
      </Button>
    );
  }

  /** The identity an over-plan confirmation is good for: the entry being
   *  corrected, the ration, the shift, the stored kg and the date. */
  function overPlanKey(
    bucket: string,
    shift: string,
    recipe: string,
    qtyKg: number,
    date: string,
  ): string {
    return JSON.stringify([correcting?.id ?? null, bucket, shift, recipe, qtyKg, date]);
  }

  /** The overPlanKey of what the form holds now: one composition for the
   *  render (a changed entry drops a stale question) and for a dismissal. */
  function liveOverPlanKeyOf(
    v: Pick<DispenseInput, "bucket" | "shift" | "recipe_code" | "qty_kg" | "date">,
  ): string {
    return overPlanKey(
      v.bucket,
      v.shift,
      v.recipe_code,
      quantizePersistedKg(Number(v.qty_kg)),
      String(v.date ?? ""),
    );
  }

  /** The plan the over-plan check reads (feeding-fu-04): the cached plan when
   *  it was fetched within OVER_PLAN_FRESH_MS and is neither invalidated nor
   *  being fetched; otherwise the plan fetched again (joining a fetch already
   *  running, such as the refresh after the previous save), so an entry
   *  recorded moments ago on another device counts. A fetch that fails, or
   *  has not answered within OVER_PLAN_REFETCH_WAIT_MS (slow or offline),
   *  falls back to the cached plan: the check is a soft guard and never
   *  holds a save. A backdated entry is not checked, so not fetched. */
  async function planForOverPlanCheck(
    values: DispenseValues,
  ): Promise<FeedingPlanOut | undefined> {
    const cachedAnswer = queryClient.getQueryData<typeof query.data>(query.queryKey);
    const cached = cachedAnswer?.status === 200 ? cachedAnswer.data : payload;
    if (values.date !== farmToday()) return cached;
    const state = queryClient.getQueryState(query.queryKey);
    const settled = state === undefined || (!state.isInvalidated && state.fetchStatus === "idle");
    if (settled && overPlanCacheIsFresh(state?.dataUpdatedAt ?? query.dataUpdatedAt)) return cached;
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const fetched = await Promise.race([
        query.refetch({ cancelRefetch: false }),
        new Promise<null>((resolve) => {
          timer = setTimeout(() => resolve(null), OVER_PLAN_REFETCH_WAIT_MS);
        }),
      ]);
      if (fetched?.status === "success" && fetched.data?.status === 200) {
        return fetched.data.data;
      }
    } catch {
      // The cached plan below.
    } finally {
      clearTimeout(timer);
    }
    return cached;
  }

  /** The soft over-plan guard: only today's plan is known, so a backdated or
   *  off-plan entry is not checked. A correction leaves out the entry it
   *  cancels when that entry fed the same ration and shift today, read from
   *  the checked plan's own copy of it (feeding-fu-04): an entry the plan
   *  shows as cancelled (by another device, or by an earlier correction whose
   *  answer was lost) no longer counts there, so it is not left out twice. */
  function overPlanFor(
    values: DispenseValues,
    plan: FeedingPlanOut | undefined,
  ): { key: string; plan: number; qty: number } | null {
    if (values.date !== farmToday()) return null;
    const original =
      correcting === null
        ? null
        : (plan?.records.find((record) => record.id === correcting.id) ?? correcting);
    const excludingKg =
      original &&
      original.voided_at == null &&
      original.date === values.date &&
      original.bucket === values.bucket &&
      original.recipe_code === values.recipe_code &&
      original.shift === values.shift
        ? original.qty_kg
        : 0;
    const remaining = remainingShiftPlanKg(
      plan,
      values.bucket,
      values.recipe_code,
      values.shift,
      excludingKg,
    );
    const qty = quantizePersistedKg(values.qty_kg);
    if (remaining == null || qty <= OVER_PLAN_FACTOR * remaining + MIN_PERSISTED_KG) return null;
    return {
      key: overPlanKey(values.bucket, values.shift, values.recipe_code, qty, values.date),
      plan: remaining,
      qty,
    };
  }

  const liveOverPlanKey = liveOverPlanKeyOf({
    bucket: wBucket,
    shift: wShift,
    recipe_code: wRecipeCode,
    qty_kg: wQty,
    date: wDate,
  });
  // A changed amount, ration, shift or date drops a stale warning.
  const overPlanShown = overPlan !== null && overPlan.key === liveOverPlanKey ? overPlan : null;

  function dispensedToast(values: DispenseValues, storedKg: number): string {
    return t("feeding.dispensedToast", entryVars({ ...values, qty_kg: storedKg }));
  }

  /** What this save is: a correction of the entry the dialog holds, or a
   *  new entry. */
  function saveAction(): SaveAction {
    return correcting ? { kind: "correction", entry: correcting } : { kind: "new" };
  }

  /** How a correction names its entry: the history Correct button's text. */
  function correctedLabel(entry: FeedingRecordOut): string {
    return entryLabel(entryVars(entry), entry.date, farmToday(), t, language);
  }

  function messageContext(action: SaveAction, values: DispenseValues): MessageContext {
    return {
      t,
      typed: t("feeding.entry.summary", entryVars(values)),
      corrected: action.kind === "correction" ? correctedLabel(action.entry) : null,
      bucket: enumLabel("bucket", values.bucket, language),
      fallback: t("common.somethingWentWrong"),
    };
  }

  /** The one place a save that did not go through is told (feeding-fu-04):
   *  in the dialog while it is open (the over-plan question, the shortage
   *  box), otherwise (dialog closed, page left) as a toast, worded by
   *  save-messages for the kind of save, the failure and where it shows. */
  function reportSaveFailure(action: SaveAction, values: DispenseValues, failure: SaveFailure) {
    const open = dispenseOpenRef.current;
    if (open && failure.type === "overPlan") {
      const question: OverPlanQuestion = {
        key: failure.key,
        plan: failure.plan,
        qty: failure.qty,
        action,
        values,
      };
      overPlanQuestionRef.current = question;
      setOverPlan(question);
      return;
    }
    const message = saveFailureMessage(
      action,
      failure,
      open ? "dialog" : "gone",
      messageContext(action, values),
    );
    if (open && failure.type === "shortage") {
      setDispenseShortage(message.text);
      return;
    }
    const scope = action.kind === "correction" ? entryScope(action.entry) : dispenseScope(values);
    // Unscoped (the farm changed): a success on the farm now open must not
    // close it (lib/toast's `scope` rule).
    if (message.scoped) toast.error(message.text, { scope });
    else toast.error(message.text);
    // The outcome is unknown, or the entry changed elsewhere: show the
    // entries as they now are.
    if (message.refetch) invalidateFarmData(queryClient);
  }

  /** An over-plan question dismissed unanswered (the dialog closed, the page
   *  left): nothing was saved, so say so where it is seen. Reads the
   *  question's ref, not the render's state: a question set a moment before
   *  the dismissal has not rendered yet. Not a question the reader already
   *  answered (a press, "Change the amount", an edit that hides it, or "only
   *  cancel it"). Reports at most once. */
  function abandonOverPlanQuestion() {
    const question = overPlanQuestionRef.current;
    overPlanQuestionRef.current = null;
    if (!question || (correcting && onlyCancel)) return;
    if (question.key !== liveOverPlanKeyOf(getValues())) return;
    setOverPlan(null);
    reportSaveFailure(question.action, question.values, {
      type: "overPlan",
      key: question.key,
      plan: question.plan,
      qty: question.qty,
    });
  }

  /** Drop the question, answered or out of date. */
  function clearOverPlan() {
    overPlanQuestionRef.current = null;
    setOverPlan(null);
  }

  function voidErrorToast(err: unknown, entry: FeedingRecordOut) {
    toast.error(mutationErrorMessage(err, t("common.somethingWentWrong")), {
      scope: entryScope(entry),
    });
    // Cancelled elsewhere first: show it as cancelled.
    if (err instanceof ApiError && err.status === 409) invalidateFarmData(queryClient);
  }

  /** Cancel one entry without a replacement (Undo, or Correct's "only
   *  cancel it"). Returns whether it was cancelled. */
  async function cancelEntry(entry: FeedingRecordOut, reason: string): Promise<boolean> {
    const farmScope = captureFarmScope();
    try {
      const result = await voidMutation.mutateAsync({ recordId: entry.id, data: { reason } });
      if (!farmScope()) return false;
      const restored =
        result.status === 200 && typeof result.data?.restored_kg === "number"
          ? result.data.restored_kg
          : entry.qty_kg;
      toast.success(t("feeding.void.toast", { qty: formatPersistedKg(restored) }), {
        scope: entryScope(entry),
      });
      invalidateFarmData(queryClient);
      return true;
    } catch (err) {
      if (farmScope()) voidErrorToast(err, entry);
      return false;
    }
  }

  async function confirmUndo() {
    const entry = undoing;
    if (!entry) return;
    const reason = undoReason.trim();
    if (!reason) {
      setUndoReasonMissing(true);
      return;
    }
    await voidFlight.run(async () => {
      if (await cancelEntry(entry, reason)) setUndoing(null);
    });
  }

  function openUndo(entry: FeedingRecordOut) {
    setUndoReason(t("feeding.void.defaultReason"));
    setUndoReasonMissing(false);
    setUndoing(entry);
  }

  function openCorrect(entry: FeedingRecordOut) {
    reset({
      bucket: entry.bucket as DispenseValues["bucket"],
      shift: entry.shift as DispenseValues["shift"],
      recipe_code: entry.recipe_code ?? "",
      qty_kg: entry.qty_kg,
      date: entry.date,
      acidifier_acknowledged: false,
    });
    setCorrecting(entry);
    setCorrectReason(t("feeding.void.defaultReason"));
    setCorrectReasonMissing(false);
    setOnlyCancel(false);
    clearOverPlan();
    setDispenseShortage(null);
    setDispenseOpen(true);
  }

  async function onCancelOnly(entry: FeedingRecordOut) {
    const reason = correctReason.trim();
    if (!reason) {
      setCorrectReasonMissing(true);
      return;
    }
    await dispenseFlight.run(async () => {
      if (await cancelEntry(entry, reason)) {
        // The entry is cancelled: no question about it is left to answer.
        clearOverPlan();
        setDispenseOpen(false);
      }
    });
  }

  async function onDispense(values: DispenseValues, overPlanConfirmed: boolean) {
    const entry = correcting;
    const reason = correctReason.trim();
    if (entry && !reason) {
      setCorrectReasonMissing(true);
      return;
    }
    const acknowledgementNeeded = needsAcidifierAck(values.bucket, values.recipe_code);
    if (acknowledgementNeeded && values.acidifier_acknowledged !== true) {
      setError("acidifier_acknowledged", {
        type: "required",
        message: acidifierAckText(
          saveAction(),
          enumLabel("bucket", values.bucket, language),
          t,
        ).required,
      });
      return;
    }
    const action = saveAction();
    // The question a Yes answers (null when this is a plain Record or Save).
    const confirmed = overPlanConfirmed ? overPlan : null;
    const fed = {
      bucket: values.bucket,
      shift: values.shift,
      recipe_code: values.recipe_code,
      qty_kg: values.qty_kg,
    };
    // Sent only when it applies: every other request body stays exactly
    // what it was before the field existed.
    const acknowledgement = acknowledgementNeeded ? { acidifier_acknowledged: true } : {};
    // One flight from the over-plan check to the answer (feeding-fu-04): the
    // check may fetch the plan again first, and a second press meanwhile
    // must neither ask twice nor post twice. Every way out of it is a
    // success, reportSaveFailure, or the farm fence after the request left.
    await dispenseFlight.run(async () => {
      // This press answers any question on screen.
      overPlanQuestionRef.current = null;
      const farmScope = captureFarmScope();
      const over = overPlanFor(values, await planForOverPlanCheck(values));
      if (!farmScope()) {
        // The farm changed, or the session ended, while the plan was fetched.
        // Nothing has been sent, and nothing is: the API client stamps a
        // request with the farm selected when it starts.
        reportSaveFailure(action, values, { type: "farmChanged" });
        return;
      }
      // A Yes holds for the entry it was asked about and the plan left then:
      // if more was recorded meanwhile, the question is asked again with it.
      if (over && !(confirmed && confirmed.key === over.key && confirmed.plan === over.plan)) {
        reportSaveFailure(action, values, { type: "overPlan", ...over });
        return;
      }
      setDispenseShortage(null);
      try {
        if (entry) {
          // Correct: cancel and replace in one request, for the entry's date.
          const result = await voidMutation.mutateAsync({
            recordId: entry.id,
            data: { reason, replacement: { ...fed, ...acknowledgement } },
          });
          if (!farmScope()) return;
          const body = result.status === 200 ? result.data : undefined;
          const restored =
            typeof body?.restored_kg === "number" ? body.restored_kg : entry.qty_kg;
          const recorded =
            typeof body?.replacement?.qty_kg === "number"
              ? body.replacement.qty_kg
              : quantizePersistedKg(values.qty_kg);
          toast.success(
            `${t("feeding.void.toast", { qty: formatPersistedKg(restored) })} ${dispensedToast(values, recorded)}`,
            { scope: entryScope(entry) },
          );
        } else {
          const result = await dispenseMutation.mutateAsync({
            data: { ...fed, date: values.date || null, ...acknowledgement },
          });
          if (!farmScope()) return;
          const stored =
            result.status === 201 && typeof result.data?.qty_kg === "number"
              ? result.data.qty_kg
              : quantizePersistedKg(values.qty_kg);
          toast.success(dispensedToast(values, stored), { scope: dispenseScope(values) });
        }
        clearOverPlan();
        invalidateFarmData(queryClient);
        setDispenseOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        if (isAcidifierRefusal(err)) {
          // The API knows this ration carries ammonium chloride for this
          // bucket: show the warning and the confirmation, and tag the ration.
          const refused = acidifierPairKey(values.bucket, values.recipe_code);
          setRefusedAcidifierPairs((pairs) => new Set(pairs).add(refused));
        }
        // frontend-02 (UI-017): short ready-mixed stock is said in the dialog,
        // with the mix's name and both kg, and a Mix feed link.
        const shortage =
          err instanceof ApiError && err.reason === "FEED_SHORTAGE"
            ? serverReasonMessage(t, { reason: err.reason, params: err.params, recipeLabel })
            : null;
        const server = mutationErrorMessage(err, t("common.somethingWentWrong"));
        reportSaveFailure(action, values, classifySaveError(err, server, shortage));
      }
    });
  }

  // The latest abandonOverPlanQuestion, for the unmount below: it must see
  // the question and the form as they are when the page is left.
  const abandonRef = useRef<() => void>(() => {});
  useEffect(() => {
    abandonRef.current = abandonOverPlanQuestion;
  });
  // A page left counts as a closed dialog: an answer that lands later toasts,
  // and a question left unanswered on it is reported.
  useEffect(
    () => () => {
      dispenseOpenRef.current = false;
      // The latest closure, read at unmount on purpose.
      abandonRef.current();
    },
    [],
  );

  if (query.isLoading || !payload) {
    // Loading and failure keep the header and the section tabs (UI-069): a
    // feeder whose plan fails can still reach Recipes and Inventory.
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("feeding.plan.title")}
          description={t("feeding.plan.description")}
        />
        <SectionNav tabs={FEEDING_TABS} active="plan" ariaLabelKey="feeding.nav.aria" />
        {query.isError ? (
          <ErrorState
            title={t("common.somethingWentWrong")}
            description={
              query.error instanceof ApiError
                ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
                : t("feeding.plan.loadFailed")
            }
            onRetry={() => void query.refetch()}
            retryLabel={t("feeding.plan.retry")}
          />
        ) : (
          <div role="status" aria-live="polite">
            <span className="sr-only">{t("feeding.plan.loading")}</span>
            <PageSkeleton cards={2} />
          </div>
        )}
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
  // feeding-fu-05: a pen whose ration feeds only quarantine amount-class lines
  // (no card of its own today) is edited from the card of the pen they are in.
  const cardBuckets = new Set(payload.lines.map((line) => line.bucket));
  const otherPenRationsByCard = new Map<string, BucketRation[]>();
  for (const ration of rationsByBucket.values()) {
    if (cardBuckets.has(ration.bucket)) continue;
    for (const pen of new Set(ration.lines.map((line) => line.bucket))) {
      otherPenRationsByCard.set(pen, [...(otherPenRationsByCard.get(pen) ?? []), ration]);
    }
  }
  // A bucket the farm fixed (or whose archived value awaits restore) but with
  // no animals on today's plan has no card above: list it on its own so its
  // ration can still be checked, reset or restored before animals arrive.
  const idleRations = (payload.ration_settings ?? [])
    .filter((row) => !rationsByBucket.has(row.bucket))
    .map(idleBucketRation)
    .filter((ration) => ration.fixedKg != null || ration.archivedKg != null);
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

  // The question's words, by what this save is (feeding-fu-04).
  const overPlanText = overPlanShown
    ? overPlanQuestion(saveAction(), overPlanShown.plan, overPlanShown.qty, t)
    : null;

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
                  acidifier_acknowledged: false,
                });
                setCorrecting(null);
                clearOverPlan();
                setDispenseShortage(null);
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
                      {canSetRations && ration?.editable && (
                        <div className="mt-2">
                          <BucketRationDialog ration={ration} />
                        </div>
                      )}
                      {canSetRations &&
                        (otherPenRationsByCard.get(bucketName) ?? [])
                          .filter((other) => other.editable)
                          .map((other) => (
                            <div key={other.bucket} className="mt-2">
                              <BucketRationDialog ration={other} showPen />
                            </div>
                          ))}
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
                    <RationBelowNeed line={line} canSetRations={canSetRations} t={t} />
                    <LatePregnantRest line={line} t={t} />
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
                      <RationBelowNeed line={line} canSetRations={canSetRations} t={t} />
                      <LatePregnantRest line={line} t={t} />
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
        {canSetRations && idleRations.length > 0 && (
          <section
            data-testid="ration-idle"
            aria-labelledby="ration-idle-title"
            className="mt-4 space-y-2"
          >
            <h3 id="ration-idle-title" className="text-sm font-medium">
              {t("feeding.ration.idleTitle")}
            </h3>
            <p className="text-xs text-muted-foreground">{t("feeding.ration.idleDescription")}</p>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {idleRations.map((ration) => (
                <div
                  key={ration.bucket}
                  data-testid={`ration-idle-${ration.bucket}`}
                  className="rounded-xl bg-card p-4 shadow-xs ring-1 ring-foreground/[0.07]"
                >
                  <span className="font-medium">
                    {enumLabel("bucket", ration.bucket, language)}
                  </span>
                  <p className="mt-1 text-sm tabular-nums">
                    {ration.fixedKg != null
                      ? t("feeding.ration.idleFixed", { kg: formatPersistedKg(ration.fixedKg) })
                      : t("feeding.ration.idleArchived", {
                          kg: formatPersistedKg(ration.archivedKg ?? 0),
                        })}
                    {ration.fixedKg != null && <RationFixedBadge t={t} />}
                  </p>
                  {/* The whole section renders only for feeding.rations. */}
                  <div className="mt-2">
                    <BucketRationDialog ration={ration} />
                  </div>
                </div>
              ))}
            </div>
          </section>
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
          })}{" "}
          {t("feeding.rotationNoteStepUp", {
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
                {canManage && (
                  <TableHead className="text-right">{t("feeding.log.col.actions")}</TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.records.map((r) => {
                const voided = r.voided_at != null;
                // The API's rule (ui-bug-04): the person who recorded an
                // entry undoes it on the farm day it is dated; feeding.rations
                // (the owner and the farm manager) corrects any entry. Both
                // need the crew right to record feeding.
                const canUndo =
                  canManage &&
                  !voided &&
                  user != null &&
                  r.created_by_id === user.id &&
                  r.date === today;
                const canCorrect = canManage && canSetRations && !voided;
                const struck = voided ? "line-through" : undefined;
                return (
                  <TableRow
                    key={r.id}
                    data-testid={`entry-${r.id}`}
                    data-voided={voided ? "true" : "false"}
                    className={voided ? "text-muted-foreground" : undefined}
                  >
                    <TableCell>
                      <span className={struck}>{enumLabel("shift", r.shift, language)}</span>
                    </TableCell>
                    <TableCell>
                      <span className={struck}>{enumLabel("bucket", r.bucket, language)}</span>
                    </TableCell>
                    <TableCell>
                      <span className={struck}>{r.recipe_code || "—"}</span>
                      {voided && (
                        <span data-testid={`entry-voided-${r.id}`} className="block text-xs">
                          {t("feeding.entry.voided", { reason: r.void_reason ?? "" })}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      <span className={struck}>{formatPersistedKg(r.qty_kg)}</span>
                    </TableCell>
                    {canManage && (
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-2">
                          {canUndo && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              data-testid={`entry-undo-${r.id}`}
                              // feeding-fu-04: a screen reader names the
                              // entry, not one "Undo" per row.
                              aria-label={`${t("feeding.entry.undo")}: ${entrySummary(r)}`}
                              disabled={voidFlight.pending || dispenseFlight.pending}
                              onClick={() => openUndo(r)}
                            >
                              {t("feeding.entry.undo")}
                            </Button>
                          )}
                          {canCorrect && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              data-testid={`entry-correct-${r.id}`}
                              aria-label={`${t("feeding.entry.correct")}: ${entrySummary(r)}`}
                              disabled={voidFlight.pending || dispenseFlight.pending}
                              onClick={() => openCorrect(r)}
                            >
                              {t("feeding.entry.correct")}
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    )}
                  </TableRow>
                );
              })}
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
              {history.records.map((record) => {
                const voided = record.voided_at != null;
                return (
                  <div
                    key={record.id}
                    data-voided={voided ? "true" : "false"}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-3 shadow-xs"
                  >
                    <div>
                      <p className="text-sm font-medium">{formatDate(record.date)}</p>
                      <p
                        className={`mt-0.5 text-xs text-muted-foreground${voided ? " line-through" : ""}`}
                      >
                        {enumLabel("shift", record.shift, language)} ·{" "}
                        {enumLabel("bucket", record.bucket, language)} ·{" "}
                        {record.recipe_code || "—"}
                      </p>
                      {voided && (
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          {t("feeding.entry.voided", { reason: record.void_reason ?? "" })}
                        </p>
                      )}
                    </div>
                    <span
                      className={`tabular-nums font-medium${voided ? " text-muted-foreground line-through" : ""}`}
                    >
                      {formatPersistedKg(record.qty_kg)} kg
                    </span>
                    {canCorrectHistory && !voided && (
                      <div className="flex w-full justify-end">
                        {historyCorrectButton(record, true)}
                      </div>
                    )}
                  </div>
                );
              })}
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
                  {canCorrectHistory && (
                    <TableHead className="text-right">{t("feeding.log.col.actions")}</TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {history.records.map((record) => {
                  const voided = record.voided_at != null;
                  const struck = voided ? "line-through" : undefined;
                  return (
                    <TableRow
                      key={record.id}
                      data-voided={voided ? "true" : "false"}
                      className={voided ? "text-muted-foreground" : undefined}
                    >
                      <TableCell>
                        <span className={struck}>{formatDate(record.date)}</span>
                      </TableCell>
                      <TableCell>
                        <span className={struck}>{enumLabel("shift", record.shift, language)}</span>
                      </TableCell>
                      <TableCell>
                        <span className={struck}>
                          {enumLabel("bucket", record.bucket, language)}
                        </span>
                      </TableCell>
                      <TableCell>
                        <span className={struck}>{record.recipe_code || "—"}</span>
                        {voided && (
                          <span className="block text-xs">
                            {t("feeding.entry.voided", { reason: record.void_reason ?? "" })}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        <span className={struck}>{formatPersistedKg(record.qty_kg)}</span>
                      </TableCell>
                      {canCorrectHistory && (
                        <TableCell className="text-right">
                          {!voided && historyCorrectButton(record, false)}
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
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

      <Dialog
        open={dispenseOpen}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            // Closed: an answer that lands from now on toasts, and a question
            // left unanswered is reported (feeding-fu-04).
            dispenseOpenRef.current = false;
            setDispenseShortage(null);
            abandonOverPlanQuestion();
          }
          setDispenseOpen(nextOpen);
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {correcting ? t("feeding.correct.title") : t("feeding.recordDispensing")}
            </DialogTitle>
            {correcting && (
              <DialogDescription>{t("feeding.correct.description")}</DialogDescription>
            )}
          </DialogHeader>
          <form
            onSubmit={(event) => {
              if (correcting && onlyCancel) {
                event.preventDefault();
                void onCancelOnly(correcting);
                return;
              }
              void handleSubmit((values) => onDispense(values, false))(event);
            }}
            className="space-y-4"
            noValidate
          >
            <fieldset disabled={isSubmitting || dispenseFlight.pending} className="contents">
            {correcting && (
              <div className="space-y-3" data-testid="correct-entry">
                <p className="text-sm font-medium" data-testid="correct-original">
                  {t("feeding.correct.original", { entry: entrySummary(correcting) })}
                </p>
                <div className="space-y-1.5">
                  <Label htmlFor="correct-reason">{t("feeding.void.reasonLabel")}</Label>
                  <Input
                    id="correct-reason"
                    value={correctReason}
                    maxLength={255}
                    aria-invalid={correctReasonMissing || undefined}
                    aria-describedby={correctReasonMissing ? "correct-reason-error" : undefined}
                    onChange={(event) => {
                      setCorrectReason(event.target.value);
                      if (event.target.value.trim()) setCorrectReasonMissing(false);
                    }}
                  />
                  {correctReasonMissing && (
                    <p id="correct-reason-error" role="alert" className="text-sm text-destructive">
                      {t("feeding.void.reasonRequired")}
                    </p>
                  )}
                </div>
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="correct-only-cancel"
                    data-testid="correct-only-cancel"
                    checked={onlyCancel}
                    onCheckedChange={(checked) => setOnlyCancel(checked === true)}
                  />
                  <Label htmlFor="correct-only-cancel" className="font-normal">
                    {t("feeding.correct.onlyCancel")}
                  </Label>
                </div>
              </div>
            )}
            {!(correcting && onlyCancel) && (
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
                    // An acknowledgement covers one bucket and ration only.
                    setValue("acidifier_acknowledged", false);
                    clearErrors("acidifier_acknowledged");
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
                  onValueChange={(v) => {
                    setValue("recipe_code", v, { shouldValidate: true });
                    setValue("acidifier_acknowledged", false);
                    clearErrors("acidifier_acknowledged");
                  }}
                  items={recipeItems}
                >
                  <SelectTrigger id="dispense-recipe" className="w-full">
                    <SelectValue placeholder={t("feeding.dispense.recipePlaceholder")} />
                  </SelectTrigger>
                  <SelectContent>
                    {orderedRecipeOptions.map(([code, name]) => (
                      <SelectItem
                        key={code}
                        value={code}
                        data-acidifier={acidifierForBucket(code) ? "true" : undefined}
                      >
                        {recipeOptionLabel(code, name)}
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
              {acidifierAckNeeded && (
                <div
                  role="alert"
                  data-testid="dispense-acidifier-warning"
                  data-tone="destructive"
                  className="space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm sm:col-span-2"
                >
                  <p className="flex gap-2 font-medium text-destructive">
                    <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                    <span>
                      {t("feeding.dispense.acidifierWarning", {
                        recipe: recipeOptions.get(wRecipeCode) ?? wRecipeCode,
                        bucket: enumLabel("bucket", wBucket, language),
                      })}
                    </span>
                  </p>
                  <div className="flex items-start gap-2">
                    <Controller
                      control={control}
                      name="acidifier_acknowledged"
                      render={({ field }) => (
                        <Checkbox
                          id="dispense-acidifier-ack"
                          data-testid="dispense-acidifier-ack"
                          checked={field.value === true}
                          required
                          aria-invalid={Boolean(errors.acidifier_acknowledged) || undefined}
                          aria-describedby={
                            errors.acidifier_acknowledged
                              ? "dispense-acidifier-ack-error"
                              : undefined
                          }
                          onCheckedChange={(checked) => {
                            field.onChange(checked === true);
                            if (checked === true) clearErrors("acidifier_acknowledged");
                          }}
                        />
                      )}
                    />
                    <Label htmlFor="dispense-acidifier-ack" className="font-normal">
                      {acidifierAckText(saveAction(), enumLabel("bucket", wBucket, language), t).label}
                    </Label>
                  </div>
                  {errors.acidifier_acknowledged && (
                    <p
                      id="dispense-acidifier-ack-error"
                      role="alert"
                      className="text-sm font-medium text-destructive"
                    >
                      {errors.acidifier_acknowledged.message}
                    </p>
                  )}
                </div>
              )}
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
                  // A correction is recorded for the cancelled entry's own date.
                  readOnly={correcting !== null}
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
            )}
            {overPlanShown && !(correcting && onlyCancel) && (
              <div
                role="alert"
                data-testid="dispense-over-plan"
                data-tone="warning"
                className="space-y-3 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                <p className="flex gap-2 font-medium">
                  <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  {/* {plan} is what the shift's plan still asks for; a correction
                   *  is asked to correct its entry, never to record (save-messages). */}
                  <span>{overPlanText?.text}</span>
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    size="sm"
                    data-testid="dispense-over-plan-confirm"
                    onClick={() => void handleSubmit((values) => onDispense(values, true))()}
                  >
                    {overPlanText?.yes}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      clearOverPlan();
                      document.getElementById("qty_kg")?.focus();
                    }}
                  >
                    {overPlanText?.change}
                  </Button>
                </div>
              </div>
            )}
            {dispenseShortage && !(correcting && onlyCancel) && (
              <div
                role="alert"
                data-testid="dispense-shortage"
                data-tone="destructive"
                className="space-y-2 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm"
              >
                <p className="flex gap-2 font-medium text-destructive">
                  <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  <span>{dispenseShortage}</span>
                </p>
                {canManage && (
                  <Link
                    href="/feeding/inventory"
                    data-testid="dispense-mix-feed"
                    className={buttonVariants({ variant: "outline", size: "sm" })}
                  >
                    {t("feeding.dispense.mixFeed")}
                  </Link>
                )}
              </div>
            )}
            <DialogFooter>
              <Button type="submit" disabled={isSubmitting || dispenseFlight.pending}>
                {isSubmitting || dispenseFlight.pending
                  ? correcting
                    ? t("feeding.saving")
                    : t("feeding.recording")
                  : correcting
                    ? onlyCancel
                      ? t("feeding.void.confirm")
                      : t("feeding.correct.submit")
                    : t("feeding.record")}
              </Button>
            </DialogFooter>
            </fieldset>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog
        open={undoing !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && !voidFlight.pending) setUndoing(null);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("feeding.void.title")}</DialogTitle>
            <DialogDescription data-testid="undo-entry">
              {undoing ? entrySummary(undoing) : null}
            </DialogDescription>
          </DialogHeader>
          <p className="text-sm">
            {t("feeding.void.description", {
              qty: formatPersistedKg(undoing?.qty_kg ?? 0),
            })}
          </p>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void confirmUndo();
            }}
            className="space-y-4"
            noValidate
          >
            <fieldset disabled={voidFlight.pending} className="contents">
              <div className="space-y-1.5">
                <Label htmlFor="undo-reason">{t("feeding.void.reasonLabel")}</Label>
                <Input
                  id="undo-reason"
                  value={undoReason}
                  maxLength={255}
                  aria-invalid={undoReasonMissing || undefined}
                  aria-describedby={undoReasonMissing ? "undo-reason-error" : undefined}
                  onChange={(event) => {
                    setUndoReason(event.target.value);
                    if (event.target.value.trim()) setUndoReasonMissing(false);
                  }}
                />
                {undoReasonMissing && (
                  <p id="undo-reason-error" role="alert" className="text-sm text-destructive">
                    {t("feeding.void.reasonRequired")}
                  </p>
                )}
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setUndoing(null)}>
                  {t("feeding.void.keep")}
                </Button>
                <Button type="submit" variant="destructive" data-testid="undo-confirm">
                  {voidFlight.pending ? t("feeding.void.cancelling") : t("feeding.void.confirm")}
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
