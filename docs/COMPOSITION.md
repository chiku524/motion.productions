# Directed groups

The production Python planner builds a shared timeline for two to six individually colored balls, circles, spheres, boxes, cubes, squares or blocks. Name each color immediately before its subject. A registry color ID and shape identify an unnamed actor across clauses. An unqualified later action can continue the most recent actor. The planner warns about ambiguous duplicates and unsupported timing.

## Ball bounces and impact sound

Try “A glossy red ball bounces twice to the left with progressively quieter impact sounds. Warm light from the right. Fixed camera.”

For one ball, request one to three contacts with “once”, “twice” or “three times”. The planner assigns each sound to a contact and reduces the strength on successive rebounds. Use “No sound” for silent motion. The visual parser treats the impact words as an audio cue so they no longer add foreground shapes that force a fallback from the studio.

For “A blue ball bounces.” the planner uses two contacts by default. The motion binding calls this `defaultCount`. A plain horizontal bounce without a count or explicit impacts keeps its original trajectory. The [output check](OUTPUT_VERIFICATION.md#bounce-requests) requires at least one visible rebound when the brief leaves the count open.

### Bounces in rain or snow

Try “A glossy red ball bounces twice to the left at 0.5s and 1.5s in the rain with progressively quieter impact sounds. Diameter 18% of frame width. Warm light from the right. Fixed camera.”

Put the weather after the contact times. Both engines support a single ball and a fixed camera. With explicit impact sounds the planner drops automatic rain drips or snow rustles so each audible onset corresponds to a bounce. The procedural shot omits generated scenery and changing film grain to keep the background stable. The [studio](STUDIO.md#rain-and-snow) places particles behind the subject. These controls do not simulate wet surfaces or changes to rebound physics.

### Fixed diameter during a bounce

Try “A red ball bounces twice to the left at 0.5s and 1.5s with impact sounds. Diameter 26% of frame width. Fixed camera.”

For a single ball, specify 10% through 26% of the frame width. The ball keeps its size at contact. To leave 1.5% of frame height clear above and below the ball, the planner can shorten the vertical path without moving the contacts in time. If less than 30% of frame height remains for the path, the planner warns and leaves the size unlocked. Use a smaller diameter or a taller frame in that case.

### Timed bounces

Try “A glossy red ball bounces three times to the right at 0.375s, 1s and 1.625s with progressively quieter impact sounds. Fixed camera.”

Give one increasing time in seconds per contact after the count and optional horizontal direction. Keep all contacts inside the clip. Leave at least three frame intervals at each end and between contacts for [independent measurement](OUTPUT_VERIFICATION.md#timed-bounce-verification). The motion binding lists `contactTimes` in seconds. Motion and impact sounds use those same times. Changing the duration of each arc keeps its rebound height, so the apparent acceleration can differ between arcs. This supports directed timing for a single ball.

## Timed solid color edits

Use a two-second clip for these examples.

* `A solid red frame. Cut to solid blue at 0.75 seconds. No sound.`
* `A solid red frame. Wipe right to solid blue at 0.25 seconds over 1.5 seconds. No sound.`
* `A solid Bright Ember frame. Dissolve to solid Deep Ocean Blue at 0.75 seconds over 0.5 seconds. Sound named Glass Chime.`

The last example requires those three names in the registry. The others use primitive colors. A cut switches on the first frame at or after the requested time. A dissolve interpolates the two RGB values linearly, beginning at the requested time. A wipe moves a straight edge left, right, up or down at constant speed. A rightward wipe reveals the new color from the left. The renderer rounds the edge to even pixel coordinates for 4:2:0 video. A named sound can continue across the edit. The preview lists both color bindings and the timed action.

Combine up to six cuts, dissolves and directional wipes in a sequence. These edits use the ungraded procedural renderer even if the studio is selected. Leave at least one visible frame at each endpoint and three frame intervals for a dissolve or wipe. The two colors must differ by at least 32 levels on one channel. Editing between actor scenes remains open. See [delivery checks](OUTPUT_VERIFICATION.md#timed-color-edits).

### Sequences of solid colors

Try “A solid red frame. Dissolve to solid blue at 0.25s over 0.5s. Cut to solid green at 1s. Dissolve to solid red at 1.25s over 0.5s. No sound.”

For different directions within a clip, try “A solid red frame. Wipe right to solid blue at 0.25s over 0.5s. Cut to solid green at 0.875s. Wipe up to solid red at 1.25s over 0.5s. No sound.”

Give each cue its own sentence and measure all times from the beginning of the clip. Leave a visible hold between edits. A color may recur after an intervening field, including a registry alias. If a target cannot be resolved, consecutive colors are too similar or the edits overlap, the planner warns and applies no transitions. The [sequence checks](OUTPUT_VERIFICATION.md#solid-color-sequences) measure the full timeline.

## Referring to individual subjects

Give each copy a unique name in double quotes after `named` or `called`. Declare it once and repeat the quoted name in later actions. Names start with an English letter and contain up to 32 letters, digits, underscores or hyphens. Matching ignores case. These names belong to the current scene. They do not create registry entries or on-screen text.

* `A red ball named "Pip" and a red ball called "Dot". "Pip" moves right, then "Dot" moves left, then "Pip" moves left.` The two red balls have separate motion tracks. The preview shows their names alongside the layer IDs.
* `A red ball named "Pip" and a blue ball named "Dot". "Dot" hits "Pip" with an impact sound.` The second subject initiates the collision. A two-second studio test tracked both subjects for all 48 frames. It detected contact at frame 23 and the sound within 0.44 frames.

The independent verifier resolves an introduction of two balls or boxes with distinct [registry or primitive hues](OUTPUT_VERIFICATION.md#registry-colors-in-two-subject-checks) followed by one reference to each name. It also checks [three to six horizontal or vertical moves](OUTPUT_VERIFICATION.md#returning-subjects) by two to six named subjects. Each subject must appear in at least one move. For two actors with the same color, use one ball and one cube and keep their silhouettes apart. For example, try `A red ball named "Pip" and a red cube called "Dot". "Pip" moves right, then "Dot" moves left, then "Pip" moves left.` The verifier [identifies the actors by shape](OUTPUT_VERIFICATION.md#one-color-and-two-shapes). It cannot distinguish the names of two identical red balls. A separate regression test measures the upper and lower lanes of that example from the decoded file.

> A red ball named "Pip", a green cube called "Dot", and a blue ball named "Kit". "Kit" moves right, then at 0.4s "Pip" moves left, then "Dot" slides right, then "Kit" moves left. Fixed camera.

A color can recur once as long as the shapes differ. Try “A red cube orbits a red ball clockwise” or use [three colors for six roles](OUTPUT_VERIFICATION.md#repeated-colors-in-groups-and-orbits).

> A red ball named "Pip", a green cube named "Dot", a blue ball named "Sky", a red cube named "Kit", a green ball named "Ray" and a blue cube named "Jay". "Kit" moves down while "Pip" moves up, then "Dot" moves down while "Ray" moves up, then "Sky" moves down while "Jay" moves up.

For four or more subjects in a widescreen frame, vertical moves generally leave more space between lanes. The planner does not prevent overlaps.

Use “while” or “as” for actors that move together. Use “then” to start another beat. In this example all three move together for 0.8 seconds. The cube then waits while the two balls reverse.

> A red ball named "Pip", a green cube named "Dot" and a blue ball named "Kit". "Kit" moves right while "Pip" moves left as "Dot" slides right, then at 0.8s "Pip" moves right while "Kit" slides left. Fixed camera.

## Single-subject travel

Try “A blue ball moves right” or “A red cube slides up.” A colored primitive with an explicit move, slide or roll follows a linear track through the center with a fixed camera. Vertical travel runs between 20% and 80% of frame height. Horizontal travel runs between 15% and 85% of frame width. The verifier measures displacement. A roll directive does not yet guarantee visible surface rotation.

In two-second renders at 24 fps, the procedural blue ball moved right by 68.5% of frame width and the 720p studio cube moved left by 68.6%. Both stayed visible in all 48 frames. Directed procedural boxes now use a flat front surface for diffuse lighting. With the test color Deep Ocean Blue (#0E4679) at 256×144, the darker box improved from 15 to 48 detections in 48 frames.

## Independent sound and motion timing

Try this three-second brief with two available registry names.

> Sound named Glass Chime, then at 1.25 seconds sound named Copper Tone. A red ball moves right, then at 2 seconds a blue box moves left.

The example uses local test aliases for `s2.08-4-0-1-0` and `s2.06-3-0-1-0`. Substitute names from your catalog. Use a comma before each “then at” and give increasing times inside the clip. The first sound plays from frame zero. Later sounds start on the nearest video frame. The motion timeline runs independently.

Use up to 12 consecutive named sound.L1 cells. Each change must select a different cell. You can return to an earlier sound after another cell plays.

> Sound named Glass Chime, then at 0.6s sound named Copper Tone, then at 1.5s sound named Glass Chime.

Video AI displays each requested start time, including the return. The production planner warns and leaves the sequence unlocked if any cue is ambiguous or unresolved. Allow at least four frames per sound for [independent verification](OUTPUT_VERIFICATION.md#timed-sound-changes).

## Sound in one channel only

Try “Right channel only: sound named Glass Chime.” or “Left channel only: sound named Glass Chime, then at 1.25 seconds sound named Copper Tone. A red cube moves right. Fixed camera.”

Use the channel prefix before the first sound. It stays active until a later cue specifies a different side. Use one to twelve named sound.L1 cells with increasing change times inside the clip. Each change needs a different cell, side or both. The example names use local registry mappings. Explicit silence still takes precedence.

The planner records the side and `exclusive` flag on each sound binding. The Python generator supports both stereo WAV and the video soundtrack. It silences the opposite channel again after mixing event accents. The [decoded channel checks](OUTPUT_VERIFICATION.md#sound-in-one-channel-only) also apply to studio renders. Other audio on the active side can affect cell recognition.

### Switching sides

Try “Left channel only: sound named Glass Chime, then at 0.75 seconds right channel only: sound named Glass Chime, then at 1.5 seconds left channel only: sound named Copper Tone. A red cube moves right. Fixed camera.”

The waveform continues across a side change when the cell stays the same. A WAV test compared every sample with a fixed-side reference and found the same samples on the opposite channel after 0.75 seconds. The mix changes sides at the nearest video frame. The [independent check](OUTPUT_VERIFICATION.md#timed-channel-handoffs) measures both the requested sound and silence on the other side. This is an abrupt switch. Continuous panning and crossfades need separate controls.

## Simultaneous stereo sounds

> Left channel: sound named Glass Chime, right channel: sound named Copper Tone. A red ball moves right while a blue cube moves left.

Use the left channel first, followed by a comma and the right channel. Choose two distinct named sound.L1 cells available in your registry. Both start at zero. The Python renderer synthesizes each channel separately and muxes them as stereo AAC. Video AI shows each channel and start time. The example names come from local test mappings.

To change one or both sounds, repeat both channel assignments after each timed cut. Use up to six pairs and allow at least four video frames per pair. In this example both sounds swap sides at 0.75 seconds. Only the left changes at 1.5 seconds.

> Left channel: sound named Glass Chime, right channel: sound named Copper Tone, then at 0.75s left channel: sound named Copper Tone, right channel: sound named Glass Chime, then at 1.5s left channel: sound named Amber Ring, right channel: sound named Glass Chime. A red cube moves up.

An unchanged channel continues playing across the cut. Crossfades remain open.

## Two to six tones in mono

> Mono mix: sound named Low Reed, plus sound named High Bell. A red ball moves right.

The example uses local mappings Low Reed (`s2.06-2-0-1-0`) and High Bell (`s2.07-5-0-1-2`). The mixer also supports three tones in any order.

> Mono mix: sound named Copper Pipe, plus sound named Low Reed, plus sound named Silver Whistle. A glossy red ball moves right. Light from the left. Fixed camera.

This example adds Copper Pipe (`s2.08-4-0-1-1`) and Silver Whistle (`s2.07-6-0-1-3`) to Low Reed. The Python renderer averages the samples before rounding to 16-bit PCM. Each tone plays for the full clip at equal gain, one divided by the number of layers. The renderer chooses a whole number of cycles per frame to limit spectral leakage.

For six tones, use the same three mappings plus High Bell, River Flute (`s2.06-3-0-1-1`) and Glass Chime (`s2.07-4-0-1-2`).

> Mono mix: sound named Copper Pipe, plus sound named Low Reed, plus sound named Silver Whistle, plus sound named High Bell, plus sound named River Flute, plus sound named Glass Chime. A solid blue frame.

Choose nonzero amplitude bins, tonal flatness bin zero and octave bands 2–6. Use distinct combinations of band and zero-crossing rate except for [pairs](#two-tones-in-one-interval) or [trios](#three-tones-in-one-interval) in wide intervals. Adjacent bands work. Two tones can share band 4 if they use crossing bins 1 and 2. For example, a local test used `s2.08-4-0-1-1`, `s2.06-3-0-1-1` and `s2.07-4-0-1-2` in the same mix.

The frequency interval compatible with each tone's band and zero-crossing rate must span at least 120 Hz at 44.1 kHz. An unresolved or incompatible layer leaves the whole mix unbound and produces a planning warning. [Decoded verification](OUTPUT_VERIFICATION.md#mono-tone-verification) checks each layer, their simultaneous presence and energy outside the requested intervals. For narrow intervals, check the [frame-rate limits](OUTPUT_VERIFICATION.md#narrow-intervals-at-higher-frame-rates). This syntax does not support timed changes.

### Two tones in one interval

> Mono mix: sound named Low Reed, plus sound named High Bell.

For this example map Low Reed to `s2.06-5-0-1-2` and High Bell to `s2.08-5-0-2-2`. Both share band 5 and crossing bin 2. Band 6 with crossing bin 3 also works. For a pair, choose two clean tones with attack bins 1 or 2 and amplitude bins from 1 through 8, one to three bins apart. The quieter tone uses the lower half of the shared frequency interval and the louder one uses the upper half, regardless of prompt order. Both retain equal mix gain. The [decoded peak check](OUTPUT_VERIFICATION.md#shared-tone-interval) requires evidence for two carriers.

### Three tones in one interval

> Mono mix: sound named Glass Bell, plus sound named Copper Chime, plus sound named Blue Pipe.

For this example use `s2.08-5-0-2-2`, `s2.07-5-0-1-2` and `s2.06-5-0-1-2` in that order. The three cells share band 5 and crossing bin 2. Band 6 with crossing bin 3 also supports trios. Choose three distinct amplitude bins within 1–8 spanning at most three steps, such as 5, 7 and 8. Use attack bins 1 or 2. Each tone occupies one third of the interval, from quietest at the bottom to loudest at the top. Reordering the names leaves the pitches unchanged. The [decoded check](OUTPUT_VERIFICATION.md#three-carriers-in-one-interval) requires a separate peak in every third.

### Combining shared intervals

> Mono mix: sound named Glass Bell, plus sound named High Whistle, plus sound named Blue Pipe, plus sound named Wind Song, plus sound named Copper Chime, plus sound named Brass Gong.

Map these example aliases in order to `s2.08-5-0-2-2`, `s2.07-6-0-1-3`, `s2.06-5-0-1-2`, `s2.06-6-0-2-3`, `s2.08-4-0-1-1` and `s2.07-3-0-1-1`. Glass Bell shares band 5 with Blue Pipe. High Whistle shares band 6 with Wind Song. Either pair can also play alongside single tones. Each tone gets the same gain regardless of its position in the prompt.

When any tones share an interval, use clean tones throughout and keep the highest and lowest amplitude bins within three steps of each other. For example, a band 5 pair can use `s2.08-5-0-1-2` and `s2.05-5-0-2-2`. The renderer requests 192 kbps mono AAC when the spread reaches three steps or the mix contains four or more tones. This helps keep [quieter tones measurable](OUTPUT_VERIFICATION.md#quiet-tones-in-shared-intervals). A pair and a trio or two trios can play together within the six-layer limit. Four tones in the same interval or two with the same amplitude bin in a shared interval leave the entire mix unbound.

## A tone and a broadband sound in mono

> Mono mix: sound named Low Reed, plus sound named Wind Chime. A solid red frame.

For this example map Low Reed to `s2.07-3-0-1-1` and Wind Chime to `s2.08-5-3-1-2`. Either order works. Choose one broadband cell in band 4, 5 or 6 with flatness bin 2 or 3 and one clean tone in a lower band starting at band 2. Both need nonzero amplitude and compatible crossing rates. The noisy layer needs at least 80 Hz of usable carrier range. The renderer averages the low tone and the seeded broadband waveform at equal gain and requests 192 kbps mono AAC.

Use 12–60 fps for [independent broadband verification](OUTPUT_VERIFICATION.md#broadband-mono-pairs). At [12–21 fps](OUTPUT_VERIFICATION.md#slow-broadband-pairs) the renderer tapers the envelope inside each frame to keep both layers separable. This can change the perceived rhythm. Two noisy layers and flatness bin 1 remain unsupported.

## Two tones and a broadband sound in mono

> Mono mix: sound named Wind Chime, plus sound named Low Reed, plus sound named Copper Pipe. A solid red frame.

Add Copper Pipe (`s2.06-2-0-1-0`) to the pair above. These clean tones occupy bands 2 and 3 separately. The higher layer uses the same broadband rules as the pair. All three play simultaneously at one-third gain in any prompt order. The [decoded checks](OUTPUT_VERIFICATION.md#broadband-mono-trios) report the individual layers in prompt order.

## Up to five tones with a broadband sound

Try “Mono mix: sound named Low Reed, plus sound named Silver Bell, plus sound named Copper Pipe, plus sound named Glass Note, plus sound named Wood Chime, plus sound named High Wind.”

For this standalone example, map the six names in order to `s2.06-2-0-1-0`, `s2.07-3-0-1-1`, `s2.08-4-0-1-1`, `s2.07-4-0-1-2`, `s2.07-5-0-1-2` and `s2.08-6-3-1-3`. These are example aliases. Use names available in your registry. The two tones in band 4 use separate crossing-rate intervals. Every clean interval must span at least 120 Hz and sit in a band below the noisy carrier. You can omit any subset of the five tones as long as one remains. Each layer gets an equal share of the mono mix. [Decoded verification](OUTPUT_VERIFICATION.md#one-broadband-layer-with-up-to-five-tones) checks the remaining noise floor and every tone.

## Paired travel with a moving camera

Try “A red ball moves right, then at 0.75 seconds a green cube moves left in a mountain setting. Camera pans left.” Replace “then at 0.75 seconds” with “while” for concurrent travel. The two subjects move relative to the landscape. A waiting subject shifts on screen as the camera moves. The [verifier measures both tracks](OUTPUT_VERIFICATION.md#two-directional-moves-during-pans) relative to the scenery.

## Percentage paths

For a city or mountain shot, you can combine a horizontal camera pan with one or two percentage paths. Try “A red cube curves from (20%, 78%) via (50%, 56%) to (80%, 78%), while a green ball moves from (80%, 18%) to (20%, 18%) in a mountain setting. Camera pans left.” The renderer keeps percentages relative to the screen while the landscape moves behind the subjects. Replace “while” with “then at 0.75 seconds” for a timed handoff. Each subject needs a distinct hue and a visible route. A simple direction such as “moves right” describes travel relative to the scenery. [Decoded verification](OUTPUT_VERIFICATION.md#screen-paths-during-pans) checks each requested path and camera travel separately.

Try “A red ball moves from (20%, 70%) via (50%, 20%) to (80%, 70%). Fixed camera.” Each pair gives the subject center as a percentage of frame width from the left and height from the top. Use 2–12 points between 0% and 100%, including the start and end. Allow space around each center to keep the entire subject visible.

The planner divides the action duration evenly among straight segments by default. Add `at 0.5 seconds` or `at 0.5s` after a `via` point for an exact arrival. Times are measured from the beginning of the clip, including for an action that starts later. They must increase and fall strictly inside that action. The action boundaries determine the start and end times. Untimed points divide the interval between their nearest timed neighbors evenly.

> A blue ball moves from (20%, 70%) via (45%, 25%) at 0.5s via (45%, 25%) at 1.5s to (80%, 70%). Fixed camera.

In a two-second clip the ball holds its position for the middle second. The studio and procedural renderer share the same positions. For timed paths the action preview includes `pointSeconds` alongside `points`, and Video AI displays the calculated times next to the percentages. The segments are straight and velocities can change abruptly at each turn.

“A red ball moves from (20%, 70%) to (80%, 70%), then at 1.5 seconds a blue cube slides from (75.5%, 20%) via (40%, 40%) to (20%, 20%).” The cube waits at its first coordinate. A later path for an actor that has already moved must begin at its previous endpoint.

Use “while” for two simultaneous routes. In this two-second example the ball reaches its turn before the box reaches its own.

> A red ball moves from (20%, 35%) via (55%, 17%) at 0.4s to (80%, 35%), while a blue box slides from (80%, 65%) via (45%, 83%) at 1.5s to (20%, 65%). Fixed camera.

Replace “while” with “then at 0.75 seconds” to give the ball the first 0.75 seconds and the box the remaining 1.25 seconds. Keep the actors visually separated for [independent verification of both routes](OUTPUT_VERIFICATION.md#percentage-paths).

## Combining a path with a direction

Give one actor exact coordinates and let the other move left, right, up or down. Either actor can go first. For a two-second handoff, try the following prompt.

> A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), then at 0.75 seconds a green cube moves left. Fixed camera.

For simultaneous travel, use “while” and give the actors separate lanes.

> A red ball moves right while a green cube moves from (80%, 72%) via (60%, 85%) to (20%, 72%). Fixed camera.

[Decoded verification](OUTPUT_VERIFICATION.md#one-path-and-one-direction) checks both trajectories and their timing. Use distinct hues and keep both actors visible. For a horizontal camera pan in a city or mountain setting, try this variation.

> A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), then at 0.75 seconds a green cube moves left in a mountain setting. Camera pans left.

The ball and its contact shadow follow screen coordinates. While the cube waits, it shifts on screen with the landscape. After the handoff the cube travels left relative to that landscape. Leave room at the edges for the pan. The studio uses its enhanced procedural fallback for these settings.

## Smooth paths

Use “curves from” to pass smoothly through one to ten intermediate points. For example, try this two-second route.

> A red cube curves from (15%, 70%) via (45%, 22%) at 0.65s via (65%, 60%) to (85%, 35%). Fixed camera.

Each point is a location the subject reaches. The first turn is at 0.65 seconds and the second at 1.325 seconds. The subject starts and ends at rest. Each coordinate changes smoothly between the given values without overshooting them. Repeating a point creates a stationary interval. Sharp reversals can bring the subject briefly to rest.

The planner calculates a continuous velocity at each turn using the surrounding distances and durations. It records two cubic Bézier controls on each outgoing curved segment. Both rendering engines sample these controls at the current frame time. A second actor can follow a separate straight or curved route. Use “moves from” for straight segments. These are prescribed screen positions and do not simulate forces or collision avoidance.

## Placing two subjects

> A red ball is above a blue cube with centers 40% apart. Fixed camera.

Use “above” or “below” for vertical placement and “left of” or “right of” for horizontal placement. The planner measures the distance between centers as a percentage of frame height for vertical arrangements and frame width for horizontal arrangements. It accepts 30% to 60% vertically and 20% to 70% horizontally. Without an explicit distance the defaults are 42% and 50% respectively. Choose distinct colors, including registry names, so the [decoded position checks](OUTPUT_VERIFICATION.md#relative-placement) can distinguish both subjects. Both renderers support these static pairs. Later position changes need motion instructions.

## Following a subject

> A Bright Ember ball follows a Deep Ocean Blue cube to the left with centers 30% apart. Fixed camera.

Use two distinct color bindings or try red and blue. The first subject trails the second. For horizontal travel, direction defaults to right and center spacing defaults to 22% of frame width. Set spacing between 16% and 50% in the opening action. Both subjects travel the same distance, which decreases as the requested spacing grows to keep them in frame. The spacing is measured between centers, including the widths of the two half-shapes. Both renderers support balls and boxes. [Decoded checks](OUTPUT_VERIFICATION.md#following-order-and-spacing) measure the visible motion. Following a curved path or changing the spacing mid-shot remains outside this instruction.

> A Bright Ember ball follows a Deep Ocean Blue cube up with centers 40% apart. Fixed camera.

Use “up” or “down” after the leader to follow vertically. The pair travels along the horizontal center of the frame. Spacing defaults to 36% of frame height and accepts 32% to 48%. The outermost centers reach 18% and 82% of frame height. The larger minimum gap leaves room for a pair of studio cubes in a 16:9 frame. Very wide aspect ratios can still cause overlap. For a ball and cube, [set both dimensions](STUDIO.md#vertical-pair-dimensions) as percentages of frame width while keeping center spacing relative to frame height.

## Timed crossings

> A red ball passes behind a blue cube at 0.75 seconds. Fixed camera.

> A red cube passes in front of a blue ball from bottom to top at 0.75 seconds. Fixed camera.

The time specifies when the two centers align. The first subject moves and the second stays fixed. The default opening pass goes from left to right. To direct it, add “from left to right”, “from right to left”, “from top to bottom” or “from bottom to top” after the second subject and before any timestamp. A vertical pass runs between 14% and 86% of frame height. Both subjects use a radius parameter of 4.4% of frame width to keep the approach visible in landscape video. Directed passes start in the opening beat. Set the depth order with “passes behind” or “passes in front of”. Both procedural and studio renders use the same keyframe. The mover travels at a constant speed on each side of the crossing, changing speed at alignment when the two intervals differ. Omitting the time keeps the original midpoint pass. Both timed and untimed passes require [continuous travel past a stationary target](OUTPUT_VERIFICATION.md#continuity-through-a-crossing). Use an absolute time strictly inside the action and leave several visible frames on each side for [decoded verification](OUTPUT_VERIFICATION.md#timing-a-pass).

## Three-ball collisions

> A red ball hits a green ball, which then hits a blue ball with impact sounds. Fixed camera.

Use three distinct colors in impact order. The middle ball receives the first hit and delivers the second. “Strikes”, “bumps into” and “collides with” also work. A registry color name can replace any of the three primitive colors.

Both procedural and studio rendering use the same horizontal keyframes. The planner assumes three equal masses on one line. By default each ball moves at the same constant speed for one third of the clip, stopping as it transfers its speed to the next ball. The last ball moves until the end. The two contacts trigger separate impact events. This construction covers a straight chain with no friction or rebound. Angled impacts and unequal masses need further work.

For a two-second ocean shot, try “A red ball hits a green ball at 0.5s, which hits a blue ball at 1.4s with impact sounds in the ocean. Fixed camera.” Both engines use a radius of 5% of frame width for this three-ball chain. The transfer uses the same radius as the visible geometry to keep contact times aligned. The smaller disks leave room for [independent water measurements](OUTPUT_VERIFICATION.md#water-behind-three-balls).

### Scheduling collisions

> A red ball hits a green ball at 0.5s, which then hits a blue ball at 1.4s with impact sounds. Fixed camera.

For two to six balls, put an absolute time in seconds after any struck ball. Times must increase strictly between the start and end of the clip. For omitted times the planner divides the interval between anchors evenly, counting the clip edges as anchors. For example, specifying only the second hit at 1.4s places the first at 0.7s. The planner adjusts starting distances to preserve constant speed and schedules the sounds at contact. Allow enough time for each ball to move a [measurable distance](OUTPUT_VERIFICATION.md#requested-contact-times).

The [decoded contact checks](OUTPUT_VERIFICATION.md#three-ball-collisions) measure both transfers and compare the requested sounds to the visible contacts.

### Longer chains and named participants

> A yellow ball named "Dot", a green ball named "Kit", a red ball named "Pip" and a blue ball named "Sky". "Pip" hits "Kit", which then hits "Sky", which then hits "Dot" with impact sounds. Fixed camera.

The quoted references determine impact order. Introduce each ball once, then refer to each once in the chain. Alternatively, use colors directly.

> A red ball hits a green ball, which hits a blue ball, which hits a yellow ball, which hits a cyan ball, which hits a magenta ball with impact sounds. Fixed camera.

Chains can have three to six balls. To use the [daylight ocean](STUDIO.md#daylight-ocean) in either engine, add “in the ocean” before the first period of the example above. Without timestamps each ball moves for an equal share of the clip. For four or more balls the radius shrinks to 20% of frame width divided by the ball count, leaving room for all the transfers. Distinct names preserve identity in the plan. The verifier still needs [separable hues](OUTPUT_VERIFICATION.md#longer-collision-chains) in the decoded footage.

## Timing an orbit

Try “A red ball orbits a blue cube twice counterclockwise starting at 90 degrees from 0.25 seconds to 1.75 seconds. Fixed camera.” In a two-second shot the ball holds below the cube for a quarter second, completes two turns at constant angular speed, then holds for the last quarter second.

Use one increasing interval in seconds within the opening beat. The interval can start at zero or end at the shot boundary. Without it the orbit spans the opening beat. The plan stores the requested seconds in a locked `orbit_window` binding. Allow at least eight frames per turn inside the interval for [independent timing checks](OUTPUT_VERIFICATION.md#orbit-timing). Later actions in the same shot remain outside this verification scope.

## Choosing an orbit start angle

Try “A red ball orbits a blue cube twice counterclockwise with a radius of 27% starting at 90 degrees. Fixed camera.” The ball starts directly below the cube. Measure the starting angle clockwise from the right in normalized frame coordinates, regardless of travel direction. Use 0° for right, 90° for bottom, 180° for left and 270° for top.

After the center subject, specify one angle from 0 inclusive to 360 exclusive, using “degrees” or “°”. Decimal values are supported. With no angle, the orbit starts on the right. Both renderers use the same keyframes. An explicit angle produces a locked `orbit_start` binding for the moving subject. See [decoded angle verification](OUTPUT_VERIFICATION.md#orbit-start-angle).

## Choosing an orbit radius

> A Bright Ember ball orbits a blue cube twice clockwise with a radius of 28.5%. Fixed camera.

Use a registered color name or replace Bright Ember with red. Specify one radius from 20% to 36% after the central subject. The percentage applies separately to frame width and height. At 28.5% the moving center travels 28.5% of the frame width to either side and 28.5% of its height above and below the stationary center. The resulting path is circular on a square frame and elliptical on a landscape frame.

The plan records the fraction on the action and in an `orbit_radius` geometry binding. Both renderers use the same trajectory. With an explicit radius, the planner sizes both actors to leave clearance around the center and at the edges, accounting for the projected height of tilted boxes. It scales round pairs on wide orbits to keep reflected detail visible. Very wide aspect ratios may still cause overlap or clipping. See [decoded radius measurements](OUTPUT_VERIFICATION.md#requested-orbit-radius).

## Other directions

* “A red ball orbits a blue ball twice counterclockwise. Fixed camera.” The center stays still while the first subject starts to its right and traces an ellipse. The default radii are 27% of frame width and height, so a square frame produces a circle. Use one to six whole turns. The default is one clockwise turn. An orbit must start in the opening beat. A later action can continue from the endpoint. This is a prescribed path without a gravity simulation.
* “A red ball moves right, then at 1.5 seconds a blue ball moves right.” The second actor waits in its own lane. Without a time, then splits the interval evenly.
* “An orange ball bounces twice while a purple cube slides left.” Each actor has separate keyframes. Multiple bounce contacts share the sound timeline.
* “A red ball hits a blue ball with an impact sound. Fixed camera.” Equal masses transfer horizontal velocity at contact. Impact audio is scheduled at the same instant. “Silent” removes the events.
* “A red ball passes behind a blue block.” The layer order determines which subject is visible at the crossing. Try “in front of”, “follows”, “above”, “below”, “left of” or “right of”.

The procedural preview exposes actions in seconds, subject IDs, color bindings, depth ordering, poses and audio events. The group path holds a single fixed shot. Relationships are explicit instructions. Free trajectories do not implicitly collide, and complex chains, moving cameras and arbitrary natural-language references need further work.

The independent verifier decodes the MP4 and tracks balls and boxes with distinct saturated hues. For collisions between balls it checks closest approach, motion transfer and requested impact timing. For horizontal or vertical moves, slides and rolls it checks direction and timing. Use “then” for a midpoint handoff, “then at 0.6 seconds” for an explicit time, or “while” for simultaneous movement.

For “a red ball passes behind a blue ball” it checks which color disappears and returns as the red ball changes sides. Try “in front of” to reverse the expected depth order. The [measurement limits](OUTPUT_VERIFICATION.md#depth-order-during-a-pass) also cover a ball passing a box. Other group instructions can still produce unsupported checks. Run `python -m pytest tests/test_composition.py tests/test_verification.py` to test overlap, separate identities, timing, motion transfer and reversed roles.

## Following during pans

Try “A red ball follows a green cube up with centers 40% apart in a city setting. Camera pans right.” For horizontal travel, try “A red ball follows a green cube left with centers 30% apart in a mountain setting. Camera pans left.”

The pair moves relative to the landscape. Horizontal spacing uses 16–50% of frame width and vertical spacing uses 32–48% of frame height. Horizontal tracks reserve 15% on each side before camera motion. Use one full-shot following action, distinct visible colors and default sizes. Directed landscape pans use procedural rendering. Studio lighting and explicit pair dimensions remain separate controls for fixed-camera shots.

## Orbits during pans

Try “A red ball orbits a green cube twice counterclockwise with a radius of 27% in a mountain setting. Camera pans left.” The cube stays fixed in the landscape, so its screen position changes as the camera moves. The orbit uses normalized frame coordinates, which makes the projected path elliptical on a wide frame. Choose a city or mountain setting, one horizontal pan and an optional radius between 20% and 36%. This procedural shot excludes mirror reflections and moving orbit centers.
