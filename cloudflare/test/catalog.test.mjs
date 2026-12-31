import { test } from "node:test";
import assert from "node:assert/strict";
import { createHarness } from "./helpers/harness.mjs";

test("audio profile presence survives discovery and both read paths", async t => {
  const h = await createHarness();
  t.after(() => h.dispose());
  const rows = ["silence", "ambient"].map(presence => ({
    key: "audio2:ambient:calm:slow:" + presence, name: "Calm Slow " + presence, role: "ambient"
  }));
  rows.push({ key: "ambient_calm_slow", name: "Legacy", role: "ambient" });
  const write = await h.call("POST", "/api/knowledge/discoveries", { audio_semantic: rows });
  assert.ok([200, 201].includes(write.status), JSON.stringify(write.data));
  const creation = await h.call("GET", "/api/knowledge/for-creation?limit=20");
  const registry = await h.call("GET", "/api/registries?section=dynamic");
  for (const list of [creation.data.learned_audio_semantic, registry.data.dynamic.sound]) {
    for (const row of rows) {
      const match = list.find(r => r.key === row.key);
      assert.equal(match.name, row.name);
      if (row.name === "Legacy") assert.equal(match.presence, undefined);
      else assert.deepEqual([match.mood, match.tempo, match.presence], ["calm", "slow", row.key.split(":").at(-1)]);
    }
  }
});

test("private registry pages retain all four keys and exclude discovery history", async t => {
  const h = await createHarness({ bindings: { MOTION_API_SECRET: "catalog-test" } });
  t.after(() => h.dispose());
  const url = "/api/knowledge/catalog";
  const headers = { authorization: "Bearer catalog-test" };
  const read = q => h.call("GET", url + q, undefined, headers);
  assert.equal((await h.call("GET", url)).status, 401);
  assert.equal((await read("?color=-1")).status, 400);
  assert.equal((await read("?sound=1.2")).status, 400);
  await h.db.prepare(`WITH RECURSIVE x(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM x WHERE i<513)
    INSERT INTO static_colors(id,color_key,r,g,b,name,sources_json)
    SELECT i, 'c'||i, 22, 77, 166, 'Shade '||i, 'private-history' FROM x`).run();
  await h.db.prepare("INSERT INTO static_sound(id,sound_key,name) VALUES('s','s2.03-4-2-1-0','Legacy')").run();
  await h.db.prepare("INSERT INTO narrative_entries(id,aspect,entry_key,name,value) VALUES('n','themes','n1','Odyssey','adventure')").run();
  await h.db.prepare("INSERT INTO linguistic_registry(id,span,domain,canonical) VALUES('l','wooded grove','setting','forest')").run();
  const first = await read("");
  assert.equal(first.status, 200, JSON.stringify(first.data).slice(0, 100));
  assert.equal(first.data.more, true);
  const rows = first.data.rows;
  assert.equal(rows.color.length, 512);
  assert.equal(rows.sound[0].key, "s2.03-4-2-1-0");
  assert.equal(rows.semantic[0].target, "themes");
  assert.equal(rows.interpretation[0].value, "forest");
  assert.ok(!JSON.stringify(rows).includes("private-history"));
  const query = new URLSearchParams(Object.entries(rows).map(([d, page]) => [d, page.at(-1).cursor]));
  const next = await read("?" + query);
  assert.equal(next.data.more, false);
  assert.deepEqual(next.data.rows.color.map(x => x.key), ["c513"]);
  assert.deepEqual(next.data.rows.sound, []);
  assert.deepEqual(next.data.rows.semantic, []);
  assert.deepEqual(next.data.rows.interpretation, []);
  const write = await h.call("POST", "/api/knowledge/discoveries", {
    static_colors: [{ key: "c514", r: 20, g: 80, b: 174 }],
    static_sound: [{ key: "s2.08-4-0-1-0" }, { key: "0.3_mid_hum", timbre: "hum", amplitude: .3 }],
    narrative: { themes: [{ key: "journey", value: "Long Journey" }] }
  }, headers);
  assert.ok([200, 201].includes(write.status), JSON.stringify(write.data));
  const updated = (await read("?" + query)).data.rows;
  assert.match(updated.color.at(-1).name, /RGB 20 80 174/);
  assert.equal(updated.sound[0].name, "Steady Tonal Upper Mid Level 9 Slow Crossings");
  assert.equal(updated.sound[1].name, "Hum at 30 Percent");
  assert.equal(updated.semantic[0].name, "Long Journey");
});
