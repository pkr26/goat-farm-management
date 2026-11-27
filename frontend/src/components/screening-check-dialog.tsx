"use client";

/**
 * Disease-check walkthrough dialog: pick each farm bucket (pen), take a
 * photo of its goats, upload it straight to S3 via a constrained presigned
 * POST form, repeat.
 * "Finish & process" submits the batch — the worker screens every photo as
 * the bytes land and results show up in the review queue.
 *
 * The phone's bytes never touch the API: the backend mints the key
 * (raw/<farm>/<date>/<bucket>/…) and a short-lived POST policy, and no AWS
 * credential ever reaches this device.
 */

import { Camera, CheckCircle2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "@/lib/toast";

import {
  requestUploadApiScreeningUploadsPost,
  useBucketsBoardApiBucketsGet,
  useCreateBatchApiScreeningBatchesPost,
  useSubmitBatchApiScreeningBatchesBatchIdSubmitPost,
} from "@/api/generated/endpoints";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError, composeRequestSignal } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { useLanguage, useT } from "@/lib/i18n";

const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

export function DiseaseCheckDialog({
  open,
  onOpenChange,
  onFinished,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Called after a successful submit so the page can refresh its lists. */
  onFinished: () => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const createBatch = useCreateBatchApiScreeningBatchesPost();
  const submitBatch = useSubmitBatchApiScreeningBatchesBatchIdSubmitPost();
  const bucketsQuery = useBucketsBoardApiBucketsGet({
    query: { enabled: open },
  });
  const buckets =
    bucketsQuery.data?.status === 200 ? bucketsQuery.data.data : undefined;

  const [batchId, setBatchId] = useState<number | null>(null);
  const [selectedBucket, setSelectedBucket] = useState<string | null>(null);
  const [uploadedByBucket, setUploadedByBucket] = useState<Record<string, number>>({});
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const pendingFileRef = useRef<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // Synchronous double-click lock, scoped to its walkthrough epoch.
  // `disabled={uploading || submitBatch.isPending}` only applies after the re-render, so two events in
  // the same React batch would otherwise mint two batches. Crucially, a stale
  // request from a closed walkthrough must not lock a newly opened one.
  const uploadInFlightEpoch = useRef<number | null>(null);
  const finishInFlightEpoch = useRef<number | null>(null);
  // Bumped on every open/close boundary: an upload started under a previous
  // walkthrough session must not credit its photo to the freshly reset one.
  const walkthroughEpoch = useRef(0);
  const uploadAbort = useRef<AbortController | null>(null);

  useEffect(() => () => {
    // Farm switches and route navigation unmount the dialog without changing
    // `open`. Invalidate every continuation before it can toast, close a new
    // surface, or refresh the next farm's list.
    walkthroughEpoch.current += 1;
    uploadAbort.current?.abort();
    uploadAbort.current = null;
  }, []);

  // A fresh walkthrough starts clean on open. The batch itself is minted
  // lazily on the first successful upload attempt: opening the dialog to
  // look around (or losing signal before any photo) must not leave empty
  // ScreeningBatch rows piling up in the walkthrough list.
  useEffect(() => {
    // Closing invalidates every outstanding continuation immediately; opening
    // gets a new token. An old create response must never populate the new
    // session's batch state or keep its controls locked.
    walkthroughEpoch.current += 1;
    if (!open) {
      uploadAbort.current?.abort();
      uploadAbort.current = null;
      return;
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setBatchId(null);
    setSelectedBucket(null);
    setUploadedByBucket({});
    pendingFileRef.current = null;
    setPendingFile(null);
    setPreviewUrl(null);
    // A stalled object-store upload from the closed session can never settle its
    // `finally` once it times out — but a session closed mid-upload must not leave the
    // reopened dialog inert with `uploading` stuck true.
    setUploading(false);
  }, [open]);

  // Revoke object URLs when the preview changes or the dialog closes.
  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const onFileChosen = (file: File | null) => {
    if (!file || uploadInFlightEpoch.current === walkthroughEpoch.current || finishInFlightEpoch.current === walkthroughEpoch.current) return;
    if (!["image/jpeg", "image/png"].includes(file.type)) {
      toast.error(t("screening.check.uploadFailed"));
      return;
    }
    if (file.size < 1 || file.size > MAX_UPLOAD_BYTES) {
      toast.error(t("screening.check.uploadFailed"));
      return;
    }
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    pendingFileRef.current = file;
    setPendingFile(file);
    setPreviewUrl(URL.createObjectURL(file));
  };

  const ensureBatchId = async (
    epoch: number,
    stillOwnsFarm: () => boolean,
  ): Promise<number | null> => {
    if (batchId !== null) return batchId;
    try {
      const result = await createBatch.mutateAsync(undefined);
      if (
        result.status === 201 &&
        walkthroughEpoch.current === epoch &&
        stillOwnsFarm()
      ) {
        setBatchId(result.data.id);
        return result.data.id;
      }
      return null;
    } catch (error) {
      if (walkthroughEpoch.current === epoch && stillOwnsFarm()) {
        toast.error(t(error instanceof ApiError && error.status === 403 ? "serverErrors.permissionDenied" : "screening.check.noBatch"));
      }
      return null;
    }
  };

  const uploadPendingPhoto = async () => {
    if (!pendingFile || !selectedBucket) return;
    const epoch = walkthroughEpoch.current;
    if (uploadInFlightEpoch.current === epoch || finishInFlightEpoch.current === epoch) return;
    uploadInFlightEpoch.current = epoch;
    const stillOwnsFarm = captureFarmScope();
    const stillCurrentSession = () =>
      walkthroughEpoch.current === epoch && stillOwnsFarm();
    let ownedUploadController: AbortController | null = null;
    setUploading(true);
    try {
      const activeBatchId = await ensureBatchId(epoch, stillOwnsFarm);
      if (activeBatchId === null || !stillCurrentSession()) return;
      const extension = pendingFile.type === "image/png" ? ".png" : ".jpg";
      const result = await requestUploadApiScreeningUploadsPost({
        batch_id: activeBatchId,
        bucket: selectedBucket as "BREEDING",
        file_name: `photo${extension}`,
        content_type: pendingFile.type as "image/jpeg" | "image/png",
        // The API rejects an impossible size before it pre-registers a
        // pending image; S3 independently enforces this same bound in its
        // signed POST policy.
        file_size: pendingFile.size,
      });
      if (result.status !== 201 || !stillCurrentSession()) return;
      // Direct POST to S3. Every signed field must precede `file`: the policy
      // binds this exact pre-registered object, content type, and byte range.
      // Do not set Content-Type manually — the browser supplies the required
      // multipart boundary for FormData.
      const formData = new FormData();
      for (const [name, value] of Object.entries(result.data.upload_fields)) {
        formData.append(name, value);
      }
      formData.append("file", pendingFile);
      // Bounded like every API request: on flaky mobile data an unbounded upload never
      // settles, leaving the dialog's uploading state wedged until a full page reload.
      const controller = new AbortController();
      ownedUploadController = controller;
      uploadAbort.current?.abort();
      uploadAbort.current = controller;
      const response = await fetch(result.data.upload_url, {
        method: result.data.upload_method ?? "POST",
        body: formData,
        signal: composeRequestSignal(controller.signal, 60_000),
      });
      if (!response.ok) {
        if (stillCurrentSession()) {
          toast.error(t("screening.check.uploadFailed"));
        }
        return;
      }
      // A session closed (and reopened) while this upload was in flight owns a fresh
      // walkthrough: the photo belongs to the OLD session's batch, so neither its
      // counts nor its toasts may touch the new session's state.
      if (!stillCurrentSession()) return;
      setUploadedByBucket((counts) => ({
        ...counts,
        [selectedBucket]: (counts[selectedBucket] ?? 0) + 1,
      }));
      pendingFileRef.current = null;
      setPendingFile(null);
      setPreviewUrl(null);
      toast.success(t("screening.check.uploaded"));
    } catch (error) {
      if (!stillCurrentSession()) return;
      // A 409 includes closed, expired or foreign batches and upload quotas.
      // Keep the session fence above: a late response cannot target a new dialog.
      if (error instanceof ApiError && error.status === 403) {
        toast.error(t("serverErrors.permissionDenied"));
      } else if (error instanceof ApiError && error.status === 409) {
        toast.error(t("screening.check.noBatch"));
      } else {
        toast.error(t("screening.check.uploadFailed"));
      }
    } finally {
      if (uploadInFlightEpoch.current === epoch) {
        uploadInFlightEpoch.current = null;
      }
      if (uploadAbort.current === ownedUploadController) {
        uploadAbort.current = null;
      }
      if (stillCurrentSession()) {
        setUploading(false);
      }
    }
  };

  const finishWalkthrough = async () => {
    const epoch = walkthroughEpoch.current;
    // A selected photo must be uploaded or explicitly discarded before the
    // batch can close. Refs also fence same-tick click/submit races.
    if (batchId === null || pendingFileRef.current !== null || uploading ||
      uploadInFlightEpoch.current === epoch || finishInFlightEpoch.current === epoch) return;
    const total = Object.values(uploadedByBucket).reduce((sum, count) => sum + count, 0);
    if (total === 0) {
      toast.error(t("screening.check.noPhotos"));
      return;
    }
    finishInFlightEpoch.current = epoch;
    const stillOwnsFarm = captureFarmScope();
    const stillCurrentSession = () =>
      walkthroughEpoch.current === epoch && stillOwnsFarm();
    try {
      const result = await submitBatch.mutateAsync({ batchId });
      if (result.status !== 200) return;
      // The dialog may have been closed (and a new session opened) while the
      // submit was in flight; the continuation must not toast or fire the
      // caller's refresh into the new session — same fence the uploads use.
      if (!stillCurrentSession()) return;
      toast.success(t("screening.check.finished"));
      onOpenChange(false);
      onFinished();
    } catch (error) {
      if (stillCurrentSession()) {
        toast.error(t(error instanceof ApiError && error.status === 403 ? "serverErrors.permissionDenied" : "screening.check.noBatch"));
      }
    } finally {
      if (finishInFlightEpoch.current === epoch) finishInFlightEpoch.current = null;
    }
  };

  const totalUploaded = Object.values(uploadedByBucket).reduce(
    (sum, count) => sum + count,
    0,
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("screening.check.title")}</DialogTitle>
          <DialogDescription>{t("screening.check.description")}</DialogDescription>
        </DialogHeader>

        {selectedBucket === null ? (
          <div className="space-y-3">
            <p className="text-sm font-medium">{t("screening.check.buckets")}</p>
            <p className="text-sm text-muted-foreground">{t("screening.check.minHint")}</p>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {(buckets ?? []).map((row) => (
                <button
                  key={row.bucket}
                  type="button"
                  className="rounded-lg border p-3 text-left text-sm transition-colors hover:bg-accent"
                  onClick={() => setSelectedBucket(row.bucket)}
                >
                  <span className="block font-medium">
                    {enumLabel("bucket", row.bucket, language)}
                  </span>
                  <span className="text-muted-foreground">
                    {t("screening.check.photosUploaded", {
                      count: uploadedByBucket[row.bucket] ?? 0,
                    })}
                  </span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <Badge variant="outline">
                {enumLabel("bucket", selectedBucket, language)}
              </Badge>
              <Button variant="ghost" size="sm" onClick={() => setSelectedBucket(null)}>
                {t("screening.check.buckets")}
              </Button>
            </div>

            {previewUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={previewUrl}
                alt={t("screening.check.takePhoto")}
                className="max-h-[40vh] w-full rounded-lg border object-contain"
              />
            ) : (
              <div className="flex h-40 items-center justify-center rounded-lg border border-dashed text-muted-foreground">
                <Camera className="mr-2" aria-hidden />
                {t("screening.check.takePhoto")}
              </div>
            )}

            <input
              ref={fileInputRef}
              type="file"
              accept="image/jpeg,image/png"
              capture="environment"
              className="hidden"
              onChange={(event) => {
                onFileChosen(event.target.files?.[0] ?? null);
                event.target.value = "";
              }}
            />

            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading || submitBatch.isPending}
              >
                <Camera aria-hidden />
                {pendingFile ? t("screening.check.retake") : t("screening.check.takePhoto")}
              </Button>
              <Button
                onClick={uploadPendingPhoto}
                disabled={pendingFile === null || uploading || submitBatch.isPending}
              >
                {uploading ? (
                  t("screening.check.uploading")
                ) : (
                  <>
                    <Upload aria-hidden /> {t("screening.check.uploadPhoto")}
                  </>
                )}
              </Button>
              {pendingFile && !uploading && <Button variant="outline" disabled={submitBatch.isPending}
                onClick={() => { pendingFileRef.current = null; setPendingFile(null); setPreviewUrl(null); }}>
                {t("screening.check.discardPhoto")}
              </Button>}
            </div>
          </div>
        )}

        <DialogFooter className="items-center gap-2 sm:justify-between">
          <div className="flex items-center gap-1 text-sm text-muted-foreground">
            <CheckCircle2 aria-hidden />
            {t("screening.check.photosUploaded", { count: totalUploaded })}
          </div>
          <Button
            onClick={finishWalkthrough}
            disabled={submitBatch.isPending || uploading || pendingFile !== null || totalUploaded === 0}
          >
            {submitBatch.isPending
              ? t("screening.check.finishing")
              : t("screening.check.finish")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
