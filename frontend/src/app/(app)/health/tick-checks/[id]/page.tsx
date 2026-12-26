"use client";

/**
 * The tick recheck (medicine-fu-01, pa-27 part 2; crew procedure P8): the page
 * a recheck duty links to (/health/tick-checks/{id}, with returnTo=/worker
 * from the tablet board). There is no navigation entry: a check is reached
 * from its duty, the Medicines page or the farm's tick drug.
 *
 * It names the treatment (the pen or batch, the drugs, the day), repeats the
 * recheck procedure and the count-first step word for word, and lists the
 * marked goats: each one's tag, its count before the treatment, its count
 * now, and 'sold or dead' for a goat no longer on the farm. A check whose
 * ticks were not counted before lets the crew pick up to five goats now.
 *
 * The window says when counts are taken: not yet (no save), open, or closed
 * (only a count made inside it, entered with its own day; otherwise the
 * manager skips the duty). Saving posts the counts; the transport adds an
 * Idempotency-Key (lib/idempotent-request.ts). Counts that would record a
 * failure come back 409 TICK_FAILURE_CONFIRM: a dialog shows each goat's
 * counts and asks whether the pen was treated by the label, then saves again
 * with both answers. The result shows as a toned card (worked, failed with
 * the farm's next drug, or why it is unclear). The owner, or whoever saved
 * the recheck on the same farm day, can void a wrong recheck with a reason
 * and enter the right counts at once; the treatment record is untouched.
 * health.view alone reads the page; recording needs health.manage and the
 * duty (the server's can_recheck).
 */

import { useQueryClient } from "@tanstack/react-query";
import { Bug } from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import {
  getGetTickCheckApiHealthTickChecksCheckIdGetQueryKey,
  useGetTickCheckApiHealthTickChecksCheckIdGet,
  useRecheckTicksApiHealthTickChecksCheckIdRecheckPost,
  useVoidTickRecheckRouteApiHealthTickChecksCheckIdRecheckVoidPost,
} from "@/api/generated/endpoints";
import type { TickCheckGoatOut, TickCheckOut, TickRecheckIn } from "@/api/generated/models";
import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { PageSkeleton } from "@/components/skeletons";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { useBackLinkLabel } from "@/lib/back-link";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { useLanguage, useT, type Language, type MessageKey, type TFn } from "@/lib/i18n";
import {
  ACARICIDE_PROCEDURE_STEPS,
  TICK_RECHECK_MAX_GOATS,
  TICK_RECHECK_PROCEDURE_STEPS,
  TICK_RECOUNT_MAX,
  procedureSteps,
  substanceLabel,
  substanceList,
  tickCount,
} from "@/lib/medicines";
import { permittedAppPath } from "@/lib/permission-navigation";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";

/** A positive safe integer spelled in decimal digits, or null. */
function positiveId(raw: string | string[] | undefined): number | null {
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

/** A goat no longer on the farm: shown as such, sent with no count. */
function departed(goat: Pick<TickCheckGoatOut, "departed" | "status">): boolean {
  return Boolean(goat.departed) || (goat.status !== "" && goat.status !== "ACTIVE");
}

function penText(t: TFn, language: Language, check: Pick<TickCheckOut, "bucket" | "purchase_batch_id">): string {
  if (check.purchase_batch_id != null) return t("tickCheck.batch", { id: check.purchase_batch_id });
  return check.bucket ? enumLabel("bucket", check.bucket, language) : "—";
}

function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(Number(Number(value).toFixed(1)));
}

const NEXT_DRUG_KEYS: Readonly<Record<string, MessageKey>> = {
  PYRETHROID: "taskGen.tick_next.PYRETHROID",
  AMITRAZ: "taskGen.tick_next.AMITRAZ",
  VET: "taskGen.tick_next.VET",
};

/** The recheck's result, worded for the crew (null: no result yet). */
function resultText(t: TFn, check: TickCheckOut): { text: string; tone: string } | null {
  if (check.result === "WORKED") {
    return {
      text:
        check.efficacy_percent == null
          ? t("tickCheck.result.WORKED_NONE")
          : t("tickCheck.result.WORKED", { efficacy: percent(check.efficacy_percent) }),
      tone: "success",
    };
  }
  if (check.result === "FAILED") {
    const next = NEXT_DRUG_KEYS[check.tick_drug.drug];
    return {
      text: t("tickCheck.result.FAILED", {
        efficacy: percent(check.efficacy_percent),
        next: next === undefined ? check.tick_drug.drug : t(next),
      }),
      tone: "destructive",
    };
  }
  if (check.result === "UNCLEAR" && check.unclear_reason) {
    return { text: t(`tickCheck.unclear.${check.unclear_reason}`), tone: "warning" };
  }
  return null;
}

interface Confirmation {
  efficacy: number;
  before: number;
  after: number;
}

function TickCheckContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const { language } = useLanguage();
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const queryClient = useQueryClient();
  const checkId = positiveId(params.id);
  const returnTo = permittedAppPath(searchParams.get("returnTo"), perms.can);
  const backLabel = useBackLinkLabel(returnTo);
  const query = useGetTickCheckApiHealthTickChecksCheckIdGet(checkId ?? 0, {
    query: { enabled: checkId !== null, retry: false },
  });
  const check = query.data?.status === 200 ? query.data.data : undefined;
  const recheck = useRecheckTicksApiHealthTickChecksCheckIdRecheckPost();
  const voidRecheck = useVoidTickRecheckRouteApiHealthTickChecksCheckIdRecheckVoidPost();

  /** Each goat's count now, as typed (by animal id). */
  const [counts, setCounts] = useState<Record<number, string>>({});
  /** The goats picked now for a check counted only after the treatment. */
  const [picks, setPicks] = useState<(number | null)[]>(() => Array(TICK_RECHECK_MAX_GOATS).fill(null));
  /** The day the goats were counted ("" is today). */
  const [countedOn, setCountedOn] = useState("");
  const [confirm, setConfirm] = useState<Confirmation | null>(null);
  const [applicationOk, setApplicationOk] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [correcting, setCorrecting] = useState(false);
  const [reason, setReason] = useState("");
  const [replace, setReplace] = useState(false);

  const header = (
    <>
      {returnTo !== null && backLabel !== null ? <BackLink href={returnTo} label={backLabel} /> : null}
      <PageHeader title={t("tickCheck.title")} description={t("tickCheck.description")} />
    </>
  );

  if (checkId === null || query.isError || (query.data !== undefined && query.data.status !== 200)) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState
          title={t("common.somethingWentWrong")}
          description={
            query.error instanceof ApiError
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code, query.error)
              : t("tickCheck.loadFailed")
          }
          onRetry={checkId === null ? undefined : () => void query.refetch()}
        />
      </div>
    );
  }
  if (check === undefined) {
    return (
      <div className="space-y-6" role="status" aria-live="polite">
        {header}
        <PageSkeleton cards={2} />
      </div>
    );
  }

  const goats = check.goats ?? [];
  const pickable = check.pickable ?? [];
  const counting = check.answer === "COUNTED" || check.answer === "NOT_COUNTED";
  const canRecord = perms.can("health.manage") && Boolean(check.can_recheck);
  const windowFrom = check.recheck_from ? formatDate(check.recheck_from) : "";
  const windowTo = check.recheck_to ? formatDate(check.recheck_to) : "";
  const result = resultText(t, check);
  const voided = check.voided_at != null;
  const skipped = !voided && check.result == null && check.task_status === "SKIPPED";

  const countFor = (animalId: number) => tickCount(counts[animalId] ?? "", 0, TICK_RECOUNT_MAX);

  /** The recount's goats: every marked goat (a goat no longer on the farm,
   *  or one not found, with no count), or the goats picked now. */
  function recountGoats(): TickRecheckIn["goats"] {
    if (check === undefined) return [];
    if (check.answer === "COUNTED") {
      return goats.map((goat) => ({
        animal_id: goat.animal_id,
        ticks: departed(goat) ? null : countFor(goat.animal_id),
      }));
    }
    return picks
      .filter((id): id is number => id !== null)
      .map((animalId) => ({ animal_id: animalId, ticks: countFor(animalId) }));
  }

  const recount = recountGoats();
  const windowDateOk =
    countedOn === "" ||
    (check.recheck_from != null && check.recheck_to != null && countedOn >= check.recheck_from && countedOn <= check.recheck_to);
  const closedNeedsDate = check.window === "CLOSED" && countedOn === "";
  const saveReady = recount.length > 0 && windowDateOk && !closedNeedsDate;

  function body(extra?: Pick<TickRecheckIn, "failure_confirmed" | "application_ok">): TickRecheckIn {
    return { ...(countedOn ? { counted_on: countedOn } : {}), goats: recount, ...(extra ?? {}) };
  }

  function failure(err: unknown): string {
    return err instanceof ApiError
      ? mapServerError(t, err.detail, err.status, err.code, err)
      : t("common.somethingWentWrong");
  }

  function confirmation(err: unknown): Confirmation | null {
    if (!(err instanceof ApiError) || err.status !== 409 || err.reason !== "TICK_FAILURE_CONFIRM") return null;
    const params = err.params ?? {};
    return {
      efficacy: Number(params.efficacy_percent ?? 0),
      before: Number(params.ticks_before ?? 0),
      after: Number(params.ticks_after ?? 0),
    };
  }

  function saved(next: TickCheckOut, message: MessageKey) {
    if (checkId !== null) {
      queryClient.setQueryData(getGetTickCheckApiHealthTickChecksCheckIdGetQueryKey(checkId), {
        data: next,
        status: 200,
        headers: new Headers(),
      });
    }
    invalidateFarmData(queryClient);
    toast.success(t(message));
    setConfirm(null);
    setApplicationOk(null);
    setCorrecting(false);
    setReason("");
    setReplace(false);
    setCounts({});
  }

  async function save(extra?: Pick<TickRecheckIn, "failure_confirmed" | "application_ok">) {
    if (checkId === null || !saveReady) return;
    setError(null);
    try {
      const response = await recheck.mutateAsync({ checkId, data: body(extra) });
      if (response.status !== 200) return;
      saved(response.data, "tickCheck.saved");
      if (returnTo !== null) router.push(returnTo);
    } catch (err) {
      const asked = confirmation(err);
      if (asked !== null) {
        setConfirm(asked);
        setApplicationOk(null);
        return;
      }
      setConfirm(null);
      setError(failure(err));
    }
  }

  async function voidResult(extra?: Pick<TickRecheckIn, "failure_confirmed" | "application_ok">) {
    if (checkId === null || reason.trim() === "") return;
    setError(null);
    try {
      const response = await voidRecheck.mutateAsync({
        checkId,
        data: { reason: reason.trim(), ...(replace && recount.length > 0 ? { replacement: body(extra) } : {}) },
      });
      if (response.status !== 200) return;
      saved(response.data, "tickCheck.corrected");
    } catch (err) {
      const asked = confirmation(err);
      if (asked !== null) {
        setConfirm(asked);
        setApplicationOk(null);
        return;
      }
      setConfirm(null);
      setError(failure(err));
    }
  }

  const busy = recheck.isPending || voidRecheck.isPending;
  /** The count inputs: shown to record a recount, or a correction's counts. */
  const editing = (canRecord && check.result == null && !voided) || (correcting && replace);

  return (
    <div className="space-y-6" data-testid="tick-check-page">
      {header}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bug className="size-4 text-primary" aria-hidden="true" />
            <span data-testid="tick-check-summary">
              {t("tickCheck.summary", {
                pen: penText(t, language, check),
                drugs: substanceList(t, check.substances),
                date: formatDate(check.treated_on),
              })}
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <p data-testid="tick-check-answer">{t(`health.medicine.tick.answer.${check.answer}`)}</p>
          {voided ? (
            <p data-testid="tick-check-voided" data-tone="warning">
              {t("tickCheck.voided", { reason: check.void_reason ?? "" })}
            </p>
          ) : !counting ? (
            <p data-testid="tick-check-no-recheck">
              {t("tickCheck.noRecheck", { answer: t(`health.medicine.tick.answer.${check.answer}`) })}
            </p>
          ) : skipped ? (
            <p data-testid="tick-check-skipped" data-tone="warning">
              {t("tickCheck.skipped")}
            </p>
          ) : check.result == null ? (
            <p data-testid={`tick-check-window-${check.window}`} data-tone={check.window === "CLOSED" ? "warning" : "info"}>
              {check.window === "NOT_YET"
                ? t("tickCheck.window.NOT_YET", { from: windowFrom, to: windowTo })
                : check.window === "CLOSED"
                  ? t("tickCheck.window.CLOSED", { from: windowFrom, to: windowTo })
                  : t("tickCheck.window.OPEN", { from: windowFrom, to: windowTo })}
            </p>
          ) : null}
          {result !== null && !voided ? (
            <div
              className="rounded-md border p-3 font-medium"
              data-testid={`tick-check-result-${check.result}`}
              data-tone={result.tone}
            >
              {result.text}
            </div>
          ) : null}
          <p className="text-xs text-muted-foreground" data-testid="tick-check-drug">
            {t(`health.medicine.tickDrug.${check.tick_drug.drug}`)}
          </p>
          {(check.tick_drug.failures ?? []).length > 0 ? (
            <ul className="list-disc pl-5 text-xs text-muted-foreground">
              {(check.tick_drug.failures ?? []).map((item) => (
                <li key={`${item.cls}-${item.check_id}`}>
                  {t("medicines.tickFailure", { drug: substanceLabel(t, item.substance), date: formatDate(item.on) })}
                </li>
              ))}
            </ul>
          ) : null}
        </CardContent>
      </Card>

      {counting && !voided ? (
        <Card>
          <CardHeader>
            <CardTitle>{t("tickCheck.goatsTitle")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            {!perms.can("health.manage") ? (
              <p className="text-muted-foreground" data-testid="tick-check-read-only">
                {t("tickCheck.readOnly")}
              </p>
            ) : !check.can_recheck && check.result == null && !skipped && check.window !== "NOT_YET" ? (
              <p className="text-muted-foreground" data-testid="tick-check-cannot">
                {t("tickCheck.cannotRecheck")}
              </p>
            ) : null}
            {check.answer === "NOT_COUNTED" && editing && goats.length === 0 ? (
              <div className="space-y-2" data-testid="tick-check-picks">
                <p>{t("tickCheck.pickTitle", { count: Math.min(TICK_RECHECK_MAX_GOATS, pickable.length) })}</p>
                {picks.slice(0, Math.min(TICK_RECHECK_MAX_GOATS, pickable.length)).map((picked, index) => {
                  const n = index + 1;
                  const taken = new Set(picks.filter((id, at) => at !== index && id !== null));
                  const options = pickable.filter((goat) => !taken.has(goat.animal_id));
                  return (
                    <div key={n} className="flex flex-wrap items-end gap-2">
                      <div className="space-y-1">
                        <Label htmlFor={`tick-check-pick-${n}`}>{t("health.medicine.tick.goat", { n })}</Label>
                        <Select
                          value={picked === null ? "" : String(picked)}
                          items={options.map((goat) => ({ value: String(goat.animal_id), label: goat.animal_tag }))}
                          onValueChange={(value) =>
                            setPicks(picks.map((id, at) => (at === index ? (value ? Number(value) : null) : id)))
                          }
                        >
                          <SelectTrigger id={`tick-check-pick-${n}`} data-testid={`tick-check-pick-${n}`} className="w-36">
                            <SelectValue placeholder={t("health.medicine.tick.pickGoat")} />
                          </SelectTrigger>
                          <SelectContent>
                            {options.map((goat) => (
                              <SelectItem key={goat.animal_id} value={String(goat.animal_id)}>
                                {goat.animal_tag}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                      {picked !== null ? (
                        <div className="space-y-1">
                          <Label htmlFor={`tick-check-count-${picked}`}>
                            {t("tickCheck.countFor", {
                              tag: pickable.find((goat) => goat.animal_id === picked)?.animal_tag ?? String(picked),
                            })}
                          </Label>
                          <Input
                            id={`tick-check-count-${picked}`}
                            data-testid={`tick-check-count-${picked}`}
                            inputMode="numeric"
                            className="w-24"
                            value={counts[picked] ?? ""}
                            onChange={(event) =>
                              setCounts({ ...counts, [picked]: event.target.value.replace(/[^0-9]/g, "").slice(0, 3) })
                            }
                          />
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : (
              <table className="w-full text-left" data-testid="tick-check-goats">
                <thead>
                  <tr className="text-xs text-muted-foreground">
                    <th className="py-1 font-medium">{t("tickCheck.column.goat")}</th>
                    <th className="py-1 font-medium">{t("tickCheck.column.before")}</th>
                    <th className="py-1 font-medium">{t("tickCheck.column.now")}</th>
                  </tr>
                </thead>
                <tbody>
                  {goats.map((goat) => (
                    <tr key={goat.animal_id} data-testid={`tick-check-goat-${goat.animal_id}`}>
                      <td className="py-1 font-medium">{goat.animal_tag}</td>
                      <td className="py-1">{goat.ticks_before ?? "—"}</td>
                      <td className="py-1">
                        {departed(goat) ? (
                          <span data-testid={`tick-check-departed-${goat.animal_id}`}>{t("tickCheck.departed")}</span>
                        ) : editing ? (
                          <Input
                            aria-label={t("tickCheck.countFor", { tag: goat.animal_tag })}
                            data-testid={`tick-check-count-${goat.animal_id}`}
                            inputMode="numeric"
                            className="w-24"
                            value={counts[goat.animal_id] ?? ""}
                            onChange={(event) =>
                              setCounts({
                                ...counts,
                                [goat.animal_id]: event.target.value.replace(/[^0-9]/g, "").slice(0, 3),
                              })
                            }
                          />
                        ) : (
                          (goat.ticks_after ?? "—")
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {editing ? (
              <div className="space-y-1">
                <Label htmlFor="tick-check-counted-on">{t("tickCheck.countedOn")}</Label>
                <Input
                  id="tick-check-counted-on"
                  data-testid="tick-check-counted-on"
                  type="date"
                  className="w-44"
                  min={check.recheck_from ?? undefined}
                  max={check.recheck_to ?? undefined}
                  value={countedOn}
                  onChange={(event) => setCountedOn(event.target.value)}
                />
              </div>
            ) : null}
            {error !== null ? (
              <p role="alert" className="text-destructive" data-testid="tick-check-error">
                {error}
              </p>
            ) : null}
            {canRecord && check.result == null && !voided ? (
              <Button
                type="button"
                data-testid="tick-check-save"
                disabled={!saveReady || busy || check.window === "NOT_YET"}
                onClick={() => void save()}
              >
                {t("tickCheck.save")}
              </Button>
            ) : null}
            {check.can_void_recheck && perms.can("health.manage") ? (
              correcting ? (
                <div className="space-y-2 rounded-md border p-3" data-testid="tick-check-correct">
                  <p className="font-medium">{t("tickCheck.correctTitle")}</p>
                  <Label htmlFor="tick-check-correct-reason">{t("tickCheck.correctReason")}</Label>
                  <Textarea
                    id="tick-check-correct-reason"
                    data-testid="tick-check-correct-reason"
                    maxLength={255}
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                  <div className="flex items-center gap-2">
                    <Checkbox
                      id="tick-check-correct-replace"
                      data-testid="tick-check-correct-replace"
                      checked={replace}
                      onCheckedChange={(checked) => setReplace(checked === true)}
                    />
                    <Label htmlFor="tick-check-correct-replace" className="font-normal">
                      {t("tickCheck.correctReplace")}
                    </Label>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="destructive"
                      data-testid="tick-check-correct-save"
                      disabled={reason.trim() === "" || busy || (replace && !saveReady)}
                      onClick={() => void voidResult()}
                    >
                      {t("tickCheck.correctSave")}
                    </Button>
                    <Button type="button" variant="outline" onClick={() => setCorrecting(false)}>
                      {t("common.cancel")}
                    </Button>
                  </div>
                </div>
              ) : (
                <Button
                  type="button"
                  variant="outline"
                  data-testid="tick-check-correct-open"
                  onClick={() => setCorrecting(true)}
                >
                  {t("tickCheck.correctTitle")}
                </Button>
              )
            ) : null}
            {(check.audit ?? []).map((row) => (
              <p key={row.id} className="text-xs text-muted-foreground" data-testid={`tick-check-audit-${row.id}`}>
                {t("tickCheck.audit", {
                  result: String(row.old_values?.result ?? ""),
                  date: formatDate(row.acted_at.slice(0, 10)),
                  reason: row.reason,
                })}
              </p>
            ))}
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>{t("tickCheck.procedureTitle")}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <ol className="list-decimal space-y-1 pl-5" data-testid="tick-check-procedure">
            {procedureSteps(t, "tickCheck.procedure", TICK_RECHECK_PROCEDURE_STEPS).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <p className="text-xs text-muted-foreground" data-testid="tick-check-count-first">
            {procedureSteps(t, "health.medicine.acaricide", ACARICIDE_PROCEDURE_STEPS)[4]}
          </p>
        </CardContent>
      </Card>

      <Dialog open={confirm !== null} onOpenChange={(open) => (open ? null : setConfirm(null))}>
        <DialogContent data-testid="tick-check-confirm">
          <DialogHeader>
            <DialogTitle>{t("tickCheck.confirmTitle")}</DialogTitle>
            <DialogDescription>
              {confirm !== null
                ? t("tickCheck.confirmBody", {
                    efficacy: percent(confirm.efficacy),
                    before: confirm.before,
                    after: confirm.after,
                  })
                : null}
            </DialogDescription>
          </DialogHeader>
          <ul className="space-y-0.5 text-sm" data-testid="tick-check-confirm-goats">
            {goats
              .filter((goat) => !departed(goat))
              .map((goat) => (
                <li key={goat.animal_id}>
                  {t("tickCheck.confirmGoat", {
                    tag: goat.animal_tag,
                    before: goat.ticks_before ?? "—",
                    after: counts[goat.animal_id] ?? "—",
                  })}
                </li>
              ))}
          </ul>
          <fieldset className="space-y-2" data-testid="tick-check-application">
            <legend className="text-sm font-medium">{t("tickCheck.applicationQuestion")}</legend>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                variant={applicationOk === true ? "default" : "outline"}
                aria-pressed={applicationOk === true}
                data-testid="tick-check-application-yes"
                onClick={() => setApplicationOk(true)}
              >
                {t("tickCheck.applicationYes")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant={applicationOk === false ? "default" : "outline"}
                aria-pressed={applicationOk === false}
                data-testid="tick-check-application-no"
                onClick={() => setApplicationOk(false)}
              >
                {t("tickCheck.applicationNo")}
              </Button>
            </div>
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setConfirm(null)}>
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              data-testid="tick-check-confirm-save"
              disabled={applicationOk === null || busy}
              onClick={() => {
                const answers = { failure_confirmed: true, application_ok: applicationOk === true };
                void (correcting ? voidResult(answers) : save(answers));
              }}
            >
              {t("tickCheck.confirmSave")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function TickCheckFallback() {
  const t = useT();
  return (
    <div className="space-y-6" role="status" aria-live="polite">
      <PageHeader title={t("tickCheck.title")} description={t("tickCheck.description")} />
      <PageSkeleton cards={2} />
    </div>
  );
}

export default function TickCheckPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense fallback={<TickCheckFallback />}>
      <PermissionGate
        perms={perms}
        perm="health.view"
        label={t("tickCheck.title")}
        description={t("tickCheck.description")}
        cards={2}
      >
        <TickCheckContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
