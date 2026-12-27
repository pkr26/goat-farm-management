-- Read-only pre-deploy diagnostic for health-01 (herd round identity dedupe).
--
-- Lists, per farm, the herd vaccination/deworming rounds that the old
-- "same category + due that month + title contains the year" dedupe
-- suppressed and that the first cadence sweep after the health-01 release
-- will therefore create: either due today (the round's month is the current
-- month) or as an OVERDUE late backfill (due on the last day of its month).
-- Tell the farm owner which rounds will appear, so animals already vaccinated
-- or dewormed off-app are recorded (or excluded with a reason) instead of
-- being dosed twice.
--
-- It is one SELECT and never writes. Run it in a read-only session, against
-- a replica or a restored copy where possible, for example
--
--   PGOPTIONS='-c default_transaction_read_only=on' \
--     psql "<libpq connection URL>" -X -v ON_ERROR_STOP=1 \
--     -f backend/scripts/diagnose_suppressed_herd_rounds.sql
--
-- The rules mirror backend/app/services/cadence.py after health-01:
-- * the series are cadence's calendar (_CALENDAR_ROUNDS, each on its series
--   day: cadence.calendar_round_day), which has no January round since
--   cadence-jan27 (tests/test_cadence_jan27.py keeps the two lists equal);
--   since herd-vaccines-01-cadence the PPR and Goat Pox rounds come on
--   15 December (no November Goat Pox round, no anniversary PPR round) and
--   the May round asks ET only; since health-08-worm-checks its worm checks
--   (deworming_round on 1 June, 1 August and 1 October, prekidding_worm_check
--   on 1 February) are issued in their own month only, never late;
-- * only farms with at least one ACTIVE animal are swept;
-- * each series' latest occurrence (this year's once its day has arrived,
--   else last year's) is considered when it is the current month or its
--   month ended on or after the backfill floor: the latest of one year ago,
--   the farm's creation date and its first animal or purchase batch, all
--   farm-local dates;
-- * an occurrence is already present when a herd-level row (no animal, no
--   purchase batch) of the same category, due in the month, has the series'
--   title_key with title_args year and month, or is a legacy key-less row
--   whose title contains the year.
-- masking_task_ids / masking_titles are the rows the old rule matched.
-- Phantom rounds that a short retention setting already re-created cannot be
-- told apart from genuine late rounds by this query; review those by hand.
--
-- What it does not predict:
-- * Farms west of UTC may get one extra overdue round that is not listed
--   here: the release takes the backfill floor's creation and first-animal
--   dates on the farm-local calendar (health-11), which for such a farm can
--   be the evening before the UTC date, so a month the old UTC floor skipped
--   is backfilled. No old rule masked it, so this query cannot see it. Check
--   for off-app doses before dosing any overdue round after the upgrade.
-- * Rounds for farms whose only stock is a purchase batch still in
--   quarantine are listed here but deferred: the sweep creates no herd round
--   until the batch is released (health-02), and the late backfill then
--   creates the round pre-credited with the batch's protocol doses.
-- * The kids' first-dose and booster rounds the first sweep also issues
--   (health-03) are not herd rounds of this calendar: list them with
--   backend/scripts/report_vaccination_gaps.py after the upgrade.
-- * A farm's first PPR and Goat Pox rounds (herd-vaccines-01-cadence: at
--   its 1st and 15th sessions until its first 15 December round) are not
--   predicted here either: the gap report names them.
WITH params AS (
    SELECT now() AS as_of
),
series (round_month, round_day, category, title_key) AS (
    VALUES
        (3, 1, 'VACCINE', 'fmd_vaccination_round'),
        (9, 1, 'VACCINE', 'fmd_vaccination_round'),
        (5, 1, 'VACCINE', 'et_hs_premonsoon_round'),
        (12, 15, 'VACCINE', 'ppr_vaccination_round'),
        (12, 15, 'VACCINE', 'goat_pox_round'),
        (2, 1, 'DEWORMING', 'prekidding_worm_check'),
        (6, 1, 'DEWORMING', 'deworming_round'),
        (8, 1, 'DEWORMING', 'deworming_round'),
        (10, 1, 'DEWORMING', 'deworming_round')
),
farm_calendar AS (
    SELECT
        f.id AS farm_id,
        f.name AS farm_name,
        (p.as_of AT TIME ZONE z.tz)::date AS local_today,
        ((f.created_at AT TIME ZONE 'UTC') AT TIME ZONE z.tz)::date AS creation_day,
        LEAST(
            (
                SELECT ((min(a.created_at) AT TIME ZONE 'UTC') AT TIME ZONE z.tz)::date
                FROM animals AS a
                WHERE a.farm_id = f.id
            ),
            (
                SELECT min(b.date)
                FROM purchase_batches AS b
                WHERE b.farm_id = f.id
            )
        ) AS earliest_stock
    FROM farms AS f
    CROSS JOIN params AS p
    CROSS JOIN LATERAL (
        SELECT
            CASE
                WHEN EXISTS (SELECT 1 FROM pg_timezone_names AS n WHERE n.name = f.timezone)
                    THEN f.timezone
                ELSE 'Asia/Kolkata'
            END AS tz
    ) AS z
    WHERE EXISTS (
        SELECT 1 FROM animals AS a WHERE a.farm_id = f.id AND a.status = 'ACTIVE'
    )
),
occurrences AS (
    SELECT
        fc.farm_id,
        fc.farm_name,
        fc.local_today,
        s.category,
        s.title_key,
        make_date(
            CASE
                WHEN (
                    extract(MONTH FROM fc.local_today)::int,
                    extract(DAY FROM fc.local_today)::int
                ) >= (s.round_month, s.round_day)
                    THEN extract(YEAR FROM fc.local_today)::int
                ELSE extract(YEAR FROM fc.local_today)::int - 1
            END,
            s.round_month,
            1
        ) AS month_start,
        GREATEST(
            fc.local_today - 365,
            COALESCE(fc.creation_day, fc.local_today),
            COALESCE(fc.earliest_stock, fc.creation_day, fc.local_today)
        ) AS backfill_floor
    FROM farm_calendar AS fc
    CROSS JOIN series AS s
),
candidates AS (
    SELECT
        o.*,
        (o.month_start + INTERVAL '1 month' - INTERVAL '1 day')::date AS month_end,
        extract(YEAR FROM o.month_start)::int AS occurrence_year,
        to_char(o.month_start, 'FMMonth') AS month_name,
        date_trunc('month', o.local_today)::date = o.month_start AS is_current_month
    FROM occurrences AS o
)
SELECT
    c.farm_id,
    c.farm_name,
    c.title_key AS series,
    c.category,
    c.month_name || ' ' || c.occurrence_year AS occurrence,
    CASE WHEN c.is_current_month THEN c.local_today ELSE c.month_end END
        AS due_date_after_deploy,
    CASE WHEN c.is_current_month THEN 'due today' ELSE 'overdue' END AS appears_as,
    masked.task_ids AS masking_task_ids,
    masked.titles AS masking_titles
FROM candidates AS c
CROSS JOIN LATERAL (
    SELECT
        array_agg(t.id ORDER BY t.id) AS task_ids,
        string_agg(t.title, ' | ' ORDER BY t.id) AS titles
    FROM tasks AS t
    WHERE t.farm_id = c.farm_id
        AND t.category = c.category
        AND t.due_date BETWEEN c.month_start AND c.month_end
        AND strpos(t.title, c.occurrence_year::text) > 0
) AS masked
WHERE (
        c.is_current_month
        OR (
            c.month_end >= c.backfill_floor
            AND c.title_key NOT IN ('deworming_round', 'prekidding_worm_check')
        )
    )
    AND masked.task_ids IS NOT NULL
    AND NOT EXISTS (
        SELECT 1
        FROM tasks AS t
        WHERE t.farm_id = c.farm_id
            AND t.category = c.category
            AND t.animal_id IS NULL
            AND t.purchase_batch_id IS NULL
            AND t.due_date BETWEEN c.month_start AND c.month_end
            AND (
                (
                    t.title_key = c.title_key
                    AND t.title_args ->> 'year' = c.occurrence_year::text
                    AND t.title_args ->> 'month' = c.month_name
                )
                OR (t.title_key IS NULL AND strpos(t.title, c.occurrence_year::text) > 0)
            )
    )
ORDER BY c.farm_id, c.month_start, c.title_key;
