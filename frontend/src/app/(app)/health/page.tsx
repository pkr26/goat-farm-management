"use client";

/** Health event log + record-event dialog — parity with v1's health/list.html + health/new.html. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Hourglass, Pill, Plus, SearchX, Syringe } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import {
  Controller,
  useForm,
  useWatch,
  type FieldErrors,
  type FieldPath,
} from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  healthRoundProgressApiHealthRoundsTaskIdGet,
  medicineCheckApiHealthEventsMedicineCheckPost,
  vaccineDeferralCheckApiHealthEventsVaccineDeferralCheckPost,
  useMedicineRegisterApiHealthMedicinesGet,
  useDrenchGapCheckApiHealthEventsDrenchGapCheckGet,
  useEtRepeatCheckApiHealthEventsEtRepeatCheckGet,
  useGetTaskApiTasksTaskIdGet,
  useHealthAnimalOptionsApiHealthAnimalsGet,
  useListEventsApiHealthEventsGet,
  useListTasksApiTasksGet,
  usePreviewBulkEventTargetsApiHealthEventsPreviewPost,
  useRecordEventApiHealthEventsPost,
  useScheduleTemplatesApiHealthScheduleTemplatesGet,
} from "@/api/generated/endpoints";
import {
  HealthEventInBucket,
  HealthEventInRoute,
  HealthEventInType,
  type AlreadyDosedOut,
  type BatchDutyNotListedOut,
  type DrenchGapCheckApiHealthEventsDrenchGapCheckGetParams,
  type EarlyRepeatOut,
  type EtRepeatCheckApiHealthEventsEtRepeatCheckGetParams,
  type HealthBulkTargetIn,
  type HealthBulkTargetPreviewOut,
  type HealthEventIn,
  type HealthEventOut,
  type HealthRepeatCheckIn,
  type ListTasksApiTasksGetParams,
  type MedicineCheckIn,
  type ScheduleTemplateOut,
  type TaskOut,
  type VaccineDeferralCheckIn,
  type VaccineReviewIn,
} from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import {
  alsoAskedByText,
  HealthRoundProgress,
  pregnancyNoteText,
} from "@/components/health-round-progress";
import { EmptyState } from "@/components/empty-state";
import { HealthEventVoidDialog } from "@/components/health-event-void-dialog";
import { MedicinePanel, medicineBlocking } from "@/components/medicine-panel";
import { MedicineProductPicker } from "@/components/medicine-product-picker";
import {
  drenchGapAnimalText,
  drenchGapRowText,
  WORM_CHECK_ROUND_KEYS,
  WormCheckGuide,
} from "@/components/worm-check-guide";
import {
  HealthAnimalPicker,
  HealthPurchaseBatchPicker,
} from "@/components/health-target-pickers";
import { enumLabel } from "@/lib/enum-labels";
import { translate, useLanguage, useT, type Language, type MessageKey, type TFn } from "@/lib/i18n";
import { programmeNote } from "@/lib/programme-notes";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";
import { nextDueAuthorityLabel } from "@/lib/next-due-authority";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PaginationControls } from "@/components/pagination-controls";
import {
  CardSkeleton,
  InlineLoading,
  PageSkeleton,
  TableSkeleton,
} from "@/components/skeletons";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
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
import {
  ApiError,
  applyApiValidationToForm,
  } from "@/lib/api-client";
import { addDays, daysBetween, farmToday, formatDate, formatMoney } from "@/lib/format";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { isPersistableNonnegativeMoney } from "@/lib/persisted-numbers";
import { permittedAppPath, withReturnTo } from "@/lib/permission-navigation";
import {
  BULK_BUCKET_SCOPE_CAP_DETAIL,
  GIVEN_BEFORE_PURCHASE_DATE_DETAIL,
  HEALTH_BEFORE_PURCHASE_PATTERN,
  isEtRepeatRefusal,
  mapServerError,
  NEXT_DUE_SHORT_GAP_DETAIL,
  NO_ANIMALS_MATCH_DETAIL,
} from "@/lib/server-error-phrases";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { deferralLine, deferralsByAnimal } from "@/lib/vaccine-deferrals";
import { FitnessMarkPanel } from "@/components/fitness-mark-panel";
import { VaccinationGuide } from "@/components/vaccination-guide";
import { canVoidHealthEvent, useHealthVoidViewer } from "@/lib/health-void";
import { useSingleFlight } from "@/lib/use-single-flight";
import { MAX_PAGE_OFFSET, useUrlState } from "@/lib/use-url-state";
import {
  ANTI_COCCIDIAL_PROGRAMME,
  MEDICINE_CHECK_TYPES,
  NO_MEDICINE_CHOICES,
  NO_REMEMBERED_CHECK,
  committedMedicineChoices,
  currentMedicineChoices,
  doseDayState,
  fromView,
  isLinkedBatchDuty,
  medicineRequestFields,
  medicineRuleKey,
  noMedicineOffered,
  omissionsAllowed,
  productKindFor,
  programmeClassesFor,
  programmeGiverIds,
  rememberCheck,
  rememberedFor,
  stampMedicineChoices,
  substanceList,
  writtenAnimalIds,
  type MedicineChoices,
  type MedicineQuestion,
  type RememberedCheck,
} from "@/lib/medicines";

import {
  COMBINED_ET_TT_COMPONENTS,
  QUARANTINE_BOOSTER_STEP_KEYS,
  QUARANTINE_DRENCH_STEP_KEYS,
  QUARANTINE_PARTIAL_ET_TT_KEYS,
  TARGET_AS_ENTERED_PREFIX,
  combinedDutyComponents,
  componentSlug,
  isCombinedProductDuty,
  KID_EARLY_ET_KEY,
  taskPrefill,
} from "./task-prefill";

const EVENT_TYPES = Object.values(HealthEventInType);
const BUCKETS = Object.values(HealthEventInBucket);
/** Bounded administration-route vocabulary (AdministrationRoute): the wire
 * accepts only these canonical upper-case codes now. */
const ROUTES = Object.values(HealthEventInRoute);
const MAX_HEALTH_EVENT_COST = 1_000_000_000;
const MAX_HEALTH_EVENT_NOTES = 4_000;
/** Mirrors backend/app/models/constants.py. An immutable event with a
 * mistyped withdrawal year must not hold an animal out of sale indefinitely. */
import { MAX_WITHDRAWAL_DAYS as MAX_WITHDRAWAL_DAYS_CAP } from "@/lib/backend-caps";
const MAX_WITHDRAWAL_DAYS = MAX_WITHDRAWAL_DAYS_CAP;
/** Sentinel for "no selection" in optional selects (empty string is not a valid item value). */
const NONE = "none";
/** value → label map for the root `items` prop: without it, Base UI's
 * Select.Value renders the raw value in the closed trigger. The labels
 * resolve through the enum map in the active language — the raw codes used
 * to render verbatim here and in the option list. */
const routeItems = (language: "en" | "te"): Record<string, string> => ({
  [NONE]: "—",
  ...Object.fromEntries(ROUTES.map((r) => [r, enumLabel("adminRoute", r, language)])),
});
/** value → label map for the event-type select, in the active language. */
const eventTypeItems = (language: "en" | "te"): Record<string, string> =>
  Object.fromEntries(EVENT_TYPES.map((t) => [t, enumLabel("eventType", t, language)]));


/** Canonicalise URL/select ids without JavaScript's permissive Number()
 * syntax (for example, "1e2" must never silently target record 100). */
function positiveIdString(raw: string | null | undefined): string | null {
  if (!raw || !/^\d+$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? String(parsed) : null;
}

/** Next-due date cell: destructive tint when overdue, warning tint when due
 *  within a week. Comparisons use the active farm's calendar day. */
function NextDue({ date }: { date: string }) {
  const overdue = date < farmToday();
  const dueSoon = !overdue && date <= addDays(farmToday(), 7);
  if (!overdue && !dueSoon) return <>{formatDate(date)}</>;
  return (
    <Badge variant={overdue ? "destructive" : "warning"}>
      <CalendarClock aria-hidden="true" className="size-3" />
      {formatDate(date)}
    </Badge>
  );
}

/** Animal/target label for one event row — shared by the desktop table cell
 *  and the mobile card so the two never drift. */
function EventAnimalLabel({
  event,
  canViewAnimals,
}: {
  event: HealthEventOut;
  canViewAnimals: boolean;
}) {
  const t = useT();
  if (event.animal_tag && canViewAnimals) {
    return (
      <Link
        href={withReturnTo(`/animals/${event.animal_id}`, "/health")}
        className="text-primary underline"
      >
        {event.animal_tag}
      </Link>
    );
  }
  if (event.animal_tag) return <>{event.animal_tag}</>;
  // Batch/bucket fragments resolve through the catalog, not hardcoded English.
  if (event.purchase_batch_id)
    return <>{t("health.log.batchTarget", { id: event.purchase_batch_id })}</>;
  if (event.animal_id !== null) return <>#{event.animal_id}</>;
  // Animal-scoped rows keep #id; reaching this branch with every id null
  // means the event targeted a whole bucket.
  return <span className="text-muted-foreground">{t("health.log.bucketWide")}</span>;
}

/** health-06: a record's notes for the log, with the server's "Target as
 *  entered: …" line (the disease target it could not read, kept when the
 *  record took its duty's canonical target) in the reader's language. */
function eventNotesText(notes: string, t: TFn): string {
  return notes
    .split("\n")
    .map((line) =>
      line.startsWith(TARGET_AS_ENTERED_PREFIX)
        ? t("health.log.targetAsEntered", { text: line.slice(TARGET_AS_ENTERED_PREFIX.length) })
        : line,
    )
    .join("\n");
}

/** health-06: every vaccine of a combined duty is ticked as given. */
function everyComponentTicked(
  components: readonly string[],
  ticked: readonly string[] | undefined,
): boolean {
  return components.every((name) => (ticked ?? []).includes(name));
}

/** quarantine-v2 (H06-PARTIAL, R24): a quarantine ET + TT step takes a record
 *  of either vaccine alone; at least one is ticked. */
function componentsTickedEnough(
  components: readonly string[],
  ticked: readonly string[] | undefined,
  partialAllowed: boolean,
): boolean {
  return partialAllowed
    ? components.some((name) => (ticked ?? []).includes(name))
    : everyComponentTicked(components, ticked);
}

/** quarantine-v2: the linked duty's key, when it is one of these keys. */
function linkedKeyIn(
  task: { title_key?: string | null } | undefined,
  keys: ReadonlySet<string>,
): boolean {
  return task?.title_key != null && keys.has(task.title_key);
}

/** The record's target as plain text (the void dialog names it, hfu-09). */
function eventTargetText(event: HealthEventOut, t: TFn): string {
  if (event.animal_tag) return event.animal_tag;
  if (event.purchase_batch_id) return t("health.log.batchTarget", { id: event.purchase_batch_id });
  if (event.animal_id !== null) return `#${event.animal_id}`;
  return t("health.log.bucketWide");
}

/** Builds the exported schema used for direct testing: native date inputs
 * sanitize malformed values in the browser, so several guard branches are
 * unreachable through the UI alone. The messages resolve through the i18n
 * catalog, so the factory takes the caller's `t`; the exported `eventSchema`
 * below is the English instance the mounted page replaces with the active
 * language's. */
function buildEventSchema(t: TFn) {
  return z
  .object({
    scope: z.enum(["animal", "bucket", "batch"]),
    animal_id: z.string().optional(),
    bucket: z.string().optional(),
    purchase_batch_id: z.string().optional(),
    date: z.string().optional(),
    // breeding-04 (UI-024): "" until chosen. A health record cannot be
    // edited, so only a linked duty may pre-select the type (applyTask).
    type: z.enum([
      "",
      "VACCINE",
      "DEWORMING",
      "TREATMENT",
      "FOOTBATH",
      "VITAMIN",
      "EXAM",
      "FECAL_EXAM",
    ]),
    product_name: z.string().max(120).optional(),
    disease_target: z.string().max(120).optional(),
    dose: z.string().max(60).optional(),
    route: z.enum([NONE, ...ROUTES] as [string, ...string[]]).optional(),
    vet_name: z.string().max(120).optional(),
    cost: z
      .string()
      .refine(
        (s) => s === "" || (Number.isFinite(Number(s)) && Number(s) >= 0),
        t("health.validation.costNonnegative"),
      )
      .refine(
        (s) => s === "" || isPersistableNonnegativeMoney(Number(s)),
        t("health.validation.moneyMin"),
      )
      .refine(
        (s) => s === "" || Number(s) <= MAX_HEALTH_EVENT_COST,
        t("health.validation.costTooLarge"),
      )
      .optional(),
    next_due_date: z.string().optional(),
    schedule_template_name: z.string().max(120).optional(),
    next_due_authority: z.string().max(120).optional(),
    product_lot: z.string().max(120).optional(),
    product_manufactured_on: z.string().optional(),
    product_expires_on: z.string().optional(),
    vaccine_valid_until: z.string().optional(),
    certificate_number: z.string().max(120).optional(),
    official_tag_number: z.string().max(80).optional(),
    administered_by: z.string().max(120).optional(),
    withdrawal_until: z.string().optional(),
    suspected_scheduled_disease: z.boolean(),
    // hfu-10: an unlinked pen review also lists the animals already recorded
    // with this product that day (a real second dose the same day).
    include_same_day_repeats: z.boolean().optional(),
    // hfu-16: a dose the seller gave before the animal was bought.
    given_before_purchase: z.boolean().optional(),
    // quarantine-v2 (R9 (3)): the seller's vaccination card was seen.
    seller_card_seen: z.boolean().optional(),
    authority_notified_at: z.string().optional(),
    isolation_started_at: z.string().optional(),
    notes: z
      .string()
      .max(MAX_HEALTH_EVENT_NOTES, t("health.validation.notesTooLong", { max: MAX_HEALTH_EVENT_NOTES }))
      .optional(),
    task_id: z.string().optional(),
    // health-06: the vaccines of a combined ET + Tetanus duty the operator
    // ticked as given (programme names); sent as schedule_components.
    schedule_components: z.array(z.string()).optional(),
  })
  .superRefine((v, ctx) => {
    // A blank event date has a defined API meaning: the active farm's today.
    // Validate every dependent date against that effective value rather than
    // letting blank-date submissions pass here and fail at the endpoint.
    const eventDate = v.date || farmToday();
    if (v.type === "") {
      ctx.addIssue({ code: "custom", path: ["type"], message: t("health.form.typeRequired") });
    }
    if (v.scope === "animal" && positiveIdString(v.animal_id) === null) {
      ctx.addIssue({ code: "custom", path: ["animal_id"], message: t("health.validation.pickAnimal") });
    }
    if (v.scope === "bucket" && !v.bucket) {
      ctx.addIssue({ code: "custom", path: ["bucket"], message: t("health.validation.pickBucket") });
    }
    if (v.scope === "batch" && positiveIdString(v.purchase_batch_id) === null) {
      ctx.addIssue({ code: "custom", path: ["purchase_batch_id"], message: t("health.validation.pickBatch") });
    }
    if (v.task_id && v.task_id !== NONE && positiveIdString(v.task_id) === null) {
      ctx.addIssue({ code: "custom", path: ["task_id"], message: t("health.validation.pickDuty") });
    }
    if (v.date && v.date > farmToday()) {
      ctx.addIssue({ code: "custom", path: ["date"], message: t("health.validation.dateFuture") });
    }
    if (v.next_due_date) {
      if (v.next_due_date <= eventDate) {
        ctx.addIssue({
          code: "custom",
          path: ["next_due_date"],
          message: t("health.validation.nextDueAfterEvent"),
        });
      }
      if (!v.schedule_template_name?.trim()) {
        ctx.addIssue({
          code: "custom",
          path: ["schedule_template_name"],
          message: t("health.validation.nameSchedule"),
        });
      }
      if (!v.next_due_authority?.trim()) {
        ctx.addIssue({
          code: "custom",
          path: ["next_due_authority"],
          message: t("health.validation.recordAuthority"),
        });
      }
    }
    if (v.product_manufactured_on && v.product_manufactured_on > farmToday()) {
      ctx.addIssue({
        code: "custom",
        path: ["product_manufactured_on"],
        message: t("health.validation.manufactureFuture"),
      });
    }
    if (v.product_manufactured_on && v.product_manufactured_on > eventDate) {
      ctx.addIssue({
        code: "custom",
        path: ["product_manufactured_on"],
        message: t("health.validation.manufactureAfterEvent"),
      });
    }
    if (
      v.product_manufactured_on &&
      v.product_expires_on &&
      v.product_expires_on < v.product_manufactured_on
    ) {
      ctx.addIssue({
        code: "custom",
        path: ["product_expires_on"],
        message: t("health.validation.expiryBeforeManufacture"),
      });
    }
    if (v.product_expires_on && v.product_expires_on < eventDate) {
      ctx.addIssue({
        code: "custom",
        path: ["product_expires_on"],
        message: t("health.validation.productExpired"),
      });
    }
    if (v.vaccine_valid_until && v.vaccine_valid_until < eventDate) {
      ctx.addIssue({
        code: "custom",
        path: ["vaccine_valid_until"],
        message: t("health.validation.validityBeforeEvent"),
      });
    }
    if (
      v.vaccine_valid_until &&
      v.product_expires_on &&
      v.vaccine_valid_until > v.product_expires_on
    ) {
      ctx.addIssue({
        code: "custom",
        path: ["vaccine_valid_until"],
        message: t("health.validation.validityBeyondExpiry"),
      });
    }
    if (v.withdrawal_until) {
      if (v.withdrawal_until < eventDate) {
        ctx.addIssue({
          code: "custom",
          path: ["withdrawal_until"],
          message: t("health.validation.withdrawalBeforeEvent"),
        });
      } else if (v.withdrawal_until > addDays(eventDate, MAX_WITHDRAWAL_DAYS)) {
        ctx.addIssue({
          code: "custom",
          path: ["withdrawal_until"],
          message: t("health.validation.withdrawalTooLong", { days: MAX_WITHDRAWAL_DAYS }),
        });
      }
    }
    if (v.suspected_scheduled_disease && !v.disease_target?.trim()) {
      ctx.addIssue({
        code: "custom",
        path: ["disease_target"],
        message: t("health.validation.nameDisease"),
      });
    }
    // hfu-16: the server takes a seller's dose only without the farm's own
    // records (an expense, a disease report): say so on the box instead of
    // sending a guaranteed 422. health-fu-04: the seller's card may carry a
    // withdrawal date, and the record keeps it (it holds the sale). The tick
    // is cleared whenever the box is not offered, so a ticked box is shown.
    if (
      v.given_before_purchase === true &&
      beforePurchaseApplies(v) &&
      ((v.cost ?? "").trim() !== "" || v.suspected_scheduled_disease)
    ) {
      ctx.addIssue({
        code: "custom",
        path: ["given_before_purchase"],
        message: t("health.validation.beforePurchaseOnlyDose"),
      });
    }
    for (const field of ["authority_notified_at", "isolation_started_at"] as const) {
      if (v[field] && v[field] > farmToday()) {
        ctx.addIssue({ code: "custom", path: [field], message: t("health.validation.dateFuture") });
      }
    }
  });
}

/** English instance kept for direct schema-level tests and for the 422 field
 *  mapper's key list (language-independent). The mounted page resolves the
 *  active language through buildEventSchema(t). */
export const eventSchema = buildEventSchema((key, vars) => translate("en", key, vars));
type EventValues = z.infer<typeof eventSchema>;

/** Every field rendered inside the collapsed "Advanced traceability &
 * compliance" `<details>`. A visible field can make one of these mandatory
 * (setting next_due_date requires schedule_template_name and
 * next_due_authority), so a submit can fail purely on errors the closed
 * section hides — and react-hook-form cannot focus an input the browser is
 * not rendering, leaving the form silently stuck. The invalid-submit handler
 * forces the section open whenever one of these fields carries an error. */
const ADVANCED_COMPLIANCE_FIELDS = [
  "schedule_template_name",
  "next_due_authority",
  "product_lot",
  "administered_by",
  "product_manufactured_on",
  "product_expires_on",
  "vaccine_valid_until",
  "withdrawal_until",
  "certificate_number",
  "official_tag_number",
  "authority_notified_at",
  "isolation_started_at",
] as const satisfies readonly (keyof EventValues)[];

/** Rebuilt on every reset: a bare reset() restores react-hook-form's
 * mount-time snapshot, which dates events to the day the tab was opened. */
function eventDefaults(): EventValues {
  return {
    scope: "animal",
    animal_id: "",
    bucket: "",
    purchase_batch_id: "",
    date: farmToday(),
    // breeding-04 (UI-024): no default type; a linked duty may choose one.
    type: "",
    product_name: "",
    disease_target: "",
    dose: "",
    route: NONE,
    vet_name: "",
    cost: "",
    next_due_date: "",
    schedule_template_name: "",
    next_due_authority: "",
    product_lot: "",
    product_manufactured_on: "",
    product_expires_on: "",
    vaccine_valid_until: "",
    certificate_number: "",
    official_tag_number: "",
    administered_by: "",
    withdrawal_until: "",
    suspected_scheduled_disease: false,
    include_same_day_repeats: false,
    given_before_purchase: false,
    seller_card_seen: false,
    authority_notified_at: "",
    isolation_started_at: "",
    notes: "",
    task_id: NONE,
    schedule_components: [],
  };
}

/** The record dialog's registered field names — the 422 mapper maps loc
 * tails against these and falls through anything else to the banner. */
const EVENT_FORM_FIELDS: readonly string[] = Object.keys(eventDefaults());

/** True when the field still holds exactly the prefilled hint (the operator
 *  did not edit it), so reverting the prefill may clear it. */
function holdsPrefill(current: string | undefined, prefilled: string | undefined): boolean {
  return prefilled !== undefined && (current ?? "") === prefilled;
}

/** hfu-10: the event an unlinked pen review is for. */
interface PenRepeatReview {
  type: Exclude<EventValues["type"], "">;
  /** The event date the review checked (the form's, or the farm's today). */
  date: string;
  /** The product name, trimmed (medicine-register: the picked products'
   *  names, for the note). */
  product: string;
  /** medicine-register: the registered products picked, sorted; the review
   *  then tracks the set by their canonical name. */
  productIds?: readonly number[];
  /** Also list the animals already recorded with it that day. */
  include: boolean;
}

/** hfu-10: a whole-bucket event with no linked duty and a product name is
 *  reviewed and recorded in sets of at most 250 animals: the review names the
 *  type, date and product, and the animals already recorded with that
 *  product that day drop out of the next review. Null for any other event
 *  (a herd round's own coverage, a batch's exact quarantine set). */
function penRepeatReview(
  values: Pick<EventValues, "scope" | "task_id" | "type" | "date" | "product_name">,
  include: boolean,
  picked: readonly { id: number; name: string }[] = [],
): PenRepeatReview | null {
  if (values.scope !== "bucket") return null;
  if (values.task_id && values.task_id !== NONE) return null;
  // No type chosen yet (breeding-04): nothing to review against.
  if (values.type === "") return null;
  if (picked.length > 0) {
    const ids = picked.map((product) => product.id).sort((a, b) => a - b);
    const product = [...picked]
      .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || a.id - b.id)
      .map((item) => item.name)
      .join(" + ");
    return { type: values.type, date: values.date || farmToday(), product, productIds: ids, include };
  }
  const product = (values.product_name ?? "").trim();
  if (!product) return null;
  return { type: values.type, date: values.date || farmToday(), product, include };
}

function samePenRepeatReview(a: PenRepeatReview | null, b: PenRepeatReview | null): boolean {
  if (a === null || b === null) return a === b;
  return (
    a.type === b.type && a.date === b.date && a.product === b.product && a.include === b.include &&
    (a.productIds ?? []).join(",") === (b.productIds ?? []).join(",")
  );
}

/** The derivation an older server's review implied (it sends no
 *  closes_without_dose): hfu-17, every animal of the batch already had the
 *  duty's vaccine; herd-round-deferrals-and-spacing (R14), every goat left is
 *  deferred; quarantine-v2, the step's list leaves the goats out. */
function legacyClosesWithoutDose(preview: HealthBulkTargetPreviewOut): boolean {
  return (
    preview.target_animal_ids.length === 0
    && ((preview.already_dosed ?? []).some((dose) => dose.left_out)
      || (preview.scope === "batch" && preview.task_id != null
        && ((preview.deferred ?? []).length > 0 || (preview.not_listed ?? []).length > 0)))
  );
}

/** quarantine-v2 round A, repair 1 (INV2): a linked batch step's review whose
 *  empty set closes it with no dose. The server's one predicate decides
 *  (closes_without_dose: nobody left on the step's list once deferred goats
 *  are out, some goat left out, on or after its due date); an older server
 *  that sends none falls back to the derivation it implied. Confirming it
 *  sends the empty set, which closes the duty without a new record. */
function closesDutyWithoutDose(preview: HealthBulkTargetPreviewOut): boolean {
  if (typeof preview.closes_without_dose === "boolean") return preview.closes_without_dose;
  return legacyClosesWithoutDose(preview);
}

/** The toast after an empty close: every goat left out already had the dose,
 *  some were deferred (owed later), or nobody on the list needed it today. */
function dutyClosedToastKey(preview: HealthBulkTargetPreviewOut): MessageKey {
  if ((preview.deferred ?? []).length > 0) return "health.toast.dutyClosedDeferred";
  const notListed = preview.not_listed ?? [];
  const legacyDosed = (preview.already_dosed ?? []).some((dose) => dose.left_out);
  if (
    (notListed.length > 0 && notListed.every((row) => row.reason === "ALREADY_DOSED"))
    || (notListed.length === 0 && legacyDosed)
  ) {
    return "health.toast.dutyClosedAlreadyDosed";
  }
  return "health.toast.dutyClosedNobodyDue";
}

/** quarantine-v2 (I3): why a quarantine step's list leaves a goat of its
 *  batch out, in the worker's language. A reason this client does not know
 *  reads as the generic line. */
function notListedText(row: BatchDutyNotListedOut, t: TFn, language: Language): string {
  const component = row.component ? programmeLabel(row.component, language) : "";
  const date = row.date ? formatDate(row.date, language) : "";
  switch (row.reason) {
    case "BELOW_AGE":
      return t("health.review.notListedBelowAge", { tag: row.animal_tag, component, date });
    case "NOT_APPLICABLE":
      return t("health.review.notListedNotApplicable", { tag: row.animal_tag, component, date });
    case "BELOW_DRENCH_AGE":
      return t("health.review.notListedBelowDrenchAge", { tag: row.animal_tag, date });
    case "FULL_COMBINATION":
      return t("health.review.notListedFullDrench", { tag: row.animal_tag, date });
    case "BOOSTER_NOT_DUE":
      return row.date
        ? t("health.review.notListedBoosterNotDue", { tag: row.animal_tag, component, date })
        : t("health.review.notListedNoFirstDose", { tag: row.animal_tag, component });
    case "COURSE_COMPLETE":
      return t("health.review.notListedCourseComplete", { tag: row.animal_tag, component, date });
    // Round B, repair 5: a re-drench within 14 days of her first four drugs, and
    // the fluke drench given only to be safe, for a male kept for Bakrid.
    case "FIRST_DRENCH_RECENT":
      return t("health.review.notListedFirstDrenchRecent", { tag: row.animal_tag, date });
    case "BAKRID_HOLD":
      return t("health.review.notListedBakridHold", { tag: row.animal_tag });
    default:
      return t("health.review.notListedOther", { tag: row.animal_tag });
  }
}

/** A kept goat's earlier dose (hfu-17's shape): quarantine-v2 an earlier
 *  drench since arrival (with its product), or on a booster step a dose of
 *  her course from another list; otherwise hfu-17's ET on an ET + TT step. */
function markedDoseText(dose: AlreadyDosedOut, boosterStep: boolean, t: TFn, language: Language): string {
  const date = formatDate(dose.date, language);
  if (dose.component === "Deworming") {
    return dose.product_name
      ? t("health.review.drenchMarkedProduct", { tag: dose.animal_tag, product: dose.product_name, date })
      : t("health.review.drenchMarked", { tag: dose.animal_tag, date });
  }
  if (boosterStep) {
    return t("health.review.boosterMarked", {
      tag: dose.animal_tag,
      component: programmeLabel(dose.component, language),
      date,
    });
  }
  return t("health.form.alreadyDosedMarked", {
    tag: dose.animal_tag,
    component: programmeLabel(dose.component, language),
    date,
  });
}

/** health-fu-03: the seeded pre-kidding ET + TT programme (backend
 *  services/health.py PRE_KIDDING_ET_TEMPLATE). A batch ET + Tetanus review
 *  marks a doe that already had it ("Had pre-kidding ET + TT on …"). */
const PRE_KIDDING_ET_TEMPLATE = "ET + TT pre-kidding";

/** health-fu-03: how long a one-animal vaccine record's typed fields settle
 *  before the form asks the server whether it would be a second ET dose
 *  within 14 days (GET /api/health/events/et-repeat-check). */
const ET_CHECK_SETTLE_MS = 300;

/** health-fu-03: the answer to "a second ET dose within 14 days": the vet
 *  ordered another (et_repeat_acknowledged), or it was already given without
 *  the vet's order (et_repeat_already_given: saved, and the vet gets a check
 *  duty). */
type EtRepeatAnswer = "ordered" | "given";

/** quarantine-v2 round B, repair 5 (S6): the server's refusal of a tick, mange
 *  or tick-fever treatment too soon after the last (RECENT_DOSE): the record it
 *  was about, who, when, and the next good day. */
interface EarlyRefusal {
  key: string;
  rows: readonly { tags: string; last: string; next: string }[];
}

/** The refusal's aligned lists (RECENT_DOSE: tags, last, next) as rows; empty
 *  when they do not line up. */
function earlyRefusalRows(params: Record<string, unknown> | null | undefined): EarlyRefusal["rows"] {
  const texts = (value: unknown): string[] =>
    Array.isArray(value) && value.every((item) => typeof item === "string") ? (value as string[]) : [];
  const [tags, last, next] = [texts(params?.tags), texts(params?.last), texts(params?.next)];
  if (tags.length !== last.length || tags.length !== next.length) return [];
  return tags.map((tag, index) => ({ tags: tag, last: last[index], next: next[index] }));
}

/** Repair 6: the day a goat was left out of the treatment before this one. */
function leftOutDay(on: string | null | undefined, language: Language): string {
  return on ? formatDate(on, language) : "—";
}

/** Repair 5 (S6): who had the same kind of treatment within 14 days, when, and
 *  the next good day; the vet may still order it (the tick). */
function EarlyRepeatQuestion({
  rows,
  refused,
  acknowledged,
  onAcknowledge,
}: {
  rows: readonly EarlyRepeatOut[];
  refused: EarlyRefusal | null;
  /** null: the tick is on the question above. */
  acknowledged: boolean | null;
  onAcknowledge: (checked: boolean) => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const asked =
    rows.length > 0
      ? rows.map((row) => ({ tags: row.animal_tag, last: row.last_on, next: row.next_on }))
      : (refused?.rows ?? []);
  return (
    <div
      data-testid="health-early-repeat"
      data-tone="destructive"
      className="space-y-2 rounded-lg border border-destructive/40 p-3 text-sm"
    >
      <div role="alert" id="early-repeat-warning" className="space-y-1 font-medium text-destructive">
        <p>{t("health.form.earlyRepeatTitle")}</p>
        {asked.map((row) => (
          <p key={`${row.tags}-${row.last}`}>
            {t("health.form.earlyRepeatRow", {
              tags: row.tags,
              last: formatDate(row.last, language),
              next: formatDate(row.next, language),
            })}
          </p>
        ))}
      </div>
      {acknowledged === null ? null : (
        <div className="flex items-start gap-2">
          <Checkbox
            id="early_repeat_acknowledged"
            data-testid="health-early-repeat-ack"
            checked={acknowledged}
            aria-describedby="early-repeat-warning"
            onCheckedChange={(checked) => onAcknowledge(checked === true)}
          />
          <Label htmlFor="early_repeat_acknowledged" className="font-normal">
            {t("health.form.recentDoseAck")}
          </Label>
        </div>
      )}
    </div>
  );
}

/** The record a repeat was confirmed for: another goat, day or medicine asks
 *  again. */
function earlyRepeatKey(
  values: Pick<EventValues, "scope" | "animal_id" | "bucket" | "purchase_batch_id" | "task_id" | "type" | "date" | "product_name">,
  picks: readonly number[],
): string {
  return JSON.stringify([
    values.scope,
    values.scope === "animal" ? values.animal_id : values.scope === "bucket" ? values.bucket : values.purchase_batch_id,
    values.task_id ?? "",
    values.type,
    values.date || farmToday(),
    values.product_name?.trim() ?? "",
    [...picks].sort((a, b) => a - b),
  ]);
}

/** health-fu-03: the record an ET-repeat confirmation is about, once the
 *  server refused it (a second ET dose within 14 days, without the vet's
 *  tick): its scope and target, duty, date (the form's, or the farm's
 *  today), programme, target and product. Null for anything but a vaccine.
 *  A tick given for one record never carries over to another. */
function etRepeatKey(
  values: Pick<
    EventValues,
    | "scope"
    | "animal_id"
    | "bucket"
    | "purchase_batch_id"
    | "task_id"
    | "type"
    | "date"
    | "schedule_template_name"
    | "disease_target"
    | "product_name"
  >,
  /** medicine-register: the vaccines picked from the farm's list. */
  picks: readonly number[] = [],
): string | null {
  if (values.type !== "VACCINE") return null;
  const target =
    values.scope === "animal"
      ? values.animal_id
      : values.scope === "bucket"
        ? values.bucket
        : values.purchase_batch_id;
  return [
    values.scope,
    target ?? "",
    values.task_id && values.task_id !== NONE ? values.task_id : "",
    values.date || farmToday(),
    (values.schedule_template_name ?? "").trim(),
    (values.disease_target ?? "").trim(),
    (values.product_name ?? "").trim(),
    [...picks].sort((a, b) => a - b).join(","),
  ].join("|");
}

/** hfu-16: the record route's least next-due confirmation threshold, for a
 *  programme list that predates next_due_short_gap_days. */
const NEXT_DUE_SHORT_GAP_FLOOR_DAYS = 14;

/** The fields that say whom a next-due confirmation is about. */
type NextDueFields = Pick<
  EventValues,
  | "scope"
  | "animal_id"
  | "bucket"
  | "purchase_batch_id"
  | "type"
  | "date"
  | "next_due_date"
  | "schedule_template_name"
>;

/** hfu-16: the record a next-due confirmation is about: the event type, the
 *  dose date (the form's, or the farm's today), the next-due date and the
 *  programme; health-fu-04: and its scope and target (the animal, the pen or
 *  the batch). Null when no vaccine or deworming next-due date is entered. A
 *  confirmation ticked for one record never carries over to another, nor to
 *  another target. */
function nextDueKey(values: NextDueFields): string | null {
  if (values.type !== "VACCINE" && values.type !== "DEWORMING") return null;
  if (!values.next_due_date) return null;
  const target =
    values.scope === "animal"
      ? values.animal_id
      : values.scope === "bucket"
        ? values.bucket
        : values.purchase_batch_id;
  return [
    values.scope,
    target ?? "",
    values.type,
    values.date || farmToday(),
    values.next_due_date,
    (values.schedule_template_name ?? "").trim(),
  ].join("|");
}

/** hfu-16: how close a vet's next-due date is to the dose. */
interface NextDueShortGap {
  /** Days from the dose to the next-due date. */
  days: number;
  /** A young-stock booster and repeat round lists the animal in the date's
   *  month (the next month's when the date is after the 8th), never sooner
   *  than two weeks after the dose (FMD and ET as seeded); otherwise the herd
   *  rounds ask for the dose again from the date. */
  boosterRound: boolean;
}

/** hfu-16: a vaccine or deworming next-due date fewer days after the dose
 *  than the programme's threshold (the server's own next_due_short_gap_days:
 *  the booster interval less the cohort week, at least 14 days). The record
 *  route refuses it (409) unless next_due_short_acknowledged says the vet set
 *  it. Null when the dates or the programme are not known. */
function nextDueShortGap(
  values: NextDueFields,
  templates: readonly ScheduleTemplateOut[],
): NextDueShortGap | null {
  if (nextDueKey(values) === null || !values.next_due_date) return null;
  const name = (values.schedule_template_name ?? "").trim();
  const template = templates.find(
    (item) => item.name === name && item.event_type === values.type,
  );
  if (template === undefined) return null;
  const days = daysBetween(values.date || farmToday(), values.next_due_date);
  // A date on or before the dose is the schema's own error.
  if (days <= 0) return null;
  const threshold =
    typeof template.next_due_short_gap_days === "number"
      ? template.next_due_short_gap_days
      : NEXT_DUE_SHORT_GAP_FLOOR_DAYS;
  return days < threshold ? { days, boosterRound: template.booster_round === true } : null;
}

/** hfu-16: the seller's-dose box (health.form.givenBeforePurchase) applies to one animal's
 *  vaccine or deworming record with no linked duty (the server refuses the
 *  flag anywhere else). */
function beforePurchaseApplies(
  values: Pick<EventValues, "scope" | "type" | "task_id">,
): boolean {
  return (
    values.scope === "animal" &&
    (values.type === "VACCINE" || values.type === "DEWORMING") &&
    (!values.task_id || values.task_id === NONE)
  );
}

/** health-fu-04: the seller's-dose box is offered: a record it applies to
 *  (beforePurchaseApplies), for a bought animal (its purchase date, from
 *  GET /api/health/animals), dated (or, blank, today) on or before that
 *  purchase (quarantine-v2, R9 (1): a seller's dose on the purchase day too).
 *  The record route refuses the flag anywhere else: a farm-born animal has
 *  no seller, and a dose after the purchase day is the farm's own. An
 *  unknown purchase date (still loading, or the lookup failed) offers no box. */
function beforePurchaseShownFor(
  values: Pick<EventValues, "scope" | "type" | "task_id" | "date">,
  purchaseDate: string | null,
): boolean {
  return (
    beforePurchaseApplies(values) &&
    purchaseDate !== null &&
    (values.date || farmToday()) <= purchaseDate
  );
}

function FieldError({ message, id }: { message?: string; id?: string }) {
  if (!message) return null;
  return <p id={id} role="alert" className="text-sm text-destructive">{message}</p>;
}

function HealthPageContent({ perms }: { perms: PermissionsState }) {
  const { can } = perms;
  const t = useT();
  const { language } = useLanguage();
  const allowed = can("health.view");
  const canManage = can("health.manage");
  // hfu-09: a wrong record is voided (never edited); the owner voids any live
  // record, its recorder their own same-day record without a hold.
  const [voiding, setVoiding] = useState<HealthEventOut | null>(null);
  const voidViewer = useHealthVoidViewer(canManage, perms.isOwner);
  const canViewAnimals = can("animals.view");
  const canViewTasks = can("tasks.view");
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const bucketItems: Record<string, string> = Object.fromEntries(
    BUCKETS.map((b) => [b, enumLabel("bucket", b, language)]),
  );
  const queryClient = useQueryClient();
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchParamsKey = searchParams.toString();
  const returnTo = permittedAppPath(searchParams.get("returnTo"), can);
  const hasDeepLink = searchParams.get("create") === "1" || ["task_id", "animal_id", "purchase_batch_id"].some((key) =>
    searchParams.has(key),
  );
  // The event-log page lives in the URL (refresh and shared links keep the
  // page you were on); `offset` is dropped when it returns to the first page.
  const { getNumber, set: setUrlState } = useUrlState();
  // router.replace commits asynchronously, so a second page-turn click
  // before it lands would recompute "next" from the stale URL offset. The
  // pending value bridges that window; any other params change —
  // back/forward, a deep link — clears it so the URL wins again.
  const [pendingEventOffset, setPendingEventOffset] = useState<number | null>(null);
  const eventOffset = pendingEventOffset ?? getNumber("offset", 0, 0, MAX_PAGE_OFFSET);
  const setEventOffset = (next: number) => {
    setPendingEventOffset(next);
    setUrlState({ offset: next > 0 ? next : null });
  };
  const eventLimit = 50;
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setPendingEventOffset(null);
  }, [searchParamsKey]);

  const eventsQuery = useListEventsApiHealthEventsGet(
    { limit: eventLimit, offset: eventOffset },
    {
      query: {
        enabled: allowed,
        // The offset lives in the query key; keep the previous page rendered
        // while a page turn settles instead of blanking the whole log (M-12).
        placeholderData: (previous) => previous,
      },
    },
  );
  const eventsSettling = eventsQuery.isPlaceholderData;
  // A stale or hand-edited offset beyond the last page must not strand the
  // operator on a false "no events" screen — re-home it to the real last
  // page, exactly as the feeding ledger and the scenario pager do.
  useEffect(() => {
    const payload = eventsQuery.data?.status === 200 ? eventsQuery.data.data : undefined;
    if (!payload || eventOffset === 0) return;
    if (eventOffset < payload.total) return;
    const lastOffset =
      payload.total === 0
        ? 0
        : Math.floor((payload.total - 1) / eventLimit) * eventLimit;
    if (lastOffset !== eventOffset) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setEventOffset(lastOffset);
    }
    // setEventOffset is a stable closure over the two setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eventsQuery.data, eventOffset]);
  const eventPayload = eventsQuery.data?.status === 200 ? eventsQuery.data.data : undefined;

  const [open, setOpen] = useState(false);
  const deepLinkedTaskIdParam = searchParams.get("task_id");
  const deepLinkedTaskIdValue = positiveIdString(deepLinkedTaskIdParam);
  const deepLinkedTaskId =
    deepLinkedTaskIdValue === null ? null : Number(deepLinkedTaskIdValue);
  const dueTaskListParams: ListTasksApiTasksGetParams = {
    view: "worker",
  };
  const tasksQuery = useListTasksApiTasksGet(dueTaskListParams, {
    query: { enabled: canManage && canViewTasks && open },
  });
  const exactTaskQuery = useGetTaskApiTasksTaskIdGet(deepLinkedTaskId ?? 0, {
    query: {
      enabled: canManage && canViewTasks && open && deepLinkedTaskId !== null,
      retry: false,
    },
  });
  const tabs = tasksQuery.data?.status === 200 ? tasksQuery.data.data : undefined;
  /** kidding-litter-and-colostrum (register Q6): the animals with a pending
   *  early-ET duty, whatever its due date. The server dates such a kid's
   *  first ET dose's booster on every path (its duty, its own record, a pen
   *  record), so the next-due hint follows these animals, not the link. */
  const kidEarlyEtPendingIds = useMemo(
    () =>
      new Set(
        (tabs ? [...tabs.today, ...tabs.overdue, ...tabs.upcoming] : [])
          .filter(
            (t) =>
              t.status === "PENDING" &&
              t.category === "VACCINE" &&
              t.title_key === KID_EARLY_ET_KEY &&
              t.animal_id != null,
          )
          .map((t) => String(t.animal_id)),
      ),
    [tabs],
  );
  const pendingHealthTasks: TaskOut[] = tabs
    ? [...tabs.today, ...tabs.overdue, ...tabs.upcoming].filter(
        (t) =>
          t.status === "PENDING" &&
          (t.category === "VACCINE" || t.category === "DEWORMING") &&
          // api/health.py rejects an event dated before the duty's due date,
          // and the event date can never be in the future — so a duty that is
          // not due yet could only ever produce a 409.
          t.due_date <= farmToday(),
      )
    : [];
  const exactTask =
    exactTaskQuery.data?.status === 200 &&
    exactTaskQuery.data.data.status === "PENDING" &&
    (exactTaskQuery.data.data.category === "VACCINE" ||
      exactTaskQuery.data.data.category === "DEWORMING")
      ? exactTaskQuery.data.data
      : undefined;
  // The tab response is intentionally bounded. Keep an eligible task fetched
  // by its exact deep-link id even when it is outside that window (or not due
  // yet); the writer will enforce due-date and assignment rules fail-closed.
  const linkableHealthTasks =
    exactTask && !pendingHealthTasks.some((task) => task.id === exactTask.id)
      ? [exactTask, ...pendingHealthTasks]
      : pendingHealthTasks;

  const recordMutation = useRecordEventApiHealthEventsPost();
  const previewMutation = usePreviewBulkEventTargetsApiHealthEventsPreviewPost();
  const eventSubmission = useSingleFlight();
  const [recordError, setRecordError] = useState<string | null>(null);
  const [bulkPreview, setBulkPreview] = useState<HealthBulkTargetPreviewOut | null>(null);
  /** A reviewed set of a herd round's pen was recorded while more of the pen
   *  still needs the dose (health-05): the dialog stays open, says so, and
   *  the next review is the next set. Shown only while the same duty, pen and
   *  component stay selected and no newer review has replaced it. */
  const [savedChunk, setSavedChunk] = useState<{
    count: number;
    taskId: string;
    bucket: string;
    component: string;
    /** hfu-10: the unlinked pen treatment the set belongs to; null for a
     *  herd round's set. */
    repeat: PenRepeatReview | null;
    costCleared: boolean;
  } | null>(null);
  /** hfu-12: the next set of a herd round's pen was refused after a set was
   *  saved: nobody on the round's list there still needs the component
   *  ("pen"), or the round's duty is no longer pending ("round"). Shown, in
   *  the saved-set note's place, while the same duty, pen and component stay
   *  selected and no newer review has replaced it. */
  const [finishedPen, setFinishedPen] = useState<{
    taskId: string;
    bucket: string;
    component: string;
    kind: "pen" | "round";
  } | null>(null);
  /** hfu-10: the type, date and product the live review checked for (an
   *  unlinked pen review), set with every review so the two never disagree. */
  const [reviewedRepeat, setReviewedRepeat] = useState<PenRepeatReview | null>(null);
  /** health-fu-02: the review whose recent doses the operator confirmed the
   *  vet ordered again (health.form.recentDoseAck). A tick belongs to that one
   *  review: any new or cleared review needs it ticked again. */
  /** quarantine-v2 round B, repair 5 (R58): the treatment duty the record was
   *  opened from (?duty=), and its pen (the quarantine shed; repair 7: the pen of
   *  a tick re-treat): its review lists that duty's own goats. */
  const [treatsTaskId, setTreatsTaskId] = useState<number | null>(null);
  const [treatsBucket, setTreatsBucket] = useState<string>("QUARANTINE");
  /** Repair 5 (S6): the record the server refused as a repeat within 14 days of
   *  the same kind of treatment, and the vet's tick for that very record. */
  const [earlyRefused, setEarlyRefused] = useState<EarlyRefusal | null>(null);
  const [earlyAckKey, setEarlyAckKey] = useState<string | null>(null);
  const [recentDoseAckFor, setRecentDoseAckFor] =
    useState<HealthBulkTargetPreviewOut | null>(null);
  /** health-fu-03: the review whose listed animals with an ET dose within 14
   *  days (recent_et_doses) the operator confirmed the vet ordered dosed
   *  again (health.form.etRepeatAck). Like recentDoseAckFor, a tick belongs
   *  to that one review: the next set or a new review asks again. */
  const [etRepeatAckFor, setEtRepeatAckFor] =
    useState<HealthBulkTargetPreviewOut | null>(null);
  /** health-fu-03: the record (etRepeatKey) the server refused as a second
   *  ET dose within 14 days. The box shows for it even when no review could
   *  say so beforehand (one animal, an unlinked pen without a product). */
  const [etRepeatRefusedKey, setEtRepeatRefusedKey] = useState<string | null>(null);
  /** health-fu-03: the refused (or checked) record the operator answered for. */
  const [etRepeatAckKey, setEtRepeatAckKey] = useState<string | null>(null);
  /** health-fu-03: which answer the ticked box gave (EtRepeatAnswer). */
  const [etRepeatAnswer, setEtRepeatAnswer] = useState<EtRepeatAnswer>("ordered");
  /** health-fu-03: the date box a linked batch duty's review was made for
   *  ("" for a blank box: the farm's today). The review counts only the doses
   *  dated up to it, as the record does, so another date needs a new review. */
  const [reviewedEventDate, setReviewedEventDate] = useState<string | null>(null);
  /** herd-round-deferrals-and-spacing: the vaccine facts and dose day the
   *  review judged its deferrals on (a change re-reviews). */
  const [reviewedVaccineKey, setReviewedVaccineKey] = useState<string | null>(null);
  /** quarantine-v2 round B, repair 7: the treatment a batch review was made for,
   *  when somebody left one of its goats out of a treatment (null otherwise). */
  const [reviewedTreatmentKey, setReviewedTreatmentKey] = useState<string | null>(null);
  const [reviewedDosedOn, setReviewedDosedOn] = useState<string | null>(null);
  /** hfu-16: the record (nextDueKey) the server refused because its next-due
   *  date is close to the dose. The confirmation box shows for it even when
   *  the programme list could not tell (not loaded, or an older server). */
  const [nextDueRefusedKey, setNextDueRefusedKey] = useState<string | null>(null);
  /** hfu-16: the record whose next-due date the operator confirmed the vet
   *  set (health.form.nextDueShortConfirm); any change to its type, dates or
   *  programme needs the box ticked again. */
  const [nextDueAckKey, setNextDueAckKey] = useState<string | null>(null);
  /** The herd-round panel holds a cohort edit (ticked target, chosen arrival
   *  or reason) that is not saved yet. Recording now would write the dose for
   *  the cohort as it was, including a goat the operator is excluding, and a
   *  health event cannot be edited afterwards (fe-health-screening-1). */
  const [roundEditPending, setRoundEditPending] = useState(false);
  /** Mirror read when a submit actually runs: handleSubmit validates
   *  asynchronously, so the render that started it may predate the edit. */
  const roundEditPendingRef = useRef(false);
  const scheduleAnimalParam = searchParams.get("schedule_animal_id");
  const requestedScheduleAnimalId = positiveIdString(scheduleAnimalParam) ?? "";
  const [scheduleAnimalId, setScheduleAnimalId] = useState(
    () => requestedScheduleAnimalId,
  );
  const previousScheduleAnimalParam = useRef(scheduleAnimalParam);
  const [prefillTaskId, setPrefillTaskId] = useState<string | null>(null);
  /** A deep-linked duty id we could not resolve — surfaced so the operator
   *  knows the event will be recorded without completing that duty. */
  const [unresolvedPrefillTask, setUnresolvedPrefillTask] = useState<string | null>(null);
  /** Controlled open state of the Advanced `<details>`: user toggles update
   *  it (never fought), and a failed submit with an error hidden inside the
   *  collapsed section forces it open (see ADVANCED_COMPLIANCE_FIELDS). */
  const [advancedOpen, setAdvancedOpen] = useState(false);

  /** value → label map for the local task select. The due-date suffix
   * resolves through the catalog. */
  const taskItems: Record<string, string> = {
    [NONE]: t("common.none"),
    ...Object.fromEntries(
      linkableHealthTasks.map((task) => [
        String(task.id),
        `${resolveTaskTitle(task, language)} ${t("health.form.taskDueSuffix", {
          date: formatDate(task.due_date),
        })}`,
      ]),
    ),
  };

  // Rebuilt when the language changes so client-side validation messages
  // render in the active language; react-hook-form re-reads the resolver
  // option every render.
  const localizedSchema = useMemo(() => buildEventSchema(t), [t]);
  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    setError,
    getValues,
    unregister,
    formState: { errors, isSubmitting },
  } = useForm<EventValues>({
    resolver: zodResolver(localizedSchema),
    defaultValues: eventDefaults(),
  });
  const wAnimalId = useWatch({ control, name: "animal_id" });
  const wBucket = useWatch({ control, name: "bucket" });
  const wPurchaseBatchId = useWatch({ control, name: "purchase_batch_id" });
  const wRoute = useWatch({ control, name: "route" });
  const wTaskId = useWatch({ control, name: "task_id" });
  const wDiseaseTarget = useWatch({ control, name: "disease_target" });
  const wDate = useWatch({ control, name: "date" });
  const wProductName = useWatch({ control, name: "product_name" });
  const wNextDueDate = useWatch({ control, name: "next_due_date" });
  const wTemplateName = useWatch({ control, name: "schedule_template_name" });
  const wWithdrawalUntil = useWatch({ control, name: "withdrawal_until" });
  const wGivenBeforePurchase = useWatch({ control, name: "given_before_purchase" });
  /** medicine-fu-01: 'Vet' names the prescribing vet of an antibiotic, a pain
   *  and fever medicine or a tick fever medicine. */
  const wVetName = useWatch({ control, name: "vet_name" });
  /** medicine-register: the medicine answers of this dialog session (the
   *  products picked from the farm's list, the course, the vet's authority,
   *  the dose day, the cautions answered and the goats left out), each
   *  stamped with the question it answered (repair I23). */
  const [medicineChoices, setMedicineChoices] = useState<MedicineChoices>(NO_MEDICINE_CHOICES);
  /** The last answered check's alternatives and banned names, shown while an
   *  answer to them stands and a later check fails (repair I25). */
  const [rememberedCheck, setRememberedCheck] = useState<RememberedCheck>(NO_REMEMBERED_CHECK);
  const medicinesQuery = useMedicineRegisterApiHealthMedicinesGet(undefined, {
    query: { enabled: open && canManage, retry: false },
  });
  const registeredProducts =
    medicinesQuery.data?.status === 200 ? medicinesQuery.data.data.products : [];
  /** hfu-10: list the animals already recorded with this product that day as
   *  well, for a real second dose the same day. Cleared whenever the pen,
   *  type, date or product changes (penRepeatChanged), so it never carries
   *  over to another treatment. */
  const includeSameDayRepeats =
    useWatch({ control, name: "include_same_day_repeats" }) === true;
  // Backend mirror (_linked_task_scope_mismatch + the batch preview's
  // linked-batch check): a herd-level round duty closes ONLY via a
  // bucket-scoped event. An animal event is 422'd outright and the batch
  // preview refuses a task whose batch is not the target, so while such a
  // duty is linked the other scopes are dead ends, not choices.
  const herdRoundDutyLinked = (() => {
    if (!wTaskId || wTaskId === NONE) return false;
    const task = linkableHealthTasks.find((t) => String(t.id) === wTaskId);
    return Boolean(task && !task.animal_id && !task.purchase_batch_id);
  })();
  const roundPanelShown = herdRoundDutyLinked && Boolean(wTaskId) && wTaskId !== NONE;
  /** health-06: the linked duty is one combined ET + Tetanus dose (the
   *  quarantine's day-20 duty, the pre-kidding duties): the form ticks both
   *  of its vaccines, and closes the duty only when both were given. */
  const linkedIsCombined = (() => {
    if (!wTaskId || wTaskId === NONE) return false;
    const task = linkableHealthTasks.find((t) => String(t.id) === wTaskId);
    return task !== undefined && isCombinedProductDuty(task);
  })();
  const linkedCombinedComponents = linkedIsCombined ? COMBINED_ET_TT_COMPONENTS : null;
  /** quarantine-v2 (H06-PARTIAL, R24): the linked duty is a quarantine ET + TT
   *  step, which a record of one of its two vaccines may close. */
  const linkedPartialAllowed = (() => {
    if (!wTaskId || wTaskId === NONE) return false;
    return linkedKeyIn(
      linkableHealthTasks.find((t) => String(t.id) === wTaskId),
      QUARANTINE_PARTIAL_ET_TT_KEYS,
    );
  })();
  const wScheduleComponents = useWatch({ control, name: "schedule_components" });
  const roundEditBlocking = roundPanelShown && roundEditPending;
  const wType = useWatch({ control, name: "type" });
  const scope = useWatch({ control, name: "scope" });
  // VACCINE/DEWORMING events accept ONLY an exact seeded programme name
  // (validated_template rejects anything else); the other types take free text.
  const templateIsSeeded = wType === "VACCINE" || wType === "DEWORMING";
  // health-07: a treatment that names a TREATMENT programme exactly (the
  // anti-coccidial drench) is linked to it and counts on the schedule; the
  // free-text box suggests those names.
  const templateSuggested = wType === "TREATMENT";
  const scheduleTemplates = useScheduleTemplatesApiHealthScheduleTemplatesGet({
    query: { enabled: templateIsSeeded || templateSuggested, staleTime: Infinity },
  });
  const templateOptions =
    scheduleTemplates.data?.status === 200
      ? scheduleTemplates.data.data.templates.filter((item) => item.event_type === wType)
      : [];
  /** herd-vaccines-01-cadence (pa-23 part 1): on a vaccine round's record,
   *  the picked vaccine's timing note (its dose, site and vial: the May ET
   *  round's 2 ml from the ET + TT vial) in the worker's language, under the
   *  round panel. */
  const roundProgrammeNote = (() => {
    if (!roundPanelShown || wType !== "VACCINE") return null;
    const name = (wTemplateName ?? "").trim();
    if (!name) return null;
    const template = templateOptions.find((item) => item.name === name);
    const note = programmeNote(name, template?.timing_note, language);
    return note === null ? null : { name, note };
  })();
  /** hfu-16: the programme list, for the picked programme's next-due
   *  confirmation threshold. */
  const allTemplates: readonly ScheduleTemplateOut[] =
    scheduleTemplates.data?.status === 200 ? scheduleTemplates.data.data.templates : [];
  /** health-fu-04: the picked animal's purchase date, however it was picked
   *  (the list, a linked duty, a deep link): the seller's-dose box is offered
   *  only for a dose dated before it. The same exact-id lookup the animal
   *  picker resolves a selection with (one shared query). */
  const sellerAnimalId = scope === "animal" ? positiveIdString(wAnimalId) : null;
  const sellerAnimalQuery = useHealthAnimalOptionsApiHealthAnimalsGet(
    { q: sellerAnimalId === null ? undefined : `#${sellerAnimalId}`, limit: 1, offset: 0 },
    { query: { enabled: open && sellerAnimalId !== null, retry: false } },
  );
  const sellerAnimal =
    sellerAnimalId !== null && sellerAnimalQuery.data?.status === 200
      ? sellerAnimalQuery.data.data.animals.find((animal) => String(animal.id) === sellerAnimalId)
      : undefined;
  /** The purchase date of the animal with this id, or null when it has none
   *  (born on the farm) or is not known yet. */
  function purchaseDateOf(animalId: string | undefined): string | null {
    return sellerAnimal !== undefined && String(sellerAnimal.id) === positiveIdString(animalId)
      ? (sellerAnimal.purchase_date ?? null)
      : null;
  }
  /** hfu-16: the seller's-dose box is offered (health-fu-04: for a bought
   *  animal and a date before its purchase). */
  const beforePurchaseShown = beforePurchaseShownFor(
    { scope, type: wType, task_id: wTaskId, date: wDate },
    purchaseDateOf(wAnimalId),
  );
  // health-fu-04: a tick never outlives its box. Moved to a date on or after
  // the purchase (or to an animal without one), the record is the farm's own
  // dose: it must not be saved as the seller's, and coming back needs a new
  // tick.
  useEffect(() => {
    if (!beforePurchaseShown && getValues("given_before_purchase") === true) {
      setValue("given_before_purchase", false);
    }
  }, [beforePurchaseShown, getValues, setValue]);
  /** quarantine-v2 (R9 (3)): the 'card seen' tick is offered on a seller's
   *  vaccine dose only, and never outlives it. */
  const sellerCardShown = beforePurchaseShown && wGivenBeforePurchase === true && wType === "VACCINE";
  useEffect(() => {
    if (!sellerCardShown && getValues("seller_card_seen") === true) {
      setValue("seller_card_seen", false);
    }
  }, [sellerCardShown, getValues, setValue]);
  const suspectedScheduledDisease = useWatch({
    control,
    name: "suspected_scheduled_disease",
  });
  /** health-fu-03: a one-animal vaccine record asks the server, before it is
   *  saved, whether the record route would refuse it as a second ET dose
   *  within 14 days (her pre-kidding duty after a herd round's ET, the batch's
   *  ET + Tetanus, another ET dose): the mark and the boxes then show when the
   *  form opens from the duty, before anyone doses. The typed fields settle
   *  for a moment first; a failed check leaves the record route to decide. */
  const etCheckAnimalId = positiveIdString(wAnimalId);
  /** quarantine-v2 (R10): a quarantine drench step's listed goats ticked 'Not
   *  drinking: drench later', for the review they were ticked on. */
  const [drenchLaterFor, setDrenchLaterFor] = useState<{
    preview: HealthBulkTargetPreviewOut | null;
    ids: number[];
  }>({ preview: null, ids: [] });
  /** quarantine-v2 round B, repair 6 (R58): the shed's repeat asks again about
   *  a goat somebody left out of the treatment before it. She starts without
   *  her tick, with the reason; these were ticked on this review. */
  const [askedAgainFor, setAskedAgainFor] = useState<{
    preview: HealthBulkTargetPreviewOut | null;
    ids: number[];
  }>({ preview: null, ids: [] });
  const leftOutBefore = new Map(
    (bulkPreview?.treats_left_out_before ?? []).map((row) => [row.animal_id, row]),
  );
  const notAskedAgain = [...leftOutBefore.keys()].filter(
    (id) => !(askedAgainFor.preview === bulkPreview && askedAgainFor.ids.includes(id)),
  );
  /** medicine-register (repair I23): what the medicine answers answer. The
   *  goat of a one-goat record, or a pen or batch's reviewed goats. */
  const medicineQuestion: MedicineQuestion = {
    type: wType,
    scope,
    recordDate: wDate || "",
    today: farmToday(),
    productName: (wProductName ?? "").trim(),
    diseaseTarget: (wDiseaseTarget ?? "").trim(),
    withdrawalUntil: wWithdrawalUntil || "",
    sellerDose: scope === "animal" && beforePurchaseShown && wGivenBeforePurchase === true,
    templateName: (wTemplateName ?? "").trim(),
    treatmentProgrammeNames: allTemplates
      .filter((template) => template.event_type === "TREATMENT")
      .map((template) => template.name),
    animalIds:
      scope === "animal"
        ? etCheckAnimalId !== null
          ? [Number(etCheckAnimalId)]
          : []
        : bulkPreview !== null
          ? bulkPreview.target_animal_ids.filter(
              // quarantine-v2 (R10): a goat ticked 'drench later' is not
              // drenched today: nothing of hers to check.
              (id) =>
                !(drenchLaterFor.preview === bulkPreview && drenchLaterFor.ids.includes(id)) &&
                !notAskedAgain.includes(id),
            )
          : [],
    // medicine-fu-01: the pen or batch a tick question is about, and the
    // prescribing vet.
    bucket: scope === "bucket" ? (wBucket ?? "") : "",
    purchaseBatchId:
      scope === "batch" && positiveIdString(wPurchaseBatchId ?? undefined) !== null
        ? Number(wPurchaseBatchId)
        : null,
    vetName: (wVetName ?? "").trim(),
  };
  /** The answers that apply, before the vet's authority is matched to the
   *  check body it answered (the body never carries it). */
  const medicinePreView = currentMedicineChoices(medicineChoices, medicineQuestion, undefined);
  const pickedProducts = registeredProducts.filter((product) =>
    medicinePreView.productIds.includes(product.id),
  );
  /** health-fu-03 / medicine-register: the vaccines picked for a vaccination. */
  const pickedVaccineIds = wType === "VACCINE" ? medicinePreView.productIds : [];
  const etCheckTaskId = wTaskId && wTaskId !== NONE ? positiveIdString(wTaskId) : null;
  /** health-08-worm-checks (H08-GAP): a one-animal drench or PPR, Goat Pox,
   *  FMD, HS or CCPP dose asks, before it is saved, for the goat's record of
   *  the other half less than a week from its date. Only a note: the record
   *  is never held for it. The typed fields settle first, like the ET check. */
  const gapCheckParams: DrenchGapCheckApiHealthEventsDrenchGapCheckGetParams | null =
    open &&
    canManage &&
    scope === "animal" &&
    etCheckAnimalId !== null &&
    (wType === "VACCINE" || wType === "DEWORMING" || wType === "TREATMENT") &&
    (wType === "DEWORMING" ||
      etCheckTaskId !== null ||
      Boolean(wTemplateName?.trim()) ||
      Boolean(wProductName?.trim()) ||
      medicinePreView.productIds.length > 0 ||
      Boolean(wDiseaseTarget?.trim()))
      ? {
          animal_id: Number(etCheckAnimalId),
          type: wType,
          ...(wDate ? { on: wDate } : {}),
          ...(etCheckTaskId !== null ? { task_id: Number(etCheckTaskId) } : {}),
          ...(wTemplateName?.trim() ? { schedule_template_name: wTemplateName.trim() } : {}),
          // medicine-register: picked products are read by their ingredients.
          ...(medicinePreView.productIds.length > 0 && productKindFor(wType) !== null
            ? { product_ids: medicinePreView.productIds.join(",") }
            : wProductName?.trim()
              ? { product_name: wProductName.trim() }
              : {}),
          ...(wDiseaseTarget?.trim() ? { disease_target: wDiseaseTarget.trim() } : {}),
        }
      : null;
  const gapCheckParamsKey = gapCheckParams === null ? null : JSON.stringify(gapCheckParams);
  const [settledGapCheckKey, setSettledGapCheckKey] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => setSettledGapCheckKey(gapCheckParamsKey), ET_CHECK_SETTLE_MS);
    return () => clearTimeout(handle);
  }, [gapCheckParamsKey]);
  const gapCheckSettled = gapCheckParams !== null && settledGapCheckKey === gapCheckParamsKey;
  const gapCheckQuery = useDrenchGapCheckApiHealthEventsDrenchGapCheckGet(
    gapCheckParams ?? { animal_id: 1, type: "VACCINE" },
    // medicine-register (round-6 repair): no cached answer, as above.
    { query: { enabled: gapCheckSettled, retry: false, gcTime: 0 } },
  );
  /** The goat's records of the other half (empty while the check settles,
   *  loads, is read again or fails, or when the record is neither). */
  const gapCheckGaps =
    gapCheckSettled &&
    !gapCheckQuery.isFetching &&
    gapCheckQuery.data?.status === 200 &&
    gapCheckQuery.data.data.applies
      ? gapCheckQuery.data.data.drench_vaccine_gaps ?? []
      : [];

  /** medicine-register (R22): what the record would apply, before anyone
   *  doses: one goat, or the reviewed set of a pen or batch. The same inputs
   *  as the write (its medicine fields from one builder,
   *  medicineRequestFields); new fields only when used. The save waits only
   *  for the answers the check asks for, and for the dose day of a backdated
   *  record until the check says it does not matter (doseDayState). */
  const medicineAnimalIds: number[] = writtenAnimalIds(medicinePreView, medicineQuestion);
  const medicineRecordDate = wDate || "";
  const medicineCheckBody: MedicineCheckIn | null =
    open &&
    canManage &&
    wType !== "" &&
    (MEDICINE_CHECK_TYPES as readonly string[]).includes(wType) &&
    medicineAnimalIds.length > 0
      ? ({
          type: wType as MedicineCheckIn["type"],
          scope,
          animal_ids: medicineAnimalIds,
          ...(wDate ? { date: wDate } : {}),
          ...(medicinePreView.productIds.length > 0 && productKindFor(wType) !== null
            ? {}
            : wProductName?.trim()
              ? { product_name: wProductName.trim() }
              : {}),
          ...(wDiseaseTarget?.trim() ? { disease_target: wDiseaseTarget.trim() } : {}),
          ...(wRoute && wRoute !== NONE ? { route: wRoute as MedicineCheckIn["route"] } : {}),
          ...(wWithdrawalUntil ? { withdrawal_until: wWithdrawalUntil } : {}),
          ...(wTemplateName?.trim() ? { schedule_template_name: wTemplateName.trim() } : {}),
          ...(etCheckTaskId !== null ? { task_id: Number(etCheckTaskId) } : {}),
          ...(medicineQuestion.sellerDose ? { given_before_purchase: true } : {}),
          // medicine-fu-01: a pen's or batch's acaricide treatment asks the
          // tick question about that pen or batch.
          ...(scope === "bucket" && medicineQuestion.bucket
            ? { bucket: medicineQuestion.bucket as MedicineCheckIn["bucket"] }
            : {}),
          ...(scope === "batch" && medicineQuestion.purchaseBatchId !== null
            ? { purchase_batch_id: medicineQuestion.purchaseBatchId }
            : {}),
          ...medicineRequestFields(medicineQuestion, medicinePreView, "check"),
        } as MedicineCheckIn)
      : null;
  const medicineCheckKey = medicineRuleKey(medicineCheckBody);
  /** The answers that apply to the form as it stands (repair I23): what the
   *  panel shows and both request bodies send. */
  const medicineCurrent = currentMedicineChoices(medicineChoices, medicineQuestion, medicineCheckKey);
  /** An answer whose question changed is cleared once, so it stays cleared
   *  when the input changes back (the same object when nothing lapses). */
  const committedMedicine = committedMedicineChoices(
    medicineChoices,
    medicineQuestion,
    medicineCheckKey,
  );
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- an answer whose question changed lapses: committed once (the helper returns the same object when nothing lapses, so this cannot loop)
    if (committedMedicine !== medicineChoices) setMedicineChoices(committedMedicine);
  }, [committedMedicine, medicineChoices]);
  /** Every medicine answer the crew gives goes through here: the omissions
   *  the panel showed are replaced, the rest kept, and each changed answer
   *  is stamped with the question it answers. */
  function changeMedicine(next: MedicineChoices) {
    setMedicineChoices(
      stampMedicineChoices(
        fromView(medicineChoices, medicineCurrent, next, medicineQuestion),
        medicineCurrent,
        medicineQuestion,
        medicineCheckKey,
      ),
    );
  }
  const [settledMedicineKey, setSettledMedicineKey] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => setSettledMedicineKey(medicineCheckKey), ET_CHECK_SETTLE_MS);
    return () => clearTimeout(handle);
  }, [medicineCheckKey]);
  const medicineCheckSettled = medicineCheckBody !== null && settledMedicineKey === medicineCheckKey;
  const medicineCheckQuery = useQuery({
    queryKey: ["medicine-check", medicineCheckKey],
    queryFn: async () => {
      const response = await medicineCheckApiHealthEventsMedicineCheckPost(medicineCheckBody!);
      return response.status === 200 ? response.data : undefined;
    },
    enabled: medicineCheckSettled,
    retry: false,
    // Round-6 repair: an answer is only ever shown for the inputs it
    // answered. No placeholder: while a changed record is checked (another
    // medicine or strength, the route, the date, the dose day, the course, a
    // drug or a goat left out) the panel says it is checking instead of
    // showing the last answer's ml, hold or marks. No cache (gcTime 0): an
    // answer leaves with its question, so going back to earlier inputs, or
    // the same record after a save, is checked afresh, never read from an
    // older answer.
    gcTime: 0,
  });
  /** The check's state for the record as it stands: "ready" only once the
   *  answer for these exact inputs has arrived and nothing is being fetched
   *  for them (a re-read after a refused save shows the checking line, never
   *  the answer it replaces); "error" when the check for them failed. */
  const medicineStatus: "loading" | "error" | "ready" =
    !medicineCheckSettled || medicineCheckQuery.isFetching || medicineCheckQuery.isPending
      ? "loading"
      : medicineCheckQuery.isError
        ? "error"
        : "ready";
  /** The answer for these exact inputs: the only one the panel shows and the
   *  save waits on (none while it is checked or after it failed). */
  const medicineCheck = medicineStatus === "ready" ? medicineCheckQuery.data : undefined;
  /** A refused check (a 422) in words, for the panel's failed line. */
  const medicineFailureReason =
    medicineStatus === "error" &&
    medicineCheckQuery.error instanceof ApiError &&
    medicineCheckQuery.error.status === 422
      ? mapServerError(
          t,
          medicineCheckQuery.error.detail,
          medicineCheckQuery.error.status,
          medicineCheckQuery.error.code,
          medicineCheckQuery.error,
        )
      : null;
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the last answered check's groups and names are remembered for a later failed check (rememberCheck returns the previous object when nothing changed)
    setRememberedCheck((previous) =>
      rememberCheck(previous, medicineCheck, medicineQuestion, medicineCurrent),
    );
    // Remembered once per answer: the question and the answers it was for
    // are read as they were when that answer arrived.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [medicineCheck]);
  const medicineRemembered = rememberedFor(rememberedCheck, medicineQuestion, medicineCurrent);
  /** herd-round-deferrals-and-spacing (D6 (d)): a one-animal VACCINE record
   *  asks, before it is saved, whether the one deferral rule leaves this
   *  goat out on its dose day (a quiet period, a disease hold, a possible
   *  pregnancy, FMD within a week of ET...). The form then shows why, with a
   *  'Vaccinated anyway' tick for a dose already given (a camp team, the
   *  vet's order); unticked, the server refuses the record (409). A seller's
   *  earlier dose is never checked. The typed fields settle first.
   *  Repair 1 (RI4): the check judges the writer's dose day: it sends the
   *  write's own dosed_on (medicineRequestFields), only when set, so a
   *  same-day body is unchanged. Declared after the medicine check's consts
   *  it reads (block-scoped: a render-time use before them would throw). */
  const deferralCheckDosedOn = medicineRequestFields(
    medicineQuestion,
    medicineCurrent,
    "write",
    medicineCheck ?? null,
  ).dosed_on;
  const etCheckParams: EtRepeatCheckApiHealthEventsEtRepeatCheckGetParams | null =
    open &&
    canManage &&
    scope === "animal" &&
    wType === "VACCINE" &&
    etCheckAnimalId !== null &&
    (etCheckTaskId !== null ||
      Boolean(wTemplateName?.trim()) ||
      Boolean(wProductName?.trim()) ||
      pickedVaccineIds.length > 0 ||
      Boolean(wDiseaseTarget?.trim()))
      ? {
          animal_id: Number(etCheckAnimalId),
          ...(wDate ? { on: wDate } : {}),
          ...(etCheckTaskId !== null ? { task_id: Number(etCheckTaskId) } : {}),
          ...(wTemplateName?.trim() ? { schedule_template_name: wTemplateName.trim() } : {}),
          // medicine-register: picked vaccines are read by their programmes.
          ...(pickedVaccineIds.length > 0
            ? { product_ids: pickedVaccineIds.join(",") }
            : wProductName?.trim()
              ? { product_name: wProductName.trim() }
              : {}),
          ...(wDiseaseTarget?.trim() ? { disease_target: wDiseaseTarget.trim() } : {}),
          // dated-repeats-and-young-stock-guards repair 1: the spacing warnings
          // are judged on the dose day (the record's dosed_on when it has one).
          ...(typeof deferralCheckDosedOn === "string" ? { dosed_on: deferralCheckDosedOn } : {}),
        }
      : null;
  const etCheckParamsKey = etCheckParams === null ? null : JSON.stringify(etCheckParams);
  const [settledEtCheckKey, setSettledEtCheckKey] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => setSettledEtCheckKey(etCheckParamsKey), ET_CHECK_SETTLE_MS);
    return () => clearTimeout(handle);
  }, [etCheckParamsKey]);
  const etCheckSettled = etCheckParams !== null && settledEtCheckKey === etCheckParamsKey;
  const etCheckQuery = useEtRepeatCheckApiHealthEventsEtRepeatCheckGet(
    etCheckParams ?? { animal_id: 1 },
    // medicine-register (round-6 repair): no cached answer (gcTime 0): the
    // goat's doses are read afresh for the record on screen.
    { query: { enabled: etCheckSettled, retry: false, gcTime: 0 } },
  );
  /** The ET doses this one-animal record would be refused for (empty while
   *  the check settles, loads, is read again or fails: never an earlier
   *  answer). */
  const etCheckDoses =
    etCheckSettled && !etCheckQuery.isFetching && etCheckQuery.data?.status === 200
      ? etCheckQuery.data.data.recent_et_doses ?? []
      : [];
  const deferralCheckBody: VaccineDeferralCheckIn | null =
    open &&
    canManage &&
    scope === "animal" &&
    wType === "VACCINE" &&
    etCheckAnimalId !== null &&
    !medicineQuestion.sellerDose
      ? {
          animal_id: Number(etCheckAnimalId),
          type: "VACCINE",
          ...(wDate ? { date: wDate } : {}),
          ...(typeof deferralCheckDosedOn === "string" ? { dosed_on: deferralCheckDosedOn } : {}),
          ...(etCheckTaskId !== null ? { task_id: Number(etCheckTaskId) } : {}),
          ...(wTemplateName?.trim() ? { schedule_template_name: wTemplateName.trim() } : {}),
          ...(pickedVaccineIds.length > 0
            ? { product_ids: [...pickedVaccineIds] }
            : wProductName?.trim()
              ? { product_name: wProductName.trim() }
              : {}),
          ...(wDiseaseTarget?.trim() ? { disease_target: wDiseaseTarget.trim() } : {}),
        }
      : null;
  const deferralCheckKey = deferralCheckBody === null ? null : JSON.stringify(deferralCheckBody);
  const [settledDeferralKey, setSettledDeferralKey] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => setSettledDeferralKey(deferralCheckKey), ET_CHECK_SETTLE_MS);
    return () => clearTimeout(handle);
  }, [deferralCheckKey]);
  const deferralCheckSettled = deferralCheckBody !== null && settledDeferralKey === deferralCheckKey;
  const deferralCheckQuery = useQuery({
    queryKey: ["vaccine-deferral-check", deferralCheckKey],
    queryFn: async () => {
      const response = await vaccineDeferralCheckApiHealthEventsVaccineDeferralCheckPost(
        deferralCheckBody!,
      );
      return response.status === 200 ? response.data : undefined;
    },
    enabled: deferralCheckSettled,
    retry: false,
    gcTime: 0,
  });
  /** Why the rule leaves this goat out of this vaccine on its dose day (empty
   *  while the check settles, loads or fails: never an earlier answer). */
  const animalDeferrals =
    deferralCheckSettled && !deferralCheckQuery.isFetching && deferralCheckQuery.data?.applies
      ? deferralCheckQuery.data.deferrals ?? []
      : [];
  /** The 'Vaccinated anyway' tick, for the record it was ticked on. */
  const [animalGivenKey, setAnimalGivenKey] = useState<string | null>(null);
  const animalGivenAnyway = animalDeferrals.length > 0 && animalGivenKey === deferralCheckKey;
  /** herd-round-deferrals-and-spacing (R15, R22): the reviewed set's goats the
   *  rule left out that the crew ticks as 'Vaccinated anyway', for the review
   *  they were ticked on. */
  const [givenAnywayFor, setGivenAnywayFor] = useState<{
    preview: HealthBulkTargetPreviewOut | null;
    ids: number[];
  }>({ preview: null, ids: [] });

  /** The dose-day question's one owner (repair I24). */
  const medicineDoseDay = doseDayState({
    type: wType,
    recordDate: medicineRecordDate,
    today: farmToday(),
    exempt: medicineQuestion.sellerDose || medicineCurrent.prohibitedGiven,
    choices: medicineCurrent,
    typedName: medicineQuestion.productName,
    typedDate: medicineQuestion.withdrawalUntil,
    status: medicineStatus,
    check: medicineCheck,
  });
  const medicineSaveBlocked =
    medicineCheckBody !== null &&
    (medicineDoseDay.blocks ||
      medicineBlocking(medicineCheck, medicineCurrent, {
        checkFailed: medicineStatus === "error",
        backdatedDosing: false,
        doseDay: false,
        vetName: medicineQuestion.vetName,
      }));

  /** medicine-register: the medicine fields of the write, from the answers
   *  that apply (the check's builder), sent only when used (an older record
   *  body is unchanged). medicine-fu-01: the prescription facts and the tick
   *  answer only while the ready check asks for them. */
  function medicinePayload(): Partial<HealthEventIn> {
    return medicineRequestFields(
      medicineQuestion,
      medicineCurrent,
      "write",
      medicineCheck ?? null,
    ) as Partial<HealthEventIn>;
  }

  /** The last URL deep link hydrated into the dialog. Next can reuse this
   *  page for a query-only navigation, so a lifetime boolean would discard a
   *  later task/animal link. The signature still prevents permission-query
   *  rerenders from reopening a link the operator just dismissed. */
  const deepLinkHydratedRef = useRef<string | null>(null);

  /** Identifies one dialog session's submission. The record dialog stays
   *  dismissible while its write is in flight — deliberately, because the
   *  request has no cancel and blocking dismissal would strand the operator
   *  behind a modal backdrop. So the continuation must instead check that the
   *  session it is about to close and reset is still its own. */
  const submissionEpoch = useRef(0);
  /** hfu-12: identifies the herd round's cohort as the panel last reported
   *  it. Every cohort edit, save or start bumps it, and a review still in
   *  flight that started before describes the cohort before it, so it is
   *  dropped. A record write is not owned by it: the panel is frozen while
   *  one is in flight, and a Start that lands meanwhile (a stale panel's)
   *  must not stop the saved record from closing the dialog. */
  const cohortEpoch = useRef(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      // A late preview/write cannot own state or navigation after this page
      // has gone away. This also covers ordinary same-farm navigation; the
      // farm epoch below covers the smaller pre-unmount switch window.
    submissionEpoch.current += 1;
    };
  }, []);

  useEffect(() => {
    // The schedule picker is editable local state, so unrelated query changes
    // must not fight the user's selection. A real schedule-param navigation,
    // however (including Back/Forward while Next reuses this page), is a new
    // URL intent and must replace the old mount-time value.
    if (previousScheduleAnimalParam.current === scheduleAnimalParam) return;
    previousScheduleAnimalParam.current = scheduleAnimalParam;
    setScheduleAnimalId(requestedScheduleAnimalId);
  }, [requestedScheduleAnimalId, scheduleAnimalParam]);

  /** Values the last linked duty prefilled — used to revert them when the
   *  user switches back to "— none —" without clobbering manual edits. */
  const appliedPrefillRef = useRef<{
    scope?: EventValues["scope"];
    type?: EventValues["type"];
    product_name?: string;
    disease_target?: string;
  } | null>(null);

  function resetEventForm() {
    // The visible form and this metadata form one lifecycle. Leaving the
    // previous duty metadata behind can make a later, manually entered value
    // look like an unchanged prefill and be cleared incorrectly.
    appliedPrefillRef.current = null;
    // Any submission still in flight belongs to the session ending here.
    submissionEpoch.current += 1;
    setAdvancedOpen(false);
    // A duty lookup still in flight belongs to the dialog session being torn
    // down. Left armed, it resolves into the NEXT, unrelated session and
    // silently rewrites scope/target/type over what the operator just entered.
    setPrefillTaskId(null);
    // The unresolved-duty warning belongs to the deep link that opened the
    // previous dialog. Left standing it re-appears on every later event and
    // claims that one is failing to close a duty it never referenced.
    setUnresolvedPrefillTask(null);
    // The next-set note belongs to this session's herd-round pen.
    setSavedChunk(null);
    // hfu-12: and so does its "pen or round finished" successor.
    setFinishedPen(null);
    // hfu-10: the reset clears a second-dose choice with the other fields.
    setReviewedRepeat(null);
    // health-fu-02: and a repeat confirmed for a review of the old session.
    setRecentDoseAckFor(null);
    setEarlyRefused(null);
    setEarlyAckKey(null);
    // quarantine-v2 round B, repair 5: and the duty it was opened from.
    setTreatsTaskId(null);
    // health-fu-03: and an ET repeat confirmed or refused in it.
    setEtRepeatAckFor(null);
    setEtRepeatRefusedKey(null);
    setEtRepeatAckKey(null);
    setEtRepeatAnswer("ordered");
    setReviewedEventDate(null);
    // hfu-16: so does a next-due confirmation and its refusal.
    setNextDueRefusedKey(null);
    setNextDueAckKey(null);
    // medicine-register: and the medicine answers of the session.
    setMedicineChoices(NO_MEDICINE_CHOICES);
    setRememberedCheck(NO_REMEMBERED_CHECK);
    reset(eventDefaults());
  }

  /** Repair 5: the duty whose goats this pen review lists: only a treatment of
   *  its own pen, linked to no other duty. */
  function dutyGoatsFor(values: Pick<EventValues, "scope" | "bucket" | "type" | "task_id">): number | null {
    return values.scope === "bucket" && values.bucket === treatsBucket && values.type === "TREATMENT" &&
      (!values.task_id || values.task_id === NONE)
      ? treatsTaskId
      : null;
  }

  /** hfu-10: the type, date or product an unlinked pen review checks for
   *  changed (or the pen, scope or duty did): its review is stale, and a
   *  "second dose the same day" choice belonged to the old treatment. */
  function penRepeatChanged() {
    setBulkPreview(null);
    setValue("include_same_day_repeats", false);
  }

  /** health-fu-02: "Use <date>" on a review that lists animals already given
   *  the product within a few days of its date: finish that treatment on
   *  its own date (the latest flagged one, so no dose sits after it).
   *  The review checked another date, so it is cleared; the next one leaves
   *  out the animals already recorded for this date. */
  function applyRecentDate(date: string) {
    setRecordError(null);
    setValue("date", date, { shouldValidate: true });
    penRepeatChanged();
  }

  /** hfu-10: the date, type or product box changed. In a whole-bucket event
   *  with no linked duty those are what the pen review checks for (with no
   *  product, a new one turns the review into a pen-set review). */
  function penReviewFieldChanged() {
    const taskId = getValues("task_id");
    if (getValues("scope") === "bucket" && (!taskId || taskId === NONE)) penRepeatChanged();
  }

  /** health-fu-03: the date box changed. A linked batch duty's review was
   *  made for the record's date (the doses dated after it do not count), so
   *  it is cleared too. */
  function dateFieldChanged() {
    penReviewFieldChanged();
    const taskId = getValues("task_id");
    if (getValues("scope") === "batch" && taskId && taskId !== NONE) setBulkPreview(null);
  }

  /** handleSubmit error path: validation blocked the save. If any failing
   *  field lives inside the collapsed Advanced section, its message (and the
   *  input react-hook-form wants to focus) is not rendered by the browser, so
   *  the click would otherwise appear to do nothing. Open the section so the
   *  errors are visible; runs on every failed submit, so re-closing it and
   *  retrying cannot regress into the silent state. */
  function revealCollapsedErrors(submissionErrors: FieldErrors<EventValues>) {
    if (ADVANCED_COMPLIANCE_FIELDS.some((field) => submissionErrors[field] !== undefined)) {
      setAdvancedOpen(true);
    }
  }

  /** Prefill scope/target/type/product from a linked VACCINE/DEWORMING duty
   *  (v1 behaviour + product/disease hints). */
  function applyTask(taskIdStr: string) {
    penRepeatChanged();
    // hfu-16: a linked duty is the farm's own dose, never the seller's.
    setValue("given_before_purchase", false);
    if (taskIdStr === NONE) {
      clearLinkedTaskPrefill(true);
      return;
    }
    // Switching directly from one duty to another must not leave the first
    // duty's inferred product or disease attached to the second one.
    if (appliedPrefillRef.current) clearLinkedTaskPrefill();
    setValue("task_id", taskIdStr);
    const task = linkableHealthTasks.find((t) => String(t.id) === taskIdStr);
    if (!task) return;
    const applied: NonNullable<typeof appliedPrefillRef.current> = {};
    if (task.animal_id) {
      applied.scope = "animal";
      changeScope("animal", true);
      setValue("animal_id", String(task.animal_id));
    } else if (task.purchase_batch_id) {
      applied.scope = "batch";
      changeScope("batch", true);
      setValue("purchase_batch_id", String(task.purchase_batch_id));
    } else {
      // Herd-level round duty: the backend links the form with the task
      // alone precisely so the operator picks the scope, and its only
      // sanctioned close path is a bucket-scoped round event (an animal
      // event is 422'd, and the batch-scope preview refuses a task whose
      // batch is not the target). Default to bucket instead of the form's
      // animal default, which would be a guaranteed 422 on submit.
      applied.scope = "bucket";
      changeScope("bucket", true);
    }
    if (task.category === "VACCINE" || task.category === "DEWORMING") {
      applied.type = task.category;
      setValue("type", task.category);
      // Prefill product/disease from the duty title so the recorded event
      // matches the vaccination templates. Don't overwrite text
      // the user already typed.
      const hints = taskPrefill(task);
      if (hints.product_name && !(getValues("product_name") ?? "").trim()) {
        applied.product_name = hints.product_name;
        setValue("product_name", hints.product_name);
      }
      if (hints.disease_target && !(getValues("disease_target") ?? "").trim()) {
        applied.disease_target = hints.disease_target;
        setValue("disease_target", hints.disease_target);
      }
    }
    // health-06: both vaccines of a combined ET + Tetanus duty start ticked
    // (the duty is one dose of both); untick one only if it was not given.
    setValue("schedule_components", [...(combinedDutyComponents(task) ?? [])]);
    appliedPrefillRef.current = applied;
  }

  function clearLinkedTaskPrefill(resetTaskScope = false) {
    penRepeatChanged();
    setValue("task_id", NONE);
    // health-06: the vaccine ticks belong to the linked combined duty.
    setValue("schedule_components", []);
    const prev = appliedPrefillRef.current;
    // Clear before changing scope so changeScope cannot process this prefill a
    // second time. User-edited values remain untouched below.
    appliedPrefillRef.current = null;
    if (!prev) return;
    if (resetTaskScope && prev.scope && getValues("scope") === prev.scope) {
      changeScope("animal", true);
    }
    // The type the duty chose goes with it: back to no type, never a default.
    if (prev.type && getValues("type") === prev.type) setValue("type", "");
    if (holdsPrefill(getValues("product_name"), prev.product_name)) {
      setValue("product_name", "");
    }
    if (holdsPrefill(getValues("disease_target"), prev.disease_target)) {
      setValue("disease_target", "");
    }
  }

  function changeScope(nextScope: EventValues["scope"], preserveLinkedTask = false) {
    penRepeatChanged();
    setRecordError(null);
    // hfu-16: the seller's-dose box belongs to one animal's record.
    setValue("given_before_purchase", false);
    if (!preserveLinkedTask) {
      // A linked duty with an exact animal or purchase-batch scope. Keeping it
      // while the operator chooses another target makes the preview/write a
      // guaranteed 422 rather than a valid unlinked health event. A HERD-level
      // round duty is different: it imposes no target (that is why the backend
      // deep-links the form with the task alone), so switching scope must keep
      // the link — silently unlinking (the old behavior) recorded the round
      // as a stray event and left the duty PENDING forever, with a success
      // toast.
      const linkedId = getValues("task_id");
      const linked =
        linkedId && linkedId !== NONE
          ? linkableHealthTasks.find((t) => String(t.id) === linkedId)
          : undefined;
      const herdRoundLinked = Boolean(
        linked && !linked.animal_id && !linked.purchase_batch_id,
      );
      if (!herdRoundLinked) {
        clearLinkedTaskPrefill();
      }
    }
    setValue("scope", nextScope, { shouldValidate: true });
    for (const [field, fieldScope] of [
      ["animal_id", "animal"],
      ["bucket", "bucket"],
      ["purchase_batch_id", "batch"],
    ] as const) {
      if (fieldScope !== nextScope) {
        unregister(field);
        setValue(field, "");
      }
    }
  }

  function closeDeepLinkedDialog() {
    setRecordError(null);
    setBulkPreview(null);
    if (returnTo) router.push(returnTo);
    else if (hasDeepLink) router.replace("/health");
  }

  // /health/new?... redirects here: auto-open the dialog and preserve any
  // animal/batch/task context supplied by the originating workflow.
  /* eslint-disable react-hooks/set-state-in-effect -- distinct URL intents initialize a controlled dialog session */
  useEffect(() => {
    const params = new URLSearchParams(searchParamsKey);
    const taskId = positiveIdString(params.get("task_id"));
    const animalId = positiveIdString(params.get("animal_id"));
    const batchId = positiveIdString(params.get("purchase_batch_id"));
    // quarantine-v2 round B: a ward skin-parasite treatment step's record
    // link opens the quarantine pen's treatment record (bucket=QUARANTINE).
    const bucketParam = params.get("bucket");
    const presetBucket =
      bucketParam !== null && (BUCKETS as readonly string[]).includes(bucketParam) ? bucketParam : null;
    // Repair 5: the duty the pen's record is for: its goats, less those left
    // out of it.
    const dutyParam = presetBucket !== null ? positiveIdString(params.get("duty")) : null;
    const create = params.get("create") === "1";
    if (!create && !taskId && !animalId && !batchId) {
      deepLinkHydratedRef.current = null;
      return;
    }
    // medicine-register: a duty's 'Record a treatment' link presets the type
    // (and, for the day-28 litter check, the anti-coccidial programme).
    const typeParam = params.get("type");
    const presetType =
      taskId === null && typeParam !== null && ["DEWORMING", "TREATMENT", "VITAMIN"].includes(typeParam)
        ? (typeParam as EventValues["type"])
        : null;
    const programmeParam = params.get("programme");
    const presetProgramme =
      presetType === "TREATMENT" && programmeParam === ANTI_COCCIDIAL_PROGRAMME ? programmeParam : null;
    const signature = `${create ? "create" : ""}|${taskId ?? ""}|${animalId ?? ""}|${batchId ?? ""}|${presetType ?? ""}|${presetProgramme ?? ""}|${presetBucket ?? ""}|${dutyParam ?? ""}`;
    // Latch on the URL identity, not on `prefillTaskId`: that flag is cleared
    // both when resolution is consumed and when the dialog is reset. A
    // permission-query rerender must not reopen the same dismissed link, but
    // a later query-only navigation to a different link must be honored.
    if (!canManage || deepLinkHydratedRef.current === signature) return;
    deepLinkHydratedRef.current = signature;
    resetEventForm();
    // One-time mount initialization from URL params — cascading-render risk
    // doesn't apply here (runs once per distinct URL intent, not reactively to
    // the form state it writes).
    setOpen(true);
    if (animalId) {
      changeScope("animal");
      setValue("animal_id", animalId);
    }
    if (batchId) {
      changeScope("batch");
      setValue("purchase_batch_id", batchId);
    }
    if (presetBucket !== null && !animalId && !batchId) {
      changeScope("bucket");
      setValue("bucket", presetBucket as EventValues["bucket"], { shouldValidate: true });
      setTreatsTaskId(dutyParam === null ? null : Number(dutyParam));
      setTreatsBucket(presetBucket);
    }
    if (taskId) {
      setPrefillTaskId(taskId);
      setValue("task_id", taskId);
    }
    if (presetType !== null) {
      setValue("type", presetType, { shouldValidate: true });
      if (presetProgramme !== null) setValue("schedule_template_name", presetProgramme);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canManage, searchParamsKey]);
  /* eslint-enable react-hooks/set-state-in-effect */

  // Resolve the deep link through the exact task endpoint. The tab response is
  // only a fallback because it is a bounded window and cannot establish that
  // an absent id is inaccessible or stale.
  useEffect(() => {
    if (!prefillTaskId) return;
    // URL hydration and task resolution are separate effects. When navigation
    // changes task 1 -> task 2 while task 1 is unresolved, the hydration effect
    // writes task 2 first; this older effect must not then consume that newer
    // state (especially when task 2 is already cached and resolves in the same
    // effect flush).
    if (prefillTaskId !== deepLinkedTaskIdValue) return;
    const known = linkableHealthTasks.some((t) => String(t.id) === prefillTaskId);
    if (
      !known &&
      canViewTasks &&
      deepLinkedTaskId !== null &&
      !exactTaskQuery.isError &&
      !exactTaskQuery.data
    ) {
      return;
    }
    if (!known && canViewTasks && !tasksQuery.isError && !tabs) return;
    // The operator retargeted this event while the duty lookup was in flight
    // (changeScope -> clearLinkedTaskPrefill always writes task_id = NONE).
    // Consume the prefill without applying it, mirroring the `stillCurrent`
    // check the bulk-preview path below already makes. `unresolvedPrefillTask`
    // is deliberately left alone: the operator discarded this link themselves,
    // so warning that it could not be closed would be wrong.
    if (getValues("task_id") !== prefillTaskId) {
      // Intentional one-shot cleanup: consumes the resolution, nothing else.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setPrefillTaskId(null);
      return;
    }
    // Intentional one-shot URL hydration after the exact task lookup settles.
    applyTask(known ? prefillTaskId : NONE);
    // Intentional one-shot cleanup after applying the prefill (see above).
    setPrefillTaskId(null);
    setUnresolvedPrefillTask(known ? null : prefillTaskId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    prefillTaskId,
    tasksQuery.data,
    tasksQuery.isError,
    exactTaskQuery.data,
    exactTaskQuery.isError,
    canViewTasks,
    deepLinkedTaskIdValue,
  ]);

  /** The dialog's work is done: close it, reset it, and go back where a deep
   *  link came from. */
  function endRecordSession() {
    setOpen(false);
    setBulkPreview(null);
    resetEventForm();
    if (returnTo) router.push(returnTo);
    else if (hasDeepLink) router.replace("/health");
  }

  /** hfu-12: after a herd round's set with more to review, read the round
   *  again. A round whose duty is no longer pending, or with no dose left,
   *  has no next set: the dialog closes as after the last set. Only while
   *  the dialog session that saved the set is still the one on screen, with
   *  the same duty linked (a new review, a dismissal or another duty owns it
   *  now). A failed read keeps the note: the next review then says the pen
   *  or the round is finished. */
  async function closeIfRoundFinished(
    taskId: number,
    epoch: number,
    stillOwnsFarm: () => boolean,
  ) {
    try {
      const response = await healthRoundProgressApiHealthRoundsTaskIdGet(taskId, {
        limit: 1,
        offset: 0,
      });
      if (response.status !== 200) return;
      if (
        !mounted.current ||
        !stillOwnsFarm() ||
        submissionEpoch.current !== epoch ||
        getValues("task_id") !== String(taskId)
      ) return;
      const round = response.data;
      if (round.task_status !== "PENDING" || round.remaining_units === 0) endRecordSession();
    } catch {
      // Keep the note; the next review answers for the round.
    }
  }

  async function submitEvent(values: EventValues) {
    // The record button is disabled while a round edit is pending; this
    // also refuses a programmatic or racing submit of the stale cohort.
    if (roundPanelShown && roundEditPendingRef.current) return;
    // The schema refuses a record with no type (breeding-04); this narrows it.
    const eventType = values.type;
    if (eventType === "") return;
    // hfu-16: a next-due date close to the dose waits for "The vet set this
    // date" (the button waits too), reviews included: the date goes to every
    // animal of a reviewed set.
    const nextDue = nextDueKey(values);
    // health-fu-03: closing a batch duty every animal already had writes no
    // record, so its next-due date is not sent (nor asked about).
    const closingWithoutRecord =
      values.scope !== "animal" && bulkPreview !== null && closesDutyWithoutDose(bulkPreview);
    const nextDueConfirmNeeded =
      !closingWithoutRecord &&
      nextDue !== null &&
      (nextDueShortGap(values, allTemplates) !== null || nextDueRefusedKey === nextDue);
    const nextDueConfirmed = nextDueConfirmNeeded && nextDueAckKey === nextDue;
    if (nextDueConfirmNeeded && !nextDueConfirmed) return;
    let reviewedAnimalIds: number[] | undefined;
    /** herd-round-deferrals-and-spacing (R15): the left-out goats ticked
     *  'Vaccinated anyway' on this review (recorded, with their reasons). */
    let givenAnywayIds: number[] = [];
    /** quarantine-v2 (R10): the drench step's goats not drinking today. */
    let drenchLaterIds: number[] = [];
    /** The reviewed set is one part of a herd round's pen (health-05), or of
     *  an unlinked pen treatment (hfu-10). */
    let moreToReview = false;
    /** hfu-17: the reviewed set is empty because every animal of the batch
     *  already had the duty's vaccine: the record closes the duty. Repair 1
     *  (INV2): any empty set the server's predicate says closes the step. */
    let closesAlreadyDosed = false;
    /** The toast an empty close shows (why nobody was dosed). */
    let closedToastKey: MessageKey | null = null;
    /** quarantine-v2 (R10): the tags of the goats ticked 'drench later'. */
    let drenchLaterTags: string[] = [];
    /** hfu-10: the unlinked pen treatment this event is (null otherwise). */
    const repeat = penRepeatReview(
      values,
      values.include_same_day_repeats === true,
      productKindFor(values.type) !== null ? pickedProducts : [],
    );
    /** health-fu-02: the operator confirmed the vet ordered the repeat for
     *  the reviewed animals given this product in the days around. */
    let recentDoseAcknowledged = false;
    /** health-fu-03: the operator confirmed the vet ordered another ET dose
     *  for the reviewed animals that had one within 14 days, or for the
     *  record the server refused for it. */
    let etRepeatAcknowledged = false;
    const linkedDuty =
      values.task_id && values.task_id !== NONE
        ? linkableHealthTasks.find((task) => String(task.id) === values.task_id)
        : undefined;
    // health-06: a combined ET + Tetanus duty is one dose of both vaccines.
    // It closes only with both ticked as given (the button waits too); the
    // ticks go to the server, so a disease target typed in Telugu still
    // records the whole dose.
    const combinedComponents =
      linkedDuty !== undefined ? combinedDutyComponents(linkedDuty) : null;
    // quarantine-v2 (H06-PARTIAL, R24): a quarantine ET + TT step takes either
    // vaccine alone; the record then names the one given.
    const partialAllowed = linkedKeyIn(linkedDuty, QUARANTINE_PARTIAL_ET_TT_KEYS);
    if (
      combinedComponents !== null &&
      !componentsTickedEnough(combinedComponents, values.schedule_components, partialAllowed)
    ) {
      return;
    }
    const givenComponents =
      combinedComponents === null
        ? null
        : partialAllowed
          ? combinedComponents.filter((name) => (values.schedule_components ?? []).includes(name))
          : [...combinedComponents];
    const partialTarget =
      partialAllowed && givenComponents !== null && givenComponents.length === 1 ? givenComponents[0] : null;
    if (values.scope !== "animal") {
      const selectedBatchId = values.purchase_batch_id
        ? Number(values.purchase_batch_id)
        : null;
      const selectedTaskId =
        values.task_id && values.task_id !== NONE ? Number(values.task_id) : null;
      // health-fu-03: a linked batch duty's review counts the doses dated up
      // to the record's date, so it is made for the date box.
      const batchDutyDate =
        values.scope === "batch" && selectedTaskId !== null ? values.date || "" : null;
      // herd-round-deferrals-and-spacing (R22, R24): a vaccine review is
      // judged on the dose day (the record's dosed_on when later than its
      // date), and an unlinked one says what the record gives, so it leaves
      // out the goats the one deferral rule defers and says why.
      const reviewDosedOn = (medicinePayload() as { dosed_on?: string | null }).dosed_on ?? null;
      const vaccineReview: VaccineReviewIn | null =
        values.type === "VACCINE" && selectedTaskId === null
          ? {
              date: values.date || farmToday(),
              ...(reviewDosedOn ? { dosed_on: reviewDosedOn } : {}),
              ...(values.schedule_template_name?.trim()
                ? { schedule_template_name: values.schedule_template_name.trim() }
                : {}),
              ...(values.disease_target?.trim() ? { disease_target: values.disease_target.trim() } : {}),
              ...(pickedVaccineIds.length > 0
                ? { product_ids: [...pickedVaccineIds] }
                : values.product_name?.trim()
                  ? { product_name: values.product_name.trim() }
                  : {}),
            }
          : null;
      const vaccineKey = vaccineReview === null ? null : JSON.stringify(vaccineReview);
      // quarantine-v2 round B, repair 7 (R58): once the server says that somebody
      // left a goat of this batch out of a quarantine treatment, the batch's own
      // treatment review says what it gives, as a pen's does (repeat_check), so she
      // starts without her tick when it is that treatment.
      const batchTreatment =
        values.scope === "batch" && values.type === "TREATMENT"
          ? penRepeatReview(
              { ...values, scope: "bucket" },
              false,
              productKindFor(values.type) !== null ? pickedProducts : [],
            )
          : null;
      const treatmentCheck: HealthRepeatCheckIn | null =
        batchTreatment === null
          ? null
          : {
              type: batchTreatment.type,
              date: batchTreatment.date,
              ...(batchTreatment.productIds
                ? { product_ids: [...batchTreatment.productIds] }
                : { product_name: batchTreatment.product }),
            };
      const treatmentKey = treatmentCheck === null ? null : JSON.stringify(treatmentCheck);
      // herd-round-deferrals-and-spacing repair 1 (RI4): a VACCINE herd
      // round's linked review is judged on the writer's day: the record's
      // date when it is not today, or its dose day (dosed_on) when it has
      // one. A same-day review and every worm check keep their old body.
      const herdRoundVaccineLink =
        herdRoundDutyLinked && values.type === "VACCINE" && values.scope === "bucket"
        && selectedTaskId !== null;
      const herdRoundEventDate =
        herdRoundVaccineLink && ((values.date && values.date !== farmToday()) || reviewDosedOn)
          ? values.date || farmToday()
          : null;
      const herdRoundDosedOn = herdRoundEventDate !== null && reviewDosedOn ? reviewDosedOn : null;
      const reviewEventDate = batchDutyDate ?? herdRoundEventDate;
      const reviewDosedOnSent = batchDutyDate && reviewDosedOn ? reviewDosedOn : herdRoundDosedOn;
      const previewMatchesSelection =
        bulkPreview?.scope === values.scope &&
        (!herdRoundDutyLinked || bulkPreview.round_component === values.disease_target) &&
        bulkPreview.task_id === selectedTaskId &&
        samePenRepeatReview(reviewedRepeat, repeat) &&
        ((batchDutyDate === null && !herdRoundVaccineLink) || reviewedEventDate === reviewEventDate) &&
        reviewedVaccineKey === vaccineKey &&
        (reviewedTreatmentKey === null
          ? bulkPreview.leave_outs_stand !== true || treatmentKey === null
          : reviewedTreatmentKey === treatmentKey) &&
        reviewedDosedOn === reviewDosedOnSent &&
        (values.scope === "bucket"
          ? bulkPreview.bucket === values.bucket
          : bulkPreview.purchase_batch_id === selectedBatchId);
      if (!previewMatchesSelection) {
        const target: HealthBulkTargetIn =
          values.scope === "bucket"
            ? {
                scope: "bucket",
                bucket: values.bucket as HealthBulkTargetIn["bucket"],
                ...(selectedTaskId !== null ? { task_id: selectedTaskId } : {}),
                ...(dutyGoatsFor(values) !== null ? { treats_task_id: dutyGoatsFor(values) } : {}),
                // A herd round's pen can hold more animals still needing the
                // dose than one reviewed set carries (250). The round then
                // reviews and records the pen set by set (health-05); every
                // other bulk review stays one exact whole-scope snapshot.
                ...(herdRoundDutyLinked
                  ? { round_component: values.disease_target, allow_partial: true }
                  : {}),
                ...(herdRoundEventDate ? { event_date: herdRoundEventDate } : {}),
                ...(herdRoundDosedOn ? { dosed_on: herdRoundDosedOn } : {}),
                // hfu-10: an unlinked pen treatment is reviewed set by set
                // too, tracked by its type, date and product: the animals
                // already recorded with it that day drop out of the next
                // review. A second dose the same day lists them as well, so
                // nothing drops out: it is one whole set, never sets.
                ...(repeat !== null
                  ? {
                      repeat_check: {
                        type: repeat.type,
                        date: repeat.date,
                        // medicine-register: picked products stand for
                        // their canonical name.
                        ...(repeat.productIds
                          ? { product_ids: [...repeat.productIds] }
                          : { product_name: repeat.product }),
                      },
                      include_same_day_repeats: repeat.include,
                      allow_partial: !repeat.include,
                    }
                  : {}),
                ...(vaccineReview !== null ? { vaccine: vaccineReview } : {}),
              }
            : {
                scope: "batch",
                purchase_batch_id: selectedBatchId,
                ...(selectedTaskId !== null ? { task_id: selectedTaskId } : {}),
                // health-fu-03: the record's date, when the box has one.
                ...(batchDutyDate ? { event_date: batchDutyDate } : {}),
                ...(reviewDosedOnSent ? { dosed_on: reviewDosedOnSent } : {}),
                ...(vaccineReview !== null ? { vaccine: vaccineReview } : {}),
        };
        setRecordError(null);
    const epoch = ++submissionEpoch.current;
        const cohortAtReview = cohortEpoch.current;
        const stillOwnsFarm = captureFarmScope();
        /** hfu-12: this review is the next set of a herd round's pen whose
         *  last set was just saved (its note is on screen). */
        const continuingSet =
          herdRoundDutyLinked &&
          savedChunk !== null &&
          savedChunk.repeat === null &&
          values.scope === "bucket" &&
          savedChunk.taskId === (values.task_id ?? "") &&
          savedChunk.bucket === (values.bucket ?? "") &&
          savedChunk.component === (values.disease_target ?? "");
        try {
          let response = await previewMutation.mutateAsync({ data: target });
          const askForTreatment =
            response.status === 200 && response.data.leave_outs_stand === true && treatmentCheck !== null;
          if (askForTreatment) {
            response = await previewMutation.mutateAsync({ data: { ...target, treatment_check: treatmentCheck } });
          }
          if (response.status !== 200) {
            // Contract drift guard: the preview endpoint promises 200. A success
            // envelope with another status used to dead-end the first "Review targets"
            // click with zero feedback — surface it exactly like a failed preview
            // instead.
            setRecordError(t("health.toast.reviewFailed"));
            return;
          }
          const currentScope = getValues("scope");
          const currentTaskIdValue = getValues("task_id");
          const currentTaskId =
            currentTaskIdValue && currentTaskIdValue !== NONE
              ? Number(currentTaskIdValue)
              : null;
          const stillCurrent =
            mounted.current &&
            stillOwnsFarm() &&
            submissionEpoch.current === epoch &&
            cohortEpoch.current === cohortAtReview &&
            currentScope === target.scope &&
            currentTaskId === selectedTaskId &&
            response.data.task_id === selectedTaskId &&
            (!herdRoundDutyLinked || (response.data.round_component === target.round_component &&
              getValues("disease_target") === target.round_component)) &&
            // hfu-10: the type, date, product and second-dose choice the
            // review checked are still the ones on screen.
            samePenRepeatReview(
              penRepeatReview(
                getValues(),
                getValues("include_same_day_repeats") === true,
                productKindFor(getValues("type")) !== null ? pickedProducts : [],
              ),
              repeat,
            ) &&
            (target.scope === "bucket"
              ? getValues("bucket") === target.bucket
              : Number(getValues("purchase_batch_id")) === target.purchase_batch_id) &&
            (batchDutyDate === null || (getValues("date") || "") === batchDutyDate) &&
            // Repair 1 (RI4): a VACCINE herd round's review answered after the
            // date box changed is not shown.
            (!herdRoundVaccineLink || (getValues("date") || "") === (values.date || ""));
          if (stillCurrent) {
            setBulkPreview(response.data);
            setReviewedRepeat(repeat);
            setReviewedEventDate(reviewEventDate);
            setReviewedVaccineKey(vaccineKey);
            setReviewedTreatmentKey(askForTreatment ? treatmentKey : null);
            setReviewedDosedOn(reviewDosedOnSent);
            setSavedChunk(null);
            setFinishedPen(null);
          }
        } catch (err) {
          if (
            !mounted.current ||
            !stillOwnsFarm() ||
            submissionEpoch.current !== epoch ||
            cohortEpoch.current !== cohortAtReview
          ) return;
          // hfu-12: the next set of a pen whose last set was just saved finds
          // nobody left (400), or the round's duty is no longer pending
          // (409: finished elsewhere, or its last animals left the herd).
          // The "more to review" note is stale: say the pen, or the round,
          // is done instead of showing the refusal beside it.
          if (
            continuingSet &&
            err instanceof ApiError &&
            ((err.status === 400 && err.detail === NO_ANIMALS_MATCH_DETAIL) || err.status === 409)
          ) {
            setSavedChunk(null);
            setFinishedPen({
              taskId: values.task_id ?? "",
              bucket: values.bucket ?? "",
              component: values.disease_target ?? "",
              kind: err.status === 409 ? "round" : "pen",
            });
            return;
          }
          const message =
            err instanceof ApiError
              ? mapServerError(t, err.detail, err.status, err.code, err)
              : t("health.toast.reviewFailed");
          // Inline only: the open dialog renders this beside the submit
          // button — the same sentence as a toast read as two failures.
          setRecordError(message);
          // health-fu-02: a pen above 250 needs the product name to be
          // recorded in sets: mark the box the sentence asks for.
          if (err instanceof ApiError && err.detail === BULK_BUCKET_SCOPE_CAP_DETAIL) {
            setError("product_name", { type: "server", message }, { shouldFocus: true });
          }
        }
        return;
      }
      reviewedAnimalIds = bulkPreview.target_animal_ids;
      givenAnywayIds = givenAnywayFor.preview === bulkPreview ? givenAnywayFor.ids : [];
      drenchLaterIds =
        linkedKeyIn(linkedDuty, QUARANTINE_DRENCH_STEP_KEYS) && drenchLaterFor.preview === bulkPreview
          ? drenchLaterFor.ids.filter((id) => bulkPreview.target_animal_ids.includes(id))
          : [];
      moreToReview = (herdRoundDutyLinked || repeat !== null) && bulkPreview.has_more === true;
      closesAlreadyDosed = closesDutyWithoutDose(bulkPreview) && givenAnywayIds.length === 0;
      closedToastKey = closesAlreadyDosed ? dutyClosedToastKey(bulkPreview) : null;
      drenchLaterTags = bulkPreview.target_animals
        .filter((animal) => drenchLaterIds.includes(animal.id))
        .map((animal) => animal.tag_number);
      // health-fu-02: an empty review (every animal of the pen already has
      // it recorded) has nothing to record; the button waits too. Only a
      // batch duty whose animals all had its vaccine closes with an empty set.
      if (reviewedAnimalIds.length === 0 && givenAnywayIds.length === 0 && !closesAlreadyDosed) return;
      // health-fu-02: listed animals given this product in the days around
      // wait for the vet's tick on this very review (the button waits too).
      if ((bulkPreview.recent_doses ?? []).length + (bulkPreview.early_repeats ?? []).length > 0) {
        if (recentDoseAckFor !== bulkPreview) return;
        recentDoseAcknowledged = true;
      }
      // health-fu-03: so do listed animals that had an ET dose within 14 days
      // of this record giving ET.
      if ((bulkPreview.recent_et_doses ?? []).length > 0) {
        if (etRepeatAckFor !== bulkPreview) return;
        etRepeatAcknowledged = true;
      }
      // health-fu-03: a duty is closed on or after its due date only (the
      // server refuses an earlier record); the button waits too.
      if (closesAlreadyDosed && linkedDuty !== undefined
        && linkedDuty.due_date > (values.date || farmToday())) return;
    }
    // health-fu-03: a record the server refused as a second ET dose waits for
    // the vet's tick on that very record (the button waits too).
    // health-fu-03: so does a one-animal record the check found a recent ET
    // dose for (etCheckDoses), before it was ever sent.
    const etKey = etRepeatKey(values, pickedVaccineIds);
    // Repair 5: so does a record refused as a repeat within 14 days.
    const earlyKey = earlyRepeatKey(values, medicineCurrent.productIds);
    if (!recentDoseAcknowledged && earlyRefused?.key === earlyKey) {
      if (earlyAckKey !== earlyKey) return;
      recentDoseAcknowledged = true;
    }
    // medicine-register: the answers the medicine check (and the dose day)
    // wait for hold the write, as the button does (a programmatic submit too).
    if (medicineSaveBlocked) return;
    if (
      !etRepeatAcknowledged &&
      etKey !== null &&
      (etRepeatRefusedKey === etKey || (etRepeatChecked && currentEtKey === etKey))
    ) {
      if (etRepeatAckKey !== etKey) return;
      etRepeatAcknowledged = true;
    }
    const payload: HealthEventIn = {
      scope: values.scope,
      animal_id:
        values.scope === "animal" && values.animal_id ? Number(values.animal_id) : null,
      bucket:
        values.scope === "bucket" && values.bucket
          ? (values.bucket as HealthEventIn["bucket"])
          : null,
      purchase_batch_id:
        values.scope === "batch" && values.purchase_batch_id
          ? Number(values.purchase_batch_id)
          : null,
      // hfu-10: a pen treatment is recorded for the date its review checked.
      date: values.date || repeat?.date || null,
      type: eventType,
      product_name: values.product_name?.trim() || null,
      disease_target: partialTarget ?? (values.disease_target?.trim() || null),
      dose: values.dose?.trim() || null,
      route: values.route && values.route !== NONE ? (values.route as HealthEventInRoute) : null,
      vet_name: values.vet_name?.trim() || null,
      cost: values.cost ? Number(values.cost) : null,
      // health-fu-03: closing a duty every animal already had writes no
      // record: the boxes it disables are not sent.
      next_due_date: closesAlreadyDosed ? null : values.next_due_date || null,
      schedule_template_name: values.schedule_template_name?.trim() || null,
      next_due_authority: closesAlreadyDosed ? null : values.next_due_authority?.trim() || null,
      product_lot: closesAlreadyDosed ? null : values.product_lot?.trim() || null,
      product_manufactured_on: values.product_manufactured_on || null,
      product_expires_on: values.product_expires_on || null,
      vaccine_valid_until: values.vaccine_valid_until || null,
      certificate_number: values.certificate_number?.trim() || null,
      official_tag_number: values.official_tag_number?.trim() || null,
      administered_by: values.administered_by?.trim() || null,
      withdrawal_until: closesAlreadyDosed ? null : values.withdrawal_until || null,
      suspected_scheduled_disease: values.suspected_scheduled_disease,
      authority_notified_at: values.suspected_scheduled_disease
        ? values.authority_notified_at || null
        : null,
      isolation_started_at: values.suspected_scheduled_disease
        ? values.isolation_started_at || null
        : null,
      notes: closesAlreadyDosed ? null : values.notes?.trim() || null,
      task_id: values.task_id && values.task_id !== NONE ? Number(values.task_id) : null,
      // health-06: the combined duty's vaccines, ticked as given.
      ...(givenComponents !== null ? { schedule_components: givenComponents } : {}),
      // medicine-register: a goat answered 'Not given: leave out' is not on
      // the record.
      expected_animal_ids:
        reviewedAnimalIds === undefined
          ? undefined
          : [
              ...reviewedAnimalIds.filter(
                (id) =>
                  !medicineCurrent.leftOut.includes(id) &&
                  !drenchLaterIds.includes(id) &&
                  !notAskedAgain.includes(id),
              ),
              ...givenAnywayIds,
            ],
      // quarantine-v2 (R10): the drench step's goats not drinking today are
      // left out and listed on tomorrow's drench catch-up.
      ...(drenchLaterIds.length > 0 ? { drench_later_ids: drenchLaterIds } : {}),
      // herd-round-deferrals-and-spacing (R15): the goats the one deferral
      // rule left out that were vaccinated anyway (a camp team, the vet's
      // order); each is saved with the reasons it overrode.
      ...(givenAnywayIds.length > 0 ? { vaccine_deferral_given_ids: givenAnywayIds } : {}),
      ...(values.scope === "animal" && animalGivenAnyway && values.animal_id && values.type === "VACCINE"
        ? { vaccine_deferral_given_ids: [Number(values.animal_id)] }
        : {}),
      ...medicinePayload(),
      // hfu-10: the operator ticked "a second dose the same day" for this
      // review; without it the server refuses an animal recorded already.
      ...(repeat?.include ? { same_day_repeat_acknowledged: true } : {}),
      // health-fu-02: the operator ticked "The vet ordered this repeat" for
      // the animals this review flagged; without it the server refuses them.
      ...(recentDoseAcknowledged ? { recent_dose_acknowledged: true } : {}),
      // hfu-16: the operator confirmed the vet set this close next-due date.
      ...(nextDueConfirmed ? { next_due_short_acknowledged: true } : {}),
      // health-fu-03: the operator confirmed the vet ordered another ET dose.
      // health-fu-03: the vet ordered another ET dose, or it was already
      // given without the vet's order (saved, and the vet gets a check).
      ...(etRepeatAcknowledged
        ? etRepeatAnswer === "given"
          ? { et_repeat_already_given: true }
          : { et_repeat_acknowledged: true }
        : {}),
      // hfu-16: a dose the seller gave, dated before the purchase date. Sent
      // only while its box applies (one animal, vaccine or deworming, no
      // linked duty; health-fu-04: a bought animal, dated before its purchase).
      ...(beforePurchaseShownFor(values, purchaseDateOf(values.animal_id)) &&
      values.given_before_purchase === true
        ? {
            given_before_purchase: true,
            // quarantine-v2 (R9 (3)): the seller's card was seen (a vaccine).
            ...(values.type === "VACCINE" && values.seller_card_seen === true ? { seller_card_seen: true } : {}),
          }
        : {}),
    };
    setRecordError(null);
    const epoch = ++submissionEpoch.current;
    const stillOwnsFarm = captureFarmScope();
    // medicine-fu-01: the recheck window of the tick question this write
    // answers (the ready check's), for the toast after the save.
    const tickRecheck =
      payload.tick_check &&
      (payload.tick_check.answer === "COUNTED" || payload.tick_check.answer === "NOT_COUNTED") &&
      medicineCheck?.tick_check?.asked
        ? { from: medicineCheck.tick_check.recheck_from, to: medicineCheck.tick_check.recheck_to }
        : null;
    try {
      const response = await recordMutation.mutateAsync({ data: payload });
      const recordedCount = response.status === 201 ? response.data.length : 0;
      // The request itself retained its original X-Farm-Id. If ownership has
      // since crossed a farm boundary, none of this old farm's completion may
      // affect the new farm's UI, cache, toast stream, or route.
      if (!stillOwnsFarm()) return;
      // The write happened, so confirm it and refresh the farm views
      // even if this dialog session is already over on the SAME farm.
      toast.success(
        // A herd round's set says its list still has animals needing the
        // dose; a pen treatment's set (hfu-10) says so in the dialog's note.
        closesAlreadyDosed && recordedCount === 0
          ? t(closedToastKey ?? "health.toast.dutyClosedAlreadyDosed")
          : drenchLaterTags.length > 0 && recordedCount === 0
          ? t("health.toast.drenchLaterOnly", { tags: drenchLaterTags.join(", ") })
          : moreToReview && repeat === null
          ? t("health.toast.chunkRecorded", { count: recordedCount })
          : values.scope === "animal"
            ? t("health.toast.recorded")
            : recordedCount === 1
              ? t("health.toast.recordedForOne", { count: recordedCount })
              : t("health.toast.recordedForMany", { count: recordedCount }),
      );
      invalidateFarmData(queryClient);
      // medicine-fu-01 (pa-22 part 4, P2 step 11): every goat this record
      // keeps from sale is spray-marked until its 'Not for sale until' date;
      // the toast stays until closed. A hold that has already ended, or none,
      // shows no toast.
      const holds = [
        ...new Set(
          (response.status === 201 && Array.isArray(response.data) ? response.data : [])
            .map((row) => row.withdrawal_until)
            .filter((until): until is string => typeof until === "string" && until >= farmToday()),
        ),
      ].sort();
      if (holds.length > 0) {
        const latest = holds[holds.length - 1] as string;
        toast.warning(
          holds.length === 1
            ? t("health.medicine.toast.sprayMark", { date: formatDate(latest) })
            : t("health.medicine.toast.sprayMarkMixed", { date: formatDate(latest) }),
          { duration: Number.POSITIVE_INFINITY, closeButton: true },
        );
      }
      // medicine-fu-01 (pa-27 part 2): a counted, or uncounted, pen tick
      // treatment has its recheck on the vet's list.
      if (tickRecheck !== null) {
        toast.message(
          t("health.medicine.toast.tickRecheckDue", {
            from: formatDate(tickRecheck.from),
            to: formatDate(tickRecheck.to),
          }),
          { duration: Number.POSITIVE_INFINITY, closeButton: true },
        );
      }
      // medicine-register: name the goats left out for their marks, with the
      // drug each mark names, so each is given its substitute and recorded
      // on her own; and the goats left out in the products-given editor, to
      // be recorded on their own records.
      const leftOutAnimals = (bulkPreview?.target_animals ?? []).filter((animal) =>
        medicineCurrent.leftOut.includes(animal.id),
      );
      const markedTags = leftOutAnimals
        .filter((animal) => (medicineCurrent.leftOutMarks[animal.id] ?? []).length > 0)
        .map(
          (animal) =>
            `${animal.tag_number} (${substanceList(t, medicineCurrent.leftOutMarks[animal.id] ?? [])})`,
        );
      const plainTags = leftOutAnimals
        .filter((animal) => (medicineCurrent.leftOutMarks[animal.id] ?? []).length === 0)
        .map((animal) => animal.tag_number);
      if (values.scope !== "animal" && markedTags.length > 0) {
        toast.message(t("health.medicine.leftOutNote", { tags: markedTags.join(", ") }));
      }
      if (values.scope !== "animal" && plainTags.length > 0) {
        toast.message(t("health.medicine.leftOutPlainNote", { tags: plainTags.join(", ") }));
      }
      // Beyond this point everything mutates dialog state. If the operator
      // dismissed this dialog and opened a new one, closing and resetting now
      // would wipe what they have since typed, and the navigation below would
      // be a second one on top of the dismissal's own.
      if (!mounted.current || submissionEpoch.current !== epoch) return;
      if (moreToReview) {
        // More of this pen still needs the dose (health-05), or is not yet
        // recorded for this pen treatment (hfu-10). Keep the dialog with its
        // duty, pen, component and event details (product, lot, withdrawal,
        // next due) for the next set: the animals just recorded drop out of
        // the next review, which the operator checks before confirming it
        // like any other. The cost is the one exception: each record books
        // its total as one expense, so carrying it into the next set would
        // book the same money twice without anyone typing it.
        const costCleared = Boolean(values.cost?.trim());
        if (costCleared) setValue("cost", "");
        // hfu-10: the sets are tracked by their date. A blank date box means
        // today, and a next set reviewed after midnight would then list the
        // animals just recorded again: show the set's date in the box.
        if (repeat !== null && !values.date) setValue("date", repeat.date);
        setBulkPreview(null);
        setFinishedPen(null);
        setSavedChunk({
          count: recordedCount,
          taskId: values.task_id ?? "",
          bucket: values.bucket ?? "",
          component: values.disease_target ?? "",
          repeat,
          costCleared,
        });
        // hfu-12: a herd round's set: the round may have finished with it
        // (the pen's last animals recorded elsewhere meanwhile, or gone from
        // the herd). Ask the round; if nothing is left, close as after the
        // last set rather than ask for a set that does not exist.
        if (repeat === null && values.task_id && values.task_id !== NONE) {
          void closeIfRoundFinished(Number(values.task_id), epoch, stillOwnsFarm);
        }
        return;
      }
      endRecordSession();
    } catch (err) {
      if (
        !mounted.current ||
        !stillOwnsFarm() ||
        submissionEpoch.current !== epoch
      ) return;
      if (values.scope !== "animal") setBulkPreview(null);
      // hfu-16: the server found the next-due date close to the dose (its
      // threshold, whatever the programme list said): show the box for it.
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        err.detail === NEXT_DUE_SHORT_GAP_DETAIL
      ) {
        setNextDueRefusedKey(nextDue);
      }
      // health-fu-03: the server found a second ET dose within 14 days: show
      // the vet's box for this record.
      if (err instanceof ApiError && isEtRepeatRefusal(err.detail, err.status, err)) {
        setEtRepeatRefusedKey(etKey);
      }
      // Repair 5 (S6): the same kind of treatment within 14 days: show the
      // last one, the next good day and the vet's box for this record.
      if (err instanceof ApiError && err.reason === "RECENT_DOSE") {
        const rows = earlyRefusalRows(err.params);
        if (rows.length > 0) {
          setEarlyRefused({ key: earlyKey, rows });
          setEarlyAckKey(null);
        }
      }
      // herd-round-deferrals-and-spacing: the server found a goat the one
      // deferral rule leaves out (the review was cleared above): a one-animal
      // record reads the check again, so the reason and the tick show.
      if (err instanceof ApiError && err.reason === "VACCINE_DEFERRED") {
        void queryClient.invalidateQueries({ queryKey: ["vaccine-deferral-check"] });
      }
      // medicine-register: a caution, a banned drug or alternatives the
      // server found under its locks: read the check again for the answers.
      if (
        err instanceof ApiError &&
        [
          "MEDICINE_CAUTION",
          "PROHIBITED_MEDICINE",
          "MEDICINE_ALTERNATIVES",
          "WITHDRAWAL_BELOW_RULE",
          // medicine-fu-01: the paperwork and the tick question.
          "PRESCRIPTION_REQUIRED",
          "TICK_CHECK_REQUIRED",
          "TICK_CHECK_GOATS",
          "TICK_RECHECK_WINDOW",
        ].includes(err.reason ?? "")
      ) {
        void queryClient.invalidateQueries({ queryKey: ["medicine-check"] });
      }
      // A 422's per-field issues land inline on their inputs (the aria
      // wiring already renders those); only issues that match no form field
      // degrade to the banner + toast. Same collapsed-section rule as the
      // client-side invalid-submit path: an inline error hidden inside the
      // Advanced <details> must force it open or the save looks dead.
      const mappedFields: string[] = [];
      const unmapped = applyApiValidationToForm(
        err,
        (field, message) => {
          mappedFields.push(field);
          setError(field as FieldPath<EventValues>, { type: "server", message });
        },
        EVENT_FORM_FIELDS,
      );
      if (
        mappedFields.some((field) =>
          (ADVANCED_COMPLIANCE_FIELDS as readonly string[]).includes(field),
        )
      ) {
        setAdvancedOpen(true);
      }
      // health-fu-04: the server refused the seller's box (no purchase date,
      // or not a date before it): look the animal's purchase date up again,
      // so the box follows what the server holds.
      if (
        err instanceof ApiError &&
        err.detail === GIVEN_BEFORE_PURCHASE_DATE_DETAIL &&
        values.scope === "animal"
      ) {
        void sellerAnimalQuery.refetch();
      }
      if (mappedFields.length === 0) {
        const message =
          err instanceof ApiError
            ? // hfu-16: the seller's-dose box is on screen for this record: check
              // the date, or tick it for a seller's dose. Anywhere else (a pen,
              // a batch, a treatment, a linked duty, a farm-born animal) the
              // mapping names the animal (health-fu-04).
              HEALTH_BEFORE_PURCHASE_PATTERN.test(err.detail) &&
              beforePurchaseShownFor(values, purchaseDateOf(values.animal_id))
              ? t("serverErrors.healthBeforePurchase")
              : mapServerError(t, err.detail, err.status, err.code, err)
            : t("health.toast.saveFailed");
        // Inline only (the dialog owns the failure surface; see the review
        // path above).
        setRecordError(message);
      } else if (unmapped.length > 0) {
        const message = unmapped.map((issue) => issue.msg).join("; ");
        setRecordError(message);
      }
    }
  }

  async function onSubmit(values: EventValues) {
    await eventSubmission.run(() => submitEvent(values));
  }

  if (eventsQuery.isLoading || !eventPayload) {
    if (eventsQuery.isError) {
      return (
        <div role="alert" className="space-y-3 rounded-lg border border-destructive/40 p-4">
          <p className="text-sm text-destructive">
            {eventsQuery.error instanceof ApiError
              ? mapServerError(t, eventsQuery.error.detail, eventsQuery.error.status, eventsQuery.error.code)
              : t("health.events.loadFailed")}
          </p>
          <Button type="button" variant="outline" onClick={() => void eventsQuery.refetch()}>
            {t("health.events.retry")}
          </Button>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("health.page.title")}
          description={t("health.page.description")}
        />
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("health.page.loading")}</span>
          {/* Mirrors the mounted page: the schedule picker card above the
           * event-log table region. */}
          <div className="space-y-6">
            <CardSkeleton lines={2} />
            <TableSkeleton rows={6} columns={6} />
          </div>
        </div>
      </div>
    );
  }

  // The confirm label only reads this when scope is non-animal AND a preview
  // is live; the hoist keeps that reachability explicit (an eager read with
  // optional chaining would mask a null dereference instead of pinning it).
  // medicine-register: the Confirm count leaves out the goats answered 'Not
  // given: leave out' (they are not written).
  const previewCount =
    scope !== "animal" && bulkPreview !== null
      ? bulkPreview.target_count -
        bulkPreview.target_animal_ids.filter(
          (id) => medicineCurrent.leftOut.includes(id) || notAskedAgain.includes(id),
        ).length
      : 0;
  /** hfu-17: a batch duty's review of the animals that already had its
   *  vaccine: left out of the record, or (ET + Tetanus) kept and marked. */
  const alreadyDosed = scope !== "animal" && bulkPreview !== null ? bulkPreview.already_dosed ?? [] : [];
  const leftOutDoses = alreadyDosed.filter((dose) => dose.left_out);
  /** The kept animals' earlier doses, per animal: the herd's ET (hfu-17) and
   *  a pregnant arrival's pre-kidding ET + TT (health-fu-03). */
  const markedDoses = new Map<number, AlreadyDosedOut[]>();
  for (const dose of alreadyDosed) {
    if (dose.left_out) continue;
    markedDoses.set(dose.animal_id, [...(markedDoses.get(dose.animal_id) ?? []), dose]);
  }
  const closingAlreadyDosed = scope !== "animal" && bulkPreview !== null && closesDutyWithoutDose(bulkPreview)
    && !(givenAnywayFor.preview === bulkPreview && givenAnywayFor.ids.length > 0);
  /** quarantine-v2: the reviewed duty when it is a quarantine step: a drench
   *  step ticks the goats not drinking today (R10), and a booster step's
   *  marks say her earlier dose came from another list. */
  const reviewLinkedTask =
    scope !== "animal" && bulkPreview !== null && bulkPreview.task_id != null
      ? linkableHealthTasks.find((task) => task.id === bulkPreview.task_id)
      : undefined;
  const reviewDrenchStep = linkedKeyIn(reviewLinkedTask, QUARANTINE_DRENCH_STEP_KEYS);
  const reviewBoosterStep = linkedKeyIn(reviewLinkedTask, QUARANTINE_BOOSTER_STEP_KEYS);
  const drenchLater = drenchLaterFor.preview === bulkPreview ? drenchLaterFor.ids : [];
  /** quarantine-v2: the batch's goats this step's list leaves out and why
   *  (ALREADY_DOSED is hfu-17's left-out line above). */
  const notListed = (scope !== "animal" && bulkPreview !== null ? bulkPreview.not_listed ?? [] : [])
    .filter((row) => row.reason !== "ALREADY_DOSED");
  /** herd-round-deferrals-and-spacing: the goats this review left out, and
   *  those ticked 'Vaccinated anyway' on it. */
  const reviewDeferred = scope !== "animal" && bulkPreview !== null ? bulkPreview.deferred ?? [] : [];
  /** The review's goats a 'Not fit today' mark left out (R29: their marks
   *  stay voidable from this review). */
  const reviewFitnessLeftOut = [
    ...new Set(reviewDeferred.filter((row) => row.reason === "FITNESS").map((row) => row.animal_id)),
  ];
  const givenAnyway = givenAnywayFor.preview === bulkPreview ? givenAnywayFor.ids : [];
  /** health-fu-03: the listed pregnant does' marks, per animal. */
  const pregnancyNotesByAnimal = new Map<number, NonNullable<HealthBulkTargetPreviewOut["pregnancy_notes"]>>();
  for (const note of scope !== "animal" && bulkPreview !== null ? bulkPreview.pregnancy_notes ?? [] : []) {
    pregnancyNotesByAnimal.set(note.animal_id, [...(pregnancyNotesByAnimal.get(note.animal_id) ?? []), note]);
  }
  /** health-fu-03: the listed animals with an ET dose within 14 days of a
   *  record giving ET; the record waits for the vet's tick. */
  const recentEtDoses = scope !== "animal" && bulkPreview !== null ? bulkPreview.recent_et_doses ?? [] : [];
  const recentEtByAnimal = new Map(recentEtDoses.map((dose) => [dose.animal_id, dose] as const));
  /** health-08-worm-checks (H08-GAP): the listed animals with a drench and a
   *  PPR, Goat Pox, FMD, HS or CCPP dose less than a week apart. A note only:
   *  the record is never held for it. */
  const drenchGaps = scope !== "animal" && bulkPreview !== null ? bulkPreview.drench_vaccine_gaps ?? [] : [];
  const drenchGapByAnimal = new Map(drenchGaps.map((gap) => [gap.animal_id, gap] as const));
  const currentEtKey = etRepeatKey({
    scope,
    animal_id: wAnimalId,
    bucket: wBucket,
    purchase_batch_id: wPurchaseBatchId,
    task_id: wTaskId,
    type: wType,
    date: wDate,
    schedule_template_name: wTemplateName,
    disease_target: wDiseaseTarget,
    product_name: wProductName,
  }, pickedVaccineIds);
  const etRepeatReviewed = recentEtDoses.length > 0;
  /** health-fu-03: a one-animal record the check found a recent ET dose for. */
  const etRepeatChecked = scope === "animal" && currentEtKey !== null && etCheckDoses.length > 0;
  const etRepeatShown =
    etRepeatReviewed ||
    etRepeatChecked ||
    (currentEtKey !== null && etRepeatRefusedKey === currentEtKey);
  const etRepeatAcked = etRepeatReviewed
    ? bulkPreview !== null && etRepeatAckFor === bulkPreview
    : etRepeatShown && etRepeatAckKey === currentEtKey;
  /** health-fu-03: tick (or untick) one of the two answers for the review or
   *  record on screen; ticking one unticks the other. */
  function answerEtRepeat(answer: EtRepeatAnswer, checked: boolean) {
    setRecordError(null);
    // Unticking the box that is not the answer given changes nothing.
    if (!checked && etRepeatAnswer !== answer) return;
    if (checked) setEtRepeatAnswer(answer);
    if (etRepeatReviewed) {
      setEtRepeatAckFor(checked ? bulkPreview : null);
    } else {
      setEtRepeatAckKey(checked ? currentEtKey : null);
    }
  }
  /** The tick waits before a write only: a pen refused for it is reviewed
   *  again first. */
  const etRepeatBlocking =
    etRepeatShown && !etRepeatAcked && (scope === "animal" || bulkPreview !== null);
  /** health-fu-03: the linked duty on screen, and whether closing it with no
   *  record would be dated before it is due (the server refuses that). */
  const linkedFormTask = wTaskId && wTaskId !== NONE
    ? linkableHealthTasks.find((task) => String(task.id) === wTaskId)
    : undefined;
  /** kidding-litter-and-colostrum (register Q6): a kid's early ET dose, whose
   *  booster the server dates 28 days later when the next-due date is left
   *  empty: the kid's duty linked, one animal with a pending early-ET duty,
   *  or a pen review that lists such a kid. */
  const kidEarlyEtLinked = linkedFormTask?.title_key === KID_EARLY_ET_KEY;
  const kidEarlyEtHint =
    wType === "VACCINE" &&
    (kidEarlyEtLinked ||
      (scope === "animal" &&
        Boolean(wAnimalId) &&
        kidEarlyEtPendingIds.has(String(wAnimalId))) ||
      (scope !== "animal" &&
        bulkPreview !== null &&
        bulkPreview.target_animals.some((a) => kidEarlyEtPendingIds.has(String(a.id)))));
  /** dated-repeats-and-young-stock-guards (register KNOWN-GAP): with the
   *  next-due date empty the server dates an ET dose of a meat male or a
   *  young female by the farm protocol, on the 1st of a month. One animal:
   *  the ET check's answer for the record on screen (never an earlier
   *  answer); a pen: its review's animals the record would date. Shown only
   *  while the date is empty (a typed date is the vet's). */
  const etProtocolNextDue =
    scope === "animal" &&
    wType === "VACCINE" &&
    !wNextDueDate &&
    etCheckSettled &&
    !etCheckQuery.isFetching &&
    etCheckQuery.data?.status === 200
      ? etCheckQuery.data.data.protocol_next_due ?? null
      : null;
  const etProtocolHint =
    etProtocolNextDue === null
      ? null
      : etProtocolNextDue.basis === "early_course"
        ? t("health.form.etProtocolNextDueHintEarlyCourse", {
            date: formatDate(etProtocolNextDue.next_due_date),
            age_months: etProtocolNextDue.age_months ?? 2,
          })
        : t(
            etProtocolNextDue.group === "finisher"
              ? "health.form.etProtocolNextDueHintFinisher"
              : "health.form.etProtocolNextDueHintGrower",
            {
              date: formatDate(etProtocolNextDue.next_due_date),
              months: etProtocolNextDue.months ?? 4,
            },
          );
  const etProtocolPenHint =
    scope !== "animal" &&
    wType === "VACCINE" &&
    !wNextDueDate &&
    bulkPreview !== null &&
    (bulkPreview.protocol_next_dues ?? []).length > 0;
  /** dated-repeats-and-young-stock-guards (register CAL-FMD (3) read either
   *  way round, R33; repair 1, R38, R40): the spacing warnings, read from the
   *  record's own programmes on its dose day: an ET, tetanus or Black
   *  Quarter record with an FMD dose less than a week from it, an FMD record
   *  with such a dose less than a week after it, a PPR or goat pox record
   *  with another live dose less than 4 weeks from it. Warnings only: the
   *  record is never held for them. The one-animal FMD lines are hidden when
   *  the deferral check already holds the pair (FMD_CLOSTRIDIAL_SPACING): the
   *  refusal says it. */
  const etCheckAnswer =
    scope === "animal" &&
    etCheckSettled &&
    !etCheckQuery.isFetching &&
    etCheckQuery.data?.status === 200
      ? etCheckQuery.data.data
      : null;
  const spacingHeldOne = animalDeferrals.some((row) => row.reason === "FMD_CLOSTRIDIAL_SPACING");
  const fmdNearOne = etCheckAnswer && !spacingHeldOne ? etCheckAnswer.fmd_doses_near ?? [] : [];
  const clostridialAfterOne =
    etCheckAnswer && !spacingHeldOne ? etCheckAnswer.clostridial_doses_after ?? [] : [];
  const liveDoseNearOne = etCheckAnswer ? etCheckAnswer.live_doses_near ?? [] : [];
  const fmdNearPen =
    scope !== "animal" && bulkPreview !== null ? bulkPreview.fmd_doses_near ?? [] : [];
  const clostridialAfterPen =
    scope !== "animal" && bulkPreview !== null ? bulkPreview.clostridial_doses_after ?? [] : [];
  const liveDoseNearPen =
    scope !== "animal" && bulkPreview !== null ? bulkPreview.live_doses_near ?? [] : [];
  /** dated-repeats-and-young-stock-guards: a date typed on a kids' first
   *  vaccinations round becomes every recorded kid's next due date. */
  const firstDoseRoundDateTyped =
    wType === "VACCINE" &&
    Boolean(wNextDueDate) &&
    linkedFormTask?.title_key === "young_stock_first_dose_round";
  const closeNotDue =
    scope !== "animal" &&
    bulkPreview !== null &&
    (closingAlreadyDosed || legacyClosesWithoutDose(bulkPreview)) &&
    linkedFormTask !== undefined &&
    linkedFormTask.due_date > (wDate || farmToday());
  /** health-08-worm-checks round 3: the linked duty is a worm check, whose
   *  pen review warns that its Record writes a deworming for every goat it
   *  lists (exclude the goats checked and not dewormed first; round 4: only
   *  once the pen's egg count is back from the lab). */
  const wormCheckLinked = roundPanelShown && Boolean(
    linkedFormTask?.title_key && WORM_CHECK_ROUND_KEYS.has(linkedFormTask.title_key),
  );
  /** health-06: a combined ET + Tetanus duty closes only with both of its
   *  vaccines ticked as given; the button waits too. */
  const componentsBlocking =
    linkedCombinedComponents !== null &&
    !(linkedPartialAllowed
      ? linkedCombinedComponents.some((name) => (wScheduleComponents ?? []).includes(name))
      : everyComponentTicked(linkedCombinedComponents, wScheduleComponents));
  /** hfu-10: the unlinked pen treatment on screen now (null otherwise). */
  const currentRepeat = penRepeatReview(
    { scope, task_id: wTaskId, type: wType, date: wDate, product_name: wProductName },
    includeSameDayRepeats,
    productKindFor(wType) !== null ? pickedProducts : [],
  );
  const savedChunkShown =
    savedChunk !== null &&
    bulkPreview === null &&
    scope === "bucket" &&
    savedChunk.taskId === (wTaskId ?? "") &&
    savedChunk.bucket === (wBucket ?? "") &&
    savedChunk.component === (wDiseaseTarget ?? "") &&
    samePenRepeatReview(savedChunk.repeat, currentRepeat);
  /** hfu-12: the "pen or round finished" note, on the same terms. */
  const finishedPenShown =
    finishedPen !== null &&
    bulkPreview === null &&
    scope === "bucket" &&
    finishedPen.taskId === (wTaskId ?? "") &&
    finishedPen.bucket === (wBucket ?? "") &&
    finishedPen.component === (wDiseaseTarget ?? "");
  /** hfu-10: the live pen review left out animals already recorded with
   *  this product that day (null: more than the server counts). */
  const leftOutCount =
    bulkPreview !== null && reviewedRepeat !== null && !reviewedRepeat.include
      ? bulkPreview.already_recorded_count
      : 0;
  const leftOutShown = leftOutCount !== 0 && leftOutCount !== undefined;
  /** The "second dose the same day" box: offered when a pen review left
   *  animals out, and kept on screen while ticked so it can be unticked. */
  const sameDayRepeatToggleShown =
    currentRepeat !== null && (includeSameDayRepeats || leftOutShown);
  /** health-fu-02: the live review's animals with this product recorded
   *  within 7 days of its date, before or after it (a set continued another
   *  day, or a review dated back), each with its latest such dose. */
  const recentDoses = scope !== "animal" && bulkPreview !== null ? bulkPreview.recent_doses ?? [] : [];
  const recentDoseByAnimal = new Map(recentDoses.map((dose) => [dose.animal_id, dose] as const));
  /** health-fu-02: the latest of those doses. The warning and "Use <date>"
   *  name only it (each row shows its own date): a review moved to an older
   *  date would list the animals dosed after it again. */
  const latestRecentDoseDate = recentDoses.reduce<string | null>(
    (latest, dose) => (latest === null || dose.date > latest ? dose.date : latest),
    null,
  );
  /** Repair 5 (S6): the review's animals given the same kind of treatment
   *  within 14 days, each with the next good day. */
  const earlyRepeats = scope !== "animal" && bulkPreview !== null ? bulkPreview.early_repeats ?? [] : [];
  const recentDoseAcked = bulkPreview !== null && recentDoseAckFor === bulkPreview;
  const currentEarlyKey = earlyRepeatKey(
    {
      scope,
      animal_id: wAnimalId,
      bucket: wBucket,
      purchase_batch_id: wPurchaseBatchId,
      task_id: wTaskId,
      type: wType,
      date: wDate,
      product_name: wProductName,
    },
    medicineCurrent.productIds,
  );
  /** Repair 5 (R58): the review lists a shed treatment duty's own goats, each
   *  with a tick; repair 7: so does any pen or batch review holding a goat
   *  somebody left out of this treatment, who starts without hers. */
  const dutyTicks =
    scope !== "animal" && wType === "TREATMENT" && bulkPreview !== null &&
    ((scope === "bucket" && treatsTaskId !== null && wBucket === treatsBucket) || leftOutBefore.size > 0);
  /** Repair 6: a duty goat's 'Treated today': one left out last time is ticked
   *  on purpose, for this review only. */
  function tickTreated(animalId: number, on: boolean) {
    if (leftOutBefore.has(animalId)) {
      const asked = askedAgainFor.preview === bulkPreview ? askedAgainFor.ids : [];
      setAskedAgainFor({
        preview: bulkPreview,
        ids: on ? [...asked, animalId] : asked.filter((id) => id !== animalId),
      });
    }
    const out = medicineCurrent.leftOut.includes(animalId);
    if (on ? out : !out && !leftOutBefore.has(animalId)) {
      changeMedicine({
        ...medicineCurrent,
        leftOut: on
          ? medicineCurrent.leftOut.filter((id) => id !== animalId)
          : [...medicineCurrent.leftOut, animalId],
      });
    }
  }
  const earlyAsked = earlyRefused !== null && earlyRefused.key === currentEarlyKey ? earlyRefused : null;
  const recentDoseBlocking =
    (recentDoses.length + earlyRepeats.length > 0 && !recentDoseAcked) ||
    (earlyAsked !== null && earlyAckKey !== currentEarlyKey && !recentDoseAcked);
  /** health-fu-02: the live review's animals with another product of this
   *  type recorded on its date (set 2 typed another way), per product. */
  const otherProductsSameDay = (() => {
    const rows = scope !== "animal" && bulkPreview !== null
      ? bulkPreview.same_day_other_products ?? []
      : [];
    const byProduct = new Map<string, { name: string; animals: Set<number> }>();
    for (const row of rows) {
      const key = row.product_name.trim().toLowerCase();
      const entry = byProduct.get(key) ?? { name: row.product_name.trim(), animals: new Set<number>() };
      entry.animals.add(row.animal_id);
      byProduct.set(key, entry);
    }
    return [...byProduct.entries()].map(([key, entry]) => ({
      key, name: entry.name, count: entry.animals.size,
    }));
  })();
  /** health-fu-02: a bulk review listing nobody records nothing (a batch duty
   *  every animal of which already had its vaccine closes, the exception). */
  // medicine-register: every reviewed goat left out for her mark also leaves
  // nothing to record.
  const nothingToRecord =
    scope !== "animal" && bulkPreview !== null && (bulkPreview.target_count === 0 || previewCount === 0)
    && !closingAlreadyDosed;
  /** health-fu-02: an exam or a dung check has no medicine: its pen sets are
   *  tracked by the check's name. */
  const productFieldLabel =
    wType === "EXAM" || wType === "FECAL_EXAM"
      ? t("health.form.productOrCheck")
      : t("health.form.productNameLabel");
  /** hfu-16: the next-due date on screen, and whether it needs the vet's
   *  confirmation before saving. */
  const currentNextDue = {
    scope,
    animal_id: wAnimalId,
    bucket: wBucket,
    purchase_batch_id: wPurchaseBatchId,
    type: wType,
    date: wDate,
    next_due_date: wNextDueDate,
    schedule_template_name: wTemplateName,
  };
  const currentNextDueKey = nextDueKey(currentNextDue);
  const currentShortGap = nextDueShortGap(currentNextDue, allTemplates);
  const nextDueConfirmShown =
    !closingAlreadyDosed &&
    currentNextDueKey !== null &&
    (currentShortGap !== null || nextDueRefusedKey === currentNextDueKey);
  const nextDueConfirmed = nextDueConfirmShown && nextDueAckKey === currentNextDueKey;
  const nextDueConfirmBlocking = nextDueConfirmShown && !nextDueConfirmed;
  const shortGapDays =
    currentShortGap?.days ??
    (wNextDueDate ? daysBetween(wDate || farmToday(), wNextDueDate) : 0);
  // A refusal the programme list could not predict reads as the booster case
  // unless the list says the programme has no booster round.
  const shortGapBoosterRound =
    currentShortGap?.boosterRound ??
    allTemplates.find(
      (item) => item.name === (wTemplateName ?? "").trim() && item.event_type === wType,
    )?.booster_round ??
    true;
  const shortGapWarning = shortGapBoosterRound
    ? shortGapDays === 1
      ? t("health.form.nextDueShortWarningOne")
      : t("health.form.nextDueShortWarning", { days: shortGapDays })
    : shortGapDays === 1
      ? t("health.form.nextDueShortWarningRepeatOne")
      : t("health.form.nextDueShortWarningRepeat", { days: shortGapDays });
  const submitDescribedBy =
    [
      roundEditBlocking ? "round-pending-hint" : null,
      nextDueConfirmBlocking ? "next-due-short-warning" : null,
      recentDoseBlocking ? "recent-dose-warning" : null,
      etRepeatBlocking ? "et-repeat-ack-label et-repeat-given-label" : null,
      closeNotDue ? "duty-not-due-hint" : null,
      componentsBlocking ? "schedule-components-required" : null,
    ]
      .filter((id): id is string => id !== null)
      .join(" ") || undefined;
  const events = eventPayload.events;

  return (
    <div className="space-y-6">
      {eventsQuery.isError && (
        <StaleDataNotice onRetry={() => void eventsQuery.refetch()} />
      )}
      <PageHeader
        title={t("health.page.title")}
        description={t("health.page.description")}
        actions={
          <div className="flex flex-wrap gap-2">
            <Link
              href="/health/medicines"
              className={buttonVariants({ variant: "outline" })}
              data-testid="health-medicines-link"
            >
              <Pill aria-hidden="true" /> {t("health.medicine.headerLink")}
            </Link>
            <Link
              href={withReturnTo("/health/samples", "/health")}
              className={buttonVariants({ variant: "outline" })}
              data-testid="health-waiting-link"
            >
              <Hourglass aria-hidden="true" /> {t("labTest.page.waitingTitle")}
            </Link>
            {canManage && (
              <Button
                onClick={() => {
                  resetEventForm();
                  setRecordError(null);
                  setOpen(true);
                }}
              >
                <Plus aria-hidden="true" /> {t("health.addEvent")}
              </Button>
            )}
          </div>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <CalendarClock className="size-4 text-primary" />
            {t("health.schedule.cardTitle")}
          </CardTitle>
          <CardDescription>
            {t("health.schedule.cardDescription")}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-2">
          <div className="space-y-1.5">
            <Label htmlFor="schedule-animal">{t("health.schedule.viewFor")}</Label>
            <HealthAnimalPicker
              id="schedule-animal"
              value={scheduleAnimalId}
              onValueChange={setScheduleAnimalId}
              placeholder={t("health.form.animalPlaceholder")}
              dialogTitle={t("health.schedule.pickerTitle")}
              className="w-64"
            />
          </div>
          <Button
            variant="outline"
            disabled={!scheduleAnimalId}
            onClick={() =>
              router.push(
                withReturnTo(
                  `/health/schedule/${scheduleAnimalId}`,
                  `/health?schedule_animal_id=${encodeURIComponent(scheduleAnimalId)}`,
                ),
              )
            }
          >
            {t("health.schedule.view")}
          </Button>
        </CardContent>
      </Card>

      <DataTableCard
        title={t("health.log.title")}
        description={t("health.log.description")}
      >
        {events.length === 0 ? (
          <EmptyState
            icon={Syringe}
            title={t("health.log.emptyTitle")}
            description={t("health.log.emptyDescription")}
          >
            {canManage && (
              <Link href="/health/new" className={buttonVariants({ size: "sm" })}>
                {t("health.form.title")}
              </Link>
            )}
          </EmptyState>
        ) : (
          <>
            {/* Below md the 10-column log becomes a card per event — panning
             * a 900px table inside a 390px phone is not a log, it's a scroll
             * toy. Cards carry the key fields (date, type, animal, next due). */}
            <div className="space-y-2 md:hidden">
              {events.map((e) => {
                const voided = e.voided_at != null;
                // hfu-09: a voided record stays as struck history and never
                // shows a live hold, suspicion or next-due badge.
                const struck = voided ? " line-through" : "";
                return (
                <div
                  key={e.id}
                  className={`rounded-xl border bg-card p-3${voided ? " text-muted-foreground" : ""}`}
                  data-testid={`health-event-card-${e.id}`}
                  data-voided={voided ? "true" : "false"}
                >
                  <div className="flex items-center justify-between gap-2">
                    <StatusBadge status={e.type}>{enumLabel("eventType", e.type, language)}</StatusBadge>
                    <span className={`text-xs text-muted-foreground${struck}`}>{formatDate(e.date)}</span>
                  </div>
                  <p className={`mt-1 text-sm font-medium${struck}`}>
                    <EventAnimalLabel event={e} canViewAnimals={canViewAnimals} />
                  </p>
                  {voided && (
                    <p className="mt-0.5 text-xs" data-testid={`health-event-voided-card-${e.id}`}>
                      {t("health.void.voided", { reason: e.void_reason ?? "" })}
                    </p>
                  )}
                  {e.product_name && (
                    <p className={`mt-0.5 text-xs text-muted-foreground${struck}`}>{e.product_name}</p>
                  )}
                  {/* Food-safety fields must not be desktop-only: a sale
                   * withdrawal hold and the lot/expiry trail are what a phone
                   * user in the shed most needs to see. On a meat-goat farm
                   * the constraint is slaughter/sale, not milk. */}
                  {e.withdrawal_until &&
                    (voided ? (
                      <p
                        className="mt-1 text-xs line-through"
                        data-testid={`health-event-voided-hold-card-${e.id}`}
                      >
                        {t("health.notForSaleUntil", { date: formatDate(e.withdrawal_until) })}
                      </p>
                    ) : (
                      <Badge variant="destructive" className="mt-1">
                        {t("health.notForSaleUntil", { date: formatDate(e.withdrawal_until) })}
                      </Badge>
                    ))}
                  <MedicineLogLines event={e} className={`mt-0.5 text-xs text-muted-foreground${struck}`} />
                  {(e.product_lot || e.product_expires_on) && (
                    <p className={`mt-0.5 text-xs text-muted-foreground${struck}`}>
                      {e.product_lot && <>{t("health.log.lot", { lot: e.product_lot })}</>}
                      {e.product_lot && e.product_expires_on && " · "}
                      {e.product_expires_on && (
                        <>{t("health.log.expires", { date: formatDate(e.product_expires_on) })}</>
                      )}
                    </p>
                  )}
                  {e.certificate_number && (
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t("health.log.certificate", { number: e.certificate_number })}
                    </p>
                  )}
                  <p className={`mt-1 text-xs text-muted-foreground${struck}`}>
                    {e.next_due_date ? (
                      <>
                        {t("health.table.nextDue")}:{" "}
                        {voided ? formatDate(e.next_due_date) : <NextDue date={e.next_due_date} />}
                        {e.schedule_template_name && (
                          <span className="block">
                            {programmeLabel(e.schedule_template_name, language)}
                            {e.next_due_authority ? ` · ${nextDueAuthorityLabel(e.next_due_authority, t)}` : ""}
                          </span>
                        )}
                      </>
                    ) : (
                      t("health.log.noNextDue")
                    )}
                  </p>
                  {e.suspected_scheduled_disease &&
                    (voided ? (
                      <p className="mt-1 text-xs line-through">
                        {t("health.log.scheduledDiseaseSuspected")}
                      </p>
                    ) : (
                      <Badge variant="destructive" className="mt-1">
                        {t("health.log.scheduledDiseaseSuspected")}
                      </Badge>
                    ))}
                  {canVoidHealthEvent(e, voidViewer) && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="mt-2"
                      data-testid={`health-event-void-card-${e.id}`}
                      onClick={() => setVoiding(e)}
                    >
                      {t("health.void.action")}
                    </Button>
                  )}
                </div>
                );
              })}
            </div>
            <div className="hidden md:block">
            <Table className="min-w-[900px]">
            <TableHeader>
              <TableRow>
                <TableHead>{t("health.table.date")}</TableHead>
                <TableHead>{t("health.table.type")}</TableHead>
                <TableHead>{t("health.table.animal")}</TableHead>
                <TableHead>{t("health.table.product")}</TableHead>
                <TableHead>{t("health.table.target")}</TableHead>
                <TableHead>{t("health.table.dose")}</TableHead>
                <TableHead>{t("health.table.route")}</TableHead>
                <TableHead className="text-right">{t("health.table.cost")}</TableHead>
                <TableHead>{t("health.table.nextDue")}</TableHead>
                <TableHead>{t("health.table.notes")}</TableHead>
                <TableHead>{t("health.table.traceability")}</TableHead>
                <TableHead>{t("health.table.actions")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {events.map((e) => {
                const voided = e.voided_at != null;
                const struck = voided ? "line-through" : undefined;
                return (
                <TableRow
                  key={e.id}
                  data-testid={`health-event-row-${e.id}`}
                  data-voided={voided ? "true" : "false"}
                  className={voided ? "text-muted-foreground" : undefined}
                >
                  <TableCell>
                    <span className={struck}>{formatDate(e.date)}</span>
                    {voided && (
                      <span className="block text-xs" data-testid={`health-event-voided-${e.id}`}>
                        {t("health.void.voided", { reason: e.void_reason ?? "" })}
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={e.type}>{enumLabel("eventType", e.type, language)}</StatusBadge>
                  </TableCell>
                  <TableCell className={struck}>
                    <EventAnimalLabel event={e} canViewAnimals={canViewAnimals} />
                  </TableCell>
                  <TableCell className={struck}>{e.product_name ?? "—"}</TableCell>
                  <TableCell className={struck}>{e.disease_target ?? "—"}</TableCell>
                  <TableCell className={struck}>{e.dose ?? "—"}</TableCell>
                  <TableCell className={struck}>{enumLabel("adminRoute", e.route, language)}</TableCell>
                  <TableCell className={`text-right tabular-nums${voided ? " line-through" : ""}`}>
                    {formatMoney(e.cost)}
                  </TableCell>
                  <TableCell className={struck}>
                    {e.next_due_date ? (
                      <span>
                        {/* hfu-09: a voided dose sets no next due date: plain struck history. */}
                        {voided ? formatDate(e.next_due_date) : <NextDue date={e.next_due_date} />}
                        {e.schedule_template_name && (
                          <span className="mt-1 block text-xs text-muted-foreground">
                            {programmeLabel(e.schedule_template_name, language)}
                            {e.next_due_authority ? ` · ${nextDueAuthorityLabel(e.next_due_authority, t)}` : ""}
                          </span>
                        )}
                      </span>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell className={`max-w-48${voided ? " line-through" : ""}`}>
                    {e.notes ? (
                      <span title={eventNotesText(e.notes, t)} className="block truncate">
                        {eventNotesText(e.notes, t)}
                      </span>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell>
                    {/* hfu-09: a voided record holds nothing: its hold and
                     * suspicion stay as struck history, never a live badge. */}
                    <div
                      className={`min-w-48 space-y-1 text-xs${voided ? " line-through" : ""}`}
                      data-testid={voided ? `health-event-voided-hold-${e.id}` : undefined}
                    >
                      {e.suspected_scheduled_disease &&
                        (voided ? (
                          <p>{t("health.log.scheduledDiseaseSuspected")}</p>
                        ) : (
                          <Badge variant="destructive">{t("health.log.scheduledDiseaseSuspected")}</Badge>
                        ))}
                      {e.product_lot && <p>{t("health.log.lot", { lot: e.product_lot })}</p>}
                      {e.product_manufactured_on && (
                        <p>{t("health.log.manufactured", { date: formatDate(e.product_manufactured_on) })}</p>
                      )}
                      {e.product_expires_on && (
                        <p>{t("health.log.expires", { date: formatDate(e.product_expires_on) })}</p>
                      )}
                      {e.vaccine_valid_until && (
                        <p>{t("health.log.vaccineValidUntil", { date: formatDate(e.vaccine_valid_until) })}</p>
                      )}
                      {e.certificate_number && <p>{t("health.log.certificate", { number: e.certificate_number })}</p>}
                      {e.official_tag_number && <p>{t("health.log.officialTag", { tag: e.official_tag_number })}</p>}
                      {e.administered_by && <p>{t("health.log.administeredBy", { name: e.administered_by })}</p>}
                      {e.withdrawal_until && (
                        <p>{t("health.notForSaleUntil", { date: formatDate(e.withdrawal_until) })}</p>
                      )}
                      <MedicineLogLines event={e} />
                      {e.authority_notified_at && (
                        <p>{t("health.log.authorityNotified", { date: formatDate(e.authority_notified_at) })}</p>
                      )}
                      {e.isolation_started_at && (
                        <p>{t("health.log.isolationStarted", { date: formatDate(e.isolation_started_at) })}</p>
                      )}
                      {!e.suspected_scheduled_disease &&
                        !e.product_lot &&
                        !e.certificate_number &&
                        !e.official_tag_number &&
                        !e.administered_by &&
                        !e.withdrawal_until &&
                        !e.product_manufactured_on &&
                        !e.product_expires_on &&
                        !e.vaccine_valid_until &&
                        !e.authority_notified_at &&
                        !e.isolation_started_at && <span>—</span>}
                    </div>
                  </TableCell>
                  <TableCell>
                    {canVoidHealthEvent(e, voidViewer) && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        data-testid={`health-event-void-${e.id}`}
                        onClick={() => setVoiding(e)}
                      >
                        {t("health.void.action")}
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
                );
              })}
            </TableBody>
          </Table>
            </div>
          </>
        )}
        {eventsSettling && (
          <p role="status" className="pt-3 text-sm text-muted-foreground">
            {t("health.log.updating")}
          </p>
        )}
        <PaginationControls
          total={eventPayload.total}
          limit={eventPayload.limit}
          offset={eventPayload.offset}
          onOffsetChange={setEventOffset}
          label={t("health.pagination.label")}
          disabled={eventsSettling}
        />
      </DataTableCard>

      <HealthEventVoidDialog
        event={voiding}
        tag={voiding ? eventTargetText(voiding, t) : ""}
        onClose={() => setVoiding(null)}
      />

      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) resetEventForm();
          setOpen(nextOpen);
          if (!nextOpen) closeDeepLinkedDialog();
        }}
      >
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t("health.form.title")}</DialogTitle>
          </DialogHeader>
          {/* The round panel is a sibling of the record form, never inside
              it: Enter in its reason field submitted the form and recorded the
              dose for a goat being excluded (fe-health-screening-1). Nested
              forms are invalid, so it takes the write lock as a prop instead
              of from the fieldset below. */}
          {roundPanelShown ? (
            <HealthRoundProgress key={wTaskId} taskId={Number(wTaskId)} component={wDiseaseTarget || ""}
              taskDueDate={linkedFormTask?.due_date}
              // health-08-worm-checks: the linked duty's key, so a worm check's
              // notes speak of its own rules (the tablet's Record link too).
              roundKey={linkedFormTask?.title_key}
              disabled={recordMutation.isPending}
              isOwner={perms.isOwner}
              onComponentChange={(component, templateName) => {
                setBulkPreview(null);
                // hfu-09: a combined vial records its target ("Enterotoxaemia
                // (ET) + Tetanus (TT)") linked to its first component.
                setValue("disease_target", component, { shouldValidate: true });
                setValue("schedule_template_name", templateName);
              }}
              onPendingChange={(pending) => {
                // Every cohort edit invalidates the reviewed snapshot, and a
                // preview still in flight would describe the cohort before it.
                // hfu-12: the cohort's own epoch, not the submission's: a
                // record in flight keeps closing the dialog when it lands.
                cohortEpoch.current += 1;
                setBulkPreview(null);
                roundEditPendingRef.current = pending;
                setRoundEditPending(pending);
              }}
              onCohortChange={() => {
                cohortEpoch.current += 1;
                setBulkPreview(null);
              }} />
          ) : null}
          {roundProgrammeNote ? (
            <p data-testid="health-round-programme-note" className="text-xs text-muted-foreground">
              {t("health.round.programmeNote", {
                programme: programmeLabel(roundProgrammeNote.name, language),
                note: roundProgrammeNote.note,
              })}
            </p>
          ) : null}
          {roundPanelShown ? (
            // health-08-worm-checks: a worm check's rules beside its round.
            <WormCheckGuide roundKey={linkedFormTask?.title_key} />
          ) : null}
          {wType === "VACCINE" ? (
            // herd-round-deferrals-and-spacing (R16): 'Before you vaccinate' on
            // every vaccine record (never on a drench).
            <VaccinationGuide />
          ) : null}
          <form
            onSubmit={handleSubmit(onSubmit, revealCollapsedErrors)}
            noValidate
          >
            {/* Bulk preview is intentionally editable and guarded by an
                epoch/selection check. Freeze only the durable record write,
                whose payload must match the values the operator still sees. */}
            <fieldset disabled={recordMutation.isPending} className="space-y-4">
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">{t("health.form.applyTo")}</legend>
              <Controller
                control={control}
                name="scope"
                render={({ field }) => (
                  <div className="flex flex-col gap-2 sm:flex-row sm:gap-4">
                    {(
                      [
                        ["animal", t("health.form.scopeAnimal")],
                        ["bucket", t("health.form.scopeBucket")],
                        ["batch", t("health.form.scopeBatch")],
                      ] as const
                    ).map(([value, label]) => (
                      <Label
                        key={value}
                        className="flex items-center gap-1.5 font-normal"
                      >
                        <input
                          type="radio"
                          name={field.name}
                          value={value}
                          checked={field.value === value}
                          onBlur={field.onBlur}
                          // A linked herd-level round closes only via a
                          // bucket-scoped event; animal/batch are guaranteed
                          // 422s while the duty stays linked.
                          disabled={herdRoundDutyLinked && value !== "bucket"}
                          onChange={() => {
                            field.onChange(value);
                            changeScope(value);
                          }}
                        />
                        {label}
                      </Label>
                    ))}
                  </div>
                )}
              />
              {herdRoundDutyLinked && (
                // health-08-worm-checks round 3: a worm check's own hint (its
                // pen's record writes a deworming for every goat listed).
                <p
                  data-testid="health-herd-round-scope-hint"
                  data-note={wormCheckLinked ? "worm-check" : "general"}
                  className="text-xs text-muted-foreground"
                >
                  {t(wormCheckLinked ? "health.form.herdRoundScopeHintWormCheck" : "health.form.herdRoundScopeHint")}
                </p>
              )}
              {scope === "animal" && (
                <div className="space-y-1.5">
                  <Label htmlFor="event-animal">{t("health.form.animalLabel")}</Label>
                  <HealthAnimalPicker
                    id="event-animal"
                    value={wAnimalId || ""}
                    onValueChange={(v) => {
                      // RemotePicker fires even when the already-selected row
                      // is re-clicked to confirm it; only an actual change may
                      // unlink the duty and its prefills.
                      if (v === (wAnimalId || "")) return;
                      clearLinkedTaskPrefill();
                      setRecordError(null);
                      // hfu-16: a seller's dose is ticked per animal.
                      setValue("given_before_purchase", false);
                      setValue("animal_id", v, { shouldValidate: true });
                    }}
                    placeholder={t("health.form.animalPlaceholder")}
                    dialogTitle={t("health.form.animalPickerTitle")}
                    aria-invalid={Boolean(errors.animal_id) || undefined}
                    aria-describedby={errors.animal_id ? "event-animal-error" : undefined}
                  />
                  <FieldError id="event-animal-error" message={errors.animal_id?.message} />
                </div>
              )}
              {scope === "bucket" && (
                <div className="space-y-1.5">
                  <Label htmlFor="event-bucket">{t("health.form.bucketLabel")}</Label>
                  <Select
                    value={wBucket || ""}
                    items={bucketItems}
                    onValueChange={(v) => {
                      penRepeatChanged();
                      setRecordError(null);
                      setValue("bucket", v, { shouldValidate: true });
                    }}
                  >
                    <SelectTrigger
                      id="event-bucket"
                      className="w-full"
                      aria-invalid={Boolean(errors.bucket) || undefined}
                      aria-describedby={errors.bucket ? "event-bucket-error" : undefined}
                    >
                      <SelectValue placeholder={t("health.form.bucketPlaceholder")} />
                    </SelectTrigger>
                    <SelectContent>
                      {BUCKETS.map((b) => (
                        <SelectItem key={b} value={b}>
                          {enumLabel("bucket", b, language)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldError id="event-bucket-error" message={errors.bucket?.message} />
                </div>
              )}
              {scope === "batch" && (
                <div className="space-y-1.5">
                  <Label htmlFor="event-batch">{t("health.form.batchLabel")}</Label>
                  <HealthPurchaseBatchPicker
                    id="event-batch"
                    value={wPurchaseBatchId || ""}
                    onValueChange={(v) => {
                      // Same-value confirmation must not unlink the duty.
                      if (v === (wPurchaseBatchId || "")) return;
                      clearLinkedTaskPrefill();
                      setRecordError(null);
                      setValue("purchase_batch_id", v, { shouldValidate: true });
                    }}
                    placeholder={t("health.form.batchPlaceholder")}
                    dialogTitle={t("health.form.batchPickerTitle")}
                    aria-invalid={Boolean(errors.purchase_batch_id) || undefined}
                    aria-describedby={errors.purchase_batch_id ? "event-batch-error" : undefined}
                  />
                  <FieldError id="event-batch-error" message={errors.purchase_batch_id?.message} />
                </div>
              )}
            </fieldset>

            {savedChunkShown && savedChunk ? (
              <p
                role="status"
                data-testid="health-chunk-next"
                className="rounded-lg border border-success/40 bg-success-tint/50 p-3 text-sm text-success-tint-foreground"
              >
                {savedChunk.repeat
                  ? t("health.form.penSetRecordedNote", {
                      count: savedChunk.count,
                      product: savedChunk.repeat.product,
                      bucket: enumLabel("bucket", savedChunk.bucket, language),
                    })
                  : t("health.form.chunkRecordedNote", {
                      count: savedChunk.count,
                      // hfu-12: the vaccine in the worker's language.
                      component: programmeLabel(savedChunk.component, language),
                      bucket: enumLabel("bucket", savedChunk.bucket, language),
                    })}
                {savedChunk.costCleared ? ` ${t("health.form.chunkCostCleared")}` : null}
              </p>
            ) : null}
            {finishedPenShown && finishedPen ? (
              // hfu-12: the saved-set note's successor once the next set is
              // refused: this pen is done for the vaccine, or the round is.
              <p
                role="status"
                data-testid="health-round-finished"
                data-kind={finishedPen.kind}
                className="rounded-lg border border-success/40 bg-success-tint/50 p-3 text-sm text-success-tint-foreground"
              >
                {finishedPen.kind === "round"
                  ? t("health.form.roundAlreadyFinished")
                  : t("health.form.chunkPenFinished", {
                      component: programmeLabel(finishedPen.component, language),
                      bucket: enumLabel("bucket", finishedPen.bucket, language),
                    })}
              </p>
            ) : null}
            {scope !== "animal" && bulkPreview && latestRecentDoseDate !== null ? (
              // health-fu-02: listed animals were given this product in the
              // days around the review's date: a set continued another day
              // lists the animals dosed then as not yet recorded. One
              // sentence: every flagged animal, and the latest date.
              <div
                data-testid="health-recent-doses"
                data-tone="destructive"
                className="space-y-2 rounded-lg border border-destructive/40 p-3 text-sm"
              >
                <div
                  role="alert"
                  id="recent-dose-warning"
                  data-testid="health-recent-dose-warning"
                  className="space-y-1 font-medium text-destructive"
                >
                  <p>
                    {t(
                      recentDoses.length === 1
                        ? "health.form.recentDoseWarningOne"
                        : "health.form.recentDoseWarning",
                      {
                        count: recentDoses.length,
                        product: reviewedRepeat?.product ?? wProductName?.trim() ?? "",
                        date: formatDate(latestRecentDoseDate, language),
                      },
                    )}
                  </p>
                </div>
                <div className="space-y-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    data-testid="health-use-recent-date"
                    onClick={() => applyRecentDate(latestRecentDoseDate)}
                  >
                    {t("health.form.useRecentDate", {
                      date: formatDate(latestRecentDoseDate, language),
                    })}
                  </Button>
                  {latestRecentDoseDate < farmToday() ? (
                    // A set saved under an earlier day: its withdrawal still
                    // counts from the day it is dosed. (A review dated back
                    // can flag today's doses: "Use <today>" needs no hint.)
                    <p
                      data-testid="health-use-recent-date-hint"
                      className="text-xs text-muted-foreground"
                    >
                      {t("health.form.useRecentDateHint", {
                        date: formatDate(latestRecentDoseDate, language),
                      })}
                    </p>
                  ) : null}
                </div>
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="recent_dose_acknowledged"
                    data-testid="health-recent-dose-ack"
                    checked={recentDoseAcked}
                    aria-describedby="recent-dose-warning"
                    onCheckedChange={(checked) => {
                      setRecordError(null);
                      setRecentDoseAckFor(checked === true ? bulkPreview : null);
                    }}
                  />
                  <Label htmlFor="recent_dose_acknowledged" className="font-normal">
                    {t("health.form.recentDoseAck")}
                  </Label>
                </div>
              </div>
            ) : null}
            {earlyRepeats.length > 0 || earlyAsked !== null ? (
              <EarlyRepeatQuestion
                rows={earlyRepeats}
                refused={earlyAsked}
                // The seven-day question above already holds the vet's tick.
                acknowledged={
                  recentDoses.length > 0
                    ? null
                    : earlyAsked !== null && !recentDoseAcked
                      ? earlyAckKey === currentEarlyKey
                      : recentDoseAcked
                }
                onAcknowledge={(checked) => {
                  setRecordError(null);
                  if (earlyRepeats.length > 0) setRecentDoseAckFor(checked ? bulkPreview : null);
                  setEarlyAckKey(checked ? currentEarlyKey : null);
                }}
              />
            ) : null}
            {scope !== "animal" && bulkPreview && (
              <div
                role="status"
                className="rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {dutyTicks && (bulkPreview.treats_left_out ?? []).length > 0 ? (
                  <ul className="mb-2 space-y-0.5" data-testid="health-duty-left-out">
                    {(bulkPreview.treats_left_out ?? []).map((row) => (
                      <li key={row.animal_id}>
                        {row.again_on != null
                          ? t("quarantine.leaveOut.putOff", {
                              tag: row.animal_tag,
                              reason: row.reason,
                              date: formatDate(row.again_on, language),
                            })
                          : t("quarantine.leaveOut.out", { tag: row.animal_tag, reason: row.reason })}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {/* health-fu-03: closing a duty every animal already had
                    reviews nobody: no "0 active animals" header. */}
                {closingAlreadyDosed ? null : (
                  <p data-testid="health-reviewed-snapshot" className="font-medium">
                    {bulkPreview.target_count === 1
                      ? t("health.form.reviewedSnapshotOne", { count: bulkPreview.target_count })
                      : t("health.form.reviewedSnapshotMany", { count: bulkPreview.target_count })}
                  </p>
                )}
                {wormCheckLinked && !closingAlreadyDosed && bulkPreview.target_animals.length > 0 ? (
                  // health-08-worm-checks round 3: this pen's Record writes a
                  // deworming for every goat listed below (the review cannot
                  // leave one out), so a goat checked and not dewormed is
                  // excluded on the round panel first (Q8, CAL-DEWORMING).
                  <p
                    role="note"
                    data-testid="health-worm-check-review-note"
                    data-tone="warning"
                    className="mt-1 font-medium"
                  >
                    {t("health.form.wormCheckReviewNote")}
                  </p>
                ) : null}
                {bulkPreview.has_more ? (
                  <p data-testid="health-chunk-progress" className="mt-1 font-medium">
                    {reviewedRepeat
                      ? bulkPreview.matching_count != null
                        ? t("health.form.penSetProgress", {
                            count: bulkPreview.target_count,
                            total: bulkPreview.matching_count,
                            product: reviewedRepeat.product,
                            date: formatDate(reviewedRepeat.date),
                            bucket: enumLabel("bucket", bulkPreview.bucket, language),
                          })
                        : t("health.form.penSetProgressOpen", {
                            count: bulkPreview.target_count,
                            product: reviewedRepeat.product,
                            date: formatDate(reviewedRepeat.date),
                            bucket: enumLabel("bucket", bulkPreview.bucket, language),
                          })
                      : bulkPreview.matching_count != null
                        ? t("health.form.chunkProgress", {
                            count: bulkPreview.target_count,
                            total: bulkPreview.matching_count,
                            // hfu-12: the vaccine in the worker's language.
                            component: programmeLabel(bulkPreview.round_component ?? "", language),
                            bucket: enumLabel("bucket", bulkPreview.bucket, language),
                          })
                        : t("health.form.chunkProgressOpen", {
                            count: bulkPreview.target_count,
                            component: programmeLabel(bulkPreview.round_component ?? "", language),
                            bucket: enumLabel("bucket", bulkPreview.bucket, language),
                          })}
                  </p>
                ) : null}
                {leftOutShown && reviewedRepeat ? (
                  // hfu-10: why the pen's count is short: these animals
                  // already have the product recorded for the date.
                  <p data-testid="health-already-recorded" className="mt-1 font-medium">
                    {leftOutCount == null
                      ? t("health.form.alreadyRecordedLeftOutOpen", {
                          product: reviewedRepeat.product,
                          date: formatDate(reviewedRepeat.date),
                        })
                      : leftOutCount === 1
                        ? t("health.form.alreadyRecordedLeftOutOne", {
                            count: leftOutCount,
                            product: reviewedRepeat.product,
                            date: formatDate(reviewedRepeat.date),
                          })
                        : t("health.form.alreadyRecordedLeftOut", {
                            count: leftOutCount,
                            product: reviewedRepeat.product,
                            date: formatDate(reviewedRepeat.date),
                          })}
                  </p>
                ) : null}
                {otherProductsSameDay.length > 0 && reviewedRepeat ? (
                  // health-fu-02: another name for this type recorded on the
                  // date: if it is the same medicine, its name drops them out.
                  <div
                    data-testid="health-other-product-same-day"
                    data-tone="info"
                    className="mt-1 space-y-0.5 font-medium"
                  >
                    {otherProductsSameDay.map((group) => (
                      <p key={group.key}>
                        {t(
                          group.count === 1
                            ? "health.form.otherProductSameDayOne"
                            : "health.form.otherProductSameDay",
                          {
                            count: group.count,
                            other: group.name,
                            date: formatDate(reviewedRepeat.date, language),
                          },
                        )}
                      </p>
                    ))}
                  </div>
                ) : null}
                {leftOutDoses.length > 0 ? (
                  // hfu-17: animals that already had this duty's vaccine
                  // (the vet ordered it through a herd round) are left out
                  // of the record, and each says when it had it.
                  <div data-testid="health-already-dosed" className="mt-1 space-y-0.5 font-medium">
                    {leftOutDoses.map((dose) => (
                      <p key={`${dose.animal_id}-${dose.component}`} data-tone="warning"
                        data-testid={`reviewed-left-out-${dose.animal_id}`}>
                        {t("health.form.alreadyDosedLeftOut", {
                          tag: dose.animal_tag,
                          component: programmeLabel(dose.component, language),
                          date: formatDate(dose.date, language),
                        })}
                      </p>
                    ))}
                  </div>
                ) : null}
                {notListed.length > 0 ? (
                  // quarantine-v2 (I3): who the step's list leaves out and
                  // why: an age not yet reached, a full quarantine drench
                  // already given, a booster not yet due, a course complete.
                  <div data-testid="health-not-listed" className="mt-1 space-y-0.5">
                    <p className="font-medium">{t("health.review.notListedHeading")}</p>
                    {notListed.map((row) => (
                      <p key={row.animal_id} data-testid={`reviewed-not-listed-${row.animal_id}`}
                        data-reason={row.reason}>
                        {notListedText(row, t, language)}
                      </p>
                    ))}
                  </div>
                ) : null}
                {drenchGaps.length > 0 ? (
                  // health-08-worm-checks (H08-GAP): some listed goats had a
                  // drench and a PPR, Goat Pox, FMD, HS or CCPP dose less
                  // than a week from this date. A warning only: the record
                  // goes through (a camp or outbreak dose is always given).
                  <p
                    role="note"
                    data-testid="health-drench-gap"
                    data-tone="warning"
                    data-kind={drenchGaps[0]?.kind}
                    className="mt-1 font-medium"
                  >
                    {t(
                      drenchGaps[0]?.kind === "VACCINE"
                        ? drenchGaps.length === 1
                          ? "health.form.drenchGapDrenchWarningOne"
                          : "health.form.drenchGapDrenchWarning"
                        : drenchGaps.length === 1
                          ? "health.form.drenchGapVaccineWarningOne"
                          : "health.form.drenchGapVaccineWarning",
                      {
                        count: drenchGaps.length,
                        date: formatDate(wDate || farmToday(), language),
                      },
                    )}
                  </p>
                ) : null}
                {fmdNearPen.length > 0 ? (
                  // dated-repeats-and-young-stock-guards (R33): listed goats
                  // with an FMD dose less than a week from this ET, tetanus or
                  // Black Quarter record's date. A warning only: the record
                  // goes through.
                  <p
                    role="note"
                    data-testid="health-fmd-near-clostridial"
                    data-tone="warning"
                    className="mt-1 font-medium"
                  >
                    {fmdNearPen.length === 1
                      ? t("health.form.fmdNearClostridialPenOne", {
                          tags: fmdNearPen.map((dose) => dose.animal_tag).join(", "),
                        })
                      : t("health.form.fmdNearClostridialPen", {
                          count: fmdNearPen.length,
                          tags: fmdNearPen.map((dose) => dose.animal_tag).join(", "),
                        })}
                  </p>
                ) : null}
                {clostridialAfterPen.length > 0 ? (
                  // dated-repeats-and-young-stock-guards repair 1 (R40): listed
                  // goats with an ET, tetanus or Black Quarter dose recorded
                  // less than a week after this FMD record's date. A warning
                  // only: the record goes through.
                  <p
                    role="note"
                    data-testid="health-clostridial-after-fmd"
                    data-tone="warning"
                    className="mt-1 font-medium"
                  >
                    {clostridialAfterPen.length === 1
                      ? t("health.form.clostridialAfterFmdPenOne", {
                          tags: clostridialAfterPen.map((dose) => dose.animal_tag).join(", "),
                        })
                      : t("health.form.clostridialAfterFmdPen", {
                          count: clostridialAfterPen.length,
                          tags: clostridialAfterPen.map((dose) => dose.animal_tag).join(", "),
                        })}
                  </p>
                ) : null}
                {liveDoseNearPen.length > 0 ? (
                  // dated-repeats-and-young-stock-guards repair 1 (R38): listed
                  // goats with another PPR or goat pox dose less than 4 weeks
                  // from this record's date. A warning only.
                  <p
                    role="note"
                    data-testid="health-live-dose-near"
                    data-tone="warning"
                    className="mt-1 font-medium"
                  >
                    {liveDoseNearPen.length === 1
                      ? t("health.form.liveDoseNearPenOne", {
                          tags: liveDoseNearPen.map((dose) => dose.animal_tag).join(", "),
                        })
                      : t("health.form.liveDoseNearPen", {
                          count: liveDoseNearPen.length,
                          tags: liveDoseNearPen.map((dose) => dose.animal_tag).join(", "),
                        })}
                  </p>
                ) : null}
                {(bulkPreview.open_disease_hold_count ?? 0) > 0 ? (
                  // pa-01 (5): every vaccine review shows the farm's open holds.
                  <p role="note" data-testid="health-open-holds" data-tone="warning" className="mt-1 font-medium">
                    {t(bulkPreview.open_disease_hold_count === 1 ? "health.round.openHoldsOne" : "health.round.openHolds", {
                      count: bulkPreview.open_disease_hold_count ?? 0,
                      tags: (bulkPreview.open_disease_holds ?? []).map((hold) => hold.animal_tag).join(", "),
                    })}
                  </p>
                ) : null}
                {reviewDeferred.length > 0 ? (
                  // herd-round-deferrals-and-spacing (R22): who the one deferral
                  // rule leaves out today and why; never dosed from this list.
                  // A dose already given (a camp team, the vet's order) is
                  // ticked 'Vaccinated anyway' and recorded with its reasons.
                  <div data-testid="health-deferred" data-tone="warning"
                    className="mt-2 space-y-1 rounded border border-warning/50 bg-warning-tint px-2 py-1.5 text-warning-tint-foreground dark:border-warning/40">
                    <p className="font-medium">{t("health.form.deferredHeading")}</p>
                    {[...deferralsByAnimal(reviewDeferred)].map(([animalId, rows]) => (
                      <div key={animalId} data-testid={`reviewed-deferred-${animalId}`} className="space-y-0.5">
                        {rows.map((row) => (
                          <p key={`${row.programme ?? "any"}-${row.reason}`} data-reason={row.reason}>
                            {deferralLine(row, t, language)}
                          </p>
                        ))}
                        <label className="flex items-center gap-2 text-xs">
                          <input type="checkbox" data-testid={`reviewed-given-anyway-${animalId}`}
                            checked={givenAnyway.includes(animalId)}
                            onChange={(event) => setGivenAnywayFor({
                              preview: bulkPreview,
                              ids: event.target.checked
                                ? [...givenAnyway, animalId]
                                : givenAnyway.filter((id) => id !== animalId),
                            })} />
                          {t("health.form.vaccinatedAnyway")}
                        </label>
                      </div>
                    ))}
                    <p className="text-xs">{t("health.form.vaccinatedAnywayHint")}</p>
                  </div>
                ) : null}
                {wType === "VACCINE" && !herdRoundDutyLinked
                  && (bulkPreview.target_animals.length > 0 || reviewFitnessLeftOut.length > 0) ? (
                  // herd-round-deferrals-and-spacing (R8): 'Not fit today' for the
                  // listed goats the crew finds unfit; the review is then read
                  // again, leaving them out. Verification round 5 (R29): the
                  // goats a mark left out keep their open marks listed here,
                  // so a wrong goat's mark is voided from this review.
                  <FitnessMarkPanel taskId={bulkPreview.task_id ?? null} testId="review-fitness"
                    taskDueDate={linkableHealthTasks.find((task) => task.id === bulkPreview.task_id)?.due_date}
                    disabled={recordMutation.isPending}
                    goats={bulkPreview.target_animals.map((animal) => ({ id: animal.id, tag: animal.tag_number }))}
                    leftOutForMarks={reviewFitnessLeftOut}
                    onMarked={() => setBulkPreview(null)}
                    onVoided={() => setBulkPreview(null)} />
                ) : null}
                <p className="mt-1 text-xs">
                  {t("health.form.reviewedExplainer")}
                </p>
                {closingAlreadyDosed ? (
                  <>
                    <p data-testid="health-already-dosed-all" className="mt-2 font-medium">
                      {leftOutDoses.length > 0
                        ? t("health.form.alreadyDosedAll", {
                            component: programmeLabel(leftOutDoses[0]?.component ?? "", language),
                          })
                        : t("health.form.alreadyDosedOrDeferredAll")}
                    </p>
                    {/* health-fu-03: the close writes no record, so the boxes
                        below that would go on it are disabled. */}
                    <p data-testid="health-close-saves-nothing" className="mt-1 font-medium">
                      {t("health.form.closeSavesNothing")}
                    </p>
                  </>
                ) : bulkPreview.target_animals.length > 0 ? (
                  <ul
                    aria-label={t("health.form.reviewedListLabel")}
                    className="mt-2 max-h-40 space-y-1 overflow-y-auto rounded border border-warning/30 bg-background/60 px-2 py-1.5 text-xs"
                  >
                    {bulkPreview.target_animals.map((animal, index) => {
                      // Age at event time (index-aligned with the animals):
                      // age-sensitive rules (first-dose windows, withdrawal floors) are
                      // reviewable per animal, not invisible.
                      const age = bulkPreview.target_animal_ages_months?.[index];
                      // hfu-04: another open round asks this animal for the
                      // same vaccine until either records it: give it once.
                      const alsoAsked = bulkPreview.target_animal_also_asked_by?.[index] ?? [];
                      // hfu-17: the ET + Tetanus duty keeps an animal that
                      // already had ET, for its tetanus: ask the vet.
                      // health-fu-03: or her pre-kidding ET + TT.
                      const marked = markedDoses.get(animal.id) ?? [];
                      // health-fu-02: given this product in the days around.
                      const recent = recentDoseByAnimal.get(animal.id);
                      // health-fu-03: a pregnant doe's marks, and an ET dose
                      // within 14 days of a record giving ET.
                      const pregnancyNotes = pregnancyNotesByAnimal.get(animal.id) ?? [];
                      const recentEt = recentEtByAnimal.get(animal.id);
                      // health-08-worm-checks: a drench and a live or FMD
                      // vaccine less than a week apart (a note only).
                      const drenchGap = drenchGapByAnimal.get(animal.id);
                      return (
                        <li key={animal.id}>
                          <span className="font-medium">{animal.tag_number}</span>
                          {animal.name ? ` · ${animal.name}` : ""}
                          {age != null
                            ? ` · ${t("health.form.reviewedAgeMonths", { count: age })}`
                            : ""}
                          {alsoAsked.length > 0 ? (
                            <span
                              data-testid={`reviewed-also-asked-${animal.id}`}
                              data-tone="warning"
                              className="block font-medium"
                            >
                              {alsoAsked.map((ask) => (
                                <span key={`${ask.task_id}-${ask.component}`} className="block">
                                  {alsoAskedByText(ask, t, language)}
                                </span>
                              ))}
                            </span>
                          ) : null}
                          {recent ? (
                            <span
                              data-testid={`reviewed-recent-dose-${animal.id}`}
                              data-tone="destructive"
                              className="block font-medium text-destructive"
                            >
                              {t("health.form.recentDoseRow", {
                                product: recent.product_name,
                                date: formatDate(recent.date, language),
                              })}
                            </span>
                          ) : null}
                          {marked.map((dose) => (
                            <span
                              key={dose.component}
                              data-testid={
                                dose.component === PRE_KIDDING_ET_TEMPLATE
                                  ? `reviewed-had-pre-kidding-${animal.id}`
                                  : `reviewed-already-dosed-${animal.id}`
                              }
                              data-tone="warning"
                              className="block font-medium"
                            >
                              {dose.component === PRE_KIDDING_ET_TEMPLATE
                                ? t("health.review.hadPreKiddingEt", {
                                    date: formatDate(dose.date, language),
                                  })
                                : markedDoseText(dose, reviewBoosterStep, t, language)}
                            </span>
                          ))}
                          {dutyTicks ? (
                            // Repair 5 (R58, S5): the duty's goats, each ticked:
                            // only a goat treated today is recorded.
                            <label className="mt-0.5 flex items-center gap-2">
                              <input type="checkbox" data-testid={`reviewed-treated-${animal.id}`}
                                checked={
                                  !medicineCurrent.leftOut.includes(animal.id) && !notAskedAgain.includes(animal.id)
                                }
                                onChange={(event) => tickTreated(animal.id, event.target.checked)} />
                              {t("health.review.treatedToday")}
                            </label>
                          ) : null}
                          {dutyTicks && leftOutBefore.has(animal.id) ? (
                            // Repair 6: left out of the treatment before this one.
                            <span
                              role="note"
                              data-testid={`reviewed-left-out-before-${animal.id}`}
                              data-tone="warning"
                              className="mt-0.5 block rounded border border-warning/50 bg-warning-tint px-1.5 py-0.5 font-medium text-warning-tint-foreground dark:border-warning/40"
                            >
                              {leftOutBefore.get(animal.id)?.again_on != null
                                ? t("quarantine.leaveOut.putOff", {
                                    tag: animal.tag_number,
                                    date: leftOutDay(leftOutBefore.get(animal.id)?.again_on, language),
                                    reason: leftOutBefore.get(animal.id)?.reason ?? "",
                                  })
                                : t("health.review.leftOutBefore", {
                                    date: leftOutDay(leftOutBefore.get(animal.id)?.on, language),
                                    reason: leftOutBefore.get(animal.id)?.reason ?? "",
                                  })}
                            </span>
                          ) : null}
                          {reviewDrenchStep ? (
                            // quarantine-v2 (R10): a goat not drinking today is
                            // left out and listed on tomorrow's drench catch-up.
                            <label className="mt-0.5 flex items-center gap-2">
                              <input type="checkbox" data-testid={`reviewed-drench-later-${animal.id}`}
                                checked={drenchLater.includes(animal.id)}
                                onChange={(event) => setDrenchLaterFor({
                                  preview: bulkPreview,
                                  ids: event.target.checked
                                    ? [...drenchLater, animal.id]
                                    : drenchLater.filter((id) => id !== animal.id),
                                })} />
                              {t("health.review.drenchLater")}
                            </label>
                          ) : null}
                          {pregnancyNotes.map((note) => {
                            const text = pregnancyNoteText(note, t, language);
                            return text === null ? null : (
                              <span
                                key={note.kind}
                                role="note"
                                data-testid={`reviewed-pregnancy-${animal.id}-${note.kind}`}
                                data-tone="warning"
                                className="mt-0.5 block rounded border border-warning/50 bg-warning-tint px-1.5 py-0.5 font-medium text-warning-tint-foreground dark:border-warning/40"
                              >
                                {text}
                              </span>
                            );
                          })}
                          {recentEt ? (
                            <span
                              role="note"
                              data-testid={`reviewed-recent-et-${animal.id}`}
                              data-tone="warning"
                              className="mt-0.5 block rounded border border-warning/50 bg-warning-tint px-1.5 py-0.5 font-medium text-warning-tint-foreground dark:border-warning/40"
                            >
                              {t("health.review.recentEt", {
                                date: formatDate(recentEt.date, language),
                              })}
                            </span>
                          ) : null}
                          {drenchGap ? (
                            <span
                              role="note"
                              data-testid={`reviewed-drench-gap-${animal.id}`}
                              data-tone="warning"
                              data-kind={drenchGap.kind}
                              className="mt-0.5 block rounded border border-warning/50 bg-warning-tint px-1.5 py-0.5 font-medium text-warning-tint-foreground dark:border-warning/40"
                            >
                              {drenchGapRowText(drenchGap, t, language)}
                            </span>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                ) : leftOutShown && reviewedRepeat ? (
                  // health-fu-02: an empty pen review because every animal
                  // already has it recorded for this date.
                  <p data-testid="health-nothing-left" className="mt-2 font-medium">
                    {t("health.form.nothingLeft", {
                      product: reviewedRepeat.product,
                      date: formatDate(reviewedRepeat.date, language),
                    })}
                  </p>
                ) : (
                  <EmptyState
                    icon={SearchX}
                    title={t("health.form.reviewedEmptyTitle")}
                    description={t("health.form.reviewedEmptyDescription")}
                    className="mt-2 py-8"
                  />
                )}
                <details className="mt-2">
                  <summary className="cursor-pointer text-xs font-medium">
                    {t("health.form.reviewIds")}
                  </summary>
                  {bulkPreview.target_animal_ids.length > 0 ? (
                    <p className="mt-1 break-words font-mono text-xs">
                      {bulkPreview.target_animal_ids.join(", ")}
                    </p>
                  ) : (
                    <EmptyState
                      icon={SearchX}
                      title={t("health.form.reviewIdsEmptyTitle")}
                      description={t("health.form.reviewIdsEmptyDescription")}
                      className="mt-1 py-8"
                    />
                  )}
                </details>
              </div>
            )}

            {sameDayRepeatToggleShown ? (
              <div className="flex items-start gap-2">
                <Controller
                  control={control}
                  name="include_same_day_repeats"
                  render={({ field }) => (
                    <Checkbox
                      id="include_same_day_repeats"
                      data-testid="health-include-same-day-repeats"
                      checked={field.value === true}
                      onCheckedChange={(checked) => {
                        // A new choice needs a new review (hfu-10).
                        setBulkPreview(null);
                        setRecordError(null);
                        field.onChange(checked === true);
                      }}
                    />
                  )}
                />
                <Label htmlFor="include_same_day_repeats" className="font-normal">
                  {t("health.form.includeSameDayRepeats")}
                </Label>
              </div>
            ) : null}

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="date">{t("health.form.dateLabel")}</Label>
                <Input
                  id="date"
                  type="date"
                  max={farmToday()}
                  aria-invalid={Boolean(errors.date) || undefined}
                  aria-describedby={errors.date ? "event-date-error" : undefined}
                  {...register("date", {
                    onChange: dateFieldChanged,
                  })}
                />
                <FieldError id="event-date-error" message={errors.date?.message} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="event-type">{t("health.form.typeLabel")}</Label>
                <Select
                  value={wType || null}
                  onValueChange={(v) => {
                    penReviewFieldChanged();
                    // hfu-16: the seller's-dose box is for a vaccine or
                    // deworming record only.
                    setValue("given_before_purchase", false);
                    setValue("type", v as EventValues["type"], { shouldValidate: true });
                  }}
                  items={eventTypeItems(language)}
                >
                  <SelectTrigger
                    id="event-type"
                    className="w-full"
                    aria-invalid={Boolean(errors.type) || undefined}
                    aria-describedby={errors.type ? "event-type-error" : undefined}
                  >
                    {/* breeding-04 (UI-024): nothing chosen until the worker
                        (or a linked duty) chooses. */}
                    <SelectValue placeholder={t("health.form.typePlaceholder")} />
                  </SelectTrigger>
                  <SelectContent>
                    {EVENT_TYPES.map((t) => (
                      <SelectItem key={t} value={t}>
                        {enumLabel("eventType", t, language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FieldError id="event-type-error" message={errors.type?.message} />
              </div>
              {beforePurchaseShown ? (
                <div className="space-y-1 sm:col-span-2">
                  <div className="flex items-start gap-2">
                    <Controller
                      control={control}
                      name="given_before_purchase"
                      render={({ field }) => (
                        <Checkbox
                          id="given_before_purchase"
                          data-testid="health-given-before-purchase"
                          checked={field.value === true}
                          aria-invalid={Boolean(errors.given_before_purchase) || undefined}
                          aria-describedby={
                            errors.given_before_purchase
                              ? "given-before-purchase-hint given-before-purchase-error"
                              : "given-before-purchase-hint"
                          }
                          onCheckedChange={(checked) => {
                            setRecordError(null);
                            field.onChange(checked === true);
                          }}
                        />
                      )}
                    />
                    <Label htmlFor="given_before_purchase" className="font-normal">
                      {t("health.form.givenBeforePurchase")}
                    </Label>
                  </div>
                  <p id="given-before-purchase-hint" className="text-xs text-muted-foreground">
                    {t("health.form.givenBeforePurchaseHint")}
                  </p>
                  <FieldError
                    id="given-before-purchase-error"
                    message={errors.given_before_purchase?.message}
                  />
                  {sellerCardShown ? (
                    // quarantine-v2 (R9 (3)): a seller's vaccine with no
                    // certificate number and no card seen is history only.
                    <div className="space-y-1 pt-1">
                      <div className="flex items-start gap-2">
                        <Controller
                          control={control}
                          name="seller_card_seen"
                          render={({ field }) => (
                            <Checkbox
                              id="seller_card_seen"
                              data-testid="health-seller-card-seen"
                              checked={field.value === true}
                              aria-describedby="seller-card-seen-hint"
                              onCheckedChange={(checked) => {
                                setRecordError(null);
                                field.onChange(checked === true);
                              }}
                            />
                          )}
                        />
                        <Label htmlFor="seller_card_seen" className="font-normal">
                          {t("health.form.sellerCardSeen")}
                        </Label>
                      </div>
                      <p id="seller-card-seen-hint" data-testid="health-seller-history-only"
                        className="text-xs text-muted-foreground">
                        {t("health.form.sellerHistoryOnly")}
                      </p>
                    </div>
                  ) : null}
                </div>
              ) : null}
              {wType !== "" && productKindFor(wType) !== null ? (
                <div className="sm:col-span-2">
                  {/* medicine-register: the farm's registered products; a
                      record that links them takes its hold from their labels. */}
                  <MedicineProductPicker
                    products={registeredProducts}
                    status={
                      medicinesQuery.data?.status === 200
                        ? "ready"
                        : medicinesQuery.isError
                          ? "error"
                          : "loading"
                    }
                    kind={productKindFor(wType) ?? "MEDICINE"}
                    selected={medicineCurrent.productIds}
                    typedName={wProductName ?? ""}
                    onChange={(next) => {
                      // Only the picks change: a goat's omissions are kept
                      // (read again when their product is picked again), and
                      // the answers stamped on the old picks lapse.
                      changeMedicine({ ...medicineCurrent, productIds: next });
                      if (next.length > 0) setValue("product_name", "");
                      if (scope !== "animal") penRepeatChanged();
                    }}
                    onChooseTyped={(productId) => {
                      changeMedicine({ ...medicineCurrent, productIds: [productId] });
                      setValue("product_name", "");
                      if (scope !== "animal") penRepeatChanged();
                    }}
                  />
                </div>
              ) : null}
              {medicineCurrent.productIds.length === 0 || wType === "" || productKindFor(wType) === null ? (
              <div className="space-y-1.5">
                <Label htmlFor="product_name">{productFieldLabel}</Label>
                <Input
                  id="product_name"
                  maxLength={120}
                  placeholder={t("health.form.productNamePlaceholder")}
                  aria-invalid={Boolean(errors.product_name) || undefined}
                  aria-describedby={errors.product_name ? "product-name-error" : undefined}
                  {...register("product_name", { onChange: penReviewFieldChanged })}
                />
                <FieldError id="product-name-error" message={errors.product_name?.message} />
              </div>
              ) : null}
              <div className="space-y-1.5">
                <Label htmlFor="disease_target">{t("health.form.diseaseTargetLabel")}</Label>
                <Input
                  id="disease_target"
                  maxLength={120}
                  aria-invalid={Boolean(errors.disease_target) || undefined}
                  aria-describedby={errors.disease_target ? "disease-target-error" : undefined}
                  {...register("disease_target")}
                />
                <FieldError id="disease-target-error" message={errors.disease_target?.message} />
              </div>
              {linkedCombinedComponents !== null ? (
                <fieldset
                  className="space-y-1.5 sm:col-span-2"
                  data-testid="health-schedule-components"
                  aria-describedby="schedule-components-hint"
                >
                  <legend className="text-sm font-medium">{t("health.form.componentsLabel")}</legend>
                  <p id="schedule-components-hint" className="text-xs text-muted-foreground">
                    {t(linkedPartialAllowed ? "health.form.componentsPartialHint" : "health.form.componentsHint")}
                  </p>
                  <div className="flex flex-wrap gap-x-6 gap-y-2">
                    {linkedCombinedComponents.map((name) => {
                      const slug = componentSlug(name);
                      return (
                        <div key={name} className="flex items-center gap-2">
                          <Checkbox
                            id={`schedule-component-${slug}`}
                            data-testid={`health-component-${slug}`}
                            checked={(wScheduleComponents ?? []).includes(name)}
                            aria-invalid={componentsBlocking || undefined}
                            onCheckedChange={(checked) => {
                              setRecordError(null);
                              const ticked = new Set(getValues("schedule_components") ?? []);
                              if (checked === true) ticked.add(name);
                              else ticked.delete(name);
                              setValue(
                                "schedule_components",
                                linkedCombinedComponents.filter((item) => ticked.has(item)),
                              );
                            }}
                          />
                          <Label htmlFor={`schedule-component-${slug}`} className="font-normal">
                            {programmeLabel(name, language)}
                          </Label>
                        </div>
                      );
                    })}
                  </div>
                  {componentsBlocking ? (
                    <p
                      id="schedule-components-required"
                      data-testid="health-components-required"
                      role="alert"
                      className="text-sm text-destructive"
                    >
                      {t(linkedPartialAllowed ? "health.validation.componentsOne" : "health.validation.componentsBoth")}
                    </p>
                  ) : null}
                </fieldset>
              ) : null}
              <div className="space-y-1.5">
                <Label htmlFor="dose">{t("health.form.doseLabel")}</Label>
                <Input
                  id="dose"
                  maxLength={60}
                  placeholder={t("health.form.dosePlaceholder")}
                  aria-invalid={Boolean(errors.dose) || undefined}
                  aria-describedby={errors.dose ? "event-dose-error" : undefined}
                  {...register("dose")}
                />
                <FieldError id="event-dose-error" message={errors.dose?.message} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="event-route">{t("health.form.routeLabel")}</Label>
                <Select
                  value={wRoute || NONE}
                  onValueChange={(v) => setValue("route", v)}
                  items={routeItems(language)}
                >
                  <SelectTrigger id="event-route" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NONE}>—</SelectItem>
                    {ROUTES.map((r) => (
                      <SelectItem key={r} value={r}>
                        {enumLabel("adminRoute", r, language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="vet_name">{t("health.form.vetLabel")}</Label>
                <Input
                  id="vet_name"
                  maxLength={120}
                  aria-invalid={Boolean(errors.vet_name) || undefined}
                  aria-describedby={errors.vet_name ? "event-vet-error" : undefined}
                  {...register("vet_name")}
                />
                <FieldError id="event-vet-error" message={errors.vet_name?.message} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cost">{t("health.form.costLabel")}</Label>
                <Input
                  id="cost"
                  inputMode="decimal"
                  placeholder="0.00"
                  aria-invalid={Boolean(errors.cost) || undefined}
                  aria-describedby={errors.cost ? "event-cost-error" : undefined}
                  {...register("cost")}
                />
                <FieldError id="event-cost-error" message={errors.cost?.message} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="next_due_date">{t("health.form.nextDueLabel")}</Label>
                <Input
                  id="next_due_date"
                  type="date"
                  disabled={closingAlreadyDosed}
                  aria-invalid={Boolean(errors.next_due_date) || undefined}
                  aria-describedby={
                    [
                      errors.next_due_date ? "next-due-date-error" : null,
                      kidEarlyEtHint ? "next-due-kid-early-et-hint" : null,
                      etProtocolHint ? "next-due-et-protocol-hint" : null,
                      etProtocolPenHint ? "next-due-et-protocol-pen-hint" : null,
                      firstDoseRoundDateTyped ? "next-due-first-dose-round-warning" : null,
                    ]
                      .filter(Boolean)
                      .join(" ") || undefined
                  }
                  {...register("next_due_date")}
                />
                {kidEarlyEtHint && (
                  <p
                    id="next-due-kid-early-et-hint"
                    data-testid="health-kid-early-et-next-due-hint"
                    className="text-xs text-muted-foreground"
                  >
                    {t("health.form.kidEarlyEtNextDueHint")}
                  </p>
                )}
                {etProtocolHint && (
                  <p
                    id="next-due-et-protocol-hint"
                    data-testid="health-et-protocol-next-due-hint"
                    className="text-xs text-muted-foreground"
                  >
                    {etProtocolHint}
                  </p>
                )}
                {etProtocolPenHint && (
                  <p
                    id="next-due-et-protocol-pen-hint"
                    data-testid="health-et-protocol-next-due-pen-hint"
                    className="text-xs text-muted-foreground"
                  >
                    {t("health.form.etProtocolNextDuePenHint")}
                  </p>
                )}
                {firstDoseRoundDateTyped && (
                  <p
                    id="next-due-first-dose-round-warning"
                    data-testid="health-first-dose-round-next-due-warning"
                    data-tone="warning"
                    aria-live="polite"
                    className="rounded-lg border border-warning/40 bg-warning-tint/50 p-2 text-xs text-warning-tint-foreground"
                  >
                    {t("health.form.firstDoseRoundNextDueWarning")}
                  </p>
                )}
                {errors.next_due_date && (
                  <p id="next-due-date-error" role="alert" className="text-sm text-destructive">
                    {errors.next_due_date.message}
                  </p>
                )}
              </div>
              {nextDueConfirmShown ? (
                <div
                  data-testid="health-next-due-short"
                  data-tone="warning"
                  aria-live="polite"
                  className="space-y-2 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground sm:col-span-2"
                >
                  <p id="next-due-short-warning" className="font-medium">
                    {shortGapWarning}
                  </p>
                  <div className="flex items-start gap-2">
                    <Checkbox
                      id="next_due_short_acknowledged"
                      data-testid="health-next-due-short-confirm"
                      checked={nextDueConfirmed}
                      aria-describedby="next-due-short-warning"
                      onCheckedChange={(checked) => {
                        setRecordError(null);
                        setNextDueAckKey(checked === true ? currentNextDueKey : null);
                      }}
                    />
                    <Label htmlFor="next_due_short_acknowledged" className="font-normal">
                      {t("health.form.nextDueShortConfirm")}
                    </Label>
                  </div>
                </div>
              ) : null}
              {canViewTasks && tasksQuery.isLoading && (
                <InlineLoading>{t("health.form.loadingDuties")}</InlineLoading>
              )}
              {canViewTasks && tasksQuery.isError && (
                <div
                  role="alert"
                  className="space-y-2 rounded-lg border border-destructive/40 p-3 text-sm"
                >
                  <p className="text-destructive">
                    {tasksQuery.error instanceof ApiError
                      ? mapServerError(t, tasksQuery.error.detail, tasksQuery.error.status, tasksQuery.error.code)
                      : t("health.form.dutiesLoadFailed")}
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => void tasksQuery.refetch()}
                  >
                    {t("health.form.retryDuties")}
                  </Button>
                </div>
              )}
              {unresolvedPrefillTask && (
                <p role="alert" className="text-sm text-destructive sm:col-span-2">
                  {t("health.form.unresolvedDuty", { id: unresolvedPrefillTask })}
                </p>
              )}
              {(() => {
                const linkedTask = linkableHealthTasks.find(
                  (t) => String(t.id) === wTaskId,
                );
                // health-fu-03: a duty closed with no record is dated by the
                // date box too, and its close waits for the due date.
                if (!linkedTask || (linkedTask.due_date <= farmToday() && !closeNotDue)) return null;
                return (
                  <p id="duty-not-due-hint" data-testid="health-duty-not-due" role="status"
                    className="sm:col-span-2 text-sm text-muted-foreground">
                    {t("health.form.dutyNotDue", {
                      id: linkedTask.id,
                      date: formatDate(linkedTask.due_date),
                    })}
                  </p>
                );
              })()}
              {canViewTasks && linkableHealthTasks.length > 0 && (
                <div className="space-y-1.5">
                  <Label htmlFor="event-task">{t("health.form.linkedDutyLabel")}</Label>
                  <Select
                    value={wTaskId || NONE}
                    onValueChange={(v) => applyTask(v)}
                    items={taskItems}
                  >
                    <SelectTrigger id="event-task" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={NONE}>{t("common.none")}</SelectItem>
                      {linkableHealthTasks.map((task) => (
                        <SelectItem key={task.id} value={String(task.id)}>
                          {resolveTaskTitle(task, language)}{" "}
                          {t("health.form.taskDueSuffix", { date: formatDate(task.due_date) })}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}
            </div>
            <details
              className="rounded-lg border p-3"
              open={advancedOpen}
              onToggle={(event) => setAdvancedOpen(event.currentTarget.open)}
            >
              <summary className="cursor-pointer text-sm font-medium">
                {t("health.form.advancedTitle")}
              </summary>
              <p className="mt-2 text-xs text-muted-foreground">
                {t("health.form.advancedIntro")}
              </p>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="schedule_template_name">{t("health.form.templateLabel")}</Label>
                  {/* A vaccine/deworming event is only accepted with an exact
                      seeded programme name, and no other screen reveals those
                      names — free text here 422'd every time. Offer the list
                      the API will actually accept, and keep free text for the
                      types (treatment/footbath/vitamin) that allow it. */}
                  {templateIsSeeded ? (
                    <Controller
                      control={control}
                      name="schedule_template_name"
                      render={({ field }) => (
                        <Select
                          value={field.value ?? ""}
                          onValueChange={field.onChange}
                          disabled={templateOptions.length === 0}
                        >
                          <SelectTrigger
                            id="schedule_template_name"
                            aria-invalid={Boolean(errors.schedule_template_name) || undefined}
                            aria-describedby={
                              errors.schedule_template_name ? "schedule-template-error" : undefined
                            }
                          >
                            <SelectValue placeholder={t("health.form.templatePlaceholder")} />
                          </SelectTrigger>
                          <SelectContent>
                            {templateOptions.map((template) => {
                              // herd-vaccines-01-cadence: the note in the
                              // worker's language (lib/programme-notes.ts).
                              const note = programmeNote(
                                template.name,
                                template.timing_note,
                                language,
                              );
                              return (
                                <SelectItem key={template.id} value={template.name}>
                                  {note ? `${template.name} — ${note}` : template.name}
                                </SelectItem>
                              );
                            })}
                          </SelectContent>
                        </Select>
                      )}
                    />
                  ) : (
                    <>
                      <Input
                        id="schedule_template_name"
                        maxLength={120}
                        list={
                          templateSuggested && templateOptions.length > 0
                            ? "treatment-schedule-templates"
                            : undefined
                        }
                        aria-invalid={Boolean(errors.schedule_template_name) || undefined}
                        aria-describedby={errors.schedule_template_name ? "schedule-template-error" : undefined}
                        {...register("schedule_template_name")}
                      />
                      {templateSuggested && templateOptions.length > 0 && (
                        <datalist
                          id="treatment-schedule-templates"
                          data-testid="treatment-schedule-templates"
                        >
                          {templateOptions.map((template) => (
                            <option key={template.id} value={template.name} />
                          ))}
                        </datalist>
                      )}
                    </>
                  )}
                  {templateIsSeeded && scheduleTemplates.isLoading && (
                    <InlineLoading>{t("health.form.loadingTemplates")}</InlineLoading>
                  )}
                  {errors.schedule_template_name && (
                    <p id="schedule-template-error" role="alert" className="text-sm text-destructive">
                      {errors.schedule_template_name.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="next_due_authority">{t("health.form.nextDueAuthorityLabel")}</Label>
                  <Input
                    id="next_due_authority"
                    maxLength={120}
                    placeholder={t("health.form.nextDueAuthorityPlaceholder")}
                    aria-invalid={Boolean(errors.next_due_authority) || undefined}
                    aria-describedby={errors.next_due_authority ? "next-due-authority-error" : undefined}
                    {...register("next_due_authority")}
                  />
                  {errors.next_due_authority && (
                    <p id="next-due-authority-error" role="alert" className="text-sm text-destructive">
                      {errors.next_due_authority.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="product_lot">{t("health.form.lotLabel")}</Label>
                  <Input
                    id="product_lot"
                    maxLength={120}
                    disabled={closingAlreadyDosed}
                    {...register("product_lot")}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="administered_by">{t("health.form.administeredByLabel")}</Label>
                  <Input id="administered_by" maxLength={120} {...register("administered_by")} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="product_manufactured_on">{t("health.form.manufacturedLabel")}</Label>
                  <Input
                    id="product_manufactured_on"
                    type="date"
                    max={farmToday()}
                    aria-invalid={Boolean(errors.product_manufactured_on) || undefined}
                    aria-describedby={errors.product_manufactured_on ? "product-manufactured-error" : undefined}
                    {...register("product_manufactured_on")}
                  />
                  {errors.product_manufactured_on && (
                    <p id="product-manufactured-error" role="alert" className="text-sm text-destructive">
                      {errors.product_manufactured_on.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="product_expires_on">{t("health.form.expiresLabel")}</Label>
                  <Input
                    id="product_expires_on"
                    type="date"
                    aria-invalid={Boolean(errors.product_expires_on) || undefined}
                    aria-describedby={errors.product_expires_on ? "product-expires-error" : undefined}
                    {...register("product_expires_on")}
                  />
                  {errors.product_expires_on && (
                    <p id="product-expires-error" role="alert" className="text-sm text-destructive">
                      {errors.product_expires_on.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="vaccine_valid_until">{t("health.form.vaccineValidLabel")}</Label>
                  <Input
                    id="vaccine_valid_until"
                    type="date"
                    aria-invalid={Boolean(errors.vaccine_valid_until) || undefined}
                    aria-describedby={errors.vaccine_valid_until ? "vaccine-valid-error" : undefined}
                    {...register("vaccine_valid_until")}
                  />
                  {errors.vaccine_valid_until && (
                    <p id="vaccine-valid-error" role="alert" className="text-sm text-destructive">
                      {errors.vaccine_valid_until.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="withdrawal_until">{t("health.form.withdrawalLabel")}</Label>
                  <Input
                    id="withdrawal_until"
                    type="date"
                    disabled={closingAlreadyDosed}
                    aria-invalid={Boolean(errors.withdrawal_until) || undefined}
                    aria-describedby={errors.withdrawal_until ? "withdrawal-until-error" : undefined}
                    {...register("withdrawal_until")}
                  />
                  {errors.withdrawal_until && (
                    <p id="withdrawal-until-error" role="alert" className="text-sm text-destructive">
                      {errors.withdrawal_until.message}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="certificate_number">{t("health.form.certificateLabel")}</Label>
                  <Input id="certificate_number" maxLength={120} {...register("certificate_number")} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="official_tag_number">{t("health.form.officialTagLabel")}</Label>
                  <Input id="official_tag_number" maxLength={80} {...register("official_tag_number")} />
                </div>
                <div className="flex items-center gap-2 sm:col-span-2">
                  <Controller
                    control={control}
                    name="suspected_scheduled_disease"
                    render={({ field }) => (
                      <Checkbox
                        id="suspected_scheduled_disease"
                        checked={field.value}
                        onCheckedChange={(checked) => {
                          const selected = checked === true;
                          if (!selected) {
                            unregister("authority_notified_at");
                            unregister("isolation_started_at");
                            setValue("authority_notified_at", "");
                            setValue("isolation_started_at", "");
                          }
                          field.onChange(selected);
                        }}
                      />
                    )}
                  />
                  <Label htmlFor="suspected_scheduled_disease" className="font-normal">
                    {t("health.form.suspectedDiseaseLabel")}
                  </Label>
                </div>
                {suspectedScheduledDisease && (
                  <>
                    <div className="space-y-1.5">
                      <Label htmlFor="authority_notified_at">{t("health.form.authorityNotifiedLabel")}</Label>
                      <Input
                        id="authority_notified_at"
                        type="date"
                        max={farmToday()}
                        aria-invalid={Boolean(errors.authority_notified_at) || undefined}
                        aria-describedby={errors.authority_notified_at ? "authority-notified-error" : undefined}
                        {...register("authority_notified_at")}
                      />
                      {errors.authority_notified_at && (
                        <p id="authority-notified-error" role="alert" className="text-sm text-destructive">
                          {errors.authority_notified_at.message}
                        </p>
                      )}
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="isolation_started_at">{t("health.form.isolationStartedLabel")}</Label>
                      <Input
                        id="isolation_started_at"
                        type="date"
                        max={farmToday()}
                        aria-invalid={Boolean(errors.isolation_started_at) || undefined}
                        aria-describedby={errors.isolation_started_at ? "isolation-started-error" : undefined}
                        {...register("isolation_started_at")}
                      />
                      {errors.isolation_started_at && (
                        <p id="isolation-started-error" role="alert" className="text-sm text-destructive">
                          {errors.isolation_started_at.message}
                        </p>
                      )}
                    </div>
                  </>
                )}
              </div>
            </details>
            <div className="space-y-1.5">
              <Label htmlFor="notes">{t("health.form.notesLabel")}</Label>
              <Textarea
                id="notes"
                rows={2}
                maxLength={MAX_HEALTH_EVENT_NOTES}
                disabled={closingAlreadyDosed}
                aria-invalid={Boolean(errors.notes) || undefined}
                aria-describedby={errors.notes ? "health-notes-error" : undefined}
                {...register("notes")}
              />
              {errors.notes && (
                <p id="health-notes-error" role="alert" className="text-sm text-destructive">
                  {errors.notes.message}
                </p>
              )}
            </div>
            {scope === "animal" && gapCheckGaps.length > 0 ? (
              // health-08-worm-checks (H08-GAP): this goat's drench and a
              // PPR, Goat Pox, FMD, HS or CCPP dose would be less than a week
              // apart. A note only: the record is never held for it.
              <div
                data-testid="health-drench-gap-animal"
                data-tone="warning"
                className="space-y-1 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {gapCheckGaps.map((gap) => (
                  <p
                    key={`${gap.animal_id}-${gap.date}-${gap.kind}`}
                    role="note"
                    data-kind={gap.kind}
                    className="font-medium"
                  >
                    {drenchGapAnimalText(gap, t, language)}
                  </p>
                ))}
              </div>
            ) : null}
            {fmdNearOne.length > 0 ? (
              // dated-repeats-and-young-stock-guards (R33): this goat had FMD
              // less than a week from this ET, tetanus or Black Quarter
              // record's date. A warning only: the record is never held for it.
              <div
                data-testid="health-fmd-near-clostridial-animal"
                data-tone="warning"
                className="space-y-1 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {fmdNearOne.map((dose) => (
                  <p key={`${dose.animal_id}-${dose.date}`} role="note" className="font-medium">
                    {t("health.form.fmdNearClostridialOne", { date: formatDate(dose.date, language) })}
                  </p>
                ))}
              </div>
            ) : null}
            {clostridialAfterOne.length > 0 ? (
              // dated-repeats-and-young-stock-guards repair 1 (R40): this goat
              // has an ET, tetanus or Black Quarter dose recorded less than a
              // week after this FMD record's date. A warning only.
              <div
                data-testid="health-clostridial-after-fmd-animal"
                data-tone="warning"
                className="space-y-1 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {clostridialAfterOne.map((dose) => (
                  <p key={`${dose.animal_id}-${dose.date}`} role="note" className="font-medium">
                    {t("health.form.clostridialAfterFmdOne", {
                      programme: programmeLabel(dose.programme, language),
                      date: formatDate(dose.date, language),
                    })}
                  </p>
                ))}
              </div>
            ) : null}
            {liveDoseNearOne.length > 0 ? (
              // dated-repeats-and-young-stock-guards repair 1 (R38): this goat
              // had another PPR or goat pox dose less than 4 weeks from this
              // record's date. A warning only.
              <div
                data-testid="health-live-dose-near-animal"
                data-tone="warning"
                className="space-y-1 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {liveDoseNearOne.map((dose) => (
                  <p key={`${dose.animal_id}-${dose.date}`} role="note" className="font-medium">
                    {t("health.form.liveDoseNearOne", {
                      programme: programmeLabel(dose.programme, language),
                      date: formatDate(dose.date, language),
                    })}
                  </p>
                ))}
              </div>
            ) : null}
            {etRepeatShown ? (
              // health-fu-03: a second ET dose within 14 days (the rows say
              // which animals, the one-animal check names her dose, or the
              // server refused the record) is saved on one of two answers:
              // the vet ordered another, or it was already given without the
              // vet's order (saved, and the vet gets a check duty).
              <div
                data-testid="health-et-repeat"
                data-tone="warning"
                className="space-y-2 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground"
              >
                {etRepeatChecked
                  ? etCheckDoses.map((dose) => (
                      <p
                        key={`${dose.animal_id}-${dose.date}`}
                        role="note"
                        data-testid={`health-et-check-${dose.animal_id}`}
                        className="font-medium"
                      >
                        {t("health.review.recentEt", { date: formatDate(dose.date, language) })}
                      </p>
                    ))
                  : null}
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="et_repeat_acknowledged"
                    data-testid="health-et-repeat-confirm"
                    checked={etRepeatAcked && etRepeatAnswer === "ordered"}
                    onCheckedChange={(checked) => answerEtRepeat("ordered", checked === true)}
                  />
                  <Label id="et-repeat-ack-label" htmlFor="et_repeat_acknowledged" className="font-normal">
                    {t("health.form.etRepeatAck")}
                  </Label>
                </div>
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="et_repeat_already_given"
                    data-testid="health-et-repeat-given"
                    checked={etRepeatAcked && etRepeatAnswer === "given"}
                    onCheckedChange={(checked) => answerEtRepeat("given", checked === true)}
                  />
                  <Label id="et-repeat-given-label" htmlFor="et_repeat_already_given" className="font-normal">
                    {t("health.form.etRepeatGiven")}
                  </Label>
                </div>
              </div>
            ) : null}
            {scope === "animal" && animalDeferrals.length > 0 ? (
              // herd-round-deferrals-and-spacing (D6 (d)): the one deferral rule
              // leaves this goat out of this vaccine on its dose day; a dose
              // already given is saved only with 'Vaccinated anyway' ticked.
              <div data-testid="health-animal-deferral" data-tone="warning"
                className="space-y-2 rounded-lg border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground">
                {animalDeferrals.map((deferral) => (
                  <p key={`${deferral.programme ?? "any"}-${deferral.reason}`} role="note"
                    data-reason={deferral.reason} className="font-medium">
                    {t("health.form.vaccineDeferralWarning", { text: deferralLine(deferral, t, language) })}
                  </p>
                ))}
                <div className="flex items-start gap-2">
                  <Checkbox id="vaccine_deferral_given" data-testid="health-animal-given-anyway"
                    checked={animalGivenAnyway}
                    onCheckedChange={(checked) => setAnimalGivenKey(checked === true ? deferralCheckKey : null)} />
                  <Label htmlFor="vaccine_deferral_given" className="font-normal">
                    {t("health.form.vaccinatedAnyway")}
                  </Label>
                </div>
              </div>
            ) : null}
            {scope === "animal" && wType === "VACCINE" && etCheckAnimalId !== null ? (
              // herd-round-deferrals-and-spacing (R8): 'Not fit today' for this
              // goat (on her own duty, or with no duty).
              <FitnessMarkPanel taskId={etCheckTaskId !== null ? Number(etCheckTaskId) : null}
                taskDueDate={etCheckTaskId !== null
                  ? linkableHealthTasks.find((task) => String(task.id) === String(etCheckTaskId))?.due_date
                  : undefined}
                testId="animal-fitness" disabled={recordMutation.isPending}
                goats={[{ id: Number(etCheckAnimalId), tag: animalDeferrals[0]?.animal_tag ?? `#${etCheckAnimalId}` }]}
                onMarked={() => void queryClient.invalidateQueries({ queryKey: ["vaccine-deferral-check"] })}
                onVoided={() => void queryClient.invalidateQueries({ queryKey: ["vaccine-deferral-check"] })} />
            ) : null}
            {scope !== "animal" && bulkPreview !== null && medicineCurrent.leftOut.length > 0 ? (
              // medicine-register: the goats answered 'Not given: leave out'
              // stay named, each with a way back onto the record.
              <div className="space-y-1 text-sm" data-testid="medicine-left-out">
                <p>
                  {t("health.medicine.leftOutList", {
                    tags: bulkPreview.target_animals
                      .filter((animal) => medicineCurrent.leftOut.includes(animal.id))
                      .map((animal) => animal.tag_number)
                      .join(", "),
                  })}
                </p>
                <div className="flex flex-wrap gap-2">
                  {bulkPreview.target_animals
                    .filter((animal) => medicineCurrent.leftOut.includes(animal.id))
                    .map((animal) => (
                      <Button
                        key={animal.id}
                        type="button"
                        size="sm"
                        variant="outline"
                        data-testid={`medicine-put-back-${animal.id}`}
                        onClick={() => {
                          const leftOutMarks = { ...medicineCurrent.leftOutMarks };
                          delete leftOutMarks[animal.id];
                          changeMedicine({
                            ...medicineCurrent,
                            leftOut: medicineCurrent.leftOut.filter((id) => id !== animal.id),
                            leftOutMarks,
                          });
                        }}
                      >
                        {t("health.medicine.putBack", { tag: animal.tag_number })}
                      </Button>
                    ))}
                </div>
              </div>
            ) : null}
            {medicineCheckBody !== null ? (
              <MedicinePanel
                check={medicineCheck}
                status={medicineStatus}
                scope={scope}
                eventType={wType}
                recordDate={medicineRecordDate}
                today={farmToday()}
                animals={
                  scope === "animal"
                    ? []
                    : (bulkPreview?.target_animals ?? []).map((animal) => ({
                        id: animal.id,
                        tag: animal.tag_number,
                      }))
                }
                products={pickedProducts.map((product) => ({
                  id: product.id,
                  name: product.name,
                  substances: product.substances ?? [],
                  strengths: Object.fromEntries(
                    (product.ingredients ?? []).map((item) => [item.substance, item.mg_per_ml ?? null]),
                  ),
                }))}
                linkedBatchDuty={
                  scope === "batch" &&
                  isLinkedBatchDuty(
                    wTaskId && wTaskId !== NONE
                      ? linkableHealthTasks.find((task) => String(task.id) === wTaskId)
                      : undefined,
                  )
                }
                offerNoMedicine={noMedicineOffered(medicineQuestion, medicineCurrent)}
                choices={medicineCurrent}
                onChange={changeMedicine}
                sellerDose={medicineQuestion.sellerDose}
                omissionsAllowed={omissionsAllowed(medicineQuestion, medicineCurrent.productIds.length)}
                giverIds={programmeGiverIds(pickedProducts, programmeClassesFor(wType, wTemplateName))}
                typedName={medicineQuestion.productName}
                typedDate={medicineQuestion.withdrawalUntil}
                targetTyped={medicineQuestion.diseaseTarget !== ""}
                failureReason={medicineFailureReason}
                rememberedAlternatives={medicineRemembered.alternatives}
                rememberedProhibited={medicineRemembered.prohibited}
                vetName={medicineQuestion.vetName}
              />
            ) : null}
            {recordError && (
              <p role="alert" className="text-sm text-destructive">
                {recordError} {t("health.form.errorSuffix")}
              </p>
            )}
            {roundEditBlocking ? (
              // hfu-12: announced, since it sits far below the round panel
              // at the top of a scrolling dialog (the panel repeats it).
              <p id="round-pending-hint" data-testid="round-pending-hint"
                role="status" aria-live="polite"
                className="text-sm text-muted-foreground">
                {t("health.round.finishPendingChange")}
              </p>
            ) : null}
            <DialogFooter>
              <Button
                type="submit"
                disabled={
                  isSubmitting ||
                  eventSubmission.pending ||
                  previewMutation.isPending ||
                  roundEditBlocking ||
                  nextDueConfirmBlocking ||
                  recentDoseBlocking ||
                  etRepeatBlocking ||
                  closeNotDue ||
                  componentsBlocking ||
                  nothingToRecord ||
                  medicineSaveBlocked
                }
                aria-describedby={submitDescribedBy}
              >
                {/* Branch on the mutation actually in flight: a single-animal
                    event never previews, so keying this off bulkPreview
                    announced "Reviewing targets…" while the immutable event
                    was being written. */}
                {previewMutation.isPending
                  ? t("health.form.reviewing")
                  : isSubmitting || eventSubmission.pending
                    ? t("health.form.saving")
                    : scope !== "animal" && !bulkPreview
                      ? t("health.form.reviewTargets")
                      : closingAlreadyDosed
                        ? t("health.form.closeDutyAlreadyDosed")
                      : scope !== "animal"
                        ? previewCount === 1
                          ? t("health.form.confirmForOne", { count: previewCount })
                          : t("health.form.confirmForMany", { count: previewCount })
                        : recordError
                          ? t("health.form.retrySave")
                          : t("health.form.save")}
              </Button>
            </DialogFooter>
            </fieldset>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** medicine-fu-01: a number as the log shows it (at most 3 decimals). */
function logNumber(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(Number(Number(value).toFixed(3)));
}

/** medicine-fu-01 (pa-22 part 4): the dose a product link stored, as the
 *  check showed it when the record was saved (null when it stored none). */
function storedDoseLine(t: TFn, product: NonNullable<HealthEventOut["products"]>[number]): string | null {
  if (product.dose_mg == null) return null;
  const amount =
    product.dose_ml != null
      ? t("health.log.doseAmount", { ml: logNumber(product.dose_ml), mg: logNumber(product.dose_mg) })
      : t("health.log.doseAmountMg", { mg: logNumber(product.dose_mg) });
  const weighed = product.dose_weight_on ? formatDate(product.dose_weight_on) : "";
  const basis =
    product.dose_band_kg != null
      ? t("health.log.doseBand", {
          amount,
          band: logNumber(product.dose_band_kg),
          weight: logNumber(product.dose_weight_kg),
          date: weighed,
        })
      : t("health.log.doseOwn", { amount, weight: logNumber(product.dose_weight_kg), date: weighed });
  const dose = product.dose_dilute ? t("health.log.doseDiluted", { dose: basis }) : basis;
  return t("health.log.dose", { product: product.name, dose });
}

/** medicine-register: a record's medicine facts in the log (the vet's
 *  authority for a shorter hold, a course, the day the doses were given, the
 *  toltrazuril heap, the products given and left out, a treatment that gave
 *  no medicine, and the cautions answered 'Given anyway'). An older record
 *  carries none and shows none. medicine-fu-01: the prescription (the vet
 *  and its reference), a reserve antibiotic's justification, a dose given
 *  without a recorded prescription or by the seller, and each product's
 *  dose as shown when saved. */
function MedicineLogLines({ event, className }: { event: HealthEventOut; className?: string }) {
  const t = useT();
  const given = (event.products ?? []).filter((product) => product.given);
  const leftOut = (event.products ?? []).filter((product) => !product.given);
  const marks = (event.medicine_cautions ?? []).map((kind) =>
    t(`health.log.markKind.${kind}` as Parameters<typeof t>[0]),
  );
  const justification =
    event.reserve_justification_kind === "CULTURE" || event.reserve_justification_kind === "VET_REASON"
      ? t(`health.log.justification.${event.reserve_justification_kind}`, {
          text: event.reserve_justification ?? "",
        })
      : null;
  const lines = [
    event.prescription_state === "PRESCRIBED" && event.prescription_ref
      ? t("health.log.prescription", { vet: event.vet_name ?? "", ref: event.prescription_ref })
      : null,
    justification,
    event.prescription_state === "MISSING" ? t("health.log.prescriptionMissing") : null,
    event.prescription_state === "SELLER" ? t("health.log.prescriptionSeller") : null,
    ...given.map((product) => storedDoseLine(t, product)),
    event.withdrawal_authority ? t("health.log.authority", { authority: event.withdrawal_authority }) : null,
    event.course_days ? t("health.log.course", { days: event.course_days }) : null,
    event.dosed_on ? t("health.log.dosedOn", { date: formatDate(event.dosed_on) }) : null,
    event.manure_heap_until ? t("health.log.manure", { date: formatDate(event.manure_heap_until) }) : null,
    leftOut.length > 0 ? t("health.log.productsGiven", { products: given.map((p) => p.name).join(", ") }) : null,
    leftOut.length > 0 ? t("health.log.productsLeftOut", { products: leftOut.map((p) => p.name).join(", ") }) : null,
    event.no_medicine_given ? t("health.log.noMedicine") : null,
    marks.length > 0 ? t("health.log.marks", { marks: marks.join(", ") }) : null,
  ].filter((line): line is string => line !== null);
  if (lines.length === 0) return null;
  return (
    <div className={className} data-testid={`health-event-medicine-${event.id}`}>
      {lines.map((line) => (
        <p key={line}>{line}</p>
      ))}
    </div>
  );
}

export default function HealthPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div className="space-y-6" role="status" aria-live="polite">
          <PageHeader
            title={t("health.page.title")}
            description={t("health.page.description")}
          />
          <span className="sr-only">{t("health.page.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="health.view"
        label={t("health.page.title")}
        description={t("health.page.description")}
        cards={2}
      >
        <HealthPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
