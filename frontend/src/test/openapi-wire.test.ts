/**
 * The wire-contract guard itself (herd-round-deferrals-and-spacing,
 * verification round 5): it must refuse what the server refuses, or the
 * per-route wire tests that lean on it prove nothing. Each case is a request
 * the server would turn away before its own logic (or would silently treat
 * differently from what the client relies on).
 */

import { describe, expect, it } from "vitest";

import { checkRequest, operationFor, schemaProblems } from "./openapi-wire";

const BASE = "http://localhost";
const VOID = "/api/health/fitness-marks/41/void";

function post(path: string, body: unknown, headers: Record<string, string> = {}): Request {
  return new Request(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Farm-Id": "1", ...headers },
    body: JSON.stringify(body),
  });
}

describe("the wire-contract guard", () => {
  it("names the published route a request reaches, the most specific first", () => {
    expect(operationFor("POST", VOID)?.template).toBe("/api/health/fitness-marks/{mark_id}/void");
    expect(operationFor("POST", "/api/health/events/preview")?.template).toBe("/api/health/events/preview");
    expect(operationFor("POST", "/api/health/events/7/void")?.template).toBe("/api/health/events/{event_id}/void");
    expect(operationFor("GET", "/api/health/fitness-marks")?.template).toBe("/api/health/fitness-marks");
    expect(operationFor("DELETE", "/api/health/fitness-marks")).toBeNull();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F11-WIRE-GUARD
  it("refuses a keyless mark void, as the server does (the round-5 defect)", async () => {
    const keyless = await checkRequest(post(VOID, { reason: "Wrong goat" }));
    expect(keyless.route).toBe("POST /api/health/fitness-marks/{mark_id}/void");
    expect(keyless.problems).toEqual(["header Idempotency-Key: required, missing"]);
    const keyed = await checkRequest(post(VOID, { reason: "Wrong goat" }, { "Idempotency-Key": "void-41-a" }));
    expect(keyed.problems).toEqual([]);
    expect(keyed.idempotencyKey).toBe("void-41-a");
    const empty = await checkRequest(post(VOID, { reason: "Wrong goat" }, { "Idempotency-Key": "" }));
    expect(empty.problems.join(" ")).toMatch(/Idempotency-Key.*shorter than 1/);
    const spaced = await checkRequest(post(VOID, { reason: "Wrong goat" }, { "Idempotency-Key": "a b" }));
    expect(spaced.problems.join(" ")).toMatch(/Idempotency-Key.*does not match/);
  });

  it("refuses a body the strict input model refuses", async () => {
    const mark = "/api/health/fitness-marks";
    expect((await checkRequest(post(mark, { animal_ids: [5], signs: ["FEVER"], temperature_c: 40.4 }))).problems)
      .toEqual([]);
    expect((await checkRequest(post(mark, { animal_ids: [5], signs: ["FEVER"], fever: true }))).problems)
      .toEqual(["body.fever: not a member the route takes (the strict input model refuses it)"]);
    expect((await checkRequest(post(mark, { animal_ids: [5] }))).problems).toEqual(["body.signs: required, missing"]);
    expect((await checkRequest(post(mark, { animal_ids: [5], signs: ["SNEEZE"] }))).problems.join(" "))
      .toMatch(/body\.signs\[0\]: "SNEEZE" is not one of/);
    expect((await checkRequest(post(mark, { animal_ids: [], signs: ["ILL"] }))).problems)
      .toEqual(["body.animal_ids: 0 items, fewer than 1"]);
    expect((await checkRequest(post(mark, { animal_ids: [5], signs: ["ILL"], temperature_c: "40.4" }))).problems.join(" "))
      .toMatch(/body\.temperature_c: "40\.4" matches no allowed shape/);
    expect((await checkRequest(post(mark, { animal_ids: [5], signs: ["ILL"], temperature_c: 29.9 }))).problems.join(" "))
      .toMatch(/temperature_c/);
    expect((await checkRequest(post(VOID, { reason: "" }, { "Idempotency-Key": "k" }))).problems.join(" "))
      .toMatch(/body\.reason: "" is shorter than 1/);
  });

  it("refuses a key on a route that takes none, an unknown kind, a missing farm and a missing body", async () => {
    const exclusions = "/api/health/rounds/91/exclusions";
    const body = { animal_ids: [6], reason: "Vet: too young", exclusion_kind: "NOT_ELIGIBLE" };
    expect((await checkRequest(post(exclusions, body))).problems).toEqual([]);
    expect((await checkRequest(post(exclusions, body, { "Idempotency-Key": "k" }))).problems)
      .toEqual(["header Idempotency-Key: sent, but the route takes none (a retry is not replayed)"]);
    expect((await checkRequest(post(exclusions, { ...body, exclusion_kind: "SICK" }))).problems.join(" "))
      .toMatch(/body\.exclusion_kind: "SICK" is not one of/);
    const farmless = new Request(`${BASE}${exclusions}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    expect((await checkRequest(farmless)).problems).toEqual(["header x-farm-id: required, missing"]);
    const bodiless = new Request(`${BASE}${exclusions}`, { method: "POST", headers: { "X-Farm-Id": "1" } });
    expect((await checkRequest(bodiless)).problems).toEqual(["body: required, missing"]);
    const text = new Request(`${BASE}${exclusions}`, {
      method: "POST", headers: { "X-Farm-Id": "1", "Content-Type": "text/plain" }, body: JSON.stringify(body),
    });
    expect((await checkRequest(text)).problems).toEqual(['header Content-Type: "text/plain" is not application/json']);
  });

  it("checks the query, path and nested shapes the cluster's reads and reviews use", async () => {
    const get = (query: string) =>
      checkRequest(new Request(`${BASE}/api/health/fitness-marks${query}`, { headers: { "X-Farm-Id": "1" } }));
    expect((await get("?animal_id=5&animal_id=6")).problems).toEqual([]);
    expect((await get("")).problems).toEqual(["query animal_id: required, missing"]);
    expect((await get("?animal_id=5,6")).problems.join(" ")).toMatch(/query animal_id\[0\]: expected an integer/);
    expect((await get(`?${Array.from({ length: 251 }, (_, index) => `animal_id=${index + 1}`).join("&")}`)).problems)
      .toEqual(["query animal_id: 251 items, more than 250"]);
    expect((await get("?animal_id=5&goat=6")).problems).toEqual(["query goat: not a parameter the route takes"]);
    const round = await checkRequest(new Request(`${BASE}/api/health/rounds/abc`, { headers: { "X-Farm-Id": "1" } }));
    expect(round.problems.join(" ")).toMatch(/path task_id: expected an integer/);
    const preview = "/api/health/events/preview";
    expect((await checkRequest(post(preview, {
      scope: "bucket", bucket: "BREEDING", task_id: 12, round_component: "FMD", allow_partial: true,
      event_date: "2026-12-20", dosed_on: "2026-12-22",
    }))).problems).toEqual([]);
    expect((await checkRequest(post(preview, {
      scope: "bucket", bucket: "BREEDING", task_id: 12, event_date: "2026-13-01",
    }))).problems.join(" ")).toMatch(/body\.event_date: "2026-13-01" matches no allowed shape/);
    expect((await checkRequest(post(preview, {
      scope: "batch", purchase_batch_id: 9, vaccine: { date: "2026-12-20", product: "Raksha" },
    }))).problems.join(" ")).toMatch(/body\.vaccine\.product: not a member the route takes/);
  });

  it("refuses an unpublished route and a body on a route that takes none", async () => {
    expect((await checkRequest(post("/api/health/fitness-marks/41/undo", {}))).problems)
      .toEqual(["no such operation in shared/openapi.json"]);
    expect(schemaProblems({ type: "integer", minimum: 1 }, 0)).toEqual(["body: 0 is below 1"]);
  });
});
