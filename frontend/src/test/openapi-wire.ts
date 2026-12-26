/**
 * Wire-contract guard for tests (herd-round-deferrals-and-spacing,
 * verification round 5). Checks every request the app sends, as the real
 * client wrapper sends it (generated client -> customInstance -> apiFetch ->
 * the idempotency transport -> fetch), against the operation the server
 * publishes in shared/openapi.json: its path, query and header parameters
 * (an Idempotency-Key the route requires, and none it does not take) and
 * its JSON body (required members, no member the strict input model
 * refuses, types, enums and bounds).
 *
 * The round-5 defect it is for: the Not-fit panel's Void called a route
 * that refuses a request with no Idempotency-Key, the app never sent one,
 * and every test passed because its MSW handler never looked. Handlers answer
 * what a test needs; this guard says whether the server would have taken the
 * request at all. The JSON-Schema subset is the one pydantic publishes for
 * the request models ($ref, anyOf, type, enum, format date/date-time,
 * properties/required/additionalProperties, items, length, count and
 * numeric bounds, pattern). Cross-field rules a model validator enforces
 * (dosed_on needs event_date, ...) are not in the spec; the cluster's
 * behaviour tests pin those.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { server } from "@/test/msw-server";

export interface JsonSchema {
  $ref?: string;
  anyOf?: JsonSchema[];
  type?: string;
  enum?: unknown[];
  format?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  additionalProperties?: boolean | JsonSchema;
  items?: JsonSchema;
  minItems?: number;
  maxItems?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
}

interface Parameter {
  name: string;
  in: "path" | "query" | "header" | "cookie";
  required?: boolean;
  schema: JsonSchema;
}

interface Operation {
  parameters?: Parameter[];
  requestBody?: { required?: boolean; content: Record<string, { schema: JsonSchema }> };
}

interface Spec {
  paths: Record<string, Record<string, Operation | unknown>>;
  components: { schemas: Record<string, JsonSchema> };
}

/** The contract the server publishes (backend/scripts/export_openapi.py;
 *  tests/test_contract_drift.py keeps it byte-equal to the live app). */
export const SPEC: Spec = JSON.parse(
  readFileSync(join(import.meta.dirname, "..", "..", "..", "shared", "openapi.json"), "utf-8"),
) as Spec;

const METHODS = new Set(["get", "post", "put", "patch", "delete"]);

interface Template {
  template: string;
  method: string;
  pattern: RegExp;
  names: string[];
  staticSegments: number;
  operation: Operation;
}

const TEMPLATES: Template[] = Object.entries(SPEC.paths).flatMap(([template, methods]) =>
  Object.entries(methods)
    .filter(([method]) => METHODS.has(method))
    .map(([method, operation]) => {
      const names: string[] = [];
      const source = template
        .split("/")
        .map((segment) => {
          const param = /^\{([^}]+)\}$/.exec(segment);
          if (param) {
            names.push(param[1]!);
            return "([^/]+)";
          }
          return segment.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        })
        .join("/");
      return {
        template,
        method,
        pattern: new RegExp(`^${source}$`),
        names,
        staticSegments: template.split("/").filter((segment) => segment && !segment.startsWith("{")).length,
        operation: operation as Operation,
      };
    }),
);

/** The published operation a request reaches, most specific template first
 *  (/api/health/events/preview before /api/health/events/{event_id}). */
export function operationFor(
  method: string,
  pathname: string,
): { template: string; operation: Operation; pathParams: Record<string, string> } | null {
  const candidates = TEMPLATES.filter(
    (item) => item.method === method.toLowerCase() && item.pattern.test(pathname),
  ).sort((a, b) => b.staticSegments - a.staticSegments);
  const found = candidates[0];
  if (!found) return null;
  const values = found.pattern.exec(pathname)!.slice(1);
  return {
    template: found.template,
    operation: found.operation,
    pathParams: Object.fromEntries(found.names.map((name, index) => [name, decodeURIComponent(values[index]!)])),
  };
}

function resolve(schema: JsonSchema): JsonSchema {
  let current = schema;
  const seen = new Set<string>();
  while (current.$ref) {
    const name = current.$ref.split("/").at(-1)!;
    if (seen.has(name)) throw new Error(`circular $ref ${name}`);
    seen.add(name);
    const next = SPEC.components.schemas[name];
    if (!next) throw new Error(`dangling $ref ${current.$ref}`);
    current = next;
  }
  return current;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const ISO_DATE_TIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;

function validDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function numberBounds(schema: JsonSchema, value: number, at: string): string[] {
  const problems: string[] = [];
  if (schema.minimum !== undefined && value < schema.minimum) problems.push(`${at}: ${value} is below ${schema.minimum}`);
  if (schema.maximum !== undefined && value > schema.maximum) problems.push(`${at}: ${value} is above ${schema.maximum}`);
  if (schema.exclusiveMinimum !== undefined && value <= schema.exclusiveMinimum) {
    problems.push(`${at}: ${value} is not above ${schema.exclusiveMinimum}`);
  }
  if (schema.exclusiveMaximum !== undefined && value >= schema.exclusiveMaximum) {
    problems.push(`${at}: ${value} is not below ${schema.exclusiveMaximum}`);
  }
  return problems;
}

/** Why ``value`` breaks ``schema`` (empty: it conforms). */
export function schemaProblems(schema: JsonSchema, value: unknown, at = "body"): string[] {
  const resolved = resolve(schema);
  if (resolved.anyOf) {
    const branches = resolved.anyOf.map((branch) => schemaProblems(branch, value, at));
    if (branches.some((problems) => problems.length === 0)) return [];
    return [`${at}: ${JSON.stringify(value)} matches no allowed shape (${branches.map((problems) => problems[0]).join("; ")})`];
  }
  if (resolved.enum && !resolved.enum.some((allowed) => allowed === value)) {
    return [`${at}: ${JSON.stringify(value)} is not one of ${JSON.stringify(resolved.enum)}`];
  }
  switch (resolved.type) {
    case undefined:
      return [];
    case "null":
      return value === null ? [] : [`${at}: expected null, got ${JSON.stringify(value)}`];
    case "boolean":
      return typeof value === "boolean" ? [] : [`${at}: expected a boolean, got ${JSON.stringify(value)}`];
    case "integer":
      if (typeof value !== "number" || !Number.isInteger(value)) {
        return [`${at}: expected an integer, got ${JSON.stringify(value)}`];
      }
      return numberBounds(resolved, value, at);
    case "number":
      if (typeof value !== "number" || !Number.isFinite(value)) {
        return [`${at}: expected a number, got ${JSON.stringify(value)}`];
      }
      return numberBounds(resolved, value, at);
    case "string": {
      if (typeof value !== "string") return [`${at}: expected a string, got ${JSON.stringify(value)}`];
      const problems: string[] = [];
      const length = [...value].length;
      if (resolved.minLength !== undefined && length < resolved.minLength) {
        problems.push(`${at}: ${JSON.stringify(value)} is shorter than ${resolved.minLength}`);
      }
      if (resolved.maxLength !== undefined && length > resolved.maxLength) {
        problems.push(`${at}: a string of ${length} characters is longer than ${resolved.maxLength}`);
      }
      if (resolved.pattern !== undefined && !new RegExp(resolved.pattern, "u").test(value)) {
        problems.push(`${at}: ${JSON.stringify(value)} does not match ${resolved.pattern}`);
      }
      if (resolved.format === "date" && !validDate(value)) problems.push(`${at}: ${JSON.stringify(value)} is not a date`);
      if (resolved.format === "date-time" && (!ISO_DATE_TIME.test(value) || Number.isNaN(Date.parse(value)))) {
        problems.push(`${at}: ${JSON.stringify(value)} is not a date-time`);
      }
      return problems;
    }
    case "array": {
      if (!Array.isArray(value)) return [`${at}: expected an array, got ${JSON.stringify(value)}`];
      const problems: string[] = [];
      if (resolved.minItems !== undefined && value.length < resolved.minItems) {
        problems.push(`${at}: ${value.length} items, fewer than ${resolved.minItems}`);
      }
      if (resolved.maxItems !== undefined && value.length > resolved.maxItems) {
        problems.push(`${at}: ${value.length} items, more than ${resolved.maxItems}`);
      }
      if (resolved.items) {
        value.forEach((item, index) => problems.push(...schemaProblems(resolved.items!, item, `${at}[${index}]`)));
      }
      return problems;
    }
    case "object": {
      if (typeof value !== "object" || value === null || Array.isArray(value)) {
        return [`${at}: expected an object, got ${JSON.stringify(value)}`];
      }
      const record = value as Record<string, unknown>;
      const properties = resolved.properties ?? {};
      const problems: string[] = [];
      for (const name of resolved.required ?? []) {
        if (!(name in record)) problems.push(`${at}.${name}: required, missing`);
      }
      for (const [name, member] of Object.entries(record)) {
        const declared = properties[name];
        if (declared) {
          problems.push(...schemaProblems(declared, member, `${at}.${name}`));
        } else if (resolved.additionalProperties === false) {
          problems.push(`${at}.${name}: not a member the route takes (the strict input model refuses it)`);
        } else if (typeof resolved.additionalProperties === "object") {
          problems.push(...schemaProblems(resolved.additionalProperties, member, `${at}.${name}`));
        }
      }
      return problems;
    }
    default:
      return [`${at}: the guard does not know the schema type ${resolved.type}`];
  }
}

/** A query or path value as the server would parse it for its schema. */
function parsedScalar(schema: JsonSchema, raw: string): unknown {
  const resolved = resolve(schema);
  const types = resolved.anyOf ? resolved.anyOf.map((branch) => resolve(branch).type) : [resolved.type];
  if ((types.includes("integer") || types.includes("number")) && /^-?\d+(\.\d+)?$/.test(raw)) return Number(raw);
  if (types.includes("boolean") && (raw === "true" || raw === "false")) return raw === "true";
  return raw;
}

export interface WireRecord {
  /** "POST /api/health/fitness-marks/{mark_id}/void"; an unpublished route
   *  is "POST <its path>" with a problem saying so. */
  route: string;
  url: string;
  idempotencyKey: string | null;
  body: unknown;
  problems: string[];
}

/** Every reason the server would refuse ``request`` before its own logic
 *  (or would silently ignore what the client relies on). */
export async function checkRequest(request: Request): Promise<WireRecord> {
  const url = new URL(request.url);
  const method = request.method.toUpperCase();
  const raw = request.method === "GET" || request.method === "HEAD" ? "" : await request.text();
  let body: unknown = undefined;
  const problems: string[] = [];
  if (raw !== "") {
    try {
      body = JSON.parse(raw);
    } catch {
      problems.push("body: not JSON");
    }
  }
  const found = operationFor(method, url.pathname);
  const key = request.headers.get("Idempotency-Key");
  if (found === null) {
    return { route: `${method} ${url.pathname}`, url: url.href, idempotencyKey: key, body, problems: ["no such operation in shared/openapi.json"] };
  }
  const { operation, pathParams } = found;
  const parameters = operation.parameters ?? [];
  for (const parameter of parameters.filter((item) => item.in === "path")) {
    const value = pathParams[parameter.name];
    if (value === undefined) {
      problems.push(`path ${parameter.name}: missing`);
      continue;
    }
    problems.push(...schemaProblems(parameter.schema, parsedScalar(parameter.schema, value), `path ${parameter.name}`));
  }
  const queryNames = new Set(parameters.filter((item) => item.in === "query").map((item) => item.name));
  for (const name of new Set(url.searchParams.keys())) {
    if (!queryNames.has(name)) problems.push(`query ${name}: not a parameter the route takes`);
  }
  for (const parameter of parameters.filter((item) => item.in === "query")) {
    const values = url.searchParams.getAll(parameter.name);
    if (values.length === 0) {
      if (parameter.required) problems.push(`query ${parameter.name}: required, missing`);
      continue;
    }
    const schema = resolve(parameter.schema);
    if (schema.type === "array") {
      const items = schema.items ?? {};
      problems.push(...schemaProblems(schema, values.map((value) => parsedScalar(items, value)), `query ${parameter.name}`));
    } else if (values.length > 1) {
      problems.push(`query ${parameter.name}: sent ${values.length} times, the route reads one`);
    } else {
      problems.push(...schemaProblems(parameter.schema, parsedScalar(parameter.schema, values[0]!), `query ${parameter.name}`));
    }
  }
  const headers = parameters.filter((item) => item.in === "header");
  for (const parameter of headers) {
    const value = request.headers.get(parameter.name);
    if (value === null) {
      if (parameter.required) problems.push(`header ${parameter.name}: required, missing`);
      continue;
    }
    problems.push(...schemaProblems(parameter.schema, value, `header ${parameter.name}`));
  }
  if (key !== null && !headers.some((item) => item.name.toLowerCase() === "idempotency-key")) {
    // The server ignores a header it does not declare: a client that sends
    // one believes a retry is replayed when the route will judge it again.
    problems.push("header Idempotency-Key: sent, but the route takes none (a retry is not replayed)");
  }
  const declared = operation.requestBody;
  if (declared === undefined) {
    if (raw !== "") problems.push("body: sent, but the route takes none");
  } else if (raw === "") {
    if (declared.required) problems.push("body: required, missing");
  } else {
    const json = declared.content["application/json"];
    const contentType = request.headers.get("Content-Type") ?? "";
    if (!json) {
      problems.push(`body: the route takes ${Object.keys(declared.content).join(", ")}, not JSON`);
    } else {
      if (!contentType.toLowerCase().startsWith("application/json")) {
        problems.push(`header Content-Type: ${JSON.stringify(contentType)} is not application/json`);
      }
      if (body !== undefined) problems.push(...schemaProblems(json.schema, body));
    }
  }
  return { route: `${method} ${found.template}`, url: url.href, idempotencyKey: key, body, problems };
}

export interface WireWatch {
  /** Every /api/ request seen so far, checked. */
  records(): Promise<WireRecord[]>;
  /** The checked requests to one published route ("POST /api/..."). */
  to(route: string): Promise<WireRecord[]>;
  stop(): void;
}

/** Check every /api/ request the app sends from now on (MSW's request:start,
 *  so it sees the request whichever handler answers it). */
export function watchWire(): WireWatch {
  const pending: Promise<WireRecord>[] = [];
  const listener = ({ request }: { request: Request }) => {
    if (!new URL(request.url).pathname.startsWith("/api/")) return;
    pending.push(checkRequest(request.clone()));
  };
  server.events.on("request:start", listener);
  return {
    records: () => Promise.all(pending),
    to: async (route) => (await Promise.all(pending)).filter((record) => record.route === route),
    stop: () => server.events.removeListener("request:start", listener),
  };
}
