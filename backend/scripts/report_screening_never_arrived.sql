-- Read-only report for screening-01 (be-screening-pipeline-1): screening
-- photos that ended without being screened because their bytes were not in
-- storage, per farm, photo date and pen, so the owner knows which pens to
-- photograph again.
--
-- Before the screening-01 release, a direct upload that the worker had not
-- ingested within its form's horizon (presign expiry + 1 h: 75 minutes by
-- default), because the farm's daily AI budget was spent or the worker was
-- behind, was marked SKIPPED 'presigned upload never arrived (URL expired)'
-- by age alone, and the raw-cleanup saga permanently deleted its bytes, every
-- version, at the same instant. Those goats were never screened, and the rows
-- cannot be repaired in place: the photo is gone. (If the deployment keeps an
-- object-store replica, the raw keys may be restorable by hand.)
--
-- Reasons:
-- * 'never arrived': SKIPPED 'presigned upload never arrived (URL expired)'.
--   Before the release this covers real uploads lost as above as well as
--   walkthrough slots whose phone never uploaded; the database cannot tell
--   them apart, so re-photograph every pen listed. From the release on, the
--   worker writes it only after a storage check made once the form had
--   expired found no object.
-- * 'removed before screening': SKIPPED 'photo was removed from storage
--   before it could be screened; upload it again'. Written from the release
--   on when the photo had arrived but its bytes were deleted (a purge from
--   before the release, or a lifecycle rule or manual delete on the raw
--   prefix) before the worker could store and sanitise it.
--
-- photo_date is the farm-local date the upload was registered (the key's date
-- segment); pen is the herd bucket chosen in the walkthrough. Rows the
-- retention sweep has already removed (GOATFARM_RETENTION_SCREENING_DAYS, 180
-- days by default) or fenced for removal are not listed.
--
-- It is one SELECT and never writes. Run it in a read-only session, against a
-- replica or a restored copy where possible, for example
--
--   PGOPTIONS='-c default_transaction_read_only=on' \
--     psql "<libpq connection URL>" -X -v ON_ERROR_STOP=1 \
--     -f backend/scripts/report_screening_never_arrived.sql
SELECT
    image.farm_id,
    farm.name AS farm_name,
    image.captured_date AS photo_date,
    coalesce(image.bucket, '(no pen recorded)') AS pen,
    CASE image.error
        WHEN 'presigned upload never arrived (URL expired)' THEN 'never arrived'
        ELSE 'removed before screening'
    END AS reason,
    count(*) AS photos,
    coalesce(
        array_agg(DISTINCT image.batch_id ORDER BY image.batch_id)
            FILTER (WHERE image.batch_id IS NOT NULL),
        ARRAY[]::integer[]
    ) AS walkthrough_ids,
    min(image.created_at) AS first_registered_utc,
    max(image.created_at) AS last_registered_utc,
    array_agg(image.id ORDER BY image.id) AS image_ids
FROM screening_images AS image
JOIN farms AS farm ON farm.id = image.farm_id
WHERE image.status = 'SKIPPED'
  AND image.error IN (
      'presigned upload never arrived (URL expired)',
      'photo was removed from storage before it could be screened; upload it again'
  )
  AND image.retention_tombstoned_at IS NULL
GROUP BY image.farm_id, farm.name, image.captured_date, image.bucket, image.error
ORDER BY
    image.farm_id,
    image.captured_date DESC NULLS LAST,
    image.bucket COLLATE "C" NULLS LAST,
    image.error COLLATE "C";
