"use client";

/** Feed inventory — stock levels, add-stock per row, mix a recipe batch
 * (parity with v1 feeding/inventory.html + the mix form from recipes.html),
 * and each ingredient's alert level (feeding-05). `?low=1` — the link on the
 * Farm Manager's "Buy feed" duty — lists only the items below their level. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Package, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  useAddStockApiFeedingInventoryItemIdAddPost,
  useListFinishedStockApiFeedingFinishedStockGet,
  useListInventoryApiFeedingInventoryGet,
  useListRecipesApiFeedingRecipesGet,
  useMixBatchApiFeedingMixPost,
  useUpdateInventoryItemApiFeedingInventoryItemIdPatch,
} from "@/api/generated/endpoints";
import type { FeedInventoryOut } from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { InlineLoading, PageSkeleton } from "@/components/skeletons";
import { Button, buttonVariants } from "@/components/ui/button";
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
} from "@/components/ui/table";
import { ApiError } from "@/lib/api-client";
import { useMutationError } from "@/lib/mutations";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { useDraftScope } from "@/lib/draft-scope";
import { formatMoney } from "@/lib/format";
import { useT, type TFn } from "@/lib/i18n";
import { LOW_STOCK_PARAM } from "@/lib/feed-reorder";
import { mapServerError } from "@/lib/server-error-phrases";
import { invalidateFarmData } from "@/lib/query-invalidation";
import {
  formatPersistedKg,
  isPersistableNonnegativeMoney,
  MIN_PERSISTED_KG,
} from "@/lib/persisted-numbers";
import { FEEDING_TABS, SectionNav } from "@/components/section-nav";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";


/** Optional non-negative number: blank → undefined (same shape as backend schemas). */
const optNum = (schema: z.ZodNumber) =>
  z.preprocess(
    (v) => (v === "" || v === null || v === undefined ? undefined : Number(v)),
    schema.optional(),
  );

const buildAddStockSchema = (t: TFn) =>
  z
    .object({
      qty_kg: z.coerce
        .number()
        .positive(t("feeding.validation.qtyPositive"))
        .min(MIN_PERSISTED_KG, t("feeding.validation.kgMin"))
        // Mirrors QuantityKgFloat (le=1_000_000, schemas/common.py): a fat-fingered
        // quantity should fail inline instead of as an opaque server 422.
        .max(1_000_000, t("feeding.validation.qtyMax")),
      price_per_kg: optNum(
        z
          .number()
          .nonnegative(t("feedingInventory.validation.priceNegative"))
          .max(1_000_000_000, t("feedingInventory.validation.priceMax"))
          .refine(
            isPersistableNonnegativeMoney,
            t("feedingInventory.validation.priceFloor"),
          ),
      ),
    })
    .superRefine((values, ctx) => {
      if (values.price_per_kg === undefined || values.price_per_kg === 0) return;

      // Mirror the service's persisted precision closely enough to catch an
      // inevitably zero or over-limit derived expense before submission.  The
      // backend remains authoritative and performs Decimal HALF_UP arithmetic.
      const normalizedQty = Math.round(values.qty_kg * 1_000) / 1_000;
      const normalizedPrice = Math.round(values.price_per_kg * 100) / 100;
      const total = normalizedQty * normalizedPrice;
      if (total < 0.005) {
        ctx.addIssue({
          code: "custom",
          path: ["price_per_kg"],
          // The backend rounds derived expense HALF_UP to whole paise; a total
          // under half a paisa rounds to ₹0.00 and is not bookable.
          message: t("feedingInventory.validation.restockTotalTooSmall"),
        });
      } else if (total > 1_000_000_000.004) {
        ctx.addIssue({
          code: "custom",
          path: ["price_per_kg"],
          message: t("feedingInventory.validation.restockCostMax"),
        });
      }
    });
type AddStockInput = z.input<ReturnType<typeof buildAddStockSchema>>;
type AddStockValues = z.output<ReturnType<typeof buildAddStockSchema>>;

/** Add stock for one inventory row (feeding.manage). A price books a FEED
 * expense, so the per-kg price field is offered only to whoever records money
 * — the owner or a finance.manage holder (`canPrice`, ui-bug-03); the API
 * refuses a price from anyone else with 403. Everyone else receives the
 * quantity, and the hint says who records the bill under Finance. The
 * pricer's hint (feeding-fu-03) keeps this dialog to feed arriving now: a
 * delivery the crew already added is priced as a Feed expense under Finance,
 * since adding it again would overstate stock on hand and hold back the
 * FEED_REORDER duty. */
function AddStockDialog({
  item,
  canPrice,
  touch = false,
}: {
  item: FeedInventoryOut;
  canPrice: boolean;
  touch?: boolean;
}) {
  const mutationErrorMessage = useMutationError();
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();
  const t = useT();
  const mut = useAddStockApiFeedingInventoryItemIdAddPost();
  const addFlight = useSingleFlight();
  // ui-bug-02-fu: the delivery this dialog holds. Saving it on a later try
  // settles its failure. The form keeps it across a close and reopen, so it
  // is a new delivery only once a save clears the form or the page is opened
  // again; another delivery's success never closes this one's failure.
  const draft = useDraftScope(`inventory:add:${item.id}`);
  const addStockSchema = useMemo(() => buildAddStockSchema(t), [t]);
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<AddStockInput, unknown, AddStockValues>({ resolver: zodResolver(addStockSchema) });

  async function onSubmit(values: AddStockValues) {
    await addFlight.run(async () => {
      const farmScope = captureFarmScope();
      const scope = draft.current();
      try {
        const res = await mut.mutateAsync({
          itemId: item.id,
          // Never a price from someone the API refuses it from, whatever
          // a stale form holds.
          data: {
            qty_kg: values.qty_kg,
            price_per_kg: canPrice ? (values.price_per_kg ?? null) : null,
          },
        });
        // The API quantizes qty_kg to 3 dp (ROUND_HALF_UP) before it touches the
        // balance, so confirming the typed value would put a quantity that was
        // never stored in writing. Report the balance the server came back with.
        if (!farmScope()) return;
        toast.success(
          res.status === 200
            ? t("feedingInventory.stockAddedToast", {
                ingredient: item.ingredient,
                kg: formatPersistedKg(res.data.qty_on_hand),
              })
            : t("feedingInventory.stockAddedSimpleToast", { ingredient: item.ingredient }),
          { scope },
        );
        invalidateFarmData(queryClient);
        reset();
        draft.renew();
        setOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        toast.error(mutationErrorMessage(err), { scope });
      }
    });
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        size="sm"
        variant="outline"
        // ≥44px on the below-md stock cards — 36px sits under every mobile
        // touch guideline outside a compact table row.
        className={touch ? "h-11 px-4" : undefined}
        disabled={addFlight.pending}
        onClick={() => setOpen(true)}
      >
        {t("feedingInventory.addStock")}
      </Button>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>
            {t("feedingInventory.addStockTitle", { ingredient: item.ingredient })}
          </DialogTitle>
        </DialogHeader>
        {canPrice && (
          <p className="text-sm text-muted-foreground">{t("feedingInventory.addStockHint")}</p>
        )}
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          <fieldset disabled={isSubmitting || addFlight.pending} className="contents">
          <div className="space-y-1.5">
            <Label htmlFor={`qty-${item.id}`}>{t("feedingInventory.qtyLabel")}</Label>
            <Input
              id={`qty-${item.id}`}
              type="number"
              step="0.001"
              min="0.0005"
              aria-invalid={Boolean(errors.qty_kg) || undefined}
              aria-describedby={errors.qty_kg ? `qty-${item.id}-error` : undefined}
              {...register("qty_kg")}
            />
            {errors.qty_kg && (
              <p id={`qty-${item.id}-error`} role="alert" className="text-sm text-destructive">
                {errors.qty_kg.message}
              </p>
            )}
          </div>
          {canPrice ? (
          <div className="space-y-1.5">
            <Label htmlFor={`price-${item.id}`}>{t("feedingInventory.priceLabel")}</Label>
            <Input
              id={`price-${item.id}`}
              type="number"
              step="0.01"
              min="0"
              max="1000000000"
              inputMode="decimal"
              aria-invalid={Boolean(errors.price_per_kg) || undefined}
              aria-describedby={errors.price_per_kg ? `price-${item.id}-error` : undefined}
              {...register("price_per_kg")}
            />
            {errors.price_per_kg && (
              <p id={`price-${item.id}-error`} role="alert" className="text-sm text-destructive">
                {errors.price_per_kg.message}
              </p>
            )}
          </div>
          ) : (
            <p data-testid="add-stock-price-hint" className="text-sm text-muted-foreground">
              {t("feedingInventory.priceHint")}
            </p>
          )}
          <DialogFooter>
            <Button type="submit" disabled={isSubmitting || addFlight.pending}>
              {isSubmitting || addFlight.pending
                ? t("feedingInventory.adding")
                : t("feedingInventory.add")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Small-inclusion ingredients: 0.5–1.5 kg of each 100 kg batch (app/seed.py
 * FEED_RECIPES), so 10 kg covers roughly 7–20 batches and the alert-level
 * field suggests it. Only a placeholder: nothing is stored until the manager
 * saves a level. */
const SMALL_INCLUSION_INGREDIENTS: ReadonlySet<string> = new Set([
  "Mineral mix",
  "Salt",
  "Limestone (feed-grade calcite)",
  "Ammonium chloride (feed grade)",
]);
const SMALL_INCLUSION_PLACEHOLDER_KG = "10";
const MAX_REORDER_LEVEL_KG = 1_000_000;

/** Whole grams: the API refuses (422) a level finer than 0.001 kg. */
function isWholeGrams(value: number): boolean {
  const grams = value * 1000;
  return Math.abs(grams - Math.round(grams)) < 1e-6;
}

const buildReorderSchema = (t: TFn) =>
  z.object({
    reorder_level: z
      .string()
      .trim()
      .min(1, t("feedingInventory.validation.levelRequired"))
      .refine(
        (raw) => Number.isFinite(Number(raw)) && Number(raw) > 0,
        t("feedingInventory.validation.levelPositive"),
      )
      .refine(
        (raw) => !(Number(raw) > MAX_REORDER_LEVEL_KG),
        t("feedingInventory.validation.levelMax"),
      )
      .refine(
        (raw) => !Number.isFinite(Number(raw)) || isWholeGrams(Number(raw)),
        t("feedingInventory.validation.levelGrams"),
      ),
  });
type ReorderValues = z.infer<ReturnType<typeof buildReorderSchema>>;

/** Set or clear one ingredient's alert level (feeding.rations, the Farm
 * Manager's and the owner's). Stock below the level counts toward the
 * manager's one "Buy feed" duty; "No alerts" (null) turns it off. */
function ReorderLevelDialog({ item, touch = false }: { item: FeedInventoryOut; touch?: boolean }) {
  const mutationErrorMessage = useMutationError();
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();
  const t = useT();
  const mut = useUpdateInventoryItemApiFeedingInventoryItemIdPatch();
  const flight = useSingleFlight();
  // ui-bug-02-fu: an alert level saved on a later try settles its failure.
  const scope = `inventory:reorder:${item.id}`;
  const schema = useMemo(() => buildReorderSchema(t), [t]);
  const current = item.reorder_level === null ? "" : String(item.reorder_level);
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<ReorderValues>({
    resolver: zodResolver(schema),
    defaultValues: { reorder_level: current },
  });
  const busy = isSubmitting || flight.pending;

  function openDialog() {
    // Start from what is stored now, not from an earlier unsaved edit.
    reset({ reorder_level: current });
    setOpen(true);
  }

  async function save(level: number | null) {
    await flight.run(async () => {
      const farmScope = captureFarmScope();
      try {
        const res = await mut.mutateAsync({ itemId: item.id, data: { reorder_level: level } });
        if (!farmScope()) return;
        const stored = res.status === 200 ? res.data.reorder_level : level;
        toast.success(
          stored === null
            ? t("feedingInventory.reorder.offToast", { ingredient: item.ingredient })
            : t("feedingInventory.reorder.savedToast", {
                ingredient: item.ingredient,
                kg: formatPersistedKg(stored),
              }),
          { scope },
        );
        // The level moves the low flag and the manager's duty: refetch both.
        invalidateFarmData(queryClient);
        setOpen(false);
      } catch (err) {
        if (!farmScope()) return;
        toast.error(mutationErrorMessage(err), { scope });
      }
    });
  }

  function onSubmit(values: ReorderValues) {
    // The typed decimal, without binary-float noise (12.345, not 12.344999…).
    return save(Math.round(Number(values.reorder_level) * 1000) / 1000);
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        size="sm"
        variant="outline"
        className={touch ? "h-11 px-4" : undefined}
        data-testid={`reorder-edit-${item.id}`}
        aria-label={t("feedingInventory.reorder.editAria", { ingredient: item.ingredient })}
        disabled={flight.pending}
        onClick={openDialog}
      >
        {t("feedingInventory.reorder.edit")}
      </Button>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>
            {t("feedingInventory.reorder.title", { ingredient: item.ingredient })}
          </DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">{t("feedingInventory.reorder.hint")}</p>
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          <fieldset disabled={busy} className="contents">
            <div className="space-y-1.5">
              <Label htmlFor={`reorder-${item.id}`}>{t("feedingInventory.reorder.label")}</Label>
              <Input
                id={`reorder-${item.id}`}
                type="number"
                step="0.001"
                min="0.001"
                max={MAX_REORDER_LEVEL_KG}
                inputMode="decimal"
                placeholder={
                  SMALL_INCLUSION_INGREDIENTS.has(item.ingredient)
                    ? SMALL_INCLUSION_PLACEHOLDER_KG
                    : undefined
                }
                aria-invalid={Boolean(errors.reorder_level) || undefined}
                aria-describedby={errors.reorder_level ? `reorder-${item.id}-error` : undefined}
                {...register("reorder_level")}
              />
              {errors.reorder_level && (
                <p id={`reorder-${item.id}-error`} role="alert" className="text-sm text-destructive">
                  {errors.reorder_level.message}
                </p>
              )}
            </div>
            <DialogFooter className="gap-2">
              <Button
                type="button"
                variant="outline"
                data-testid={`reorder-off-${item.id}`}
                // Already off: nothing to turn off.
                disabled={busy || item.reorder_level === null}
                onClick={() => void save(null)}
              >
                {t("feedingInventory.reorder.noAlerts")}
              </Button>
              <Button type="submit" disabled={busy}>
                {busy ? t("feedingInventory.reorder.saving") : t("feedingInventory.reorder.save")}
              </Button>
            </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const buildMixSchema = (t: TFn) =>
  z.object({
    recipe_code: z.string().min(1, t("feeding.validation.pickRecipe")),
    batches: z.coerce
      .number()
      .int(t("feedingInventory.validation.wholeBatches"))
      .min(1, t("feedingInventory.validation.batchesMin"))
      .max(50, t("feedingInventory.validation.batchesMax")),
  });
type MixInput = z.input<ReturnType<typeof buildMixSchema>>;
type MixValues = z.output<ReturnType<typeof buildMixSchema>>;

/** Mix recipe batches (1 batch = 100 kg), decrementing inventory (feeding.manage).
 * Controlled by the page: the header action and the mixed-feed empty state
 * both open the same single dialog instance. */
function MixBatchDialog({
  open,
  onOpenChange,
  flight,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Lifted so every opener can disable itself while a mix write is in flight. */
  flight: ReturnType<typeof useSingleFlight>;
}) {
  const mutationErrorMessage = useMutationError();
  const [shortage, setShortage] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const t = useT();
  const mut = useMixBatchApiFeedingMixPost();
  const mixFlight = flight;
  const mixSchema = useMemo(() => buildMixSchema(t), [t]);

  const recipesQuery = useListRecipesApiFeedingRecipesGet({ query: { enabled: open } });
  const recipes = recipesQuery.data?.status === 200 ? recipesQuery.data.data.recipes : [];
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const recipeItems: Record<string, string> = Object.fromEntries(
    recipes.map((r) => [r.code, `${r.name} (${r.code})`]),
  );

  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<MixInput, unknown, MixValues>({
    resolver: zodResolver(mixSchema),
    defaultValues: { recipe_code: "", batches: 1 },
  });
  const wRecipeCode = useWatch({ control, name: "recipe_code" });
  // ui-bug-02-fu: the mix this dialog holds. A mix typed after the reset on
  // open is a new one, so its success never closes an earlier mix's failure.
  const draft = useDraftScope("inventory:mix");
  const renewDraft = draft.renew;
  // The openers reset the form, which clears react-hook-form's `isSubmitting`
  // — the submit button's only in-flight guard — and blanks recipe_code so the
  // retyped request body no longer matches the in-flight one's Idempotency-Key.
  // Guard outside react-hook-form so reset cannot reach it. The dialog stays
  // mounted for the whole page, so the draft resets on every closed→open
  // transition (previously the trigger button did this before opening). A
  // stale shortage cannot survive that transition: every close path runs the
  // Dialog onOpenChange below, which clears it. The reset also starts a new
  // entry for the toast scope (ui-bug-02-fu).
  useEffect(() => {
    if (open) {
      reset({ recipe_code: "", batches: 1 });
      renewDraft();
    }
  }, [open, reset, renewDraft]);

  async function onSubmit(values: MixValues) {
    await mixFlight.run(async () => {
      const farmScope = captureFarmScope();
      setShortage(null);
      // ui-bug-02-fu: this ration's mix made on a later try from this dialog
      // settles its failure; another ration's, or a mix typed after the
      // dialog was opened again, does not.
      const scope = `${draft.current()}:${values.recipe_code}`;
      try {
        await mut.mutateAsync({ data: { recipe_code: values.recipe_code, batch_kg: values.batches * 100 } });
        if (!farmScope()) return;
        toast.success(t("feedingInventory.mixedToast", { kg: values.batches * 100 }), { scope });
        invalidateFarmData(queryClient);
        reset();
        onOpenChange(false);
      } catch (err) {
        if (!farmScope()) return;
        // Insufficient stock comes back as a 400 with the shortage detail — show it in the dialog.
        if (err instanceof ApiError && err.status === 400) {
          setShortage(mapServerError(t, err.detail, err.status, err.code, err));
        } else {
          toast.error(mutationErrorMessage(err), { scope });
        }
      }
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) setShortage(null);
        onOpenChange(v);
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("feedingInventory.mixTitle")}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">{t("feedingInventory.mixHint")}</p>
        {shortage && (
          <p className="rounded-md border border-warning/40 bg-warning-tint/50 p-3 text-sm text-warning-tint-foreground">
            {t("feedingInventory.cannotMix", { detail: shortage })}
          </p>
        )}
        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          <fieldset disabled={isSubmitting || mixFlight.pending} className="contents">
          <div className="space-y-1.5">
            <Label htmlFor="mix-recipe">{t("feedingInventory.recipe")}</Label>
            {recipesQuery.isLoading && (
              <InlineLoading>{t("feedingInventory.loadingRecipes")}</InlineLoading>
            )}
            {recipesQuery.isError && (
              <div role="alert" className="space-y-2 text-sm text-destructive">
                <p>{t("feedingInventory.recipesLoadFailed")}</p>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void recipesQuery.refetch()}
                >
                  {t("feedingInventory.retryRecipes")}
                </Button>
              </div>
            )}
            <Select
              value={wRecipeCode}
              onValueChange={(v) => setValue("recipe_code", v, { shouldValidate: true })}
              items={recipeItems}
              disabled={recipesQuery.isLoading || recipesQuery.isError}
            >
              <SelectTrigger id="mix-recipe" className="w-full">
                <SelectValue placeholder={t("feedingInventory.recipePlaceholder")} />
              </SelectTrigger>
              <SelectContent>
                {recipes.map((r) => (
                  <SelectItem key={r.code} value={r.code}>
                    {r.name} ({r.code})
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
            <Label htmlFor="batches">{t("feedingInventory.batchesLabel")}</Label>
            <Input
              id="batches"
              type="number"
              step="1"
              min="1"
              max="50"
              inputMode="numeric"
              aria-invalid={Boolean(errors.batches) || undefined}
              aria-describedby={errors.batches ? "mix-batches-error" : undefined}
              {...register("batches")}
            />
            {errors.batches && (
              <p id="mix-batches-error" role="alert" className="text-sm text-destructive">
                {errors.batches.message}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button
              type="submit"
              disabled={
                isSubmitting ||
                mixFlight.pending ||
                recipesQuery.isLoading ||
                recipesQuery.isError
              }
            >
              {isSubmitting || mixFlight.pending
                ? t("feedingInventory.mixing")
                : t("feedingInventory.mixBatch")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Suspense boundary required because the content reads useSearchParams(). */
export default function InventoryPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div className="space-y-6" role="status" aria-live="polite">
          <PageHeader
            title={t("feedingInventory.title")}
            description={t("feedingInventory.description")}
          />
          <span className="sr-only">{t("feedingInventory.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="feeding.view"
        label={t("feedingInventory.title")}
        description={t("feedingInventory.description")}
        cards={2}
      >
        <InventoryPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}

function InventoryPageContent({ perms }: { perms: PermissionsState }) {
  const { can } = perms;
  const t = useT();
  const searchParams = useSearchParams();
  // ?low=1: only the items below their alert level (the "Buy feed" duty's
  // "Open stock" link). Any other value shows the whole store.
  const lowOnly = searchParams.get(LOW_STOCK_PARAM) === "1";
  const allowed = can("feeding.view");
  const canManage = can("feeding.manage");
  // An alert level is the manager's decision, like a pen's ration (the
  // PATCH needs feeding.rations; the feed crew's feeding.manage is refused).
  const canSetLevels = can("feeding.rations");
  // Whoever records money prices a delivery (ui-bug-03, UI-063); the crew
  // and the Farm Manager receive it unpriced.
  const canPrice = perms.isOwner || can("finance.manage");
  /** One mix dialog shared by the header action and the empty-state CTA. */
  const [mixOpen, setMixOpen] = useState(false);
  const mixFlight = useSingleFlight();

  const query = useListInventoryApiFeedingInventoryGet({ query: { enabled: allowed } });
  const allItems = query.data?.status === 200 ? query.data.data : undefined;
  // The server's low flag is the one rule (stock strictly below a set
  // level); the page never re-derives it from the numbers.
  const items = lowOnly ? allItems?.filter((item) => item.below_reorder_level) : allItems;
  const finishedQuery = useListFinishedStockApiFeedingFinishedStockGet({
    query: { enabled: allowed },
  });
  const finishedStock =
    finishedQuery.data?.status === 200 ? finishedQuery.data.data : undefined;

  if (query.isLoading && !items) {
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("feedingInventory.title")}
          description={t("feedingInventory.description")}
        />
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("feedingInventory.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("feedingInventory.title")}
        description={t("feedingInventory.description")}
        actions={
          canManage && (
            <Button
              variant="outline"
              disabled={mixFlight.pending}
              onClick={() => setMixOpen(true)}
            >
              {t("feedingInventory.mixBatch")}
            </Button>
          )
        }
      />

      <SectionNav tabs={FEEDING_TABS} active="inventory" ariaLabelKey="feeding.nav.aria" />

      <DataTableCard title={t("feedingInventory.stockOnHand")}>
        {lowOnly && (
          <div
            data-testid="low-stock-filter"
            data-tone="warning"
            className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning-tint/50 px-3 py-2 text-sm"
          >
            <span>{t("feedingInventory.lowFilter.showing")}</span>
            <Link
              href="/feeding/inventory"
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              {t("feedingInventory.lowFilter.showAll")}
            </Link>
          </div>
        )}
        {query.isError ? (
          <div role="alert" className="space-y-3">
            <p className="text-sm text-destructive">
              {query.error instanceof ApiError
                ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
                : t("feedingInventory.loadFailed")}
            </p>
            <Button type="button" variant="outline" onClick={() => void query.refetch()}>
              {t("feedingInventory.retry")}
            </Button>
          </div>
        ) : items === undefined ? (
          <InlineLoading className="py-4">{t("feedingInventory.loading")}</InlineLoading>
        ) : items.length === 0 && lowOnly ? (
          <EmptyState icon={Package} title={t("feedingInventory.lowFilter.empty")} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={Package}
            title={t("feedingInventory.empty.title")}
            description={t("feedingInventory.empty.description")}
          />
        ) : (
          <>
          {/* Below md the 6-column stock table becomes a card per ingredient
           * — a phone in the feed store must show the low-stock flag and the
           * Add-stock action without panning. */}
          <div className="space-y-2 md:hidden">
            {items.map((item) => {
              const low = item.below_reorder_level;
              return (
                <div
                  key={item.id}
                  data-low={low}
                  className="space-y-1.5 rounded-xl border bg-card p-3 shadow-xs data-[low=true]:border-warning/40 data-[low=true]:bg-warning-tint/50"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{item.ingredient}</span>
                    <span className="tabular-nums text-sm">
                      {formatPersistedKg(item.qty_on_hand)} kg
                      {low && (
                        <span className="ml-1.5 inline-flex items-center align-middle text-warning">
                          <TriangleAlert className="size-4" />
                          <span className="sr-only">{t("feedingInventory.low")}</span>
                        </span>
                      )}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground tabular-nums">
                    {item.reorder_level === null
                      ? t("feedingInventory.cardMetaNoAlerts", {
                          category: item.category,
                          price: formatMoney(item.last_purchase_price_per_kg),
                        })
                      : t("feedingInventory.cardMeta", {
                          category: item.category,
                          level: formatPersistedKg(item.reorder_level),
                          price: formatMoney(item.last_purchase_price_per_kg),
                        })}
                  </p>
                  {(canManage || canSetLevels) && (
                    <div className="flex flex-wrap gap-2 pt-0.5">
                      {canManage && <AddStockDialog item={item} canPrice={canPrice} touch />}
                      {canSetLevels && <ReorderLevelDialog item={item} touch />}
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
                <TableHead>{t("feedingInventory.col.category")}</TableHead>
                <TableHead>{t("feedingInventory.col.ingredient")}</TableHead>
                <TableHead className="text-right">{t("feedingInventory.col.onHand")}</TableHead>
                <TableHead className="text-right">{t("feedingInventory.col.reorderAt")}</TableHead>
                <TableHead className="text-right">{t("feedingInventory.col.lastPrice")}</TableHead>
                {(canManage || canSetLevels) && <TableHead />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => {
                const low = item.below_reorder_level;
                return (
                  <TableRow
                    key={item.id}
                    data-low={low}
                    className="data-[low=true]:bg-warning-tint/50"
                  >
                    <TableCell>{item.category}</TableCell>
                    <TableCell className="font-medium">{item.ingredient}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPersistedKg(item.qty_on_hand)}
                      {low && (
                        <span className="ml-2 inline-flex items-center align-middle text-warning">
                          <TriangleAlert className="size-4" />
                          <span className="sr-only">{t("feedingInventory.low")}</span>
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {item.reorder_level === null
                        ? t("feedingInventory.reorder.noAlerts")
                        : formatPersistedKg(item.reorder_level)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatMoney(item.last_purchase_price_per_kg)}
                    </TableCell>
                    {(canManage || canSetLevels) && (
                      <TableCell>
                        <div className="flex flex-wrap justify-end gap-2">
                          {canManage && <AddStockDialog item={item} canPrice={canPrice} />}
                          {canSetLevels && <ReorderLevelDialog item={item} />}
                        </div>
                      </TableCell>
                    )}
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          </div>
          </>
        )}
      </DataTableCard>
      <DataTableCard
        title={t("feedingInventory.readyTitle")}
        description={t("feedingInventory.readyDescription")}
      >
        {finishedQuery.isLoading ? (
          <InlineLoading className="py-4">{t("feedingInventory.loadingFinished")}</InlineLoading>
        ) : finishedQuery.isError ? (
          <p role="alert" className="text-sm text-destructive">
            {finishedQuery.error instanceof ApiError
              ? mapServerError(t, finishedQuery.error.detail, finishedQuery.error.status, finishedQuery.error.code)
              : t("feedingInventory.finishedLoadFailed")}
          </p>
        ) : !finishedStock || finishedStock.length === 0 ? (
          <EmptyState
            icon={Package}
            title={t("feedingInventory.emptyFinished.title")}
            description={t("feedingInventory.emptyFinished.description")}
          >
            {canManage && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={mixFlight.pending}
                onClick={() => setMixOpen(true)}
              >
                {t("feedingInventory.mixFirstBatch")}
              </Button>
            )}
          </EmptyState>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("feedingInventory.col.recipe")}</TableHead>
                <TableHead>{t("feedingInventory.col.code")}</TableHead>
                <TableHead className="text-right">{t("feedingInventory.col.ready")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {finishedStock.map((stock) => (
                <TableRow key={stock.recipe_code}>
                  <TableCell className="font-medium">{stock.recipe_name}</TableCell>
                  <TableCell>{stock.recipe_code}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatPersistedKg(stock.qty_on_hand)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </DataTableCard>
      <p className="text-sm text-muted-foreground">{t("feedingInventory.footnote")}</p>

      {canManage && <MixBatchDialog open={mixOpen} onOpenChange={setMixOpen} flight={mixFlight} />}
    </div>
  );
}
