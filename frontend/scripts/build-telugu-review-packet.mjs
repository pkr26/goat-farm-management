/**
 * Builds docs/i18n/telugu-review-packet.md, the Telugu native-review packet
 * (te-fu-01), from src/lib/i18n/review-packet.ts.
 *
 *   node scripts/build-telugu-review-packet.mjs           write the packet
 *   node scripts/build-telugu-review-packet.mjs --check   exit 1 if it is stale
 *
 * Run from frontend/ after any change to en.ts, te.ts or enum-labels.ts that
 * the packet covers; src/lib/i18n/review-packet.test.ts fails until the
 * committed packet is the fresh build. The catalogs are TypeScript behind the
 * "@/" alias, so the script loads the builder through Vite (the same resolver
 * the tests use) instead of plain Node.
 */

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { createViteServer } from "vitest/node";

const FRONTEND = join(import.meta.dirname, "..");
const check = process.argv.includes("--check");

const server = await createViteServer({
  root: FRONTEND,
  configFile: false,
  logLevel: "error",
  appType: "custom",
  resolve: { alias: { "@": join(FRONTEND, "src") } },
  server: { middlewareMode: true, hmr: false, ws: false },
  optimizeDeps: { noDiscovery: true, include: [] },
});

try {
  const { REVIEW_PACKET_PATH, buildTeluguReviewPacket } = await server.ssrLoadModule(
    "/src/lib/i18n/review-packet.ts",
  );
  const target = join(FRONTEND, "..", REVIEW_PACKET_PATH);
  const packet = buildTeluguReviewPacket();
  let current = null;
  try {
    current = readFileSync(target, "utf8");
  } catch {
    current = null;
  }
  if (check) {
    if (current !== packet) {
      console.error(
        `${REVIEW_PACKET_PATH} is stale: run node scripts/build-telugu-review-packet.mjs`,
      );
      process.exitCode = 1;
    } else {
      console.log(`${REVIEW_PACKET_PATH} is current.`);
    }
  } else if (current === packet) {
    console.log(`${REVIEW_PACKET_PATH} is already current.`);
  } else {
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, packet);
    console.log(`Wrote ${REVIEW_PACKET_PATH}.`);
  }
} finally {
  await server.close();
}
