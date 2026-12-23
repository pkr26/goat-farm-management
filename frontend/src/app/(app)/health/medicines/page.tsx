"use client";

/**
 * The farm's medicine register (medicine-register): each medicine or vaccine
 * the farm buys, entered once from its label (owner action 'Each product
 * purchase'). A record that names one links it and takes its sale hold from
 * the label's goat value, the goat table or the off-label rule; a banned
 * ingredient is refused, and so is a strength (mg per ml) that is not the
 * composition line's figure for its ingredient (the name's when the
 * composition gives none), so a label's "3% w/v" typed as 3 never shows ten
 * times the dose: the dialog and the list show each strength's % w/v beside
 * it. A product is never edited: archive it and add it
 * again (records keep their dates). The reference card states the goat
 * table, the doses and the procedures the record form shows.
 */

import { useQueryClient } from "@tanstack/react-query";
import { Archive, BookOpen, Pill, Plus } from "lucide-react";
import { Suspense, useState, type FormEvent } from "react";

import {
  getMedicineRegisterApiHealthMedicinesGetQueryKey,
  useArchiveMedicineApiHealthMedicinesProductIdArchivePost,
  useMedicineRegisterApiHealthMedicinesGet,
  useRegisterMedicineApiHealthMedicinesPost,
  useScheduleTemplatesApiHealthScheduleTemplatesGet,
} from "@/api/generated/endpoints";
import type { MedicineProductIn, MedicineProductOut } from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { InlineLoading, PageSkeleton } from "@/components/skeletons";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { useT, type MessageKey, type TFn } from "@/lib/i18n";
import { percentWv, ruleLabel, substanceLabel, SUBSTANCE_CODES } from "@/lib/medicines";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";

const ROUTES = ["ORAL", "SC", "IM", "IV", "TOPICAL", "INTRANASAL"] as const;
const PROHIBITED = new Set([
  "nitrofuran",
  "nitroimidazole",
  "glycopeptide",
  "chloramphenicol",
  "colistin",
  "streptomycin",
  "dihydrostreptomycin",
  "sulphamethoxazole",
  "carbadox",
]);

function steps(t: TFn, prefix: string, count: number): string[] {
  return Array.from({ length: count }, (_, index) => t(`${prefix}.step${index + 1}` as MessageKey));
}

/** An ingredient on the list: its strength in mg per ml and, beside it, the
 * label's % w/v (round-4 repair), so a strength typed from a percentage as it
 * stands (3 for "3% w/v") reads 0.3% w/v against the label. */
function ingredientText(t: TFn, substance: string, mgPerMl: number | null | undefined): string {
  const percent = percentWv(mgPerMl);
  if (mgPerMl == null || percent === null) return substanceLabel(t, substance);
  return `${substanceLabel(t, substance)} ${mgPerMl} mg/ml (${t("medicines.strengthPercent", { percent })})`;
}

function holdText(t: TFn, product: MedicineProductOut): string {
  return product.hold
    ? t("medicines.holdDays", { days: product.hold.days, basis: ruleLabel(t, product.hold.rule) })
    : t("medicines.noHold");
}

interface Draft {
  name: string;
  kind: "MEDICINE" | "VACCINE";
  route: string;
  composition: string;
  strengths: Record<string, string>;
  goatDays: string;
  nil: boolean;
  longestDays: string;
  programmes: string[];
  notes: string;
}

const EMPTY_DRAFT: Draft = {
  name: "",
  kind: "MEDICINE",
  route: "ORAL",
  composition: "",
  strengths: {},
  goatDays: "",
  nil: false,
  longestDays: "",
  programmes: [],
  notes: "",
};

function AddMedicineDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (next: boolean) => void }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [error, setError] = useState<string | null>(null);
  const mutation = useRegisterMedicineApiHealthMedicinesPost();
  const templates = useScheduleTemplatesApiHealthScheduleTemplatesGet({
    query: { enabled: open, staleTime: Infinity },
  });
  const vaccinePrograms =
    templates.data?.status === 200
      ? templates.data.data.templates.filter((item) => item.event_type === "VACCINE").map((item) => item.name)
      : [];
  const nilMissing = draft.goatDays.trim() === "0" && !draft.nil;
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch });

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (nilMissing || !draft.name.trim()) return;
    const body: MedicineProductIn = {
      name: draft.name.trim(),
      kind: draft.kind,
      ...(draft.route ? { route: draft.route as MedicineProductIn["route"] } : {}),
      ...(draft.composition.trim() ? { composition: draft.composition.trim() } : {}),
      ...(draft.kind === "MEDICINE"
        ? {
            ingredients: Object.entries(draft.strengths).map(([substance, strength]) => ({
              substance: substance as NonNullable<MedicineProductIn["ingredients"]>[number]["substance"],
              ...(strength.trim() ? { mg_per_ml: Number(strength) } : {}),
            })),
          }
        : { programmes: draft.programmes }),
      ...(draft.goatDays.trim() ? { label_goat_meat_days: Number(draft.goatDays) } : {}),
      ...(draft.nil ? { label_goat_nil_confirmed: true } : {}),
      ...(draft.longestDays.trim() ? { label_longest_meat_days: Number(draft.longestDays) } : {}),
      ...(draft.notes.trim() ? { notes: draft.notes.trim() } : {}),
    };
    setError(null);
    try {
      await mutation.mutateAsync({ data: body });
      toast.success(t("medicines.saved"));
      void queryClient.invalidateQueries({ queryKey: getMedicineRegisterApiHealthMedicinesGetQueryKey() });
      setDraft(EMPTY_DRAFT);
      onOpenChange(false);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? mapServerError(t, err.detail, err.status, err.code, err)
          : t("medicines.dialog.save"),
      );
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("medicines.dialog.title")}</DialogTitle>
        </DialogHeader>
        <form className="space-y-4" onSubmit={(event) => void submit(event)} data-testid="medicine-add-form">
          <div className="space-y-1.5">
            <Label htmlFor="medicine-name">{t("medicines.dialog.name")}</Label>
            <Input
              id="medicine-name"
              maxLength={120}
              value={draft.name}
              onChange={(event) => set({ name: event.target.value })}
            />
          </div>
          <fieldset className="space-y-1">
            <legend className="text-sm font-medium">{t("medicines.dialog.kind")}</legend>
            <div className="flex gap-2">
              {(["MEDICINE", "VACCINE"] as const).map((kind) => (
                <Button
                  key={kind}
                  type="button"
                  size="sm"
                  variant={draft.kind === kind ? "default" : "outline"}
                  aria-pressed={draft.kind === kind}
                  data-testid={`medicine-kind-${kind}`}
                  onClick={() => set({ kind, strengths: {}, programmes: [] })}
                >
                  {t(`medicines.kind.${kind}`)}
                </Button>
              ))}
            </div>
          </fieldset>
          <div className="space-y-1.5">
            <Label htmlFor="medicine-route">{t("medicines.dialog.route")}</Label>
            <select
              id="medicine-route"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={draft.route}
              onChange={(event) => set({ route: event.target.value })}
            >
              {ROUTES.map((route) => (
                <option key={route} value={route}>
                  {enumLabel("adminRoute", route)}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="medicine-composition">{t("medicines.dialog.composition")}</Label>
            <Input
              id="medicine-composition"
              maxLength={255}
              value={draft.composition}
              onChange={(event) => set({ composition: event.target.value })}
            />
          </div>
          {draft.kind === "MEDICINE" ? (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">{t("medicines.dialog.ingredients")}</legend>
              <p className="text-xs text-muted-foreground" data-testid="medicine-strength-hint">
                {t("medicines.dialog.strengthHint")}
              </p>
              <div className="grid gap-2 sm:grid-cols-2">
                {SUBSTANCE_CODES.map((code) => {
                  const banned = PROHIBITED.has(code);
                  const id = `medicine-ingredient-${code}`;
                  const ticked = code in draft.strengths;
                  const percent = ticked ? percentWv(draft.strengths[code]) : null;
                  return (
                    <div key={code} className="space-y-1">
                      <div className="flex items-center gap-2">
                        <Checkbox
                          id={id}
                          data-testid={id}
                          disabled={banned}
                          checked={ticked}
                          onCheckedChange={(checked) => {
                            const strengths = { ...draft.strengths };
                            if (checked === true) strengths[code] = "";
                            else delete strengths[code];
                            set({ strengths });
                          }}
                        />
                        <Label htmlFor={id} className="font-normal">
                          {substanceLabel(t, code)}
                        </Label>
                      </div>
                      {banned ? (
                        <p className="pl-6 text-xs text-muted-foreground">{t("medicines.dialog.banned")}</p>
                      ) : ticked ? (
                        <div className="ml-6 flex items-center gap-2">
                          <Input
                            aria-label={t("medicines.dialog.strength", { substance: substanceLabel(t, code) })}
                            inputMode="decimal"
                            className="h-8 w-32"
                            data-testid={`medicine-strength-${code}`}
                            value={draft.strengths[code] ?? ""}
                            onChange={(event) =>
                              set({ strengths: { ...draft.strengths, [code]: event.target.value } })
                            }
                          />
                          {percent !== null ? (
                            <span
                              className="text-xs text-muted-foreground tabular-nums"
                              data-testid={`medicine-strength-percent-${code}`}
                            >
                              {t("medicines.strengthPercent", { percent })}
                            </span>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </fieldset>
          ) : (
            <fieldset className="space-y-2" data-testid="medicine-programmes">
              <legend className="text-sm font-medium">{t("medicines.dialog.programmes")}</legend>
              <div className="flex flex-wrap gap-x-4 gap-y-2">
                {vaccinePrograms.map((name) => {
                  const id = `medicine-programme-${name.replace(/[^a-zA-Z0-9]/g, "")}`;
                  return (
                    <div key={name} className="flex items-center gap-2">
                      <Checkbox
                        id={id}
                        checked={draft.programmes.includes(name)}
                        disabled={!draft.programmes.includes(name) && draft.programmes.length >= 3}
                        onCheckedChange={(checked) =>
                          set({
                            programmes:
                              checked === true
                                ? [...draft.programmes, name]
                                : draft.programmes.filter((item) => item !== name),
                          })
                        }
                      />
                      <Label htmlFor={id} className="font-normal">
                        {name}
                      </Label>
                    </div>
                  );
                })}
              </div>
            </fieldset>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="medicine-goat-days">{t("medicines.dialog.goatDays")}</Label>
              <Input
                id="medicine-goat-days"
                inputMode="numeric"
                value={draft.goatDays}
                onChange={(event) => set({ goatDays: event.target.value.replace(/[^0-9]/g, "").slice(0, 3) })}
              />
              <div className="flex items-center gap-2">
                <Checkbox
                  id="medicine-nil"
                  data-testid="medicine-nil"
                  checked={draft.nil}
                  onCheckedChange={(checked) => set({ nil: checked === true })}
                />
                <Label htmlFor="medicine-nil" className="text-xs font-normal">
                  {t("medicines.dialog.nil")}
                </Label>
              </div>
              {nilMissing ? (
                <p className="text-xs text-destructive" role="alert" data-testid="medicine-nil-required">
                  {t("medicines.dialog.nilRequired")}
                </p>
              ) : null}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="medicine-longest-days">{t("medicines.dialog.longestDays")}</Label>
              <Input
                id="medicine-longest-days"
                inputMode="numeric"
                value={draft.longestDays}
                onChange={(event) =>
                  set({ longestDays: event.target.value.replace(/[^0-9]/g, "").slice(0, 3) })
                }
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="medicine-notes">{t("medicines.dialog.notes")}</Label>
            <Textarea
              id="medicine-notes"
              maxLength={500}
              value={draft.notes}
              onChange={(event) => set({ notes: event.target.value })}
            />
          </div>
          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="submit" disabled={mutation.isPending || nilMissing || !draft.name.trim()}>
              {t("medicines.dialog.save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function MedicinesPageContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const canManage = perms.can("health.manage");
  const queryClient = useQueryClient();
  const [showArchived, setShowArchived] = useState(false);
  const [adding, setAdding] = useState(false);
  const register = useMedicineRegisterApiHealthMedicinesGet(
    showArchived ? { include_archived: true } : undefined,
  );
  const archive = useArchiveMedicineApiHealthMedicinesProductIdArchivePost();
  const data = register.data?.status === 200 ? register.data.data : undefined;
  const products = data?.products ?? [];

  async function archiveProduct(product: MedicineProductOut) {
    try {
      await archive.mutateAsync({ productId: product.id });
      toast.success(t("medicines.archived"));
      void queryClient.invalidateQueries({ queryKey: getMedicineRegisterApiHealthMedicinesGetQueryKey() });
    } catch (err) {
      toast.error(
        err instanceof ApiError ? mapServerError(t, err.detail, err.status, err.code, err) : t("medicines.archive"),
      );
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("medicines.title")}
        description={t("medicines.description")}
        actions={
          canManage ? (
            <Button onClick={() => setAdding(true)} data-testid="medicine-add">
              <Plus aria-hidden="true" /> {t("medicines.add")}
            </Button>
          ) : null
        }
      />
      {!canManage ? (
        <p className="text-sm text-muted-foreground" data-testid="medicines-read-only">
          {t("medicines.readOnly")}
        </p>
      ) : null}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <BookOpen className="size-4 text-primary" aria-hidden="true" />
            {t("medicines.procedureTitle")}
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ol className="list-decimal space-y-1 pl-5 text-sm" data-testid="medicines-procedure">
            {steps(t, "medicines.procedure", 6).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </CardContent>
      </Card>
      <DataTableCard
        title={t("medicines.title")}
        actions={
          <div className="flex items-center gap-2">
            <Checkbox
              id="medicines-show-archived"
              data-testid="medicines-show-archived"
              checked={showArchived}
              onCheckedChange={(checked) => setShowArchived(checked === true)}
            />
            <Label htmlFor="medicines-show-archived" className="font-normal">
              {t("medicines.showArchived")}
            </Label>
          </div>
        }
      >
        {register.isPending ? (
          // Round-6 repair: the list (each product's strengths and sale hold)
          // is shown only once it has loaded for the choice on screen (with
          // or without archived products): never 'no medicines yet' while
          // it loads, and a failure says so.
          <div data-testid="medicines-loading">
            <InlineLoading className="justify-center py-6" />
          </div>
        ) : data === undefined ? (
          <ErrorState
            title={t("common.somethingWentWrong")}
            description={
              register.error instanceof ApiError
                ? mapServerError(t, register.error.detail, register.error.status, register.error.code, register.error)
                : t("medicines.loadFailed")
            }
            onRetry={() => void register.refetch()}
          />
        ) : products.length === 0 ? (
          <EmptyState
            icon={Pill}
            title={t("medicines.empty")}
            description={t("medicines.emptyHint")}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("medicines.column.name")}</TableHead>
                <TableHead>{t("medicines.column.kind")}</TableHead>
                <TableHead>{t("medicines.column.ingredients")}</TableHead>
                <TableHead>{t("medicines.column.hold")}</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {products.map((product) => (
                <TableRow key={product.id} data-testid={`medicine-row-${product.id}`}>
                  <TableCell className="font-medium">
                    {product.name}
                    {product.archived ? (
                      <Badge variant="outline" className="ml-2">
                        {t("medicines.archivedBadge")}
                      </Badge>
                    ) : null}
                  </TableCell>
                  <TableCell>{t(`medicines.kind.${product.kind}`)}</TableCell>
                  <TableCell>
                    {(product.ingredients ?? [])
                      .map((item) => ingredientText(t, item.substance, item.mg_per_ml))
                      .join(", ") || (product.programmes ?? []).join(", ")}
                  </TableCell>
                  <TableCell>
                    <span data-testid={`medicine-hold-${product.id}`}>{holdText(t, product)}</span>
                    {product.label_longest_exceeds_hold ? (
                      <p className="text-xs text-muted-foreground">{t("medicines.longNudge")}</p>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    {canManage && !product.archived ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        data-testid={`medicine-archive-${product.id}`}
                        disabled={archive.isPending}
                        onClick={() => void archiveProduct(product)}
                      >
                        <Archive aria-hidden="true" /> {t("medicines.archive")}
                      </Button>
                    ) : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </DataTableCard>
      {data ? (
        <Card>
          <CardContent className="pt-6">
            <details data-testid="medicines-reference">
              <summary className="cursor-pointer font-medium">{t("medicines.reference.title")}</summary>
              <div className="mt-3 space-y-3 text-sm">
                <p data-testid="medicines-reference-pairs">{t("medicines.reference.pairs")}</p>
                <p>{t("medicines.reference.youngKid")}</p>
                <p>{t("health.medicine.scoursNote")}</p>
                <p>{t("medicines.reference.rules", { days: data.rules.default_withdrawal_days })}</p>
                <ul className="list-disc pl-5">
                  {data.substances
                    .filter((item) => !item.prohibited && Object.keys(item.withdrawal_days ?? {}).length > 0)
                    .map((item) => (
                      <li key={item.code}>
                        {t("medicines.reference.withdrawal", {
                          substance: substanceLabel(t, item.code),
                          days: Object.entries(item.withdrawal_days ?? {})
                            .map(([route, days]) => (route === "ANY" ? `${days}` : `${days} (${route})`))
                            .join(", "),
                        })}
                      </li>
                    ))}
                </ul>
                <ul className="list-disc pl-5">
                  {data.substances
                    .filter((item) => item.dose_mg_per_kg != null)
                    .map((item) => (
                      <li key={item.code}>
                        {t("medicines.reference.dose", {
                          substance: substanceLabel(t, item.code),
                          dose: String(item.dose_mg_per_kg),
                        })}
                      </li>
                    ))}
                </ul>
                <div>
                  <p className="font-medium">{t("medicines.reference.refused")}</p>
                  <ul className="list-disc pl-5" data-testid="medicines-reference-refused">
                    {data.substances
                      .filter((item) => item.prohibited)
                      .map((item) => (
                        <li key={item.code}>{substanceLabel(t, item.code)}</li>
                      ))}
                  </ul>
                  <ol className="mt-1 list-decimal pl-5">
                    {steps(t, "health.medicine.prohibited", 4).map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </div>
                <div>
                  <p className="font-medium">{t("health.medicine.acaricideTitle")}</p>
                  <p>{t("health.medicine.testDip")}</p>
                  <ol className="list-decimal pl-5">
                    {steps(t, "health.medicine.acaricide", 8).map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </div>
                <div>
                  <p className="font-medium">{t("health.medicine.manureTitle")}</p>
                  <ol className="list-decimal pl-5">
                    {steps(t, "health.medicine.manure", 3).map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </div>
              </div>
            </details>
          </CardContent>
        </Card>
      ) : null}
      {canManage ? <AddMedicineDialog open={adding} onOpenChange={setAdding} /> : null}
    </div>
  );
}

export default function MedicinesPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div className="space-y-6" role="status" aria-live="polite">
          <PageHeader title={t("medicines.title")} description={t("medicines.description")} />
          <PageSkeleton cards={2} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="health.view"
        label={t("medicines.title")}
        description={t("medicines.description")}
        cards={2}
      >
        <MedicinesPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
