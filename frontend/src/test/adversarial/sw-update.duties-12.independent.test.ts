/**
 * duties-12 (independent tester): every deployment reaches every offline worker
 * page (/worker, /worker/login, /worker/offline), with that build's chunks and
 * Telugu catalog, through the two paths the fix relies on:
 * - the worker shell registers /sw.js?build=<build id>, so each deployment is a new
 *   script URL and the browser runs install, which re-caches every shell;
 * - a /worker page answered live by another build brings the other /worker pages to
 *   that build (the safeguard in cacheCompleteShell).
 * public/sw.js is executed against src/test/service-worker-host.ts, which models the
 * browser's update rule, install and activation, and the shared Cache Storage.
 */

import { describe, expect, it } from "vitest";

import {
  cacheKey,
  createServiceWorkerHost,
  deferred,
  deploymentServer,
  makeResponse,
  ORIGIN,
  pageBuild,
  WORKER_CACHE,
  type LockManagerStub,
  type ServiceWorkerHost,
} from "@/test/service-worker-host";

const WORKER_PAGES = ["/worker", "/worker/login", "/worker/offline"] as const;
const ASSET_STATE_KEY = `${ORIGIN}/__herdly_worker_asset_state_v1__`;

const pathOf = (input: RequestInfo | URL): string =>
  new URL(cacheKey(input as string | URL | { url?: string })).pathname;
/** deploymentServer's route chunk for a worker page of a build. */
const routeChunk = (build: string, path: string): string => `/_next/static/${build}-${path.split("/").at(-1)}.js`;
/** deploymentServer's lazily loaded Telugu catalog of a build (listed by no page). */
const teluguChunk = (build: string): string => `/_next/static/te-${build}.js`;
const scriptUrl = (build: string): string => `${ORIGIN}/sw.js?build=${build}`;
const allPagesAt = (build: string | null) =>
  Object.fromEntries(WORKER_PAGES.map((path) => [path, build])) as Record<(typeof WORKER_PAGES)[number], string | null>;

/** A cold offline open of a worker page: the build it names, and whether its own
 * route chunk and that build's Telugu catalog load. */
async function openOffline(host: ServiceWorkerHost, path: string) {
  const build = pageBuild(await (await host.navigate(path)).text());
  const loads = (chunk: string) => host.request(chunk).then((response) => response.ok, () => false);
  return {
    build,
    routeChunk: build === null ? false : await loads(routeChunk(build, path)),
    telugu: build === null ? false : await loads(teluguChunk(build)),
  };
}

async function cachedBuilds(host: ServiceWorkerHost) {
  const builds = allPagesAt(null);
  for (const path of WORKER_PAGES) builds[path] = pageBuild(await host.cachedText(path));
  return builds;
}

/** Scripts a cached worker page lists that the cache no longer holds: such a page
 * would open offline and fail to start. */
async function danglingAssets(host: ServiceWorkerHost): Promise<string[]> {
  const bucket = host.cacheStore.get(WORKER_CACHE) ?? new Map<string, Response>();
  const missing: string[] = [];
  for (const path of WORKER_PAGES) {
    for (const match of ((await host.cachedText(path)) ?? "").matchAll(/src="([^"]+)"/g)) {
      if (!bucket.has(new URL(match[1], ORIGIN).href)) missing.push(`${path} -> ${match[1]}`);
    }
  }
  return missing;
}

async function assetState(host: ServiceWorkerHost) {
  const record = host.cacheStore.get(WORKER_CACHE)?.get(ASSET_STATE_KEY);
  return record === undefined
    ? null
    : ((await record.clone().json()) as { build: string | null; current: string[]; previous: string[] });
}

const cachedChunk = (host: ServiceWorkerHost, chunk: string): boolean =>
  host.cacheStore.get(WORKER_CACHE)?.has(`${ORIGIN}${chunk}`) ?? false;

/** The browser's origin-wide Web Lock, shared by every worker instance. */
function sharedLock(): LockManagerStub {
  let tail: Promise<unknown> = Promise.resolve();
  return {
    request: (_name, work) => {
      const result = tail.then(work);
      tail = result.catch(() => undefined);
      return result;
    },
  };
}

describe("duties-12 independent: each deployment is a new script URL", () => {
  it("three deployments, each reaching the tablet only as its page's registration, re-cache every offline page with its own chunks", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    for (const build of ["two", "three", "four"]) {
      server.deploy(build);
      await host.register(`/sw.js?build=${build}`);
      await host.idle();
      expect(host.activeScriptUrl()).toBe(scriptUrl(build));
      expect(await cachedBuilds(host)).toEqual(allPagesAt(build));
      expect(await danglingAssets(host)).toEqual([]);
    }
    expect(host.installs).toEqual(["one", "two", "three", "four"].map(scriptUrl));
    // The cache stays bounded: build one's and two's chunks are gone, build
    // three's are kept for documents still open on it.
    for (const path of WORKER_PAGES) {
      expect(cachedChunk(host, routeChunk("one", path))).toBe(false);
      expect(cachedChunk(host, routeChunk("two", path))).toBe(false);
      expect(cachedChunk(host, routeChunk("three", path))).toBe(true);
    }
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toMatchObject({ build: "four", routeChunk: true });
    }
  });

  it("re-registering the URL of the running build, and the update check after it, install nothing", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    const registration = await host.container.register("/sw.js?build=one");
    await registration.update();
    await host.register("/sw.js?build=one");
    await host.idle();
    expect(host.installs).toEqual([scriptUrl("one")]);
  });

  it("a rollback is a new script URL too: the tablet reinstalls and every offline page runs the rolled-back build", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    await host.register("/sw.js?build=two");
    server.deploy("one");
    await host.register("/sw.js?build=one");
    await host.idle();
    expect(host.installs).toEqual(["one", "two", "one"].map(scriptUrl));
    expect(host.activeScriptUrl()).toBe(scriptUrl("one"));
    expect(await cachedBuilds(host)).toEqual(allPagesAt("one"));
    expect(await danglingAssets(host)).toEqual([]);
    // The rolled-back page loads its Telugu catalog with signal, as any page does.
    await host.request(teluguChunk("one"));
    await host.idle();
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toEqual({ build: "one", routeChunk: true, telugu: true });
    }
  });

  it("a failed install keeps the previous worker and its complete pages; the next page of the new build installs it", async () => {
    const server = deploymentServer("one");
    let broken: string | null = null;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => pathOf(input) === broken
        ? new Response("bad gateway", { status: 502 })
        : server.fetch(input)) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    broken = routeChunk("two", "/worker/offline");
    await expect(host.register("/sw.js?build=two")).rejects.toBeTruthy();
    await host.idle();
    expect(host.activeScriptUrl()).toBe(scriptUrl("one"));
    expect(await cachedBuilds(host)).toEqual(allPagesAt("one"));
    expect(await danglingAssets(host)).toEqual([]);
    broken = null;
    await host.register("/sw.js?build=two");
    await host.idle();
    expect(host.installs).toEqual(["one", "two", "two"].map(scriptUrl));
    expect(host.activeScriptUrl()).toBe(scriptUrl("two"));
    expect(await cachedBuilds(host)).toEqual(allPagesAt("two"));
    expect(await danglingAssets(host)).toEqual([]);
  });
});

describe("duties-12 independent: a page answered live by a new build brings the other pages along", () => {
  it.each(WORKER_PAGES)("a live answer for %s from the new build moves the other two pages, with their chunks", async (navigated) => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    expect(pageBuild(await (await host.navigate(navigated)).text())).toBe("two");
    await host.idle();
    // No registration ran: the navigation alone moved the other pages.
    expect(host.installs).toEqual([scriptUrl("one")]);
    expect(await cachedBuilds(host)).toEqual(allPagesAt("two"));
    expect(await danglingAssets(host)).toEqual([]);
    expect((await assetState(host))?.build).toBe("two");
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toMatchObject({ build: "two", routeChunk: true });
    }
  });

  it("pages cached before the build marker existed are brought to the first build a live answer names", async () => {
    let build = "legacy";
    let marked = false;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => {
        const path = pathOf(input);
        if (path === "/manifest.webmanifest") return makeResponse('{"name":"Herdly"}');
        if (path.startsWith("/worker")) {
          const marker = marked ? `<meta name="herdly-build" content="${build}">` : "";
          return makeResponse(`${marker}<script src="${routeChunk(build, path)}"></script>`);
        }
        return path.startsWith(`/_next/static/${build}-`) ? makeResponse(`chunk ${path}`) : new Response("gone", { status: 404 });
      }) as typeof fetch,
    });
    // A tablet set up before duties-12, at the bare URL, by pages with no marker.
    await host.register("/sw.js");
    expect(await cachedBuilds(host)).toEqual(allPagesAt(null));
    build = "two";
    marked = true;
    await host.navigate("/worker");
    await host.idle();
    expect(await cachedBuilds(host)).toEqual(allPagesAt("two"));
    expect(await danglingAssets(host)).toEqual([]);
  });

  it("a live answer that names no build refreshes only its own page", async () => {
    let build = "legacy-one";
    const requests: string[] = [];
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => {
        const path = pathOf(input);
        requests.push(path);
        if (path === "/manifest.webmanifest") return makeResponse('{"name":"Herdly"}');
        if (path.startsWith("/worker")) return makeResponse(`<script src="${routeChunk(build, path)}"></script>`);
        return path.startsWith(`/_next/static/${build}-`) ? makeResponse(`chunk ${path}`) : new Response("gone", { status: 404 });
      }) as typeof fetch,
    });
    await host.register("/sw.js");
    build = "legacy-two";
    requests.length = 0;
    await host.navigate("/worker");
    await host.idle();
    expect(requests.filter((path) => path.startsWith("/worker"))).toEqual(["/worker"]);
    expect(await host.cachedText("/worker/login")).toContain(routeChunk("legacy-one", "/worker/login"));
    expect(await host.cachedText("/worker/offline")).toContain(routeChunk("legacy-one", "/worker/offline"));
    expect(await danglingAssets(host)).toEqual([]);
  });

  it("an RSC request, a non-OK answer or an offline open never fetches the other pages", async () => {
    const server = deploymentServer("one");
    let upstreamDown = false;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => upstreamDown && pathOf(input) === "/worker"
        ? new Response("upstream unavailable", { status: 503 })
        : server.fetch(input)) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    server.requests.length = 0;
    // A client-side (RSC) navigation of build two is never intercepted.
    await host.navigate("/worker?_rsc=abc");
    await host.idle();
    // A reachable proxy answering 503: the tablet opens its cached board.
    upstreamDown = true;
    expect(pageBuild(await (await host.navigate("/worker")).text())).toBe("one");
    await host.idle();
    upstreamDown = false;
    // No signal at all.
    server.setOnline(false);
    expect(pageBuild(await (await host.navigate("/worker/offline")).text())).toBe("one");
    await host.idle();
    expect(server.requests.filter((path) => path.startsWith("/worker"))).toEqual(["/worker", "/worker/offline"]);
    expect(await cachedBuilds(host)).toEqual(allPagesAt("one"));
    expect(host.installs).toEqual([scriptUrl("one")]);
  });

  it("a captive portal answering the other pages with its own 200 page never replaces them", async () => {
    const server = deploymentServer("one");
    let portal = false;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => portal && ["/worker/login", "/worker/offline"].includes(pathOf(input))
        ? makeResponse("<html><title>Sign in to Wi-Fi</title><script src=\"/_next/static/portal.js\"></script></html>")
        : server.fetch(input)) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    portal = true;
    await host.navigate("/worker");
    await host.idle();
    expect(await cachedBuilds(host)).toEqual({ "/worker": "two", "/worker/login": "one", "/worker/offline": "one" });
    expect(cachedChunk(host, "/_next/static/portal.js")).toBe(false);
    expect(await danglingAssets(host)).toEqual([]);
  });

  it("a page still open on the previous build keeps loading its chunks and Telugu catalog after its page was moved", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    await host.request(teluguChunk("one"));
    await host.idle();
    server.deploy("two");
    await host.navigate("/worker");
    await host.idle();
    expect(pageBuild(await host.cachedText("/worker/offline"))).toBe("two");
    // The saved-shift page another tab opened on build one asks for its chunks
    // after the deployment: the server no longer has them, the cache does.
    for (const chunk of [routeChunk("one", "/worker/offline"), teluguChunk("one")]) {
      expect((await host.request(chunk)).ok).toBe(true);
    }
  });

  it("two pages of the new build answered at once fetch each other page only once", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch });
    await host.register("/sw.js?build=one");
    server.deploy("two");
    server.requests.length = 0;
    await Promise.all([host.navigate("/worker"), host.navigate("/worker/login")]);
    await host.idle();
    expect(server.requests.filter((path) => path === "/worker/offline")).toEqual(["/worker/offline"]);
    expect(await cachedBuilds(host)).toEqual(allPagesAt("two"));
    expect(await danglingAssets(host)).toEqual([]);
  });

  it.each([
    ["with the browser's shared Web Lock", true],
    ["on an older WebView without Web Locks", false],
  ])("the old worker's refresh overlapping the new worker's install leaves every page complete, %s", async (_label, withLocks) => {
    const server = deploymentServer("one");
    const siblingHeld = deferred<void>();
    const release = deferred<void>();
    let holdNextOfflinePage = false;
    const host = createServiceWorkerHost({
      locks: withLocks ? sharedLock() : null,
      fetchImpl: (async (input) => {
        if (holdNextOfflinePage && pathOf(input) === "/worker/offline") {
          holdNextOfflinePage = false;
          siblingHeld.resolve();
          await release.promise;
        }
        return server.fetch(input);
      }) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    await host.request(teluguChunk("one"));
    await host.idle();
    server.deploy("two");
    holdNextOfflinePage = true;
    // The board is answered live by build two. The old worker starts bringing
    // the other pages over and stalls on the saved-shift page ...
    expect(pageBuild(await (await host.navigate("/worker")).text())).toBe("two");
    await siblingHeld.promise;
    // ... while the page registers build two's worker and loads its Telugu
    // catalog through the old worker.
    const registration = host.register("/sw.js?build=two");
    expect((await host.request(teluguChunk("two"))).ok).toBe(true);
    release.resolve();
    await registration;
    await host.idle();
    expect(host.activeScriptUrl()).toBe(scriptUrl("two"));
    expect(await cachedBuilds(host)).toEqual(allPagesAt("two"));
    expect(await danglingAssets(host)).toEqual([]);
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toEqual({ build: "two", routeChunk: true, telugu: true });
    }
  });
});

describe("duties-12 independent: the Telugu catalog through deployments that change it", () => {
  it("a Telugu-first tablet opens every offline page in Telugu after each of three deployments, and the cache stays bounded", async () => {
    const server = deploymentServer("one");
    const host = createServiceWorkerHost({ fetchImpl: server.fetch, locks: sharedLock() });
    await host.register("/sw.js?build=one");
    await host.request(teluguChunk("one"));
    await host.idle();
    for (const build of ["two", "three", "four"]) {
      server.deploy(build);
      // As in the field: the board is answered live, its shell registers this
      // build's worker, and the Telugu-first page loads its catalog.
      await host.navigate("/worker");
      await host.idle();
      await host.register(`/sw.js?build=${build}`);
      await host.request(teluguChunk(build));
      await host.idle();
      expect(await cachedBuilds(host)).toEqual(allPagesAt(build));
    }
    expect(host.installs).toEqual(["one", "two", "three", "four"].map(scriptUrl));
    // Catalogs older than the previous build are pruned.
    expect(cachedChunk(host, teluguChunk("one"))).toBe(false);
    expect(cachedChunk(host, teluguChunk("two"))).toBe(false);
    expect(cachedChunk(host, teluguChunk("four"))).toBe(true);
    expect((await assetState(host))?.current).toContain(`${ORIGIN}${teluguChunk("four")}`);
    server.setOnline(false);
    for (const path of WORKER_PAGES) {
      expect(await openOffline(host, path)).toEqual({ build: "four", routeChunk: true, telugu: true });
    }
  });

  it("an offline page that the safeguard could not refresh keeps its own build's Telugu catalog", async () => {
    const server = deploymentServer("one");
    let offlinePageDown = false;
    const host = createServiceWorkerHost({
      fetchImpl: (async (input) => offlinePageDown && pathOf(input) === "/worker/offline"
        ? new Response("upstream unavailable", { status: 503 })
        : server.fetch(input)) as typeof fetch,
    });
    await host.register("/sw.js?build=one");
    await host.request(teluguChunk("one"));
    await host.idle();
    server.deploy("two");
    offlinePageDown = true;
    await host.navigate("/worker");
    await host.idle();
    await host.request(teluguChunk("two"));
    await host.idle();
    expect(await cachedBuilds(host)).toEqual({ "/worker": "two", "/worker/login": "two", "/worker/offline": "one" });
    expect(await danglingAssets(host)).toEqual([]);
    server.setOnline(false);
    expect(await openOffline(host, "/worker/offline")).toEqual({ build: "one", routeChunk: true, telugu: true });
    expect(await openOffline(host, "/worker/login")).toEqual({ build: "two", routeChunk: true, telugu: true });
  });
});
