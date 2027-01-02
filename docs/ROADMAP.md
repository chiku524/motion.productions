# Motion Productions — Roadmap to Authentic AI Video

This roadmap outlines the path to video generation that uses industry aspects (cinematography, lighting, composition, narrative, etc.) to produce high-quality, varied output from user prompts.

---

## Vision

Video generation software that can utilize any aspect within the movie industry — cinematography, lighting, color, composition, motion, editing, narrative, genre — to produce high-quality videos based on user intent.

**Registry mission (ongoing):** Exhaustive recording of **colors**, **sounds**, **semantics (narratives)**, and **interpretations (linguistics)** — primitives first, then named discoveries — so creation can resort to registries for values the user prompt controls.

**Destination:** A **photoreal engine** on that same registry-backed foundation (today’s path is procedural).

## Registry-first milestones

| Milestone | Available on main | Remaining scope |
| --- | --- | --- |
| P2.1–2.2 | [Four-registry resolution and descriptive names](REGISTRY_LOOKUP.md) | Scale the cold index and expand language coverage. |
| P2.3 | [Decoded output verification](OUTPUT_VERIFICATION.md) checks [alternate tracks](OUTPUT_VERIFICATION.md#alternate-media-tracks), [video](OUTPUT_VERIFICATION.md#video-presentation-timing) and [audio presentation timing](OUTPUT_VERIFICATION.md#audio-presentation-timing), [registry alias checks](OUTPUT_VERIFICATION.md#registry-alias-checks), [solid color](OUTPUT_VERIFICATION.md#solid-color-and-stillness), [multichannel impacts and silence](OUTPUT_VERIFICATION.md#silence-and-impacts-across-channels) with [unequal channel levels](OUTPUT_VERIFICATION.md#unequal-channel-levels), [named sounds across channels](OUTPUT_VERIFICATION.md#named-sounds-without-a-channel-assignment) with [silent frame rejection](OUTPUT_VERIFICATION.md#silence-and-named-sound-evidence), [one broadband layer with up to five tones](OUTPUT_VERIFICATION.md#one-broadband-layer-with-up-to-five-tones), [broadband mono pairs](OUTPUT_VERIFICATION.md#broadband-mono-pairs) including [12–21 fps](OUTPUT_VERIFICATION.md#slow-broadband-pairs), [mono mixes with up to six tones](OUTPUT_VERIFICATION.md#mono-tone-verification) and [individual carrier dropouts](OUTPUT_VERIFICATION.md#mono-layer-continuity) including [slow frame rates](OUTPUT_VERIFICATION.md#mono-mixes-at-12-to-21-fps) with [up to three carriers in a shared interval](OUTPUT_VERIFICATION.md#three-carriers-in-one-interval) with [amplitude differences up to three bins](OUTPUT_VERIFICATION.md#quiet-tones-in-shared-intervals), [competing tone detection](OUTPUT_VERIFICATION.md#competing-tones-inside-an-interval) and [split peak detection](OUTPUT_VERIFICATION.md#resolving-split-peaks-in-one-frame), [timed stereo pairs](OUTPUT_VERIFICATION.md#stereo-sound-verification), [timed channel handoffs](OUTPUT_VERIFICATION.md#timed-channel-handoffs), registry-colored groups, [single subject travel](OUTPUT_VERIFICATION.md#single-subject-travel), [dark subjects on tinted backgrounds](OUTPUT_VERIFICATION.md#dark-subjects-on-tinted-backgrounds), [two-subject timing and holds](OUTPUT_VERIFICATION.md#two-subject-timing), ball and box paths, [fixed cameras in crowded scenes](OUTPUT_VERIFICATION.md#fixed-cameras-in-crowded-scenes), [camera pans](OUTPUT_VERIFICATION.md#directed-landscape-pans) with [dim silhouettes and edge peaks](OUTPUT_VERIFICATION.md#dim-silhouettes-and-edge-peaks), [one broad stripe](OUTPUT_VERIFICATION.md#one-broad-stripe), [crossing stripes](OUTPUT_VERIFICATION.md#crossing-two-broad-stripes), [repeated grids](OUTPUT_VERIFICATION.md#repeated-grids), [partially visible grid panels](OUTPUT_VERIFICATION.md#partially-visible-grid-panels), [compact panels](OUTPUT_VERIFICATION.md#compact-grid-panels), [grids cropped on both axes](OUTPUT_VERIFICATION.md#grid-panels-cropped-on-both-axes), [partially hidden opposing edges](OUTPUT_VERIFICATION.md#opposite-edges-behind-a-panel) and [short breaks in grid lines](OUTPUT_VERIFICATION.md#short-breaks-in-grid-lines), [one-point](OUTPUT_VERIFICATION.md#one-point-perspective-grids) and [two-point perspective grids](OUTPUT_VERIFICATION.md#two-point-perspective-grids) with [box contour checks](OUTPUT_VERIFICATION.md#box-contours-behind-perspective-grids), [45-degree grids](OUTPUT_VERIFICATION.md#diagonal-grids) with [compression near edges](OUTPUT_VERIFICATION.md#compression-near-diagonal-edges), [tilted grids](OUTPUT_VERIFICATION.md#tilted-grids) and [1/3 and 2/3 slopes](OUTPUT_VERIFICATION.md#shallow-and-oblique-grids) with [short runs confirmed by adjacent frames](OUTPUT_VERIFICATION.md#confirming-brief-runs-on-shifted-grids) and [grid tracking at clip boundaries](OUTPUT_VERIFICATION.md#grid-tracking-at-clip-boundaries), [rotated grids through fifths](OUTPUT_VERIFICATION.md#rotated-grids-through-fifths) with [contour checks](OUTPUT_VERIFICATION.md#contours-on-rotated-grids) and [nine-pixel stripes](OUTPUT_VERIFICATION.md#wider-rotated-stripes), [thin curves](OUTPUT_VERIFICATION.md#thin-curves-and-diagonals), [continuity across windows](OUTPUT_VERIFICATION.md#continuity-across-window-boundaries), [measured grid angles](OUTPUT_VERIFICATION.md#measuring-grid-angles-from-pixels) and [small arcs at a wide crossing](OUTPUT_VERIFICATION.md#small-arcs-at-a-wide-crossing) | Handle longer crossings and wider stripes obscuring opposite edges, isolated gaps beyond the [repeated grid breaks](OUTPUT_VERIFICATION.md#repeated-longer-breaks-in-grid-lines), irregular spacing in [clipped grids](OUTPUT_VERIFICATION.md#clipped-grid-stripes) and additional perspective angles, larger occlusions, shared intervals spanning four or more amplitude steps, multiple broadband layers and settings with more complex geometry. |
| P2.4 | [Desktop discovery priorities](DISCOVERY_FEEDBACK.md) and [three-delivery recovery tracking](DISCOVERY_FEEDBACK.md#repeated-production-deliveries) with [single named sound retries](DISCOVERY_FEEDBACK.md#single-named-sounds-after-encoding), [audio probes at the delivery frame rate](DISCOVERY_FEEDBACK.md#audio-probes-at-the-delivery-frame-rate), [gated tone calibration](OUTPUT_VERIFICATION.md#gated-tones-across-frame-rates), [strong attack and decay envelopes](OUTPUT_VERIFICATION.md#strong-attack-and-decay-envelopes), [broadband named sounds](OUTPUT_VERIFICATION.md#broadband-named-sound-calibration), [rapid stereo changes](OUTPUT_VERIFICATION.md#rapid-stereo-changes), [sound transitions](DISCOVERY_FEEDBACK.md#sound-transition-probes) with [consecutive misses](DISCOVERY_FEEDBACK.md#consecutive-sound-transitions), [joint mono and stereo probes](DISCOVERY_FEEDBACK.md#joint-audio-probes), [single channel probes](DISCOVERY_FEEDBACK.md#single-channel-probes), [per-channel sound discovery](DISCOVERY_FEEDBACK.md#sound-cells-across-channels) with [consistent sample rates](DISCOVERY_FEEDBACK.md#matching-the-delivery-sample-rate) and [synchronized frame sampling](DISCOVERY_FEEDBACK.md#sampling-video-and-sound-together) with [source clock checks](DISCOVERY_FEEDBACK.md#validating-the-source-video-clock), [300 named audio profiles](DISCOVERY_FEEDBACK.md#sound-presence-in-blended-windows), [visible transitions at window boundaries](DISCOVERY_FEEDBACK.md#visible-transitions-at-window-boundaries), weather, starfield, skyline, group, [lighting and finish](DISCOVERY_FEEDBACK.md#light-direction-probes) and [mirror probes](DISCOVERY_FEEDBACK.md#mirror-probes) | Measure sustained recovery on the desktop and evaluate longer sequences across a wider range of sound cells. |
| P3 | [Timed color edits](COMPOSITION.md#timed-solid-color-edits) including [sequences of up to six cuts, dissolves or wipes](COMPOSITION.md#sequences-of-solid-colors) and [directed groups](COMPOSITION.md) including [following](COMPOSITION.md#following-during-pans) and [orbits during pans](COMPOSITION.md#orbits-during-pans) with independent sound and motion timing, [switching a named sound between channels](COMPOSITION.md#switching-sides), [named collision chains of up to six balls](COMPOSITION.md#longer-chains-and-named-participants) with [optional timestamps](COMPOSITION.md#scheduling-collisions) and [decoded contact timing](OUTPUT_VERIFICATION.md#requested-contact-times), [timed crossings in four directions](COMPOSITION.md#timed-crossings) with [track continuity checks](OUTPUT_VERIFICATION.md#continuity-through-a-crossing), [static placement](COMPOSITION.md#placing-two-subjects) and [horizontal and vertical following with numeric spacing](COMPOSITION.md#following-a-subject), quoted subject names, orbits with [numeric radii](COMPOSITION.md#choosing-an-orbit-radius), [start angles](COMPOSITION.md#choosing-an-orbit-start-angle) and [timed motion](COMPOSITION.md#timing-an-orbit), [mixed paths and directional travel during camera pans](OUTPUT_VERIFICATION.md#mixed-travel-during-pans) and [sequential and simultaneous travel by up to six named subjects](OUTPUT_VERIFICATION.md#returning-subjects) with [shared-color ball and box pairs](OUTPUT_VERIFICATION.md#one-color-and-two-shapes) and [repeated colors in groups and orbits](OUTPUT_VERIFICATION.md#repeated-colors-in-groups-and-orbits) | General actors, complex occlusions, longer mixed action sequences and interactions beyond straight collision chains. |
| P4 | [Analytic studio](STUDIO.md) with a [daylight ocean](STUDIO.md#daylight-ocean), [starfield tracking](STUDIO.md#tracking-a-subject-in-space), [numeric ball diameter](STUDIO.md#ball-diameter), [projected box width](STUDIO.md#projected-box-width), [sized horizontal](STUDIO.md#sizing-two-subjects) and [vertical](STUDIO.md#vertical-pair-dimensions) ball and box pairs at rest and in motion, one-bounce reflections on smooth spheres and rotated box faces, a [decoded mirror pass](OUTPUT_VERIFICATION.md#mirror-box-pass), [hard and soft shadows](OUTPUT_VERIFICATION.md#hard-and-soft-studio-shadows) including [paired shadows](OUTPUT_VERIFICATION.md#paired-shadows) with [partial visibility](OUTPUT_VERIFICATION.md#partial-shadow-visibility), [warm and cool lighting](OUTPUT_VERIFICATION.md#warm-and-cool-studio-lighting), light direction on [spheres](OUTPUT_VERIFICATION.md#light-direction-on-a-sphere), [boxes](OUTPUT_VERIFICATION.md#light-direction-on-a-box) and [pairs](OUTPUT_VERIFICATION.md#lighting-on-two-subjects) including [independent moves and orbits](OUTPUT_VERIFICATION.md#lighting-during-independent-moves-and-orbits) and [box finishes](OUTPUT_VERIFICATION.md#box-finish) and [matte versus glossy appearance](OUTPUT_VERIFICATION.md#sphere-finish) on single spheres, [individual subjects in pairs](OUTPUT_VERIFICATION.md#finishes-in-pairs) and [orbiting spheres](OUTPUT_VERIFICATION.md#orbit-finishes) | Detailed geometry, environments, broader light transport, character motion and general photoreal video. |

Keep the local Core 4 running under the free Compose profile. The procedural render server handles directed production. The Worker manages the edge API and storage.

The [lit city skyline](OUTPUT_VERIFICATION.md#lit-city-skyline) and [mountain range](OUTPUT_VERIFICATION.md#mountain-ranges) have procedural backgrounds, decoded geometry checks and desktop discovery probes. [Directed landscape pans](OUTPUT_VERIFICATION.md#directed-landscape-pans) support [paired directional moves](OUTPUT_VERIFICATION.md#two-directional-moves-during-pans) or [two timed screen paths](OUTPUT_VERIFICATION.md#screen-paths-during-pans). The studio still needs three-dimensional environments.

---

## Phase 1: Expand Visual Vocabulary

**Goal:** Move from "gradient + one motion" to varied visuals and motion types.

| Task | Description | Status |
|------|-------------|--------|
| 1.1 | Add gradient types (vertical, radial, angled, horizontal) | Done |
| 1.2 | Add shape primitives (circle, rect) as overlay layers | Done |
| 1.3 | Add camera-style motion (zoom, zoom_out, pan, rotate) | Done |
| 1.4 | Support multiple layers (background + shape overlay) | Done |
| 1.5 | Extend keywords for gradient_type, camera_motion, shape | Done |
| 1.6 | Wire new params through interpretation → creation → renderer | Done |

**Success criteria:** Same prompt can produce different layouts; zoom/pan/rotate visible; radial and angled gradients work.

---

## Phase 2: Cinematography and Scene Structure

**Goal:** Think in shots and camera work; scenes with transitions.

| Task | Description | Status |
|------|-------------|--------|
| 2.1 | Shot types: wide, medium, close-up, POV | Done |
| 2.2 | Camera motion: static, pan, dolly, crane, handheld | Done |
| 2.3 | Transitions: cut, fade, dissolve, wipe | Done |
| 2.4 | Scene model: sequence of shots with duration and transitions | Done |
| 2.5 | Pacing control (slow/fast per segment) | Done |

**Success criteria:** Prompt → scene script with shots and transitions; video respects pacing.

---

## Phase 3: Lighting and Color as First-Class

**Goal:** Lighting and color drive mood and quality.

| Task | Description | Status |
|------|-------------|--------|
| 3.1 | Lighting model: key, fill, rim, ambient | Done |
| 3.2 | Color grading: LUT-style transforms, contrast, saturation | Done |
| 3.3 | Mood presets (noir, golden hour, neon, documentary) | Done |
| 3.4 | Keyword → lighting and grade | Done |

**Success criteria:** Same scene looks different under different lighting/grading.

---

## Phase 4: Content Layers (Text, Graphics, Diagrams)

**Goal:** Support information and narrative overlays.

| Task | Description | Status |
|------|-------------|--------|
| 4.1 | Text rendering: titles, subtitles, bullet points | Done |
| 4.2 | Graphics primitives: arrows, callouts, highlights | Done |
| 4.3 | Educational templates (concept → example → summary) | Done |
| 4.4 | Prompt parsing for "explain X", "tutorial about Y" | Done |

**Success criteria:** Educational/explainer videos with text and graphics.

---

## Phase 5: Narrative and Genre

**Goal:** Genre and story shape the whole video.

| Task | Description | Status |
|------|-------------|--------|
| 5.1 | Genre conventions (documentary, thriller, ad, etc.) | Done |
| 5.2 | Story beats: setup, development, climax, resolution | Done |
| 5.3 | Emotional arc: tension curves, pacing | Done |
| 5.4 | Templates per genre | Done |

**Success criteria:** Same system produces different "feel" for different genres.

---

## Phase 6: Sound

**Goal:** Audio that matches visuals and intent.

| Task | Description | Status |
|------|-------------|--------|
| 6.1 | Music: mood, tempo, genre selection | Done (in-house arrangement: deep_house/techno/ambient/cinematic) |
| 6.2 | SFX: transitions, emphasis, ambience | Done (event-synced bounce/impact + cut accents) |
| 6.3 | Sync: beats aligned with cuts and motion | Done (cut_times + scene-graph bounce timings) |
| 6.4 | Optional narration (offline vocal beds / local TTS) | Done (formant vocal bed; espeak if present — no cloud) |

**Success criteria:** Videos have appropriate audio; sync with cuts; bounce SFX on impacts; deep-house beds without external APIs.

---

## Phase 7: Higher Realism / Photoreal Path

**Goal:** Move toward **photoreal** output while still driving generation from user instruction + **named registry values** (not a fixed template catalog).

| Task | Description | Status |
|------|-------------|--------|
| 7.1 | 2.5D / depth: parallax, layered depth | Done — true multi-plane compositing when `depth_parallax` (z-grouped layers + atmospheric plates); legacy UV warp only as fallback |
| 7.2 | Asset libraries: textures, shapes, icons | Done — `get_asset_texture` wired into backgrounds/layers via setting→texture map |
| 7.3 | 3D primitives or external model integration | Partial — 2.5D parallax and material plates; no mesh/3D loader |
| 7.4 | Photoreal path that consumes the same interpreted instruction + registries | Partial — `src/photoreal` backend protocol + `enhanced` procedural stand-in (`render_engine=enhanced\|photoreal`); true generative/asset photoreal still pending (Video AI lab labels photoreal as stand-in) |

**Also wired (Aug 2026 Tier A–E):**
- A: `composition_balance` offsets layer framing; lighting `key/fill/rim/ambient` shades layers via fake normals
- C: soft contact shadows under props; material-specific texture/rim for tree/building/character/cloud
- E: `film_look` stack — depth map DoF, lighting-preset grain, camera motion smear (`src/procedural/film.py`); auto-on for `style=realistic|photoreal` or `depth_parallax`
- Enhanced HTTP path: `POST /render` accepts `engine=enhanced|photoreal` (720p + film/depth); Video AI lab select option **Enhanced**
- `composition_symmetry` now adjusts layer x (bilateral pulls center; asymmetric pushes out); contact shadows darken the background plane under props
- Timed educational beat overlays (`script_beats`); broader teach/lesson/learn prompts; music sections follow beat plan
- Film stack extended: vignette, tone curve, depth haze, soft bloom, chromatic aberration; key-light specular on materials; camera-coupled parallax
- Soft-edge AA on props/characters; brows/blush expressions; beat callouts; freeform → script_beats; beat-synced TTS hooks
- True cross-shot dissolve/wipe; rain/snow weather overlays; camera steadiness + handheld; motion_rhythm modulation; color temperature grade; transition-aware cut SFX; educational arrows; snow/street/park settings
- Tension curves wired; rain drip/forest rustle SFX; setting-tinted atmosphere; shot pan_range + extreme framing; multi-shot duration exact sum; educational spotlight; anime/minimal/abstract style grades; spin/flourish gags preserved
- Multi-shot time base: motion uses per-shot `t`, content (beats/entities/tension/weather) uses clip-global `t_content`; `spec_from_shot` keeps setting; beat-timed faces; adaptive transition length; music sections weighted by beat durations
- Balanced loops: skip color-family starvation; fidelity-weighted mini-scenes (setting/weather/educational/multi-beat); walk bob preserved (no auto spin/double_take on walks); melancholy→dark audio mood; compose bind-mounts `./src`+`./scripts`
- Continuous beat subjects (no fade-teleports); stable rain/snow particles; short educational teach copy; character walk limbs; ambient/cinematic section dynamics; text legibility plates
- Look-matching algorithms: Oklab palette blend/gradient lerp; keyframe easing from `motion_smoothness`; rule-of-thirds composition (shot-scaled); subject-locked camera (tracking/dolly vs random whip-pan); stronger anime/minimal/abstract grades


**Success criteria:** More realistic or asset-driven visuals when enabled; photoreal path uses the same prompt → registries → render contract.

---

## Implementation Order

Phases build on each other:

```
Phase 1 (visuals) → Phase 2 (structure) → Phase 3 (lighting) → Phase 4 (content)
                                                        ↓
Phase 7 (realism) ← Phase 6 (sound) ← Phase 5 (narrative)
```

---

## Design Principles

1. **Procedural-first (today)** — Generate from parameters; avoid black boxes; photoreal later on the same contracts.
2. **Knowledge in registries** — Colors, sounds, narratives, interpretations: primitives + named discoveries; D1 source of truth.
3. **Prompt controls values** — Interpretation maps input → registry elements creation uses.
4. **Layered architecture** — Intent → Director → Specialists → Renderer.
5. **Learn from output** — Loop continues to refine mappings and grow registries with non-gibberish names.
6. **Modular growth** — Each phase adds new specialists without breaking existing behavior.

---

## Part 2: Educational animated (Phases A–F)

This track outlines the path to **educational yet entertaining animated videos, 2 minutes long, with characters, script, and objects**. See also [INTENDED_LOOP.md](INTENDED_LOOP.md).

## Target capability

**Input:** User describes a topic and desired style.

**Output:** A 2-minute animated video that teaches a concept in an engaging way; has characters (even if simple/stylized); follows a script (intro → content → recap); uses objects/props to illustrate ideas; is entertaining, not dry.

## Current state vs goal

| Capability | Current | Target |
|------------|---------|--------|
| Duration | Up to 2 min (segment concat) | ✓ 2 min supported |
| Educational structure | Templates, text overlay | ✓ Partial |
| Visual style | Abstract gradients, motion | Animated characters, objects |
| Characters | Stylized 2D head/body + walk keyframes | Characters with simple animation |
| Objects/props | Scene-graph props (tree/building/cloud/…) | Discrete objects, props |
| Script | Prompt → single interpretation | Multi-scene script with dialogue |
| Entertainment | Genre, pacing, tension | Characters, humor, narrative arc |

## Phase A: Domain coverage (Done)

Every domain from INTENDED_LOOP is represented in prompts and interpretation (color, motion, lighting, camera, composition, temporal, audio, narrative). Prompts and specs use all domains; the loop explores the full primitive space.

## Phase B: Multi-scene educational structure

**Goal:** 2-minute videos with clear educational flow (intro → concept → example → recap).

| Task | Description | Status |
|------|-------------|--------|
| B.1 | Script template: 4–6 beats (hook, concept, example, recap) | Done |
| B.2 | Duration allocation per beat | Done |
| B.3 | Beat-specific pacing | Done |
| B.4 | Text overlays per beat | Done — timed `script_beats` on SceneSpec; renderer picks text by `t` |
| B.5 | Prompt: "explain X in 2 minutes" → structured script | Done — explain/teach/lesson/learn/how-to + genre educational; duration extract honors minutes |

## Phase C: Object/entity primitives

**Goal:** Discrete objects and props before characters (entity model, object library, place in scene, object animation). **Status:** Done for core path — scene graph layers (circle/rect/arrow/character) with keyframed trajectories + bounce→SFX; D1 `learned_entities` (migration 0021) + discovery sync + for-creation return.

## Phase D: Character system

**Goal:** Simple characters that can appear and move (primitive, animation, placement, expression). **Status:** Core done — stylized head+body + walk-cycle keyframes; expression faces (happy/sad/angry/calm/excited/nervous) and personality-modulated walk bob.

## Phase E: Script parsing

**Goal:** User provides a script; system breaks it into scenes and actions. **Status:** Done — free-form `then` / `→` clauses now fill `script_beats` + `music_sections` + overlays; educational + mini-scene paths already did.

## Phase F: Entertainment layer

**Goal:** Make educational content engaging (humor/tone, character personality, visual gags, pacing variation). **Status:** Advanced — beat-timed expressions/gags, callout rings on concept/example, brows/blush faces, soft-edge AA, prop upgrades (multi-canopy trees, flickering windows, soft clouds), beat-synced TTS when espeak present.

## Educational implementation order

Phase A (done) → B → C → D → E → F. The foundation (origins, interpretation, creation, loop) is in place; phases B–F add structure, objects, characters, script, and entertainment.
