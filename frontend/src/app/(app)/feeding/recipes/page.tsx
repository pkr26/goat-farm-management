"use client";

/** Feed recipes with ingredient lines + bucket→recipe allocation reference
 * (parity with v1 feeding/recipes.html). Mixing batches lives on the inventory page. */

import { Wheat } from "lucide-react";

import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";

import { useListRecipesApiFeedingRecipesGet } from "@/api/generated/endpoints";
import type { FeedRecipeOut } from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PageSkeleton } from "@/components/skeletons";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError } from "@/lib/api-client";
import { FEEDING_TABS, SectionNav } from "@/components/section-nav";
import { useEnumLabel } from "@/lib/enum-labels";
import { formatNumber } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";

type TFn = ReturnType<typeof useT>;

const ONE_DECIMAL: Intl.NumberFormatOptions = { maximumFractionDigits: 1 };
const TWO_DECIMALS: Intl.NumberFormatOptions = { maximumFractionDigits: 2 };

/** Ca:P shown to two decimals and never rounded UP: the page states a 2:1
 * floor for the male finisher, so 1.95 (or 1.999) must not read as "2:1".
 * The small epsilon absorbs binary noise (1.95 * 100 = 194.999…). */
function caPDisplay(ratio: number): string {
  return formatNumber(Math.floor(ratio * 100 + 1e-9) / 100, TWO_DECIMALS);
}

/** Book-value dry matter, Ca:P and salt of one recipe (feeding-03). The
 * figures are estimates from typical composition tables, so the line always
 * carries the "confirm with a feed test" note. A recipe the API could not
 * value (no lines) shows nothing; an unknown Ca:P says so instead of
 * guessing. */
function RecipeComposition({ recipe, t }: { recipe: FeedRecipeOut; t: TFn }) {
  const dm = recipe.dm_pct ?? null;
  const caP = recipe.ca_p_ratio ?? null;
  const salt = recipe.salt_pct ?? null;
  if (dm === null && caP === null && salt === null) return null;
  const parts = [
    dm !== null ? t("feedingRecipes.composition.dm", { pct: formatNumber(dm, ONE_DECIMAL) }) : null,
    caP !== null
      ? t("feedingRecipes.composition.caP", { ratio: caPDisplay(caP) })
      : t("feedingRecipes.composition.caPUnknown"),
    salt !== null
      ? t("feedingRecipes.composition.salt", { kg: formatNumber(salt, TWO_DECIMALS) })
      : null,
  ].filter((part): part is string => part !== null);
  return (
    <div
      className="rounded-md border bg-muted/40 px-3 py-2 text-sm"
      data-testid={`recipe-composition-${recipe.code}`}
    >
      <p className="font-medium tabular-nums">{parts.join(" · ")}</p>
      <p className="text-xs text-muted-foreground">{t("feedingRecipes.composition.note")}</p>
    </div>
  );
}

export default function RecipesPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <PermissionGate
      perms={perms}
      perm="feeding.view"
      label={t("feedingRecipes.title")}
      description={t("feedingRecipes.description")}
      cards={2}
    >
      <RecipesPageContent perms={perms} />
    </PermissionGate>
  );
}

function RecipesPageContent({ perms }: { perms: PermissionsState }) {
  const enumLabel = useEnumLabel();
  const t = useT();
  const { can } = perms;
  const allowed = can("feeding.view");

  const query = useListRecipesApiFeedingRecipesGet({ query: { enabled: allowed } });
  const payload = query.data?.status === 200 ? query.data.data : undefined;

  if (query.isLoading || !payload) {
    // Loading and failure keep the header and the section tabs (UI-069).
    return (
      <div className="space-y-6">
        <PageHeader
          title={t("feedingRecipes.title")}
          description={t("feedingRecipes.description")}
        />
        <SectionNav tabs={FEEDING_TABS} active="recipes" ariaLabelKey="feeding.nav.aria" />
        {query.isError ? (
          <ErrorState
            title={t("common.somethingWentWrong")}
            description={
              query.error instanceof ApiError
                ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
                : t("feedingRecipes.loadFailed")
            }
            onRetry={() => void query.refetch()}
            retryLabel={t("feedingRecipes.retry")}
          />
        ) : (
          <div role="status" aria-live="polite">
            <span className="sr-only">{t("feedingRecipes.loading")}</span>
            <PageSkeleton cards={2} />
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {query.isError && <StaleDataNotice onRetry={() => void query.refetch()} />}
      <PageHeader
        title={t("feedingRecipes.title")}
        description={t("feedingRecipes.description")}
      />

      <SectionNav tabs={FEEDING_TABS} active="recipes" ariaLabelKey="feeding.nav.aria" />

      {payload.recipes.length === 0 && (
        <EmptyState
          icon={Wheat}
          title={t("feedingRecipes.empty.title")}
          description={t("feedingRecipes.empty.description")}
        />
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {payload.recipes.map((recipe) => (
          <Card key={recipe.id}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Wheat className="size-4 text-primary" />
                {recipe.name}
                <Badge variant="secondary">{recipe.code}</Badge>
              </CardTitle>
              {recipe.description && (
                <p className="text-sm text-muted-foreground">{recipe.description}</p>
              )}
            </CardHeader>
            <CardContent className="space-y-3">
              <RecipeComposition recipe={recipe} t={t} />
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("feedingRecipes.col.ingredient")}</TableHead>
                    <TableHead className="text-right">{t("feedingRecipes.col.kgPer100")}</TableHead>
                    <TableHead>{t("feedingRecipes.col.category")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(recipe.lines ?? []).map((line) => (
                    <TableRow key={line.ingredient}>
                      <TableCell>{line.ingredient}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {line.kg_per_100kg}
                      </TableCell>
                      <TableCell>{line.category}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        ))}
      </div>

      <DataTableCard title={t("feedingRecipes.allocationTitle")}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("feedingRecipes.col.bucket")}</TableHead>
              <TableHead>{t("feedingRecipes.col.feed")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {payload.allocation.map((row) => (
              <TableRow key={row.bucket}>
                <TableCell>
                  <Badge variant="secondary">{enumLabel("bucket", row.bucket)}</Badge>
                </TableCell>
                <TableCell>{row.allocation}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </DataTableCard>
    </div>
  );
}
