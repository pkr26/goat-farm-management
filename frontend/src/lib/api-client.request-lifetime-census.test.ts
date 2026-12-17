/**
 * security-12 repair: a request's time limit starts when the request may go.
 *
 * A timed abort signal built before a request queues on the auth-cookie lock
 * spends its budget waiting there. logoutCurrentSession's 15 s, built at the
 * tap, ran out behind a slow refresh (which may hold the lock 20-30 s) and the
 * sign-out was never sent. So the app builds timed signals only where the
 * request is about to leave: rawFetch's execute(), which runs after the lock
 * is granted and takes its lifetime from requestLifetimeMs; the cookie-only
 * revocation, inside its lock callback; and requests that take no lock. A
 * caller's own signal is cancellation only.
 *
 * This census pins every site: each composeRequestSignal(…) and
 * AbortSignal.timeout(…) call in the app's source under src/ (tests, type
 * declarations and src/test left out), keyed by its file and the chain of
 * scopes around it. A scope is named as follows: a function or method
 * declaration by its name; an arrow function or function expression by the
 * variable or property it is assigned to, or as "callee(…)" when it is passed
 * straight to a call; anything else as "<callback>". A new site, or one moved
 * out of the lock callback or out of execute(), changes the list: check it
 * against the rule above before adding it.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import ts from "typescript";
import { expect, it } from "vitest";

const SRC = join(import.meta.dirname, "..");
const FRONTEND = join(SRC, "..");

/** Every allowed site, with why its timer may start where it does. */
const ALLOWED_SITES: ReadonlyArray<readonly [site: string, reason: string]> = [
  [
    "src/lib/api-client.ts › composeRequestSignal › AbortSignal.timeout",
    "the helper itself, on browsers with AbortSignal.any: it times from where it is called",
  ],
  [
    "src/lib/api-client.ts › composeRequestSignal › AbortSignal.timeout",
    "the helper itself, without AbortSignal.any and with no caller signal",
  ],
  [
    "src/lib/api-client.ts › rawFetch › execute › composeRequestSignal",
    "every apiFetch request: execute() runs after a cookie route's lock is granted",
  ],
  [
    "src/lib/api-client.ts › performCookieOnlyRevocation › withAuthCookieLock(…) › composeRequestSignal",
    "the cookie-only revocation: built inside its lock callback",
  ],
  [
    "src/lib/api-client.ts › revokeTabletSetupSession › composeRequestSignal",
    "POST /api/auth/logout-session sends no cookie and takes no lock",
  ],
  [
    "src/components/screening-check-dialog.tsx › DiseaseCheckDialog › uploadPendingPhoto › composeRequestSignal",
    "a photo upload to the storage URL the API handed out: no auth-cookie lock",
  ],
];

function sourceFiles(dir: string): string[] {
  const files: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (path !== join(SRC, "test")) files.push(...sourceFiles(path));
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) && !name.endsWith(".d.ts")) {
      files.push(path);
    }
  }
  return files;
}

function scopeName(node: ts.Node, file: ts.SourceFile): string | null {
  if (ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node)) {
    return node.name ? node.name.getText(file) : "<anonymous>";
  }
  if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) {
    const parent = node.parent;
    if (ts.isVariableDeclaration(parent) || ts.isPropertyAssignment(parent)) {
      return parent.name.getText(file);
    }
    if (ts.isCallExpression(parent)) return `${parent.expression.getText(file)}(…)`;
    return "<callback>";
  }
  return null;
}

function scopeChain(node: ts.Node, file: ts.SourceFile): string[] {
  const names: string[] = [];
  for (let current = node.parent; current !== undefined; current = current.parent) {
    const name = scopeName(current, file);
    if (name !== null) names.unshift(name);
  }
  return names.length > 0 ? names : ["<module>"];
}

function timedSignalSites(): string[] {
  const sites: string[] = [];
  for (const path of sourceFiles(SRC)) {
    const text = readFileSync(path, "utf8");
    if (!text.includes("composeRequestSignal") && !text.includes("AbortSignal.timeout")) continue;
    const file = ts.createSourceFile(
      path,
      text,
      ts.ScriptTarget.Latest,
      true,
      path.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );
    const visit = (node: ts.Node): void => {
      if (ts.isCallExpression(node)) {
        const callee = node.expression.getText(file);
        if (callee === "composeRequestSignal" || callee === "AbortSignal.timeout") {
          sites.push([relative(FRONTEND, path), ...scopeChain(node, file), callee].join(" › "));
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(file);
  }
  return sites.sort();
}

it("builds timed request signals only where the request is about to leave", () => {
  expect(timedSignalSites()).toEqual(ALLOWED_SITES.map(([site]) => site).sort());
});
