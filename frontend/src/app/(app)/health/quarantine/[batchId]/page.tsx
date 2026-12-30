"use client";

/**
 * quarantine-v2 round B: one purchase batch in quarantine
 * (/health/quarantine/{batch}, with returnTo and task_id from a finding's vet
 * duty). There is no navigation entry: the page is reached from the batch's
 * duties (round C adds the ward page and the per-goat release blocks).
 *
 * Each goat: her age (unknown until the arrival check records it, R28),
 * whether she is in the brucellosis test, what the arrival check found (the
 * vet clears orf, an abscess, lameness, foot rot or itchy skin with a
 * reference and the vet's name, R62), her samples, bars and an open
 * brucellosis investigation. The arrival check can be voided by the owner, or
 * its recorder the same day (R38 (1)); the open steps link their forms.
 * health.view reads the page; clearing and voiding need health.manage.
 *
 * Repair 1: a test reactor's case is labelled from the server's `reactor`
 * (IR18), never from its first trigger's kind; a finding awaiting the vet's
 * clearance (a swollen testicle among them) says so; the day-30 visit's
 * record can be voided like the arrival check (R1-m6), through
 * POST /api/quarantine/inspections/{id}/void.
 *
 * Repair 5: every sample still at the laboratory opens its results form; a
 * treatment step opens its own record and leaves goats out, one or several
 * with one reason (mange and tick fever: the owner alone); a goat a duty names
 * (?goat=) is marked; a goat that left stays on the page with the day; a
 * Johne's suspect is said; the vet corrects a pregnancy recorded from an
 * estimate, or clears a 'late in pregnancy' look that was wrong.
 */

import { useQueryClient } from "@tanstack/react-query";
import { ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import {
  useClearFindingRouteApiQuarantineFindingsFindingIdClearPost,
  useQuarantineBatchApiQuarantineBatchesBatchIdGet,
  useVoidArrivalApiQuarantineArrivalInspectionsInspectionIdVoidPost,
  useVoidInspectionApiQuarantineInspectionsInspectionIdVoidPost,
} from "@/api/generated/endpoints";
import type {
  FindingClearIn,
  FindingOut,
  GoatCheckOut,
  InspectionOut,
  LabSampleOut,
  QuarantineGoatOut,
  QuarantineStepOut,
} from "@/api/generated/models";
import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { NeedsConnection } from "@/components/needs-connection";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { PageSkeleton } from "@/components/skeletons";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { ApiError } from "@/lib/api-client";
import { useBackLinkLabel } from "@/lib/back-link";
import { farmToday, formatDate } from "@/lib/format";
import { useLanguage, useT, type TFn } from "@/lib/i18n";
import {
  BAR_KEYS,
  CLEARANCE_CODES,
  CLEARANCE_KEYS,
  FINDING_KEYS,
  RESULT_KEYS,
  SAMPLE_KIND_KEYS,
  TEST_KEYS,
  codeLabel,
} from "@/lib/lab-tests";
import { permittedAppPath, withReturnTo } from "@/lib/permission-navigation";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError } from "@/lib/server-error-phrases";
import { permittedTaskActionPath } from "@/lib/task-action-access";
import { resolveTaskTitle } from "@/lib/task-title";
import { toast } from "@/lib/toast";
import { QUARANTINE_TREATMENT_KEYS } from "@/lib/task-treatment";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { cn } from "@/lib/utils";

import { EstimateDialog, type EstimateTarget } from "./estimate-dialog";
import {
  LeaveOutDialog,
  OWNER_LEAVE_OUT_KEYS,
  leftOut,
  leftOutBefore,
  treatedGoats,
} from "./leave-out-dialog";
import { LeftOutList } from "./left-out-list";

function positiveId(raw: string | string[] | null | undefined): number | null {
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function failure(t: TFn, err: unknown): string {
  return err instanceof ApiError
    ? mapServerError(t, err.detail, err.status, err.code, err)
    : t("common.somethingWentWrong");
}

function FindingChip({
  finding,
  canClear,
  onClear,
}: {
  finding: FindingOut;
  canClear: boolean;
  onClear: (finding: FindingOut) => void;
}) {
  const t = useT();
  const cleared = finding.cleared_on != null;
  // The 'late in pregnancy' look holds her vaccines and levamisole until a
  // recorded stage or the vet's clearance ends it.
  const look = finding.kind === "LATE_PREGNANT";
  const awaiting = (finding.needs_clearance === true || look) && !cleared;
  return (
    <li
      className="flex flex-wrap items-center gap-2 text-sm"
      data-testid={`finding-${finding.id}`}
      data-cleared={cleared}
      data-awaiting-clearance={awaiting}
    >
      <span>{codeLabel(t, FINDING_KEYS, finding.kind)}</span>
      {cleared ? (
        <span className="text-xs text-muted-foreground">
          {t("quarantine.batch.cleared", { date: formatDate(finding.cleared_on!), vet: finding.vet_name ?? "" })}
        </span>
      ) : awaiting ? (
        <>
          <span className="text-xs text-muted-foreground" data-testid={`finding-awaiting-${finding.id}`}>
            {t(look ? "quarantine.batch.lookStands" : "quarantine.batch.awaitingClearance")}
          </span>
          {canClear ? (
            <Button type="button" variant="outline" size="sm" onClick={() => onClear(finding)} data-testid={`finding-clear-${finding.id}`}>
              {t(look ? "quarantine.batch.clearLook" : "quarantine.batch.clear")}
            </Button>
          ) : null}
        </>
      ) : null}
    </li>
  );
}

/** One sample: its day, its results, and the way to enter one that is still
 * awaited (repair 5, R1): its duty's form, or "Waiting for the lab". */
function SampleLine({
  sample,
  canEnter,
  returnTo,
}: {
  sample: LabSampleOut;
  canEnter: boolean;
  returnTo: string;
}) {
  const t = useT();
  const live = (sample.results ?? []).filter((result) => result.voided_at == null);
  const waits =
    sample.no_sample_reason == null &&
    (sample.tests_requested ?? []).some((test) => !live.some((result) => result.test === test));
  const said = live.map(
    (result) => `${codeLabel(t, TEST_KEYS, result.test)}: ${codeLabel(t, RESULT_KEYS, result.result)}`,
  );
  return (
    <li
      className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground"
      data-testid={`goat-sample-${sample.id}`}
      data-waiting={waits}
    >
      <span>
        {codeLabel(t, SAMPLE_KIND_KEYS, sample.kind)} · {formatDate(sample.sampled_on)}
      </span>
      {said.length > 0 ? <span>{said.join(", ")}</span> : null}
      {sample.no_sample_reason != null ? <span>{t("labTest.page.noSample")}</span> : null}
      {waits ? (
        canEnter ? (
          <Link
            href={withReturnTo(
              sample.task_id != null ? `/health/samples?task_id=${sample.task_id}` : "/health/samples",
              returnTo,
            )}
            className={buttonVariants({ variant: "outline", size: "sm" })}
            data-testid={`sample-enter-${sample.id}`}
          >
            {t("quarantine.batch.enterResult")}
          </Link>
        ) : (
          <span>{t("labTest.page.waiting")}</span>
        )
      ) : null}
    </li>
  );
}

function GoatRow({
  goat,
  canClear,
  canRecordPregnancy,
  named,
  arrivalNote,
  visitScores,
  returnTo,
  onClear,
  onEstimate,
}: {
  goat: QuarantineGoatOut;
  canClear: boolean;
  canRecordPregnancy: boolean;
  /** A duty opened the page on her (?goat=). */
  named: boolean;
  /** What the arrival check noted about her. */
  arrivalNote: string | null;
  /** Her eyelid colour and body score of the day-30 visit. */
  visitScores: GoatCheckOut | undefined;
  returnTo: string;
  onClear: (finding: FindingOut) => void;
  onEstimate: (target: EstimateTarget) => void;
}) {
  const t = useT();
  const row = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (named) row.current?.scrollIntoView?.({ block: "center" });
  }, [named]);
  const lookStands = (goat.findings ?? []).some(
    (finding) => finding.kind === "LATE_PREGNANT" && finding.cleared_on == null,
  );
  const estimate = goat.estimated_pregnancy_id ?? null;
  const target = (answer: EstimateTarget["answer"]): EstimateTarget => ({
    recordId: estimate ?? 0,
    tag: goat.tag,
    day: goat.gestation_day ?? null,
    answer,
  });
  return (
    <li
      ref={row}
      className={cn("space-y-2 rounded-md border p-3", named && "border-primary ring-1 ring-primary")}
      data-testid={`quarantine-goat-${goat.animal_id}`}
      data-named={named}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{goat.tag}</span>
        <span className="text-sm text-muted-foreground">{goat.sex}</span>
        {goat.left_on != null ? (
          <span className="text-xs text-muted-foreground" data-testid={`goat-left-${goat.animal_id}`}>
            {t("quarantine.batch.leftOn", { date: formatDate(goat.left_on) })}
          </span>
        ) : null}
        {!goat.age_known ? (
          <span className="text-xs text-muted-foreground" data-testid={`goat-age-unknown-${goat.animal_id}`}>
            {t("quarantine.batch.ageUnknown")}
          </span>
        ) : null}
        {goat.in_brucellosis_cohort ? (
          <span className="rounded bg-info-tint px-2 py-0.5 text-xs text-info-tint-foreground">{t("quarantine.batch.cohort")}</span>
        ) : null}
        {goat.johnes_suspect ? (
          <span
            className="rounded bg-warning-tint px-2 py-0.5 text-xs text-warning-tint-foreground"
            data-testid={`goat-johnes-suspect-${goat.animal_id}`}
          >
            {t("quarantine.batch.johnesSuspect")}
          </span>
        ) : null}
      </div>
      {arrivalNote ? (
        <p className="text-xs text-muted-foreground" data-testid={`goat-arrival-note-${goat.animal_id}`}>
          {t("quarantine.batch.arrivalNote", { note: arrivalNote })}
        </p>
      ) : null}
      {(goat.findings ?? []).length > 0 ? (
        <ul className="space-y-1">
          {(goat.findings ?? []).map((finding) => (
            <FindingChip key={finding.id} finding={finding} canClear={canClear} onClear={onClear} />
          ))}
        </ul>
      ) : null}
      {estimate !== null ? (
        <div className="flex flex-wrap items-center gap-2 text-sm" data-testid={`goat-pregnant-${goat.animal_id}`}>
          <span>
            {goat.gestation_day != null
              ? t("quarantine.batch.pregnantDay", { days: goat.gestation_day })
              : t("quarantine.batch.pregnant")}
          </span>
          {canClear ? (
            <>
              <Button type="button" variant="outline" size="sm" onClick={() => onEstimate(target("stage"))} data-testid={`goat-stage-${goat.animal_id}`}>
                {t("quarantine.batch.howFarOn")}
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => onEstimate(target("not-pregnant"))} data-testid={`goat-not-pregnant-${goat.animal_id}`}>
                {t("quarantine.batch.estimateWrong")}
              </Button>
            </>
          ) : null}
        </div>
      ) : lookStands && canRecordPregnancy ? (
        <Link
          href={withReturnTo(`/breeding?record_pregnancy=${goat.animal_id}`, returnTo)}
          className={buttonVariants({ variant: "outline", size: "sm" })}
          data-testid={`goat-record-pregnancy-${goat.animal_id}`}
        >
          {t("quarantine.batch.howFarOn")}
        </Link>
      ) : null}
      {(goat.bars ?? []).length > 0 ? (
        <ul className="flex flex-wrap gap-2" data-testid={`goat-bars-${goat.animal_id}`}>
          {(goat.bars ?? []).map((bar) => (
            <li key={bar.reason} className="rounded bg-destructive/10 px-2 py-0.5 text-xs text-destructive" data-tone="destructive">
              {codeLabel(t, BAR_KEYS, bar.reason)}
            </li>
          ))}
        </ul>
      ) : null}
      {goat.investigation ? (
        <p className="text-sm text-destructive" data-testid={`goat-investigation-${goat.animal_id}`}>
          {t("quarantine.batch.investigation", { date: formatDate(goat.investigation.started_on) })}
        </p>
      ) : null}
      {goat.investigation?.reactor === true ? (
        // IR18: read from the server's reactor flag, never from the kind.
        <p className="text-xs text-destructive" data-testid={`goat-investigation-reactor-${goat.animal_id}`}>
          {t("quarantine.investigation.reactor")}
        </p>
      ) : null}
      {visitScores?.famacha != null || visitScores?.bcs != null ? (
        <p className="text-xs text-muted-foreground" data-testid={`goat-scores-${goat.animal_id}`}>
          {t("quarantine.batch.visitScores", {
            famacha: visitScores.famacha ?? "—",
            bcs: visitScores.bcs ?? "—",
          })}
        </p>
      ) : null}
      {(goat.samples ?? []).length > 0 ? (
        <div className="space-y-1">
          <p className="text-xs font-medium text-muted-foreground">{t("quarantine.batch.samples")}</p>
          <ul className="space-y-1">
            {(goat.samples ?? []).map((sample) => (
              <SampleLine key={sample.id} sample={sample} canEnter={canClear} returnTo={returnTo} />
            ))}
          </ul>
        </div>
      ) : null}
    </li>
  );
}

/** One open step: its form or its treatment record, and who it leaves out. */
function StepRow({
  step,
  title,
  perms,
  returnTo,
  onLeaveOut,
}: {
  step: QuarantineStepOut;
  title: string;
  perms: PermissionsState;
  returnTo: string;
  onLeaveOut: () => void;
}) {
  const t = useT();
  const path =
    permittedTaskActionPath(step.action_url, perms.can) ??
    permittedTaskActionPath(step.treatment_record_url, perms.can);
  const key = step.title_key ?? "";
  const mayLeaveOut =
    perms.can("health.manage") &&
    QUARANTINE_TREATMENT_KEYS.has(key) &&
    (perms.isOwner || !OWNER_LEAVE_OUT_KEYS.has(key)) &&
    treatedGoats(step).length > 0;
  // A goat put off is said so until her day comes.
  const shownOut = leftOut(step).filter((entry) => entry.againOn === null || entry.againOn > farmToday());
  return (
    <li className="space-y-1 text-sm" data-testid={`quarantine-step-${step.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-muted-foreground tabular-nums">{formatDate(step.due_date)}</span>
        <span>{title}</span>
        {path !== null ? (
          <Link href={withReturnTo(path, returnTo)} className={buttonVariants({ variant: "outline", size: "sm" })} data-testid={`step-open-${step.id}`}>
            {t("quarantine.batch.open")}
          </Link>
        ) : null}
        {mayLeaveOut ? (
          <Button type="button" variant="outline" size="sm" onClick={onLeaveOut} data-testid={`step-leave-out-${step.id}`}>
            {t("quarantine.leaveOut.open")}
          </Button>
        ) : null}
      </div>
      {shownOut.map((entry) => (
        <p key={entry.animalId} className="text-xs text-muted-foreground" data-testid={`step-left-out-${step.id}-${entry.animalId}`}>
          {entry.againOn !== null
            ? t("quarantine.leaveOut.putOff", {
                tag: entry.tag,
                reason: entry.reason,
                date: formatDate(entry.againOn),
              })
            : t("quarantine.leaveOut.out", { tag: entry.tag, reason: entry.reason })}
        </p>
      ))}
      {leftOutBefore(step).map((entry) => (
        // Repair 6: the shed's repeat asks about her again, with the reason she
        // was left out last time.
        <p
          key={entry.animalId}
          className="rounded bg-warning-tint px-2 py-0.5 text-xs text-warning-tint-foreground"
          data-testid={`step-left-out-before-${step.id}-${entry.animalId}`}
          data-tone="warning"
        >
          {t("quarantine.leaveOut.before", {
            tag: entry.tag,
            reason: entry.reason,
            date: entry.on !== null ? formatDate(entry.on) : "—",
          })}
        </p>
      ))}
    </li>
  );
}

function QuarantineBatchContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const { language } = useLanguage();
  const params = useParams<{ batchId: string }>();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const batchId = positiveId(params.batchId);
  const returnTo = permittedAppPath(searchParams.get("returnTo"), perms.can);
  const backLabel = useBackLinkLabel(returnTo);
  const query = useQuarantineBatchApiQuarantineBatchesBatchIdGet(batchId ?? 0, {
    query: { enabled: batchId !== null, retry: false },
  });
  const batch = query.data?.status === 200 ? query.data.data : undefined;
  const clear = useClearFindingRouteApiQuarantineFindingsFindingIdClearPost();
  const voidArrival = useVoidArrivalApiQuarantineArrivalInspectionsInspectionIdVoidPost();
  const voidVisit = useVoidInspectionApiQuarantineInspectionsInspectionIdVoidPost();
  const canManage = perms.can("health.manage");
  const [clearing, setClearing] = useState<FindingOut | null>(null);
  const [clearKind, setClearKind] = useState<string>("VET_NOTE");
  const [reference, setReference] = useState("");
  const [vetName, setVetName] = useState("");
  // The day of the vet's note; empty means today.
  const [clearedOn, setClearedOn] = useState("");
  const [voiding, setVoiding] = useState<InspectionOut | null>(null);
  const [voidReason, setVoidReason] = useState("");
  const [voidingVisit, setVoidingVisit] = useState<InspectionOut | null>(null);
  const [visitReason, setVisitReason] = useState("");
  const [leavingOut, setLeavingOut] = useState<QuarantineStepOut | null>(null);
  const [estimate, setEstimate] = useState<EstimateTarget | null>(null);
  const namedGoat = positiveId(searchParams.get("goat"));

  const header = (
    <>
      {returnTo !== null && backLabel !== null ? <BackLink href={returnTo} label={backLabel} /> : null}
      <PageHeader
        title={t("quarantine.batch.title", { id: batchId ?? "" })}
        description={t("quarantine.batch.description")}
      />
    </>
  );
  if (batchId === null || query.isError || (query.data !== undefined && query.data.status !== 200)) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState
          title={t("common.somethingWentWrong")}
          description={
            query.error instanceof ApiError && query.error.status !== 404
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code, query.error)
              : t("quarantine.arrival.notFound")
          }
          onRetry={batchId === null ? undefined : () => void query.refetch()}
        />
      </div>
    );
  }
  if (batch === undefined) {
    return (
      <div className="space-y-6" role="status" aria-live="polite">
        {header}
        <PageSkeleton cards={2} />
      </div>
    );
  }

  const arrival = (batch.inspections ?? []).find((inspection) => inspection.kind === "ARRIVAL");
  const visits = (batch.inspections ?? []).filter((inspection) => inspection.kind === "VET_VISIT");
  const visitChecks = new Map(
    visits.flatMap((visit) => (visit.checks ?? []).map((row) => [row.animal_id, row] as const)),
  );
  const arrivalNotes = new Map((arrival?.checks ?? []).map((row) => [row.animal_id, row.note ?? null] as const));
  // The forms opened from here come back here.
  const here = `/health/quarantine/${batch.batch_id}`;
  const pooled = batch.pooled_samples ?? [];
  const titleOf = (step: QuarantineStepOut) =>
    resolveTaskTitle(
      {
        title: step.title,
        title_key: step.title_key ?? null,
        title_args: (step.title_args ?? {}) as Record<string, unknown>,
        purchase_batch_id: batch.batch_id,
        status: step.status,
      },
      language,
    );

  function refresh() {
    invalidateFarmData(queryClient);
    void query.refetch();
  }

  async function confirmClear() {
    if (clearing === null || reference.trim() === "" || vetName.trim() === "") return;
    try {
      const response = await clear.mutateAsync({
        findingId: clearing.id,
        data: {
          clearance_kind: clearKind as FindingClearIn["clearance_kind"],
          reference: reference.trim(),
          vet_name: vetName.trim(),
          ...(clearedOn ? { cleared_on: clearedOn } : {}),
        },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.batch.clearedToast"));
      setClearing(null);
      setReference("");
      setClearedOn("");
      refresh();
    } catch (err) {
      toast.error(failure(t, err));
    }
  }

  async function confirmVoid() {
    if (voiding === null || voidReason.trim() === "") return;
    try {
      const response = await voidArrival.mutateAsync({ inspectionId: voiding.id, data: { reason: voidReason.trim() } });
      if (response.status !== 200) return;
      toast.success(t("quarantine.batch.voidedToast"));
      setVoiding(null);
      setVoidReason("");
      refresh();
    } catch (err) {
      toast.error(failure(t, err));
    }
  }

  async function confirmVisitVoid() {
    if (voidingVisit === null || visitReason.trim() === "") return;
    try {
      const response = await voidVisit.mutateAsync({
        inspectionId: voidingVisit.id,
        data: { reason: visitReason.trim() },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.inspection.voidedToast"));
      setVoidingVisit(null);
      setVisitReason("");
      refresh();
    } catch (err) {
      toast.error(failure(t, err));
    }
  }

  return (
    <div className="space-y-6" data-testid="quarantine-batch-page">
      {header}
      <NeedsConnection />
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="size-4 text-primary" aria-hidden="true" />
            {t("quarantine.batch.arrival")}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {arrival ? (
            <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="quarantine-arrival-recorded">
              <span>{t("quarantine.arrival.recorded")}</span>
              <span className="text-muted-foreground">{formatDate(arrival.inspected_on)}</span>
              {arrival.note ? <span data-testid="quarantine-arrival-note">{arrival.note}</span> : null}
              {arrival.can_void ? (
                <Button type="button" variant="outline" size="sm" onClick={() => setVoiding(arrival)} data-testid="quarantine-arrival-void">
                  {t("quarantine.batch.voidArrival")}
                </Button>
              ) : null}
            </div>
          ) : canManage ? (
            <Link
              href={`/health/quarantine/${batch.batch_id}/arrival`}
              className={buttonVariants({ size: "sm" })}
              data-testid="quarantine-arrival-record"
            >
              {t(batch.voided_arrival != null ? "quarantine.batch.recordCorrected" : "quarantine.batch.recordArrival")}
            </Link>
          ) : null}
          {visits.map((visit) => (
            <div key={visit.id} className="flex flex-wrap items-center gap-2 text-sm" data-testid={`quarantine-visit-${visit.id}`}>
              <span>{t("quarantine.inspection.visitRecorded")}</span>
              <span className="text-muted-foreground">{formatDate(visit.inspected_on)}</span>
              {visit.can_void ? (
                <Button type="button" variant="outline" size="sm" onClick={() => setVoidingVisit(visit)} data-testid={`quarantine-visit-void-${visit.id}`}>
                  {t("quarantine.inspection.voidVisit")}
                </Button>
              ) : null}
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t("quarantine.batch.goats")}</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="space-y-3">
            {(batch.goats ?? []).map((goat) => (
              <GoatRow
                key={goat.animal_id}
                goat={goat}
                canClear={canManage}
                canRecordPregnancy={perms.can("breeding.manage")}
                named={goat.animal_id === namedGoat}
                arrivalNote={arrivalNotes.get(goat.animal_id) ?? null}
                visitScores={visitChecks.get(goat.animal_id)}
                returnTo={here}
                onClear={setClearing}
                onEstimate={setEstimate}
              />
            ))}
          </ul>
          {pooled.length > 0 ? (
            <div className="mt-4 space-y-1" data-testid="quarantine-pooled-samples">
              <p className="text-sm font-medium">{t("quarantine.batch.pooledSamples")}</p>
              <ul className="space-y-1">
                {pooled.map((sample) => (
                  <SampleLine key={sample.id} sample={sample} canEnter={canManage} returnTo={here} />
                ))}
              </ul>
            </div>
          ) : null}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t("quarantine.batch.steps")}</CardTitle>
        </CardHeader>
        <CardContent>
          {(batch.steps ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("quarantine.batch.noSteps")}</p>
          ) : (
            <ul className="space-y-2">
              {(batch.steps ?? []).map((step) => (
                <StepRow
                  key={step.id}
                  step={step}
                  title={titleOf(step)}
                  perms={perms}
                  returnTo={here}
                  onLeaveOut={() => setLeavingOut(step)}
                />
              ))}
            </ul>
          )}
          <LeftOutList
            rows={batch.left_out ?? []}
            canManage={canManage}
            isOwner={perms.isOwner}
            onSaved={refresh}
          />
        </CardContent>
      </Card>
      <Dialog open={clearing !== null} onOpenChange={(next) => (next ? null : setClearing(null))}>
        <DialogContent data-testid="finding-clear-dialog">
          <DialogHeader>
            <DialogTitle>
              {clearing
                ? t("quarantine.batch.clearTitle", {
                    finding: codeLabel(t, FINDING_KEYS, clearing.kind),
                    tag: clearing.animal_tag ?? "",
                  })
                : ""}
            </DialogTitle>
            <DialogDescription>
              {t(clearing?.kind === "LATE_PREGNANT" ? "quarantine.batch.clearLookHint" : "quarantine.batch.clearReference")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label>{t("quarantine.batch.clearKind")}</Label>
              <Select value={clearKind} onValueChange={setClearKind}>
                <SelectTrigger data-testid="finding-clear-kind">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CLEARANCE_CODES.map((code) => (
                    <SelectItem key={code} value={code}>
                      {codeLabel(t, CLEARANCE_KEYS, code)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="finding-clear-reference">{t("quarantine.batch.clearReference")}</Label>
              <Input id="finding-clear-reference" value={reference} maxLength={255} onChange={(event) => setReference(event.target.value)} data-testid="finding-clear-reference" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="finding-clear-vet">{t("quarantine.batch.vetName")}</Label>
              <Input id="finding-clear-vet" value={vetName} maxLength={120} onChange={(event) => setVetName(event.target.value)} data-testid="finding-clear-vet" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="finding-clear-on">{t("quarantine.batch.clearedOnDay")}</Label>
              <Input id="finding-clear-on" type="date" min={clearing?.found_on} max={farmToday()} value={clearedOn} onChange={(event) => setClearedOn(event.target.value)} data-testid="finding-clear-on" />
            </div>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setClearing(null)}>
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              disabled={reference.trim() === "" || vetName.trim() === "" || clear.isPending}
              onClick={() => void confirmClear()}
              data-testid="finding-clear-confirm"
            >
              {t("quarantine.batch.clearSave")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={voiding !== null} onOpenChange={(next) => (next ? null : setVoiding(null))}>
        <DialogContent data-testid="arrival-void-dialog">
          <DialogHeader>
            <DialogTitle>{t("quarantine.batch.voidArrival")}</DialogTitle>
            <DialogDescription>{t("quarantine.batch.voidArrivalHint")}</DialogDescription>
          </DialogHeader>
          <Label htmlFor="arrival-void-reason">{t("quarantine.batch.voidReason")}</Label>
          <Input id="arrival-void-reason" value={voidReason} maxLength={255} onChange={(event) => setVoidReason(event.target.value)} aria-label={t("quarantine.batch.voidReason")} data-testid="arrival-void-reason" />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setVoiding(null)}>
              {t("common.cancel")}
            </Button>
            <Button type="button" disabled={voidReason.trim() === "" || voidArrival.isPending} onClick={() => void confirmVoid()} data-testid="arrival-void-confirm">
              {t("quarantine.batch.voidArrival")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={voidingVisit !== null} onOpenChange={(next) => (next ? null : setVoidingVisit(null))}>
        <DialogContent data-testid="visit-void-dialog">
          <DialogHeader>
            <DialogTitle>{t("quarantine.inspection.voidVisit")}</DialogTitle>
            <DialogDescription>{t("quarantine.inspection.voidVisitHint")}</DialogDescription>
          </DialogHeader>
          <Label htmlFor="visit-void-reason">{t("quarantine.batch.voidReason")}</Label>
          <Input id="visit-void-reason" value={visitReason} maxLength={255} onChange={(event) => setVisitReason(event.target.value)} aria-label={t("quarantine.batch.voidReason")} data-testid="visit-void-reason" />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setVoidingVisit(null)}>
              {t("common.cancel")}
            </Button>
            <Button type="button" disabled={visitReason.trim() === "" || voidVisit.isPending} onClick={() => void confirmVisitVoid()} data-testid="visit-void-confirm">
              {t("quarantine.inspection.voidVisitConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {leavingOut !== null ? (
        <LeaveOutDialog
          key={leavingOut.id}
          step={leavingOut}
          title={titleOf(leavingOut)}
          onClose={() => setLeavingOut(null)}
          onSaved={() => {
            setLeavingOut(null);
            refresh();
          }}
        />
      ) : null}
      {estimate !== null ? (
        <EstimateDialog
          target={estimate}
          onClose={() => setEstimate(null)}
          onSaved={() => {
            setEstimate(null);
            refresh();
          }}
        />
      ) : null}
    </div>
  );
}

function QuarantineBatchFallback() {
  const t = useT();
  return (
    <div className="space-y-6" role="status" aria-live="polite">
      <PageHeader title={t("quarantine.batch.title", { id: "" })} description={t("quarantine.batch.description")} />
      <PageSkeleton cards={2} />
    </div>
  );
}

export default function QuarantineBatchPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense fallback={<QuarantineBatchFallback />}>
      <PermissionGate perms={perms} perm="health.view" label={t("quarantine.batch.title", { id: "" })} description={t("quarantine.batch.description")} cards={2}>
        <QuarantineBatchContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
