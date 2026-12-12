#!/usr/bin/env bash
# Restore one verified custom-format backup into an EMPTY PostgreSQL database.
# This script never cleans or overwrites an existing user schema.

set -euo pipefail
umask 077

if [[ $# -ne 1 ]]; then
    echo "Usage: GOATFARM_RESTORE_DATABASE_URL=<url> GOATFARM_RESTORE_CONFIRM=<database> $0 BACKUP.dump" >&2
    exit 2
fi
if [[ -z "${GOATFARM_RESTORE_DATABASE_URL:-}" ]]; then
    echo "GOATFARM_RESTORE_DATABASE_URL is required" >&2
    exit 2
fi
# ops-01: the role that owns every restored object. Set it to the migration
# login when a separate restore login connects (that login must be a member of
# it): the restore transaction switches to it before creating anything, so the
# next migration can alter what was restored. Unset, the connecting login owns
# everything, which is right only when it is the migration login itself.
RESTORE_OWNER_ROLE="${GOATFARM_RESTORE_OWNER_ROLE:-}"
if [[ -n "${RESTORE_OWNER_ROLE}" && ! "${RESTORE_OWNER_ROLE}" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
    echo "GOATFARM_RESTORE_OWNER_ROLE must be a plain lower-case role name (a-z, 0-9 and _, not starting with a digit, at most 63 characters)" >&2
    exit 2
fi

BACKUP_SOURCE="$1"
RAW_TARGET_URL="${GOATFARM_RESTORE_DATABASE_URL}"
# Never pass the credential-bearing target URL to a child process.  It is an
# environment input rather than a positional argument so it is absent from the
# restore process argv too.
unset GOATFARM_RESTORE_DATABASE_URL GOATFARM_DATABASE_URL
unset GOATFARM_MIGRATION_DATABASE_URL PGPASSWORD PGSERVICE PGSERVICEFILE PGSSLROOTCERT
EXPECTED_SIGNER="${GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT:-}"
RECOVERY_INVENTORY_MAX_AGE_HOURS="${GOATFARM_RECOVERY_INVENTORY_RESTORE_MAX_AGE_HOURS:-744}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="python3"
if [[ -x "${SCRIPT_DIR}/../.venv/bin/python" ]]; then
    PYTHON_BIN="${SCRIPT_DIR}/../.venv/bin/python"
fi

# Settings resolution and validation live in backup_env.sh, shared verbatim
# with backup.sh so the two scripts cannot drift apart on the safety gates
# (TLS and the signed-and-encrypted artifact requirement below).
source "${SCRIPT_DIR}/backup_env.sh"
load_app_safety_settings
TMP_ROOT="${TMPDIR:-/tmp}"
TMP_DIR=""

cleanup() {
    local status=$?
    trap - EXIT
    if [[ -n "${TMP_DIR}" ]]; then
        case "${TMP_DIR}" in
            "${TMP_ROOT}"/goatfarm-restore.*) rm -rf -- "${TMP_DIR}" ;;
            *) echo "Refusing to clean unexpected restore directory: ${TMP_DIR}" >&2 ;;
        esac
    fi
    exit "${status}"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

verify_checksum() {
    local archive="$1"
    local sidecar="${archive}.sha256"
    local expected_name="${archive##*/}"
    local checksum_line=""
    local line=""
    local line_count=0
    local expected_checksum=""
    local checksum_output=""
    local actual_checksum=""
    local sidecar_size=""
    local checksum_pattern='^([0-9A-Fa-f]{64})  ([^/[:space:]]+)$'

    if [[ ! -f "${sidecar}" || -L "${sidecar}" ]]; then
        echo "Refusing restore: checksum is missing or not a regular file: ${sidecar}" >&2
        exit 2
    fi
    sidecar_size="$(wc -c < "${sidecar}")"
    sidecar_size="${sidecar_size//[[:space:]]/}"
    if [[ ! "${sidecar_size}" =~ ^[0-9]+$ ]]; then
        echo "Refusing restore: checksum sidecar has an invalid size" >&2
        exit 2
    fi
    if (( sidecar_size < 1 || sidecar_size > 512 )); then
        echo "Refusing restore: checksum sidecar has an invalid size" >&2
        exit 2
    fi
    while IFS= read -r line || [[ -n "${line}" ]]; do
        line_count=$((line_count + 1))
        checksum_line="${line}"
    done < "${sidecar}"
    if (( line_count != 1 )); then
        echo "Refusing restore: checksum sidecar must contain exactly one record" >&2
        exit 2
    fi
    if [[ ! "${checksum_line}" =~ ${checksum_pattern} ]]; then
        echo "Refusing restore: checksum record has an invalid format" >&2
        exit 2
    fi
    expected_checksum="${BASH_REMATCH[1]}"
    if [[ "${BASH_REMATCH[2]}" != "${expected_name}" ]]; then
        echo "Refusing restore: checksum record does not name ${expected_name}" >&2
        exit 2
    fi

    if command -v sha256sum >/dev/null 2>&1; then
        checksum_output="$(sha256sum "${archive}")"
    else
        checksum_output="$(shasum -a 256 "${archive}")"
    fi
    actual_checksum="${checksum_output%%[[:space:]]*}"
    expected_checksum="$(printf '%s' "${expected_checksum}" | tr 'A-F' 'a-f')"
    actual_checksum="$(printf '%s' "${actual_checksum}" | tr 'A-F' 'a-f')"
    if [[ ! "${actual_checksum}" =~ ^[0-9a-f]{64}$ \
        || "${actual_checksum}" != "${expected_checksum}" ]]; then
        echo "Refusing restore: backup checksum mismatch" >&2
        exit 2
    fi
}

validate_app_settings
if [[ "${ENVIRONMENT}" == "production" && "${DB_SSLMODE}" != "verify-full" ]]; then
    echo "Production restores require GOATFARM_DB_SSLMODE=verify-full" >&2
    exit 2
fi
if [[ ! -f "${BACKUP_SOURCE}" || -L "${BACKUP_SOURCE}" ]]; then
    echo "Backup does not exist or is not a regular file: ${BACKUP_SOURCE}" >&2
    exit 2
fi
if [[ ! -f "${BACKUP_SOURCE}.sha256" || -L "${BACKUP_SOURCE}.sha256" ]]; then
    echo "Refusing restore: checksum is missing or not a regular file: ${BACKUP_SOURCE}.sha256" >&2
    exit 2
fi
if [[ ! "${RECOVERY_INVENTORY_MAX_AGE_HOURS}" =~ ^[1-9][0-9]*$ ]]; then
    echo "GOATFARM_RECOVERY_INVENTORY_RESTORE_MAX_AGE_HOURS must be a positive integer" >&2
    exit 2
fi
if [[ "${ENVIRONMENT}" == "production" && "${BACKUP_SOURCE}" != *.gpg ]]; then
    echo "Production restores require an authenticated GPG backup" >&2
    exit 2
fi
if [[ "${BACKUP_SOURCE}" == *.gpg ]]; then
    if [[ -z "${EXPECTED_SIGNER}" ]]; then
        echo "Encrypted restores require GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT" >&2
        exit 2
    fi
    if [[ ! "${EXPECTED_SIGNER}" =~ ^[0-9A-Fa-f]{40}([0-9A-Fa-f]{24})?$ ]]; then
        echo "GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT must be a 40- or 64-hex fingerprint" >&2
        exit 2
    fi
fi
RECOVERY_INVENTORY_SOURCE="${BACKUP_SOURCE}.recovery.json"
# ops-04: backup.sh publishes a database-only set (-dbonly in the name, no
# .recovery.json) when a run had no valid whole-system inventory. It holds an
# authentic database and nothing else, so production restores it only on the
# operator's explicit say-so; its checksum and GPG signature are still checked.
ALLOW_DATABASE_ONLY="${GOATFARM_RESTORE_ALLOW_DATABASE_ONLY:-false}"
if [[ "${ALLOW_DATABASE_ONLY}" != "true" && "${ALLOW_DATABASE_ONLY}" != "false" ]]; then
    echo "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY must be true or false" >&2
    exit 2
fi
DATABASE_ONLY_RESTORE=0
case "${BACKUP_SOURCE##*/}" in
    *-dbonly.dump | *-dbonly.dump.gpg) DATABASE_ONLY_RESTORE=1 ;;
esac
DATABASE_ONLY_WARNING="database-only restore: this archive restores the database alone; screening photo objects and key custody (JWT, TOTP encryption, idempotency HMAC, database CA, backup GPG keys) are not covered by it, so recover them separately"
if (( DATABASE_ONLY_RESTORE == 1 )); then
    if [[ -e "${RECOVERY_INVENTORY_SOURCE}" || -L "${RECOVERY_INVENTORY_SOURCE}" ]]; then
        echo "Refusing restore: a database-only archive must not carry a .recovery.json sidecar (the set was altered): ${RECOVERY_INVENTORY_SOURCE}" >&2
        exit 2
    fi
    if [[ "${ENVIRONMENT}" == "production" && "${ALLOW_DATABASE_ONLY}" != "true" ]]; then
        echo "Refusing restore: ${BACKUP_SOURCE##*/} is a database-only backup with no whole-system recovery inventory" >&2
        echo "Prefer a complete set. To restore the database alone, set GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=true" >&2
        exit 2
    fi
    echo "WARNING: ${DATABASE_ONLY_WARNING}" >&2
elif [[ "${ENVIRONMENT}" == "production" \
    && ( ! -f "${RECOVERY_INVENTORY_SOURCE}" \
        || -L "${RECOVERY_INVENTORY_SOURCE}" ) ]]; then
    echo "Production restores require a bound .recovery.json inventory sidecar" >&2
    exit 2
fi

if [[ ! -d "${TMP_ROOT}" ]]; then
    echo "Restore temporary root does not exist: ${TMP_ROOT}" >&2
    exit 2
fi
TMP_DIR="$(mktemp -d "${TMP_ROOT}/goatfarm-restore.XXXXXX")"
chmod 0700 "${TMP_DIR}"
PGPASSFILE="${TMP_DIR}/pgpass"
SOURCE_DIR="${TMP_DIR}/source"
mkdir "${SOURCE_DIR}"
chmod 0700 "${SOURCE_DIR}"

# Work only from private descriptor-pinned snapshots. The source can be on
# removable/shared storage; a check followed by ordinary `cp` reopens the name
# and can block on a raced FIFO or copy replacement bytes. The helper opens each
# name once, rejects links/non-regular files without blocking, and bounds a
# concurrently growing source to its initially observed size. The checksum
# below rejects an archive/sidecar pair taken from different generations.
BACKUP_PATH="${SOURCE_DIR}/${BACKUP_SOURCE##*/}"
"${PYTHON_BIN}" "${SCRIPT_DIR}/pinned_copy.py" \
    "${BACKUP_SOURCE}" "${BACKUP_PATH}"
"${PYTHON_BIN}" "${SCRIPT_DIR}/pinned_copy.py" \
    "${BACKUP_SOURCE}.sha256" "${BACKUP_PATH}.sha256"
RECOVERY_INVENTORY_PRESENT=0
# Production always attempts the descriptor-pinned copy, even after the
# friendly existence check above. If the sidecar is removed or replaced in
# between, pinned_copy fails closed instead of silently downgrading the
# production restore to a database-only recovery. A database-only archive
# (admitted above) has no sidecar to copy.
if (( DATABASE_ONLY_RESTORE == 0 )) && [[ "${ENVIRONMENT}" == "production" \
    || -e "${RECOVERY_INVENTORY_SOURCE}" \
    || -L "${RECOVERY_INVENTORY_SOURCE}" ]]; then
    "${PYTHON_BIN}" "${SCRIPT_DIR}/pinned_copy.py" \
        "${RECOVERY_INVENTORY_SOURCE}" "${BACKUP_PATH}.recovery.json"
    RECOVERY_INVENTORY_PRESENT=1
fi
chmod 0600 "${BACKUP_PATH}" "${BACKUP_PATH}.sha256"
if (( RECOVERY_INVENTORY_PRESENT == 1 )); then
    chmod 0600 "${BACKUP_PATH}.recovery.json"
fi

# The URL travels over stdin to keep its password out of helper and libpq-tool
# arguments.  Also remove any application URL inherited from the caller before
# spawning database tools.
DB_METADATA="$(printf '%s' "${RAW_TARGET_URL}" | "${PYTHON_BIN}" "${SCRIPT_DIR}/libpq_url.py" "${PGPASSFILE}")"
unset RAW_TARGET_URL
TARGET_URL="${DB_METADATA%%$'\n'*}"
TARGET_DB="${DB_METADATA#*$'\n'}"
if [[ -z "${TARGET_URL}" || -z "${TARGET_DB}" || "${TARGET_DB}" == *$'\n'* ]]; then
    echo "Database URL helper returned invalid metadata" >&2
    exit 2
fi
unset DB_METADATA
if [[ "${GOATFARM_RESTORE_CONFIRM:-}" != "${TARGET_DB}" ]]; then
    echo "Refusing restore: set GOATFARM_RESTORE_CONFIRM exactly to '${TARGET_DB}'" >&2
    exit 2
fi

verify_checksum "${BACKUP_PATH}"
if (( RECOVERY_INVENTORY_PRESENT == 1 )); then
    "${PYTHON_BIN}" "${SCRIPT_DIR}/recovery_inventory.py" verify \
        --inventory "${BACKUP_PATH}.recovery.json" \
        --archive "${BACKUP_PATH}" \
        --signer "${EXPECTED_SIGNER}" \
        --max-age-hours "${RECOVERY_INVENTORY_MAX_AGE_HOURS}"
fi

RESTORE_ARCHIVE="${BACKUP_PATH}"
if [[ "${BACKUP_PATH}" == *.gpg ]]; then
    GPG_STATUS="${TMP_DIR}/gpg.status"
    RESTORE_ARCHIVE="${TMP_DIR}/restore.dump"
    gpg --batch --yes --status-fd 3 --decrypt \
        --output "${RESTORE_ARCHIVE}" "${BACKUP_PATH}" 3> "${GPG_STATUS}"

    valid_signatures=0
    matching_signatures=0
    bad_signature=0
    while IFS=' ' read -r marker keyword fingerprint _rest; do
        [[ "${marker}" == "[GNUPG:]" ]] || continue
        case "${keyword}" in
            VALIDSIG)
                valid_signatures=$((valid_signatures + 1))
                normalized_fingerprint="$(printf '%s' "${fingerprint}" | tr 'a-f' 'A-F')"
                normalized_expected="$(printf '%s' "${EXPECTED_SIGNER}" | tr 'a-f' 'A-F')"
                primary_fingerprint="${_rest##* }"
                normalized_primary=""
                if [[ "${primary_fingerprint}" =~ ^[0-9A-Fa-f]{40}([0-9A-Fa-f]{24})?$ ]]; then
                    normalized_primary="$(printf '%s' "${primary_fingerprint}" | tr 'a-f' 'A-F')"
                fi
                if [[ "${normalized_fingerprint}" == "${normalized_expected}" \
                    || "${normalized_primary}" == "${normalized_expected}" ]]; then
                    matching_signatures=$((matching_signatures + 1))
                fi
                ;;
            BADSIG|ERRSIG|NO_PUBKEY|EXPSIG|EXPKEYSIG|REVKEYSIG|NODATA|FAILURE)
                bad_signature=1
                ;;
        esac
    done < "${GPG_STATUS}"
    if (( bad_signature != 0 || valid_signatures != 1 || matching_signatures != 1 )); then
        echo "Refusing restore: GPG signature is missing, invalid, or from an unexpected signer" >&2
        exit 2
    fi
    if [[ ! -s "${RESTORE_ARCHIVE}" ]]; then
        echo "Refusing restore: GPG produced an empty archive" >&2
        exit 2
    fi
    chmod 0600 "${RESTORE_ARCHIVE}"
fi

# Validate archive structure before connecting to the target database.
pg_restore --list "${RESTORE_ARCHIVE}" >/dev/null

# Reject backups predating the idempotency-fingerprint purge before touching
# the target database. restore_floor.sh checks the archive revision against
# an ordered migration allowlist; hexadecimal revision IDs are not sortable.
ALEMBIC_MARKER_DATA="${TMP_DIR}/alembic_version.data"
restore_marker_status=0
pg_restore --data-only --table=alembic_version \
    --file="${ALEMBIC_MARKER_DATA}" "${RESTORE_ARCHIVE}" || restore_marker_status=$?
if (( restore_marker_status != 0 )); then
    echo "Refusing restore: archive does not carry a readable alembic_version table" >&2
    exit 2
fi
chmod 0600 "${ALEMBIC_MARKER_DATA}"
backup_revision=""
marker_count=0
while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line//$'\r'/}"
    if [[ "${line}" =~ ^[0-9a-f]{12}$ ]]; then
        backup_revision="${line}"
        marker_count=$((marker_count + 1))
    fi
done < "${ALEMBIC_MARKER_DATA}"
if (( marker_count != 1 )); then
    echo "Refusing restore: backup carries ${marker_count} Alembic revision markers (need exactly 1)" >&2
    exit 2
fi
if ! "${SCRIPT_DIR}/restore_floor.sh" "${backup_revision}"; then
    exit 2
fi

export PGPASSFILE PGSSLMODE="${DB_SSLMODE}"
if [[ -n "${DB_SSLROOTCERT_PATH:-}" ]]; then
    export PGSSLROOTCERT="${DB_SSLROOTCERT_PATH}"
fi
read -r -d '' EMPTY_DATABASE_SQL <<'SQL' || true
WITH user_namespaces AS (
    SELECT oid, nspname
    FROM pg_namespace
    WHERE nspname NOT IN ('pg_catalog', 'information_schema')
      AND nspname NOT LIKE 'pg_toast%'
      AND nspname NOT LIKE 'pg_temp_%'
), namespaced_objects AS (
    SELECT relnamespace AS namespace_oid FROM pg_class
    UNION ALL SELECT pronamespace FROM pg_proc
    UNION ALL SELECT typnamespace FROM pg_type
    UNION ALL SELECT oprnamespace FROM pg_operator
    UNION ALL SELECT collnamespace FROM pg_collation
    UNION ALL SELECT connamespace FROM pg_conversion
    UNION ALL SELECT opcnamespace FROM pg_opclass
    UNION ALL SELECT opfnamespace FROM pg_opfamily
    UNION ALL SELECT stxnamespace FROM pg_statistic_ext
    UNION ALL SELECT cfgnamespace FROM pg_ts_config
    UNION ALL SELECT dictnamespace FROM pg_ts_dict
    UNION ALL SELECT prsnamespace FROM pg_ts_parser
    UNION ALL SELECT tmplnamespace FROM pg_ts_template
    UNION ALL SELECT extnamespace FROM pg_extension
)
SELECT
    (SELECT count(*) FROM user_namespaces WHERE nspname <> 'public')
    +
    (SELECT count(*) FROM namespaced_objects o
     JOIN user_namespaces n ON n.oid = o.namespace_oid);
SQL
user_object_count="$(
    psql --no-psqlrc --no-password --set=ON_ERROR_STOP=1 \
        --tuples-only --no-align --dbname="${TARGET_URL}" \
        --command "${EMPTY_DATABASE_SQL}"
)"
user_object_count="${user_object_count//[[:space:]]/}"
if [[ ! "${user_object_count}" =~ ^[0-9]+$ || "${user_object_count}" != "0" ]]; then
    echo "Refusing restore: target database '${TARGET_DB}' contains user schema objects" >&2
    exit 2
fi

# One transaction guarantees that any restore error rolls the target back to
# its validated empty state.  The earlier check is only a friendly preflight:
# if it ran in one connection and pg_restore opened another, a concurrent
# supported migration/restore writer could create an unrelated object in
# between and the restore could still succeed around it. Render the archive to
# private SQL, then acquire the same advisory lock Alembic uses and repeat the
# emptiness assertion in the transaction/connection that executes every
# restore statement. Advisory locks need no system-catalog privileges, so a
# least-privilege database owner can restore; manual operator DDL remains
# outside this protocol and must stay quiesced by the restore runbook.
# --no-owner and --no-privileges (ops-01): the dump's owners and GRANTs name
# the source server's roles, which need not exist here (a missing one aborted
# the whole single-transaction restore) and would bring back stale access. The
# post-restore `alembic upgrade head`, run with the GOATFARM_DB_*_ROLE names,
# grants the runtime logins afresh before any service starts.
RESTORE_SQL="${TMP_DIR}/restore.sql"
pg_restore --exit-on-error --no-owner --no-privileges --no-password \
    --file="${RESTORE_SQL}" "${RESTORE_ARCHIVE}"
chmod 0600 "${RESTORE_SQL}"
RESTORE_COMMANDS=(--command="SET LOCAL lock_timeout = '10s'")
OWNER_DESCRIPTION="the restoring login"
if [[ -n "${RESTORE_OWNER_ROLE}" ]]; then
    # Before the guard and every restore statement, inside the same
    # transaction; the identifier was validated above and is quoted anyway.
    RESTORE_COMMANDS+=(--command="SET LOCAL ROLE \"${RESTORE_OWNER_ROLE}\"")
    OWNER_DESCRIPTION="${RESTORE_OWNER_ROLE}"
fi

read -r -d '' ATOMIC_EMPTY_DATABASE_SQL <<'SQL' || true
DO $atomic_restore_guard$
DECLARE
    release_writer_lock_acquired boolean;
    user_object_count bigint;
BEGIN
    SELECT pg_try_advisory_xact_lock(718204614)
    INTO release_writer_lock_acquired;
    IF NOT release_writer_lock_acquired THEN
        RAISE EXCEPTION
            'another supported migration or restore writer owns the target database';
    END IF;

    WITH user_namespaces AS (
        SELECT oid, nspname
        FROM pg_namespace
        WHERE nspname NOT IN ('pg_catalog', 'information_schema')
          AND nspname NOT LIKE 'pg_toast%'
          AND nspname NOT LIKE 'pg_temp_%'
    ), namespaced_objects AS (
        SELECT relnamespace AS namespace_oid FROM pg_class
        UNION ALL SELECT pronamespace FROM pg_proc
        UNION ALL SELECT typnamespace FROM pg_type
        UNION ALL SELECT oprnamespace FROM pg_operator
        UNION ALL SELECT collnamespace FROM pg_collation
        UNION ALL SELECT connamespace FROM pg_conversion
        UNION ALL SELECT opcnamespace FROM pg_opclass
        UNION ALL SELECT opfnamespace FROM pg_opfamily
        UNION ALL SELECT stxnamespace FROM pg_statistic_ext
        UNION ALL SELECT cfgnamespace FROM pg_ts_config
        UNION ALL SELECT dictnamespace FROM pg_ts_dict
        UNION ALL SELECT prsnamespace FROM pg_ts_parser
        UNION ALL SELECT tmplnamespace FROM pg_ts_template
        UNION ALL SELECT extnamespace FROM pg_extension
    )
    SELECT
        (SELECT count(*) FROM user_namespaces WHERE nspname <> 'public')
        +
        (SELECT count(*) FROM namespaced_objects o
         JOIN user_namespaces n ON n.oid = o.namespace_oid)
    INTO user_object_count;

    IF user_object_count <> 0 THEN
        RAISE EXCEPTION
            'target database acquired % user schema object(s) before the atomic restore',
            user_object_count;
    END IF;
END
$atomic_restore_guard$;
SQL
RESTORE_COMMANDS+=(--command="${ATOMIC_EMPTY_DATABASE_SQL}")
psql --no-psqlrc --no-password --set=ON_ERROR_STOP=1 --single-transaction \
    --dbname="${TARGET_URL}" \
    "${RESTORE_COMMANDS[@]}" \
    --file="${RESTORE_SQL}"

# A completed archive is not considered usable unless it restored exactly one
# syntactically valid Alembic revision marker.
read -r -d '' ALEMBIC_SANITY_SQL <<'SQL' || true
SELECT CASE
    WHEN count(*) = 1 AND min(version_num) ~ '^[0-9a-f]{12}$'
    THEN min(version_num)
    ELSE ''
END
FROM alembic_version;
SQL
restored_revision="$(
    psql --no-psqlrc --no-password --set=ON_ERROR_STOP=1 \
        --tuples-only --no-align --dbname="${TARGET_URL}" \
        --command "${ALEMBIC_SANITY_SQL}"
)"
restored_revision="${restored_revision//[[:space:]]/}"
if [[ ! "${restored_revision}" =~ ^[0-9a-f]{12}$ ]]; then
    echo "Restore completed without a valid Alembic revision" >&2
    exit 1
fi
# Defense in depth: the pre-flight already floored the ARCHIVE's marker, but
# re-check the revision the DATABASE actually reports before declaring
# success. Membership only — see restore_floor.sh for why these random-hex
# ids must never be compared as strings.
if ! "${SCRIPT_DIR}/restore_floor.sh" "${restored_revision}"; then
    echo "Restored database reports a revision outside the restore-allowed set" >&2
    exit 1
fi

rm -f -- "${PGPASSFILE}"
unset PGPASSFILE
echo "Restore complete: ${TARGET_DB}, Alembic revision ${restored_revision}; objects owned by ${OWNER_DESCRIPTION}"
if (( DATABASE_ONLY_RESTORE == 1 )); then
    echo "WARNING: ${DATABASE_ONLY_WARNING}" >&2
fi
