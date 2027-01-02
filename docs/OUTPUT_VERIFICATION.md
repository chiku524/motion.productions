# Independent output verification

Production Python renders decode the final muxed MP4 after sound and video assembly. The verifier reads the original brief and duration, using registry bindings to translate named colors, sound cells and setting phrases into testable targets. It never uses planned keyframes, scheduled contacts, declared evidence tiers or renderer scores as measurements. Discovery renders skip this step. A report does not promote registry evidence or block delivery.

## Reading a result

The Video AI lab shows checks with each procedural download. Open the measurements for the observations and thresholds. The renderer returns a bounded JSON header named `X-Motion-Verification`. The Worker forwards it only for the matching plan ID. The web job bridge and CLI log JSON and the Python generator keeps `last_verification` in memory. Node recipe renders do not have this verifier.

A failure takes precedence over unsupported checks. Any unsupported check prevents a pass, including unrecognized prompt content. A verifier exception returns an error report. Missing video or audio is a failure, even for a silent request. Long clips over 60 seconds are unsupported. Reports include no raw prompt text.

When the brief requests a supported finish or lighting control, the Python report includes `appearanceRequest`. It records the requested controls, ordered RGB triples and a boolean per subject indicating a box. A mirror orbit lists only the colored mover in the palette. Its white mirror still has a shape entry. These are the inputs to the checks. The measured evidence stays in `checks`. [Balanced retries](DISCOVERY_FEEDBACK.md#moving-studio-retries) compare the request with their queued target before crediting a pass.

## Alternate media tracks

The Python renderer delivers one video stream and one audio stream. Verification checks their counts during the existing ffprobe timing passes. Multiple video tracks leave `video_streams` unsupported and stop visual scoring. Multiple soundtracks leave `audio_streams` unsupported and stop sound scoring. The report records the observed count and the expected count of one. An earlier failed check still takes precedence. A single audio stream can contain multiple channels.

Previously a silent blue clip passed even when the player default was a second video showing red or a second soundtrack playing a 440 Hz tone. Both files also supplied 12 audio observations during a short synchronized discovery read. We tested 45 two-second H.264/AAC clips at 12, 24 and 60 fps using mono, stereo and 5.1 audio. All nine single-track pairs passed. All 36 files with an alternate video or audio track were unsupported whether the first or second track was marked as default. The check cannot select a preferred language or angle. It also counts a cover image reported as video.

## Video display geometry

The verifier and synchronized discovery reader inspect the stream before opening the video decoder. The existing ffprobe timing pass also reads the sample and display aspect ratios, field order and display matrix. A file with non-square pixels can show an ellipse even when the decoded samples form a circle. Interlaced fields can represent two instants within a single frame, invalidating the motion and sound alignment assumptions.

A declared sample aspect ratio must be 1:1 and a declared display ratio must agree with the stored width and height. The project’s native MP4s can omit those ratios. Explicit interlacing, scaling, shear, translated matrices and arbitrary-angle rotations produce an unsupported `video_geometry` check before prompt scoring. FFmpeg applies ordinary right-angle turns and reflections to the pixels before measurement. This checks stream metadata only. Missing aspect or field-order declarations cannot expose an incorrectly tagged source, and the verifier does not measure per-frame geometry changes.

Previously the same bouncing ball passed when remuxed to twice or half its intended width. An interlaced version also passed. After the change we tested 66 two-second H.264/AAC files from a rightward ball brief across both renderers at 12, 24 and 60 fps. All 12 native or explicitly square-pixel controls passed. All 36 stretched, interlaced or 30-degree variants were unsupported. The 18 quarter-turn, half-turn or horizontally mirrored versions failed the requested motion after decoding. Separate tests changed only the MP4 track matrix to check translation and shear.

## Video presentation timing

The verifier assumes constant cadence when relating frame numbers to motion, impacts and sound changes. It uses FFmpeg in passthrough mode to decode each frame once. The `video_timing` check uses ffprobe to read presentation timestamps from the sole video stream. It sorts them into display order because H.264 can encode frames out of order. The packet count must match the decoded frame count. Relative to the stream's rational average frame rate, each presentation time must be within 0.1 frame of a uniform schedule starting at zero. The report identifies the largest deviation and its zero-based frame index.

This check targets the project's H.264 MP4 format with one packet per frame. Variable-rate clips outside the tolerance fail. Missing timestamps or ffprobe leave timing unsupported. In either case the verifier stops before scoring prompt fidelity, so registry retries cannot be triggered by a misleading timeline. Use FFmpeg with `-fps_mode passthrough` support.

We tested two-second solid blue clips with silent audio at 12, 24, 30, 60 and 30000/1001 fps. Three edits gradually advanced or delayed frames, reaching offsets of −1.4, +1.4 or +0.4 frames at frame eight and returning to the original clock by frame 16. Earlier checks passed 10 of these 15 edits. All 15 now fail timing despite retaining the expected frame count. All five controls passed. A separate sweep with B-frames enabled passed at all 49 integer rates from 12 to 60 fps and at 24000/1001, 30000/1001 and 60000/1001 fps. Uniform timestamps alone cannot detect a repeated image or prove that the requested event occurred.

After a successful timing check, the report and event scoring use the stream's average rate calculated from its numerator and denominator. For example, 24000/1001 fps appears as approximately 23.976024. Using 23.98 to slice the PCM instead would shift some sound cell measurements. [Synchronized discovery](DISCOVERY_FEEDBACK.md#validating-the-source-video-clock) uses the same rate.

## Audio presentation timing

Before scoring sound, the verifier uses ffprobe to read decoded audio blocks from the first audio stream. Starting at the first block's presentation time, it adds each block's sample count at the source rate. Every subsequent block must begin within one sample of the accumulated time. The `audio_timing` check gives the zero-based block index with the largest error, the deviation in samples and the source rate. Missing timestamps leave timing unsupported. A discontinuity stops sound scoring because a PCM array indexed by sample count can hide gaps or overlaps.

An initial offset is allowed. The resampler preserves it for the duration, silence, cell and impact checks. This test covers internal timing consistency. A signal shifted within a continuous stream can still fail a requested cue or contact time.

We tested 30 two-second H.264 clips with AAC and ALAC audio at 22.05, 44.1 and 48 kHz. Each combination had an unchanged control, a 25 ms initial offset, a 7 ms or 125 ms gap at one second and a gradual delay peaking at 30 ms. All 12 controls and initial offsets passed. All 18 internal edits failed timing. Duration alone previously caught only the six 125 ms gaps. At 44.1 kHz the 7 ms edit created a 308-sample discrepancy in both codecs. These trials used silent tracks. Separate regression tests apply the smaller gap and gradual delay to two audible impacts and verify that neither clip supplies [discovery evidence](DISCOVERY_FEEDBACK.md#matching-the-delivery-sample-rate).

## Timed color edits

For a [cut or dissolve](COMPOSITION.md#timed-solid-color-edits), the verifier independently reads the transition and times from the prompt. Registry values supply the two RGB endpoints. The `color_edit` check compares every decoded frame's mean RGB with the requested color at its presentation time. Each channel must be within eight levels. The `field_uniformity` check separately requires at least 99% of each frame's pixels to fall within eight levels of its rounded mean on all channels. A split red and blue frame substituted at the midpoint of a dissolve passed the mean check and failed uniformity.

We rendered a red field changing to the local Deep Ocean Blue alias at 0.75 seconds, using both a cut and a half-second dissolve. All eight two-second H.264/AAC deliveries at 12, 24, 30 and 60 fps passed. The largest channel error was 3.361 levels. All eight failed when rescored for a 0.5-second start. At 24 fps, clips using two color aliases and a named sound also passed. The separate `color_edit_timing` check measures when the mean first leaves the initial field and last differs from the final field by more than 0.75 levels on any channel. A cut must switch on the first frame at or after its cue. A dissolve must show an intermediate frame, with neither hold ending prematurely when read from its nearest clip boundary. Rounding can extend a hold into the ramp. The allowance is one frame plus the time needed to traverse four RGB levels on the channel with the greatest decoded change. Small shifts within that allowance may go undetected. Noise in the held fields can also trigger timing failures.

At 256×144 we tested four endpoint pairs at 12, 24, 30 and 60 fps. All 16 cuts at 0.317 seconds passed, and all 32 one-frame shifts failed. All 16 dissolves from 0.25 to 1.75 seconds passed, as did 48 more with randomized low-contrast endpoints and fractional start times. Moving the requested dissolve three frames earlier or later produced 24 scorable controls. RGB alone accepted 14 of them. Timing rejected all 24. The eight shifted 12 fps cases lacked a visible hold at one end and remained unsupported.

### Directional color wipes

A wipe and a dissolve can have the same frame means. For a [directional wipe](COMPOSITION.md#timed-solid-color-edits), the verifier measures how many rows or columns are closer to the incoming color on the channel with the greatest contrast. The `color_edit_timing` check compares that distance to the requested linear travel at every presentation time, allowing two pixels of error. The `wipe_fields` check requires at least 99% of pixels outside a two-pixel margin on each side of the measured edge to match the correct endpoint within eight RGB levels per channel. A reversed wipe can pass the mean and distance checks but fails spatial order.

We encoded 64 two-second 256×144 H.264/AAC clips with four endpoint pairs, four directions and rates of 12, 24, 30 and 60 fps. All passed. The worst measured edge error was 0.978 pixels and the largest mean channel error was 3.312 levels. All 192 controls failed when rescored for the opposite direction, a two-frame delay or a dissolve. These checks cover one straight boundary between solid fields. They can miss changes within the seam tolerance, especially for slow wipes.

### Solid color sequences

For [two to six cuts, dissolves or wipes](COMPOSITION.md#sequences-of-solid-colors), `color_sequence` compares every decoded frame mean with the scheduled RGB value, allowing eight levels per channel. The separate `field_uniformity` check requires at least 99% of pixels within eight levels of each frame mean outside wipes. For cuts and dissolves, `color_sequence_timing` compares the observed endpoint holds and change frames with the cue. It reports frame numbers from the start of the clip. A missing intermediate hold or a dissolve or wipe shorter than three frame intervals leaves the sequence unsupported.

All 24 local two-second H.264/AAC clips passed at 256×144 and 1280×720 across 12, 24, 30 and 60 fps. We tested three cuts, a cut between two dissolves and a dissolve between two cuts. Moving one requested cue by 0.15 or 0.2 seconds failed timing on all 24 files. Four additional 160×96 clips returned to the Bright Ember alias after Deep Ocean Blue and green while Glass Chime continued playing. For each wipe, the timing check measures the boundary through both adjacent holds and the transition, allowing two pixels of error. The separate `wipe_fields` check tests spatial order using the [single wipe criteria](#directional-color-wipes).

All 24 additional two-second H.264/AAC files passed at the same sizes and frame rates. A rightward wipe and an upward wipe surrounded a cut, dissolve or leftward wipe. Reversing either outer direction in the brief failed spatial order in all 48 comparisons. Delaying the final cue by 0.125 seconds failed timing on all 24 files. Requesting a final dissolve instead failed uniformity on all 24. These checks cover straight edges between solid colors. Edits between actor scenes remain open.

## Registry alias checks

The verifier resolves each explicit sound name against its complete cue, regardless of binding order. End the cue with a comma, semicolon, sentence punctuation or the end of the prompt. A single cue needs one matching sound.L1 binding with all five integer bins in range. Repeated cues may reuse a consistent mapping. A duplicate binding for a single cue yields `ambiguous_sound`. A missing or malformed cell leaves the cue unsupported. Words in that cue cannot supply a subject or color.

Named color aliases need three numeric channels between 0 and 255. A malformed value yields `invalid_rgb`, even when the alias ends in a familiar color like Blue. For supported settings, semantic and interpretation bindings for the same phrase may agree. If they disagree, `ambiguous_setting` replaces the setting measurement. These checks cannot validate the underlying registry entry or identify a missing alias without a binding.

A one-second MP4 with Deep Ocean Blue and Glass Chime still passed with an unrelated Copper Tone binding listed first. Assigning a second cell to Glass Chime returned unsupported in both orders. Two 24-frame weather clips passed with agreeing aliases for Winter Veil and Cloud Burst. Conflicting rain and snow mappings returned unsupported in all four orderings. A separate replay of 70 previously passing local clips yielded 69 passes and one previously observed named-sound window failure.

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
* Use a tracking grid with a maximum side of 320 samples and record its stride. Check [solid color and stillness](#solid-color-and-stillness) at full resolution.
* Track one saturated disk or box by hue, density and silhouette. Missing detections fail continuity. Require displacement of at least 10% of frame width for left or right and 10% of frame height for up or down. Count downward excursions with rebounds of at least 4% of frame height. This does not establish object identity, exact shaded RGB or multi-actor interactions.
* For fixed cameras compare the textured background with the first frame outside the subject bounds. Allow mean channel drift up to five. Blank backgrounds and incomplete tracking of a single subject are inconclusive. Moving scenery and lighting can confound the check.
* Decode PCM at 44.1 kHz. [Silence and impacts](#silence-and-impacts-across-channels) use every channel of the sole audio stream. Group active 10 ms blocks into impact events, compare event onsets to observed contacts within one frame, and check strict decreases in event energy when requested. The detector assumes isolated impacts without competing music.
* For a named sound.L1 cell remeasure RMS, frequency band, spectral flatness, attack and zero-crossing bins per frame. Require all five to match together on more than half the frames both overall and in each roughly one-second window. A correct frequency alone is insufficient. Semantic sound identity and unsupported narrative requests remain unverified.

## Solid color and stillness

The verifier compares every decoded pixel with the requested primitive, literal RGB or named color. A solid frame requires at least 99% of its pixels to match within eight levels on all three channels together. Stillness requires mean absolute channel change below one for every consecutive frame pair. These tolerances allow small codec errors, subtle shifts and very small defects.

The report's `pixelStride` describes the tracking grid. The separate `fullFrame.pixelStride` is one. For solid fields, `lowestCoverageFrame` identifies the first frame with the worst coverage. When any change occurs, `largestChangeFrame` identifies the second frame of the pair with the largest change. Both indices start at zero. The verifier compares identical frames byte for byte and processes changed frames in strips to limit temporary memory.

A two-second 1280×720 H.264 render of the local registry color Deep Ocean Blue (14, 70, 121) passed with 100% coverage and zero change across 48 frames. Independent 640×360 tests placed defects on odd columns. The earlier two-pixel grid missed all of them. The full scan distinguished a one-frame flash on seven columns (98.91%, fail) from five columns (99.22%, pass). A subtler flash on every odd column kept 100% color coverage but failed stillness with a mean change of 2.5.

At 1280×720, a similar H.264 test changed every fourth column on frame 6. Coverage fell to 75% and the largest mean change reached 16.251. Both diagnostics identified frame 6. A permanent stripe pattern failed color and passed stillness.

## Weather settings

The verifier recognizes rain and snow directly or through a semantic or interpretation binding with target `setting`. It measures visible motion in the delivered frames. The binding supplies only the requested setting. Sound effects and unrelated narrative intent remain outside this test.

The detector samples a central crop up to 480×320 at native resolution. It finds narrow rain streaks or compact snowflakes using local contrast. It compares downward motion at plausible speeds against upward and stationary matches. At least 60% of adjacent frame pairs in **each** roughly one-second window must show falling particles. The observed score is the lowest window fraction. The check requires at least six frames, a height of 120–1,080 pixels and 12–60 fps.

Two local 320×192 clips at 24 fps used the test aliases Winter Veil (interpretation, snow) and Cloud Burst (semantic, rain). All 47 adjacent frame pairs in each clip showed the expected motion. Regression tests reject swapped settings, reversed motion, frozen frames and a frozen second half. Results depend on contrast and particle size. Other falling patterns can resemble precipitation.

The report's `weatherRequest` gives the resolved setting and any single foreground subject's RGB, box flag and direction. The [balanced worker](DISCOVERY_FEEDBACK.md) uses these values to match a retry with the request. Falling motion and subject visibility are scored separately from decoded pixels.

At 256×144 many narrow rain streaks disappeared during encoding. For frames under 288 pixels tall the procedural renderer now draws two out of three streaks two pixels wide and uses lengths from 9 to 13 pixels. Rain has a minimum of 64 streaks. The detector and its thresholds are unchanged.

At seed 8, two-second H.264 clips with an RGB (240, 48, 18) registry alias improved from 0/24 to 24/24 rain passes. The 24 snow controls passed before and after. Each set included both shapes, all four travel directions and 12, 24 and 60 fps. With a semantic alias for rain or an interpretation alias for snow, all 48 deliveries passed at default size and all 48 passed with an explicit 18% width or diameter. Rescoring these 96 files for the other setting failed every time. Other palettes, resolutions and seeds can affect contrast.

### Weather behind a studio subject

Moving edges on a glossy cube can look like falling streaks. Two snow clips passed an incorrect rain request when the verifier counted marks on a cube moving down at 24 fps or right at 60 fps. For a tracked single subject, it now maps the sampled bounding box back into the native crop and excludes particle starts inside or immediately adjacent to it. The margin accounts for the contrast samples and vertical streak length. Heavy foreground coverage can leave too little visible weather for a pass.

All 48 two-second [studio weather](STUDIO.md#rain-and-snow) deliveries passed at 256×144 with seed 8. They used a glossy RGB (240, 48, 18) ball or cube moving in four directions, warm light from the right, fixed camera, semantic rain or interpretation snow aliases, and 12, 24 or 60 fps. Four rightward 1280×720 deliveries at 24 fps also passed. All 52 failed when rescored for the opposite weather. These measurements cover a single foreground subject.

### Weather and impact timing

The verifier recognizes a visual setting alongside an explicit impact cue. It still treats “rain sounds” as an audio description. For a fixed camera, it excludes detected streak and flake pixels in the reference and current frame from the drift measurement. It maps each mark from the native crop to the sampled camera grid. The existing texture, visible area and mean drift limits still apply.

In [timed weather shots](COMPOSITION.md#bounces-in-rain-or-snow), 12 of 48 clips failed the background check when precipitation counted as camera drift. After excluding detected marks all 48 passed and all 48 opposite-weather requests failed. The two-second H.264/AAC clips used 256×144, seed 8, an 18% diameter, two or three contacts in either horizontal direction, progressively quieter impacts, rain and snow aliases, both renderers and 12, 24 and 60 fps. At 24 fps, delaying the soundtrack by 125 ms failed impact timing in four clips. Brightening the second half failed the camera check on all four. Heavy precipitation can obscure the background needed for measurement.

### Two moving subjects in weather

Try “A glossy red cube moves down, while a matte blue ball moves up in the snow. Warm light from the right. Fixed camera.”

A descending cube and rising ball in snow previously passed an incorrect rain request at 24 fps. The verifier now excludes every detected foreground box when collecting precipitation evidence. In the same clip the rain check failed and snow passed. A large group can leave too little visible background to measure precipitation.

For two straight moves, `trackRequest` records the requested colors, shapes and directions in order, whether the moves happen together, and any precipitation or camera pan. The separate `two_subjects`, `direction_1`, `direction_2` and `motion_timing` checks depend on decoded frames. For sequential moves the timing check includes the expected handoff frame.

All 96 two-second H.264 deliveries passed locally. The first actor was a registry-colored ball or cube moving right or down. A blue ball moved in the opposite direction either simultaneously or after 0.75 seconds. Tests covered procedural and studio rendering, rain and snow aliases and 12, 24 and 60 fps at 256×144. Studio shots used glossy and matte finishes with warm light from the right. Scoring each clip against the opposite weather failed in all 96 cases. These tests used seed 8 and separate travel lanes.

## Single subject travel

For a single subject moving left, right, up or down, the verifier measures progress along the requested axis in every decoded frame. During a horizontal camera pan it adds the measured camera offset to each horizontal position. A missing track or camera offset leaves direction unsupported. The existing direction result reports net displacement. The top-level `travel` object gives the largest backward excursion and forward step, their zero-based frame numbers and the forward step limit.

The subject must advance at least 10% of the corresponding frame dimension. A retreat of more than 2.5% from the furthest position fails, even if the subject recovers. A forward step can cover at most one sixteenth of that dimension or three times the average net step, whichever is larger. At 256×144, a box emerging from a matching 24-pixel stripe shifted its apparent center by 5.86% in one frame. The minimum allowance accommodates that measurement error. Explicit vertical bounces retain the net displacement and separate contact tests because they reverse on purpose.

In six independently encoded two-second 256×144 clips at 24 fps, an upward-moving cube and a rightward-moving ball each followed three routes with identical endpoints. Smooth motion passed with a maximum step of 1.74% in both clips. The verifier rejected retreats of 12.15% and 11.79% at frame 28 and jumps of 59.72% and 58.53% at frame 24. The mountain camera pan passed in all three ball clips. Previously the endpoint check accepted all four altered routes.

Short pauses and small jumps within the limits can pass. These checks do not establish exact speed, constrain motion on the other axis or establish identity through an occlusion. Use a timed path to specify intermediate positions.

## Bounce requests

For a colored bouncing ball, `bounceRequest` records the resolved RGB triple, any requested count and direction, and the impact, decreasing volume and silence controls. An omitted count or direction is null. The verifier measures vertical excursions of at least 4% of frame height followed by a rebound of at least 4%. It records contact frames independently of the planner. When impacts are requested it compares audio onsets to those contacts within one video frame. Decreasing energy needs at least two events. The contact check cannot establish the physics of the flight between contacts.

We tested 48 two-second 256×144 clips using a registry color of RGB (240, 48, 18), one to three contacts, left and right travel and 12, 24, 30 and 60 fps. Half used the procedural engine and half used the studio with a glossy sphere under warm light from the right. All passed with impact sounds, including decreasing energy for the two- and three-contact clips. Rescoring the same files with a different count failed all 48 count checks. Reversing the request failed all 48 direction checks. All 16 additional silent clips passed at 24 fps with the count omitted or set to one, two or three, with and without rightward travel.

### Timed bounce verification

For [scheduled bounces](COMPOSITION.md#timed-bounces), `bounce_timing` compares each detected contact with the requested second rounded to the nearest presentation frame. A pass requires the correct count and at most one frame of error at each contact. Missing tracks and schedules with fewer than three frame intervals at either end or between contacts leave timing unsupported. Audio synchronization is measured separately against the visible contacts.

A nearly level rebound at 60 fps originally put the deepest sample one frame late, 1.8 frames after the measured sound onset. The verifier now takes the middle of the contiguous samples within one sampled pixel of the deepest point, looking up to two frames to either side and breaking ties toward the earlier frame. Neither the requested time nor the audio onset enters that estimate.

All 48 local two-second 256×144 H.264/AAC clips passed. The sweep combined studio and procedural rendering, a private color of RGB (240, 48, 18), left and right travel and 12, 24, 30 and 60 fps. Contacts were requested at 0.75 seconds, at 0.5 and 1.5 seconds, or at 0.375, 1 and 1.625 seconds. The largest audio offset was 0.8 frames. Moving the first requested contact three frames later failed timing on all 48 files. The evidence covers these arcs and cannot establish exact subframe timing.

## Daylight ocean

For “Ocean waves. Fixed camera.” the verifier measures the decoded image on the existing tracking grid. Both dimensions must reach 90 samples. It finds a broad downward brightness edge between 22% and 56% of picture height, with smooth bright sky above and darker blue water below. On both sides of the surface, ripples must vary more rapidly across rows than along them.

After subtracting the mean brightness of each visible row, the verifier requires coherent changes between adjacent frames in all three horizontal sections. At least 80% of comparisons must pass in every roughly one-second window, with at least six frames overall. The fixed camera check compares the measured horizon row and textured sky against the first view. It allows mean sky brightness drift up to five levels. Missing sky texture leaves that check unsupported. These cues can also appear in synthetic patterns and other bodies of water. They cannot establish geographic location, depth or physical wave height.

The initial detector sometimes mistook a bright crest for the horizon. Selecting the first broad edge and reducing glare at grazing angles restored the stable sky. At 256×144, 18 two-second H.264/AAC clips passed across both engines, seeds 8, 42 and 222, and 12, 24 and 60 fps. Another 48 studio trials covered seeds 0–23 at 12 and 60 fps. Eight 1280×720 clips covered both engines and seeds 8 and 42 at 12 and 24 fps. All trials used semantic or interpretation aliases and failed a mountain rescore.

Independent synthetic clips rejected frozen water, a half-second freeze crossing a window boundary, random phase flicker and uniform pulsing. Moving the sky while retaining coherent waves passed the ocean check and failed the fixed camera check.

### Water behind a subject

For a single tracked ball or box, exclude its measured bounds and a three-sample border from horizon, sky and ripple measurements. Each row must retain at least 60% of its samples. Compare only pixels visible in both frames and subtract each row’s mean over that shared area. At least a quarter of each water section must remain visible. This prevents a moving subject from creating apparent waves over a frozen picture. For a fixed camera the verifier needs at least half of the sky visible in both the first and current frames. A large subject can leave too little evidence.

At 256×144, 48 two-second H.264/AAC clips passed across both engines, two shapes, four directions and 12, 24 and 60 fps. Four additional upward moves passed at 1280×720 and 24 fps. A separate 48-clip studio sweep added a 22% size, a right key light and matte or glossy finishes. Initially four vertical moves missed the sphere diameter. Adding diffuse daylight from below brought all 48 within the existing tolerances. All 100 clips failed an opposite-direction rescore. These sweeps used seed 8, an alias resolving to #f03012 and semantic or interpretation aliases for the ocean. A synthetic moving obstruction over frozen ripples failed the motion test while leaving sky drift at zero.

### Water behind two subjects

The verifier masks both measured silhouettes using their bounding boxes plus a three-sample margin. It applies the existing visible-area thresholds to the union. Only water visible in both adjacent frames contributes to motion. The sky comparison uses common pixels between the first and current views. Moving two colored patches across a synthetic frozen ocean failed the wave check with zero measured sky drift. The verifier rejected a pair whose combined width left less than 60% visible on a row.

All 54 two-second trials at 256×144 passed. They covered 12, 24 and 60 fps, simultaneous moves, a timed handoff, following, an orbit, placement and paired percentage paths. Both engines rendered the six scenes and the studio repeated them with a glossy ball, matte cube and right key light. The six lit studio scenes also passed at 1280×720 and 24 fps. All 60 failed a snow rescore. The sample used seed 8, one registry color resolving to #f03012, a green cube, and semantic or interpretation aliases for ocean. Large occlusions and other color combinations remain less tested.

## Directed landscape pans

Try “City. Camera pans right.” or “A red ball moves right in a mountain setting. Camera pans left.” The planner locks the pan direction for a single blended shot. Each of up to two subjects can follow a percentage path or move in a specified direction. The procedural camera covers 14% of the frame width over the shot. A photoreal request falls back to enhanced procedural rendering. Conflicting directions or unsupported scenes produce planning warnings.

The verifier reads the direction from the prompt and locates two strips of the first frame in each subsequent decoded frame. It compares brightness profiles across eight horizontal bands and allows the scenery to shift up to 20% of the width in either direction. A rightward camera move shifts the scenery left. The strips must agree within 1.5% of the frame width or two sampled pixels, whichever is larger. Repeated patterns, weak matches and fewer than six frames can leave the check unsupported.

The report gives progress in the requested direction at thirds of the clip, the largest backward excursion and the largest forward step. A pass requires at least 8% net travel, at least 1.5% in each third and at most 2% backtracking. A single forward jump may cover at most 2.5% of frame width or three times the average step, whichever is larger. A moving background can mimic camera movement. These measurements do not establish physical camera position or depth.

A two-second 1280×720 H.264 clip used the interpretation alias “Evening District” for city. The rightward pan reached 4.7%, 9.1% and 13.8% of frame width, with no measured backtracking. Its weakest skyline window matched 24/24 frames. Independent mountain fixtures reject stationary footage, a single jump, a sequence of large steps and a brief reversal.

### Measuring subject travel during a pan

The verifier masks the detected subject in both the first frame and the current frame. For each possible shift it compares only the landscape samples visible in both views. At least half of each strip must remain usable. A lost track leaves the camera check unsupported. The direction check measures horizontal displacement relative to the landscape by adding signed camera travel to the displacement on screen. A subject must move at least 10% of frame width in the requested direction relative to its surroundings.

In a two-second 1280×720 test using the setting alias “Alpine Divide”, the red ball moved right by 82.2% of screen width during a 13.8% left pan. The measured travel relative to the mountains was 68.4%. An independent test held the ball fixed against the mountains. It moved left on screen during a right pan, but its measured travel relative to the terrain was below 1%. The camera check passed and the requested leftward subject motion failed.

At 320×192 and seed 42, all eight combinations of two shapes, two settings and two pan directions passed for rightward travel. For vertical travel, the check compares the vertical displacement directly because the camera moves horizontally.

### Two directional moves during pans

The verifier removes the measured camera offset from horizontal travel at every frame before checking each subject's direction, start and stop times and simultaneous movement. A missing camera offset leaves those measurements unsupported. An independent test pans across two stationary objects. Both move left on screen by more than 10% of frame width. The camera check passes while both leftward moves and their requested overlap fail.

A two-second 1280×720 H.264 render used the mountain alias Alpine Divide and a leftward pan of 13.8%. The red ball traveled 83.6% of frame width rightward on screen and 69.9% relative to the landscape. The green cube traveled 54.1% leftward on screen and 67.8% relative to the landscape. Both were visible for 48/48 frames. The ball stopped at frame 18 and the cube began at frame 19 for a requested handoff at 0.75 seconds.

#### Paired vertical travel

In dim scenes, the verifier tries the 25th, 35th and 45th chroma percentiles to separate a disk from similarly tinted lights. Each candidate still needs a dominant connected component, a filled ellipse and a valid silhouette. At 256×144 the first cutoff alone restored three missed red ball detections in a city handoff test.

At 320×192, eight two-second H.264 clips used seed 42 and 24 fps. A red ball moved up and a green cube moved down, either together or with a handoff at 0.75 seconds. Both camera directions were tested in city and mountain settings. Four clips originally passed. The additional chroma cutoffs recovered a missing detection in each of two city clips. Checking for partially obscured slopes raised the weakest mountain handoff windows from 14/24 to 23/24 on the leftward pan and from 18/24 to 24/24 on the rightward pan. All eight clips passed. These results cover one seed and color pairing.

At 1280×720, the same leftward handoff using the interpretation alias “Alpine Divide” produced a 13.8% pan and 48/48 paired detections. The ball rose 59.9% of frame height through frame 18 and the cube descended 57.8% starting at frame 19. Nine frames used occlusion evidence. The studio delegated this scene to the enhanced procedural renderer.

### Screen paths during pans

For a [percentage path](COMPOSITION.md#percentage-paths), the verifier compares the observed subject center with the requested screen position at every frame. It measures the pan separately on the surrounding landscape. Regression tests change the requested arrival time and camera direction independently on the same file. Only the changed requirement fails.

A two-second 1280×720 render used the mountain alias Alpine Divide. A red cube curved from (20%, 60%) through (48%, 30%) at 0.75 seconds to (80%, 65%). The camera moved right by 13.8% of frame width. The verifier tracked the cube in all 48 frames with a maximum normalized position error of 0.0033. The weakest mountain window matched 23 of 24 frames.

With two paths, the verifier excludes both tracked subjects from camera measurements. A missing subject leaves the camera check unsupported. In the [paired example](COMPOSITION.md#percentage-paths) at 1280×720, both subjects were visible for 48/48 frames. The maximum normalized errors were 0.0035 for the curved cube path and 0.0018 for the straight ball path. The measured leftward pan reached 13.8% of frame width. These tests cover simultaneous paths and a timed handoff. Longer sequences during pans remain unsupported.

During a paired mountain pan, two visible peaks must align with a reference from the previous half second before the verifier can infer a third. The reference must contain three directly observed peaks outside the subject boxes. Inferred peaks cannot become references.

A tracked subject must cover the projected summit or part of a measured slope. For a slope, the verifier projects unobstructed ridge samples within 6% of frame width of the reference summit. At least three samples and a quarter of that side's samples must fall inside one subject box. The opposite slope must remain visible at the projected summit. A bounding box approximates the visible outline and can include background pixels.

The report counts both cases under `coveredPeakFramesInClip`. In an earlier 256×144 rightward pan with simultaneous paths, checking covered summits improved the weakest window from 11/24 to 20/24 matches, with nine inferred frames across the clip.

### Small city shots

In a 256×144 leftward city pan at seed 8, shading made the red ball's visible color patch resemble a tilted ellipse. Two apparent corners caused the verifier to lose one frame. For borderline silhouettes it now measures how pixels spread around their center after accounting for the tilt and elongation. A filled ellipse has a predictable distribution of squared distances. Tests also check rotated rectangles and hollow rings.

For sparse masks, the verifier separates detached lights before estimating the subject bounds. If dim flecks obscure a disk, a second check requires a dominant region with a filled elliptical profile among the stronger pixels. When the two background strips cannot establish camera travel with the foreground masked, the verifier retries with the 35th brightness percentile in each band to reduce the influence of bright windows. The same correlation and agreement thresholds apply.

The ball now tracks in 48/48 frames. The box's measured travel relative to the city changed from 64.5% to 68.8% of frame width as stray lights stopped extending its bounding box. All 16 city clips passed across seeds 8, 16, 24 and 42, both shapes and both pan directions with red subjects moving right. These results cover a small fixture set. Weak foreground contrast, large occlusions and repeated facades can still defeat tracking.

## Mountain ranges

Try “A red ball moves right in a mountain setting. Fixed camera.” In blended scenes the Python renderer creates three seeded layers of ridges and foothills. It accepts “mountain”, “mountains”, “mountain range” and semantic or interpretation aliases that resolve to the mountain setting. A studio request falls back to enhanced procedural rendering and records a warning.

The verifier measures the first strong drop from bright sky to dark land across at least 70% of image columns. It requires dark ground across at least 75% of the bottom fifth and three peaks separated by at least 10% of the image width. Each side of each peak must descend by at least 9% of image height over five horizontal steps, with visible descent on at least three steps. At least 80% of frames in every window must pass. Fewer than six frames or a dimension below 120 pixels leaves the check unsupported.

In a 1280×720 H.264 test, the local interpretation alias “Alpine Divide” resolved to mountain. The weakest window matched 24/24 frames. The red ball traveled right by 68.5% of frame width and remained visible in all 48 frames. An independent fixture with eight missing frames across the one-second boundary failed at 16/24. A single summit and a thin outline also failed.

The verifier samples several spans independently on each flank so a passing subject can obscure part of a slope. To reject stepped roofs, at least 40% of adjacent column pairs must also show a small, nonzero height change. Without this local check, testing several spans accepted 24 of 60 city frames. With it, across 20 seeds at each of 256×144, 320×192 and 512×288, all 60 unencoded mountain frames passed and none of the 120 city and space controls passed. Angular patterns can imitate the silhouette and large foreground subjects can obscure it. The check cannot establish terrain depth, geological realism or geographic identity.

## Space settings

Try “A red ball moves right in space. Fixed camera.” The production Python renderer uses a seeded field of point lights for blended scenes with the space setting. Star positions follow the camera transform. The renderer omits atmospheric haze, synthetic depth planes, defocus, grain and chromatic aberration in this setting. Pure color fields and solid frames keep their own rendering paths.

The verifier accepts “space”, “outer space”, “starfield” and semantic or interpretation aliases bound to the space setting. It measures the decoded video independently of the render seed. The verifier maps tracked subject bounds from the sampled video onto a peak detection grid with a maximum side of 640 pixels. It excludes cells intersecting the measured boxes so a bright cube cannot consume the sky’s brightness allowance. At least half the grid must remain exposed. At least 80% of that area must be dark and at most 8% can be bright. The check looks for at least 16 isolated lights with varied brightness, visible halos and darker surroundings across at least ten of sixteen image regions.

At least 65% of the larger peak count must match within one grid pixel. A fixed camera uses the first frame as reference. A directed pan uses the motion measurement below. Without either instruction the verifier compares neighboring frames. At least 60% of comparisons must pass in every roughly one-second window. The check needs at least six frames and both dimensions at least 120 pixels. Rapid camera moves or large foreground subjects can cause misses. Other patterns of persistent lights can resemble stars. This measures a visible starfield, without establishing a physical location or astronomical accuracy.

A two-second studio sweep at 256×144 passed 48 of 48 decoded clips with a fixed camera and right key light. It crossed matte and glossy balls and cubes, four travel directions and 12, 24 and 60 fps. The named foreground color resolved to #ffb914 and each subject spanned 26% of frame width. Before fitting vertical travel and recovering the dim sphere rim, 11 of the 48 clips failed diameter checks. Four rightward cases at 1280×720 and 24 fps also passed and all four failed when rescored for rain. This sample uses one seed and one bright color.

### Starfield pans

Try “A red ball moves right in space. Camera pans left.” The decoded star centers vote for horizontal shifts up to 20% of the frame width from the first view. Each peak tolerates one grid cell of vertical and horizontal error. Competing offsets beyond 3% of the width or three cells must trail by at least a quarter of the initial peak count. At least half the larger peak count must match across eight or more of sixteen tiles spanning at least three rows and three columns. Each frame needs an offset for the [pan progress check](#directed-landscape-pans). Missing or ambiguous matches leave camera travel unsupported. A constant sky fails travel even when a foreground object moves.

The verifier compensates for measured camera motion when checking world-space movement and leaves screen paths in image coordinates. It uses neither the camera recipe nor the render seed. A translated image of a starfield can produce equivalent evidence. Repeated patterns, heavy occlusion, rotation, vertical movement and zoom can invalidate the estimate.

With seed 8, 72 of 72 two-second clips at 256×144 passed. The sweep covered both renderers, both directions, 12, 24 and 60 fps, and six scenes covering an empty sky, a moving ball, a cube on a screen path, following, an orbit and simultaneous moves. Six leftward studio clips at 1280×720 and 24 fps also passed. All 78 failed the opposite camera direction. At 24 fps the balanced matcher accepted all 30 matching reports and rejected all 30 changed camera directions.

### Horizontal camera tracking

For “A red ball moves right in space. Tracking camera.” the verifier must see the subject within 3.5% of center on both axes in every frame and detect continuous camera travel to the right. It measures the stars outside the subject bounds. After at least 9% of frame width in measured travel, the current constellation becomes the new reference and subsequent displacements accumulate from that point. This keeps enough stars in view across long moves. The direction check adds the measured camera displacement to the subject’s screen displacement. Missing subject or camera measurements prevent a pass.

In 48 two-second H.264/AAC clips at 256×144, the registry color resolved to #f03012 and a semantic or interpretation alias selected space. The sweep used both renderers, spheres and cubes, left and right travel, “Tracking camera” and “Follow the ball/cube” at 12, 24 and 60 fps with seed 8. All passed, along with four rightward clips at 1280×720 and 24 fps. All 52 failed when rescored in the opposite direction. An ordinary camera pan with a moving subject passed the pan check and failed tracking in both regression examples.

A centered stationary object over a scrolling background can provide the same visual evidence. The check cannot establish physical camera movement. Errors can accumulate across reference changes, and a single large jump can leave too few matching stars.

### Vertical camera tracking

For “A red cube moves down in space. Tracking camera.” the verifier measures vertical star displacement in frame heights. It uses the same progress, reversal and step limits as horizontal tracking, with a new reference after 9% of frame height. The camera displacement contributes only to subject movement on the same axis. The center test uses both coordinates in every frame. Drifting sideways while following a rising ball now fails tracking even if the measured vertical travel is correct.

With the same seed, aliases, shapes, renderers and rates as the horizontal sweep, all 48 upward and downward clips at 256×144 and four upward clips at 1280×720 passed. The 48 smaller horizontal clips also passed the stricter center check. All 100 failed an opposite-direction rescore. Four H.264 edits shifted the entire picture perpendicular to travel by 16 pixels horizontally or 10 pixels vertically. Each preserved the camera movement and subject direction checks and failed centering. These tests cover single straight moves with a constant scale.

In a two-second 512×288 render with the local interpretation alias Deep Orbit, all 47 comparisons passed. The red ball appeared in all 48 frames and moved right by 67.7% of the frame width. A 720p outer space clip passed all 23 comparisons. All 33 local non-space clips scored zero when rescored for stars. Independent H.264 fixtures rejected a blank sky, lights confined to one corner, randomized flicker and a missing second half.

## Lit city skyline

Try “A red ball moves right in the city. Fixed camera.” The blended Python renderer projects two rows of towers against a dusk sky. The seed controls widths, roof heights, setbacks and lit windows. The city setting also accepts “city skyline” and semantic or interpretation aliases. A photoreal request for this setting uses the enhanced procedural fallback and reports the limitation in the plan.

The verifier looks for bright-to-dark transitions across at least 55% of sampled columns, at least four near-horizontal roof sections at three or more heights, and small bright windows distributed below the roofline. It needs at least six frames and a minimum dimension of 120 pixels. At least 80% of frames in every [window](#continuity-across-window-boundaries) must qualify. This check targets a lit skyline. Daylight streets, dark skylines, heavy foreground coverage and strong camera rotation can fail. Similar stepped silhouettes with point lights can pass.

In a two-second 512×288 clip with the local interpretation alias Evening District, all 48 frames showed the skyline and the red ball moved right by 67.5% of frame width. A 720p enhanced fallback passed all 24 frames. None of 51 other local clips passed when rescored for a city. Independent H.264 tests reject a flat roofline, an unlit silhouette and ten missing frames across the one-second boundary.

## Subject contrast

Color words immediately before a primitive subject control its layer. They no longer select a palette for the whole scene. In rain and snow the renderer preserves the directed subject's opacity to limit background tint. If a broad patch of scenery defeats the single-ball detector, it looks for a smaller disk whose median chroma exceeds that of nearby matching scenery by a factor of 1.6. The original shape and size checks still apply.

In 512×288 tests with seed 42, red balls in rain and snow improved from zero to 24 detections in 24 frames each. The blue ball against cool snow also passed all 24 frames. The verifier rejected an incorrect red target in that clip and detected neither red nor blue balls in the two weather-only controls.

When the subject and scenery have similar chroma, the verifier can also use brightness. It searches for a compact patch brighter or darker than the matching scenery by at least 24 luma levels and four median absolute deviations. The center must be filled. All eight surrounding sectors must show the same direction of contrast. This fallback applies to single subjects, paired travel and ordinary orbits. Depth checks still need the actual hue areas through occlusion.

Independent 256×144 H.264 fixtures kept the blue channel 100 levels above red and green across a gentle gradient. A ball 55 levels brighter and a cube 50 levels darker were each detected in all 48 frames. Removing the ball for one frame yielded 47 detections and a failed continuity check. Offsets of zero and ten yielded zero detections. Tests also reject swapped geometry, reversed travel, a stripe and a hollow ring. Strong gradients, similar brightness, nearby objects and partial occlusion remain limitations.

## Scattered texture matching the subject

When the silhouette check finds no subject and matching pixels occupy less than 20% of the frame, the verifier can remove narrow bands or group pixels connected horizontally or vertically. It tries the largest connected region only if that region contains at least 20% of all remaining matching pixels and has at least four times the area of the runner-up. The silhouette checks still apply. To bound work per frame, grouping skips masks with more than 2,048 horizontal runs.

In independent 256×144 H.264 clips with scattered blue squares matching the subject, detection rose from zero to 48 of 48 frames for both a blue ball and a blue box. The measured rightward displacements were 55.0% and 54.7% of frame width. Hiding the ball for one frame reduced detections to 47. Adding a second similar-sized blue ball to that textured scene yielded zero detections. Swapping shape or direction also failed verification.

## Narrow bands crossing a subject

The verifier tests rows and columns where at least 85% of pixels match the requested hue. It skips band removal if a band is wider than 6% of the corresponding dimension or if bands together occupy more than 10% along either axis. Inside a band it retains only matching pixels supported on both sides. Intersections also need evidence outside both bands. A box must show diagonally opposed corners so a disk cut off on one side can still be recognized.

In independent 256×144 H.264 clips, a blue ball and a blue box traveled across intersecting horizontal and vertical blue stripes four pixels wide. Both improved from zero to 48 of 48 detections. Measured travel was 54.9% and 54.7% of frame width respectively. Removing the subject for one frame failed continuity. The tests also rejected swapped shapes, a second similar ball and empty grids.

### One broad stripe

A ball or box can travel along a stripe of its own color. When the stripe spans more than 6% and at most 25% of the frame's width or height, the verifier compares the visible ends of the subject. Each end must extend beyond the stripe by at least four sampled pixels and 15% of the subject's length. The two ends must align, with matching pixels joining them through the stripe.

For each exposed row, the verifier measures the width of the colored region. It compares a constant width for a box with the narrowing profile of an ellipse for a ball. A vertical stripe uses columns instead. The better fit must beat the other by at least six percentage points of normalized mean error. Neither model uses the planned position or path.

Independent two-second H.264 fixtures at 24 fps moved a blue ball or box along a horizontal or vertical stripe. At 256×144 and 144×256, all eight combinations with 12- and 16-pixel stripes improved from zero detections to 48/48. With a 20-pixel stripe, too little of each end remained visible and all four clips still failed. At 1280×720 and 720×1280, four clips with an 80-pixel stripe and the local registry alias Harbor Blue passed with 55% measured travel. Swapping shapes failed in every case.

Removing the ball from one frame of the 16-pixel horizontal test yielded 47 detections. A second similar ball yielded zero. Tests also reject an empty stripe, a single visible end, misaligned ends and a gap through the center. The check cannot establish identity through complete cover or distinguish two shapes that create the same visible outline.

### Crossing two broad stripes

A single ball or axis-aligned box can travel along one stripe and cross another of the same hue. The verifier looks for one contiguous horizontal stripe and one vertical stripe. Each must span more than 6% and at most 25% of its axis, with at least 85% matching pixels in each row or column. The combined hue mask must cover at most 45% of the image.

Outside both stripes, the verifier fits a circle to the visible boundary and a rectangle to the visible bounds. It compares the intersection over union of each candidate with the exposed pixels. The better fit must lead by at least eight percentage points and reach 85% for a circle or 90% for a box. A narrow exposed arc can still locate a disk. For a box, the estimated center can shift when one face disappears into a stripe.

A standalone measurement needs at least 100 exposed matching pixels covering at least 18% of the estimated area. The center must match and gaps anywhere inside the candidate must occupy at most 5% of its area. The verifier cannot determine what is hidden behind matching pixels. Rotated boxes and diagonal bands need separate checks.

In independent two-second H.264 fixtures at 24 fps, a Harbor Blue subject moved right or down by about 55% of the corresponding dimension. Both shapes passed all 48 frames with 16- and 20-pixel stripes at 256×144 and 144×256. With 24-pixel stripes both boxes passed. The original standalone check detected the balls in only 40 frames each. Scaling the 16-pixel case to 80-pixel stripes at 1280×720 and 720×1280 yielded four passes. All 16 swapped-shape requests failed. Removing the ball for one frame at 256×144 yielded 47 detections and adding a second ball yielded zero.

### Small arcs at a wide crossing

Where one horizontal and one vertical stripe cross, the verifier can measure a disk with 10% to 18% exposed. It still needs at least 100 matching pixels outside the stripes. The circle fit must score at least 90% and beat the rectangle by 15 percentage points. Exposed transitions must span at least 80% of the fitted diameter along one axis, and at least 90% must lie within one sampled pixel of the fitted circle.

Each such measurement needs independent detections before and after the run. Up to eight consecutive frames can qualify if all meet these arc tests. Centers must follow the line between the two detections and dimensions must match the starting size within two sampled pixels or 8% per axis, whichever is larger. The verifier records the measured positions and lists confirmed frames in `gridFrames`. Missing evidence breaks the run.

In 48-frame H.264 fixtures at 24 fps, both 24-pixel crossings improved from 40 to 48 ball detections. Frames 23 through 30 qualified on the arc measurements. All 20 clips with 16, 18, 20, 22 and 24 pixel stripes passed for balls and boxes moving right at 256×144 or down at 144×256. All 20 wrong-shape requests failed. Removing the ball or swapping in a box at each of the eight frames in each direction failed all 32 checks. At 26 pixels all four clips failed, with 37 and 38 ball detections. Longer crossings and more extreme coverage remain unresolved.

### Repeated grids

For an axis-aligned grid matching the subject hue, the verifier can exclude up to eight stripes per axis from the circle and rectangle fits. The stripes together must occupy more than 6% and at most 25% of each axis. Adjacent stripes must leave at least four sampled pixels between them. The same coverage, boundary and center checks used for [two stripes](#crossing-two-broad-stripes) still apply.

A few stray pixels across a grid line can extend the estimated rectangle by the full width of the line. For each axis the verifier locates the first and last rows or columns with at least a quarter of the peak number of exposed matching pixels. It uses those bounds only if they retain at least 99% of the exposed pixels. Both shape scores still include all exposed pixels.

Independent two-second H.264 fixtures at 24 fps moved a Harbor Blue ball or cube through three horizontal and four vertical stripes, then transposed the scene for downward motion. Tests used 6-, 8- and 10-pixel stripes at 256×144 and 40-pixel stripes at 1280×720. Before this change, all 16 clips yielded zero detections. Afterward all 16 passed with 48 detections each. Shifting the grid by 12 horizontal and 8 vertical pixels at the smaller scale and proportionally at the larger scale gave another 16 passes. All 32 swapped-shape requests failed. In a separate 8-pixel grid fixture, removing the ball for one frame yielded 47 detections and adding a second ball yielded zero.

The estimated center can move as a box edge enters a stripe. Measured travel for the same box ranged from 53.5% to 55.5% of the travel axis across the two layouts. Exact positions behind a stripe remain uncertain. Denser grids and heavily obscured subjects need further work.

### Partially visible grid panels

A grid can end partway across the frame. Simply masking the entire row or column would discard useful evidence when a subject travels beyond the edge of the panel. The verifier finds uninterrupted runs of matching hue that cover at least half of each axis. It looks for two to eight separated stripes in each direction, estimates shared endpoints from the median run bounds and requires at least 95% coverage within those bounds on every stripe scanline. At least one span must cover less than 85% of its axis. The verifier excludes only the measured stripes inside the panel, then compares circle and box fits. If opposite box sides are obscured, the remaining two edges must support the [same contour check](#box-contours-behind-perspective-grids) used for perspective grids.

Before this change, none of 12 two-second H.264 clips with eight-pixel stripes on a 160×112 panel yielded a complete track. Balls appeared in 29 to 45 of 48 frames and boxes in zero. In the expanded test all 72 clips passed every frame and all 72 wrong-shape requests yielded zero detections. A blue ball or square moved right at 256×144 or down in the transposed scene. Panels began at offset 0, 48 or 96 along the direction of travel. Stripes were 6, 8 or 10 pixels wide and the panel spanned 112 or 144 pixels on the other axis.

On centered panels with ten-pixel stripes, removing or swapping the subject for frame 17 left 47 detections in each of 16 edits. A second ball left zero detections in eight more edits. A cropped panel can itself resemble a large disk, so panel detection precedes the ordinary silhouette check. Cropped grids at arbitrary angles remain unverified.

### Compact grid panels

For a panel covering less than half the frame on one axis, the verifier tries a second fit using uninterrupted stripes. Runs must span at least 36% of their axis and at least 62 sampled pixels, allowing a 64-pixel stripe to lose a pixel at each end during encoding. Each stripe family needs two to eight bands covering more than 4% and at most 25% of scanlines, separated by gaps of at least four pixels. Each detected stripe scanline needs at least 95% support inside the shared span. If a subject extends some stripes, the verifier can use their uninterrupted common span when the opposite ends agree within two pixels. The fit excludes a two-pixel margin at intersection corners inside the panel. This keeps color bleed near a crossing from pulling the fitted circle off the subject.

On centered 96- and 112-pixel panels, the previous verifier mistook a box for a ball in up to nine frames of a 48-frame clip. The first compact fit recovered 143 of 144 tracks. Six stray pixels near an intersection spoiled the remaining ball's last two detections. After limiting the corner margin to those intersections, all 144 two-second H.264 clips passed with all 48 detections each. All 144 swapped shapes yielded zero detections.

The sweep used panel widths of 96 and 112, heights of 112 and 144, offsets of 0, 72 and 144, stripe widths of 6, 8 and 10, both shapes and both orientations at 256×144 or 144×256. On panels starting at 72 with ten-pixel stripes, all 32 one-frame removals or shape swaps yielded 47 detections. Adding another ball yielded zero detections in 16 more clips. Compact panels with broken stripes still need separate evaluation.

### Grid panels cropped on both axes

When both spans cover less than half their respective axes, the verifier requires at least two exposed pixels beyond the outer crossings. Stripe widths in each direction must agree within three pixels and occupy at most 35% of that span. The mask allows one extra pixel at each tip for chroma bleed on small panels. When stripes hide part of a circle, the verifier searches nearby centers and compares the disk and rectangle on the same exposed pixels.

Before this change all eight centered 68-pixel-high test clips with 28-pixel row spacing failed and produced 11–30 wrong-shape detections each. Afterward all 144 two-second H.264 clips passed with zero wrong-shape detections. The sweep used 96- and 112-pixel widths, 64- and 68-pixel heights, offsets of 0, 72 and 144, stripe widths of 6, 8 and 10, both orientations and both shapes. All 32 one-frame removals and shape swaps left 47 detections. All 16 clips with an extra ball yielded zero.

### Opposite edges behind a panel

At 40-pixel row spacing, stripes can hide the upper and lower edges of a moving subject. For a disk that fits at least 96% of the visible area and beats the rectangle, the verifier compares at least 20 exposed transitions on arcs spanning both sides of the center on each axis. To resolve a close result, the average radial error must be at most half a sampled pixel and at least 90% of transitions must be within one pixel. The rectangle must miss by at least 1.5 pixels on average. A square with three hidden sides needs a straight exposed edge along at least 80% of its span plus a filled interior and visible corner evidence. A completely enclosed grid cell cannot establish either shape.

All 48 two-second H.264 clips with six-pixel stripes passed with zero wrong-shape detections. We used the [same panel dimensions and offsets](#grid-panels-cropped-on-both-axes), both orientations and both shapes. All 48 edited controls failed. The 16 shape swaps and 15 of 16 removals at frame 25 left 47 detections each. One removal left 45. Adding a second ball left zero detections in 16 clips.

Eight centered clips with eight- or ten-pixel stripes still failed. Disk detections improved to 41–45 frames out of 48. Squares yielded 24–33. None produced a wrong-shape detection. Some frames showed no exposed boundary at all. The verifier leaves those frames unresolved. These results apply to synthetic grids and cannot establish reliability on arbitrary textures.

### Short breaks in grid lines

If uninterrupted runs cannot establish an axis, the verifier tries joining runs on the same scanline across gaps up to one sixteenth of the sampled axis, capped at ten pixels. It considers scanlines with at least 39% matching hue. Joined spans still need to cover half the axis and form two to eight separated stripes. Inside the shared span each stripe scanline must have at least 72% matching pixels, with median coverage of at least 78%. The joined runs locate the bands. The original decoded pixels supply all coverage and shape evidence.

Before this change only four of eight centered panels with eight-pixel stripes yielded a passing track. The new sweep covered 72 two-second H.264 clips with breaks on both axes and 48 centered panels with breaks on just one axis. We used the offsets, dimensions, shapes and directions above, cutting eight pixels every 40 along horizontal lines and six every 32 along vertical lines before transposition. All 120 clips passed and all 120 wrong-shape requests yielded zero detections.

Removing or swapping the subject at frame 17 or adding a second ball failed verification in all 24 edited clips. Fifteen of the 16 one-frame edits left 47 detections. One ball-to-box edit left only 40 despite consistent panel detection, so a failed track does not reliably count the number of altered frames. The eight additional-subject clips yielded zero detections. Very sparse dashes and irregular patterns remain outside this test.

### Repeated longer breaks in grid lines

When both previous fits fail on an axis, the verifier tries joining gaps up to one tenth of that axis, capped at 18 sampled pixels. At least two separate bands must each have a scanline containing two breaks beyond the short-gap limit in the same span. Each outer run needs at least 12 pixels or one tenth of the axis, whichever is smaller. This prevents a box bridging the short tips of perpendicular stripes from establishing a new band. The same coverage, shape and trajectory checks apply. A single large interruption still lacks evidence for this fit.

We cut 16 pixels every 80 horizontally and 12 every 56 vertically on a 160 by 112 panel before transposition. The sweep used 6, 8 and 10 pixel stripes, three offsets, two shapes and two travel directions. Passing tracks rose from 22 to 36 of 36 two-second H.264 clips. All 36 wrong-shape requests yielded zero detections. With ten-pixel stripes, all 24 clips with the subject removed or swapped at frame 17 yielded 47 detections and failed. Adding another ball failed all 12 tracks, although individual frames still produced up to four detections per clip.

### One-point perspective grids

On a grid with the same hue as the subject, the verifier can now measure a ball or box through one family of parallel screen-aligned stripes and one family of converging stripes. It tries both horizontal and vertical orientations. The parallel stripes must span at least 85% of their scanlines. To estimate the other family it fits both edges of three to eight narrow runs per scanline. At least one third of scanlines (minimum eight) must agree within 2.5 sampled pixels, spanning at least 75% of the image. Neighboring stripe spacings must change by a consistent factor, and each projected centerline needs matching pixels on at least 90% of the rows outside the parallel stripes. That requirement rises to 95% when fewer than 35% of scanlines support the fit.

The verifier excludes the fitted stripes and a 1.5-pixel margin before comparing the measured contour with a disk and a rectangle. When converging stripes hide both upright edges of a box, the two remaining straight edges must each span at least 65% of the exposed width. The same rule applies after transposition. A missing or entirely obscured subject cannot be inferred from the grid.

We encoded two-second H.264 clips at 24 fps with blue subjects moving right at 256×144 or down at 144×256. The grid spacing changed by 25% or 50% of its midpoint value across the frame in either direction. The original 16 centered clips yielded no detections. With the new check, all 80 clips across centered and shifted grids with nominal stripe widths of 6, 8 or 10 pixels passed. All 80 wrong-shape requests yielded zero detections. Removing the subject or swapping its shape in frame 27 gave 47 detections. Adding another ball gave zero. All 48 altered clips failed. Four independent 1280×720 clips with 40-pixel stripes also passed and rejected the other shape.

These tests cover a fully visible set of converging stripes. Grids entering from the sides, curved lines and severe foreshortening remain outside this check.

### Two-point perspective grids

The verifier fits converging stripes along both image axes before trying a parallel family. This matters when a stripe with a slight slope covers most of a scanline. The fit excludes runs wider than 10% of the scanline. When the first fit lacks enough support, it refits the more consistent half of the scanlines plus any others already within tolerance, then checks every original observation again. Both stripe families must pass independently. Only pixels outside the two fitted masks contribute to the contour comparison.

We rendered a moving blue disk or square over a matching grid with three stripes in one direction and four in the other. A projective transform placed both vanishing points at finite distances. In 16 initial two-second H.264 clips at 24 fps the previous check found no subjects. The new check passed all 16 and 95 of 96 across both orientations and nominal stripe widths of 6, 8 and 10 pixels. All 96 wrong-shape requests yielded zero detections. Removing or changing the subject for frame 27 or adding another ball failed all 48 altered clips. All 80 one-point fixtures still passed.

One downward square on a 10-pixel grid retained 47 of 48 detections. At frame 41, obscured edges reduced the measured height from 48 to 36 pixels. The adjacent measurements could not confirm a consistent size. The [contour check](#box-contours-behind-perspective-grids) below recovers the shape in this frame.

#### Box contours behind perspective grids

An obscured side can make the visible areas of a box and disk appear similar. In that case the verifier also compares the exposed boundary pixels with both fits. This check applies only to perspective grids where the rectangle already matches at least 95% of the exposed silhouette and beats the disk by at least two percentage points. Two opposite edges must each cover at least 65% of the measured span at distinct positions. At least 90% of visible boundary transitions must lie within one pixel of the corresponding rectangle sides, and at most 60% may lie within 1.5 pixels of the fitted circle.

All 96 two-point clips and 80 one-point clips above passed on retest. All 176 wrong-shape requests produced zero detections. We also tested 64 clips with 10-pixel stripes, including eight from the original two-point set. Previously four of the 32 squares lost one detection each. The contour check recovered all four, and all 64 wrong-shape requests still produced zero detections. On 36 altered clips, removing the subject or replacing its shape for one frame left 47 detections. Adding another ball left zero.

The recovered positions and dimensions still describe the exposed bounds. The check cannot establish the true width of a completely hidden side, and requests for exact size can still fail. Severe occlusion and more general camera orientations remain open.

### Diagonal grids

For a diamond grid matching the subject hue, the verifier counts pixels along lines of constant x + y and x − y. It skips corner diagonals shorter than 16 pixels or a quarter of the shorter frame dimension, whichever is larger. On each axis it looks for two to eight stripes made of lines with at least 80% hue coverage. Together they must occupy more than 6% and at most 25% of eligible lines, with gaps of at least six lines. The verifier excludes those stripes, three neighboring lines on either side and the short corner diagonals. The remaining pixels must support the same disk or rectangle fit as for an upright grid.

We tested independent two-second H.264 clips at 24 fps with a Harbor Blue ball or cube moving right at 256×144 or down at 144×256. Each stripe repeated every 64 diagonal lines. With diagonal detection disabled, none of 24 clips yielded a single detection. The initial three-line margin recovered 20 clips. The table shows the results before and after the second measurement described below.

| Matching lines per stripe | Grid offset in lines | Initial passes | With edge detail |
| --- | --- | --- | --- |
| 8, 10 or 12 | 0 | 4/4 each | 4/4 each |
| 14 | 0 | 1/4 | 4/4 |
| 12 | 16 | 4/4 | 4/4 |
| 12 | 32 | 3/4 | 4/4 |

#### Diagonal edge detail

The four initial failures had 46 or 47 detections. Excluding three neighboring lines sometimes hid the part of a circle that separated it from a rectangle. When neither shape fits and at least 100 matching pixels remain exposed, the verifier tries a one-line margin. It keeps every observation from the first pass. In the two newly exposed lines it includes background pixels and matching pixels with RGB spread at least 65% of the median spread of the hue mask. This filters faint color fringes around compressed stripes. Both passes require an advantage of eight percentage points over the competing shape for a standalone detection.

All 24 clips now pass with 48 detections. Scaling the unshifted 12- and 14-line fixtures and the 12-line fixtures with offset 32 fivefold before encoding at 1280×720 or 720×1280 gave another 12 passes with 55.1% to 55.3% travel. All 36 swapped-shape requests failed. In the small unshifted 12- and 14-line fixtures, removing the requested object for one frame yielded 47 detections. Adding a second ball yielded zero in all eight cases.

Before checking adjacent frames, additional small 45-degree 14-line fixtures shifted in steps of eight from 8 to 56 passed in 20 of 28 cases. The other eight yielded 45 to 47 detections. All four unshifted 16-line fixtures yielded zero. All 32 swapped-shape requests failed. Thick stripes and the excluded corners still limit visibility.

#### Tilted grids

The verifier also tries perpendicular stripes at approximately 26.6 and 63.4 degrees from horizontal. It counts matching pixels along x + 2y and 2x − y, then tries the vertically mirrored orientation. Each line is compared with its own length in pixels. The same stripe density and gap rules apply. Short lines near corners are unreliable, so the fit skips three additional pixels of line length at the cutoff. The first pass leaves five lines of clearance. A second pass can recover detail up to one line away, requiring 90% of median RGB spread for newly included matching pixels. Both passes keep the eight-point shape distinction.

We encoded 32 independent two-second H.264 clips at 256×144 and 24 fps. A blue ball or cube moved right across matching blue stripes in either orientation. The bands occupied 16 of every 112 lines, shifted by 0 through 56 lines in steps of eight. At offsets 0 and 8, enabling these orientations raised detection from zero to all 48 frames in each of eight clips. Using only standalone detections across all offsets, 13 of 32 clips passed. The other 19 retained 44 to 47 detections. All 32 swapped-shape requests yielded zero detections. At offset zero in both orientations, removing the ball for one frame produced 47 detections and adding a second ball produced zero.

#### Shallow and oblique grids

The verifier also checks perpendicular grids with slopes of 1/3 and 2/3 (about 18.4° and 33.7°), plus their mirrors. It counts the pixels on each line of constant x + 3y or 2x + 3y and on its perpendicular family. For the second orientation, adjacent lines sample alternating rows. The verifier skips isolated short lines near corners and bridges a single missing line between strong stripe detections. When recovering shape detail it keeps at least two lines clear of a 2/3 stripe to limit false straight edges from compressed color.

We encoded 64 independent two-second H.264 clips at 256×144 and 24 fps. A blue disk or square moved right across a blue grid on a gray gradient. The stripes occupied 22 of every 160 lines or 26 of every 184 lines, shifted by 0 through 84 lines in steps of 12. At offsets 0 and 36, the baseline detected no subjects in 16 clips. The expanded checks passed 15 of those 16. Across all offsets, 31 of 32 shallow and 26 of 32 oblique clips passed. All 64 wrong-shape requests yielded zero detections.

At offset 24 we tested each shape and orientation with three separate changes. Removing the subject or changing its shape on frame 20 gave 47 detections. Adding a second ball gave zero. All 24 altered clips failed. The seven missed clean clips retained 45–47 detections. Their uncertain runs reached the first or last frame, leaving no independent measurement on both sides. The [clip boundary checks](#grid-tracking-at-clip-boundaries) below address these seven cases. Other slopes, perspective on tilted grids and longer occlusions remain open.

#### Rotated grids through fifths

The verifier now checks both signs of 1/4, 3/4, 1/5, 2/5, 3/5 and 4/5. At these slopes the number of pixels on successive parallel lines can vary near corners. The detector keeps the contiguous region around the image center with enough evidence. It joins fragments of the same stripe across gaps narrower than one pixel along the dominant axis. When a clean interior favors one shape but needs confirmation, a conflicting compression fringe cannot establish the opposite shape on its own.

Independent H.264 fixtures rotated a 52-pixel square grid with seven-pixel blue stripes behind a matching blue disk or square traveling right. Each two-second clip contained 48 frames at 256×144. Before adding these directions, all 24 unshifted clips yielded zero detections. The initial implementation passed 22 of 24 unshifted clips and 21 of 24 clips shifted by 19 pixels on every frame. All 48 wrong-shape prompts yielded zero detections. At a slope of 4/5 and a shift of 19 pixels, removing or swapping the first ball left 47 detections. Adding another ball left zero.

Four squares at slopes of ±1/4 or 2/5 lost one or two detections. A shifted ball at 2/5 lost five. Compression also affected frames after an edit. Swapping the first ball without the shift at 4/5 initially left only 36 detections.

#### Contours on rotated grids

For near ties on these grids, the verifier now compares the mean distance of exposed transitions to the corresponding rectangle side and to the fitted circle. It requires at least 20 transitions and a winning area fit of at least 98%. The winning mean error must be at most half a pixel and no more than half its rival's error. A rival error from 0.75 to under two pixels still requires confirmation from neighboring frames. Two more measurements examine strong pixels closer to the stripes. When several provisional sizes disagree, the verifier selects the measured bounds closest to the median size.

All 48 seven-pixel clips now passed every frame and all 48 wrong-shape requests yielded zero detections. We removed the subject, swapped its shape or added another subject in 18 tests around the six difficult frames. All failed as expected. Missing and changed subjects left 46 or 47 detections because losing a neighbor can invalidate an adjacent measurement. The extra subject left zero. Widening the stripes to nine pixels yielded 41 of 48 complete tracks and zero wrong-shape detections. Six squares and one disk lost frames in that first nine-pixel sweep.

#### Wider rotated stripes

Nine-pixel stripes hid enough of the square boundaries to leave fewer than eight visible transitions on one axis. When that happens, the verifier can now submit a square for confirmation by nearby clear frames. It measures the bounds of the exposed pixels, requires at least 35% of the area in exposed subject pixels, checks 98% coverage of the visible region inside the bounds and requires at least 99.5% of the whole square to match the hue. Exposed corners beyond 52% of the longer side from the center must account for at least 1% of its area. Confident box measurements recover adjacent fully colored rows and columns up to one fifth of the shorter side so a clipped anchor does not distort the size comparison.

A partially visible arc can also shift a fitted disk center. For disk fits between 95% and 98% that already beat the rectangle, the verifier checks 25 centers within two sampled pixels on each axis. Each radius comes from the median distance to the exposed contour. A replacement must improve the fit over all exposed pixels.

Repeating both sweeps produced 96 of 96 complete tracks and zero detections across 96 wrong-shape requests. In each of the seven previously incomplete nine-pixel clips we removed the subject for a frame, swapped its shape for a frame and added a second subject in separate edits. All 21 failed verification. Removing or changing a subject left 45 to 47 detections as adjacent frames sometimes lost their confirmation. Adding another subject left zero. These tests cover 256×144 H.264 clips with a fixed grid, 52-pixel spacing and a 48-pixel nominal subject diameter. Larger occlusions, other angles and backgrounds that move independently remain open.

#### Measuring grid angles from pixels

When earlier grid checks leave no measurement or candidate, the verifier estimates orientation from vertical changes in the decoded hue mask. It searches in two-degree steps, then refines the strongest concentration of projected edges in steps of one eighth of a degree. This works without a requested slope. For small inclinations, [near-horizontal checks](#near-horizontal-grids) use additional edge evidence.

Each of the two perpendicular projections must show two to eight separated bands covering more than 6% and at most 25% of the reliable lines. A line needs 80% matching pixels, with single-line gaps bridged between qualifying neighbors. The verifier excludes short corner lines, compares disk and rectangle fits outside the grid, then checks stronger pixels near stripe edges if necessary. Ambiguous measurements still need [nearby clear frames](#confirming-brief-runs-on-shifted-grids).

In a 32-clip baseline at ±7°, ±17°, ±29° and ±42°, the previous checks detected zero subjects. Estimating the angle produced 30 complete tracks. Adding ±13.3°, ±23.7° and ±36.8° gave 53 complete tracks out of 56 and 2,675 detections out of 2,688 frames. The fixtures used 256×144 H.264, 24 fps, 48 frames, seven-pixel stripes spaced 52 pixels apart, offsets of 0 and 19 pixels, and a ball or box moving right. All 56 wrong-shape requests yielded zero detections. At offset 19, all 84 edits failed verification as expected when we removed or changed the subject at frame 26 or added a second subject.

At +7° with offset 19 and −7° with offset 0, a box lost six frames each. At +13.3° with offset 19 a box lost one frame. These examples test fixed perpendicular grids. Shallow angles can hide both sides of a box, and perspective can change the angle across the frame.

#### Near-horizontal grids

Half-pixel transitions now round consistently so alternating rows cannot merge into a spurious peak at zero degrees. When the initial estimate is less than 0.375° from horizontal, the verifier compares rising and falling hue transitions with transitions of the same sign three quarters of a frame width away. A nonzero rise needs support from rows at least 16 pixels apart and more than three times the support of its mirror. The final projected angle must be at least 0.25° from horizontal with a rise of at least 1.5 sampled pixels across the frame. Both perpendicular families still need to pass the band checks.

The same fixtures at ±0.5°, ±1° and ±1.5° previously yielded zero detections. The new check recovered 1,127 of 1,152 frames. All 12 ball tracks and six of 12 box tracks passed. The other boxes retained 42–46 detections, with losses at negative angles for offset zero and positive angles for offset 19. All 24 wrong-shape requests produced zero detections. At offset 19 all 36 edits failed verification. Removing or swapping the subject at frame 26 left 42–47 detections. Adding a second ball left zero. Three of the corresponding clean tracks also failed, so those edits do not establish sensitivity on their own.

##### Confirming partially covered squares

When a grid below two degrees hides opposite sides, a second measurement examines the exposed square. It only extends a side across complete matching rows or columns, first on both axes for up to three pixels and then on the shorter axis for up to six more. The rectangle needs at least 99.5% hue coverage, at least half its area in exposed matching pixels, visible corners and a shorter side at least 90% as long as the other. It must account for at least 99.5% of all exposed matching pixels. The resulting measurement still needs track confirmation. The original check used the mean dimensions of the two clear observations to confirm one or two intervening measurements. The [clipped grid check](#clipped-grid-stripes) below extends this to longer runs. The existing center and clip boundary checks still apply.

All 24 original clips now passed on every frame, including the six previously incomplete boxes. All 24 wrong-shape requests still yielded zero detections. All 36 original edits failed. We also removed or swapped the box separately at each of the 25 recovered frames. All 50 edits failed with 46 or 47 detections because a missing neighbor can invalidate a second measurement.

At new offsets of 8 and 26 pixels with angles of ±0.75°, ±1.25° and ±1.75°, 19 of 24 tracks passed and all wrong-shape requests produced zero detections. At offset 8 the negative 0.75° and 1.25° clips retained matching pixels at the frame boundary outside the detected bands and yielded no detections for either shape. The negative 1.75° box retained 35 of 48 detections. These results preceded the following correction.

##### Clipped grid stripes

At angles below two degrees the verifier checks for stripe fragments at the limits of each projection. The detected center spacings must agree within three sampled pixels of their median and the median spacing must be at least four times the median width. The next predicted band must reach the edge within two pixels. An outer line needs at least 16 matching pixels covering at least one quarter of the line before it can be excluded. At most one neighboring line can also qualify. Neither fragment can establish the grid.

A box can merge with a stripe on either side of a crossing. When all four sides still grow together beyond the two-pixel margin, the square measurement stops at that margin. If a confident rectangle is over 15% longer on one axis and the measured square center agrees within three pixels per axis, the verifier uses the tighter square bounds. Up to six consecutive filled square measurements can qualify between two clear detections. Each dimension of every measurement, including both anchors, must be within two pixels or 8% of the midpoint of its smallest and largest measured values, whichever tolerance is larger. Centers must also follow the line between the anchors. A missing measurement still breaks the run.

All 48 near-horizontal clips across the two sweeps now passed every frame. All 48 wrong-shape prompts produced zero detections. At offset 8, removing or swapping the subject at frame 26 failed all 24 edited clips with 42–47 detections. Adding another ball failed all 12 clips with zero detections. These tests cover seven-pixel stripes on a regular grid. Irregular spacing, longer interruptions and wider bands can still hide the evidence needed to verify a track.

#### Confirming brief runs on shifted grids

For a single ball or box on a diagonal or tilted grid, the second pass can flag a provisional detection if the requested shape scores at least 95% and beats the competing shape by at least two percentage points. This requires a unique candidate and a measured center and size in every frame. The verifier keeps up to four consecutive provisional detections between two standalone detections. It checks each measured center against straight travel between those observations and compares dimensions with the starting size. Each axis allows two sampled pixels or 8% of the corresponding dimension, whichever is larger. A missing frame breaks the run. The verifier uses measured positions for travel and lists confirmed zero-based indices in `gridFrames`.

On the same 32 tilted clips, all 32 now passed, with 47 of 1,536 frames confirmed this way. Each of the four offset-32 clips failed when we removed the subject or swapped its shape for frame 20. The shifted 45-degree clips improved from 20 to 25 passes out of 28. All 60 wrong-shape requests failed. The three misses at this stage were a downward ball at offset 32, a rightward ball at offset 48 and a rightward cube at offset 56. This two-sided check requires a clear detection before and after the run. A fully hidden subject or longer gap still breaks the track. See [measured grid angles](#measuring-grid-angles-from-pixels) for additional inclinations. Perspective on tilted grids remains open.

#### Compression near diagonal edges

On 45-degree grids, compression can spread the stripe color beyond its measured edge. When the one-line margin leaves both shapes unresolved, the verifier retries the newly exposed pixels at 90% of the median RGB spread. A final attempt uses the same cutoff with two lines of clearance. All attempts retain the original observations. A clear fit for the competing shape stops the search. Multiple provisional measurements of a single grid count once. The corner cutoff also excludes three additional pixels of line length to avoid fragments from stripes clipped at that boundary.

These changes recovered the three misses above. A wider test used 14-line stripes repeating every 64 lines at offsets 0 through 60 in steps of four. Two-second H.264 clips at 24 fps showed a blue ball or cube moving right at 256×144 or down at 144×256. All 64 clips passed with 48 detections. All 64 swapped-shape requests produced zero detections. Removing the subject at frame 20 produced 47 detections in every clip. Changing the shape for a single frame failed verification in four additional cases, including two changes at frame zero. These results cover synthetic constant-width grids. Wider bands and perspective distortion remain limitations.

#### Grid tracking at clip boundaries

When a grid obscures part of a ball or box at the beginning or end of a clip, the verifier can confirm up to three consecutive provisional detections from the four adjacent standalone detections. It fits a straight line to those four centers and checks all measured centers against that line. Each width and height must also agree with the median standalone size. The tolerance per axis is the larger of two sampled pixels and 8% of the corresponding median dimension. Only measured positions enter the motion checks. A missing observation, competing candidate or earlier provisional confirmation cannot supply an anchor.

On the 64 shallow and oblique clips above, this recovered all 14 outstanding measurements across seven clips. All 64 passed with 48 detections each. The 64 swapped-shape requests still yielded zero detections. Reversing, rotating or both reversing and rotating the seven recovered clips produced 21 more passes for leftward, downward and upward travel. All 21 wrong-shape requests yielded zero detections. In separate encodes, removing or changing the shape on each of the 14 edge frames caused all 28 controls to fail. These results cover short runs on constant-speed paths. Abrupt turns, rapid size changes or fewer than four clear adjacent frames may prevent confirmation.

### Thin curves and diagonals

When simpler checks fail on a sparse hue mask, the verifier looks for fully matching squares about 7% of the shorter frame dimension across. It keeps a dominant connected group of square positions with a supported center. This removes thin lines even when they touch a subject of the same color. Restoring the union of the observed squares must retain 20–80% of matching pixels. The verifier checks shape before restoration because the corners of the squares can flatten a ball's outline. A box aligned with the image axes has more of its core along the diagonals than a disk does.

In 256×144 H.264 clips, a blue subject crossed a sinusoidal line and a diagonal stripe of its exact hue. Both shapes improved from zero to 48 of 48 detections. The ball moved right by 55.2% of frame width and the box by 54.7%. Removing the ball for one frame reduced detection to 47. A second similar ball resulted in zero detections. Tests also reject empty lines, swapped shapes and reversed motion.

This fallback cannot establish identity through occlusion. Small subjects, rotated boxes, broad connected patterns and prominent background objects can still distort or mimic a silhouette.

## Registry colors in two-subject checks

Timing, collision, depth order and orbital checks accept registry color names in addition to primitive colors. Pass the original plan to the verification CLI for named colors. The verifier uses the bound RGB values to identify the expected hues and reads actor roles from the prompt. It ignores the planned positions and action order. Literal primitive names, six-digit hex values and `RGB 14 70 121` use their own values even if a binding disagrees. Conflicting values for a named color and out-of-range RGB channels are unsupported.

In a local 720p test using the aliases Deep Ocean Blue (#0E4679) and Bright Ember (#F03012), the second named ball struck the first. Both subjects were visible in all 48 frames. Contact occurred at frame 23 and the impact sound was 0.44 frames away. Rescoring the same collision with the roles reversed failed the transfer check. These checks distinguish hue and motion. Only the solid-frame check measures literal RGB coverage.

## One color and two shapes

When a ball and a box use the same RGB value, the verifier can assign their roles by geometry. It supports paired travel, percentage paths, relative placement, following and repeated named moves. This requires two disconnected silhouettes. The verifier labels connected runs in the decoded hue mask and requires exactly two components of at least 16 sampled pixels and 0.1% of the frame each. One must fit the disk check and the other the box check. It identifies both shapes before testing their motion, without using the planner's actor IDs, positions or lane order.

When matching pixels cover at least 45% of the frame, a dim background can connect to the subjects. If the 99th percentile of chroma is at least 1.4 times the 90th, the verifier selects pixels at least a quarter of the way between them. This recovered two procedural Deep Ocean Blue scenes that initially had zero complete pairs.

All 36 two-second H.264/AAC clips at 24 fps passed with the requested roles. The requested size was 320×192, with the default studio upgrade to 1280×720. We tested red, blue and the local Deep Ocean Blue alias (#0E4679) in both procedural and studio modes. Each combination covered simultaneous horizontal travel, timed vertical travel, placement, following, a three-beat named sequence and two percentage paths. Rescoring the clips with the shapes swapped failed all 36. Blanking frame 24, joining the subjects with a red band or inserting a third red object each left 47 of 48 complete pairs in both modes and failed verification.

This check cannot assign two identical shapes by name alone. An overlap or touching silhouettes can prevent a measurement. Shared-color collisions and depth passes remain unsupported.

### Repeated colors in groups and orbits

For an orbit or named movement sequence, the verifier groups the requested RGB values before reading frames. Each color can identify one disk and one box. It assigns measured centers back to the original prompt indices before scoring direction, timing or the stationary center of an orbit. A third subject of that color, a repeated shape in the same color or distinct colors with overlapping hue masks leave the interaction unsupported.

All 24 two-second H.264/AAC clips at 24 fps passed with the same 320×192 request and default studio upgrade. The tests combined red, blue and Deep Ocean Blue with procedural and studio rendering, both orbital roles and named groups of three and four. Swapping the requested geometries failed all 24. Local balanced-worker tests also reproduced a red cube orbiting a red ball and a three-subject sequence with two red shapes using only the saved probe parameters.

With a 480×192 request and the default studio upgrade, five and six named actors completed three vertical movement windows in both render modes. All four clips failed a request reversing only the fourth actor's direction. The additional fixed-camera check was initially unsupported on the six-actor procedural clip because the verifier excluded too much background.

### Fixed cameras in crowded scenes

The verifier excludes the subject bounds in the first and current frames plus a margin of one third of each dimension. If this leaves 10% to under 25% of the image, it also measures a larger sample using a margin of one eighth. Both margins are at least two sampled pixels. The larger sample must cover at least 25% of the image. Each sample needs a first-frame standard deviation of at least six levels in at least one channel. The greater mean absolute change must stay within five levels. With complete actor tracks, a measured violation fails the check even if another frame lacks evidence. A pass still requires evidence throughout.

The report gives the zero-based frame of greatest measured change in `backgroundPeakFrame`. When the larger sample is used, `backgroundRecovery` records the number of recovered frames, minimum coverage of each sample and the frame with the smallest distant sample.

The previously unsupported 480×192 procedural scene recovered seven frames. At frame 45 only 22.43% of the frame remained under the wider margin. The larger sample covered at least 43.17% throughout recovery. Maximum drift reached 0.125 levels.

All 12 six-actor H.264/AAC clips at 24 fps passed in procedural and studio modes with resolution upgrades disabled at 192 pixels high and widths of 320, 384, 416, 480, 512 and 640. Eight clips needed recovery. A single-frame brightness increase of 0.1 in each clip preserved all 48 group detections and failed the background check at exactly the edited frame. Peak drift ranged from 28.82 to 29.27 levels. Stationary uniform backgrounds remain inconclusive, and changing light or moving scenery can still resemble camera motion.

## Two-subject timing

For named action sequences, `beatRequest` records the prompt's ordered RGB values, box flags, actor indices, directions and simultaneous action windows. It omits subject names. The [balanced worker](DISCOVERY_FEEDBACK.md#group-probes) matches these fields and the requested handoff frames in `motion_timing` against its queue entry. This identifies which sequence was tested. The decoded centers still supply the evidence for visibility, travel and timing.

For two separately colored balls or boxes with explicit horizontal or vertical travel, the verifier locates each subject in every frame using its hue and silhouette. It requires at least 10% of the relevant dimension in the requested direction and permits up to 2.5% backward drift. Grayscale and distinct colors with overlapping hue ranges such as navy and blue are unsupported. An [identical color on two distinct shapes](#one-color-and-two-shapes) can be checked by geometry. For larger groups use the named sequence below.

Each directional actor also uses the [single subject step limit](#single-subject-travel), with the average step based on that actor's requested movement interval. A jump above the limit fails the actor's direction check and contributes no shared advance. This applies when the other actor follows a percentage path too. The report records the limits, largest steps, backward excursions and frame numbers under `pairTravel`, keyed by actor number in prompt order.

* For “then”, measure departure and arrival from the first and last positions using a 1% threshold along the requested axis. The first subject must finish before or at the second departure. Both times must fall within 1.5 frames or 2.5% of the clip, whichever is larger, of the requested boundary. Without a timestamp the expected boundary is halfway through the clip. Each waiting actor must remain within 0.025 of its stationary endpoint in normalized two-dimensional coordinates. The verifier compensates for horizontal camera travel before measuring this distance (`holdDrift`).
* For “while”, count only new forward progress by both subjects in the same frame. Sum the smaller advance each frame and require at least 8% along the requested axes.

In a two-second 24 fps procedural clip with a requested 0.6-second handoff, both measured boundaries landed at frame 15 against a target of 14.4. In a separate 720p studio clip with simultaneous travel, the concurrent advance measured 68.1% of frame width. Both tracks were visible for all 48 frames in each render. The regression tests also rescore unchanged files against incorrect directions and timings.

Six independent two-second H.264 fixtures at 256×144 and 24 fps tested a red ball and green cube. Smooth simultaneous travel measured 57.1% shared progress. A synchronized jump of about 60% at frame 24 earned zero shared progress and failed both directions. A cube jumping 30.47% alongside a ball following a percentage path failed its direction check even with 28.9% shared progress. A clean handoff passed. Moving either waiting actor vertically by 12 pixels and back left the horizontal handoff frames unchanged but failed timing with 0.0833 drift. The earlier checks accepted all four altered clips.

These bounds allow tracking noise and short pauses. For a very short movement interval, three times the average step can cover an entire move. The checks cannot reliably distinguish a cut from fast motion in that case.

## Returning subjects

> A red cube named "Pip" and a blue ball named "Dot". "Dot" moves left, then at 0.45s "Pip" moves right, then "Dot" slides right, then at 1.6s "Pip" moves left.

Use two to six distinct color and shape combinations and three to six moves left, right, up or down. Introduce all subjects first and quote the moving subject for each action. Every name must have an action. “While” and “as” join moves in the same beat. Each subject may move only once per beat. Only “then” starts a new beat. Untimed cuts fall at equal fractions of the entire duration. In this two-second example the second cut is at one second. Each beat needs at least three frames.

For three or more subjects, `group_visibility` counts frames where every shape is detected. A missing subject fails this check and prevents timing and direction scores. Different colors need distinct hue masks. [Two subjects of one color](#repeated-colors-in-groups-and-orbits) require separate silhouettes and different shapes. Three-ball collisions have a separate check.

For every beat with simultaneous moves, `concurrent_travel` measures new forward progress along each requested axis. Sum the smallest advance across participants for each frame interval entirely within that beat. Each shared beat must reach 8% of the relevant frame dimension. This can undercount very slow or subpixel motion.

In a 720p studio render, three subjects traveled together until 0.8 seconds, then two reversed while the third held still. The two shared advances were 68.58% and 65.22%. Rescoring the same clip with the reversal at 1.4 seconds failed timing with maximum error 0.2724. Six balls moving vertically together in a procedural render reached 56.12% shared advance. A sequential version scored zero against the simultaneous request.

A 720p studio render of a Bright Ember ball, green cube and Deep Ocean Blue ball passed all 48 frames with maximum fit error 0.0012. Moving the first requested cut from 0.4 to 0.7 seconds raised the error to 0.2368. Asking for a blue cube instead reduced group visibility to zero. A 512×288 procedural render tracked six balls moving vertically in reverse declaration order for eight frames each. All six remained visible for 48 frames with maximum error 0.0033.

The verifier fits the starting position and signed travel distance for each move from decoded centers. Each actor moves linearly during its own beats and holds during the other actor's beats. Direction checks follow declaration order and require at least 10% of the relevant dimension per move in the requested direction. Fit each axis separately and require maximum error within 3.5% of the corresponding dimension. On an unused axis the total drift must stay within the same limit. Smaller timing differences can pass. This check cannot establish identity through occlusion or verify variable speed.

A two-second 720p studio test tracked a Bright Ember cube and Deep Ocean Blue ball through all 48 frames and six moves. The largest normalized errors were 0.0014 and 0.0012. Moving the fourth requested cut from 1.4 to 1.22 seconds raised them to 0.2162 and 0.2063 on the same file. Reversing only the ball's middle instruction failed its direction check.

In a 720p studio test a Bright Ember ball moved down, a Deep Ocean Blue cube moved up, then the ball moved right and the cube moved left. Both appeared in all 48 frames. Maximum errors were 0.0005 and 0.0011. Rescoring the upward move as downward failed direction alone. Changing it to leftward also failed timing with 0.60 vertical drift. In a separate procedural clip the cube moved down while the ball moved up, with concurrent travel of 54.4% of frame height. Crossing tracks can obscure a subject and fail visibility.

## Mixed travel during pans

For a [percentage path paired with a direction](COMPOSITION.md#combining-a-path-with-a-direction), the verifier measures camera travel from the visible landscape. It adds that offset to the horizontal position of the directional actor before checking travel, timing and drift during a hold. The percentage path stays in screen coordinates. Missing camera offsets leave relative travel and timing unsupported. An independent fixture panned across two stationary shapes. The cube followed its requested screen path, while the ball's apparent leftward motion failed the scene-relative direction check.

In a 1280×720 enhanced procedural render, a Bright Ember ball followed a curve and a Deep Ocean Blue cube moved left in Alpine Divide. These local registry names resolved to two colors and a mountain setting. A similarly tinted mountain background initially hid the cube from the tracker. When the 99th percentile of matching chroma exceeds the 90th by at least 40%, the tracker can examine pixels a quarter of the way up that gap and above. It requires a filled center, a matching silhouette and stronger chroma than the surrounding region.

Rescoring the same H.264 file recovered both shapes in 48/48 frames. The ball's maximum normalized error was 0.002. The cube began moving at frame 19 for a requested handoff at frame 18. It traveled left by 53.7% of the frame width on screen and 67.3% relative to the mountains. Measured camera travel was 13.6%.

### Dim silhouettes and edge peaks

At 320×192, the first run passed 27 of 32 seed-42 clips across two landscapes, both pan directions, simultaneous and sequential travel, and four route combinations. Two leftward city pans lost one and four paired detections. Three rightward mountain pans showed only 18, 15 and 14 matches in their weakest 24-frame windows.

In city shots, compression distorted the edge of the red ball. If a connected color patch fails the ellipse test and spans at least 24 samples in each dimension, the verifier can retry that test with a 5×5 majority filter. At most 5% of the patch area may change. The original pixels still determine the shape check and position. Hollow rings and angular patches remain negative controls.

In mountain shots, a vignette darkened the sky near the sides. When the middle half of the sky is bright, each outer quarter now uses the local mean brightness between 10% and 20% of frame height, bounded to 110–135. The required brightness drop still exceeds 45 levels. The verifier also excludes summit candidates inside tracked subject boxes. This prevents the top of a moving ball from supplying a missing summit. A bounding box can hide some real scenery near its corners.

Repeating the same 32 clips passed all 32. The two city clips each retained both subjects for 48/48 frames. The three mountain clips reached 23, 24 and 24 matches in their weakest windows. Their reports counted one, zero and six frames with a temporarily obscured peak respectively.

A separate run with seed 8 passed the same 32 combinations. Both runs used two-second H.264 clips at 24 fps with a red ball and green cube. Other hue combinations, lighting, resolutions and foreground shapes remain untested in this sweep.

## One path and one direction

For [mixed travel](COMPOSITION.md#combining-a-path-with-a-direction) the verifier checks both silhouettes in every frame. One actor must follow the requested percentage path, including any hold before or after it. The other must move at least 10% along the requested axis with at most 2.5% backward drift.

For a handoff, the directional actor must stay within 0.025 of its waiting position. The measured start or stop must fall within 1.5 frames or 2.5% of clip length of the requested time, whichever is larger. For simultaneous travel the verifier projects the path actor's movement along each requested step and caps the result at that step's length. It sums the smaller of this progress and the partner's new forward progress per frame. The total must reach 0.08. A test where the second actor moved only during the first actor's hold passed both spatial checks and failed timing.

All eight 320×192 H.264 tests passed with horizontal and vertical travel, both actor orders and both timing modes. A two-second 1280×720 studio render used local registry colors Bright Ember and Deep Ocean Blue. Both actors were visible in 48/48 frames. The curved ball's maximum normalized error was 0.0069. The cube moved left by 67.8% of frame width, starting at frame 19 for a requested handoff at frame 18. Controls changed the direction, a waypoint or the handoff time independently. Each failed its corresponding check.

The balanced worker can retest the combination in its existing two-second slot, preserving shape, color, direction, curve and relative timing. For a [mixed pan](#mixed-travel-during-pans), the probe also retains the landscape and camera direction. Very short travel and overlapping silhouettes can prevent reliable measurement.

## Percentage paths

When the presentation clock is valid, the Python report includes `routeRequest` for a colored subject on a percentage path or a pair with at least one path. It lists the RGB colors, box flags and routes in prompt order. It also includes the requested landscape or weather and pan direction when present. Each route gives percentage coordinates, any curved interpolation and any timed interior arrivals in frame units. A direction-only partner has a direction instead. Pairs also record whether they move together and any explicit handoff frame. These are requested values reconstructed from the brief at the decoded rate. The waypoint checks still measure actual positions in the video. [Balanced retries](DISCOVERY_FEEDBACK.md#percentage-path-probes) compare the request with the queued route and setting.

A fixed camera in procedural rain or snow now locks the gradient and disables time-varying background grain while precipitation and actors keep moving. At 256×144 and 24 fps, peak mean background drift for a red cube on a timed curve fell from 22.146 to 2.060 in rain and from 10.007 to 1.506 in snow. The verification threshold stayed at 5. Both falling-particle checks passed.

For each colored ball or box, read the percentages and optional arrival times directly from the original prompt. Interpolate untimed arrivals between the surrounding times, including the start and end of the action. Compare the measured center in every decoded frame against the requested route. The largest Euclidean error must stay within 0.045 in normalized frame coordinates. The report identifies the worst frame. The verifier needs three frames per straight segment or six per curved segment. Invalid timing and multiple routes for the same actor are outside this check. Small timing changes can be indistinguishable within the position tolerance.

For [smooth paths](COMPOSITION.md#smooth-paths), the verifier independently evaluates a monotone cubic Hermite polynomial from the requested points and times. It also calculates the straight route through those points. Where the predictions differ by at least 0.02, at least 80% of measured centers must be closer to the curve. A route with fewer than three such samples cannot pass as curved. The verifier never reads the renderer's Bézier controls.

A 720p studio render of the example curve using the Bright Ember registry alias had maximum error 0.0028. Rescoring the same file as straight motion gave 0.0601. Changing the first turn to 1.1 seconds gave 0.3286. Both counterexamples failed. In a separate two-second procedural render, a curved ball and a straight-moving box were detected together in all 48 frames, with maximum errors 0.0051 and 0.0069 respectively.

For two subjects with distinct hues, `while` and `as` give each route the whole clip. With `then`, the verifier expects a handoff halfway through the clip unless a timestamp is given. It tests the initial and final holds outside each active interval. The `waypoints_1` and `waypoints_2` results follow the order of the actions, even if the subjects were introduced in reverse order. Both shapes must be visible in every frame. A missing shape fails `two_subjects` and leaves its route unmeasured. The other route can still be scored. Overlapping paths with occlusion need a separate visibility model.

In a two-second 720p studio clip with simultaneous paths, the Bright Ember ball and Deep Ocean Blue box both appeared in all 48 frames. Their maximum errors were 0.0071 and 0.0030. Changing only the box's intermediate height from 83% to 50% raised its error to 0.3278 and left the ball score unchanged. In a procedural clip with the same points and a 0.75-second handoff, maximum errors were 0.0047 and 0.0073. Rescoring that clip as simultaneous motion failed both routes at frame 18.

In a two-second 720p studio clip a Bright Ember cube reached the first turn at 0.5 seconds and the second at 1.25 seconds. Maximum position error was 0.0031. Rescoring the same file without the first timestamp increased error to 0.1231. Moving that timestamp to 1.2 seconds increased it to 0.4969. Both counterexamples failed.

A procedural Deep Ocean Blue ball held its position from 0.5 to 1.5 seconds. Correcting the lighting normals for the projected sphere improved visibility from 21 to 48 of 48 frames at 512×288. Maximum position error was 0.0067. The verifier rejected a brief that ended the hold half a second early.

The box check requires a compact silhouette with colored corners and coverage beyond the inscribed ellipse. It treats a cube, square, box or block as a projected box. A highly rotated or partly hidden object can fail, and the check cannot certify physical depth. A 720p Bright Ember cube followed the same four-point route as the ball example below. All 48 frames passed with maximum error 0.0028. Rescoring the cube as a ball yielded zero matching frames.

A two-second 720p studio render using the Bright Ember registry alias followed (20%, 70%), (35%, 20%), (65%, 80%) and (80%, 30%). All 48 frames contained the subject. Maximum error was 0.0071 at frame 12. Separate regression tests rejected an omitted or displaced middle point while keeping the endpoints unchanged.

## Three-ball collisions

### Water behind three balls

With three measured silhouettes the verifier can exclude crowded rows below the horizon if each retained row still has 60% visibility. It needs an uninterrupted lower band of at least 24 sampled rows and at least half the original water analysis height. The sky and horizon keep their existing visibility requirement. For two adjacent frames with different crops, the comparison uses the common bottom rows and the same visible pixels. Moving the crop over synthetic frozen water failed the motion test as expected.

A cool snow background can also match a blue ball's hue. When the ordinary collision detector misses a disk and matching pixels cover more than 10% of the frame, the verifier also checks for a distinct disk with stronger color than its surroundings. It still requires measured contact and motion transfer.

All 54 two-second H.264/AAC renders at 256×144 passed across rain, snow and ocean, both engines, 12, 24 and 60 fps and seeds 8, 42 and 101. The first ball used a registry alias for RGB (240, 48, 18). The setting used interpretation or semantic aliases. All 54 failed after moving the requested first contact from 0.5 to 0.25 seconds and all 54 failed a changed setting. For the 18 ocean clips and two additional ocean clips at 1280×720 and 24 fps, replacing the requested blue ball with yellow failed three-subject visibility in all 20 cases. Both 720p clips passed the original request and failed the changed timing and setting.

### Water behind longer chains

The same lower-band rule applies to four through six detected balls. When an ocean collision disk shares a hue with the surface, the verifier searches above the 90th percentile of matching pixel chroma. It requires a compact disk with a filled, centered core at a higher threshold. For a small mask with a distorted rim it checks the stronger interior against the adjacent decoded frames. Synthetic square and hollow patches failed, and changing the mask over a stationary surface did not count as wave motion.

In a second sweep using the same aliases, seeds, rates, engines and duration, 53 of 54 ocean clips at 256×144 passed. The six-ball procedural clip at 12 fps with seed 42 showed a 16-pixel red core at the first contact and a 22-pixel silhouette one frame later. That exceeded the allowed width change, leaving only 23 of 24 frames verified. Both six-ball clips at 1280×720 and 24 fps with seed 8 passed.

All 55 passing clips failed three changed requests each. These moved the first contact to 0.15 seconds, substituted rain, or changed the participants. For four balls the last change replaced yellow with cyan to test whether the water could supply a missing ball. For five and six it exchanged blue and green to test the order of motion transfer.

#### Measuring a narrow color fringe

The verifier now includes the original hue mask around a compact, independently detected core when the mask adds at most two pixels to each dimension. Its aspect ratio must be between 0.7 and 1.3 and its fill between 65% and 89%. Every row and column must contain matching pixels and each outer edge needs at least two. The core still supplies the center. The width comparison with adjacent frames keeps its 25% limit.

At frame 4 of the previously missed 12 fps contact, the full mask measured 18×20 pixels. All 24 frames passed and the measured contacts landed on frames 4, 8, 12, 16 and 20. A lossless video re-encode with the original audio passed. Three further copies erased the first ball, replaced it with a square or removed its center at frame 4 alone. Each failed with 23 visible frames.

All 60 six-ball ocean clips passed at 256×144 across seeds 1 through 8, 42 and 101, both engines and 12, 24 and 60 fps. Both 720p cases passed again. All 62 rejected each of the three changed requests above. These checks cover isolated rim damage. A missing silhouette or adjacent frames that both require compact-mask recovery still cannot establish a contact.

### Contact evidence

For a [three-ball chain](COMPOSITION.md#three-ball-collisions), the verifier identifies three distinct hues in prompt order. It requires all three balls in every frame and at least nine frames. For each neighboring pair it finds the minimum horizontal separation along the initial direction of travel. Median decoded radii keep a one-pixel change in the outline from shifting the estimated contact frame. Both surface gaps must be within 2.5% of the frame width of zero and the vertical spread of all centers must stay within 5% of frame height.

Each ball must move more than 10% of the frame width in its turn. The two contacts must occur in order, leaving at least two frame intervals for each move. The active track must stay within 2.5% of frame width of a straight line over time. Before and after that move the horizontal range may reach 3.5%. The verifier locates contacts independently of any schedule. It checks the two audio onsets against the measured contacts when impacts are requested. These tests cannot establish exact conservation of momentum.

All eight two-second 320×192 procedural and studio clips passed at 12, 24, 30 and 60 fps. Reversing the first and last colors failed all eight. On a 1280×720 H.264/AAC studio clip with Bright Ember, green and Deep Ocean Blue, all three subjects were visible in 48/48 frames. Contact occurred at frames 16 and 32, with measured gaps of 0.20% and 0.08% of width. Impact offsets were 0.16 and 0.08 frames. Muting the clip yielded zero onsets. A 125 ms delay failed synchronization at offsets of 2.96 and 2.80 frames.

### Longer collision chains

The same checks now cover two through six balls. The verifier resolves quoted roles from the prompt before it tracks the colors. It reports visibility under `two_subjects`, `three_subjects` or, for larger groups, `group_visibility`. Each move needs at least three frames of total clip budget per ball and at least two measured frame intervals between contacts or endpoints. Minimum horizontal travel is 10% of frame width for pairs and triples, then 30% divided by the number of balls for larger groups. The slowest measured speed must reach 65% of the fastest. Both the linearity and hold checks apply to pairs too.

In five independent 256×144 two-ball H.264 fixtures at 24 fps, contact stayed at frame 24. The clean transfer passed. The old check also accepted a jump directly to contact, a 25-pixel vertical jump and an outgoing ball traveling at half speed. All three now fail. A ball that moved again after transferring its speed failed both versions.

At 320×192, 23 of 24 two-second clips initially passed across four to six balls, both renderers and 12, 24, 30 and 60 fps. The five-ball procedural clip at 30 fps tracked the full group in 59 of 60 frames and failed. All 24 incorrect color orders failed. In the [named four-ball example](COMPOSITION.md#longer-chains-and-named-participants), both renderers produced contacts at frames 12, 24 and 36 at 24 fps.

A 720p studio clip with Bright Ember, green, blue, yellow, cyan and magenta passed all 48 frames. The five contacts landed at frames 8, 16, 24, 32 and 40. All five impact sounds were within 0.16 frames. Substituting Deep Ocean Blue for blue made its hue too close to cyan to distinguish independently and left the interaction unsupported.

### Compressed rims at contact

When two balls touch, compression can make a curved edge appear square for one frame. If exactly one ball is missing, the verifier looks for a compact patch of its hue beside the preceding or following ball in the collision order. At 55% and 60% of peak RGB spread, the patch must retain at least 60% of its pixels and show a filled, centered elliptical core. The verifier uses the measured patch center and size only if both adjacent frames independently show the same ball nearby at a similar size. It never fills a blank frame or accepts consecutive retries for that ball.

For timing, the verifier compares the minimum gap with the neighboring frames using a five-frame triangular average. It may move the estimated contact by one frame only when the two raw gaps differ by at most half a sampled pixel. The contact check uses the original gap at the chosen frame. No audio or planned timing enters the choice.

The 320×192 five-ball example at 30 fps recovered frame 12 and passed with 60/60 detections. Covering the first ball at that frame reduced visibility to 59/60 and failed. Delaying the audio by 125 ms left all detections intact and failed sync by 3.6 frames at each contact.

In six-ball procedural clips at 256×144, the second contact moved from frame 33 to 32 at 48 fps and from 41 to 40 at 60 fps. The respective sound offsets fell from 1.32 and 1.40 frames to 0.32 and 0.40. All 48 two-second clips passed across both renderers and four, five and six balls. Tests used 12, 24, 30 and 60 fps at 320×192 and 24, 30, 48 and 60 fps at 256×144. All 48 incorrect color orders failed. Longer occlusions and indistinguishable hues remain outside this check.

### Requested contact times

For [scheduled collisions](COMPOSITION.md#scheduling-collisions), `contact_timing` compares each requested time rounded to the nearest video frame with the corresponding decoded closest approach. One frame of error is allowed. Unspecified entries in the expected list are null. Invalid ordering, times at clip edges and missing tracks cannot earn a timing pass. Short phases may still fail motion transfer if the movement is too small to establish a handoff. Audio onsets are checked against visible contact separately.

In two-second 320×192 procedural and studio clips at 12, 24, 30 and 60 fps, requests at 0.5 and 1.4 seconds produced contact frames [6, 17], [12, 34], [15, 42] and [30, 84] respectively in both engines. All eight clips failed when rescored with the first hit requested at 0.8 seconds. A 1280×720 studio run at 24 fps with local Bright Ember and Deep Ocean Blue color bindings measured frames 12 and 34 and AAC onsets at 0.5 and 1.4 seconds.

## Hard and soft studio shadows

The `shadow_softness` check looks beside a single tracked ball or box, opposite the requested light. It measures a vertical brightness profile across a narrow strip of floor. The baseline interpolates between the median brightness at each end of the strip. A shadow needs a dip of at least ten RGB levels near the subject's base and one connected interval at half that depth. The verifier interpolates the two crossings and divides the width by the larger tracked dimension. An absent shadow fails. A lost track leaves the check unsupported. A clipped strip or a subject under 20 sampled pixels tall prevents a pass. Other frames can still establish a failure.

| Subject | Hard shadow | Soft shadow |
| --- | --- | --- |
| Ball | 0.08 to below 0.26 | 0.26 to below 0.50 |
| Box | 0.08 to below 0.20 | 0.20 to below 0.50 |

At least 80% of frames must match in each roughly one-second window. A moving Bright Ember cube under warm left lighting at 1280×720 and 24 fps measured 0.1542 for hard and 0.2529 for soft. Both weakest windows matched 24 of 24 frames. The separate light direction and cast checks passed in both clips.

With Bright Ember and Deep Ocean Blue, two shapes, two sides and both shadow requests, all 32 two-second clips passed across 320×192 and 256×144. At 320×192, all 32 additional clips combining warm or cool lighting with hard or soft shadows also passed. All 64 swapped softness requests failed. At 256×144 with seed 8, 29 of the 32 combined clips initially passed. The tracker missed one to four frames on three moving Deep Ocean Blue subjects, leaving shadow width unsupported.

This measures the apparent width of a shadow on the studio floor. A dark stripe can imitate it. The thresholds do not establish physical emitter size or model arbitrary surface angles, multiple lights or airborne objects.

### Dark subjects on tinted backgrounds

A cool backdrop can share a blue subject's hue. If the usual single-subject tracker finds no shape, the verifier divides each hue-matched pixel's RGB spread by its brightest channel. A dark object can retain a strong color even when the absolute spread is small. At saturation cutoffs of 22% and 30%, both masks must show the requested shape with similar centers. The stronger mask must retain at least 70% of the area and fill most of the central rectangle. The outer mask must have median saturation of at least 45%, occupy at most 15% of the image and fit tightly inside a single outline at least 20 pixels across in each dimension.

With the fallback, the three affected tracks reached 48 of 48 frames and all 32 combined clips passed at 256×144 with seed 8. All 32 swapped softness requests failed. Repeating the shape checks across that set and two more sets with seed 42 at 256×144 and 320×192 rejected all 96 swapped shapes. Before widening the floor sample, 95 of the 96 original requests passed. The 256×144 seed 42 blue cube under cool soft light from the right failed shadow width with 19 of 24 matches in the first second, one short of the minimum. The fallback cannot reliably separate similarly saturated overlapping subjects.

### Small box shadows

A box 38 pixels tall originally provided just five columns for the median brightness profile. In the failed blue cube clip, shifting that strip by one pixel could change a measured width of zero to 23% of the subject size. For small boxes the verifier now expands the sample outward toward eight columns. It stops at a quarter of the box height from the edge or the frame boundary. The original minimum strip must still fit. The peak depth, width intervals and 80% match requirement remain unchanged. Tests on both sides check that a three-column artifact alone cannot establish a shadow and three blank columns cannot erase a broad one.

The blue cube's weakest window improved from 19 to 24 matches out of 24, with a median width ratio of 0.2475. All 128 two-second clips passed at 24 fps across 256×144 with seeds 8, 42 and 99 and 320×192 with seed 42. Each set covered both registry colors, both shapes, both light directions and all four cast and softness combinations. All 128 reversed softness requests failed the shadow check. Wider sampling can still include unrelated dark features on a patterned floor.

## Warm and cool studio lighting

Try “A Deep Ocean Blue ball moves right. Cool light from the right. Fixed camera.” With RGB (14, 70, 121) at 1280×720 and 24 fps, the verifier tracked the ball across all 48 frames. The right side was brighter by a median of 24 levels. The median red minus blue difference divided by mean RGB was −0.1706 in the surrounding field. Both lighting checks matched 24 of 24 frames in their weakest windows.

The `light_cast` check excludes the tracked ball or box. It samples every fourth tracking pixel on both axes, keeping midtones with mean RGB from 32 to 225, channel spread up to 26% of that mean and green within five levels of the red and blue midpoint. Each quadrant needs at least 12 usable samples and at least one sixteenth of the whole grid. Insufficient coverage leaves the check unsupported.

At least three quadrant medians must reach +0.035 for warm or −0.115 or lower for cool. The thresholds account for the default studio's slightly blue background. At least 80% of frames must qualify in every roughly one-second window. A tinted backdrop can mimic this appearance. The check cannot measure a lamp's physical temperature or distinguish white balance from a lighting change.

In 48 two-second H.264 clips we combined Deep Ocean Blue and Bright Ember, moving balls and cubes, left and right lighting, and warm, cool or unspecified casts. The two runs used 320×192 with seed 42 and 256×144 with seed 8. All passed and all 48 swapped-shape requests failed. On a cool field the moving blue ball initially appeared in only 42 frames under right lighting at 320×192. Retrying with higher chroma thresholds and requiring an elliptical outline recovered the six missing detections.

## Lighting on two subjects

For placement, following, two directional moves, paired paths and non-mirror orbits, `light_side` measures both tracked shapes in prompt order. Both must be brighter on the requested side by at least 12 levels in the same frames, covering at least 80% of every window. The report gives two medians in `medianRightMinusLeft`. A single subject still reports one number. The optional `light_cast` check masks both bounding boxes before sampling the background. Missing tracks leave lighting unsupported.

Cool floor reflections can stretch a blue cube's apparent height. For an individually segmented box under directional light, the tracker tries two chroma thresholds at 34% and 44% of the 99th percentile. The usual test requires both to retain at least 80% of the pixels, fit a box and agree on each of its four edges within three pixels. For [small faces](#small-boxes-and-tinted-floors) the tracker also checks for compressed corners and a localized floor reflection. For pairs the ordinary tracker runs if these checks fail. For a single box with requested lighting or finish, the ordinary tracker runs first.

All 48 two-second clips passed at 24 fps across six red and blue pair arrangements, two key directions, warm and cool casts and two resolutions (256×144 and 320×192). Reversing the requested direction failed in 48 of 48 cases. Swapping the cast also failed in 48 of 48. A composite with opposite lighting on the two subjects passed shape and cast checks but matched zero frames for either shared direction. These measurements cover visible lighting cues on simple geometry. They cannot establish physical realism.

### Lighting during independent moves and orbits

The verifier tracks sphere finishes in prompt order during both simultaneous travel and timed handoffs. It checks lighting even during the stationary portion of each track. Both shapes must remain visible. See [partial shadow visibility](#partial-shadow-visibility) for how the verifier handles obstruction and clipping.

At 256×144 and 320×192, 24 two-second studio clips passed with warm hard or cool soft light from either side. These included simultaneous moves by two spheres, two spheres following successive paths and a cube moving alongside a sphere. In 16 additional orbits, direction and cast passed, but shadow width was unavailable in part of the orbit. The original check marked all 16 unsupported. At 1280×720 we used the Bright Ember registry alias and omitted the shadow requirement on orbits. All 20 HD clips passed. Reversing the requested light direction failed the direction check on all 60 files. The sweep used 24 fps and seed 42.

### Paired shadows

For these pairs, the verifier measures a floor strip beside each subject using the [shape-specific shadow thresholds](#hard-and-soft-studio-shadows). Both widths must match in the same frames, covering at least 80% of each window. The `shadow_softness` report gives the two median width ratios in prompt order. The verifier excludes the neighboring bounding box from the floor sample. Nearby shadows can still blend.

#### Partial shadow visibility

If a neighbor intrudes on a strip, the verifier uses the larger clear section only when it still contains at least four columns and 75% of the original width. Otherwise the sample is unknown. Obscured frames remain in the denominator and never count as matches. If fewer than 80% match, the verifier tests the most favorable interpretation of every unknown. A window still below 80% proves failure. Otherwise the result is unsupported. A mismatch on one visible subject counts against both interpretations even when the other strip is hidden.

The report records `obscuredFrames` for the reported window and `clippedOrSmallFrames` for the whole shot. A clipped or undersized sample anywhere prevents a pass. Medians use measured widths only. A wholly hidden subject has a null median.

We tested two clockwise turns at 24 fps for two seconds with seed 42. With the new visibility check alone, 21 of 36 clips passed and 15 lacked enough evidence. The studio now reserves floor space for a tilted cube and its shadow in non-mirror orbits. All 36 rerenders passed and all 36 reversed softness requests failed. The sweep covered sphere around sphere, sphere around cube and cube around sphere, with warm hard and cool soft lighting from either side. The smaller renders used red and blue at 256×144 and 320×192. The 1280×720 renders replaced red with the Bright Ember registry alias. These measurements use the default 27% radius.

A blue cube following a red ball under cool light from the left at 1280×720 measured 0.1553 and 0.1984 for hard shadows, then 0.2572 and 0.3269 for soft. Both weakest windows matched 24 of 24 frames. Combining a hard shadow on one side with a soft shadow on the other in a separate split-screen test matched zero frames for either request.

At 256×144, the moving blue cube initially scored 18/24 under soft cool light. The two color masks lost two pixels on each side, changing the width by four. Comparing each edge directly kept the tracker from including a floor reflection. All 96 two-second clips passed at 24 fps across six arrangements, both sides, warm and cool casts, hard and soft shadows and two resolutions (256×144 and 320×192). All 96 reversed shadow requests failed, as did both reversed requests at 1280×720.

## Light direction on a sphere

“A Bright Ember ball moves right. Light from the left. Fixed camera.”

For a single saturated ball, `light_side` compares the brightest RGB channel at mirrored points inside the tracked silhouette. It uses the median difference to reduce the influence of highlights and excludes the rim. The requested side must be brighter by at least 12 on the 0–255 scale in at least 80% of frames in every [window](#continuity-across-window-boundaries). The report gives the weakest window and the clip median, with positive values for a brighter right side. Tracking gaps or a diameter below 16 sampled pixels leave the light check unsupported.

In a two-second 1280×720 H.264 test, Bright Ember (240, 48, 18) moved right by 68.5% of frame width. The verifier tracked all 48 frames and measured a median difference of −33. The weakest window matched 24 of 24 frames. A separate regression reversed the sphere shading for frames 20–27 at 24 fps. Each aligned second still matched 20 frames, but the sliding window found only 16 of 24 and failed the clip.

This measures visible shading. A painted gradient can mimic a light source. The check cannot establish light position in 3D, warmth, softness or material properties.

## Light direction on a box

Try “A Deep Ocean Blue cube moves right. Light from the right. Fixed camera.” with Deep Ocean Blue bound to RGB (14, 70, 121). In a two-second 1280×720 H.264 clip at 24 fps, the cube traveled 68.6% of the frame width. The verifier tracked all 48 frames, measured a median right-minus-left difference of +17.216 and matched 24 of 24 frames in the weakest window.

For one saturated box at least 22 sampled pixels wide and tall, the verifier compares two vertical strips about 8–16% inward from either edge, between 40% and 70% of the height. Below 40 samples in width, each strip is two pixels wide and starts two pixels from the edge to stay inside the narrow face. To reduce the effect of neutral reflections it raises each RGB channel to the power 2.2, subtracts the minimum from the maximum and takes the inverse power. This matters on dark blue faces where a bright reflection can reverse the apparent direction.

The median difference between the strips must favor the requested side by at least 12 in 80% of frames in every [window](#continuity-across-window-boundaries). A step across about 12% of the width must account for at least 60% of the difference at a common position across rows. This rejects smooth gradients. The shape check also accepts compressed corners when the subject fills at least 78% of its bounding rectangle, at least 9% of its pixels fall outside the inscribed ellipse and one column within three pixels of either edge covers at least 70% of the height. For fills from 75% to 78%, the verifier also requires at least 1.5% corner pixels and a change in adjacent column counts of at least 60% of the height. The existing ellipse test still screens out tilted disks.

All 16 two-second studio clips at 320×192 and 24 fps passed with seed 42. They combined red, green, Bright Ember and Deep Ocean Blue with stationary or rightward motion and left or right light. At 256×144 with seed 8, the initial tracker missed 12 and 16 frames on the moving Deep Ocean Blue cube under left and right lighting. After the shape adjustment, all 16 clips passed at this size. The weakest right-light window matched 21 of 24 frames. This check assumes two visible faces with a nearly vertical seam. Painted panels can mimic the effect. The same measurement runs separately on supported pairs. Neutral colors and arbitrary orientations remain outside its scope.

## Box finish

A distant light gave nearly identical decoded profiles on glossy and matte flat faces. The [studio](STUDIO.md#finishes-on-two-subjects) now simulates a nearby strip reflection on nonmetal boxes. The verifier uses decoded color and shape tracks. It does not read the material recipe.

The box must span at least 22 sampled pixels on each axis. In the middle 30% strip from 40% to 70% of its height, the verifier takes each column's median weakest RGB channel. It measures the brightest adjacent pair using the dimmer of the two columns, between 45% and 78% of the width. Highlight lift is the difference from the brighter of two flanking medians at 34–45% and 78–88%. Matte allows at most 20 levels. Glossy and polished require at least 40. The two visible faces must differ by at least 12 levels in the [lighting check](#light-direction-on-a-box). Both tests must hold in at least 80% of every roughly one-second window.

All 60 local two-second H.264 clips at 24 fps passed at 256×144 and 320×192 with seed 42. We tested both light directions, three finishes, a stationary red cube, a moving green cube, a Bright Ember cube beside a ball, a following blue cube and an orbiting red cube. Median lift ranged from 60.75 to 64.5 for glossy and 77 to 82 for polished. Matte measured zero. Swapping the requested appearance between matte and reflective failed the affected finish check on all 60 files.

At 1280×720 all 12 further clips passed for a moving Bright Ember cube or a red cube beside a polished blue cube. The check assumes a broad visible front face in this studio orientation. It cannot distinguish painted highlights from true reflections or identify exact roughness.

### Small boxes and tinted floors

At 160×96 the initial 24-pixel minimum allowed only three of the same 12 clips to pass. Seven were unsupported and two moving clips lost the silhouette in two or three frames. Chroma subsampling sometimes reduced the measured span from 24 to 22 pixels. At 22 the comparison still uses seven rows and two columns on each face. When corners alone are inconclusive on a 22- or 23-pixel box, the lighting tracker requires at least 85% fill, at least 10% of pixels outside the inscribed ellipse and a long vertical edge.

For boxes with a shorter side of 22–26 sampled pixels, the original hue mask can confirm the 44% chroma core when the 34% cutoff loses corners. On cool floors a reflection below a box can account for more than 20% of the matching pixels. The alternative 44% and 54% cutoffs must each retain at least 70% and agree on all four edges within three pixels. This test only applies when the full mask extends at most three pixels above or beside the core and less than 60% of its height below it.

The expanded sweep passed all 144 two-second 160×96 H.264 clips at 24 fps, including the original 12. It combined three finishes, two light directions, warm, cool or unspecified tint and seeds 8 and 42. The scenes used a moving Bright Ember cube, two stationary cubes, a red cube orbiting a blue ball and a blue cube following a red ball. All 144 changed finishes failed the corresponding finish check. Reversing the requested light failed the lighting check on all 144 clips. Median lift was zero for matte, 52.5–63 for glossy and 69.25–82 for polished. Smaller faces and reflections extending far outside the footprint remain unverified.

## Sphere finish

“A glossy Bright Ember ball moves right. Light from the left. Fixed camera.”

The `finish` check samples the inner 78% of the tracked diameter on a single saturated sphere. At each pixel it takes the weakest RGB channel to detect bright neutral reflections. Highlight lift is the difference between the 99th and 75th percentiles of these values. For shading, it measures the spread from the 10th to the 90th percentile of the brightest channel.

* Matte requires highlight lift of 20 or less. Glossy and polished both require at least 40.
* Both require shading of at least 24 on a 0–255 scale. A flat disk with a single bright pixel fails.
* At least 80% of frames in every [window](#continuity-across-window-boundaries) must meet both thresholds. Missing tracks or diameters under 16 sampled pixels leave the check unsupported.

Two 1280×720 H.264 clips used the same Bright Ember color, motion and left light over 48 frames. Median highlight lift was 77.99 for glossy and 7.00 for matte. Median shading was 95.9 and 98.0 respectively. Each weakest window matched 24 of 24 frames. The regression suite swaps finish requests on the same files and requires the finish check alone to fail.

These thresholds describe appearance under studio lighting. Painted reflections can mimic gloss. The check cannot distinguish polished from glossy, measure numeric roughness or identify a physical material. Neutral subjects still need further work.

### Finishes in pairs

For placement and following, `finish_1` and `finish_2` refer to the first and second subjects in prompt order. Each explicitly described sphere uses the single-sphere thresholds above, including the 16-pixel minimum. A missing pair track leaves requested finishes unsupported. Boxes use the [face and reflection checks](#box-finish) below.

All 48 two-second H.264 clips passed at 24 fps. We combined six arrangements of red and blue spheres or sphere and box pairs with warm and cool lighting from each side at 256×144 and 320×192. Swapping matte and glossy on the same files failed all 80 requested finish checks. In separate placement and following tests with Bright Ember, changing one finish failed only that subject's check even with the registry bindings reversed.

### Orbit finishes

For a studio orbit, `finish_1` measures the moving subject and `finish_2` measures a colored center subject when requested. A missing silhouette leaves its finish unsupported. A mirror white center uses the separate moving reflection check. The same highlight and shading criteria apply throughout the orbit. These checks distinguish broad appearance classes. They cannot recover an exact roughness or distinguish glossy from polished.

All 36 two-second studio clips passed at 24 fps and seed 42. The sweep used two turns at radii of 20%, 27% and 36%, with the moving and center spheres alternating matte and glossy or a mirror white center paired with either finish. At 256×144 and 320×192 the outer sphere was red and traveled clockwise. At 1280×720 it used the Bright Ember registry alias and traveled counterclockwise. Swapping one requested finish at a time on the same files failed all 54 altered finish checks.

## Orbital motion

Track both distinct hues and requested silhouettes in every decoded frame. Measure the angle of the moving subject around the stationary subject using coordinates normalized by frame width and height. Unwrap the angles to count turns and check the requested direction. Allow one frame of travel plus 0.04 turns for the unsampled endpoint. Reject substantial reversals, jumps of 0.2 turns or more per frame, center drift over 3.5%, a radius below 10% or radius variation above 5%. The verifier needs at least eight frames per turn. It cannot establish gravity, a physical 3D orbit or the depth of the path.

In a 720p studio test with two counterclockwise turns at 24 fps, both subjects were visible in all 48 frames. The sampled path covered 1.958 turns. Center drift measured 0.1% and radius variation 0.2%. Regression tests rescore the same media with incorrect direction, turn count and center.

### Orbit timing

For an [explicit orbit interval](COMPOSITION.md#timing-an-orbit), `orbit_timing` compares unwrapped angular progress with the requested schedule on every decoded frame. Expected progress holds at zero before the interval, advances linearly inside it and holds at the requested number of turns afterward. Maximum error must stay within nine degrees. The report includes the worst frame. Direction and initial angle are checked separately. Intervals outside the shot or with fewer than eight frames per turn are unsupported.

All 64 two-second clips passed at 24 fps and seed 42 across 256×144 and 320×192, both renderers, both directions, a red ball around a blue cube and a red cube around a blue ball. Two turns at 27% radius started at 45° and ran over 0–1.25, 0.25–1.75, 0.61–2 or 0.37–1.42 seconds. Maximum error was 3.675°. Four additional 1280×720 studio clips with Bright Ember and the 0.25–1.75 second interval passed with maximum error 2.338°. Delaying the requested start by 0.2 seconds failed all 68 timing checks. A synthetic track that paused halfway through a turn and caught up passed direction and winding but failed timing.

### Orbit start angle

For an [explicit start angle](COMPOSITION.md#choosing-an-orbit-start-angle), `orbit_start` uses the first decoded frame's displacement from the center to the moving subject. It converts the displacement into degrees in normalized frame coordinates and measures the shortest circular distance to the request. A 359° observation is two degrees from a 1° request. The tolerance is five degrees. The radius, direction and number of turns have separate checks. This measures the initial angle only.

All 96 two-second clips passed at 24 fps and seed 42 across 256×144 and 320×192, procedural and studio rendering, both rotation directions, and a red ball around a blue cube or a red cube around a blue ball. We used two turns at 27% radius and starts of 0°, 45.5°, 90°, 180°, 270° and 359°. Maximum error was 2.045°. All 12 additional 1280×720 studio clips using the Bright Ember alias at 45.5°, 270° and 359° passed with maximum error 1.46°. Changing the requested start by 90° failed the angle check on all 108 files.

### Requested orbit radius

For an [explicit orbit radius](COMPOSITION.md#choosing-an-orbit-radius), `orbit_distance` compares the normalized distance between the two decoded centers with the percentage in the prompt. Every frame must be within two percentage points. The report gives the smallest and largest distance and the frame with the largest error. The separate `orbit_radius` check still measures stability. A steady orbit of the wrong size can pass stability and fail distance.

All 108 two-second H.264 clips at 24 fps passed at 256×144 and 320×192. The sweep combined 20%, 28% and 36% radii with one counterclockwise or two clockwise turns. Both engines rendered four ball and cube combinations. The studio also rendered a red ball around a white mirror sphere. All 108 changed radius requests failed the distance check. Initially eight mirror clips missed reflection alignment. Sizing the pair according to its projected shape and available space recovered the detail without changing the reflection thresholds.

At 1280×720 a Bright Ember ball orbited a Deep Ocean Blue cube twice clockwise. The 20% orbit measured 19.71–20.57% and the 36% orbit measured 35.37–36.68%. Both measured 1.958 turns before the unsampled endpoint.

## Mirror orbits

For “A red ball orbits a mirror white ball once clockwise”, the verifier estimates the outer subject's size from its decoded silhouette. It searches for a second, similarly sized disk using contrast across 32 points around the rim and checks that the interior is bright and neutral. For a box, it compares three possible disk sizes to account for the projected side faces. It excludes the tracked mirror from the outer subject's color mask, then measures the reflected hue at native resolution inside that disk. The color patch must point toward the moving subject within about 26 degrees, with its centroid between 42% and 94% of the disk radius. At least 80% of all frames must match. The orbit checks still apply.

In a 720p test with a Bright Ember cube, the reflected hue aligned in all 48 frames. Excluding the reflection from the outer track reduced measured radius variation from 0.057 to 0.025 in normalized coordinates. The cube traveled 0.979 clockwise turns before the unsampled endpoint. Tests reject a frozen reflection, an incorrect outer shape and a matte sphere. The check measures hue and movement inside a spherical mirror. It cannot establish the detailed geometry of a reflected image.

The two-second example matched 48 of 48 frames at 1280×720 and 45 of 48 at 320×192. The regression tests reject a matte surface and a frozen reflection even when the outer ball completes its turn. This check assumes a visible saturated subject and an isolated stationary white mirror sphere of comparable size. Small disks, heavy compression and colored lighting can cause missed detections. It cannot certify a material's physical properties.

At [desktop probe resolution](DISCOVERY_FEEDBACK.md#mirror-probes), compression left isolated red pixels just outside the mirror rim. The verifier now removes disconnected pixels when one component contains at least 95% of the remaining subject pixels. The red cube fixture went from 46 to 48 tracked frames out of 48.

## Two-subject dimensions

For a [sized horizontal or vertical pair](STUDIO.md#sizing-two-subjects), the verifier associates each hue with the shape requested in the prompt. It measures the box width and both ball spans independently with the single-subject tolerances below. Both silhouettes must be found in every frame. Center spacing and order are checked separately, along with either stillness or [following motion](#following-order-and-spacing).

For [vertical pairs](STUDIO.md#vertical-pair-dimensions), both renderers passed 64 two-second clips at 24 fps and seed 42 across 256×144 and 320×192. We tested above, below, following up and following down in both subject orders with a red ball at 12% or 16% diameter, a green cube at 18% width and centers 40% apart. Eight more 1280×720 studio clips passed with a 12% ball and the cube bound to the local Emerald Leaf registry alias. Rescoring the same 72 videos at 22% diameter failed all 72 diameter checks.

At 320×192 and 24 fps, both engines rendered two-second clips with the red subject left of the blue one, centers 40% apart. Swapping the shapes between the colors and pairing widths of 10%, 16%, 20% and 26% with diameters of 26%, 20%, 16% and 10% gave 16 passing deliveries. All 16 failed the width check when rescored at 13%. The largest observed ball span error was 1.25 percentage points.

For the same sizes, we tested the ball following rightward and the cube following leftward at 30% center separation. Both engines passed all 16 two-second deliveries across 768 frames. All 16 failed when rescored at 13% box width.

## Measuring box width

For a [projected width request](STUDIO.md#projected-box-width), the verifier measures the detected box’s horizontal extent in each decoded frame. It divides that span by the sampled frame width and compares it to the percentage in the prompt. Every frame must be within 1.5 percentage points. Missing silhouettes leave the size check unsupported. The report records minimum and maximum width and the frame with the greatest error.

At 320×192 and 24 fps, two-second tests covered stationary and rightward red cubes at 10%, 16%, 20% and 26% in both renderers. All 16 passed and all failed when rescored at 13%. A 1280×720 studio clip with a moving Deep Ocean Blue cube measured 20% to 20.31% across 48 frames at a 20% target. This check measures screen coverage. It cannot infer a physical edge length and may underestimate the span if a dark face loses its color or the cube leaves the frame.

## Measuring ball diameter

For a [fixed diameter](STUDIO.md#ball-diameter), the verifier reads the requested percentage from the brief. It measures both dimensions of the detected ball’s bounding box in every decoded frame, dividing both by the sampled frame width. Each dimension must be within two percentage points of the request. Their mean must stay within 1.5 points. The report gives the smallest and largest spans and the frame with the greatest single-axis error. Missing silhouettes prevent a size pass. Dark rims, clipping and low resolution can reduce the measured span.

For a bouncing ball whose hue mask is at least four pixels shorter than its width but still at least 85% as tall, the verifier checks for a dim lower rim. It reads consecutive rows below the central fifth of the mask, up to 6% of the width rounded to pixels. At least 70% of that strip must retain the hue and remain within five brightness levels of the lower edge or darker. A gap stops the measurement. A similarly colored, dark surface touching the ball can still confuse this check.

All 72 two-second local deliveries and 72 corresponding [balanced retries](DISCOVERY_FEEDBACK.md#bounce-probes) passed at 256×144. Each set covered 10%, 18% and 26% diameters at 12, 24 and 60 fps, both directions, two and three timed contacts, and procedural and glossy warm-lit studio renders. Each used one registry alias with RGB (240, 48, 18) and progressively quieter impacts. Changing only the diameter request by four or more percentage points failed size verification on every file. These measurements cover one saturated color and one aspect ratio.

In two-second 320×192 tests at 24 fps we rendered stationary and rightward red balls at 10%, 16%, 20% and 26% diameter in both engines. All 16 passed and all failed when rescored at 13%. Before fixing procedural radius variation, a moving 20% ball measured 23.75% to 24.37%. With the fix it measured 20% to 20.62%. A 1280×720 studio run with the local Bright Ember color binding measured 18.75% to 20% over all 48 frames for a 20% request.

## Relative placement

For a [static pair](COMPOSITION.md#placing-two-subjects), the verifier measures the two requested shapes and hues in every frame. It checks that the signed distance between centers exceeds half the sum of the measured widths or heights along the requested axis. Each center must stay within a range of 2.5% on each axis throughout the clip. When the prompt gives a distance, every frame must match within 2.5 percentage points. Without a distance the verifier checks order and stability independently of the planner’s defaults.

Two-second 320×192 clips covered all four relations in both renderers at 24 fps. The vertical cases used 30%, 42% and 60% separation. The horizontal cases used 20%, 50% and 70%. All 24 clips passed, and all 24 failed when rescored at 35%. In a 1280×720 studio clip with a Bright Ember ball above a Deep Ocean Blue cube, the measured distance was 40.6% of frame height against a 40% request. A moving pair can retain the correct order while failing the hold check. The verifier needs two distinguishable subjects and cannot establish placement through occlusion.

## Following order and spacing

For [horizontal following](COMPOSITION.md#following-a-subject) the verifier tracks the requested hue and shape of each subject in every frame. It needs at least six frames. When direction is unspecified it infers direction from the leader’s net travel. Each subject must move at least 10% of frame width in that direction and pass the backward drift and jump checks. Both tracks must fit in a vertical range of 5% of frame height.

The follower must stay behind the leader by more than half the sum of their measured widths. Center spacing may vary by up to 3.5% of frame width across the clip. An explicit spacing must hold within 2.5% of frame width in every frame. The report lists measured travel, minimum signed distance and the range of center spacing.

We decoded 72 two-second 320×192 clips across both renderers, four shape combinations, three spacings (16%, 30% and 50%) and 12, 24 and 60 fps. All passed and all failed after changing the requested spacing to 22%. In a 1280×720 studio render at 24 fps, a Bright Ember ball followed a Deep Ocean Blue cube leftward with measured spacing of 29.89% to 30.15% against a target of 30%. These tests cover a straight horizontal path and two distinguishable subjects.

### Vertical following

For “up” and “down”, the verifier measures displacement, order and spacing along the height of the decoded frame. It compares the signed distance between centers with half the sum of the measured silhouette heights. Horizontal drift across both tracks must stay within 5% of frame width. The same travel, reversal, jump and spacing tolerances apply along the new axis.

All 120 two-second H.264 clips passed at 24 fps. The sweep covered both renderers and directions, five pairings including a same-color ball and cube, default spacing and both limits at 256×144 and 320×192. All 120 reversed directions failed motion verification. In two 1280×720 studio clips, a Bright Ember ball followed a Deep Ocean Blue cube at a requested 40% spacing. Measured gaps ranged from 39.15% to 39.66% upward and 40.36% to 40.91% downward. Both reversed requests failed. These checks measure motion in the image plane and cannot determine physical depth.

## Depth order during a pass

For a pass behind or in front, require both shapes at the endpoints, the moving subject on opposite sides of the target, and a close approach on each side. At the deepest overlap the foreground subject must be centered near the original target. Its visible area must stay above 65% of its endpoint average throughout the clip. The rear hue must lose over 62% of its area with partial cover on both sides of the minimum. A cut that removes the rear subject abruptly fails this test.

When a ball passes in front of a box, the corners can stay visible throughout. Use 80% of the ball’s average endpoint area as the required loss, clamped to 40–62% of the box’s endpoint area. In a 720p studio clip with a Bright Ember ball passing in front of a Deep Ocean Blue cube, the cube lost 56% of its area at frame 25 of 48. The ball retained at least 98.4%. Regression tests rescore mixed pairs with either shape changed or depth reversed across both renderers.

### Continuity through a crossing

The `crossing_continuity` check measures both tracks beyond the endpoints. A target that moves away and returns must still stay within 0.035 of its starting position in normalized image coordinates. The mover must remain within 6% of the perpendicular frame dimension from the target's line and backtrack by at most 2.5% of the travel dimension. Forward travel per frame may reach the larger of 1/16 of that dimension or three times the average approach or departure speed. Across a gap in the track the verifier uses the mean step over the elapsed frames.

On either side toward maximum cover, the rear subject's area may recover at most 22% of its endpoint average from any earlier low. This catches an unrelated disappearance even when the intended crossing looks correct. Below 95% visibility the rear center can shift with its clipped silhouette, so only visible portions contribute to the position checks. At a shared edge a single foreground detection may be missing if the adjacent frames both show it, the foreground retains 90–110% of its area and the rear falls below 90%. The test cannot see motion during total cover or rule out every small pause.

Five altered H.264 clips previously passed despite a target excursion, sideways detour, reversal, jump or unrelated dropout. All five now fail while still passing the depth and endpoint checks. The measured target excursion was 0.1111 and the jump covered 15.6% of frame width in one frame. Four corresponding vertical faults with the mover in front also failed. The clean versions passed.

The first implementation rejected six of the 128 directed clips below near partially covered silhouettes. All 128 passed after accounting for clipping and isolated shared-edge detection gaps. Two additional 1280×720 studio clips showed a Bright Ember ball behind a Deep Ocean Blue cube. Target drift was 0.0028 top to bottom and zero to four decimal places right to left.

### Directed passes

The `crossing_direction` check compares the mover's two decoded endpoints with the stationary target on the requested axis. The mover must start and finish on the specified sides, each at least 10% of the frame dimension from the target. Depth and timing remain separate checks. During a vertical pass the approach must come within 28% of frame height and 6% of frame width on each side of maximum cover.

We tested all four directions, both depth orders, four ball and cube combinations and both renderers at 256×144 and 320×192. The 128 two-second clips used 24 fps and requested alignment at frame 18. Five vertical studio passes between boxes initially missed timing because too few frames showed the entire rear box. Reducing the vertical pair's radius and extending its travel left one miss. Including the visible foreground track during partial cover resolved that case. All 64 vertical and 64 horizontal clips passed, and reversing the requested direction failed all 128 direction checks. Severe overlap, very wide frames and crossings near a clip boundary can still leave too few observations.

### Timing a pass

A small ball can be fully hidden behind a box for several frames. The first frame of maximum cover can therefore precede center alignment. For a [timed crossing](COMPOSITION.md#timed-crossings), the verifier fits position along the travel axis against frame number separately from each clip endpoint toward the overlap. It stops at a missing mover. When rear visibility falls below 95%, a sample can still qualify if at least 90% remains visible and the two measured bounds are separated by at least two sampled pixels along the travel axis. This keeps small hue losses from rain or compression from cutting the fit short before contact. Otherwise the fit stops, with one exception for vertical passes. For a vertical pass with the mover in front, it can keep measuring the mover during overlap while at least 90% of its endpoint area remains visible and its center stays at least 4% of frame height from the target. Each side needs three samples, nonzero speed and a maximum residual of 1.5% of the travel dimension. A missing fit leaves timing unsupported.

The `crossing_timing` check requires both fitted alignments within one frame of the requested time and sufficient rear cover within that same tolerance. The measurement uses the decoded stationary center and hue footprints. It cannot establish the exact path while the mover is hidden.

In two-second 320×192 clips we tested both depth orders and both assignments of ball and cube across procedural and studio renders. Passes at 0.75 seconds covered 12, 24, 30 and 60 fps. Passes at 1.25 seconds covered 24 and 60 fps. All 48 passed and all 48 failed after exchanging the requested times. A 1280×720 studio clip at 24 fps with Bright Ember behind Deep Ocean Blue reached full cover at frame 17. The fitted alignments were 18.01 and 18.00 against frame 18.

A 720p studio render at 24 fps showed complete cover at frame 24 of 48. The front hue retained at least 98.7% of its endpoint area. This check assumes similar sizes, separated hues, a nearly stationary target and enough frames to observe gradual cover. Clips under 12 frames are unsupported. The test cannot establish physical depth or handle arbitrary camera movement.

In a 60 fps studio rain clip a brief reduction in rear hue left only four points in the exit fit. This placed alignment at frame 50.29 for a frame 45 request. Checking separation recovered an estimate of 45.38. The entrance estimate was 45.21. Both had to meet the existing one-frame tolerance.

### Interaction request evidence

The Python report includes `interactionRequest` for crossings and collisions. It records the requested interaction, ordered RGB values, box flags, fixed camera, precipitation, ocean and silence constraints. A crossing includes the front actor index and any route and alignment frame. A collision includes impact and decreasing-energy flags and any scheduled contacts. Frame indices use the decoded presentation clock. [Balanced retries](DISCOVERY_FEEDBACK.md#interaction-probes) use these values for attribution. The actual alignment estimates, contact frames, visibility and audio onsets still come from the delivered file.

## Mirror box pass

Try “A red ball passes in front of a mirror white cube. Fixed camera.” in the analytic studio. The verifier locates a neutral face between upright edges with a brighter plane above it. The face must remain in approximately the same position at both endpoints. It follows the saturated ball's lower arc during the crossing and looks for additional matching hue inside the face beyond the disk.

The trailing patch must appear in at least three frames and 8% of the clip, and advance by more than 0.55 ball radii. In a two-second 720p delivery the Bright Ember ball was tracked in all 48 frames. Its reflection appeared in 11 frames and traveled 1.645 radii. A separate 768×432 regression removes just the reflected object rays. The decoded foreground pass still succeeds and the reflection check fails.

This check assumes an isolated left-to-right pass, comparable object sizes, a stationary neutral mirror and the studio's usual face orientation. Allow at least 20 frames. It cannot distinguish every moving colored mark from a reflection or certify physically exact light transport.

## Continuity across window boundaries

For named sounds, precipitation, skylines, mountain ranges and starfields, the verifier scores both the original roughly one-second groups and a sliding window starting at every possible frame. The sliding window covers one second rounded to the nearest whole number of frames or comparisons. Shorter clips and sound phases use the available samples. The weakest score determines the result. A sound window never crosses an intentional change of cell.

In a 24 fps H.264 clip, blanking frames 18–29 left 70.8% and 73.9% of the two original starfield comparison groups intact. The sliding check failed with 11 of 24 comparisons passing. Brief interruptions can still pass if each window meets the threshold.

## Named sound identity

For resolved named sounds, `soundRequest` identifies the cells against which the file is scored. The verifier reads the names and routing from the brief, then computes the numeric `sound.L1` ordinals from each alias's five validated acoustic bins. It omits the alias text. A request can appear even if decoding fails. Check the actual audio results before crediting a match.

* `single_sound` contains one ordinal. `sequence` lists one per phase, including repeats.
* `mono_mix` lists all simultaneous layers in prompt order.
* `stereo` lists the left and right ordinals for each phase, in that order.
* `isolated` lists one ordinal per phase and `sides` records every active channel, including unchanged assignments.

For example, `{"isolated":[4356,4356],"sides":["left","right"]}` requests a handoff of the same sound. Switch checks give the target frame and measured timing. The [balanced worker](DISCOVERY_FEEDBACK.md#audio-probe-identity) checks the full request before crediting a retry.

## Silence and named sound evidence

The five default measurements of digital silence map to `s2.00-0-3-0-0` (ordinal 48). A numeric match alone could therefore verify a named sound in an entirely silent video. The verifier now requires at least 256 samples and a peak magnitude above one signed 16-bit PCM unit on the channel being measured. A silent or short frame keeps its timing slot and fails every cell comparison. This applies to continuous names, timed changes and stereo assignments. Explicit silence retains its own check.

Six one-second H.264/AAC clips with silent mono and stereo tracks at 12, 24 and 60 fps previously passed a request bound to ordinal 48 with 100% matches. All six now fail with zero matches. The [discovery extractor](DISCOVERY_FEEDBACK.md#silent-frames) previously counted all 192 video frames as observations and now counts none. A 24 fps ALAC control using ordinal 43 in the same lowest amplitude bin still passed. This test distinguishes digital silence from measurable samples. It cannot establish audibility or exclude all noise.

## Named sound continuity

The `sound_continuity` check rejects at least 100 ms of uninterrupted digital silence in a requested named soundtrack. It measures consecutive samples with magnitude at most one at 44.1 kHz, including leading and trailing silence within the decoded clip. The report gives the longest run's start and length in samples, the requested route and the phase containing its midpoint. Exactly 4,410 silent samples fail. The threshold allows short quiet passages within a synthesized frame, including gated tones at 12 fps.

An unassigned sound can move between speakers. A stereo pair needs signal on both channels independently. For a channel handoff the check follows the assigned speaker across the frame boundary, so an outage spanning a switch counts as one gap. For a mono mix this check covers the combined signal. Noise, codec residue or another audible layer can mask a missing sound. The five-bin, timing and layer checks still apply separately.

We rendered 12 two-second clips covering a single sound, a sequence, a channel handoff and a stereo pair at 12, 24 and 60 fps. We muted the first channel at 0.5 seconds for either 50 ms or 250 ms and re-encoded each edit in AAC and ALAC. Previously 22 of 24 quarter-second gaps passed verification. The new check rejected all 24. All 12 originals and all 24 short-gap controls passed.

The verifier splits decoded audio at rounded sample offsets for each video frame. The `sound_cell` score covers the entire clip. The `sound_window` check reports the weakest window's zero-based start frame, joint matches and total frames. This assumes a continuous named sound and uses the [verified video clock](#video-presentation-timing).

The mixer reads the encoded video's average frame rate for named sound synthesis, falling back to 24 fps when unavailable or outside the supported range. New Glass Chime renders at 24 and 30 fps matched all five bins in 48/48 and 90/90 decoded frames respectively. Muting the middle second of the 30 fps clip left 59/90 matches overall. The new check failed with 0/30 starting at frame 30. One of 19 previously passing local clips also failed on rescore. Its second half contained only 11/24 matches despite 27/48 overall. The new 24 fps render used the same brief and seed.

### Named sounds without a channel assignment

For a single named sound or a timed sequence with no channel specified, each frame needs all five acoustic bins together on at least one delivered channel to count as a match. The matching channel may change between frames. A frame counts once even when several channels match. The individual field scores can each pass on different channels while the joint check fails. The same joint matches feed the window and [switch checks](#timed-sound-changes).

[Sound discovery](DISCOVERY_FEEDBACK.md#sound-cells-across-channels) also measures individual channels and uses the [same 44.1 kHz sample rate and initial stream offset](DISCOVERY_FEEDBACK.md#matching-the-delivery-sample-rate). It records distinct observations per clip, while verification checks the timing and continuity requested by the brief.

For multichannel clips, `soundChannelMatches` lists the number of complete matches per channel in decoded order, with one row per requested phase. A single continuous sound has one row. Explicit left and right requests retain [separate assignment checks](#stereo-sound-verification).

Two-second H.264 fixtures at 24 fps used Glass Chime throughout or switched to Copper Tone at 1.25 seconds. AAC and ALAC produced the same results in all six cases per codec.

* Opposite-polarity stereo retained 48 matches on each channel for Glass Chime. In the sequence each channel matched 30 frames followed by 18, with a unique switch at frame 30. The previous mono downmix lost both sounds.
* In 5.1, the sound moved from the second decoded channel to the fifth at frame 30. Both clips passed with 30 and 18 matches on the respective channels.
* Adding opposite noise to the stereo channels left the original PCM intact in their average before encoding. Neither delivered channel matched a single frame after decoding. Both clips failed.

This checks for the presence of a requested cell in individual channels. It cannot establish perceptual audibility, compatibility with mono playback, speaker placement or the absence of unrelated audio on other channels.

## Silence and impacts across channels

Opposite signals in two speakers can cancel when mixed to mono. A surround mix can also lose its low-frequency effects channel during conversion. For silence, impacts, named sounds and explicit stereo requests, the verifier reads the channel count with ffprobe and preserves those channels when decoding the first audio stream. The report records `audioChannels`. A missing ffprobe or more than eight channels leaves these checks unsupported. Missing audio fails decoding. Alternate audio streams remain outside this check.

Silence requires a peak of at most one signed 16-bit unit across all channels. A one-second H.264 test used a 120 Hz tone. The earlier mono check incorrectly accepted both the opposite-polarity stereo and surround examples below.

| AAC delivery | Previous mono peak | Peak across channels | Silence |
| --- | --- | --- | --- |
| Silent stereo | 0 | 0 | Pass |
| Opposite polarity in left and right | 1 | 4,316 | Fail |
| Left only | 2,180 | 4,359 | Fail |
| Only the low-frequency effects channel of 5.1 | 0 | 4,147 | Fail |

For impacts, the detector measures mean square power independently in each channel over 10 ms blocks of 44.1 kHz signed 16-bit PCM. A block is active if any channel exceeds both 100 RMS sample units and 1% of that channel's peak block power. A partial final block counts with the missing samples treated as silence for this calculation only. Active blocks whose starts are at most 50 ms apart belong to the same event.

The event energy sums the average power across all channels over active blocks. This counts simultaneous channel hits once while retaining their combined energy. The report gives relative energies to six decimal places. Opposite-polarity stereo versions of the bouncing-ball fixture encoded with AAC and ALAC both retained onsets at 0.50 and 1.50 seconds. The second impact had 17.3% of the first impact's energy. Both clips passed synchronization and decreasing energy and failed a separate silence request.

### Unequal channel levels

A two-second H.264 clip at 24 fps showed a red ball touching down at frames 12 and 36. Independent 30 ms tone bursts on different channels tested impact detection across a range of levels. The previous detector missed the second stereo hit and both quiet 5.1 hits.

| Delivery | First onset | Second onset | Second energy relative to first |
| --- | --- | --- | --- |
| Stereo AAC | 0.50 s | 1.50 s | 0.000398 |
| Stereo ALAC | 0.50 s | 1.50 s | 0.000400 |
| Quiet 5.1 AAC | 0.50 s | 1.50 s | 0.646652 |
| Quiet 5.1 ALAC | 0.50 s | 1.50 s | 0.640156 |

Both codecs exposed a third quiet hit at 1.00 s and rejected a second hit delayed to 1.65 s. A second impact spread across five speakers had more than twice the first impact's energy despite a smaller peak on each speaker. Synchronization passed and decreasing energy failed. An extra five milliseconds of audio in an ALAC fixture passed duration tolerance but exposed a third hit at 2.00 s.

A loud hit can still mask a much quieter one in the same channel. Low-level signals below the absolute threshold can go undetected. Other transient sounds can trigger the detector, and closely spaced hits can merge. These measurements describe signal energy and timing. They do not establish perceived loudness or the physical source of a sound.

## Mono tone verification

For a [mono mix of two to six tones](COMPOSITION.md#two-to-six-tones-in-mono), ffprobe must find a single channel. The verifier takes each requested octave from the registry and isolates its frequencies in the decoded audio for each video frame. It requires 60% of interval energy in the two strongest frequency bins. It multiplies the isolated signal by the number of tones in the prompt to recover equal gain, then measures the five acoustic bins. Each layer individually and all layers together must match in more than half the frames in every window.

The example tones matched together in all 48 frames of a 720p studio render at 24 fps and all 60 frames of a procedural render at 30 fps. Applying a 1 kHz high-pass filter to the studio clip reduced the lower tone to 0 of 24 matches in the weakest window while the higher tone retained 24. An 800 Hz low-pass filter reversed those scores. Both edits failed the joint check.

The three-tone studio example matched Copper Pipe, Low Reed and Silver Whistle together in 48 of 48 frames at 720p and 24 fps. We applied three separate filters to that AAC track. A 1060 Hz notch removed evidence for Copper Pipe, a 600 Hz high-pass removed Low Reed and a 2100 Hz low-pass removed Silver Whistle. Each edit reduced the affected layer and the joint score to 0/24 in the weakest window. The other two layers each retained 24/24.

### Mono layer continuity

A carrier can disappear across a one-second boundary while other layers keep the audio active and every layer still passes its window majority. The independent `sound_layer_continuity` check measures RMS in each requested frequency interval on every video frame. It compensates for equal gain using the count of requested layers. For a broadband sound, this check uses only the carrier interval so that noise elsewhere cannot conceal its loss.

A run of at least 100 ms of consecutive frames below one quarter of the requested amplitude bin's lower RMS limit fails the check. The report gives the longest run's one-based prompt layer, zero-based start frame, frame count and duration in milliseconds. This is a frame-level energy check. Partial frames can hide short gaps, and unrelated energy within the same interval can mask a missing carrier. The separate sample-level silence, competing peak and registry cell checks still apply.

We rendered 18 two-second six-layer H.264/AAC clips at 160×96 with attack bin 2, seed 42 and 12, 21, 24, 30, 48 and 60 fps. The highest carrier used flatness 0, 2 or 3. All 18 passed. For each clip we removed each carrier interval separately for about a third of a second across the one-second boundary and re-encoded the audio at 192 kbps. The check identified the correct layer in all 108 edits. In 43 edits every other check passed.

### Four to six tones

At 44.1 kHz, six distinct band and crossing-rate pairs meet the 120 Hz minimum width in bands 2–6. The verifier separates both regions of band 4 when requested. It requires all layers to match in the same frames. Only [two compatible tones](COMPOSITION.md#two-tones-in-one-interval) can share a region. A clean mix may include [one or two shared regions](COMPOSITION.md#combining-shared-intervals) within the six-layer limit. Broadband mixes require distinct regions. Timed changes within a mix and multiple independent noise floors remain unsupported.

### Shared tone interval

For a supported pair, intersect the requested octave with the zero-crossing range at 44.1 kHz. Split that interval at 2400 Hz for band 5 or 4853.75 Hz for band 6. The verifier uses the requested amplitude bins to assign halves independently of render order. It measures all five bins in each half and applies the existing coverage, continuity and competition checks. To pass isolation, the strongest Hann-windowed bin in each half must be a local peak with at least 1% of the frame's maximum spectral power. Peaks must be three or more FFT bins apart. This prevents leakage from one carrier at the split from counting twice.

All 48 two-second procedural MP4s passed after AAC decoding across both regions, four amplitude and attack combinations, and 12, 20, 21, 24, 30 and 60 fps. In four regression clips, replacing both tones with one near the split preserved band coverage and failed isolation and joint matching in every case. A balanced retry also recovered the band 5 pair at 21 fps. Exploratory runs with upper amplitude bins 9 through 11 showed isolation or layer failures at some low frame rates. The planner excludes those bins for shared intervals.

For larger clean mixes the verifier groups the requested cells by octave and crossing rate. Each pair must independently produce two peaks in the same frame. The 1% threshold uses the strongest peak across the entire mix. The five-bin measurements and dropout checks retain prompt order, including when the pair members are interleaved.

All 96 two-second procedural H.264/AAC renders passed across eight mixes of three to six tones in both orders at 12, 20, 21, 24, 30 and 60 fps. We removed one half-interval at a time from the decoded audio and re-encoded ten edits across three, four and six layers. All ten failed isolation and joint matching. In each case only the removed tone failed its individual layer check. A balanced retry recovered the six-layer example at 30 fps. These tests cover steady pairs. Independent overlapping noise floors remain unverified.

#### Three carriers in one interval

For [three clean tones](COMPOSITION.md#three-tones-in-one-interval) in band 5 with crossing bin 2 or band 6 with crossing bin 3, the verifier divides the compatible frequency interval into equal thirds. It assigns each requested cell by counting quieter cells in the group. It uses only the requested bins and decoded audio. The local peak, three-bin separation and 1% power requirements apply across all three thirds. This works with another pair or trio in the other supported interval.

All 108 two-second 160×96 H.264/AAC renders passed across a trio in each band and two interleaved trios, forward and reversed prompts, amplitude ranges 1–3, 3–5 and 6–8, and 12, 20, 21, 24, 30 and 60 fps. A further 48 clips passed across all eight assignments of attack bins 1 and 2 for a single trio in either band at amplitude bins 6–8 and 12, 21 and 60 fps.

Removing one partition at a time from decoded three-, five- and six-layer mixes and re-encoding to AAC produced 14 failures. Each edit failed isolation, joint matching and just the missing individual layer. Replacing a trio with two tones near the internal boundaries preserved band coverage and failed isolation and joint matching. These tests used steady carriers within a two-bin amplitude spread.

#### Quiet tones in shared intervals

With a three-step amplitude spread the original encoder passed 118 of 120 local renders. A 20 fps band 5 pair with amplitude bins 5 and 8 failed isolation in both prompt orders. In one run just 13 of 20 frames passed in the weakest window. A competing peak at 2140 Hz reached about 18% of the quieter 2000 Hz peak's power. The renderer now requests 192 kbps mono AAC for mixes with an amplitude spread of at least three bins. The verifier keeps the same peak, competition and layer thresholds.

All 120 two-second 160×96 H.264/AAC clips passed on retest. The sweep used pairs and trios in bands 5 and 6 and two interleaved trios, both prompt orders, amplitude ranges 1–4 and 5–8, and 12, 20, 21, 24, 30 and 60 fps. Trios used the lower interior amplitude bin in one order and the upper interior bin in the other.

At 12, 20 and 60 fps all 60 requests for a louder quiet layer failed that layer and the overall verification. In 36 separate AAC edits we removed a quiet partition from the delivered audio. All failed isolation and joint matching. Only the removed layer failed its individual check. These measurements cover steady clean tones. Shared intervals spanning four or more amplitude steps and multiple independent noise sources remain unsupported.

We rendered all 22 subsets of four to six tones from the six-tone example at 12, 21, 24, 30, 48 and 60 fps. All 132 two-second H.264/AAC clips at 160×96 passed. Changing the requested amplitude of the last tone to bin 2 failed that layer and the joint check in all 132 clips. Low-pass filtering the AAC track also failed the high tone and joint check in the regression cases.

At the default AAC rate two clips at 21 fps failed tone isolation. Extra peaks appeared around 735–798 Hz next to a 630 Hz carrier. The renderer now requests 192 kbps AAC for four or more mono tones. The isolation thresholds are unchanged. This sweep used attack bin 1 and amplitude bins 6–8. Quieter layers and stronger envelopes still need wider testing.

### Broadband mono pairs

For a [low tone plus a higher broadband sound](COMPOSITION.md#a-tone-and-a-broadband-sound-in-mono), the verifier measures both carriers in their requested octaves. It removes the low octave before recovering the higher layer so that frequencies outside both octaves still contribute to its noise floor. Spectral flatness uses the geometric and arithmetic means of the retained magnitudes. Including artificial zeros from the removed octave underreported flatness and left only 8 of 48 initial clips passing in a sweep that also included 12 and 20 fps. The standard requirements for peak isolation, energy coverage and simultaneous five-bin matches still apply. A video frame longer than 2,048 samples at 44.1 kHz needs the [shorter measurement window](#slow-broadband-pairs) described below.

All 288 local two-second H.264/AAC renders passed at 160×96. They combined low band/crossing pairs 2/0 and 3/1 at amplitude bin 7 with high pairs 4/1, 4/2, 5/2 and 6/3 at flatness 2 and 3. The sweep used attack bin 1, high amplitude/seed pairs 8/8, 6/16 and 7/42 and 22, 24, 30, 48, 50 and 60 fps. All 48 mismatched flatness requests failed, including 16 clean pairs checked as noisy. Filtering out the low tone, upper carrier or high-frequency floor in separate AAC edits failed the targeted layer and joint check in nine tests. These checks cannot recover the portion of the broadband sound inside the low octave or distinguish multiple independent noise sources.

### Broadband mono trios

For [two tones plus one broadband sound](COMPOSITION.md#two-tones-and-a-broadband-sound-in-mono), the verifier measures both lower octaves separately. It excludes both tone intervals before measuring the broadband layer. All three layers must match in the same frames. The verifier still checks the original spectrum for unrequested energy and competing peaks. The mix cannot establish how much of the noise inside the two lower octaves came from the higher layer.

All 240 local two-second 160×96 H.264/AAC clips passed. The low tones were `s2.06-2-0-1-0` and `s2.07-3-0-1-1`. We used the four high band/crossing pairs, two flatness bins and three amplitude/seed pairs from the preceding sweep at 12, 16, 20, 21, 22, 24, 30, 48, 50 and 60 fps. Each used attack bin 1. We also tested 36 mismatched flatness requests, including 12 clean trios scored as noisy. All failed the high layer. In 24 AAC edits, filtering out either low tone, the high carrier or the noise floor failed the targeted layer and joint check. Local balanced-worker probes replayed a trio at 12 and 60 fps using only cell IDs and frame rate.

### One broadband layer with up to five tones

For [larger mono mixes](COMPOSITION.md#up-to-five-tones-with-a-broadband-sound), the verifier removes the union of the lower tone intervals before measuring the highest layer. It preserves the noise between nonadjacent intervals. It rebuilds this mask on the shorter frequency grid for frames longer than 2,048 samples. The original signal still supplies coverage and competing-peak evidence. The mix cannot identify noise hidden inside removed intervals or separate multiple independent noise floors.

All 192 local two-second 160×96 H.264/AAC clips passed at 12, 21, 24, 30, 48 and 60 fps. We used 16 combinations of lower tones and a higher carrier in band 5 or 6, each with flatness 2 and 3, attack bin 1 and seed 8. The six-layer mix also passed 12 cases with attack bin 2 and seed 42. Changing the expected flatness between 2 and 3 failed both the noisy layer and the joint check in all 204 cases. Five separately filtered AAC tracks failed those checks while retaining a clean tone. Very quiet tones and stronger attacks still need broader testing.

### Slow broadband pairs

At 12–21 fps, both layers use a whole number of carrier cycles over each full frame. The broadband layer now uses the long periodic envelope described below. When measuring the decoded mono sum, the verifier separates the low tone over the entire frame, takes the first 2,048 samples of the remaining signal and recomputes the frequency bins for that shorter window. It excludes the low octave when measuring flatness. The whole frame still contributes to level, tone isolation and coverage.

Tapering introduced extra zero crossings in the highest flatness bin. Moving the crossing-bin-1 carrier halfway toward its lower band edge recovered the two failing clips in an initial 80-clip sweep. Across the larger sweep, 23 of 480 clips still missed flatness bin 2 with a band-2 low tone. Raising the starting noise ratio by 25% for that flatness bin brought all 480 clips within the existing checks.

The local H.264/AAC sweep repeated the 160×96 pair combinations above at every integer rate from 12 to 21 fps with attack bin 1. All 72 mismatched flatness requests failed at 12, 14, 16, 18, 20 and 21 fps, including 24 clean pairs tested as noisy. Removing the low tone, high carrier or noise floor in nine separate AAC edits also failed the layer and mix checks. Other attack envelopes, rates below 12 fps and perceived smoothness remain unmeasured in this sweep.

### Mono mixes at 12 to 21 fps

At 44.1 kHz these rates put more than 2,048 samples in each video frame. The verifier isolates each interval over the whole frame, but the registry extractor measures spectral flatness, attack and crossing rate over the first 2,048 samples. A whole number of cycles in the frame can leave a fractional cycle in that shorter window.

For long periodic tones the synth now centers the attack transition in that first window and smooths it over 513 samples. A 256-sample squared-sine fade at both edges of the window reduces leakage. The remaining samples use a neutral envelope level with fades at both ends. The entire frame still contributes to RMS. These changes affect the envelope and can change perceived pulsing. The tests measure registry fidelity only.

Before this change the clean shared-octave trio with attack bin 1 failed layer matching at all ten rates. Afterward all 80 two-second AAC clips passed across both octave layouts, four attack bins and every integer rate from 12 through 21 fps. The 40 clean clips at 24, 30, 48, 50 and 60 fps also passed.

### Unrequested energy in mono mixes

Checking only the requested tones missed a continuous extra 3600 Hz tone, a shorter burst and broadband noise. The new `sound_band_coverage` check compares energy inside the requested intervals with the total decoded energy before filtering. Silent frames count as zero coverage. At least 90% of the energy must lie inside those intervals in at least 80% of frames in every window. The report shows the weakest window and its median energy fraction.

The `sound_mix` score counts frames where the requested layers match together, reach 90% coverage and pass [tone isolation](#competing-tones-inside-an-interval). Each layer retains its own score. An isolated coverage failure does not identify a faulty registry cell, so it cannot prioritize a cell for discovery.

In a two-second 320×192 AAC test at 24 fps, all three requested layers still matched in every frame after each edit. The edits added energy without attenuating the original audio.

| Audio | Coverage in weakest window | Joint matches | Result |
| --- | --- | --- | --- |
| Original shared-octave trio | 24/24 | 24/24 | Pass |
| Continuous 3600 Hz tone | 0/24 | 0/24 | Fail |
| Broadband noise | 0/24 | 0/24 | Fail |
| 3600 Hz from 0.83 to 1.17 seconds | 16/24 | 16/24 | Fail |
| 3600 Hz from 0.95 to 1.075 seconds | 21/24 | 21/24 | Pass |

The longer burst left 20/24 good frames in each fixed second. A sliding window caught all eight affected frames together. Rescoring seven earlier local mixes yielded six passes, including a 60 fps trio. One older 30 fps duet failed both individual layers and had a median coverage of 58.98%.

Band coverage tolerates brief interference and small amounts of extra energy. Broad attacks or strong harmonics can move energy outside the intervals.

### Competing tones inside an interval

A second tone can fall inside an allowed band while leaving all five measured registry bins unchanged. For example, adding an 840 Hz sine at peak amplitude 0.020 to a trio with a requested 800–1323 Hz interval previously passed all 48 frames at 24 fps. The verifier now applies a Hann window to each frame of decoded audio and finds local maxima across the whole power spectrum before assigning them to intervals. A peak at least three frequency bins away from the strongest peak in its interval and at least 12% as powerful counts as interference. This uses the decoded peaks independently of the synthesis frequencies. The `sound_tone_isolation` check requires at least 80% clean frames in each window. Silence still fails the separate coverage check.

| Added 840 Hz signal | Weakest isolation window | Joint matches | Result |
| --- | --- | --- | --- |
| Continuous | 0/24 | 0/24 | Fail |
| 0.83 to 1.17 seconds | 16/24 | 16/24 | Fail |
| 0.95 to 1.075 seconds | 21/24 | 21/24 | Pass |

Band coverage stayed at 24/24. All 24 clean two-second AAC trios passed across four attack bins, shared and distinct octaves and 24, 30 and 60 fps. The weakest isolation result was 58/60. The original single-frame test caught eight of nine additions of 840, 1200 or 1260 Hz at amplitude 0.020 across those three frame rates in the shared-octave example with attack bin 1. At 60 fps the 1200 Hz tone lay only two frequency bins from the main peak.

#### Closely spaced peaks

When a single frame shows no competing tone, the verifier checks the current and next frame together, using the preceding frame at the end of a clip. A second peak four or five bins away in this longer Hann spectrum must reach 12% of the main peak's power. Both peaks must also map to bins in the same requested interval in the current frame. Each mapped bin must contain at least 8% of that interval's strongest unwindowed bin power in this frame. This keeps a strong peak in an adjacent frame from counting on its own.

We added 840, 960, 1140, 1200 and 1260 Hz separately at peak amplitude 0.020 to two-second AAC trios at 24, 30, 48, 50 and 60 fps. Single-frame isolation caught 18 of the 25 edits. Adding the paired measurement caught 23, including all nine original edits. At 60 fps the 1200 Hz addition dropped from 60/60 to 0/60 clean frames in the weakest window while the affected cell and band coverage both retained 60/60.

All 40 clean trios passed across these five rates, four attack bins and two octave layouts. The lowest isolation score was 43/48 for the shared octave with attack bin 3. The 1140 Hz addition still passed at 48 and 60 fps. All 25 quieter edits at amplitude 0.012 passed. The check cannot reliably separate arbitrarily close or quiet tones, identify a peak's source or establish the number of instruments.

#### Adjacent peaks over four frames

For attack bins 1 and 2 the verifier also checks four consecutive frames when available, usually starting one frame before the current sample. The window shifts inward at either end of the clip. Peaks four to eleven bins apart in this Hann spectrum are approximately one to three single-frame bins apart. The overlap with the two-frame check helps when a peak falls between bins in that shorter spectrum. The same 12% peak power and 8% local evidence rules apply. The secondary peak must also exceed twice the power at its mirror frequency across the dominant peak. This guards against symmetric sidebands from amplitude modulation. Strong attacks and decays can produce asymmetric sidebands even on clean audio, so attack bins 0 and 3 retain the one- and two-frame tests alone.

With the four-frame check, all 40 clean trios above passed and all 25 edits at amplitude 0.020 failed isolation. For the 1140 Hz edits at 48 and 60 fps the weakest windows had zero clean frames while layer and band coverage checks passed. The 25 edits at amplitude 0.012 still passed. Repeating the shared-octave test at 23, 29, 41, 49 and 59 fps gave ten clean passes across attack bins 1 and 2. Four of the five 1140 Hz additions at amplitude 0.020 with attack bin 1 failed. The 29 fps edit passed with 26 of 29 clean frames in its weakest window. Peak alignment and relative level still affect sensitivity.

#### Mapping peaks between frequency bins

A peak measured across multiple frames can fall halfway between two single-frame bins. The verifier uses the magnitudes on either side of the Hann peak to estimate its position within half a bin before rounding to the current frame. Both peaks must map to distinct local bins. This leaves the power thresholds unchanged.

In the 29 fps example, the two-frame spectrum put the added 1140 Hz tone near 1146 Hz. Rounding directly could select the weaker bin near 1160 Hz. Refinement selected the stronger bin near 1131 Hz and reduced the weakest isolation window from 26 to 7 clean frames out of 29. The original set of 25 edits at amplitude 0.020 still failed isolation. A separate sweep of the shared-octave trio with attack bin 1 at every integer rate from 12 to 60 fps gave 49 clean passes. Adding 1140 Hz at amplitude 0.020 failed isolation in 46 of 49 clips. At 34, 39 and 53 fps the edits still passed with 28, 38 and 47 clean frames respectively in the weakest window.

#### Resolving split peaks in one frame

For a candidate found across four frames, either peak may land close to halfway between local bins. When either distance from the nearest bin reaches 0.35 bins, the verifier fits both frequencies simultaneously to the current frame using sine and cosine components. Each fitted power must reach 8% of the larger of the strongest fitted power and the strongest raw bin power in the interval. The fit uses only the current samples. A single off-bin tone cannot qualify simply by spreading energy across two adjacent bins.

Repeating the 12 to 60 fps sweep above gave 49 clean passes and rejected all 49 continuous 1140 Hz additions at amplitude 0.020. The weakest windows at 34, 39 and 53 fps each dropped to zero clean frames. In separate edits at those three rates, adding the tone from 0.83 to 1.17 seconds failed isolation with 25/34, 28/39 and 36/53 clean frames respectively. Adding it only from 0.95 to 1.075 seconds passed the 80% rule in each case. Continuous additions at 0.012 also passed. These results cover one shared-octave trio and do not establish sensitivity to arbitrary levels or frequencies.

### Shared octaves

For two tones in one octave, the verifier converts each registry crossing-rate boundary to Hz using two zero crossings per cycle. At 44.1 kHz the 0.06 boundary splits band 4 at 1323 Hz. The lower interval spans 800–1323 Hz and the upper spans 1323–1600 Hz, with the boundary assigned to the upper interval. The verifier uses the prompt order and ignores synthesis frequencies and binding gain.

A 24 fps AAC test mixed both intervals with the adjacent 400–800 Hz band. All three matched in all 48 frames. Separate 180 Hz wide notch filters centered at 1060, 624 and 1464 Hz each reduced the targeted score and joint score to 0/24 while the other two retained 24/24.

#### Narrow intervals at higher frame rates

At 60 fps the 277 Hz upper interval spans fewer than six frequency bins in one frame. The verifier now checks energy concentration again over the current and next frame, using the preceding frame at the end. It requires at least six bins across that pair. The bandpass and all five acoustic measurements still use only the current frame. [Competing peak detection](#closely-spaced-peaks) has its own two-frame check. The report's `tonalityFrames` gives the span for each layer and the longest span for the mix. If two frames cannot provide the required resolution, verification remains unsupported. A change between adjacent frames can reduce concentration and cost a match.

Two-second 320×192 H.264/AAC renders of Copper Pipe, Low Reed and Silver Whistle matched jointly in all 96, 100 and 120 frames at 48, 50 and 60 fps respectively. At 60 fps only Silver Whistle needed the second frame. Repeating the three notch edits individually reduced the targeted layer and mix to 0/60 each time while the untouched layers retained 60/60. Silencing alternating frames in decoded audio left exactly 30/60 for every layer and failed the strict majority check. A single 60 fps frame and a 120 fps analysis of the same narrow interval remained unsupported.

Filtering changes spectral flatness and can affect attack and zero crossings. Harmonics may resemble another tone. Two layers with identical octave and crossing-rate bins remain indistinguishable. The test cannot recover arbitrary mixed sources or establish perceived timbre.

## Gated tones across frame rates

Some sound cells require both a strong peak and few zero crossings. Two bursts per analysis window let the synthesizer produce that combination. Calibration now tries tonal candidates, including gated tones, before candidates that depend on noise. This keeps the original seed indices for the noise trials. At 42 fps a noise candidate for cell 3268 passed all three calibration trials but matched only 42.9% of its phase after AAC encoding.

On long frames the synthesizer repeats a burst pattern and attack envelope that fit within the extractor's 2,048-sample window. A short fade smooths the end of the final repetition. For frames shorter than 1/30 second it smooths the gate and raises the quiet fundamental to reduce extra zero crossings. Above 30 fps the mux requests 192 kbps for mono and 320 kbps for stereo on generated named sound sequences, single cells and channel assignments. This can increase file size. Mono mixes retain their existing encoding settings. The verifier's cell boundaries and switch tolerances are unchanged.

We tested two-second local H.264/AAC probes at every integer rate from 12 through 60 fps with seed 8. One sequence changed from cell 4356 to 3268 at the nearest frame to 0.75 seconds. A second probe swapped those cells across stereo channels. All 98 clips passed over 7,056 decoded video frames. At 60 fps the mono switch landed at frame 45 and stereo switches at frames 44–45 and 45. The original mono probe had no matching frames for the first cell at this rate.

With the cells reversed, a 1.25-second switch and seed 16, 17 of 18 probes passed at 12, 15, 20, 24, 30, 42, 48, 50 and 60 fps. At 60 fps the stereo right-channel switch remained ambiguous from frames 72 to 75 against target 75. These results cover two cells and the local encoder. Other cell combinations, codecs and rates can behave differently.

### Whole-cycle carriers for individual sound cells

In a local baseline at 24, 48 and 60 fps, 22 of 39 two-second named tones passed after H.264/AAC encoding. All 17 misses failed the spectral flatness check. At 24 fps a randomly phased 696 Hz tone for `s2.08-3-0-1-1` passed all three calibration trials but matched only 20 of 48 delivered frames.

For low-flatness cells, calibration now also tries a whole number of cycles per frame near the midpoint of the compatible pitch and zero-crossing ranges. For frames within the 2,048-sample analysis window it tries a smooth amplitude envelope with matching endpoint levels and a fixed phase offset. This reduces spectral leakage and avoids counting a sampled zero as two sign changes. Deterministic candidates take precedence over random phases and noise. The separate mono mix carrier restrictions, measurement bins and delivery thresholds stay unchanged.

All 39 original cases passed on retest. An expanded run passed 195 of 195 decoded clips at 12, 24, 30, 48 and 60 fps. It used amplitude bins 8, 6 and 7 with seeds 8, 16 and 42 respectively. The 13 pitch/zero-crossing pairs were 0/0, 1/0, 2/0, 3/0, 3/1, 4/0, 4/1, 4/2, 5/1, 5/2, 6/2, 6/3 and 7/3. All used flatness bin 0 and attack bin 1. Four regression clips also compare the discovery extractor's measured matches against the verification report. These are local results for isolated tones. Other attack envelopes, noisy cells, simultaneous layers and desktop recovery still need separate measurement.

### Strong attack and decay envelopes

We repeated the 13 pitch and crossing-rate pairs above with attack bins 0, 2 and 3, amplitude bin 8 and seed 8. Three of 195 two-second H.264/AAC deliveries missed a one-second window despite passing the overall majority check. At 30 fps cells 4494 and 4559 lost spectral flatness matches near the quiet part of the envelope. At 60 fps cell 4364 had too many zero crossings in 53 of 120 decoded frames.

The smooth envelope now bottoms out at 0.07 before level normalization. For gated tones above 30 fps where even a pure sine at the bottom of the octave has too many crossings, calibration also tests a carrier half a frame-frequency bin above that lower boundary. Isolated cues that switch speakers retain the earlier carrier selection. Whole-cycle rounding moves the 60 fps candidate from a nominal 830 Hz to 840 Hz. The verifier and discovery extractor still use the original five bin boundaries.

The three cells improved from 40/60, 43/60 and 67/120 matching frames to 60/60, 59/60 and 117/120 respectively. All 195 expanded attack cases passed, as did all 195 earlier attack-bin-1 cases. In a separate sweep of band 4 with the lowest crossing rate, all four attack bins passed at every integer rate from 31 to 60 fps. The weakest window had 50 of 56 matches. Sixty stereo swaps of cells 4356 and 3268 at those rates also passed with the two orders and switch times of 0.75 and 1.25 seconds. These local checks cover low-flatness tones. Broadband noise and the effect on later desktop deliveries remain unmeasured.

The lower carrier passed the local 12-phase isolated handoff regression but the same test failed in GitHub CI. The log did not identify which acoustic check failed. After restoring the previous carrier choice for speaker handoffs, a local two-second 60 fps test of cell 4356 measured 900 Hz on all 120 active frames. Ten switches were exact and the remaining switch measured frames 100–101 for a target of 100. The test still rejects a three-frame delay.

### Broadband named sound calibration

A two-second red field with one named sound passed only 19 of 48 decoded checks at 24 and 60 fps with amplitude bin 8 and seed 8. The three nonzero spectral flatness bins passed 5, 10 and 4 of 16 cases respectively. AAC could remove the noise floor, and changing the encoder alone to 256 kbps with full cutoff yielded 30 of 48.

The synthesizer now scales seeded noise by the inverse square root of the analysis length around a whole-cycle tone. For high crossing rates in bands 4 and 5 at 44.1 kHz, a quieter harmonic adds sign changes while keeping the requested pitch dominant. Candidate selection still measures all five bins. Generated broadband registry beds request 192 kbps mono or 320 kbps stereo even at 30 fps and below, which can increase file size.

Local H.264/AAC renders passed all 48 original cases and all 432 cases in the expanded sweep at 160 × 96. It used 12, 20, 24, 30, 48 and 60 fps, amplitude/seed pairs 8/8, 6/16 and 7/42, attack bin 1, flatness bins 1 through 3 and band/crossing pairs 3/1, 4/1, 4/2, 4/3, 5/2, 5/3, 6/3 and 7/3. Another 20 clips passed across single, sequential, channel handoff and simultaneous stereo prompts at 12, 24, 30, 48 and 60 fps using s2.08-4-2-1-3 and s2.06-3-1-1-1. These measurements cover selected synthetic cells.

Repeating the same frame rates, flatness bins and band/crossing pairs for attack bins 0, 2 and 3 at amplitude 8 and seed 8 initially passed 429 of 432 clips. In three rising sounds at 48 or 60 fps, too many decoded frames exceeded the 6% crossing boundary. Reducing the initial noise gain by 31% for rising flatness-3, crossing-1 cells above 30 fps brought the sweep to 432 of 432 with unchanged verification thresholds. A focused check of bands 3 and 4 at 36, 40, 45, 48, 50, 54 and 60 fps passed all 70 cases across amplitude/seed pairs 6/16, 7/42, 8/8, 8/40 and 8/50. Other cell combinations, perceptual similarity and sustained desktop recovery remain open.

### Rapid stereo changes

Above 30 fps the Python muxer now selects FFmpeg's fast AAC coder for generated registry stereo pairs and isolated channels at the existing 320 kbps target. The change leaves supplied audio files, mono encoding and the decoder's tolerances unchanged. In a 60 fps six-phase stereo swap the fourth phase improved from 10/20 joint matches to 20/20. In a twelve-phase handoff the highest inactive-channel sample magnitude outside the cut margins fell from 6 to 1 in 16-bit PCM. The fifth switch changed from an ambiguous range of 48–50 to exactly frame 50. Shifting the requested cut by three frames failed verification in both clips.

All 98 initial sequence and stereo swap probes still passed. The reversed 1.25-second set improved from 17/18 to 18/18. The [longer sequences](DISCOVERY_FEEDBACK.md#consecutive-sound-transitions) improved from 22/24 to 24/24.

A separate stress test at 32, 36, 40, 42, 45, 48, 50, 54, 56, 58, 59 and 60 fps used two, three and six equal-length stereo phases plus two, three, six and twelve isolated phases. The same two cells, two-second duration and seed 8 gave 72/84 passes with the default coder and 80/84 with the fast coder. The four remaining misses were six isolated phases at 56 fps and twelve at 54, 58 and 59 fps. Each reached an inactive-channel magnitude of 2 against a limit of 1. Increasing the bitrate alone to 512 kbps had left both the isolation and timing checks failing in the original twelve-phase 60 fps example. These measurements describe decoded cell fidelity with the local FFmpeg build. Perceptual quality and other registry cells remain untested in this comparison.

## Sound in one channel only

For [a single active side](COMPOSITION.md#sound-in-one-channel-only), the verifier reads the side from the prompt. It requires two decoded channels. On the requested side it measures all five acoustic bins and applies the same continuity and transition checks as for unassigned sounds. On the opposite side, `channel_isolation` requires a peak of at most one sample unit over the entire signed 16-bit PCM stream. A mono delivery fails the stereo requirement even when the cell matches.

In a two-second 1280×720 studio MP4 at 24 fps, Glass Chime switched to Copper Tone on the left at frame 30. Both phases matched throughout and the right channel peaked at zero. The red cube remained visible in 48 frames and moved right by 68.4% of frame width. A 512×288 procedural clip with Glass Chime on the right matched all 48 frames and had a left peak of zero. Both used H.264 and AAC.

Regression tests reject a reversed side in the brief, copying the active signal to both channels and replacing stereo with mono. These checks establish channel routing at decode time. Playback devices may mix or swap speakers. With no side changes, the silence check includes every sample.

### Timed channel handoffs

When the brief changes the active side, the verifier compares each cell against its requested channel throughout the clip. It uses those matches to infer each switch without relying on the planner's channel or timing metadata. Only the quiet-channel peak check excludes one frame on either side of each channel change to allow AAC spill. Brief leakage within these margins can escape detection. Each phase needs at least four frames.

The [studio example](COMPOSITION.md#switching-sides) at 1280×720 and 24 fps moved Glass Chime from left to right at frame 18, then switched to Copper Tone on the left at frame 36. Both switches had a unique best frame. All 48 frames matched the intended sound and the quiet-channel peaks outside the margins were zero.

A second two-second test moved Glass Chime to the right at 0.75 s, kept Copper Tone on the right from 1.25 s and moved it left at 1.6 s. At 24 and 30 fps all frames matched. At 60 fps, the first phase initially matched only 17.8% of frames. The Python muxer now requests 320 kbps AAC for isolated channels above 30 fps. This raised the four phase scores to 64.4%, 73.3%, 85.7% and 91.7%. The first measured change spanned frames 45–46 against a target of 45. The others were at frames 75 and 96. This setting can increase file size. Results depend on the encoder and registry cell.

At all three rates, the verifier rejected a requested first switch delayed to 0.9 s and an edit that copied both sounds to both channels.

## Stereo sound verification

The `stereo_channels` check requires two delivered channels. A mono or surround stream fails before the verifier scores any left and right registry cells.

The verifier reads [channel assignments](COMPOSITION.md#simultaneous-stereo-sounds) from the original prompt. Registry bindings supply only the five acoustic bins. Decoding at 44.1 kHz preserves the left and right samples. The `sound_left` and `sound_right` checks each require a majority of matching frames in every window. The `sound_overlap` check requires both channels to match in the **same frames** for a majority of each window. Two distinct cells are required, so duplicating one mono signal cannot pass.

A two-second 24 fps H.264/AAC clip with Glass Chime on the left and Copper Tone on the right matched both cells in all 48 frames. Muting the first 0.32 seconds on the left and the last 0.32 seconds on the right each second kept both channel scores at 66.7%. Only 8 of 24 frames matched together in the weakest window, correctly failing overlap. Tests at 24 and 30 fps also reject swapped assignments and a mono downmix. These measurements do not establish perceptual separation or identify individual sources within a mixed channel.

For timed stereo pairs the verifier numbers the channel and overlap checks by phase. It searches for optimal transitions separately in each decoded channel, skipping cuts where that channel continues unchanged. The switch number identifies the requested boundary, starting at one. Every optimal switch position must be within one frame of the requested time.

In the two-second 720p studio example at 24 fps, all 48 frames matched both cells. The measured left changes were at frames 18 and 36. The right changed once at frame 18. Delaying the left by 125 ms shifted its measured changes to frames 21 and 39. All three overlap checks still passed, but both left timing checks failed and the right timing check passed.

## Timed sound changes

For [two to twelve consecutive sounds](COMPOSITION.md#independent-sound-and-motion-timing), the verifier reads the order and requested times from the brief. It uses bindings only for acoustic bins. Each phase needs at least four frames and a majority of joint matches in each roughly one-second window. A repeated name must resolve consistently.

In a three-second 24 fps delivery, Glass Chime played for two seconds followed by Copper Tone. All 72 frames matched. Applying an AAC mute from 0.65 to 1.35 seconds left 15 of 24 matches in each of the first two seconds. The sliding check failed the first phase with 6 of 24 matches starting at frame 9. The second phase still passed, and the measured change remained at frame 48.

The verifier searches for the ordered changes that maximize the total number of frames matching all five bins. It computes forward and backward scores to find the earliest and latest optimal position for each change without consulting requested times. Every equally good position must lie within one frame of the requested change. Ambiguous transitions can fail even when all phases pass. A single change retains the `sound_switch` check. Longer sequences report `sound_switch_1`, `sound_switch_2` and so on in playback order.

A three-second 720p studio render at 24 fps used Glass Chime, Copper Tone, Amber Ring (`s2.07-3-0-1-0`) and Glass Chime again. All 72 decoded frames matched their intended cells. The unique optimal changes landed at frames 14, 36 and 58. Rescoring the unchanged file with the middle change moved from 1.5 to 1.7 seconds failed only that switch, observed at frame 36 against requested frame 41. Regression tests also compare the search with exhaustive enumeration on short sequences with missing observations and repeated cells.

In a three-second 720p studio render at 24 fps, all 72 decoded frames matched their requested cells. The unique best sound change was frame 30. The ball stopped at frame 48 and the box began moving at frame 49. Procedural tests at 24 and 30 fps reject swapped names and a change requested 0.25 seconds late. Reordering the bindings and changing their recorded start times leaves the measurements unchanged. These checks cannot establish perceived timbre, naturalness or exact subframe timing.

## Acoustic regression example

The Glass Chime fixture binds the alias to `s2.08-4-0-1-0`. A continuous carrier put the dominant frequency in the desired band but crossed zero too often. The synth now tests short tonal bursts over a quiet fundamental when ordinary candidates miss a tonal cell with a low crossing rate. The verifier and its thresholds stay independent of that search.

In a local two-second H.264/AAC render at 24 fps with seed 42, the four-registry bouncing ball example improved from 0 to 39 of 48 decoded frames matching all five bins. An isolated solid frame with that sound matched 47 of 48. Codec and mix changes can affect these results. The measurements do not establish whether a listener would recognize a glass chime.

Run `python -m pytest tests/test_verification.py tests/test_registry_catalog.py tests/test_sound_v2_synth.py` for independently encoded counterexamples, real HTTP delivery, acoustic checks and discovery isolation.

## Following during pans

The verifier estimates horizontal displacement from the decoded background with both silhouettes masked. It compensates both tracks before testing travel, transverse alignment, order and spacing. Missing camera displacement prevents a motion pass. In `follow_motion`, `screen` and `relativeToScene` give signed changes along the travel axis for the follower first and the leader second. Right and down are positive.

A local sweep of 32 two-second procedural clips at 24 fps passed all checks. It covered both pan directions, city and mountain scenes, four headings and two resolutions (256×144 and 320×192) with a red ball following a green cube at 40% spacing, seed 42. All 32 opposite-heading checks failed as expected. A separate stationary pair on a moving crop passed camera, order and spacing checks and failed motion. The first sweep missed spacing on eight vertical city clips because noir shading obscured the ball's lower edge. The renderer now keeps a minimum diffuse intensity on low-key registry spheres. The spacing tolerance is unchanged. Other palettes and heavy occlusion can still prevent tracking.

## Orbits during pans

The verifier masks both silhouettes and estimates horizontal displacement from the background. For a pan, `orbit_center` reports the largest displacement from the first frame in screen and scene coordinates. The center must stay within 3.5% in normalized scene coordinates. Missing camera evidence leaves center stability unsupported. Relative positions still give direct evidence for radius, direction and turn count.

A local sweep passed 32 decoded clips at 24 fps for two seconds each. A red ball orbited a green cube twice counterclockwise at radii of 20%, 27%, 32% and 36% in city and mountain scenes with both pan directions at 256×144 and 320×192, seed 42. Reversing the expected rotation failed all 32 direction checks. An independently encoded example with the center fixed on screen passed the pan and winding checks and failed center stability. Other palettes, heavy occlusion and arbitrary camera paths remain outside this sweep.
