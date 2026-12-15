/**
 * ADVERSARIAL AUDIT — service-worker update safety. public/sw.js is a static file
 * with zero build-time checking: a regression here wedges every field tablet at
 * once. Source-substring pins once guarded these invariants and a one-parenthesis
 * rewrite of the activate handler slipped past them — so this suite EXECUTES the
 * worker against stubbed browser APIs (src/test/service-worker-host.ts) and asserts
 * the observable behavior.
 *
 * How a deployment reaches a tablet (duties-12): sw.js's bytes do not change between
 * builds, and the browser installs a new worker only for a new script URL or new
 * bytes. With one constant script URL every cached page outside the one being
 * navigated stayed at its install-time build, whatever the cache name. The worker
 * shell therefore registers /sw.js?build=<build id>: each deployment's first page
 * installs a new worker, and install re-caches every shell. As a second safeguard,
 * a navigation answered live by another deployment's /worker page refreshes the
 * other /worker pages. These suites model a deployment in exactly those two ways,
 * never as a free `install` event on the running worker.
 *
 * Invariants: H1 the shell is network-first with a bounded wait, and a wedged
 * connection falls back to the cached shell instead of blanking it; H1 a failed
 * precache fails the install, never activating a worker with no cached shell; W7
 * activate deletes obsolete caches while retaining legacy immutable assets for open
 * pre-locking documents, and claims open clients (the exact step the paren
 * regression broke); W7 client-navigation RSC requests (?_rsc=…) are never
 * intercepted; /api stays network-only: no cache read, no cache write.
 */

import { describe, expect, it } from "vitest";

import {
  cacheKey,
  createServiceWorkerHost,
  deferred,
  deploymentServer,
  loadWorker,
  makeResponse,
  ORIGIN,
  pageBuild,
  SW_SOURCE,
} from "@/test/service-worker-host";

describe("service worker update safety (executed)", () => {
  it("versions its cache name so an update can retire stale entries", () => {
    expect(SW_SOURCE).toMatch(/const CACHE = "herdly-worker-v\d+"/);
  });

  it("installs by precaching the shell and skipWaiting on success", async () => {
    const worker = loadWorker();
    await worker.fire("install");
    expect(worker.state.skipWaiting).toBe(1);
    expect(worker.cacheStore.get("herdly-worker-v4")?.has(`${ORIGIN}/worker`)).toBe(true);
  });

  it("consumes streamed shell bodies before waiting for the remaining install response", async () => {
    const manifest = deferred<Response>();
    const drained = new Set<string>();
    const worker = loadWorker({
      fetchImpl: (async (input) => {
        const path = String(input);
        if (path === "/manifest.webmanifest") return manifest.promise;
        const response = makeResponse(path.startsWith("/worker")
          ? '<script src="/_next/static/cold-install.js"></script>' : "asset");
        if (path.startsWith("/worker")) {
          const clone = response.clone.bind(response);
          response.clone = () => {
            const copy = clone();
            const text = copy.text.bind(copy);
            copy.text = async () => {
              const body = await text();
              drained.add(path);
              // Model a cold browser fetch pipeline whose fourth response
              // cannot arrive until the preceding streamed bodies drain.
              if (drained.size === 3) manifest.resolve(makeResponse('{"name":"Herdly"}'));
              return body;
            };
            return copy;
          };
        }
        return response;
      }) as typeof fetch,
    });
    const installation = worker.fire("install");
    await expect.poll(() => worker.state.skipWaiting, { timeout: 1000 }).toBe(1);
    await installation;
    expect([...drained].sort()).toEqual(["/worker", "/worker/login", "/worker/offline"].sort());
    const cached = worker.cacheStore.get("herdly-worker-v4")!;
    expect(cached.has(`${ORIGIN}/manifest.webmanifest`)).toBe(true);
    expect(cached.has(`${ORIGIN}/_next/static/cold-install.js`)).toBe(true);
    expect(cached.has(`${ORIGIN}/worker/offline`)).toBe(true);
  });

  it("fails the install when the precache fails (never activates a shell-less worker)", async () => {
    const worker = loadWorker({
      fetchImpl: (() => Promise.resolve(new Response("gateway down", { status: 502 }))) as unknown as typeof fetch,
    });
    await expect(worker.fire("install")).rejects.toBeTruthy();
    expect(worker.state.skipWaiting).toBe(0);
  });

  it("warms unvisited offline-route scripts and styles before activating", async () => {
    const worker = loadWorker({
      fetchImpl: (async (input) => {
        const path = String(input);
        return makeResponse(path.startsWith("/worker")
          ? '<script src="/_next/static/offline.js"></script><link href="/_next/static/offline.css" rel="stylesheet"><script src="https://other.test/_next/static/foreign.js"></script>'
          : "asset");
      }) as typeof fetch,
    });
    await worker.fire("install");
    const cached = worker.cacheStore.get("herdly-worker-v4")!;
    expect(cached.has(`${ORIGIN}/worker/offline`)).toBe(true);
    expect(cached.has(`${ORIGIN}/_next/static/offline.js`)).toBe(true);
    expect(cached.has(`${ORIGIN}/_next/static/offline.css`)).toBe(true);
    expect(cached.has("https://other.test/_next/static/foreign.js")).toBe(false);
    expect(worker.state.skipWaiting).toBe(1);
  });

  it("does not activate when an offline-route chunk fails to cache", async () => {
    const worker = loadWorker({
      fetchImpl: (async (input) => String(input).includes("/_next/static/")
        ? makeResponse("missing", false)
        : makeResponse('<script src="/_next/static/offline.js"></script>')) as typeof fetch,
    });
    const previousShell = '<script src="/_next/static/previous.js"></script>';
    worker.cacheStore.set("herdly-worker-v4", new Map([
      [`${ORIGIN}/worker`, makeResponse(previousShell)],
      [`${ORIGIN}/worker/login`, makeResponse(previousShell)],
      [`${ORIGIN}/worker/offline`, makeResponse(previousShell)],
      [`${ORIGIN}/_next/static/previous.js`, makeResponse("previous working build")],
    ]));
    await expect(worker.fire("install")).rejects.toThrow();
    expect(worker.state.skipWaiting).toBe(0);
    // The failed candidate uses the same named cache as the active worker.
    // Staging must not replace its working HTML with missing dependencies.
    const cached = worker.cacheStore.get("herdly-worker-v4")!;
    for (const path of ["/worker", "/worker/login", "/worker/offline"]) {
      expect(await cached.get(`${ORIGIN}${path}`)!.clone().text()).toBe(previousShell);
    }
    expect(await cached.get(`${ORIGIN}/_next/static/previous.js`)!.clone().text()).toBe("previous working build");
  });

  it("retains only the current and previous shell asset generations", async () => {
    let generation = 1;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => {
        const path = String(input);
        return makeResponse(path.startsWith("/worker")
          ? `<script src="/_next/static/build-${generation}.js"></script>`
          : `generation ${generation}`);
      }) as typeof fetch,
    });

    // Each deployment reaches the tablet as its own script URL (duties-12).
    await host.register("/sw.js?build=1");
    generation = 2;
    await host.register("/sw.js?build=2");
    generation = 3;
    await host.register("/sw.js?build=3");
    expect(host.installs).toHaveLength(3);

    const cached = host.cacheStore.get("herdly-worker-v4")!;
    expect(cached.has(`${ORIGIN}/_next/static/build-1.js`)).toBe(false);
    expect(cached.has(`${ORIGIN}/_next/static/build-2.js`)).toBe(true);
    expect(cached.has(`${ORIGIN}/_next/static/build-3.js`)).toBe(true);
    const state = await cached.get(`${ORIGIN}/__herdly_worker_asset_state_v1__`)!.clone().json();
    expect(state).toEqual({
      build: `legacy:${ORIGIN}/_next/static/build-3.js`,
      current: [`${ORIGIN}/_next/static/build-3.js`],
      previous: [`${ORIGIN}/_next/static/build-2.js`],
    });
  });

  it("activate retires obsolete caches, retains pre-locking assets, and claims open clients", async () => {
    const worker = loadWorker();
    worker.cacheStore.set("herdly-worker-v1", new Map());
    worker.cacheStore.set("herdly-worker-v3", new Map());
    worker.cacheStore.set("herdly-worker-v4", new Map());
    worker.cacheStore.set("stale-extra", new Map());
    // The 2026-09-29 regression chained .map off Promise.all's result — a
    // TypeError on every activation, so this await throws on the broken
    // handler. Execution pins the real behavior.
    await worker.fire("activate");
    expect(worker.state.deletedCaches.sort()).toEqual(["herdly-worker-v1", "stale-extra"]);
    expect(worker.cacheStore.has("herdly-worker-v3")).toBe(true);
    expect(worker.state.claims).toBe(1);
  });

  it("keeps /api network-only — respondWith gets the raw fetch, caches untouched", async () => {
    let respondArgument: unknown;
    const worker = loadWorker();
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/api/tasks` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    expect(worker.state.fetchCalls).toEqual([`${ORIGIN}/api/tasks`]);
    await expect(respondArgument).resolves.toBeInstanceOf(Response);
  });

  it("serves hashed static assets cache-first without touching the network", async () => {
    const worker = loadWorker();
    const bucket = new Map([[`${ORIGIN}/_next/static/chunk-abc.js`, makeResponse("cached chunk")]]);
    worker.cacheStore.set("herdly-worker-v4", bucket);
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/_next/static/chunk-abc.js` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    expect(worker.state.fetchCalls).toEqual([]);
    const response = (await respondArgument) as Response;
    expect(await response.text()).toBe("cached chunk");
  });

  it("serves the shell network-first and caches the fresh copy", async () => {
    const worker = loadWorker({ fetchImpl: (() => Promise.resolve(makeResponse("<fresh shell>"))) as unknown as typeof fetch });
    let respondArgument: unknown;
    const lifetime = worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(worker.state.fetchCalls).toEqual([`${ORIGIN}/worker`]);
    expect(await response.text()).toBe("<fresh shell>");
    // The fresh copy lands in the cache for the next offline open.
    await lifetime;
    expect(worker.cacheStore.get("herdly-worker-v4")?.has(`${ORIGIN}/worker`)).toBe(true);
  });

  it("never prunes a newer shell's staged assets during an overlapping older navigation", async () => {
    const staged = deferred<void>();
    const release = deferred<void>();
    let updating = false;
    const shell = (build: string) => makeResponse(`<meta name="herdly-build" content="${build}"><script src="/_next/static/${build}.js"></script>`);
    const worker = loadWorker({
      fetchImpl: (async (input) => {
        const path = new URL(typeof input === "string" ? input : (input as Request).url, ORIGIN).pathname;
        return path.startsWith("/_next/static/") ? makeResponse("immutable chunk") :
          shell(updating && path === "/worker" ? "new" : "old");
      }) as typeof fetch,
      afterCacheAddAll: async (urls) => {
        if (updating && urls.some((url) => url.endsWith("/new.js"))) {
          staged.resolve();
          await release.promise;
        }
      },
    });
    await worker.fire("install");
    updating = true;
    const newer = worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` }, respondWith: () => {},
    });
    await staged.promise;
    const older = worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker/login` }, respondWith: () => {},
    });
    // The previous implementation allowed the older publication to finish
    // while the new precache was staged, deleting the new chunk. The fixed
    // implementation queues it until the complete new shell is published.
    await new Promise((resolve) => setTimeout(resolve, 25));
    release.resolve();
    await Promise.all([newer, older]);
    const cached = worker.cacheStore.get("herdly-worker-v4")!;
    expect(await cached.get(`${ORIGIN}/worker`)!.clone().text()).toContain('content="new"');
    expect(cached.has(`${ORIGIN}/_next/static/new.js`)).toBe(true);
  });

  it.each([true, false])("preserves staged install assets across worker instances (Web Locks available: %s)", async (sharedLockAvailable) => {
    const cacheStore = new Map<string, Map<string, Response>>();
    const staged = deferred<void>();
    const release = deferred<void>();
    let lockWork: Promise<unknown> = Promise.resolve();
    const locks = sharedLockAvailable ? {request: (_name: string, work: () => Promise<unknown>) => {
      const result = lockWork.then(work);
      lockWork = result.catch(() => {});
      return result;
    }} : null;
    const shell = (build: string) => makeResponse(`<meta name="herdly-build" content="${build}"><script src="/_next/static/${build}.js"></script>`);
    // One server, redeployed while the old worker still answers a navigation:
    // that answer left the server before the deployment (old), but anything
    // the old worker fetches afterwards (duties-12 refreshes the other pages
    // of a live answer) reaches the new build.
    let serverBuild = "old";
    const active = loadWorker({cacheStore, locks, fetchImpl: (async (input) => shell(
      cacheKey(input as string | { url?: string }) === `${ORIGIN}/worker/login` ? "old" : serverBuild)) as typeof fetch});
    await active.fire("install");
    serverBuild = "new";
    const candidate = loadWorker({
      cacheStore, locks, fetchImpl: (async () => shell("new")) as typeof fetch,
      afterCacheAddAll: async () => { staged.resolve(); await release.promise; },
    });
    const install = candidate.fire("install");
    await staged.promise;
    const navigation = active.fire("fetch", {
      request: {method: "GET", url: `${ORIGIN}/worker/login`}, respondWith: () => {},
    });
    await new Promise((resolve) => setTimeout(resolve, 25));
    release.resolve();
    await Promise.all([install, navigation]);
    const cached = cacheStore.get("herdly-worker-v4")!;
    expect(await cached.get(`${ORIGIN}/worker`)!.clone().text()).toContain('content="new"');
    expect(cached.has(`${ORIGIN}/_next/static/new.js`)).toBe(true);
  });

  it("falls back to the cached shell when the network fails outright", async () => {
    const worker = loadWorker({
      fetchImpl: (() => Promise.reject(new TypeError("offline"))) as unknown as typeof fetch,
    });
    worker.cacheStore.set("herdly-worker-v4", new Map([[`${ORIGIN}/worker`, makeResponse("<cached shell>")]]));
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(await response.text()).toBe("<cached shell>");
  });

  it("uses only the current complete shell while legacy immutable assets remain available", async () => {
    const worker = loadWorker({fetchImpl: (async () => {throw new TypeError("offline");}) as typeof fetch});
    worker.cacheStore.set("herdly-worker-v3", new Map([
      [`${ORIGIN}/worker`, makeResponse("obsolete document")],
      [`${ORIGIN}/_next/static/legacy-lazy.js`, makeResponse("legacy lazy chunk")],
    ]));
    worker.cacheStore.set("herdly-worker-v4", new Map([[`${ORIGIN}/worker`, makeResponse("current complete document")]]));
    await worker.fire("activate");
    let shell: unknown;
    worker.fire("fetch", {request: {method: "GET", url: `${ORIGIN}/worker`}, respondWith: (value: unknown) => {shell = value;}});
    expect(await (await shell as Response).text()).toBe("current complete document");
    let asset: unknown;
    worker.fire("fetch", {request: {method: "GET", url: `${ORIGIN}/_next/static/legacy-lazy.js`}, respondWith: (value: unknown) => {asset = value;}});
    expect(await (await asset as Response).text()).toBe("legacy lazy chunk");
  });

  it("prefers a complete cached shell over a fast non-OK network response", async () => {
    const worker = loadWorker({
      fetchImpl: (() => Promise.resolve(new Response("upstream unavailable", { status: 503 }))) as unknown as typeof fetch,
    });
    worker.cacheStore.set("herdly-worker-v4", new Map([[`${ORIGIN}/worker`, makeResponse("<cached shell>")]]));
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("<cached shell>");
  });

  it("preserves a non-OK network response when no cached shell exists", async () => {
    const worker = loadWorker({
      fetchImpl: (() => Promise.resolve(new Response("upstream unavailable", { status: 503 }))) as unknown as typeof fetch,
    });
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(response.status).toBe(503);
    expect(await response.text()).toBe("upstream unavailable");
  });

  it("falls back to the cached shell when the connection wedges (bounded wait)", async () => {
    // A fetch that never settles; the timeout arm fires immediately.
    const worker = loadWorker({
      fetchImpl: (() => new Promise<Response>(() => {})) as unknown as typeof fetch,
      setTimeoutFn: ((callback: () => void) => {
        callback();
        return 0;
      }) as unknown as typeof setTimeout,
    });
    worker.cacheStore.set("herdly-worker-v4", new Map([[`${ORIGIN}/worker`, makeResponse("<cached shell>")]]));
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(await response.text()).toBe("<cached shell>");
  });

  it("keeps a late deploy refresh alive and publishes its HTML only after its chunks cache", async () => {
    const shell = deferred<Response>();
    const chunk = deferred<Response>();
    let offline = false;
    const previousShell = '<script src="/_next/static/previous.js"></script>';
    const newShell = '<script src="/_next/static/new-deploy.js"></script>';
    const worker = loadWorker({
      fetchImpl: (async (input) => {
        if (offline) throw new TypeError("offline");
        return cacheKey(input as string | URL | { url?: string }).endsWith("/_next/static/new-deploy.js")
          ? chunk.promise : shell.promise;
      }) as typeof fetch,
      setTimeoutFn: ((callback: () => void) => { callback(); return 0; }) as unknown as typeof setTimeout,
    });
    const cached = new Map([
      [`${ORIGIN}/worker/offline`, makeResponse(previousShell)],
      [`${ORIGIN}/_next/static/previous.js`, makeResponse("previous build")],
    ]);
    worker.cacheStore.set("herdly-worker-v4", cached);
    let navigation!: Promise<Response>;
    const lifetime = worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker/offline` },
      respondWith: (promise: Promise<Response>) => { navigation = promise; },
    });
    expect(await (await navigation).text()).toBe(previousShell);
    expect(lifetime).toBeInstanceOf(Promise);
    shell.resolve(makeResponse(newShell));
    await expect.poll(() => worker.state.fetchCalls).toContain(`${ORIGIN}/_next/static/new-deploy.js`);
    expect(await cached.get(`${ORIGIN}/worker/offline`)!.clone().text()).toBe(previousShell);
    chunk.resolve(makeResponse("new working build"));
    await lifetime;
    expect(await cached.get(`${ORIGIN}/worker/offline`)!.clone().text()).toBe(newShell);
    expect(await cached.get(`${ORIGIN}/_next/static/new-deploy.js`)!.clone().text()).toBe("new working build");

    // The next cold navigation can hydrate even though no client consumed
    // the late new-build response or visited its route while online.
    offline = true;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker/offline` },
      respondWith: (promise: Promise<Response>) => { navigation = promise; },
    });
    expect(await (await navigation).text()).toBe(newShell);
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/_next/static/new-deploy.js` },
      respondWith: (promise: Promise<Response>) => { navigation = promise; },
    });
    expect(await (await navigation).text()).toBe("new working build");
  });

  it("retains the complete previous shell when a navigation refresh cannot cache its chunks", async () => {
    const previousShell = '<script src="/_next/static/previous.js"></script>';
    const worker = loadWorker({
      fetchImpl: (async (input) => cacheKey(input as string | URL | { url?: string }).includes("/_next/static/")
        ? makeResponse("missing chunk", false)
        : makeResponse('<script src="/_next/static/missing.js"></script>')) as typeof fetch,
      setTimeoutFn: ((callback: () => void) => { callback(); return 0; }) as unknown as typeof setTimeout,
    });
    const cached = new Map([
      [`${ORIGIN}/worker/offline`, makeResponse(previousShell)],
      [`${ORIGIN}/_next/static/previous.js`, makeResponse("previous working build")],
    ]);
    worker.cacheStore.set("herdly-worker-v4", cached);
    let navigation!: Promise<Response>;
    const lifetime = worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker/offline` },
      respondWith: (promise: Promise<Response>) => { navigation = promise; },
    });
    await navigation;
    expect(lifetime).toBeInstanceOf(Promise);
    await lifetime;
    expect(await cached.get(`${ORIGIN}/worker/offline`)!.clone().text()).toBe(previousShell);
    expect(await cached.get(`${ORIGIN}/_next/static/previous.js`)!.clone().text()).toBe("previous working build");
    expect(cached.has(`${ORIGIN}/_next/static/missing.js`)).toBe(false);
  });

  it("answers a shell miss with no cached copy as a network error, not a hang", async () => {
    const worker = loadWorker({
      fetchImpl: (() => Promise.reject(new TypeError("offline"))) as unknown as typeof fetch,
    });
    let respondArgument: unknown;
    worker.fire("fetch", {
      request: { method: "GET", url: `${ORIGIN}/worker` },
      respondWith: (p: unknown) => {
        respondArgument = p;
      },
    });
    const response = (await respondArgument) as Response;
    expect(response.type).toBe("error");
  });

  it("never intercepts client-navigation RSC requests (query-string guard)", () => {
    const worker = loadWorker();
    const event = {
      request: { method: "GET", url: `${ORIGIN}/worker?_rsc=abc` },
      respondWith: () => {
        throw new Error("RSC navigations must never be intercepted");
      },
    };
    expect(() => worker.fire("fetch", event)).not.toThrow();
  });

  it("still declares the RSC/query guard in source (defense in depth)", () => {
    expect(SW_SOURCE).toContain('SHELL.includes(url.pathname) && url.search === ""');
  });
});

describe("lazy assets survive same-build navigation", () => {
  it("retains locale/fonts across repeated document reloads and rotates only real builds", async () => {
    let build = "one";
    let offline = false;
    const host = createServiceWorkerHost({ fetchImpl: (async (input) => {
      if (offline) throw new TypeError("network unavailable");
      const path = new URL(typeof input === "string" ? input : (input as Request).url, ORIGIN).pathname;
      return makeResponse(path.startsWith("/worker")
        ? `<meta name="herdly-build" content="${build}"><script src="/_next/static/${build}-${path.split("/").at(-1)}.js"></script>`
        : "asset bytes");
    }) as typeof fetch });
    const read = async (path: string) => {
      const result = await (path.startsWith("/worker") ? host.navigate(path) : host.request(path));
      await host.idle();
      return result;
    };
    await host.register("/sw.js?build=one");
    await Promise.all([read("/_next/static/telugu-one.js"), read("/_next/static/telugu-font-one.woff2")]);
    // A route can expose a different HTML asset list within the same build;
    // neither a route visit nor repeated reload is a deployment boundary.
    for (const path of ["/worker", "/worker/login", "/worker/offline", "/worker/login", "/worker/login"]) await read(path);
    offline = true;
    expect(await (await read("/_next/static/telugu-one.js")).text()).toBe("asset bytes");
    expect(await (await read("/_next/static/telugu-font-one.woff2")).text()).toBe("asset bytes");
    expect((await read("/worker/login")).ok).toBe(true);
    offline = false;
    // Each deployment's first page registers its own script URL (duties-12).
    build = "two";
    await host.register("/sw.js?build=two");
    expect(host.cacheStore.get("herdly-worker-v4")!.has(`${ORIGIN}/_next/static/telugu-one.js`)).toBe(true);
    build = "three";
    await host.register("/sw.js?build=three");
    expect(host.installs).toHaveLength(3);
    expect(host.cacheStore.get("herdly-worker-v4")!.has(`${ORIGIN}/_next/static/telugu-one.js`)).toBe(false);
    expect(host.cacheStore.get("herdly-worker-v4")!.has(`${ORIGIN}/_next/static/two-login.js`)).toBe(true);
  });
});

it("warms initial pre-control lazy assets and rejects non-static message URLs", async () => {
  const worker = loadWorker();
  await worker.fire("install");
  await worker.fire("message", { data: { type: "CACHE_RUNTIME_ASSETS", assets: [
    "/_next/static/te.js", "/_next/static/font.woff2", "/api/auth/me", "https://foreign.test/_next/static/foreign.js", null,
  ] } });
  const cached = worker.cacheStore.get("herdly-worker-v4")!;
  expect(cached.has(`${ORIGIN}/_next/static/te.js`)).toBe(true);
  expect(cached.has(`${ORIGIN}/_next/static/font.woff2`)).toBe(true);
  expect(worker.state.fetchCalls).not.toContain("/api/auth/me");
  expect(worker.state.fetchCalls).not.toContain("https://foreign.test/_next/static/foreign.js");
  const state = await cached.get(`${ORIGIN}/__herdly_worker_asset_state_v1__`)!.clone().json();
  expect(state.current).toEqual(expect.arrayContaining([`${ORIGIN}/_next/static/te.js`, `${ORIGIN}/_next/static/font.woff2`]));
});

describe("deployments reach every offline worker page (duties-12)", () => {
  const WORKER_PAGES = ["/worker", "/worker/login", "/worker/offline"];
  const pathOf = (input: RequestInfo | URL) => new URL(cacheKey(input as string | URL | { url?: string })).pathname;
  const pageText = (build: string, path: string) =>
    `<meta name="herdly-build" content="${build}"><script src="/_next/static/${build}-${path.split("/").at(-1)}.js"></script>`;
  /** What a cold offline open of a worker page gets: the build it names, and
   * whether its own route chunk and the Telugu catalog of that build load. */
  async function openOffline(host: ReturnType<typeof createServiceWorkerHost>, path: string) {
    const build = pageBuild(await (await host.navigate(path)).text());
    const loads = (chunk: string) => host.request(`/_next/static/${chunk}.js`).then((response) => response.ok, () => false);
    return { build, routeChunk: await loads(`${build}-${path.split("/").at(-1)}`), telugu: await loads(`te-${build}`) };
  }

  it("installs a new worker only for a new script URL, and that install re-caches every worker page", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    // A page still running build one registers its URL again. The browser
    // finds the same URL with the same bytes and installs nothing: before
    // duties-12 every deployment looked like this.
    await host.register("/sw.js?build=one");
    expect(host.installs).toEqual([`${ORIGIN}/sw.js?build=one`]);
    expect(pageBuild(await host.cachedText("/worker/login"))).toBe("one");
    // The new deployment's first page registers its own URL.
    await host.register("/sw.js?build=two");
    expect(host.installs).toEqual([`${ORIGIN}/sw.js?build=one`, `${ORIGIN}/sw.js?build=two`]);
    for (const path of WORKER_PAGES) expect(pageBuild(await host.cachedText(path))).toBe("two");
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toMatchObject({ build: "two", routeChunk: true });
    }
    // At the bare /sw.js URL of before duties-12, only an edit to sw.js itself
    // (new bytes) ever reinstalled the worker.
    let edited = false;
    const bareUrl = createServiceWorkerHost({
      fetchImpl: deploymentServer("one").fetch,
      scriptSource: () => (edited ? `${SW_SOURCE}\n// edited` : SW_SOURCE),
    });
    await bareUrl.register("/sw.js");
    await bareUrl.register("/sw.js");
    edited = true;
    await bareUrl.register("/sw.js");
    expect(bareUrl.installs).toEqual([`${ORIGIN}/sw.js`, `${ORIGIN}/sw.js`]);
  });

  it("a page answered live by a new build brings the other worker pages to that build (safeguard)", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    // The board opens with signal. Its page runs build two but has not
    // registered build two's worker (or that registration failed).
    expect(pageBuild(await (await host.navigate("/worker")).text())).toBe("two");
    await host.idle();
    expect(host.installs).toHaveLength(1);
    for (const path of WORKER_PAGES) expect(pageBuild(await host.cachedText(path))).toBe("two");
    server.setOnline(false);
    for (const path of ["/worker/login", "/worker/offline"]) {
      expect(await openOffline(host, path)).toMatchObject({ build: "two", routeChunk: true });
    }
  });

  it("keeps each offline page's Telugu catalog through deployments that change it (safeguard alone)", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    // The Telugu-first worker surface loads its catalog lazily.
    await host.request("/_next/static/te-one.js");
    await host.idle();
    for (const build of ["two", "three"]) {
      server.deploy(build);
      await host.navigate("/worker");
      await host.idle();
      await host.request(`/_next/static/te-${build}.js`);
      await host.idle();
    }
    server.setOnline(false);
    // Before duties-12, /worker/login and /worker/offline stayed at build one
    // while te-one was pruned after two deployments: 'Language could not load'.
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toEqual({ build: "three", routeChunk: true, telugu: true });
    }
  });

  it("a late answer no page saw refreshes only its own page; the others keep their build and Telugu catalog", async () => {
    const server = deploymentServer("one");
    let hold: Promise<void> | null = null;
    let release = () => {};
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => {
        if (hold !== null && pathOf(input) === "/worker") await hold;
        return server.fetch(input);
      }) as typeof fetch,
      // The tablet's bounded wait for the network runs out at once.
      setTimeoutFn: ((callback: () => void) => { callback(); return 0; }) as unknown as typeof setTimeout,
    });
    await host.register("/sw.js?build=one");
    await host.request("/_next/static/te-one.js");
    await host.idle();
    server.deploy("two");
    hold = new Promise<void>((resolve) => { release = resolve; });
    // A slow link loses the race: the tablet opens its cached build-one board,
    // so no page fetches build two's Telugu catalog.
    expect(pageBuild(await (await host.navigate("/worker")).text())).toBe("one");
    release();
    await host.idle();
    // The late answer still refreshes /worker itself, as before duties-12 ...
    expect(pageBuild(await host.cachedText("/worker"))).toBe("two");
    // ... but the other pages stay complete at build one, Telugu included.
    server.setOnline(false);
    for (const path of ["/worker/login", "/worker/offline"]) {
      expect(await openOffline(host, path)).toEqual({ build: "one", routeChunk: true, telugu: true });
    }
  });

  it("fetches no other page for a same-build navigation, or for pages already at the answered build", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    const pageRequests = () => server.requests.filter((path) => path.startsWith("/worker"));
    server.requests.length = 0;
    await host.navigate("/worker/login");
    await host.idle();
    expect(pageRequests()).toEqual(["/worker/login"]);
    server.deploy("two");
    // The manifest is cached like a page, but it never refreshes the pages.
    await host.request("/manifest.webmanifest");
    await host.idle();
    expect(pageRequests()).toEqual(["/worker/login"]);
    await host.navigate("/worker");
    await host.idle();
    expect(pageRequests()).toEqual(["/worker/login", "/worker", "/worker/login", "/worker/offline"]);
    server.requests.length = 0;
    await host.navigate("/worker/offline");
    await host.idle();
    expect(pageRequests()).toEqual(["/worker/offline"]);
  });

  it("keeps a worker page's previous complete copy when the network cannot refresh it completely", async () => {
    const server = deploymentServer("one");
    let failing = false;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => failing && pathOf(input) === "/_next/static/two-offline.js"
        ? new Response("upstream unavailable", { status: 503 }) : server.fetch(input)) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    failing = true;
    await host.navigate("/worker");
    await host.idle();
    expect(pageBuild(await host.cachedText("/worker"))).toBe("two");
    expect(pageBuild(await host.cachedText("/worker/login"))).toBe("two");
    expect(pageBuild(await host.cachedText("/worker/offline"))).toBe("one");
    server.setOnline(false);
    expect(await openOffline(host, "/worker/offline")).toMatchObject({ build: "one", routeChunk: true });
  });

  it("leaves a worker page another build answered for the next refresh", async () => {
    // During a switch, the board is answered by build two while the other
    // pages already come from build three.
    let builds: Record<string, string> = { "/worker": "one", "/worker/login": "one", "/worker/offline": "one" };
    const host = createServiceWorkerHost({ fetchImpl: (async (input) => {
      const path = pathOf(input);
      return makeResponse(path in builds ? pageText(builds[path], path) : `chunk ${path}`);
    }) as typeof fetch });
    await host.register("/sw.js?build=one");
    builds = { "/worker": "two", "/worker/login": "three", "/worker/offline": "three" };
    await host.navigate("/worker");
    await host.idle();
    expect(pageBuild(await host.cachedText("/worker"))).toBe("two");
    expect(pageBuild(await host.cachedText("/worker/login"))).toBe("one");
    expect(pageBuild(await host.cachedText("/worker/offline"))).toBe("one");
    builds = { "/worker": "three", "/worker/login": "three", "/worker/offline": "three" };
    await host.navigate("/worker");
    await host.idle();
    for (const path of WORKER_PAGES) expect(pageBuild(await host.cachedText(path))).toBe("three");
  });

  it("a reinstall replaces only Cache Storage: never the outbox (IndexedDB) or the tablet's web storage", async () => {
    // IndexedDB holds the outbox; web storage holds the pending sign-out, the
    // pinned farm, the saved names and the offline shift. They belong to the
    // pages: record any touch, by bare name or through self.
    const touched: string[] = [];
    const trap = (name: string) => new Proxy({}, {
      get: (_target, property) => { touched.push(`${name}.${String(property)}`); return undefined; },
    });
    const globals = { indexedDB: trap("indexedDB"), localStorage: trap("localStorage"), sessionStorage: trap("sessionStorage") };
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch, globals });
    await host.register("/sw.js?build=one");
    await host.request("/_next/static/te-one.js");
    server.deploy("two");
    await host.navigate("/worker");
    await host.idle();
    await host.register("/sw.js?build=two");
    (await host.container.ready).active?.postMessage({
      type: "CACHE_RUNTIME_ASSETS", assets: ["/_next/static/te-two.js"],
    });
    await host.idle();
    server.setOnline(false);
    await host.navigate("/worker/offline");
    await host.request("/_next/static/te-two.js");
    await host.idle();
    expect(host.installs).toHaveLength(2);
    expect(touched).toEqual([]);
    expect([...host.cacheStore.keys()]).toEqual(["herdly-worker-v4"]);
  });

  it("an older answer still in flight never pulls newer pages back, and the next new page mends the one it replaced", async () => {
    const server = deploymentServer("one");
    let holdLogin = false;
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    const host = createServiceWorkerHost({ fetchImpl: (async (input) => {
      const path = pathOf(input);
      if (holdLogin && path === "/worker/login") {
        holdLogin = false;
        const answer = await server.fetch(input); // build one answers ...
        await held; // ... but its bytes arrive after the deployment
        return answer;
      }
      // The browser's HTTP cache still holds build one's immutable chunks.
      if (path.startsWith("/_next/static/one-")) return makeResponse(`chunk ${path}`);
      return server.fetch(input);
    }) as typeof fetch });
    await host.register("/sw.js?build=one");
    holdLogin = true;
    const inFlight = host.navigate("/worker/login");
    server.deploy("two");
    await host.register("/sw.js?build=two");
    release();
    expect(pageBuild(await (await inFlight).text())).toBe("one");
    await host.idle();
    // The old answer replaces only its own page (as before duties-12).
    expect(pageBuild(await host.cachedText("/worker/login"))).toBe("one");
    expect(pageBuild(await host.cachedText("/worker"))).toBe("two");
    expect(pageBuild(await host.cachedText("/worker/offline"))).toBe("two");
    await host.navigate("/worker");
    await host.idle();
    for (const path of WORKER_PAGES) expect(pageBuild(await host.cachedText(path))).toBe("two");
  });
});
