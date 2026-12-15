/**
 * Service-worker test harness. public/sw.js is a static file with no build-time
 * checking, so the suites EXECUTE it against stubbed browser APIs (Cache Storage,
 * fetch, timers, Web Locks) instead of pinning its source.
 *
 * - loadWorker runs one worker instance and fires its events directly.
 * - createServiceWorkerHost models the browser around it for one origin
 *   (duties-12): the registration's update rule (a script URL or bytes that differ
 *   from the newest worker's install a new worker; the same URL with byte-identical
 *   bytes does not), install, skipWaiting and activation, and the requests of pages
 *   the active worker controls. The worker shell's own registration code runs
 *   against `host.container` in place of navigator.serviceWorker, so a test can
 *   model a deployment the way a tablet meets it: a page of the new build registers
 *   its script URL, or a navigation is answered by the new build.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

export const SW_SOURCE = readFileSync(join(import.meta.dirname, "..", "..", "public", "sw.js"), "utf8");
export const ORIGIN = "https://tablet.local";
/** The worker's Cache Storage name (public/sw.js CACHE). */
export const WORKER_CACHE = "herdly-worker-v4";

type Listener = (event: Record<string, unknown>) => void;
type CacheStore = Map<string, Map<string, Response>>;
export type LockManagerStub = { request: (name: string, work: () => Promise<unknown>) => Promise<unknown> };

export function makeResponse(body = "<html></html>", ok = true): Response {
  return new Response(body, { status: ok ? 200 : 500 });
}

export function cacheKey(input: string | URL | { url?: string }): string {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url ?? String(input);
  return new URL(url, ORIGIN).toString();
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}

export interface WorkerOverrides {
  fetchImpl?: typeof fetch;
  setTimeoutFn?: typeof setTimeout;
  afterCacheAddAll?: (urls: string[]) => Promise<void>;
  cacheStore?: CacheStore;
  locks?: LockManagerStub | null;
  /** The script URL the worker was registered with. Its query string is the
   * build the worker reads (duties-12). Without it the worker runs as one
   * registered at the bare /sw.js, as before duties-12. */
  scriptUrl?: string;
  /** The script's bytes (default: public/sw.js). */
  source?: string;
  /** More globals the worker sees in place of the test realm's, each also a
   * property of `self` (e.g. traps for storage the worker must not touch). */
  globals?: Record<string, unknown>;
}

/** One loaded service-worker instance with instrumented browser APIs. */
export function loadWorker(overrides: WorkerOverrides = {}) {
  const listeners = new Map<string, Listener>();
  const state = {
    skipWaiting: 0,
    claims: 0,
    deletedCaches: [] as string[],
    fetchCalls: [] as string[],
  };
  const globals = overrides.globals ?? {};
  // cache name → url → Response
  const cacheStore = overrides.cacheStore ?? new Map<string, Map<string, Response>>();

  const cachesStub = {
    open: async (name: string) => {
      if (!cacheStore.has(name)) cacheStore.set(name, new Map());
      const bucket = cacheStore.get(name)!;
      return {
        addAll: async (urls: string[]) => {
          for (const url of urls) {
            const response = await fetchStub(url);
            if (!response.ok) throw new TypeError(` precache failed: ${url}`);
            bucket.set(cacheKey(url), response.clone());
          }
          await overrides.afterCacheAddAll?.(urls);
        },
        match: async (url: string | URL | { url?: string }) => bucket.get(cacheKey(url))?.clone(),
        put: async (request: string | URL | { url?: string }, response: Response) => {
          bucket.set(cacheKey(request), response.clone());
        },
        keys: async () => [...bucket.keys()].map((url) => ({ url })),
        delete: async (request: string | URL | { url?: string }) => bucket.delete(cacheKey(request)),
      };
    },
    keys: async () => [...cacheStore.keys()],
    delete: async (name: string) => {
      state.deletedCaches.push(name);
      return cacheStore.delete(name);
    },
    match: async (request: string | URL | { url?: string }) => {
      const url = cacheKey(request);
      for (const bucket of cacheStore.values()) {
        const hit = bucket.get(url);
        if (hit) return hit.clone();
      }
      return undefined;
    },
  };

  const selfStub = {
    addEventListener: (type: string, listener: Listener) => listeners.set(type, listener),
    skipWaiting: () => {
      state.skipWaiting += 1;
    },
    clients: { claim: () => {
      state.claims += 1;
      return Promise.resolve();
    } },
    location: overrides.scriptUrl === undefined ? { origin: ORIGIN } : new URL(overrides.scriptUrl, ORIGIN),
    ...globals,
    navigator: { locks: overrides.locks === null ? undefined : overrides.locks ?? {
      request: async (_name: string, work: () => Promise<unknown>) => work(),
    } },
  };

  const fetchStub: typeof fetch = ((input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : (input as { url?: string }).url ?? String(input);
    state.fetchCalls.push(url);
    return overrides.fetchImpl ? overrides.fetchImpl(input) : Promise.resolve(makeResponse());
  }) as typeof fetch;

  // Shadow self/caches/fetch/setTimeout (and any extra globals); everything
  // else (Promise, URL, Response…) resolves to the real globals, exactly like
  // a real worker.
  const run = new Function(
    "self", "caches", "fetch", "setTimeout", ...Object.keys(globals), overrides.source ?? SW_SOURCE,
  );
  run(selfStub, cachesStub, fetchStub, overrides.setTimeoutFn ?? setTimeout, ...Object.values(globals));

  const fire = (type: string, event: Record<string, unknown> = {}) => {
    const listener = listeners.get(type);
    if (listener === undefined) throw new Error(`no ${type} listener registered`);
    let waitUntilPromise: Promise<unknown> | undefined;
    listener({ ...event, waitUntil: (p: Promise<unknown>) => (waitUntilPromise = p) });
    return waitUntilPromise as Promise<unknown>;
  };

  return { fire, state, cacheStore };
}

type LoadedWorker = ReturnType<typeof loadWorker>;

export interface ServiceWorkerHostOptions {
  /** The network every worker and uncontrolled request sees. */
  fetchImpl: typeof fetch;
  cacheStore?: CacheStore;
  locks?: LockManagerStub | null;
  setTimeoutFn?: typeof setTimeout;
  /** The bytes the server sends for a script URL (default: public/sw.js for any
   * query string, as the static file server ignores it). */
  scriptSource?: (url: string) => string;
  /** Extra globals every worker sees (WorkerOverrides.globals). */
  globals?: Record<string, unknown>;
}

/** The browser around public/sw.js for one origin and one registration at
 * scope "/". Registration jobs run one at a time, as the browser's job queue
 * runs them. A new worker activates as soon as it installs, because sw.js calls
 * skipWaiting; a failed install leaves the current worker active. */
export function createServiceWorkerHost(options: ServiceWorkerHostOptions) {
  const cacheStore = options.cacheStore ?? new Map<string, Map<string, Response>>();
  let active: { worker: LoadedWorker; scriptUrl: string; source: string } | null = null;
  /** Script URLs whose install ran, in order (failed ones included). */
  const installs: string[] = [];
  let jobs: Promise<unknown> = Promise.resolve();
  const lifetimes = new Set<Promise<unknown>>();
  const firstActivation = deferred<void>();

  const track = (lifetime: Promise<unknown> | undefined) => {
    if (lifetime === undefined) return;
    const settled = lifetime.then(() => undefined, () => undefined);
    lifetimes.add(settled);
    void settled.then(() => lifetimes.delete(settled));
  };

  const enqueue = <T>(job: () => Promise<T>): Promise<T> => {
    const result = jobs.then(job);
    jobs = result.then(() => undefined, () => undefined);
    return result;
  };

  /** The service worker Update algorithm, reduced to what sw.js depends on. */
  async function update(scriptUrl: string): Promise<void> {
    const url = new URL(scriptUrl, ORIGIN).href;
    const source = options.scriptSource?.(url) ?? SW_SOURCE;
    if (active !== null && active.scriptUrl === url && active.source === source) return;
    const worker = loadWorker({
      fetchImpl: options.fetchImpl,
      cacheStore,
      locks: options.locks,
      setTimeoutFn: options.setTimeoutFn,
      scriptUrl: url,
      source,
      globals: options.globals,
    });
    installs.push(url);
    await worker.fire("install");
    await worker.fire("activate");
    active = { worker, scriptUrl: url, source };
    firstActivation.resolve();
  }

  const registration = {
    update: () => enqueue(async () => {
      if (active !== null) await update(active.scriptUrl);
      return registration;
    }),
    get active() {
      const current = active;
      if (current === null) return null;
      return {
        scriptURL: current.scriptUrl,
        postMessage: (data: unknown) => track(current.worker.fire("message", { data })),
      };
    },
  };

  /** navigator.serviceWorker as the worker shell uses it. */
  const container = {
    register: (scriptUrl: string) => enqueue(async () => {
      await update(scriptUrl);
      return registration;
    }),
    ready: firstActivation.promise.then(() => registration),
    get controller() {
      return active === null ? null : registration.active;
    },
  };

  /** A request from a page the active worker controls (or the network when
   * no worker is active yet). The worker's background work is tracked for
   * idle(). */
  async function dispatch(path: string, mode: string): Promise<Response> {
    const url = new URL(path, ORIGIN).href;
    if (active === null) return options.fetchImpl(url);
    let answer: Promise<Response> | undefined;
    track(active.worker.fire("fetch", {
      request: { method: "GET", url, mode },
      respondWith: (promise: Promise<Response>) => { answer = promise; },
    }));
    return answer ?? options.fetchImpl(url);
  }

  return {
    container,
    installs,
    cacheStore,
    /** The script URL of the active worker, or null before the first install. */
    activeScriptUrl: () => active?.scriptUrl ?? null,
    register: async (scriptUrl: string) => { await container.register(scriptUrl); },
    /** A top-level navigation, e.g. opening /worker/login. */
    navigate: (path: string) => dispatch(path, "navigate"),
    /** A subresource request, e.g. a lazily loaded chunk. */
    request: (path: string) => dispatch(path, "no-cors"),
    /** Resolves once queued registration jobs and every event lifetime have
     * settled, including follow-up work they started meanwhile (a page's
     * update() after register(), its warm-up message). */
    async idle(): Promise<void> {
      for (;;) {
        const queued = jobs;
        await queued;
        await Promise.all([...lifetimes]);
        await new Promise((resolve) => setTimeout(resolve, 0));
        if (jobs === queued && lifetimes.size === 0) return;
      }
    },
    /** The text of the worker cache's copy of a path, or undefined. */
    cachedText: async (path: string) => cacheStore.get(WORKER_CACHE)?.get(cacheKey(path))?.clone().text(),
  };
}

export type ServiceWorkerHost = ReturnType<typeof createServiceWorkerHost>;

/** The build a page names in its herdly-build meta tag. */
export function pageBuild(html: string | undefined): string | null {
  return html?.match(/<meta name="herdly-build" content="([^"]+)">/)?.[1] ?? null;
}

/**
 * A single-host server that is redeployed in place. Each build serves its own
 * /worker pages (each naming its build and its own route chunk), a manifest, and
 * its own hashed chunks, including a lazily loaded Telugu catalog
 * (`/_next/static/te-<build>.js`) that no page's HTML lists. Another build's
 * chunks are gone after a deployment (404), and offline every request fails.
 */
export function deploymentServer(initialBuild: string) {
  let build = initialBuild;
  let online = true;
  const requests: string[] = [];
  const page = (path: string) =>
    `<meta name="herdly-build" content="${build}"><script src="/_next/static/${build}-${path.split("/").at(-1)}.js"></script>`;
  const fetchImpl = (async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, ORIGIN);
    requests.push(url.pathname);
    if (!online) throw new TypeError("network unavailable");
    if (url.pathname === "/manifest.webmanifest") return new Response('{"name":"Herdly"}', { status: 200 });
    if (url.pathname.startsWith("/worker")) return new Response(page(url.pathname), { status: 200 });
    if (url.pathname.startsWith(`/_next/static/${build}-`) || url.pathname === `/_next/static/te-${build}.js`) {
      return new Response(`chunk ${url.pathname}`, { status: 200 });
    }
    return new Response("not found", { status: 404 });
  }) as typeof fetch;
  return {
    fetch: fetchImpl,
    requests,
    get build() { return build; },
    deploy(next: string) { build = next; online = true; },
    setOnline(value: boolean) { online = value; },
  };
}
