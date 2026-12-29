# Registry lookup and naming

The procedural planner and the inspection command use `src/knowledge/catalog.py`. In the Video AI lab, preview a procedural prompt and expand the JSON. The `resolutions` list shows recognized phrases, including ambiguous and unsupported ones. The `bindings` list shows decisions retained in the plan. The Node recipe engine has its own planner.

## Try it locally

Run from the repository root with project dependencies installed.

```sh
python -m scripts.registry_lookup "A red ball in a forest. Sound named rumble." --wav rumble.wav
```

The command reads primitives and local registry files. Pass `--api-base https://motion.productions` to include the paged feed with the same credentials used by the renderer. The command sends cursors only. Keep MOTION_API_SECRET in the environment. The WAV option requires one unambiguous sound and a new output path. It uses seed 42 and the production sound generator.

For a reproducible offline fixture, save this as a separate YAML file and pass its path with `--config`.

```yaml
registry_mappings:
  - {domain: color, key: c434, name: Deep Ocean Blue, r: 14, g: 70, b: 121}
  - {domain: sound, key: s2.08-4-0-1-0, name: Glass Chime}
  - {domain: semantic, target: themes, key: voyage, name: Far Horizon, value: adventure}
  - {domain: interpretation, target: setting, key: ancient wooded glade, value: forest, aliases: [old woodland]}
```

Try “A Deep Ocean Blue ball. Far Horizon in an ancient wooded glade. Sound named Glass Chime.” These are illustrative aliases. The acoustic recipe specifies a synthesized texture and makes no guarantee of a recognizable instrument.

## What is resolved

| Registry | Names and aliases | Reproduction |
| --- | --- | --- |
| Color | Existing name, key, descriptive RGB label, RGB triplet and hex | RGB and swatch, with estimated nearest primitive weights |
| Sound | Existing name and key, primitive and level, or a sound.L1 ID and acoustic label | Primitive texture and amplitude or a five-axis synthesizer cell |
| Semantic | Narrative key, name, value and aspect label | Target such as theme, setting or tension curve and its canonical value |
| Interpretation | Linguistic span, domain-qualified ID and readable mapping | Canonical interpretation for that domain |

IDs are derived from the domain, optional aspect and immutable registry key. New static discoveries without names get descriptive fallback labels. Existing names stay searchable. The catalog derives labels for legacy rows and linguistic mappings without rewriting D1. Additional aliases can be supplied in local entries or YAML. No separate alias table is required.

Matching ignores case and separators, prefers the longest phrase per target and reserves primitive names. Confidence 1 means a unique lexical match. Confidence 0 reports competing IDs, up to ten examples. Neither score measures rendered fidelity. A matching word alone does not request a sound bed. Use “Sound named …” and place a color directly before a subject or use “A solid … frame.” Unsupported narrative targets remain visible with warnings. A setting label cannot create geometry the renderer lacks.

## Refresh and cost

The Worker serves `GET /api/knowledge/catalog` under the existing secret check when configured. Four rowid cursors page through static_colors, static_sound, narrative_entries and linguistic_registry. Each page returns at most 512 rows per domain. Source prompts and job history are excluded. No schema migration, extra discovery write or KV invalidation is required.

Each production Python process keeps an in-memory index. On demand it checks for inserts after 60 seconds and rebuilds hourly to reconcile edits and deletes. Cold starts and rebuilds read the catalog in pages and can increase D1 reads and renderer memory as the registries grow. A refresh yields after 32 pages or once four seconds have elapsed between requests. Subsequent plans continue loading. A partial cold index or failed fetch produces a warning. Warm rebuilds keep the prior index available. A process restart clears the cache. Local JSON indexes refresh on file size or modification time changes.

Run `python -m pytest tests/test_registry_catalog.py` with FFmpeg on PATH to check the decoded MP4. Run `node --test test/catalog.test.mjs` from cloudflare to check the authenticated feed and writes against local D1.
