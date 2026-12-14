// Run: node --test cloudflare/test
import test from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// db.ts uses extensionless imports, so bundle it before importing.
const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "regcounts-")), "db.mjs");
await build({ entryPoints: [path.join(here, "../src/db.ts")], bundle: true, format: "esm", platform: "neutral", outfile, logLevel: "silent" });
const {
  readRegistryCounts,
  registryCountsAreStale,
  __resetRegistryCountsMemory,
  REGISTRY_COUNTS_STALE_SEC,
  bumpRegistryCounts,
} = await import(pathToFileURL(outfile).href);

function fakeEnv(kvValue, counts) {
  const store = new Map([["registries:counts:v1", kvValue]]);
  const queries = [];
  return {
    queries,
    store,
    MOTION_KV: {
      get: async (k) => store.get(k) ?? null,
      put: async (k, v) => void store.set(k, v),
    },
    DB: {
      prepare: (sql) => ({
        first: async () => {
          queries.push(sql);
          if (sql.includes("static_colors")) return { c: counts.static_colors };
          if (sql.includes("LIKE 's2.%'") && !sql.includes("NOT LIKE")) return { c: counts.static_sound_v2 ?? 0 };
          if (sql.includes("static_sound")) return { c: counts.static_sound };
          return { c: counts.learned_colors };
        },
      }),
    },
  };
}

test("registryCountsAreStale", () => {
  const now = Date.parse("2026-12-12T15:00:00Z");
  assert.equal(registryCountsAreStale(null, now), true);
  assert.equal(registryCountsAreStale({ static_sound_v2: 1, updated_at: "2026-12-12T14:00:00Z" }, now), false);
  assert.equal(registryCountsAreStale({ static_sound_v2: 1, updated_at: "2026-11-30T14:35:07Z" }, now), true);
  // a recent copy written before measured sound cells were counted is still recounted once
  assert.equal(registryCountsAreStale({ updated_at: "2026-12-12T14:00:00Z" }, now), true);
  assert.equal(registryCountsAreStale({ updated_at: "garbage" }, now), true);
  assert.ok(REGISTRY_COUNTS_STALE_SEC >= 3600);
});

test("stale KV counts are recounted from D1 and persisted", async () => {
  __resetRegistryCountsMemory();
  const stale = JSON.stringify({ static_colors: 1331, static_sound: 2347, learned_colors: 443, updated_at: "2026-11-30T14:35:07.541Z" });
  const env = fakeEnv(stale, { static_colors: 1331, static_sound: 2362, learned_colors: 491, static_sound_v2: 4069 });
  const c = await readRegistryCounts(env);
  assert.equal(c.static_sound, 2362);
  assert.equal(c.learned_colors, 491);
  assert.equal(c.static_sound_v2, 4069);
  assert.equal(env.queries.length, 4);
  assert.ok(env.queries.some((q) => !q.includes("NOT LIKE") && q.includes("declared")), "declared cells are not coverage");
  assert.equal(JSON.parse(env.store.get("registries:counts:v1")).static_sound, 2362);
});

test("fresh KV counts are served without touching D1", async () => {
  __resetRegistryCountsMemory();
  const fresh = JSON.stringify({ static_colors: 10, static_sound: 20, learned_colors: 30, static_sound_v2: 40, updated_at: new Date().toISOString() });
  const env = fakeEnv(fresh, { static_colors: 0, static_sound: 0, learned_colors: 0 });
  const c = await readRegistryCounts(env);
  assert.equal(c.static_sound, 20);
  assert.equal(env.queries.length, 0);
});

test("a failed recount keeps serving the stale copy and does not retry immediately", async () => {
  __resetRegistryCountsMemory();
  const stale = JSON.stringify({ static_colors: 5, static_sound: 6, learned_colors: 7, updated_at: "2026-01-01T00:00:00Z" });
  const env = fakeEnv(stale, {});
  let calls = 0;
  env.DB = { prepare: () => ({ first: async () => { calls++; throw new Error("D1 limit"); } }) };
  const c = await readRegistryCounts(env);
  assert.equal(c.static_sound, 6);
  const before = calls;
  await readRegistryCounts(env);
  assert.equal(calls, before, "memory + attempt gate prevent a retry storm");
});

test("new measured sound cells are folded into reads before the next recount", async () => {
  __resetRegistryCountsMemory();
  const fresh = JSON.stringify({ static_colors: 1, static_sound: 2362, learned_colors: 3, static_sound_v2: 4069, updated_at: new Date().toISOString() });
  const env = fakeEnv(fresh, {});
  await bumpRegistryCounts(env, { static_sound_v2: 2 });
  const c = await readRegistryCounts(env);
  assert.equal(c.static_sound, 2362, "v1 count unchanged by v2 discoveries");
  assert.equal(c.static_sound_v2, 4071);
});
