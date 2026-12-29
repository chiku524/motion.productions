import { test, after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { bundleModule } from "./helpers/harness.mjs";

const fixture = JSON.parse(fs.readFileSync(new URL("../../tests/vectors/scene_plan.json", import.meta.url)));
const api = await bundleModule("src/videoAiApi.ts");
after(api.cleanup);
const env = { PROCEDURAL_RENDER_URL: "https://renderer.invalid/", MOTION_API_SECRET: "test" };
const plan = { ...fixture, id: "a".repeat(32), bindings: [fixture.binding], warnings: [] };
const input = { engine: fixture.engine, prompt: fixture.prompt, targetDurationSec: 2, seed: 42 };

async function call(route, data) {
  const path = "/video-ai/api/" + route;
  return api.mod.handleVideoAiApi(new Request("https://worker.invalid" + path, {
    method: "POST", body: JSON.stringify(data)
  }), env, path, {});
}

test("Python preview and render use the same plan and never substitute Node solids", async (t) => {
  const calls = [];
  const report = JSON.stringify({version: "motion.verification.v1", planId: plan.id,
    status: "fail", checks: {direction: {status: "fail"}}});
  t.mock.method(globalThis, "fetch", async (url, request) => {
    const body = JSON.parse(request.body);
    assert.equal(request.headers.Authorization, "Bearer test");
    assert.equal(body.prompt, fixture.prompt);
    assert.equal(body.seed, 42);
    assert.equal(body.duration_seconds, 2);
    calls.push(url);
    if (url.endsWith("/plan")) return Response.json({ plan, expiresIn: 900 });
    assert.equal(body.plan_id, plan.id);
    return new Response("mp4", { headers: { "X-Motion-Plan": plan.id, "X-Motion-Verification": report } });
  });
  const preview = await (await call("plan", input)).json();
  assert.deepEqual(preview.plan, plan);
  assert.equal(preview.recipe.meta.planId, plan.id);
  const result = await call("render", { recipe: preview.recipe });
  assert.equal(result.headers.get("X-Motion-Plan"), plan.id);
  assert.equal(result.headers.get("X-Motion-Verification"), report);
  assert.equal(await result.text(), "mp4");
  assert.deepEqual(calls, ["https://renderer.invalid/plan", "https://renderer.invalid/render"]);
});

test("invalid reports and reports for a different plan never attach to the delivery", async t => {
  const bad = ["not-json", JSON.stringify({version: "motion.verification.v1", planId: "b".repeat(32),
    status: "pass", checks: {}})];
  t.mock.method(globalThis, "fetch", async () => new Response("mp4", {
    headers: {"X-Motion-Plan": plan.id, "X-Motion-Verification": bad.shift()}
  }));
  const recipe = { meta: { engine: input.engine, prompt: input.prompt, planId: plan.id }, scenes: [{durationSec: 2}] };
  for (let i = 0; i < 2; i++) {
    const result = await call("render", { recipe });
    assert.equal(result.headers.get("X-Motion-Verification"), null);
    assert.equal(await result.text(), "mp4");
  }
});

test("failed or incompatible previews cannot silently become renders", async (t) => {
  let status = 200;
  t.mock.method(globalThis, "fetch", async () => Response.json({ plan: { ...plan, version: "unknown" } }, { status }));
  assert.equal((await call("plan", input)).status, 502);
  const recipe = { meta: { engine: input.engine, prompt: input.prompt, planId: plan.id } };
  assert.equal((await call("render", { recipe })).status, 502);
  status = 409;
  assert.equal((await call("render", { recipe })).status, 409);
  assert.equal((await call("plan", { ...input, targetDurationSec: 61 })).status, 400);
  assert.equal((await call("plan", { ...input, engine: "unknown" })).status, 400);
});

test("legacy clients and the explicit Node option still use the recipe planner", async () => {
  for (const engine of [undefined, "recipe"]) {
    const response = await call("plan", { ...input, engine });
    const data = await response.json();
    assert.equal(data.source, "fallback");
    assert.ok(data.recipe.scenes.length);
    assert.equal(data.recipe.meta.planId, undefined);
  }
});
