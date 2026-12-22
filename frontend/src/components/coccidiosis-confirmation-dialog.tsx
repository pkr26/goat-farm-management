"use client";

/**
 * kidding-litter-and-colostrum (register LITTER-CHECKS): record that
 * coccidiosis was confirmed in a litter (scours with coccidia in a lab
 * sample, or a post-mortem), or withdraw a confirmation entered by mistake:
 * POST /api/kidding/{id}/coccidiosis, which needs health.manage. Every kid of
 * 3 weeks to 6 months in the litter's pen is treated now by the scours rule.
 * The server then gives the window's other litters still to have their
 * 4-week check, and the same window next year, toltrazuril 20 mg/kg once at
 * that check for each kid up to 6 weeks and 20 kg not yet given a
 * coccidiosis drug; the litter's own check keeps the sample rule unless its
 * kids were under 3 weeks old on the day it was confirmed.
 */

import { useState, type FormEvent } from "react";

import { useConfirmLitterCoccidiosisApiKiddingKiddingIdCoccidiosisPost } from "@/api/generated/endpoints";
import type { KiddingRecordOut } from "@/api/generated/models";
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
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useMutationError } from "@/lib/mutations";
import { toast } from "@/lib/toast";
import { useSingleFlight } from "@/lib/use-single-flight";

export function CoccidiosisConfirmationDialog({
  kidding,
  onClose,
  onSaved,
}: {
  kidding: KiddingRecordOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const mutation = useConfirmLitterCoccidiosisApiKiddingKiddingIdCoccidiosisPost();
  const saveFlight = useSingleFlight();
  const t = useT();
  const mutationErrorMessage = useMutationError();
  const confirmedOn = kidding.coccidiosis_confirmed_on ?? null;
  const [date, setDate] = useState(() => confirmedOn ?? farmToday());
  const [formError, setFormError] = useState<string | null>(null);
  const today = farmToday();
  const dateError = !date
    ? t("kidding.coccidiosis.validation.required")
    : date < kidding.date
      ? t("kidding.coccidiosis.validation.beforeBirth", { date: formatDate(kidding.date) })
      : date > today
        ? t("kidding.coccidiosis.validation.future")
        : null;
  const saving = mutation.isPending || saveFlight.pending;
  const scope = `kidding:coccidiosis:${kidding.id}`;

  async function save(value: string | null) {
    await saveFlight.run(async () => {
      setFormError(null);
      // Same-farm fence: a reply after a farm switch must not touch this UI.
      const stillOwnsFarm = captureFarmScope();
      try {
        await mutation.mutateAsync({ kiddingId: kidding.id, data: { confirmed_on: value } });
        if (!stillOwnsFarm()) return;
        toast.success(
          t(value === null ? "kidding.coccidiosis.withdrawn" : "kidding.coccidiosis.saved"),
          { scope },
        );
        onClose();
        onSaved();
      } catch (err) {
        if (!stillOwnsFarm()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        toast.error(message, { scope });
      }
    });
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (dateError) return;
    await save(date);
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent data-testid="coccidiosis-confirmation-dialog">
        <DialogHeader>
          <DialogTitle>{t("kidding.coccidiosis.title")}</DialogTitle>
          <DialogDescription>
            {t("kidding.coccidiosis.description", {
              female: t("kidding.noun.femaleCap"),
              doeTag: kidding.doe_tag ?? `#${kidding.doe_id}`,
              date: formatDate(kidding.date),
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
              <Label htmlFor={`coccidiosis-date-${kidding.id}`}>
                {t("kidding.coccidiosis.dateLabel")}
              </Label>
              <Input
                id={`coccidiosis-date-${kidding.id}`}
                type="date"
                min={kidding.date}
                max={today}
                value={date}
                aria-invalid={Boolean(dateError) || undefined}
                aria-describedby={dateError ? `coccidiosis-date-error-${kidding.id}` : undefined}
                onChange={(event) => setDate(event.target.value)}
              />
              {dateError && (
                <p
                  id={`coccidiosis-date-error-${kidding.id}`}
                  role="alert"
                  className="text-sm text-destructive"
                >
                  {dateError}
                </p>
              )}
            </div>
            {confirmedOn !== null && (
              <div className="space-y-2 rounded-lg border p-3 text-sm">
                <p className="text-muted-foreground">{t("kidding.coccidiosis.withdrawHint")}</p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="coccidiosis-withdraw"
                  disabled={saving}
                  onClick={() => void save(null)}
                >
                  {t("kidding.coccidiosis.withdraw")}
                </Button>
              </div>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" disabled={saving} onClick={onClose}>
                {t("common.cancel")}
              </Button>
              <Button
                type="submit"
                data-testid="coccidiosis-save"
                disabled={saving || Boolean(dateError)}
              >
                {t("kidding.coccidiosis.save")}
              </Button>
            </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}
