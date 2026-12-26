/**
 * Orval custom instance: routes every generated call through the app's
 * apiFetch (bearer token, X-Farm-Id, 401→refresh retry).
 *
 * Orval's react-query client types every response as {data, status, headers}
 * and pages unwrap via `query.data?.status === 200 ? query.data.data : …},
 * so apiFetchEnvelope repackages the parsed body with the response's REAL
 * status (201/204 included) and headers.
 *
 * KNOWN ORVAL 8 GAP: the generator does not emit a
 * typed parameter for HEADER arguments declared on body routes, so the
 * generated createFarmApiAuthFarmsPost carries no Idempotency-Key even
 * though the OpenAPI spec marks it required. The transport below papers
 * over it: apiFetch's idempotency registry injects the header for exactly
 * the protected routes (src/lib/idempotent-request.ts). Any consumer using
 * the generated SDK WITHOUT this mutator must add the header itself or the
 * backend answers 422. Re-check on orval upgrades.
 *
 * Drift tripwire: every route the spec marks
 * `Idempotency-Key: required` (currently nine POSTs: auth/farms,
 * feeding/dispense, feeding/mix, feeding/inventory/{id}/add,
 * feeding/records/{id}/void, health/events/{id}/void,
 * health/fitness-marks/{id}/void, finance/new, purchases/new) MUST stay
 * covered by isIdempotencyProtectedMutation in src/lib/idempotent-request.ts.
 * backend/tests/test_contract_drift.py asserts that superset relationship
 * against shared/openapi.json, and that the spec marks the key required on
 * exactly the routes that refuse a keyless request (a route missing from
 * app/main.py's list published it optional, so the tripwire could not see
 * it), so adding a required-key route without extending the registry fails
 * CI instead of surfacing as a bare 422 in the app. It also checks the
 * reverse: every registry entry names a published POST that declares the
 * header (a key the route ignores would make a retry look replayed when the
 * server judges it again). src/test/openapi-wire.ts checks the requests
 * themselves, as this wrapper sends them, against the spec in tests.
 */

import { ApiError, apiFetchEnvelope } from "@/lib/api-client";

/**
 * Orval's generated getUrl serializes a `null` param as the literal string
 * "null" (`?bucket=null`), which the backend treats as a real (never-matching)
 * filter value. Orval 8 exposes no paramsSerializer hook, so the mutator
 * strips literal "null" values here instead — everything except `q`, the one
 * free-text search param where "null" is a legitimate operator query (M-7).
 */
const FREE_TEXT_QUERY_PARAMS = new Set(["q"]);

function stripNullQueryValues(url: string): string {
  const queryStart = url.indexOf("?");
  if (queryStart === -1) return url;
  const params = new URLSearchParams(url.slice(queryStart));
  let changed = false;
  for (const [key, value] of [...params.entries()]) {
    if (value === "null" && !FREE_TEXT_QUERY_PARAMS.has(key)) {
      params.delete(key);
      changed = true;
    }
  }
  return changed ? `${url.slice(0, queryStart)}?${params.toString()}` : url;
}

export const customInstance = async <T>(
  url: string,
  options?: RequestInit,
): Promise<T> => {
  return (await apiFetchEnvelope(stripNullQueryValues(url), options)) as T;
};

/** apiResponse maps every non-2xx body (including FastAPI validation errors)
 * to ApiError before a generated function resolves. Keep Orval's hook error
 * type aligned with that runtime boundary; the schema generic describes the
 * wire body, not the exception callers actually receive. The zero-key Record
 * consumes Orval's required generic without adding anything to ApiError. */
export type ErrorType<WireError> = ApiError & Record<never, WireError>;
