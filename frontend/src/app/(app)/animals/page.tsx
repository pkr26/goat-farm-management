"use client";

/** Herd list with bucket/sex/status filters + tag search — parity with v1's animals/list.html. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { PawPrint, Search, SearchX } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  useCreateAnimalApiAnimalsPost,
  useListAnimalsApiAnimalsGet,
} from "@/api/generated/endpoints";
import {
  AnimalCreateInBirthType,
  AnimalCreateInCoatColor,
  AnimalCreateInCurrentBucket,
  AnimalCreateInPurpose,
  AnimalCreateInSex,
  AnimalCreateInSource,
  ListAnimalsApiAnimalsGetBucket,
  ListAnimalsApiAnimalsGetSex,
  ListAnimalsApiAnimalsGetStatus,
  type AnimalCreateIn,
  type ListAnimalsApiAnimalsGetParams,
} from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PaginationControls } from "@/components/pagination-controls";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { InlineLoading, PageSkeleton, TableSkeleton } from "@/components/skeletons";
import { StatusBadge } from "@/components/status-badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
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
  SortableTableHead,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { MAX_ANIMAL_TAG_LENGTH, MAX_FREE_TEXT_LENGTH } from "@/lib/backend-caps";
import { BUCKET_REQUIRED_SEX, bucketAllowsSex } from "@/lib/bucket-sex";
import { enumLabel } from "@/lib/enum-labels";
import { useLanguage, useT, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { farmVocabulary, type FarmVocabulary } from "@/lib/farm-vocabulary";
import { farmToday } from "@/lib/format";
import {
  isPersistableNonnegativeMoney,
  isPersistableNonnegativeWeight,
  MIN_PERSISTED_KG,
} from "@/lib/persisted-numbers";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";
import { MAX_PAGE_OFFSET } from "@/lib/use-url-state";

const ALL = "ALL";
/** ui-bug-06: a bare /animals is the herd on the farm today. Sold, dead and
 * culled goats keep their last pen, so an all-statuses default filled the pen
 * rows (and the header count) with goats that have left. ?status=ALL still
 * lists every status, for audits. */
const DEFAULT_STATUS: string = ListAnimalsApiAnimalsGetStatus.ACTIVE;
const PAGE_SIZE = 50;
/** Mirrors backend/app/api/animals.py `q: Query(max_length=60)`. */
const MAX_TAG_SEARCH = 60;
const clampSearch = (value: string) => value.slice(0, MAX_TAG_SEARCH);
/** Backend MAX_PAGE_OFFSET via the shared mirror (pinned by
 * backend-constants-parity.test.ts): a larger offset is a 422, and an error
 * response never reaches the out-of-range self-healing below — the list
 * would just dead-end. */
const MAX_PAGE = Math.floor(MAX_PAGE_OFFSET / PAGE_SIZE) + 1;
const BUCKETS = Object.values(AnimalCreateInCurrentBucket);
const BIRTH_TYPES = Object.values(AnimalCreateInBirthType);
/** Phenotype coat-colour codes (wire values; labels live in the i18n
 * catalog under animals.coatColor.*). */
const COAT_COLOR_CODES = ["black", "black_patched", "brown", "white", "spotted"] as const;
/** value → label map for the root `items` prop, in the active language:
 * without it, Base UI's Select.Value renders the raw value in the closed
 * trigger. */
const birthTypeItems = (language: "en" | "te"): Record<string, string> =>
  Object.fromEntries(BIRTH_TYPES.map((t) => [t, enumLabel("birthType", t, language)]));
const WORKFLOW_ONLY_INITIAL_BUCKETS = new Set<string>([
  AnimalCreateInCurrentBucket.PREGNANCY_EARLY,
  AnimalCreateInCurrentBucket.PREGNANCY_LATE,
  AnimalCreateInCurrentBucket.DELIVERY,
  AnimalCreateInCurrentBucket.RECOVERY,
]);
const HISTORICAL_IMPORT_BUCKETS = BUCKETS.filter(
  (bucket) => !WORKFLOW_ONLY_INITIAL_BUCKETS.has(bucket),
);
/** animals-01: the Source select is an entry mode. PURCHASED is a new
 * purchase (one-head batch, 45-day quarantine); the owner-only "already on
 * the farm" modes are historical imports into a chosen bucket: BORN, and
 * this client-only value, submitted as PURCHASED with the import reason. */
const EXISTING_PURCHASED = "EXISTING_PURCHASED";
const ENTRY_MODES = [
  AnimalCreateInSource.PURCHASED,
  EXISTING_PURCHASED,
  AnimalCreateInSource.BORN,
] as const;
type EntryMode = (typeof ENTRY_MODES)[number];
const isExistingMode = (mode: string) =>
  mode === EXISTING_PURCHASED || mode === AnimalCreateInSource.BORN;
/** A goat already on the farm never starts in QUARANTINE: an import owns no
 * purchase batch, so no protocol or release duty would ever run for it (and
 * the server refuses a born-on-farm one there). */
const EXISTING_ANIMAL_BUCKETS = HISTORICAL_IMPORT_BUCKETS.filter(
  (bucket) => bucket !== AnimalCreateInCurrentBucket.QUARANTINE,
);
// BUCKET_REQUIRED_SEX / bucketAllowsSex live in @/lib/bucket-sex, shared with
// the animal profile's move dialog.

const bucketLabel = (b: string, language: "en" | "te") => enumLabel("bucket", b, language);
/** value → label map for the root `items` prop: without it, Base UI's
 * Select.Value renders the raw value in the closed trigger. */
const bucketItems = (language: "en" | "te"): Record<string, string> =>
  Object.fromEntries(BUCKETS.map((b) => [b, bucketLabel(b, language)]));
const sexItems = (language: "en" | "te"): Record<string, string> => ({
  [AnimalCreateInSex.F]: enumLabel("sex", "F", language),
  [AnimalCreateInSex.M]: enumLabel("sex", "M", language),
});
// the ALL sentinel labels were hardcoded English; the caller
// passes the localized label (the closed trigger shows it via the `items` map, so it
// must be translated here too, not just in the menu).
const sexFilterItems = (language: "en" | "te", allLabel: string): Record<string, string> => ({
  [ALL]: allLabel,
  ...sexItems(language),
});
const ROW_ACTION_CLASSES = buttonVariants({ variant: "default", size: "sm" });

const statusFilterItems = (language: "en" | "te", allLabel: string): Record<string, string> => ({
  [ALL]: allLabel,
  ...Object.fromEntries(
    Object.values(ListAnimalsApiAnimalsGetStatus).map((s) => [
      s,
      enumLabel("status", s, language),
    ]),
  ),
});

/** Species nouns interpolated into validation messages and dialog hints.
 * English reads the farm vocabulary; Telugu resolves catalog tokens
 * (simulation.token.* precedent, like the animal profile page). */
interface AnimalNouns {
  young: string;
  maleAdult: string;
  femaleAdult: string;
}

const vocabularyNouns = (vocabulary: FarmVocabulary): AnimalNouns => ({
  young: vocabulary.young,
  maleAdult: vocabulary.maleAdult,
  femaleAdult: vocabulary.femaleAdult,
});

const optNum = (schema: z.ZodNumber) =>
  z.preprocess(
  (v) => (v === "" || v === null || v === undefined ? undefined : Number(v)),
    schema.optional(),
  );


/** Completed whole months between two ISO dates, or null when either date is
 * malformed. Exported for direct schema-level testing: the date inputs
 * sanitize values in the browser, so the malformed branch is unreachable
 * through the dialog. */
export function completedMonths(dateOfBirth: string, referenceDate: string): number | null {
  const birth = dateOfBirth.split("-").map(Number);
  const reference = referenceDate.split("-").map(Number);
  if (birth.length !== 3 || reference.length !== 3 || [...birth, ...reference].some(Number.isNaN)) {
    return null;
  }
  const [birthYear, birthMonth, birthDay] = birth;
  const [referenceYear, referenceMonth, referenceDay] = reference;
  let months = (referenceYear - birthYear) * 12 + referenceMonth - birthMonth;
  if (referenceDay < birthDay) months -= 1;
  return months;
}

/** Species-aware create schema: breeding-entry gates and nouns come from the
 * goat thresholds. Exported for direct schema-level testing of the gates the
 * dialog's native inputs cannot produce (e.g. malformed dates). The messages
 * resolve through the i18n catalog, so the factory takes the caller's `t`
 * (animalDetail.buildWeightSchema precedent); the mounted dialog rebuilds it
 * whenever the active language changes. The money/kg floor messages stay the
 * shared persisted-numbers constants the other forms pin. */
export const createAnimalSchema = (
  t: TFn,
  vocabulary: FarmVocabulary,
  nouns: AnimalNouns = vocabularyNouns(vocabulary),
) =>
  z
  .object({
    tag_number: z.string().max(MAX_ANIMAL_TAG_LENGTH).optional().or(z.literal("")),
    name: z.string().max(80).optional(),
    sex: z.enum([AnimalCreateInSex.M, AnimalCreateInSex.F]),
    source: z.enum(ENTRY_MODES),
    // "" until the owner chooses one in an "already on the farm" mode; a new
    // purchase always enters QUARANTINE.
    current_bucket: z.enum(["", ...BUCKETS] as [string, ...string[]]),
    breed: z.string().max(60).optional(),
    // Phenotype descriptors (optional API contract: coat_color / horned).
    // The "" sentinel means "not recorded" and is stripped before submit, so
    // a backend that predates the fields never receives the keys at all.
    coat_color: z.enum(["", ...COAT_COLOR_CODES] as [string, ...string[]]).optional(),
    horned: z.enum(["", "yes", "no"]).optional(),
    date_of_birth: z
      .string()
      .optional()
      .refine((value) => !value || value <= farmToday(), t("animals.validation.dateFuture")),
    estimated_dob: z
      .string()
      .optional()
      .refine((value) => !value || value <= farmToday(), t("animals.validation.dateFuture")),
    birth_type: z.enum([...BIRTH_TYPES] as [string, ...string[]]).optional(),
    birth_weight: optNum(
      z
        .number()
        .min(
          vocabulary.facts.birthWeightKg.min,
          t("animals.validation.birthWeightMin", {
            young: nouns.young,
            min: vocabulary.facts.birthWeightKg.min,
          }),
        )
        .max(
          vocabulary.facts.birthWeightKg.max,
          t("animals.validation.birthWeightMax", {
            young: nouns.young,
            max: vocabulary.facts.birthWeightKg.max,
          }),
        )
        .refine(isPersistableNonnegativeWeight, t("animals.validation.weightMin")),
    ),
    purchase_date: z
      .string()
      .optional()
      .refine((value) => !value || value <= farmToday(), t("animals.validation.dateFuture")),
    purchase_price: optNum(
      z
        .number()
        .nonnegative()
        .max(1_000_000_000, t("animals.validation.purchasePriceMax"))
        .refine(isPersistableNonnegativeMoney, t("animals.validation.moneyMin")),
    ),
    seller_name: z.string().max(120).optional(),
    weight_kg: optNum(
      z
        .number()
        .positive()
        .min(MIN_PERSISTED_KG, t("animals.validation.kgMin"))
        .max(
          vocabulary.facts.maxWeightKg,
          t("animals.validation.weightMax", { max: vocabulary.facts.maxWeightKg }),
        ),
    ),
    weight_date: z
      .string()
      .optional()
      .refine((value) => !value || value <= farmToday(), t("animals.validation.dateFuture")),
    // Keep the resolver output total before the BORN-only audit requirement below.
    // Programmatic/legacy form submissions may omit this optional input, but validation
    // should still follow the normal issue path rather than relying on an
    // undefined-safe string operation.
    historical_import_reason: z.string().max(255).optional().default(""),
    notes: z
      .string()
      .max(MAX_FREE_TEXT_LENGTH, t("animals.validation.textMax", { max: MAX_FREE_TEXT_LENGTH }))
      .optional(),
  })
  .superRefine((values, ctx) => {
    if (values.weight_date && values.weight_kg === undefined) {
      ctx.addIssue({
        code: "custom",
        path: ["weight_kg"],
        message: t("animals.validation.weightDateNeedsWeight"),
      });
    }
    if (!isExistingMode(values.source)) return;

    // Both "already on the farm" modes: the owner chooses the bucket the
    // goat is in, never QUARANTINE (animals-01).
    if (values.current_bucket === "") {
      ctx.addIssue({
        code: "custom",
        path: ["current_bucket"],
        message: t("animals.validation.chooseBucket"),
      });
    } else if (values.current_bucket === AnimalCreateInCurrentBucket.QUARANTINE) {
      ctx.addIssue({
        code: "custom",
        path: ["current_bucket"],
        message: t("animals.validation.existingNoQuarantine"),
      });
    }
    if (
      values.source === EXISTING_PURCHASED &&
      values.purchase_price !== undefined &&
      !values.purchase_date
    ) {
      // Mirrors the server: a historical price books its expense on the
      // purchase date, which it therefore needs.
      ctx.addIssue({
        code: "custom",
        path: ["purchase_date"],
        message: t("animals.validation.historicalPriceNeedsDate"),
      });
    }
    if (!bucketAllowsSex(values.current_bucket, values.sex)) {
      const requiredSex = BUCKET_REQUIRED_SEX[values.current_bucket];
      ctx.addIssue({
        code: "custom",
        path: ["current_bucket"],
        message: t("animals.validation.bucketSex", {
          sex: t(
            requiredSex === AnimalCreateInSex.M
              ? "animals.validation.sexMale"
              : "animals.validation.sexFemale",
          ),
          bucket: values.current_bucket,
        }),
      });
    }
    if (!values.historical_import_reason.trim()) {
      ctx.addIssue({
        code: "custom",
        path: ["historical_import_reason"],
        message: t("animals.validation.importReasonRequired"),
      });
    }
    if (WORKFLOW_ONLY_INITIAL_BUCKETS.has(values.current_bucket)) {
      ctx.addIssue({
        code: "custom",
        path: ["current_bucket"],
        message: t("animals.validation.workflowBuckets"),
      });
    }
    if (values.current_bucket !== AnimalCreateInCurrentBucket.BREEDING) return;

    // Species gates mirror backend/app/models/species.py — a 23-month-old
    // Purchased adults must not be judged by kid thresholds (and vice versa).
    const rules =
      values.sex === AnimalCreateInSex.M ? vocabulary.breedingEntry.male : vocabulary.breedingEntry.female;
    const minimumAge = rules.minMonths;
    const minimumWeight = rules.minWeightKg;
    const recordedDob = values.date_of_birth || values.estimated_dob;
    if (!recordedDob) {
      ctx.addIssue({
        code: "custom",
        path: ["date_of_birth"],
        message: t("animals.validation.breedingNeedsDob"),
      });
    } else {
      const ageMonths = completedMonths(recordedDob, farmToday());
      if (ageMonths === null || ageMonths < minimumAge) {
        ctx.addIssue({
          code: "custom",
          path: ["date_of_birth"],
          message: t("animals.validation.breedingMinAge", {
            animal: values.sex === AnimalCreateInSex.M ? nouns.maleAdult : nouns.femaleAdult,
            min: minimumAge,
          }),
        });
      }
    }
    if (values.weight_kg === undefined || values.weight_kg < minimumWeight) {
      ctx.addIssue({
        code: "custom",
        path: ["weight_kg"],
        message: t("animals.validation.breedingMinWeight", { min: minimumWeight }),
      });
    }
  });
type CreateInput = z.input<ReturnType<typeof createAnimalSchema>>;
type CreateValues = z.output<ReturnType<typeof createAnimalSchema>>;

/** Every native (register) input of the create dialog, blank. Breed is
 * deliberately empty too: the species default shows in the placeholder and
 * is applied on submit — a prefilled value reads as user input and gets
 * saved without a second look. */
const BLANK_NATIVE_INPUTS = {
  tag_number: "",
  name: "",
  breed: "",
  date_of_birth: "",
  estimated_dob: "",
  birth_weight: "",
  weight_kg: "",
  weight_date: "",
  purchase_date: "",
  purchase_price: "",
  seller_name: "",
  historical_import_reason: "",
  notes: "",
} satisfies Partial<CreateInput>;

const emptyToNull = (v: string | undefined) => (v ? v : null);

function pageFromSearchParams(searchParams: URLSearchParams): number {
  const raw = searchParams.get("page") ?? "";
  // Strict grammar (the tasks board's): Number() accepts JS exotics like
  // "0x10" and "1e2" that then jump deep into the register.
  if (!/^(0|[1-9]\d*)$/.test(raw)) return 1;
  const parsed = Number(raw);
  return parsed >= 1 ? Math.min(parsed, MAX_PAGE) : 1;
}

// URL filter values are attacker-controlled: validate each against the
// generated enum and fall back to the filter's default (ALL, or ACTIVE for
// the status), never forwarding a hostile link's garbage into a
// guaranteed-422 request (the finance ledger's pattern).
function bucketFromSearchParams(searchParams: URLSearchParams): string {
  const raw = searchParams.get("bucket");
  const values = Object.values(ListAnimalsApiAnimalsGetBucket) as string[];
  return raw && values.includes(raw) ? raw : ALL;
}

function sexFromSearchParams(searchParams: URLSearchParams): string {
  const raw = searchParams.get("sex");
  const values = Object.values(ListAnimalsApiAnimalsGetSex) as string[];
  return raw && values.includes(raw) ? raw : ALL;
}

/** No status (or an invented one) is the active herd; `status=ALL` is the
 * explicit every-status view. */
function statusFromSearchParams(searchParams: URLSearchParams): string {
  const raw = searchParams.get("status");
  if (raw === ALL) return ALL;
  const values = Object.values(ListAnimalsApiAnimalsGetStatus) as string[];
  return raw && values.includes(raw) ? raw : DEFAULT_STATUS;
}

function animalListUrl({
  pathname,
  paramsKey,
  bucket,
  sex,
  status,
  q,
  page,
}: {
  pathname: string;
  paramsKey: string;
  bucket: string;
  sex: string;
  status: string;
  q: string;
  page: number;
}): string {
  const params = new URLSearchParams(paramsKey);
  const setFilter = (name: string, value: string, emptyValue: string) => {
    if (value === emptyValue) params.delete(name);
    else params.set(name, value);
  };
  setFilter("bucket", bucket, ALL);
  setFilter("sex", sex, ALL);
  // The default status stays out of the URL; ALL is written as status=ALL.
  setFilter("status", status, DEFAULT_STATUS);
  setFilter("q", q.trim(), "");
  // `page` is the canonical browser state; the API offset is derived from it.
  params.delete("offset");
  if (page > 1) params.set("page", String(page));
  else params.delete("page");
  const rest = params.toString();
  return rest ? `${pathname}?${rest}` : pathname;
}

function paramsKeyFromUrl(url: string): string {
  const questionMark = url.indexOf("?");
  return questionMark === -1 ? "" : url.slice(questionMark + 1);
}

function CreateAnimalDialog({
  onCreated,
  isOwner,
  canManagePurchases,
  startOpen = false,
  startExisting = false,
}: {
  onCreated: () => void;
  isOwner: boolean;
  /** Creating a PURCHASED animal books its purchase cascade, which the API
   * gates on purchases.manage (owners always hold it). */
  canManagePurchases: boolean;
  startOpen?: boolean;
  /** ?mode=existing (the dashboard's first step): an owner starts in
   * "Already on the farm – bought earlier"; anyone else ignores it. */
  startExisting?: boolean;
}) {
  const [open, setOpen] = useState(startOpen);
  const createMut = useCreateAnimalApiAnimalsPost();
  const createFlight = useSingleFlight();
  const { language } = useLanguage();
  const t = useT();
  const vocabulary = farmVocabulary;
  // Validation messages and dialog hints interpolate species nouns in the
  // active language (English reads the vocabulary; Telugu the catalog tokens).
  const nouns = useMemo<AnimalNouns>(
    () =>
      language === "en"
        ? vocabularyNouns(vocabulary)
        : {
            young: t("simulation.token.kid"),
            maleAdult: t("simulation.token.buck"),
            femaleAdult: t("simulation.token.doe"),
          },
    [language, t, vocabulary],
  );
  const schema = useMemo(() => createAnimalSchema(t, vocabulary, nouns), [t, vocabulary, nouns]);
  // The dialog's fresh state, frozen at mount. Every native input is named:
  // react-hook-form's reset(values) leaves the DOM value of an omitted
  // registered input in place.
  const [freshValues] = useState<CreateInput>(() => {
    const initialMode: EntryMode =
      startExisting && isOwner ? EXISTING_PURCHASED : AnimalCreateInSource.PURCHASED;
    return {
      ...BLANK_NATIVE_INPUTS,
      sex: AnimalCreateInSex.F,
      source: initialMode,
      // A new purchase enters QUARANTINE; an "already on the farm" mode
      // starts with no bucket, so the owner must choose one.
      current_bucket:
        initialMode === AnimalCreateInSource.PURCHASED ? AnimalCreateInCurrentBucket.QUARANTINE : "",
    };
  });
  const {
    register,
    handleSubmit,
    control,
    reset,
    setValue,
    getValues,
    setFocus,
    formState: { errors, isSubmitting },
  } = useForm<CreateInput, unknown, CreateValues>({
    resolver: zodResolver(schema),
    // Provenance fields are mutually exclusive. Unregistering conditional
    // inputs prevents a value entered under one source from being submitted
    // after the operator switches to the other source.
    shouldUnregister: true,
    defaultValues: freshValues,
  });
  const source = useWatch({ control, name: "source" });
  const sex = useWatch({ control, name: "sex" });
  const currentBucket = useWatch({ control, name: "current_bucket" });
  /** value → label maps for the source and phenotype selects (active
   * language). */
  const sourceItems: Record<string, string> = {
    [AnimalCreateInSource.BORN]: t("animals.create.sourceBorn"),
    [AnimalCreateInSource.PURCHASED]: t("animals.create.sourcePurchased"),
    [EXISTING_PURCHASED]: t("animals.create.sourceExistingPurchased"),
  };
  const existingMode = isExistingMode(source);
  const purchaseMode = source !== AnimalCreateInSource.BORN;
  // quarantine-v2 round B, repair 5 (R44): a buck bought to keep is tested for
  // brucellosis and Johne's with his batch, from his first day.
  const [forBreeding, setForBreeding] = useState(false);
  const asksPurpose = source === AnimalCreateInSource.PURCHASED && sex === AnimalCreateInSex.M;
  const coatColorItems: Record<string, string> = {
    "": t("animals.notRecorded"),
    black: t("animals.coatColor.black"),
    black_patched: t("animals.coatColor.black_patched"),
    brown: t("animals.coatColor.brown"),
    white: t("animals.coatColor.white"),
    spotted: t("animals.coatColor.spotted"),
  };
  const hornedItems: Record<string, string> = {
    "": t("animals.notRecorded"),
    yes: t("common.yes"),
    no: t("common.no"),
  };

  // A new purchase enters QUARANTINE. Any change of mode clears the bucket
  // of an "already on the farm" mode, so the purchase default (or another
  // mode's choice) is never carried into an import (animals-01).
  useEffect(() => {
    if (source === AnimalCreateInSource.PURCHASED) {
      setValue("current_bucket", AnimalCreateInCurrentBucket.QUARANTINE, {
        shouldValidate: true,
      });
    } else {
      setValue("current_bucket", "");
    }
  }, [setValue, source]);

  // A sex change that makes the chosen bucket illegal clears it.
  useEffect(() => {
    if (!isExistingMode(getValues("source"))) return;
    const chosen = getValues("current_bucket");
    if (chosen && !bucketAllowsSex(chosen, sex)) setValue("current_bucket", "");
  }, [getValues, setValue, sex]);

  useEffect(() => {
    if (!isOwner && isExistingMode(source)) {
      setValue("source", AnimalCreateInSource.PURCHASED, { shouldValidate: true });
    }
  }, [isOwner, setValue, source]);

  async function onSubmit(values: CreateValues, addAnother = false) {
    await createFlight.run(async () => {
      const farmScope = captureFarmScope();
      const existing = isExistingMode(values.source);
      try {
        await createMut.mutateAsync({
          data: {
            tag_number: values.tag_number?.trim() || undefined,
            name: values.name?.trim() || null,
            sex: values.sex,
            // The entry mode maps to the wire's source + import reason.
            source:
              values.source === AnimalCreateInSource.BORN
                ? AnimalCreateInSource.BORN
                : AnimalCreateInSource.PURCHASED,
            current_bucket: existing
              ? (values.current_bucket as AnimalCreateInCurrentBucket)
              : AnimalCreateInCurrentBucket.QUARANTINE,
            breed: values.breed?.trim() || vocabulary.defaultBreed,
            // Only sent when the operator actually recorded them: a backend
            // that predates the phenotype contract would 422 the unknown keys.
            ...(values.coat_color
              ? { coat_color: values.coat_color as AnimalCreateInCoatColor }
              : {}),
            ...(values.horned === "yes"
              ? { horned: true }
              : values.horned === "no"
                ? { horned: false }
                : {}),
            date_of_birth: emptyToNull(values.date_of_birth),
            estimated_dob: emptyToNull(values.estimated_dob),
            birth_type: (values.birth_type || null) as AnimalCreateInBirthType,
            birth_weight: values.birth_weight ?? null,
            purchase_date: emptyToNull(values.purchase_date),
            purchase_price: values.purchase_price ?? null,
            seller_name: values.seller_name?.trim() || null,
            weight_kg: values.weight_kg ?? null,
            weight_date: emptyToNull(values.weight_date),
            notes: values.notes?.trim() || null,
            historical_import_reason: existing
              ? values.historical_import_reason.trim() || null
              : null,
            ...(forBreeding && values.source === AnimalCreateInSource.PURCHASED &&
            values.sex === AnimalCreateInSex.M
              ? { purpose: AnimalCreateInPurpose.BREEDING_SIRE }
              : {}),
          } satisfies AnimalCreateIn,
        });
        // The write landed on the farm it was aimed at; a switch since then
        // means this continuation belongs to the previous farm's UI.
        if (!farmScope()) return;
        toast.success(t("animals.toast.added"));
        setForBreeding(false);
        if (addAnother) {
          // Bulk onboarding: the next goat keeps the mode, sex, bucket,
          // reason, seller and purchase date; everything about the goat
          // itself starts blank. A plain save or Cancel later returns the
          // dialog to its fresh state.
          reset({
            ...BLANK_NATIVE_INPUTS,
            sex: values.sex as AnimalCreateInSex,
            source: values.source,
            current_bucket: values.current_bucket,
            historical_import_reason: values.historical_import_reason,
            seller_name: values.seller_name ?? "",
            purchase_date: values.purchase_date ?? "",
          });
          setFocus("tag_number");
        } else {
          reset(freshValues);
          setOpen(false);
        }
        onCreated();
      } catch (err) {
        if (!farmScope()) return;
        toast.error(
          err instanceof ApiError
            ? mapServerError(t, err.detail, err.status, err.code, err)
            : t("common.somethingWentWrong"),
        );
      }
    });
  }

  const showBreedingEntryHint = existingMode && currentBucket === AnimalCreateInCurrentBucket.BREEDING;

  const cancelBusy = isSubmitting || createFlight.pending;

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button disabled={createFlight.pending} onClick={() => setOpen(true)}>
        {t("animals.create.title")}
      </Button>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("animals.create.title")}</DialogTitle>
        </DialogHeader>
        <form onSubmit={handleSubmit((values) => onSubmit(values))} className="space-y-3" noValidate>
          <fieldset disabled={isSubmitting || createFlight.pending} className="contents">
          {/* Phones stack single-column: two forced columns squeezed a
           * date input and a select into ~160px slivers. */}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="tag_number">{t("animals.create.tagNumber")}</Label>
              <Input
                id="tag_number"
                placeholder={t("animals.create.tagPlaceholder", { prefix: vocabulary.tagPrefix })}
                maxLength={MAX_ANIMAL_TAG_LENGTH}
                aria-invalid={Boolean(errors.tag_number) || undefined}
                aria-describedby={errors.tag_number ? "create-tag-error" : undefined}
                {...register("tag_number")}
              />
              {errors.tag_number && (
                <p id="create-tag-error" role="alert" className="text-sm text-destructive">
                  {errors.tag_number.message}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="name">{t("animals.create.name")}</Label>
              <Input
                id="name"
                maxLength={80}
                aria-invalid={Boolean(errors.name) || undefined}
                aria-describedby={errors.name ? "create-name-error" : undefined}
                {...register("name")}
              />
              {errors.name && (
                <p id="create-name-error" role="alert" className="text-sm text-destructive">
                  {errors.name.message}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="animal-sex">{t("animals.create.sexLabel")}</Label>
              <Controller
                control={control}
                name="sex"
                render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange} items={sexItems(language)}>
                    <SelectTrigger id="animal-sex" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={AnimalCreateInSex.F}>
                        {enumLabel("sex", "F", language)}
                      </SelectItem>
                      <SelectItem value={AnimalCreateInSex.M}>
                        {enumLabel("sex", "M", language)}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                )}
              />
            </div>
            {asksPurpose ? (
              <div className="space-y-1 sm:col-span-2">
                <div className="flex items-start gap-2">
                  <Checkbox
                    id="animal-for-breeding"
                    data-testid="animal-for-breeding"
                    checked={forBreeding}
                    aria-describedby="animal-for-breeding-hint"
                    onCheckedChange={(checked) => setForBreeding(checked === true)}
                  />
                  <Label htmlFor="animal-for-breeding" className="font-normal">
                    {t("animals.create.forBreeding")}
                  </Label>
                </div>
                <p id="animal-for-breeding-hint" className="pl-6 text-xs text-muted-foreground">
                  {t("animals.create.forBreedingHint")}
                </p>
              </div>
            ) : null}
            <div className="space-y-1.5">
              <Label htmlFor="animal-source">{t("animals.create.sourceLabel")}</Label>
              {/* The managed-purchase cascade makes PURCHASED a
                  purchases.manage action (BORN stays owner-only), so a
                  caller holding neither grant has no creatable source and the
                  form explains itself instead of offering a dead submit. */}
              {!canManagePurchases && !isOwner && (
                <p role="alert" className="text-sm text-destructive">
                  {t("animals.create.noGrantHint")}
                </p>
              )}
              <Controller
                control={control}
                name="source"
                render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange} items={sourceItems}>
                    <SelectTrigger id="animal-source" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {canManagePurchases && (
                        <SelectItem value={AnimalCreateInSource.PURCHASED}>
                          {t("animals.create.sourcePurchased")}
                        </SelectItem>
                      )}
                      {isOwner && (
                        <SelectItem value={EXISTING_PURCHASED}>
                          {t("animals.create.sourceExistingPurchased")}
                        </SelectItem>
                      )}
                      {isOwner && (
                        <SelectItem value={AnimalCreateInSource.BORN}>
                          {t("animals.create.sourceBorn")}
                        </SelectItem>
                      )}
                    </SelectContent>
                  </Select>
                )}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="animal-bucket">{t("animals.create.bucketLabel")}</Label>
              {source === AnimalCreateInSource.PURCHASED ? (
                <>
                  <Input
                    id="animal-bucket"
                    value={bucketLabel(AnimalCreateInCurrentBucket.QUARANTINE, language)}
                    readOnly
                    aria-invalid={Boolean(errors.current_bucket) || undefined}
                    aria-describedby={errors.current_bucket
                      ? "purchased-quarantine-note create-bucket-error"
                      : "purchased-quarantine-note"}
                  />
                  <p id="purchased-quarantine-note" className="text-xs text-muted-foreground">
                    {t("animals.create.quarantineNote")}
                  </p>
                </>
              ) : (
                <Controller
                  control={control}
                  name="current_bucket"
                  render={({ field }) => (
                    <Select
                      value={field.value || null}
                      onValueChange={field.onChange}
                      items={bucketItems(language)}
                    >
                      <SelectTrigger
                        id="animal-bucket"
                        data-testid="create-bucket"
                        className="w-full"
                        aria-invalid={Boolean(errors.current_bucket) || undefined}
                        aria-describedby={errors.current_bucket ? "create-bucket-error" : undefined}
                      >
                        <SelectValue placeholder={t("animals.create.chooseBucket")} />
                      </SelectTrigger>
                      <SelectContent>
                        {EXISTING_ANIMAL_BUCKETS.filter((b) => bucketAllowsSex(b, sex)).map(
                          (b) => (
                            <SelectItem key={b} value={b}>
                              {bucketLabel(b, language)}
                            </SelectItem>
                          ),
                        )}
                      </SelectContent>
                    </Select>
                  )}
                />
              )}
              {errors.current_bucket && (
                <p id="create-bucket-error" role="alert" className="text-sm text-destructive">
                  {errors.current_bucket.message}
                </p>
              )}
              {showBreedingEntryHint && (
                  <p className="text-xs text-muted-foreground">
                    {t("animals.create.breedingHint", {
                      animal:
                        sex === AnimalCreateInSex.M
                          ? language === "en"
                            ? `a ${vocabulary.maleAdult}`
                            : nouns.maleAdult
                          : language === "en"
                            ? `a ${vocabulary.femaleAdult}`
                            : nouns.femaleAdult,
                      months:
                        sex === AnimalCreateInSex.M
                          ? vocabulary.breedingEntry.male.minMonths
                          : vocabulary.breedingEntry.female.minMonths,
                      weight:
                        sex === AnimalCreateInSex.M
                          ? vocabulary.breedingEntry.male.minWeightKg
                          : vocabulary.breedingEntry.female.minWeightKg,
                    })}
                  </p>
                )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="breed">{t("animals.create.breed")}</Label>
              <Input
                id="breed"
                placeholder={t("animals.create.breedPlaceholder", { breed: vocabulary.defaultBreed })}
                maxLength={60}
                aria-invalid={Boolean(errors.breed) || undefined}
                aria-describedby={errors.breed ? "create-breed-error" : undefined}
                {...register("breed")}
              />
              {errors.breed && (
                <p id="create-breed-error" role="alert" className="text-sm text-destructive">
                  {errors.breed.message}
                </p>
              )}
            </div>
            {/* Phenotype descriptors (optional API contract). Blank means not
             * recorded and is stripped from the payload. */}
            <div className="space-y-1.5">
              <Label htmlFor="animal-coat-color">{t("animals.coatColor")}</Label>
              <Controller
                control={control}
                name="coat_color"
                render={({ field }) => (
                  <Select
                    value={field.value ?? ""}
                    onValueChange={field.onChange}
                    items={coatColorItems}
                  >
                    <SelectTrigger id="animal-coat-color" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="">{t("animals.notRecorded")}</SelectItem>
                      {COAT_COLOR_CODES.map((code) => (
                        <SelectItem key={code} value={code}>
                          {coatColorItems[code]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="animal-horned">{t("animals.horned")}</Label>
              <Controller
                control={control}
                name="horned"
                render={({ field }) => (
                  <Select
                    value={field.value ?? ""}
                    onValueChange={field.onChange}
                    items={hornedItems}
                  >
                    <SelectTrigger id="animal-horned" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="">{t("animals.notRecorded")}</SelectItem>
                      <SelectItem value="yes">{t("common.yes")}</SelectItem>
                      <SelectItem value="no">{t("common.no")}</SelectItem>
                    </SelectContent>
                  </Select>
                )}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="date_of_birth">{t("animals.create.dateOfBirth")}</Label>
              <Input
                id="date_of_birth"
                type="date"
                max={farmToday()}
                aria-invalid={Boolean(errors.date_of_birth) || undefined}
                aria-describedby={errors.date_of_birth ? "create-dob-error" : undefined}
                {...register("date_of_birth")}
              />
              {errors.date_of_birth && (
                <p id="create-dob-error" role="alert" className="text-sm text-destructive">{errors.date_of_birth.message}</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="estimated_dob">{t("animals.create.estimatedDob")}</Label>
              <Input
                id="estimated_dob"
                type="date"
                max={farmToday()}
                aria-invalid={Boolean(errors.estimated_dob) || undefined}
                aria-describedby={errors.estimated_dob ? "create-estimated-dob-error" : undefined}
                {...register("estimated_dob")}
              />
              {errors.estimated_dob && (
                <p id="create-estimated-dob-error" role="alert" className="text-sm text-destructive">{errors.estimated_dob.message}</p>
              )}
            </div>
            {existingMode && (
              <div className="col-span-2 space-y-1.5 rounded-lg border p-3">
                <p className="text-sm text-muted-foreground">
                  {source === AnimalCreateInSource.BORN
                    ? t("animals.create.historicalNote", {
                        parturition:
                          language === "en" ? vocabulary.parturition : t("simulation.token.litter"),
                      })
                    : t("animals.create.existingPurchasedNote")}
                </p>
                <p data-testid="create-recent-purchase-hint" className="text-xs text-muted-foreground">
                  {t("animals.create.recentPurchaseHint")}
                </p>
                <Label htmlFor="historical_import_reason">{t("animals.create.importReasonLabel")}</Label>
                <Textarea
                  id="historical_import_reason"
                  rows={2}
                  maxLength={255}
                  aria-invalid={Boolean(errors.historical_import_reason) || undefined}
                  aria-describedby={errors.historical_import_reason ? "create-historical-reason-error" : undefined}
                  {...register("historical_import_reason")}
                />
                {errors.historical_import_reason && (
                  <p id="create-historical-reason-error" role="alert" className="text-sm text-destructive">
                    {errors.historical_import_reason.message}
                  </p>
                )}
              </div>
            )}
            {source === AnimalCreateInSource.BORN && (
              <>
                <div className="space-y-1.5">
                  <Label htmlFor="animal-birth-type">{t("animals.create.birthType")}</Label>
                  <Controller
                    control={control}
                    name="birth_type"
                    render={({ field }) => (
                      <Select
                        value={field.value ?? ""}
                        onValueChange={field.onChange}
                        items={birthTypeItems(language)}
                      >
                        <SelectTrigger
                          id="animal-birth-type"
                          className="w-full"
                          aria-invalid={Boolean(errors.birth_type) || undefined}
                          aria-describedby={errors.birth_type ? "create-birth-type-error" : undefined}
                        >
                          <SelectValue placeholder="—" />
                        </SelectTrigger>
                        <SelectContent>
                          {BIRTH_TYPES.map((t) => (
                            <SelectItem key={t} value={t}>
{birthTypeItems(language)[t]}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                  />
                  {errors.birth_type && (
                    <p id="create-birth-type-error" role="alert" className="text-sm text-destructive">{errors.birth_type.message}</p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="birth_weight">{t("animals.create.birthWeight")}</Label>
                  <Input
                    id="birth_weight"
                    type="number"
                    step="0.01"
                    min="0.0005"
                    aria-invalid={Boolean(errors.birth_weight) || undefined}
                    aria-describedby={errors.birth_weight ? "create-birth-weight-error" : undefined}
                    {...register("birth_weight")}
                  />
                  {errors.birth_weight && (
                    <p id="create-birth-weight-error" role="alert" className="text-sm text-destructive">{errors.birth_weight.message}</p>
                  )}
                </div>
              </>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="weight_kg">{t("animals.create.entryWeight")}</Label>
              <Input
                id="weight_kg"
                type="number"
                step="0.01"
                min="0.0005"
                aria-invalid={Boolean(errors.weight_kg) || undefined}
                aria-describedby={errors.weight_kg ? "create-weight-error" : undefined}
                {...register("weight_kg")}
              />
              {errors.weight_kg && (
                <p id="create-weight-error" role="alert" className="text-sm text-destructive">{errors.weight_kg.message}</p>
              )}
            </div>
            {existingMode && (
              <div className="space-y-1.5">
                <Label htmlFor="weight_date">{t("animals.create.entryWeightDate")}</Label>
                <Input
                  id="weight_date"
                  type="date"
                  max={farmToday()}
                  aria-invalid={Boolean(errors.weight_date) || undefined}
                  aria-describedby={errors.weight_date ? "create-weight-date-error" : undefined}
                  {...register("weight_date")}
                />
                {errors.weight_date && (
                  <p id="create-weight-date-error" role="alert" className="text-sm text-destructive">{errors.weight_date.message}</p>
                )}
              </div>
            )}
          </div>

          {purchaseMode && (
            <div className="grid gap-3 rounded-lg border p-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="purchase_date">{t("animals.create.purchaseDate")}</Label>
                <Input
                  id="purchase_date"
                  type="date"
                  max={farmToday()}
                  aria-invalid={Boolean(errors.purchase_date) || undefined}
                  aria-describedby={errors.purchase_date ? "create-purchase-date-error" : undefined}
                  {...register("purchase_date")}
                />
                {errors.purchase_date && (
                  <p id="create-purchase-date-error" role="alert" className="text-sm text-destructive">{errors.purchase_date.message}</p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="purchase_price">{t("animals.create.purchasePrice")}</Label>
                <Input
                  id="purchase_price"
                  type="number"
                  step="0.01"
                  min="0"
                  aria-invalid={Boolean(errors.purchase_price) || undefined}
                  aria-describedby={errors.purchase_price ? "create-purchase-price-error" : undefined}
                  {...register("purchase_price")}
                />
                {errors.purchase_price && (
                  <p id="create-purchase-price-error" role="alert" className="text-sm text-destructive">{errors.purchase_price.message}</p>
                )}
              </div>
              <div className="col-span-2 space-y-1.5">
                <Label htmlFor="seller_name">{t("animals.create.sellerName")}</Label>
                <Input
                  id="seller_name"
                  maxLength={120}
                  aria-invalid={Boolean(errors.seller_name) || undefined}
                  aria-describedby={errors.seller_name ? "create-seller-error" : undefined}
                  {...register("seller_name")}
                />
                {errors.seller_name && (
                  <p id="create-seller-error" role="alert" className="text-sm text-destructive">
                    {errors.seller_name.message}
                  </p>
                )}
              </div>
              {source === EXISTING_PURCHASED && (
                <p
                  data-testid="create-historical-expense-hint"
                  className="col-span-2 text-xs text-muted-foreground"
                >
                  {t("animals.create.historicalExpenseHint")}
                </p>
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="notes">{t("animals.create.notes")}</Label>
            <Textarea
              id="notes"
              rows={2}
              maxLength={MAX_FREE_TEXT_LENGTH}
              aria-invalid={Boolean(errors.notes) || undefined}
              aria-describedby={errors.notes ? "create-notes-error" : undefined}
              {...register("notes")}
            />
            {errors.notes && <p id="create-notes-error" role="alert" className="text-sm text-destructive">{errors.notes.message}</p>}
          </div>

          <p className="text-xs text-muted-foreground">{t("animals.create.requiredNote")}</p>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={cancelBusy}
              onClick={() => {
                reset(freshValues);
                setOpen(false);
              }}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              variant="outline"
              data-testid="create-save-add-another"
              disabled={isSubmitting || createFlight.pending || (!canManagePurchases && !isOwner)}
              onClick={() => void handleSubmit((values) => onSubmit(values, true))()}
            >
              {t("animals.create.saveAndAddAnother")}
            </Button>
            <Button
              type="submit"
              disabled={isSubmitting || createFlight.pending || (!canManagePurchases && !isOwner)}
            >
              {isSubmitting || createFlight.pending ? t("animals.create.saving") : t("animals.create.submit")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function AnimalsPageContent({ perms }: { perms: PermissionsState }) {
  const queryClient = useQueryClient();
  const { can, isOwner } = perms;
  const allowed = can("animals.view");
  /** value → label map for the bucket filter Select root, with the raw
   * code as the value. */
  const { language } = useLanguage();
  // page chrome (header, filter sentinels, search placeholder,
  // empty states) renders through the catalog now.
  const t = useT();
  const bucketFilterItems = useMemo(() => {
    const entries = Object.values(ListAnimalsApiAnimalsGetBucket).map((b) => [
      b,
      enumLabel("bucket", b, language),
    ]);
    return { [ALL]: t("animals.filter.allBuckets"), ...Object.fromEntries(entries) };
  }, [language, t]);
  const statusItems = statusFilterItems(language, t("animals.filter.allStatuses"));
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // Key effects and navigation de-duplication by the serialized params; the
  // useSearchParams object identity itself is not stable.
  const paramsKey = searchParams.toString();

  const [bucket, setBucket] = useState(() => bucketFromSearchParams(searchParams));
  const [sex, setSex] = useState(() => sexFromSearchParams(searchParams));
  const [status, setStatus] = useState(() => statusFromSearchParams(searchParams));
  const [q, setQ] = useState(clampSearch(searchParams.get("q") ?? ""));
  const [debouncedQ, setDebouncedQ] = useState(q.trim());
  const [searchNavigationPending, setSearchNavigationPending] = useState(false);
  const navigationSeq = useRef(0);
  /** Dispatched-but-uncommitted list navigations, keyed by a per-dispatch
   *  sequence number so two dispatches to the SAME destination stay two
   *  entries. Each records the `q` its URL actually carries. */
  const pendingComponentNavigations = useRef<Map<number, { key: string; urlQ: string }>>(
    new Map(),
  );
  const [page, setPage] = useState(() => pageFromSearchParams(searchParams));
  /** Client-side sort of the fetched rows — the API's pen/tag order is the
   * default. It runs only while those rows are the whole list (ui-bug-06):
   * see `sortAvailable` below. */
  type SortColumn = "tag" | "age" | "weight";
  const [sortState, setSortState] = useState<{
    column: SortColumn;
    direction: "asc" | "desc";
  } | null>(null);
  const pageNavigationPending = useRef(false);
  const recordComponentNavigation = useCallback((url: string) => {
    // Next 16 gives a newly dispatched navigation priority over the currently
    // pending one — but on a slow device the older navigation's commit can
    // still land first. Keep EVERY dispatch, in dispatch order, so an early
    // commit of an older navigation is not mistaken for a browser/history
    // navigation (which would reset the search input mid-typing).
    //
    // Keying by sequence rather than by destination is load-bearing: keying by
    // destination forced a re-dispatch of an already-pending URL to be deleted
    // and re-inserted, which moved it to the end and broke the very insertion
    // order the consume loop below relies on — so committing an older
    // duplicate destination deleted entries for navigations still in flight.
    //
    // Recording the URL's own `q` (rather than a live edit counter) is the
    // other half: the counter folded in keystrokes the URL does not describe,
    // so an edit made BEFORE the dispatch looked already-represented.
    const key = paramsKeyFromUrl(url);
    pendingComponentNavigations.current.set(++navigationSeq.current, {
      key,
      urlQ: (new URLSearchParams(key).get("q") ?? "").trim(),
    });
  }, []);
  const replaceListUrl = useCallback(
    (url: string) => {
      // Next will not commit a same-URL replace. Recording one would leave a
      // phantom pending entry that keeps the list in "Updating" forever.
      if (paramsKeyFromUrl(url) === paramsKey) {
        if (pendingComponentNavigations.current.size === 0) return;
        // A same-URL navigation is still load-bearing when it supersedes an
        // older transition away from this URL. Next's navigation queue uses
        // the newer dispatch to discard the older action, but it produces no
        // new search-param commit for us to consume. Clear our superseded
        // entries without recording a phantom, then dispatch the cancellation.
        pendingComponentNavigations.current.clear();
        setSearchNavigationPending(false);
        router.replace(url);
        return;
      }
      recordComponentNavigation(url);
      // The destination query can already be fresh in React Query's cache,
      // so `isFetching` is not a reliable navigation guard. Keep rows hidden
      // until Next commits this URL; otherwise a row click can race the
      // outstanding replace and be pulled back from the profile page.
      setSearchNavigationPending(true);
      router.replace(url);
    },
    [paramsKey, recordComponentNavigation, router],
  );
  const pushListUrl = useCallback(
    (url: string) => {
      if (paramsKeyFromUrl(url) === paramsKey) {
        if (pendingComponentNavigations.current.size === 0) return;
        pendingComponentNavigations.current.clear();
        setSearchNavigationPending(false);
        // Cancelling back to the current URL must not create another history
        // entry even though the transition being superseded was a push.
        router.replace(url);
        return;
      }
      recordComponentNavigation(url);
      setSearchNavigationPending(true);
      router.push(url);
    },
    [paramsKey, recordComponentNavigation, router],
  );
  // Same-route client navigations (e.g. a dashboard bucket link while already
  // on /animals) change the params — re-sync the filters. Keyed
  // off the param STRING: useSearchParams' object identity isn't stable.
  useEffect(() => {
    const params = new URLSearchParams(paramsKey);
    const pending = pendingComponentNavigations.current;
    // A single commit to a destination satisfies every earlier dispatch up to
    // the NEWEST matching one. This matters for A -> B -> C -> B: Next applies
    // only the final B navigation, so consuming the oldest B would strand C
    // and the final B as phantom pending entries forever.
    let matchedSeq: number | undefined;
    for (const [seq, entry] of pending) {
      if (entry.key === paramsKey) {
        matchedSeq = seq;
      }
    }
    const matched = matchedSeq === undefined ? undefined : pending.get(matchedSeq);
    // The input holds text this committing URL does not describe, so the
    // operator has typed since it was dispatched. Preserve their edit and let
    // its debounce issue the next URL; external/history navigations (no match)
    // still rehydrate the input normally.
    const hasNewerSearchEdit = matched !== undefined && q.trim() !== matched.urlQ;
    const hasUnmatchedPending = pending.size > 0;
    if (matchedSeq !== undefined) {
      // Consume the matched dispatch plus everything dispatched before it:
      // Next has discarded those, and a lingering entry would make a later
      // browser/history navigation to the same params look component-owned.
      // Genuinely later dispatches survive — they may still commit.
      for (const seq of [...pending.keys()]) {
        if (seq > matchedSeq) break;
        pending.delete(seq);
      }
    } else {
      // A URL that was not initiated by this list is browser/app
      // navigation and remains authoritative.
      if (hasUnmatchedPending) {
        pending.clear();
      }
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setBucket(bucketFromSearchParams(params));
    setSex(sexFromSearchParams(params));
    setStatus(statusFromSearchParams(params));
    const nextQ = clampSearch(params.get("q") ?? "");
    if (!hasNewerSearchEdit) {
      setQ(nextQ);
      setDebouncedQ(nextQ.trim());
    }
    // A matching older navigation may commit while a newer filter/page
    // navigation is still in flight. That newer URL remains authoritative,
    // so do not briefly expose rows described by the older commit.
    setSearchNavigationPending(hasNewerSearchEdit || pending.size > 0);
    setPage(pageFromSearchParams(params));
    // `q` is read but deliberately NOT a dependency: this effect must run only
    // when the URL commits. Adding it would re-run the whole filter re-sync on
    // every keystroke, fighting the debounce. The closure here belongs to the
    // render in which `paramsKey` changed, so the `q` it reads is current.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paramsKey]);
  // ?new=1 opens the create dialog once; strip it so a reload doesn't reopen
  // the dialog. Latch the flag on the first render (like /breeding and
  // /kidding do): the strip effect runs while permissions are still loading,
  // i.e. before CreateAnimalDialog is ever mounted, so reading the live
  // params at render time loses the /animals/new deep link on a cold load.
  const [openFromUrl] = useState(() => searchParams.get("new") === "1");
  // animals-01: ?mode=existing (the owner's first welcome step) opens the
  // dialog in "Already on the farm – bought earlier"; latched like new=1.
  const [existingFromUrl] = useState(
    () => searchParams.get("new") === "1" && searchParams.get("mode") === "existing",
  );
  const newParamStripPending = useRef(false);
  useEffect(() => {
    const params = new URLSearchParams(paramsKey);
    if (params.get("new") !== "1") {
      newParamStripPending.current = false;
      return;
    }
    // Strict Mode replays mount effects. A second identical replacement can
    // never produce a distinct params commit, so its pending-navigation entry
    // would otherwise survive forever and misclassify a later history visit.
    if (newParamStripPending.current) return;
    newParamStripPending.current = true;
    params.delete("new");
    params.delete("mode");
    const rest = params.toString();
    replaceListUrl(rest ? `${pathname}?${rest}` : pathname);
  }, [paramsKey, pathname, replaceListUrl]);
  // Debounce the search box (~300ms) so typing doesn't fire a request per
  // keystroke; the input itself stays instant.
  useEffect(() => {
    const handle = setTimeout(() => {
      const normalizedQ = q.trim();
      setDebouncedQ(normalizedQ);
      const urlQ = (new URLSearchParams(paramsKey).get("q") ?? "").trim();
      if (normalizedQ === urlQ) {
        // This effect also re-runs after filter changes. An unchanged search
        // term must not clear the guard owned by an uncommitted filter/page
        // navigation.
        setSearchNavigationPending(pendingComponentNavigations.current.size > 0);
        return;
      }
      // Keep stale list rows non-interactive until Next has committed the URL
      // replacement. Otherwise a quick row click can race this replacement
      // and be sent back from /animals/:id to the list query.
      setSearchNavigationPending(true);
      setPage(1);
      const url = animalListUrl({
        pathname,
        paramsKey,
        bucket,
        sex,
        status,
        q: normalizedQ,
        page: 1,
      });
      replaceListUrl(url);
    }, 300);
    return () => clearTimeout(handle);
  }, [bucket, paramsKey, pathname, q, replaceListUrl, sex, status]);

  const params: ListAnimalsApiAnimalsGetParams = {
    ...(bucket !== ALL && { bucket: bucket as ListAnimalsApiAnimalsGetBucket }),
    ...(sex !== ALL && { sex: sex as ListAnimalsApiAnimalsGetSex }),
    ...(status !== ALL && { status: status as ListAnimalsApiAnimalsGetStatus }),
    ...(status === ALL && { include_all_statuses: true }),
    ...(debouncedQ && { q: debouncedQ }),
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const query = useListAnimalsApiAnimalsGet(params, { query: { enabled: allowed } });
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const searchPending = q.trim() !== debouncedQ || searchNavigationPending;
  const total = Math.max(0, payload?.total ?? 0);
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const pageOutOfRange = payload !== undefined && page > totalPages;
  /** Distinguishes "herd is empty" (offer the first entry) from "filters
   * exclude everything" (offer to clear them). The default status (ACTIVE) is
   * not a filter: clearing filters returns to it. */
  const filtersActive =
    bucket !== ALL ||
    sex !== ALL ||
    status !== DEFAULT_STATUS ||
    debouncedQ.trim() !== "";

  useEffect(() => {
    if (!query.isFetching) pageNavigationPending.current = false;
  }, [page, query.isFetching]);

  useEffect(() => {
    if (!pageOutOfRange) return;
    const handle = window.setTimeout(() => setPage(totalPages), 0);
    // The replacement is the external synchronization performed by this
    // effect; its helper also raises the interaction guard in the same render
    // so cached rows cannot flash before the URL commit.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    replaceListUrl(
      animalListUrl({
        pathname,
        paramsKey,
        bucket,
        sex,
        status,
        q: debouncedQ,
        page: totalPages,
      }),
    );
    return () => window.clearTimeout(handle);
  }, [
    bucket,
    debouncedQ,
    pageOutOfRange,
    paramsKey,
    pathname,
    replaceListUrl,
    sex,
    status,
    totalPages,
  ]);

  function changeFilter(
    field: "bucket" | "sex" | "status",
    value: string,
  ) {
    const next = { bucket, sex, status, q: q.trim(), page: 1, [field]: value };
    if (field === "bucket") setBucket(value);
    else if (field === "sex") setSex(value);
    else setStatus(value);
    setDebouncedQ(next.q);
    setPage(1);
    replaceListUrl(animalListUrl({ pathname, paramsKey, ...next }));
  }

  /** One-shot filter reset: clears every filter and the search box in a
   * single URL write (per-field changeFilter calls would race on q). The
   * individual setters are belt-and-braces: the committed URL drives the
   * params-sync effect, which re-homes every one of these from the search
   * params one render later (hand-mutation of any setter passes the
   * clear-filters request test through that re-sync). */
  function clearFilters() {
    setBucket(ALL);
    setSex(ALL);
    setStatus(DEFAULT_STATUS);
    setQ("");
    setDebouncedQ("");
    setPage(1);
    const clearedUrlArgs = {
      pathname,
      paramsKey,
      bucket: ALL,
      sex: ALL,
      status: DEFAULT_STATUS,
      q: "",
      page: 1,
    };
    replaceListUrl(animalListUrl(clearedUrlArgs));
  }

  function changePage(nextPage: number) {
    if (
      pageNavigationPending.current ||
      query.isFetching ||
      nextPage < 1 ||
      nextPage > totalPages
    ) {
      return;
    }
    pageNavigationPending.current = true;
    setPage(nextPage);
    pushListUrl(
      animalListUrl({
        pathname,
        paramsKey,
        bucket,
        sex,
        status,
        q: debouncedQ,
        page: nextPage,
      }),
    );
  }

  function refresh() {
    if (page !== 1) {
      setPage(1);
      replaceListUrl(
        animalListUrl({
          pathname,
          paramsKey,
          bucket,
          sex,
          status,
          q: debouncedQ,
          page: 1,
        }),
      );
    }
    invalidateFarmData(queryClient);
  }


  const dataLoading = query.isLoading || searchPending || pageOutOfRange;
  /** ui-bug-06: the sort runs in the browser over the rows on screen. When
   * the result spans pages it would rank page 1 only (page 1's heaviest males
   * are not the herd's), so the headers stand down with a hint to filter
   * first. A chosen sort is kept and resumes once the list fits again. */
  const sortAvailable = total <= PAGE_SIZE;
  const sortHintId = useId();
  const sort = sortAvailable ? sortState : null;
  const toggleSort = (column: string) => {
    if (!sortAvailable) return;
    setSortState((prev) =>
      prev?.column === column
        ? prev.direction === "asc"
          ? { column: column as SortColumn, direction: "desc" }
          : null
        : { column: column as SortColumn, direction: "asc" },
    );
  };
  const listedAnimals = payload?.animals ?? [];
  const sortedAnimals = sort
    ? [...listedAnimals].sort((a, b) => {
        const dir = sort.direction === "asc" ? 1 : -1;
        if (sort.column === "tag") {
          // Explicit locale: the host-locale collation made the same tag set sort
          // differently on a Telugu tablet and an English desktop; tags are the
          // backend's "G-XXXXX" scheme, so pin "en".
          return a.tag_number.localeCompare(b.tag_number, "en") * dir;
        }
        if (sort.column === "age") {
          return ((a.age_months ?? -1) - (b.age_months ?? -1)) * dir;
        }
        return ((a.latest_weight_kg ?? -1) - (b.latest_weight_kg ?? -1)) * dir;
      })
    : listedAnimals;

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("animals.pageTitle")}
        description={t("animals.pageDescription")}
        actions={
          can("animals.create") && (
            <CreateAnimalDialog
              onCreated={refresh}
              isOwner={isOwner}
              canManagePurchases={can("purchases.manage")}
              startOpen={openFromUrl}
              startExisting={existingFromUrl}
            />
          )
        }
      />

      <div className="flex flex-wrap items-center gap-3">
        <Select
          value={bucket}
          onValueChange={(value) => changeFilter("bucket", value)}
          items={bucketFilterItems}
        >
          <SelectTrigger aria-label={t("animals.filter.byBucket")}>
            <SelectValue placeholder={t("animals.filter.allBuckets")} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t("animals.filter.allBuckets")}</SelectItem>
            {Object.values(ListAnimalsApiAnimalsGetBucket).map((b) => (
              <SelectItem key={b} value={b}>
                {enumLabel("bucket", b, language)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={sex}
          onValueChange={(value) => changeFilter("sex", value)}
          items={sexFilterItems(language, t("animals.filter.bothSexes"))}
        >
          <SelectTrigger aria-label={t("animals.filter.bySex")}>
            <SelectValue placeholder={t("animals.filter.bothSexes")} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t("animals.filter.bothSexes")}</SelectItem>
            <SelectItem value={ListAnimalsApiAnimalsGetSex.F}>
              {enumLabel("sex", "F", language)}
            </SelectItem>
            <SelectItem value={ListAnimalsApiAnimalsGetSex.M}>
              {enumLabel("sex", "M", language)}
            </SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={status}
          onValueChange={(value) => changeFilter("status", value)}
          items={statusItems}
        >
          <SelectTrigger aria-label={t("animals.filter.byStatus")}>
            <SelectValue placeholder={t("animals.filter.allStatuses")} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t("animals.filter.allStatuses")}</SelectItem>
            {Object.values(ListAnimalsApiAnimalsGetStatus).map((s) => (
              <SelectItem key={s} value={s}>
                {statusItems[s]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <div className="relative w-full sm:w-auto">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("animals.filter.searchPlaceholder")}
            aria-label={t("animals.filter.searchAriaLabel")}
            maxLength={60}
            className="w-full pl-8 sm:w-56"
          />
        </div>
      </div>

      {dataLoading || query.isFetching ? (
        <div role="status" aria-live="polite" className="space-y-3">
          {/* Stale rows stand down during a refetch (they may describe the
           * previous filter/page); the spinner line is the polite signal. */}
          <InlineLoading>{dataLoading ? t("animals.list.loading") : t("animals.list.updating")}</InlineLoading>
          <TableSkeleton />
        </div>
      ) : query.isError ? (
        <ErrorState
          title={t("common.somethingWentWrong")}
          description={
            query.error instanceof ApiError
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
              : t("animals.list.loadFailed")
          }
          onRetry={() => void query.refetch()}
          retryLabel={t("animals.list.retry")}
        >
          {filtersActive ? (
            <Button type="button" variant="ghost" className="h-11" onClick={clearFilters}>
              {t("animals.empty.clearFilters")}
            </Button>
          ) : null}
        </ErrorState>
      ) : !payload || payload.animals.length === 0 ? (
        filtersActive ? (
          <EmptyState
            icon={SearchX}
            title={t("animals.empty.filteredTitle")}
            description={t("animals.empty.filteredDescription")}
          >
            <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
              {t("animals.empty.clearFilters")}
            </Button>
            {/* ui-bug-06: the default hides sold, dead and culled goats, so a
             * search for a goat that has left finds nothing here. Widening
             * to every status keeps the search and the other filters. */}
            {status === DEFAULT_STATUS && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                data-testid="animals-empty-all-statuses"
                onClick={() => changeFilter("status", ALL)}
              >
                {t("animals.filter.allStatuses")}
              </Button>
            )}
          </EmptyState>
        ) : (
          <EmptyState
            icon={PawPrint}
            title={t("animals.empty.noneActive")}
            description={t("animals.empty.noneDescription")}
          >
            {can("animals.create") && (
              <Link
                href="/animals/new"
                className={ROW_ACTION_CLASSES}
              >
                {t("animals.empty.addAnimal")}
              </Link>
            )}
            {/* animals-fu-02: with no filter chosen the list is the default
             * status (ACTIVE): the goats on the farm now. A farm whose goats
             * have all been sold, died or culled keeps them one tap away. */}
            {status === DEFAULT_STATUS && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                data-testid="animals-empty-all-statuses"
                onClick={() => changeFilter("status", ALL)}
              >
                {t("animals.filter.allStatuses")}
              </Button>
            )}
          </EmptyState>
        )
      ) : (
        <DataTableCard
          title={t("animals.list.title")}
          description={
            payload.total === 1
              ? t("animals.list.description_one", { count: payload.total })
              : t("animals.list.description_many", { count: payload.total })
          }
        >
          {/* Below md the 8-column table becomes a card per animal — panning
           * a 760px table inside a 390px phone is not a list, it's a scroll
           * toy. */}
          <div className="space-y-2 md:hidden">
            {sortedAnimals.map((a) => (
              <Link
                key={a.id}
                href={`/animals/${a.id}`}
                className="block rounded-xl border bg-card p-3 transition-colors hover:bg-muted/50"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium" dir="auto">{a.tag_number}</span>
                  <span className="inline-flex flex-wrap items-center justify-end gap-1">
                    {a.sex === "M" && a.retain_as_sire === true && (
                      <StatusBadge status="RETAINED_SIRE" data-testid={`retain-as-sire-badge-${a.id}`}>
                        {t("animals.retainAsSire.badge")}
                      </StatusBadge>
                    )}
                    <StatusBadge status={a.status}>
                      {enumLabel("status", a.status, language)}
                    </StatusBadge>
                  </span>
                </div>
                {a.name && <p className="text-sm text-muted-foreground">{a.name}</p>}
                <p className="mt-1 text-xs text-muted-foreground">
                  {enumLabel("sex", a.sex, language)} · {enumLabel("bucket", a.current_bucket, language)} ·{" "}
                  {a.breed}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {a.age_months != null ? `${t("animals.list.ageMonths", { count: a.age_months })} · ` : ""}
                  {a.latest_weight_kg != null
                    ? t("common.kg", { value: a.latest_weight_kg.toFixed(1) })
                    : t("animals.list.weightNotRecorded")}
                </p>
              </Link>
            ))}
          </div>
          <div className="hidden md:block">
            {/* The phone cards have no sort controls, so the hint lives with
             * the table's headers. */}
            {!sortAvailable && (
              <p
                id={sortHintId}
                data-testid="animals-sort-hint"
                className="mb-2 text-sm text-muted-foreground"
              >
                {t("animals.list.sortNeedsOnePage")}
              </p>
            )}
            <Table className="min-w-[760px]">
              <TableHeader>
                <TableRow>
                  <SortableTableHead
                    column="tag"
                    label={t("animals.list.colTag")}
                    direction={sort?.column === "tag" ? sort.direction : null}
                    onSort={toggleSort}
                    disabled={!sortAvailable}
                    disabledReasonId={sortHintId}
                  />
                  <TableHead>{t("animals.list.colName")}</TableHead>
                  <TableHead>{t("animals.list.colSex")}</TableHead>
                  <TableHead>{t("animals.list.colBreed")}</TableHead>
                  <TableHead>{t("animals.list.colBucket")}</TableHead>
                  <TableHead>{t("animals.list.colStatus")}</TableHead>
                  <SortableTableHead
                    column="age"
                    label={t("animals.list.colAge")}
                    className="text-right"
                    direction={sort?.column === "age" ? sort.direction : null}
                    onSort={toggleSort}
                    disabled={!sortAvailable}
                    disabledReasonId={sortHintId}
                  />
                  <SortableTableHead
                    column="weight"
                    label={t("animals.list.colWeight")}
                    className="text-right"
                    direction={sort?.column === "weight" ? sort.direction : null}
                    onSort={toggleSort}
                    disabled={!sortAvailable}
                    disabledReasonId={sortHintId}
                  />
                </TableRow>
              </TableHeader>
              <TableBody>
                {sortedAnimals.map((a) => (
                  <TableRow key={a.id}>
                    <TableCell>
                      <Link
                        href={`/animals/${a.id}`}
                        className="font-medium text-foreground hover:text-primary"
                      >
                        <span dir="auto">{a.tag_number}</span>
                      </Link>
                      {/* decision-7-extras: a male kept for breeding. */}
                      {a.sex === "M" && a.retain_as_sire === true && (
                        <StatusBadge
                          status="RETAINED_SIRE"
                          className="ms-2"
                          data-testid={`retain-as-sire-row-badge-${a.id}`}
                        >
                          {t("animals.retainAsSire.badge")}
                        </StatusBadge>
                      )}
                    </TableCell>
                    <TableCell dir="auto">{a.name ?? "—"}</TableCell>
                    <TableCell>{enumLabel("sex", a.sex, language)}</TableCell>
                    <TableCell>{a.breed}</TableCell>
                    <TableCell>{enumLabel("bucket", a.current_bucket, language)}</TableCell>
                    <TableCell>
                      <StatusBadge status={a.status}>
                        {enumLabel("status", a.status, language)}
                      </StatusBadge>
                    </TableCell>
                    <TableCell className="text-right">{a.age_months ?? "—"}</TableCell>
                    <TableCell className="text-right">
                      {a.latest_weight_kg != null
                        ? t("common.kg", { value: a.latest_weight_kg.toFixed(1) })
                        : "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </DataTableCard>
      )}

      {payload && !searchPending && !query.isFetching && !query.isError && !pageOutOfRange && (
        <PaginationControls
          total={total}
          limit={PAGE_SIZE}
          offset={(page - 1) * PAGE_SIZE}
          onOffsetChange={(nextOffset) => changePage(Math.floor(nextOffset / PAGE_SIZE) + 1)}
          label={t("animals.list.paginationLabel")}
        />
      )}
    </div>
  );
}

/** Suspense boundary required because the content reads useSearchParams(). */
export default function AnimalsPage() {
  const perms = usePermissions();
  // M-12: the gate's label/description mirror the page header, so they resolve through
  // the same catalog keys.
  const t = useT();
  return (
    <Suspense
      fallback={
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("common.loading")}</span>
          <PageSkeleton cards={1} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="animals.view"
        label={t("animals.pageTitle")}
        description={t("animals.pageDescription")}
        cards={1}
        announce
      >
        <AnimalsPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
