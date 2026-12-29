# Independent output verification

Production Python renders decode the final muxed MP4 after sound and video assembly. The verifier reads the original brief and duration, using registry bindings only to translate named colors and sound cells into numeric targets. It never uses planned keyframes, scheduled contacts, declared evidence tiers or renderer scores as measurements. Discovery renders skip this step. A report does not promote registry evidence or block delivery.

## Reading a result

The Video AI lab shows checks with each procedural download. Open the measurements for the observations and thresholds. The renderer returns a bounded JSON header named `X-Motion-Verification`. The Worker forwards it only for the matching plan ID. The web job bridge and CLI log JSON and the Python generator keeps `last_verification` in memory. Node recipe renders do not have this verifier.

A failure takes precedence over unsupported checks. Any unsupported check prevents a pass, including unrecognized prompt content. A verifier exception returns an error report. Missing video or audio is a failure, even for a silent request. Long clips over 60 seconds are unsupported. Reports include no raw prompt text.

## Measuring existing files

Run these commands from the repository root.

```sh
python -m scripts.verify_output clip.mp4 --prompt "A solid red frame. No motion. Silent." --duration 2
python -m scripts.verify_output clip.mp4 --plan preview.json
python -m scripts.verify_output --suite briefs.json
```

The suite file is a JSON array with one original brief per delivered clip. Paths are relative to the suite. Keep held-out briefs separate from discovery inputs. Supply the preview for named registry values. The command exits successfully only when all briefs pass. Failed, missing and unsupported deliveries remain in the denominator.

```json
[
  {"video":"first.mp4","prompt":"A red ball bounces twice to the right with progressively quieter impact sounds. Fixed camera.","duration":2},
  {"video":"second.mp4","plan":"second-plan.json"}
]
```

## Measurement boundaries

These thresholds target the current constant-frame-rate procedural renderer. They are regression checks, not general visual understanding.

* Count decoded frames against requested duration times media FPS. Check decoded audio length within 50 ms or one frame, whichever is larger.
* Read every frame on a spatial grid with maximum side 320 samples. Record the stride. Require at least 99% of samples in every solid frame within eight RGB levels per channel. Stillness requires maximum adjacent-frame mean channel change below one.
* Track one saturated, approximately circular patch by hue, density and shape. Missing detections fail continuity. Require horizontal displacement of at least 10% of frame width. Count downward excursions with rebounds of at least 4% of frame height. This does not establish object identity, exact shaded RGB or multi-actor interactions.
* For fixed cameras compare the textured background with the first frame outside both subject boxes. Allow mean channel drift up to five. Blank backgrounds are inconclusive. Moving scenery and lighting can confound the check.
* Decode mono PCM at 44.1 kHz. Silence allows a peak of one int16 unit. Group active 10 ms blocks into impact events, compare event onsets to observed contacts within one frame, and check strict decreases in event energy when requested. The detector assumes isolated impacts without competing music.
* For a named sound.L1 cell remeasure RMS, frequency band, spectral flatness, attack and zero-crossing bins per frame. Report individual match fractions and require a joint match on more than half the frames. A correct frequency alone is insufficient. Semantic sound identity and unsupported narrative requests remain unverified.

## Acoustic regression example

The Glass Chime fixture binds the alias to `s2.08-4-0-1-0`. A continuous carrier put the dominant frequency in the desired band but crossed zero too often. The synth now tests short tonal bursts over a quiet fundamental when ordinary candidates miss a tonal cell with a low crossing rate. The verifier and its thresholds stay independent of that search.

In a local two-second H.264/AAC render at 24 fps with seed 42, the four-registry bouncing ball example improved from 0 to 39 of 48 decoded frames matching all five bins. An isolated solid frame with that sound matched 47 of 48. Codec and mix changes can affect these results. The measurements do not establish whether a listener would recognize a glass chime.

Run `python -m pytest tests/test_verification.py tests/test_registry_catalog.py tests/test_sound_v2_synth.py` for independently encoded counterexamples, real HTTP delivery, acoustic checks and discovery isolation.
