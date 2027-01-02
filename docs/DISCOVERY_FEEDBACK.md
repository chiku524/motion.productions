# Discovery priorities from delivered clips

The local color cell store retries temporary permission errors when creating its exclusive lock, up to the existing 15-second deadline. A Windows regression run exposed a failed concurrent writer. The six-writer test requires all 300 verified colors and six failed attempts to survive, and a separate test simulates a transient denial during lock creation.

The Core 4 can now use [verification reports](OUTPUT_VERIFICATION.md) to steer later discovery. In the free Compose profile the Python containers share a small SQLite database at `/app/knowledge/feedback/priorities.sqlite3`. It stays on the desktop. There is no D1 migration, new Worker endpoint or unbudgeted cloud task. Set `DISCOVERY_FEEDBACK_DIR=` to disable the feature. Without the variable, standalone scripts leave scheduling unchanged.

Synchronized MP4, MOV and M4V reads apply the [display geometry check](OUTPUT_VERIFICATION.md#video-display-geometry) before sampling. An unsupported transform, aspect ratio or interlaced stream supplies no synchronized observations and leaves pending recovery streaks unchanged. In a 66-file sweep, seven-frame reads at stride three rejected all 36 unsupported files and accepted the 30 files whose displayed pixels could be measured. A readable clip can still fail its motion brief. Raw frame-only reads outside the synchronized path are unchanged.

| Worker | Use of feedback | Independent outcome |
| --- | --- | --- |
| Explorer | First tile in one existing exact-color survey clip per burst can target a missed RGB value. | The decoded flat tile must have the exact target median. |
| Sound | One slot per v2 survey can target a failed sound cell or a missed [sliding window](OUTPUT_VERIFICATION.md#continuity-across-window-boundaries) within a sound phase. With no failure it can revisit an observed cell with few attempts. Other slots continue exploring unseen cells. | Check decoded WAV segments. Existing registry tier rules and per-clip caps still apply. |
| Balanced | At most once every eight loop iterations run one two-second 256×144 motion, color edit, weather or audio probe. | Inspect the muxed file with the same verifier. No upload, recursion or remote model calls. |
| Interpret | Prioritize pending or backfill prompts matching a local fingerprint. Substitute one controlled setting or theme test into an existing generated language batch. | Retire processed priorities and check the resulting instruction against the selected primitive. |

A probe hit means the focused test succeeded. It does not certify the original video, fix an encoder, verify narrative fidelity or directly promote a registry entry. An unattainable cell can still fail. The normal color queue, underfilled-family weighting, unseen sound survey, cross-axis pairing, novelty gates, discovery/production split and D1 write limits remain active.

Each target is deduplicated and ranked by request frequency discounted by attempts. Claims use a transaction and a cooldown. After three reservations another failure after a day is required for a new round. Rows expire after seven days without demand. The table holds at most 256 priorities. Interpretation matching uses a stable local digest, so treat the database as private. It contains no raw user prompts or media. An inaccessible database logs a warning and leaves generation available.

Inspect locally with `docker compose -f docker-compose.local.yml --profile free exec explorer python -m src.knowledge.feedback`. Rows mark the demand, attempts, next eligible time and latest outcome. The queue does not replay user content. To test without a fleet, run `python -m pytest tests/test_discovery_feedback.py`.

## Alternate media tracks

A report with [ambiguous track selection](OUTPUT_VERIFICATION.md#alternate-media-tracks) cannot start a retry, close a pending follow-up or interrupt a recovery streak. A later delivery with a single video and soundtrack can still be compared.

In synchronized MP4 discovery, multiple video tracks prevent choosing a frame clock. Multiple soundtracks leave the unambiguous video available with no audio observations. In local 12-frame samples all 18 alternate video files raised a stream selection error and all 18 alternate audio files returned no sound measurements. The nine single-track controls each returned 12 audio observations. This guard applies to synchronized extraction and sound measurements. Standalone image sampling is unchanged.

## Weather feedback

Rain and snow are named setting primitives in both the narrative and linguistic catalogs. Worker coverage now has 27 narrative settings and 20 backdrop settings as targets. These counts describe the vocabulary. Existing D1 rows are unchanged by the code update.

A failed solid-field cut, dissolve or directional wipe can schedule a balanced retry for color, timing or uniformity. The queue stores primitive names or RGB hex values, edit type, wipe direction where applicable, start, duration and integer frame rate (12–60 fps). The silent probe keeps the original timing only when both endpoints fit in two seconds and any dissolve or wipe spans at least three frame intervals. Later or longer edits are skipped. A hit requires the same endpoints and timing, frame count, rate, spatial checks and silent audio on the decoded delivery. A wipe must preserve the requested direction and both regions. Tests exercised two local aliases at 30 fps for a cut, dissolve and downward wipe. Changing the requested order, start, rate or omitting timing evidence prevented a hit.

For [sequences of cuts, dissolves and wipes](OUTPUT_VERIFICATION.md#solid-color-sequences), the worker stores the complete ordered palette and each absolute start and duration. When a sequence contains wipes, it also stores the direction for each wipe and requires matching directions and a passing `wipe_fields` check. The two-second probe preserves returning colors and the original rate. It requires the complete sequence, timing, spatial uniformity and silence checks. Local 30 fps retries with a cut to blue followed by either a dissolve or a downward wipe back to a private alias passed. The queue stored the alias as RGB hex. Production recovery remains unmeasured.

When a decoded delivery misses requested rain or snow, the interpret worker tests whether a synthetic phrase resolves to that setting. The balanced worker separately renders and verifies falling streaks or flakes across the clip. For one colored ball or box, a missed silhouette, travel direction or size can also trigger a [weather retry](OUTPUT_VERIFICATION.md#weather-settings). A single retry preserves precipitation, RGB, shape, straight travel and optional diameter or width. The explorer's exact-color test remains separate.

Weather retries keep the delivery rate for integer rates from 12 to 60 fps. Older queue entries and reports missing a rate default to 24 fps. A hit requires the matching setting and subject request, two seconds of video at that rate, passing video and audio duration checks, and measured precipitation, subject visibility and any requested travel and size. For a single [studio subject in rain or snow](STUDIO.md#rain-and-snow), the probe also retains requested finish and lighting controls. It requires studio selection, a fixed background and passing appearance checks for the same controls. For two straight moves see [paired weather retries](#paired-weather-retries). [Bounce probes](#bounce-probes) retain precipitation and sound cues together. Waypoints and longer group actions still use separate tests.

In 48 local two-second trials with simulated direction and precipitation failures, the old queue separated motion from weather in every case and dropped boxes from the weather retry. All 48 combined retries now passed at 256×144. Swapping one of weather, color, shape, direction or frame rate in the target rejected all 240 changes. In a separate studio sweep all 48 combined retries passed. Changing one of the five earlier fields, finish, light temperature or light direction rejected all 384 altered targets. These checks do not measure recovery on future desktop deliveries.

An offline check scored a rain clip against the snow alias Winter Veil. The lowest one-second window scored zero. Both local probes passed and both follow-ups stayed pending until a matching snow clip scored 100%. That one delivery closed both follow-ups. The private alias was absent from the synthetic prompts.

## Ocean probes

A failed `ocean` check schedules a semantic retry of the primitive ocean setting. For an empty view the balanced worker replays “Ocean. Fixed camera.” after a surface or sky stability failure. It keeps the measured delivery rate and studio selection. The two-second probe needs matching frame rate and frame count, audio duration, a stable sky and moving water. The original alias stays out of the queue.

Local 12 fps studio and 60 fps procedural retries passed. Both rejected a changed target rate and reports missing any required check. For [one foreground subject](STUDIO.md#ocean-foreground), the retry keeps the resolved color, shape, optional size and direction, supported studio controls and measured rate. The worker compares `oceanRequest` with the target and requires the decoded sky, water and subject checks together. All 100 moving-subject reports in the [water sweep](OUTPUT_VERIFICATION.md#water-behind-a-subject) matched their retry targets. A separate 12 fps studio replay rejected missing checks, mismatched controls and a target reduced to an empty ocean. Recovery on a later desktop delivery with the original wording remains unmeasured.

### Paired ocean retries

A failed wave, sky, subject or supported appearance check can schedule a single retry with both subjects. The worker keeps the measured rate, engine selection, ordered colors and shapes, scene relationship, timing and supported studio controls. It checks `oceanRequest`, the corresponding motion evidence, the fixed sky and moving water. Timed route points and handoffs use frame numbers in the two-second slot. A waypoint at 0.75 seconds in a two-second 60 fps clip therefore lands on frame 45.

An initial 24 fps assumption prevented 24 of the 54 [paired ocean trials](OUTPUT_VERIFICATION.md#water-behind-two-subjects) from matching their targets. After retaining the rate, all 54 local retry renders passed. All 216 comparisons changing the colors, shape order, landscape or rate were rejected. These are local probe results. Recovery on later desktop deliveries remains unmeasured.

## Starfield probes

A failed starfield check asks the interpret worker to resolve the literal space setting. The balanced worker tests persistent stars and a stable background in a decoded fixed-camera clip. For a single colored ball or cube, stationary or traveling in one direction, the retry keeps the resolved foreground color, shape, optional size, direction, studio appearance controls and frame rate. The verifier records the requested setting, RGB, shape and direction in `starfieldRequest`. The worker checks that identity alongside the decoded measurements. More complex movement without a directed camera can still produce a separate “Space. Fixed camera.” probe.

For a [space pan](OUTPUT_VERIFICATION.md#starfield-pans), the balanced worker keeps the requested side and tests the stars and camera together with the supported movement. This includes single moves, percentage routes, two concurrent moves, following and orbits. The probe keeps the studio selection when present. It requires matching camera direction, setting, frame rate, two seconds of video and audio duration evidence. Group retries also compare the requested colors, shapes and group type before accepting motion evidence. Empty skies, single directional moves and concurrent moves use the measured delivery rate when available. Single and paired percentage routes, following and orbits also preserve the delivery rate.

The balanced worker keeps [horizontal camera tracking](OUTPUT_VERIFICATION.md#horizontal-camera-tracking) separate from an ordinary space pan. A failed centering check retains the subject, travel, setting, frame rate, requested size and supported studio appearance controls. The two-second replay must match the tracking request and pass both camera checks alongside direction, starfield and subject evidence. All 52 decoded tracking reports matched their corresponding retry targets locally. Separate 12 fps studio replays verified a glossy cube and key light moving right, up and down. Each rejected missing centering evidence, a changed travel or camera direction, and a target with tracking removed. The [vertical tracking](OUTPUT_VERIFICATION.md#vertical-camera-tracking) sweep matched all 52 vertical reports to their retry targets. Sustained recovery on desktop deliveries remains unmeasured.

In the [studio sweep](OUTPUT_VERIFICATION.md), all 48 simulated misses passed the joint retry. Changing one of travel, shape, color, fps, finish or key side rejected all 288 mismatched comparisons. A retry is diagnostic. Only a later delivery can confirm recovery on the original brief.

## Skyline probes

A missed [lit skyline](OUTPUT_VERIFICATION.md#lit-city-skyline) queues a city setting resolution test and a balanced render of “City. Fixed camera.” The decoded render must pass both the skyline and background checks. The probe omits the original alias and foreground. It uses the same slots as other setting probes.

A missed [mountain range](OUTPUT_VERIFICATION.md#mountain-ranges) uses those same slots. The interpretation worker checks the mountain primitive and the balanced worker renders “Mountain range. Fixed camera.” Both the peak profile and background must pass on the decoded clip. The original delivery remains pending until the same request is measured again.

When a city or mountain shot requests a [directed pan](OUTPUT_VERIFICATION.md#directed-landscape-pans), the balanced probe retains the requested side. It keeps up to two actions, each a directional move or a screen path, including shapes, colors and any handoff time, in a single probe. It scales path arrivals to the two-second slot and skips routes that would leave too few frames per segment. The landscape, camera travel and requested subject motion must pass together. A failed pan alone queues only the render probe. The language probe still requires evidence of a setting failure.

When replaying failures, the queue uses the same [registry alias checks](OUTPUT_VERIFICATION.md#registry-alias-checks) as the verifier. A failed sound check without an unambiguous cell cannot select a survey target. Conflicting supported settings cannot select a weather retry. Tests replayed both kinds of conflicts and created zero priorities.

## Sound survey timing

For successive named sounds, each failed phase targets its own cell in the existing survey queue. When the prompt leaves channel placement open, a [complete cell match](OUTPUT_VERIFICATION.md#named-sounds-without-a-channel-assignment) on any delivered channel counts for that frame. A later return to a cell retains that identity. Duplicate failures for the same cell in one delivery share one priority. A timing failure alone schedules no cell retry. A single-cell survey cannot demonstrate that the mixer changed sounds at the requested time.

The synthesizer and discovery extractor use rounded sample boundaries per frame. At 44.1 kHz and 24 fps the frame lengths vary between 1,837 and 1,838 samples. The survey distributes leftover frames among targets in order. In a one-second WAV with five targets and seed 42 the targets received 5, 5, 5, 5 and 4 frames. All 24 contained signal and 22 matched their intended cells. A decoded survey hit still needs a later production delivery to evaluate continuity after mixing and AAC encoding.

For [stereo deliveries](OUTPUT_VERIFICATION.md#stereo-sound-verification), a failed left or right check prioritizes the corresponding registry cell in that phase. A timing or overlap failure alone gives no evidence about which individual cell needs work and creates no survey target.

For [mono mixes](OUTPUT_VERIFICATION.md#mono-tone-verification), a failed layer directs the sound survey to that layer's cell in prompt order. A failed joint check alone leaves the survey unchanged. The isolated survey cannot establish that all tones survive mixing together.

## Paired weather retries

A failure in precipitation, visibility, travel, timing or studio appearance for [two straight moves](OUTPUT_VERIFICATION.md#two-moving-subjects-in-weather) queues one combined rendering. A precipitation failure also queues the semantic setting check. The balanced worker uses the original RGB values without saving private names.

Paired straight moves retain the decoded integer frame rate from 12 to 60 fps, defaulting to 24 fps when absent. A timed handoff scales to the two-second probe and rounds to a frame, leaving at least three frames per actor. For example, a handoff at 1.5 seconds of a four-second shot becomes frame 45 at 60 fps. A hit requires a matching `trackRequest`, rate, frame count, timing and both actors' measured travel, along with any queued weather, camera and appearance checks.

All 96 local weather retries passed. The worker rejected 576 single changes to weather, concurrency, frame rate, directions, colors or shapes and 48 one-frame changes to queued handoffs. These changes tested report attribution. The verifier's tolerance for measured handoff motion is unchanged.

## Audio probe identity

For an audio retry, the balanced worker compares the [named sound request](OUTPUT_VERIFICATION.md#named-sound-identity) with the entire queued assignment. The mode, ordered cells, phase count and any isolated channel assignments must match. The worker expands older single-side and handoff entries to one side per phase. It continues to sort mono IDs when queuing equivalent mixes, then checks the order used in the retry. Reports missing this identity cannot earn a hit. Existing checks for decoded matches, continuity, frame rate, frame count and requested switches still apply.

In a local test of 40 two-second H.264/AAC probes at 12, 24, 42 and 60 fps, all five modes passed. Before the identity check, reusing these reports for a changed target incorrectly credited 84 of 88 single-cell substitutions and all 32 single-side changes. The worker now rejects all 120 changes and all 40 reports with the identity removed. Independently rescoring the same files against amplitude bin 4 instead of the original bins 6 and 8 failed in all 40 cases. This tests local attribution and acoustic evidence. Sustained recovery on the desktop remains unmeasured.

## Audio probes at the delivery frame rate

The balanced worker uses the decoded frame rate for individual named sounds, mono mixes, stereo pairs, isolated channels and sound transitions. It accepts whole rates from 12 through 60 fps, keeping each two-second probe within 120 frames. It skips these audio probes for fractional and out-of-range rates. Single-cell survey scheduling is unchanged. Older targets default to 24 fps. Single-sound retries require a rate in the original report. Other audio probes still default to 24 fps when the rate is missing. A hit requires both the intended rate and frame count in the decoded result. The same cells at different rates get separate priorities. The worker still runs at most one probe per eight cycles.

In a local 60 fps H.264/AAC trio, adding 1200 Hz at amplitude 0.020 reduced the weakest joint window to 0/60 while all three cells passed. The local queue stored the rate and three sorted cell IDs. The clean probe decoded 120 frames and matched 60/60 in its weakest window. Scoring a clean 24 fps version left the follow-up pending. Scoring the original clean 60 fps version closed it as a pass. These were controlled local inputs, independent of desktop telemetry.

Before [gated tone calibration](OUTPUT_VERIFICATION.md#gated-tones-across-frame-rates), a two-second switch between cells 4356 and 3268 at 0.75 seconds passed at 24 and 30 fps, with unique switches at frames 18 and 22. With seed 8 the probes at 12, 48 and 60 fps missed the first cell's majority threshold. At 50 fps the switch was ambiguous across frames 36–39. A stereo swap passed at 30 fps but missed both overlap checks at 60 fps. An isolated handoff of cell 4356 from left to right passed at both rates. After calibration, the two-second sequence and stereo swap both passed at every whole rate from 12 to 60 fps with seed 8. The same cells in reverse order with a later cut initially showed one ambiguous stereo switch at 60 fps. [Changing the AAC coder](OUTPUT_VERIFICATION.md#rapid-stereo-changes) resolved it.

## Single named sounds after encoding

A [sustained dropout](OUTPUT_VERIFICATION.md#named-sound-continuity) can fail an encoded delivery even when the cell still passes its window checks. In that case the balanced worker retries the phase at the midpoint of the longest gap. It retains any assigned side, stereo pair or mono mix. A dropout alone adds no WAV survey penalty. Every balanced audio probe now requires passing continuity evidence. A successful retry tests the requested sounds in isolation. Only a later comparable delivery can establish recovery.

We removed 250 ms from the second half of four local 24 fps clips. The single sound, two-sound sequence, rightward channel handoff and stereo pair each failed only continuity and scheduled one balanced retry. All four probes passed.

When a standalone named sound fails `sound_cell` or `sound_window`, the sound survey retains the cell as a WAV target. The balanced worker can also test that cell through H.264/AAC delivery at the original frame rate. Its queue entry contains only the registry ordinal and, for rates other than 24 fps, the frame rate. The worker substitutes a local alias, confirms the planned registry key, then decodes a two-second clip. A hit requires all five requested bins in the report, passing individual and joint checks, a passing weakest window, full video frame count and correct audio duration. An explicit left-only or right-only request uses the existing isolated-channel probe to retain its routing.

At 12, 24 and 60 fps we muted a rendered clip for cell `s2.08-4-0-1-0` and verified that each failure queued both roles. Each balanced probe passed. Its follow-up remained pending until the original clean clip was scored again. The sound survey stayed pending throughout.

A separate local test injected window failures at every integer rate from 12 to 60 fps for that cell and `s2.06-3-0-1-0`. All 98 probes passed with seed 8. Their lowest window fractions were 40/59 at 59 fps and 40/42 at 42 fps respectively. All 98 follow-ups remained pending. These probes measure reproducibility for two cells on the local encoder. They cannot demonstrate that later desktop deliveries have improved.

## Sound transition probes

When decoded sound cells match on both sides of a missed switch, the balanced worker can test the transition in its existing two-second slot. For stereo, both channels and their overlap must pass in each adjacent phase. A missed switch on either channel identifies the same ordered pair of phases. Failed cell checks still go to the sound survey.

Each transition target stores ordered cell IDs, one or more cut frames, any requested channel routing and the frame rate when it differs from 24 fps. For adjacent phases of lengths A and B at F frames per second, the worker rounds 2 × F × A / (A + B) to the nearest frame. It skips cuts leaving fewer than four frames on either side. The probe uses temporary names for each distinct cell, including a sound that continues on one channel while the other changes. A hit requires passing decoded evidence for both phases, the correct cut target and a measured switch within one frame for every changing channel. Stereo also requires two delivered channels and overlap in each phase.

Before grouping consecutive failures, in two local two-second H.264/AAC tests at 24 fps, a 125 ms delay moved each affected switch three frames late. The individual sounds still passed.

| Edited delivery | Requested frame | Measured frame | Measured frame in the isolated 48-frame probe |
| --- | --- | --- | --- |
| Mono sequence | 18 | 21 | 18 |
| Stereo swap with delayed left channel | 18 | 21 left, 18 right | 24 on both sides |
| Next stereo transition with the right channel held | 36 | 39 left | 29 left |

The stereo phases lasted 18, 18 and 12 frames. The two probes preserved the 18:18 and 18:12 proportions and ran in separate slots at cycles 8 and 16. Each remained pending for delivery evaluation until the original unedited clip was rescored. These experiments test scheduling and decoding locally. They cannot establish whether the original timing issue recurs across a longer sequence.

### Consecutive sound transitions

The balanced worker groups consecutive eligible misses into one probe so the decoder sees the surrounding transitions, including returns to an earlier sound. It scales all boundaries in that run to the same two-second slot. If rounding leaves any phase shorter than four frames, it tries progressively shorter prefixes and schedules the remaining boundaries separately. It never joins failures across a successful switch. Existing two-phase targets keep their original format.

A probe can contain up to twelve sound cues, including up to six stereo pairs. Only numeric cell IDs, cut frames, channel choices and the frame rate are needed. A hit requires every phase and each requested switch at its own target frame within the verifier's one-frame tolerance. For stereo, both channels and their overlap must pass in every phase. A channel held across a boundary needs no switch there.

Three local 24 fps H.264/AAC deliveries used a returning mono sound, a stereo swap followed by a change on the left and a right–left–right handoff. Delaying audio by 125 ms moved the switches from frames 18 and 36 to 21 and 39. Each delivery produced one target. Each probe recovered both cuts exactly. Scoring the original files closed all three follow-ups as passes.

At 60 fps, adding 100 ms shifted the mono and isolated switches from frames 45 and 90 to 51 and 96. The probes measured 45 and 90–91 for mono and 45 and 90 for the handoff. The edited stereo delivery also lost evidence for the right cell in phase two. It queued a cell retry and a separate overlap probe instead of attributing the failure to timing.

In another 24 local probes we alternated cells 4356 and 3268 or switched cell 4356 between channels. At 24, 30 and 60 fps we tested three and six phases in all three layouts plus twelve phases in mono and isolated layouts. Twenty-two initially passed. At 60 fps the six-phase stereo mix missed the right cell and overlap in phase four, and the twelve-phase handoff failed isolation and the fifth switch. All 24 passed with the [updated stereo encoder settings](OUTPUT_VERIFICATION.md#rapid-stereo-changes). These tests use two-second synthetic audio. They cannot establish performance on longer original recordings or measure desktop demand.

## Single channel probes

For a [one-sided soundtrack](COMPOSITION.md#sound-in-one-channel-only), a missing stereo layout or leakage into the quiet channel queues a balanced probe for each distinct requested cell and side. The routing failure suppresses individual sound retries for that delivery because the wrong speaker may have been measured. When adjacent phases pass but the change time fails, the worker retains the side while replaying those two cells.

Local two-second probes passed for a right-only cell and a right-only switch at frame 30. Both required a silent left channel, the intended stereo layout and decoded cell matches. This tests the local renderer. The desktop delivery rate remains unmeasured.

For [timed channel handoffs](OUTPUT_VERIFICATION.md#timed-channel-handoffs), a failed layout queues adjacent transitions, grouping consecutive misses. When leakage is localized, only pairs touching an affected phase are eligible. Each probe preserves both sides and the two cells, including a single cell moving between speakers. In a three-phase test with leakage confined to the last phase, only the second boundary entered the queue. The probe switched from left to right at frame 32 of 48 and passed.

## Joint audio probes

The balanced worker can revisit a combination when all individual layers passed but the decoded mix failed. This uses the existing two-second slot every eighth iteration. The sound worker continues surveying individual cells independently.

* For mono, a failed joint match, [excess energy outside the requested bands](OUTPUT_VERIFICATION.md#unrequested-energy-in-mono-mixes) or [competing peaks within a band](OUTPUT_VERIFICATION.md#competing-tones-inside-an-interval) queues two to six numeric sound cell IDs in sorted order. The local balanced worker replayed four clean tones at 60 fps and six at 24 fps, with each layer and the joint checks passing. [Broadband mixes](OUTPUT_VERIFICATION.md#one-broadband-layer-with-up-to-five-tones) can combine one noisy layer with up to five clean tones. Local balanced probes passed with four layers at 21 fps and six at 60 fps. Sustained recovery on desktop deliveries remains unmeasured. Reordering the same tones increases demand for the same target. A [dropout in one layer](OUTPUT_VERIFICATION.md#mono-layer-continuity) also queues the combination when every individual layer still passes its window majority. The probe requires layer continuity, band coverage and tone isolation. A local three-layer replay at 30 fps passed after a simulated continuity failure.

A 21 fps local probe also recovered two [three-tone groups](COMPOSITION.md#three-tones-in-one-interval) after a simulated isolation failure. The same six sound cells in reverse order produced one target with demand two. The probe retained the rate and sorted cell IDs and regenerated all six layers without saving the original names. A second local probe passed at 20 fps with amplitude bins 5 and 8 sharing band 5. The original prompt and reverse order again produced a single retry target. Actual desktop delivery recovery still needs observation.
* For stereo, failed overlap with two passing channels queues the left and right cell IDs in channel order. In timed sequences the probe isolates the affected pair. A missed switch alone does not trigger it.
* Missing layer results cannot establish a joint failure. The probe uses temporary local names and a solid blue frame. It checks the resolved keys before rendering. A hit requires a passing delivery with the requested channel count, frame count, audio duration, all layer scores and joint evidence. Mono also requires passing band coverage.

Two local H.264/AAC experiments at 24 fps used isolated SQLite databases.

| Delivery | Decoded failure | Balanced result |
| --- | --- | --- |
| Three mono edits adding a tone, a short burst or noise | Each layer retained 24/24 matches. Band coverage fell to 0/24, 16/24 and 0/24 respectively. | One target with demand three. One probe scored 24/24 jointly in its weakest window with median band coverage of 99.96%. |
| Stereo with the start of the left channel and end of the right channel muted | Each channel matched 16/24 frames with only 8/24 matching together. | One ordered target. Both channels matched together in 24/24 frames in the weakest window. |

Each hit left the follow-up awaiting another delivery. Rescoring the unedited original then recorded a separate pass. These controls demonstrate local scheduling and measurement. They do not establish improvement on the desktop. The joint probe omits the original interference, phase transitions and user content.

## Percentage path probes

For direct horizontal or vertical travel, the balanced probe preserves the requested color, shape and direction. A missing subject or wrong direction can trigger this test. A hit requires both shape visibility and [verified travel](OUTPUT_VERIFICATION.md#single-subject-travel) in the requested direction, including checks for reversals and jumps. The synthetic prompt omits the original setting, so it cannot establish that contrast improved against the original background.

When one ball or box misses a requested path, the balanced worker can revisit the shape, color and coordinates in its existing slot. It stores up to twelve percentage pairs rounded to two decimal places. The probe must pass both shape-specific tracking and the per-frame position check. Single and paired paths require two decoded seconds at the original whole rate from 12 through 60 fps, passing video frame count and audio duration checks, and a [route request](OUTPUT_VERIFICATION.md#percentage-paths) matching the queued shapes, colors, coordinates, interpolation and timing. This includes a direction-only partner and any explicit handoff.

For timed paths, the worker scales the reconstructed arrival times to the nearest frame of its two-second probe. It preserves straight or curved travel for each subject. It skips routes that leave fewer than three frames per straight segment or six per curved segment. At 24 fps a four-second test route with turns at 1 and 2.5 seconds produced probe arrivals at frames 12 and 30 and passed decoded verification.

A single path now shares one balanced retry with its requested weather or landscape and any supported camera pan. A failure in the route or setting can trigger that retry. The worker skips rates outside the supported range and fractional rates. A missing rate defaults to 24 fps. The report must match the requested scene and pan, and the waypoint check must pass alongside the relevant camera and setting checks.

All 48 procedural retries passed for a red cube on a timed curve at 12, 21, 24, 30, 42 and 60 fps. The eight scenes covered a plain background, rain, snow, stars and ocean with a fixed camera, plus pans across stars, mountains and city buildings. All 18 glossy cube studio retries passed at 12, 30 and 60 fps for the same scenes excluding the city and mountain pans. These two-second local probes followed simulated waypoint failures. Each rejected changed arrival timing, a changed pan direction, missing waypoint evidence, an incorrect rate or frame count and missing video or audio duration evidence. Desktop recovery remains unmeasured.

## Group probes

Group retries retain the original decoded rate for whole rates from 12 through 60 fps. The worker skips unsupported rates. Older reports and queue entries without a rate default to 24 fps. A hit requires the matching rate, exactly two seconds of decoded frames, and passing video frame count and audio duration checks. Timed actions scale to the same fraction of this two-second window. This keeps the frame rate while compressing or stretching the original action.

In isolated local tests, 48 probes passed at 12, 21, 24, 30, 42 and 60 fps across collisions, crossings, sequential and concurrent named moves, paired paths, following, placement and an orbit during a starfield pan. All 192 comparisons with a changed rate, wrong frame count or missing duration evidence were rejected. For the 12 named action probes all 72 comparisons with missing or altered actor, shape, color, window or cut data failed. These tests measure local recovery after simulated failures. They do not establish subsequent desktop delivery outcomes.

The balanced worker shares its existing slot between setting checks, single-subject tests and failed group checks. When a pair includes a box, shape flags preserve the requested shapes in action order. Earlier queue entries still select two balls. Collision probes remain limited to balls.

* For sequential or simultaneous motion, preserve the two primitive colors, travel directions and timing relationship. Scale explicit handoffs to the nearest frame of the two-second probe. [Two-subject timing](OUTPUT_VERIFICATION.md#two-subject-timing) excludes jumps from shared travel and checks both coordinates during holds. Skip timings that leave either beat under three frames.
* For three to six named moves, preserve the colors and shapes of up to six subjects in declaration order. Retain each move's actor index, direction and beat so concurrent actions stay together. Scale every cut to the nearest probe frame. Skip any sequence with less than three frames per beat. The probe substitutes local names for the original labels. A hit requires every direction report, timing, visibility and any requested concurrent travel to pass.
* For two percentage paths, preserve both coordinate lists and timing, including holds. A miss on either path triggers a single joint probe. Require both subjects and both measured paths to pass. Skip the probe if either route falls below its minimum segment duration.
* For depth order, preserve who moves and who passes in front. Require separate endpoints, a change of sides and gradual occlusion.
* For collisions, check contact and motion transfer. When requested, verify that the audio impact aligns with the observed contact. [Impact detection](OUTPUT_VERIFICATION.md#unequal-channel-levels) checks each delivered channel for onsets and combines simultaneous hits into one event.
* For orbits, recreate the requested turn count and direction around a stationary center. Check center drift, radius variation and angular travel on the decoded file. If a radius was requested, retain the normalized fraction and the render engine. The decoded [distance check](OUTPUT_VERIFICATION.md#requested-orbit-radius) must pass against that same fraction. Local retries passed for a ball orbiting a cube at 28.5% and a ball orbiting a mirror sphere at 28%. When an [initial angle](OUTPUT_VERIFICATION.md#orbit-start-angle) is specified, the probe preserves the angle in degrees and requires a passing check against that same request. Local studio retries passed at 0° around a green cube and 270.5° around a mirror white sphere. For a [timed orbit](OUTPUT_VERIFICATION.md#orbit-timing), the worker scales both boundaries to the two-second replay and requires a timing pass at those boundaries. It skips retries with fewer than eight active frames per turn. A four-second request spanning 0.5–3.5 seconds replayed successfully over 0.25–1.75 seconds for both centers. Production recovery still requires delivery evidence.

The worker builds a new test from those parameters. For custom registry colors it saves the RGB hex value and builds a temporary local mapping. This keeps private aliases out of the backlog. Group probes omit camera placement, setting, unrelated text and detailed material parameters. A hit requires the relevant group checks to be present and passing in the decoded clip. A successful probe leaves the production outcome pending.

### Box width probes

A missed [box width](OUTPUT_VERIFICATION.md#measuring-box-width), shape or direction check can queue one combined probe for a sized box. It keeps the requested width, color, straight travel direction and applicable studio controls. The balanced worker verifies the requested fraction against the decoded report alongside shape and motion. A simultaneous width and direction failure for a rightward red cube produced one probe at 20% width. Both procedural and studio probes passed at 256×144.

### Diameter probes

A missed diameter, silhouette or travel direction on a sized ball can queue a two-second balanced probe. The probe retains the requested diameter, color, straight travel direction and studio lighting or finish when present. Simultaneous diameter and direction misses share one probe. A hit requires fixed background, sphere visibility, the requested diameter and any included travel and surface checks. Local 256×144 probes for a red ball moving right at 20% diameter passed in both renderers. The probe does not reproduce a custom path or surrounding scenery.

### Placement probes

The balanced worker can retry a [static pair](COMPOSITION.md#placing-two-subjects) when either subject is missing, the ordering is reversed, a subject drifts or the requested spacing fails. It stores both colors and shapes in prompt order, the spatial relation and any requested center spacing. The decoded probe must show both subjects, hold their positions and verify the same relation and any explicit spacing. Local probes passed for a ball above a cube at 40% separation and a cube to the right of a ball without a specified distance.

### Visible transitions at window boundaries

The extractor records a transition only when decoded frames show a sustained change near a window boundary. The opening window and boundaries without a measurable event supply no transition entry. This prevents an unchanged scene from increasing the evidence count for a zero-second fade. Newly created names include the measured type and duration, such as **Instant Cut** and **Dissolve · 0.5 s**. Existing names and stored observations are unchanged.

The detector compares RGB samples over roughly half a second on each side of the boundary. It looks for a run above the surrounding motion level and requires a change of at least 16 channel levels across 40% of the sampled image. A flash that returns to the starting image fails the persistence check. A single step counts as a cut. For longer runs the detector checks every sampled intermediate image. Progress can vary in speed but must stay within two percentage points of the furthest advance. A common blend across the image indicates a dissolve, or a fade when one endpoint is nearly black or white.

We encoded 36 two-second H.264 clips at 12, 24, 30 and 60 fps and analyzed each at full rate and stride two. All 40 edit cases matched the intended cut, fade, dissolve or wipe, including red-to-blue changes with equal channel averages. All 32 controls produced no transition for holds, flashes, moving disks or steady pans. Previously all 32 controls produced transition labels. The half-second edits measured 0.5 seconds at full rate. With stride two the largest error was 0.167 seconds at 12 fps.

#### Measuring wipe direction

A wipe must preserve the two endpoint images on opposite sides of one moving edge. The detector tests four directions and requires exactly one to explain the full sequence. At most 8% of changed samples may lie on the wrong side in any intermediate frame. A reveal from the left edge is a rightward wipe. The registry keeps the generic primitive and records each discovered direction separately, for example `wipe_right_0.5` named **Wipe Right · 0.5 s**. The desktop also stores a direction field. D1 retains direction in the existing profile key and name.

At rates above 24 sampled frames per second, the change threshold accounts for the smaller distance traveled per frame. In a 60 fps red-to-dark-red test, all four directions previously went undetected at full rate. We rendered 80 two-second H.264/AAC clips with five endpoint pairs, four directions and four frame rates (12, 24, 30 and 60 fps). The half-second wipes passed delivery verification and all 160 discovery runs at full rate and stride two recovered their direction. We also encoded striped reveals and separately fading halves whose midpoints matched an ordinary wipe or dissolve. All 16 false labels disappeared across the same rates and strides. Sparse sampling can still miss changes between frames. Long edits extending beyond the measurement window, diagonal wipes and curved edges remain outside this detector's scope.

These are observations of visible patterns. Rapid occlusion can resemble an edit. Soft wipes, short clips, strong camera motion, events far from a boundary and transitions without stable endpoints may go unclassified. A sparse sample can hide a brief event or make it look instantaneous.

### Sampling video and sound together

When the loop keeps every second or third frame, each retained image now keeps its source frame number, timestamp and corresponding single frame of audio. At 25 fps with `sample_every=3`, the second retained image uses the sound from 0.12 to 0.16 seconds. Skipped frames supply no sound observations. The reported technical frame rate stays at 25 fps.

The extractor sets window boundaries in source frames before selecting samples. A one-second window at 25 fps with stride two gets 13 images in the first second and 12 in the second. The last window ends at the decoded source limit, including when `max_frames` cuts a clip short. Transition duration uses the sampled rate. A window without retained frames is skipped. Sparse sampling can miss brief events, and sound presence labels remain estimates.

We encoded two-second H.264/ALAC clips at 24, 25 and 30 fps with silence for the first second and an 860 Hz tone for the second. With strides two, three and five the previous extractor missed the tone in all nine runs. After correction, 164 of 164 retained images had the same frame index, timestamp and sound cell as the full-rate reference. All nine runs produced two one-second windows with the expected change in sound presence. In an isolated 25 fps run at stride three the unified growth path recorded four distinct sound cells locally. These counts depend on the signal and sampling positions.

### Validating the source video clock

For MP4, M4V and MOV, synchronized extraction checks the first video stream's [presentation times](OUTPUT_VERIFICATION.md#video-presentation-timing) against the source rate. The decoder preserves every frame. The check includes frames skipped by the sample stride. If timestamps are missing or inconsistent, unified growth skips the clip before associating colors, sound cells and window labels. Other containers and the separate visual reference reader retain their existing timing behavior.

A frame cap limits the check to the decoded prefix. The probe reads up to 16 additional packets to account for H.264 frame reordering before sorting and selecting that prefix. A clean prefix cannot establish timing for the rest of a clip. The check assumes one video packet per frame and uses the stream's overall average rate.

At stride three, the previous reader accepted all 15 timing edits in the presentation test and even returned an extra sampled image for five delayed clips. The updated reader rejected all 15 edits and accepted the five controls. We also decoded ten-second H.264/ALAC clips at 24000/1001, 30000/1001 and 60000/1001 fps. All 380 sampled audio amplitudes matched direct RMS measurements at the source frame boundaries. Using rates rounded to two decimals reproduced only 177 of them. These comparisons used the same decoded samples and a tolerance of 1e-12.

### Sound presence in blended windows

The semantic audio profile now distinguishes silence, ambience, music, sound effects and a full mix. Previously the key included only role, mood and tempo, so silence and ambience could share one entry. Music and full mixes could also collide. The primitive grid contains 300 distinct declared profiles across 20 moods, three tempos and five presence settings. Names such as **Calm Slow Ambience** and **Calm Slow Silence** describe the settings. These declared combinations do not count as verified discoveries.

New profiles with an explicit presence use the key format `audio2:role:mood:tempo:presence` with each value lowercased and URL-escaped. The Worker reads these fields directly from the key for the creation and dynamic registry endpoints. Older rows retain their keys. The Worker leaves their ambiguous presence unspecified. Local primitive initialization adds the new profiles without rewriting existing rows. No D1 migration or remote reseed is required to read newly submitted profiles. Existing D1 rows remain unchanged.

For each sampled frame the window classifier uses the strongest channel's RMS amplitude. This preserves a signal isolated to one speaker and prevents opposite polarities from cancelling. It estimates silence when every sampled RMS is at most one signed 16-bit unit, a full mix when the mean exceeds 0.3 of full scale, and ambience otherwise. An incomplete window with missing audio observations gets no profile. These are coarse estimates. They do not identify music or sound effects by ear, and brief quiet signals can be missed. The separate delivery silence check measures peaks across all samples.

In 18 three-second clips we encoded silence, then a quiet 800 Hz tone, then the same tone at full test level. We used mono, opposite-polarity stereo and one active surround speaker, AAC and ALAC, and 24, 44.1 and 48 kHz. The original classifier labeled every quiet second silent and missed the loud second on all six opposite-polarity clips. The new classifier returned silence, ambience and full mix in order on all 18 clips. A local Worker test wrote and read both new presence variants and an older profile via both endpoints.

### Silent frames

[Silent or incomplete audio frames](OUTPUT_VERIFICATION.md#silence-and-named-sound-evidence) cannot earn a sound cell observation, promotion or retry hit. The extractor measures signed 16-bit samples on each decoded channel and marks ineligible frames so rounded features cannot reconstruct a key.

Legacy observations with an explicit zero amplitude are skipped on ingestion even when they contain a key. This change leaves existing registry entries and evidence tiers intact. The numeric keyspace and the silence primitive remain available.

### Sound cells across channels

The sound loop and blended workflow now record v2 cells separately for each active channel. This preserves tones that cancel in a mono mix and excludes cells produced only by averaging speakers. The older v1 tone and timbre descriptors still use the mono mix. A retry can hit on any channel. Specific assignments and continuity remain the responsibility of [delivery verification](OUTPUT_VERIFICATION.md#named-sounds-without-a-channel-assignment).

The recorder uses the amplitude and peak from the channel that supplied the key. Duplicating a signal across speakers or frames supplies only one observation of that cell per clip. Existing per-clip publication limits still apply. Additional active channels require more feature measurements.

We compared ten one-second 44.1 kHz clips at 24 fps, encoding each layout with AAC and ALAC. Layouts included opposite polarities, a different tone on each side, duplicated mono, a six-channel arrangement and stereo with opposing noise. Discovery and independent delivery analysis agreed on the set of sound keys in 240 of 240 frames, up from 48. The noisy stereo downmix previously produced 24 false target matches in ALAC and six in AAC. Neither now registers any. Other channel layouts and decoder versions can produce different results.

### Matching the delivery sample rate

Discovery and verification both measure signed 16-bit audio at 44.1 kHz. This matters because zero crossings per sample and spectral flatness can change with sampling rate. The extractor reads native 44.1 kHz 16-bit PCM survey WAVs directly. For other media it uses FFmpeg to resample the first audio stream, preserve channel layout and fill any initial delay with silence. It reads only the requested duration. The legacy mono descriptors also use the resampled signal. Existing keys and stored observations are unchanged.

Before resampling, the extractor checks [audio block timestamps](OUTPUT_VERIFICATION.md#audio-presentation-timing) with ffprobe. A discontinuous stream supplies no frame observations or sound retry hits. This adds a decode pass over the requested interval for media outside the direct PCM WAV path. Initial delays remain supported.

We repeated the five layouts above with AAC and ALAC at 22.05, 32 and 48 kHz. Before resampling, discovery and delivery verification agreed on the complete set of measured cells in 0, 169 and 234 of 240 frames respectively. With resampling, they agreed in all 720 frames. Agreement measures consistency between the two paths. Encoding can still move a sound into a different cell.

Six additional stereo clips used a quarter-second delay at 22.05, 44.1 and 48 kHz. Both paths agreed on all 144 frames. In ALAC the first six frames contained no observations. AAC priming produced some earlier measurements, and the requested Glass Chime cell matched in 18 of 24 frames per clip for both codecs. These results cover short constant-frame-rate files with a single audio stream.

### Two-subject size probes

For [individually sized pairs](STUDIO.md#sizing-two-subjects), failures in either dimension or in the placement or following checks produce a single balanced retry. The target keeps both fractions, the engine choice, the two colors and shapes, and any direction and spacing. Incomplete dimensions and insufficient edge clearance do not generate sized retries. A hit requires both requested dimensions to match the decoded checks, a fixed background and all applicable group checks. Vertical retries use the same [clearance rules](STUDIO.md#vertical-pair-dimensions) at 256×144. Local probes passed for a cube above a ball and a cube following a ball upward in both renderers.

Local retries for a 20% red cube and a 16% blue ball with centers 30% apart passed in both engines, covering static placement and following. These four probes test local recovery logic. Sustained recovery on the desktop still needs repeat production reports.

### Following probes

When a delivery misses subject visibility, motion, order or spacing for a [following pair](COMPOSITION.md#following-a-subject), the balanced worker retains the colors and shapes in follower-first order. It keeps an explicit heading and center spacing when supplied. A hit requires both subjects throughout the clip and all three following checks. For upward and downward following it accepts 32% to 48% of frame height and retains the studio engine when used. Local 256×144 probes at 24 fps passed for a red ball following a blue cube leftward at 30% spacing, upward at 36% spacing and an undirected two-ball request.

### Interaction probes

Crossing and collision retries keep the interaction and its rain, snow or ocean setting together. A failed setting check can trigger the same retry as failed motion or timing. The semantic survey can still revisit a failed setting independently. The balanced worker checks the [interaction request](OUTPUT_VERIFICATION.md#interaction-request-evidence) against the queued actors and constraints before crediting a pass. Explicit silence requires the silence check. Progressively quieter collisions require decreasing energy as well as synchronized impacts.

All 54 local two-second retries passed at 256×144 across procedural and studio rendering, rain, snow and ocean, and 12, 24 and 60 fps. These covered a ball passing behind a cube, a ball passing in front of another ball and a two-ball collision with an audible impact. All 54 failed the relevant timing check when rescored against earlier times. Removing the interaction request, reversing colors, changing shapes, dropping the fixed camera or changing depth order or impact intent each prevented credit in all 54 cases.

These measurements cover two actors. Exploratory three-ball clips with registry aliases at 24 fps still lost contact evidence in procedural snow and failed ocean background checks. The studio fell back to procedural grading for the three-ball ocean scene. The [three-ball water and snow checks](OUTPUT_VERIFICATION.md#water-behind-three-balls) subsequently recovered these cases. In local 24 fps retries for an ocean failure, both engines reproduced all three actors and both timed contacts. Reports with only two ocean shape flags or missing water, sky, impact synchronization, timing or visibility evidence were rejected.

Both engines also passed a local two-second 24 fps ocean retry with six balls and contacts at frames 8, 16, 24, 32 and 40. The retry kept all six colors in order. Removing one ocean shape flag or any of the same required checks prevented a hit. Desktop recovery has not been measured.

### Timed crossing probes

The balanced worker retains depth order, shape flags, colors and the relative crossing time. For a four-second request at 1.25 seconds it tests frame 15 of a two-second, 24 fps clip. The worker skips schedules leaving fewer than eight frames on either side. A hit requires the normal depth checks and a passing [timing measurement](OUTPUT_VERIFICATION.md#timing-a-pass) for the intended frame at that rate.

Every crossing probe retains the studio choice and requires [continuity](OUTPUT_VERIFICATION.md#continuity-through-a-crossing) on the decoded tracks. A simulated continuity miss on a red cube passing in front of a blue ball triggered a two-second local retry.

For [directed passes](OUTPUT_VERIFICATION.md#directed-passes) the worker also retains the requested route. A retry must pass direction verification for the original route. A simulated bottom-to-top failure at 1.5 seconds in a four-second brief produced a passing local retry with alignment requested at frame 18.

### Scheduled collision probes

For two to six balls the balanced slot preserves requested contact times as frame numbers scaled to its two-second clip. Unspecified contacts stay null. A four-second request at 1 and 2.8 seconds becomes frames 12 and 34 at 24 fps or frames 15 and 42 at 30 fps. The queue skips invalid schedules and gaps shorter than three frames per movement phase. A hit requires the delivery at the queued rate to pass [contact timing](OUTPUT_VERIFICATION.md#requested-contact-times) against that same schedule as well as the usual collision checks.

### Three-ball collision probes

A missed [three-ball transfer](OUTPUT_VERIFICATION.md#three-ball-collisions) retains all three colors in order and whether impacts were requested. A hit requires three visible subjects, both contacts and the ordered transfer, plus audible synchronized impacts when requested. In a local test, muting a 720p studio chain and delaying its audio produced one target with demand two. The two-second procedural probe passed on its first attempt. Only color values and the impact flag were needed to reconstruct the interaction.

For [four to six balls](COMPOSITION.md#longer-chains-and-named-participants), the same probe stores colors in transfer order, omitting quoted names. It requires full group visibility and all contacts, including every requested impact. A six-ball probe at 256×144 passed after a simulated visibility failure.

### Lighting probes for pairs

When a studio placement or following prompt specifies light direction, the balanced worker stores the side, optional warm or cool cast and requested hard or soft shadows with the pair. A local retry after a simulated shadow failure reproduced a red ball following a blue cube under cool hard light from the left. Both shadow widths, the light direction, cast and following checks passed. It can retry a missed lighting check while retaining the shapes, color bindings, relation and any recorded spacing, heading and sizes. A hit requires the group checks, a stable background and every requested lighting check. Local two-second probes recovered a simulated direction failure on a stationary pair and a simulated cast failure on a following pair. These tests exercise the retry path. Desktop recovery rates still need measurement.

When either sphere or box in a placement, following, independent motion or orbiting pair has a requested finish, the studio probe keeps it in prompt order. A simulated missed [box finish](OUTPUT_VERIFICATION.md#box-finish) passed a local retry for a matte red ball following a glossy blue cube under warm light from the right. Single glossy box retries also passed with and without a requested light direction. The queue kept the private color as RGB hex. These tests measure local recovery only.

The same check applies to pairs of spheres. A simulated second-sphere failure on a matte red ball following a glossy blue ball under warm light from the right produced one local retry. Both finishes, lighting, fixed background and following checks passed. Local studio retries passed for simultaneous moves, a timed path handoff and a two-turn orbit under warm hard light. The orbit replay required [measured shadow softness](OUTPUT_VERIFICATION.md#partial-shadow-visibility) on both spheres. Each preserved both finishes and required the light controls alongside motion evidence. Local orbit probes with a glossy red sphere and either a matte blue center or a mirror white center passed at 256×144. A hit requires all requested finishes, a fixed background, the orbit checks and any requested radius or reflection evidence. A successful retry still needs confirmation on a subsequent delivery.

### Light direction probes

A failed light direction check on a [ball](OUTPUT_VERIFICATION.md#light-direction-on-a-sphere) or [cube](OUTPUT_VERIFICATION.md#light-direction-on-a-box) in the analytic studio puts the shape, color and requested light direction into the balanced queue. When the brief specifies a [warm or cool cast](OUTPUT_VERIFICATION.md#warm-and-cool-studio-lighting), a failure of either lighting check queues both controls together. The probe must reproduce both. A requested [hard or soft shadow](OUTPUT_VERIFICATION.md#hard-and-soft-studio-shadows) also travels with the lighting controls. A local probe for a warm, hard light on a registry-colored cube passed all three decoded lighting checks. A probe can also test [sphere finish](OUTPUT_VERIFICATION.md#sphere-finish) or [box finish](OUTPUT_VERIFICATION.md#box-finish) alone or together with lighting. A hit requires the studio backend, passing checks for the requested shape and fixed background, and a pass for each requested surface control.

### Moving studio retries

Previously an unsized subject could lose its movement during a lighting retry. Separate failures for shape or travel could also produce a procedural retry without the requested finish. For straight travel with a fixed camera, one balanced studio probe now preserves the direction, shape, color and requested surface controls together. It runs for two seconds at 256×144 and 24 fps. For a percentage path without a pan, a missed waypoint, silhouette, size or studio appearance check also yields one combined retry. It keeps any requested width or diameter. If the path has segments too short for the retry, the worker skips it. Bounces and panning scenes still use separate probes.

We simulated simultaneous failures for waypoints, finish, tint and light direction on four-second studio briefs. Each retry compressed the 1.5-second arrival to frame 18. All 48 two-second clips passed after decoding at 256×144 and 24 fps with seed 8. We combined spheres and boxes, straight segments and curves, three finishes, warm light from either side and default size or a requested 14% size. The queue stored the private color as RGB (240, 48, 18). All 288 altered targets were rejected after reversing the points, shifting the arrival by one frame, switching interpolation, changing the color, changing the finish or reversing the light.

Except for weather, paired straight moves and [bounce probes](#bounce-probes), a lighting or finish hit requires 48 decoded frames at 24 fps and an [appearance request](OUTPUT_VERIFICATION.md#reading-a-result) matching the queued controls, shapes and colors in order. A moving single subject must also pass the direction check for the queued direction. The worker stores private color aliases as RGB values and does not retain the original brief.

In a local sweep, simultaneous failures of travel, finish, light side and tint produced one balanced retry per case. All 48 decoded retries passed with seed 8. We used a registry color of RGB (240, 48, 18), both shapes, three finishes, left and right travel, both light directions and warm and cool casts. All 288 comparisons against altered targets were rejected after changing shape, color, travel, finish, light direction or tint. These results measure local retry matching. Sustained recovery still requires subsequent independent deliveries.

A local two-second test with Bright Ember measured −31 for left lighting and +34 for right lighting. With right lighting, median highlight lift measured 7 for matte, 78.62 for glossy and 80.08 for polished. That test omitted motion and numeric material settings.

### Bounce probes

A missed precipitation check on a bouncing ball now queues a replay of the same weather, trajectory and requested sound controls. The worker requires the corresponding [decoded precipitation check](OUTPUT_VERIFICATION.md#weather-and-impact-timing) alongside the bounce checks. In 48 local rain and snow trials, all 48 retries passed and the worker rejected 384 single changes to weather, diameter, count, impact cue, volume trend, travel, rate or color. These results cover two-second retries without a separate requested ambient soundtrack.

When a bounce specifies a diameter, the worker preserves the fraction of frame width in its two-second retry. A diameter failure can queue the retry. A hit requires a passing decoded size check for the queued fraction. All 72 local [sized bounce probes](OUTPUT_VERIFICATION.md#measuring-ball-diameter) passed. The worker rejected 504 single changes to diameter, count, direction, impact sounds, volume trend, color or frame rate.

The old bounce retry substituted a red ball and could count any passing report as a hit. A new retry keeps the registry RGB, optional count, optional horizontal direction, requested silence or impact sounds, and any decreasing volume cue. It also keeps studio finish and lighting controls. It runs for two seconds at the original integer rate from 12 through 60 fps, using 24 fps if rate information is missing. Existing queue entries without a color still use red.

A hit requires a matching [bounce request](OUTPUT_VERIFICATION.md#bounce-requests), the correct rate and frame count, and passes for the silhouette, background, rebounds, audio duration and requested motion, appearance and audio checks. The 48 local impact probes rejected 288 altered targets. The 16 silent probes rejected another 80. These tests do not measure sustained recovery on the desktop. Panning, percentage paths and contradictory silence and impact instructions are outside the bounce retry.

For [timed bounces](OUTPUT_VERIFICATION.md#timed-bounce-verification), the worker scales contact times into its two-second slot and rounds to frames at the original rate. It skips schedules with fewer than three frame intervals at either end or between contacts. The decoded timing check must pass for the exact queued frame list. A four-second request with contacts at 1 and 3 seconds replayed at frames 12 and 36 at 24 fps. All 48 local timed retries passed, and all 336 altered targets were rejected. Moving the first requested contact two frames later on the same files failed timing in all 48 cases.

### Mirror probes

For a failed orbit around a white mirror sphere or a ball crossing a white mirror box, the worker uses the analytic studio in the same two-second slot. It disables resolution upgrades and requires an active reflector in both the original and probe plans. Groups without a studio requirement use the procedural renderer.

The decoded clip must show a fixed background and a moving reflection along with the orbit measurements or the box face and foreground pass. At 256×144 and 24 fps, the red ball and red cube orbits matched the reflection in 42 and 48 frames respectively out of 48. The box pass showed the reflection in 11 frames over 1.65 ball radii. These offline fixtures cover isolated subjects under studio lighting. Desktop delivery rates remain unmeasured.

In an offline test a studio clip showing a red ball behind a blue ball failed a request for the opposite order. The small probe passed and the outcome stayed pending. A subsequent matching studio render showed full cover at frame 24, retained at least 98.9% of the foreground hue area and closed the case as a pass.

## Later production deliveries

Run this on the desktop to inspect how often a later delivery passes verification after a local probe.

```powershell
docker compose -f docker-compose.local.yml --profile free exec explorer python -m src.knowledge.feedback --outcomes
```

The summary groups observations by worker role, original whole-clip status (`fail` or `unsupported`) and latest probe result (`hit`, `miss` or `processed` for language queue work). Each row shows how many cases are awaiting another delivery and how many were measured. Divide `passed` by `measured` only when the denominator is positive. Both `failed` and `unsupported` remain in the denominator. An empty list means there are no retained probe results or feedback is unavailable.

* A case begins when a production report creates a priority. The next comparable production delivery after probe completion closes it once. A new failure can start another case. Multiple probes before a delivery use the most recent result. A delivery before any probe supersedes the previous baseline.
* Comparison uses a local digest of the normalized prompt, duration, render engine and decoded frame rate. Legacy records without a frame rate share the 24 fps identity. Seeds, registry values, resolution and code versions can change. Segmented output and synthetic probes do not count as production deliveries. A brief can contribute to multiple targets, so totals across roles are not unique video counts.
* The SQLite table is created automatically and holds at most 1,024 cases. Cases expire after seven days without an update. The summary excludes fingerprints and targets. Keep the database private. No media or raw prompts are stored, no additional renders are scheduled, and no data is sent to D1.

The offline integration test deliberately presented a decoded red MP4 against a green brief. A successful color survey left one case awaiting delivery. Only the subsequent decoded green MP4 recorded a production pass. This controlled test checks the accounting. Observed changes do not establish that a probe caused an improvement.

### Repeated production deliveries

Use this second view to check whether a first pass lasted for two more comparable deliveries.

```powershell
docker compose -f docker-compose.local.yml --profile free exec explorer python -m src.knowledge.feedback --recovery
```

Each case enters this view only if its first delivery after a probe passed. The same brief, duration, engine and frame rate must match on every subsequent report. Each case appears in one column.

| Column | Meaning |
| --- | --- |
| `one_pass` | Waiting for the second delivery |
| `two_passes` | Waiting for the third delivery |
| `sustained` | All three deliveries passed |
| `failed` | The second or third delivery failed |
| `unsupported` | Verification could not assess the second or third delivery |

The first non-pass ends the observation. Later reports cannot change a completed result. For completed cases divide `sustained` by the sum of `sustained`, `failed` and `unsupported`. If the sum is zero, there is no estimate yet. Use `--outcomes` alongside this view to include initial misses. Both views count targets, and a repeat means another production report. Identical renders can recur.

The desktop adds one nullable column to the existing local table on first use. Previously closed cases retain their original outcomes and have no repeat history. The same expiry and size limits apply. No extra rendering or remote telemetry is required.

In a controlled local test we muted a named sound at 12, 24 and 60 fps, ran the balanced probe for each rate and decoded three further clips per rate. We muted the third 24 fps clip again. The initial view reported three passes. The repeat view reported two sustained cases and one failure. These figures validate the accounting and do not measure the desktop fleet.

## Following during pans

The balanced worker keeps the landscape, pan direction, actor colors and shapes, heading and requested gap together for a failed following shot. The replay needs both subjects, correct travel, order, spacing, camera motion and landscape evidence to count as a hit. A city replay with upward travel and a rightward pan passed locally. A probe hit still requires separate production evidence for recovery.

## Orbit probes during pans

For a city or mountain pan, the balanced orbit probe preserves the landscape and camera direction alongside the two subjects, rotation, turns and requested radius. It requires evidence for both the camera and the landscape as well as the original orbit checks. A local two-turn replay at 27% radius passed with a leftward mountain pan. Production recovery still requires separate delivery evidence.
