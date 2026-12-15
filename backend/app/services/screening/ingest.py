"""Which uploaded photos still wait for the screening worker to ingest them.

Ingest is the provider-free first stage of every screening attempt: HEAD the
raw upload and check it against its registration (token, declared type,
size), normalise it, store the sanitised derivative, then delete the
EXIF-bearing raw object (``pipeline._process_image``). Until that has
happened, the raw upload is the only copy of the photo.

Two loops key on this one rule (screening-01, be-screening-pipeline-1):

* the worker's claim ingests such a photo whatever the farm's daily AI
  budget, because ingest makes no provider call (the first provider call
  still needs its own durable admission, ``budget.reserve_provider_attempt``);
* the API's raw-cleanup saga postpones the photo's final post-expiry purge,
  so it never destroys bytes the worker will still ingest.

Before screening-01 both loops ignored it: a farm over its budget, or a worker
more than about 75 minutes behind, lost every photo still waiting.
"""

from __future__ import annotations

from sqlalchemy.sql.elements import ColumnElement

from ...models import ScreeningImage
from ...models.enums import ScreeningImageStatus

# Every claim consumes one attempt from this budget.  Rows that exhaust it
# are never re-claimed, so a deterministic failure (degenerate crop box,
# unservable provider contract, an object deleted by a bucket lifecycle
# rule) terminates instead of retrying hourly forever — each retry re-
# downloads up to the byte cap and re-bills gate/specialist calls.
MAX_SCREENING_ATTEMPTS = 5


def awaiting_ingest() -> ColumnElement[bool]:
    """Rows whose upload has no stored derivative yet and that the worker
    will still claim to ingest.

    PROCESSING counts at any attempt count: a worker may be ingesting it
    right now (its final attempt included); if that worker died, the zombie
    sweep turns a final-attempt row into a terminal ERROR, which no longer
    counts. PENDING and ERROR count while attempts remain. Anything else is
    ingested, terminal (HEALTHY, FLAGGED, UNASSESSABLE, SKIPPED) or out of
    attempts, and its raw upload may be purged.
    """
    return ScreeningImage.normalized_key.is_(None) & (
        (ScreeningImage.status == ScreeningImageStatus.PROCESSING.value)
        | (
            ScreeningImage.status.in_(
                (ScreeningImageStatus.PENDING.value, ScreeningImageStatus.ERROR.value)
            )
            & (ScreeningImage.screening_attempts < MAX_SCREENING_ATTEMPTS)
        )
    )


__all__ = ["MAX_SCREENING_ATTEMPTS", "awaiting_ingest"]
