# Motion Productions native research kit

Extract the whole archive into a new folder. Run these examples from the extracted root.
Keep the three native folders together. The v0.3 parser reads the v0.2 registry palette.
There is no network or Wan dependency at inference time. The kit includes weights and
source code. It requires a Python environment with PyTorch, NumPy, imageio, imageio-ffmpeg
and Pillow. Tested with Python 3.12, PyTorch 2.11, NumPy 2.5, imageio 2.38,
imageio-ffmpeg 0.8 and Pillow 13. Use only trusted archives and weights.

## Watch the 16-second reel

See native_v03/STATUS.md for supported scenes and measured performance.

Open [the 832×480 reel](output/native-v03/showcase-final/832x480/reel.mp4)
in a video player. Each scene lasts two seconds. The eight scenes show
a camera reveal, a collision, refraction, a double crossing, a bounce,
metal reflections, a focus pull and a moving light. For smaller versions
choose 256x256 or 512x288 in the same folder. The adjacent metrics.json
contains prompts, render options and checkpoint hashes.

## Preview a shot before rendering

Open output/native-v03/storyboard/draft.html in a browser. Try the
Pause, Cut and Focus buttons to see what changes. The camera view
and overhead diagram share one clock. In the diagram the dotted
path follows the first subject and the gold line shows focus.

    python native_v03/storyboard.py plan.html --prompt "A red wooden ball rolls right pausing from frame 10 to 15 under light moving from front to back from frame 6 to 25 with a pan right camera moving from frame 4 to 20"

The draft uses 180 rows with the requested aspect ratio and simpler
materials. It omits lens and motion blur. For an example with decoded
video, see output/native-v03/storyboard/recorded.html.
Both HTML files work offline. They contain the prompt and images.

## Render a first take

    python native_v03/take.py "A medium orange wooden ball rolls behind a large satin blue metal cylinder with a tracking camera" first-take --resolution 832x480

Open first-take/take.mp4. The command checks the kit, selects the local weights
needed for this prompt and decodes the entire result. It writes take.json with
the shot plan and verified.json with the model files, hashes and render time.
Use a new folder for each take. Add --buffers for instance IDs and range or
--device cpu to run without a GPU. Use --framing square to keep the same lens
across different output sizes. Otherwise the lens fits the output shape.

Keep the MP4 and JSON together to make a timeline for the finished take.

    python native_v03/storyboard.py finished.html --clip first-take/take.mp4

## Pause a rolling subject

    python native_v03/take.py "A red wooden sphere rolls right pausing from frame 13 to 20 on an oak floor" held-roll --motion-blur

Both end frames are included. The sphere stops turning as it stops moving.
Remove "pausing from frame 13 to 20" to see the continuous version.
For six matched comparisons, open output/native-v03/pause-validation/256x256/compare.mp4.
Continuous travel is on the left and the pause is on the right.

## Time a camera move

    python native_v03/take.py "A small cyan ball stands directly behind a red cube on a stone floor with a truck right camera moving from frame 8 to 25" truck-reveal

The camera holds its opening position through frame 8 and reaches
its final position on frame 25. Use the same syntax after a cut,
for example "then cut to a dolly in camera at frame 26 moving from
frame 27 to 32". For matched full-length and timed camera moves,
open output/native-v03/camera-clock/256x256/compare.mp4.

## Estimate timing from video alone

    python native_v03/inspect_timing.py output/native-v03/semantic-mixed/shapes.pt output/native-v03/timing-validation/256x256/1-1/take.mp4 --device cpu

This cylinder travels right with a smooth start and pauses on frames
12 through 19. Try the same command with held-roll/take.mp4. Use one
fully visible subject crossing horizontally with a fixed camera.
The result reports direction, easing and the estimated pause. A null
timing means insufficient evidence. A null pause inside a timing result
means the fit favours uninterrupted travel.
The estimator checks floor stability before fitting. A moving camera,
a cut or a floor without enough visible detail can prevent a fit.

## Verify the kit

    python native_v03/verify_kit.py --tests --replay smoke

This checks file digests, runs the CPU regression suites and writes a new
graded take with two camera cuts, a depth file and an observation video in
smoke. Use a fresh destination on each run. Omit both options for a quick
checksum check. The v0.2 and v0.3 full registry comparisons skip outside a source checkout.
The kit includes the derived palette and mood snapshot.

## Choose individual weights and inspect visibility

    python native_v03/direct.py output/native-v03/edges2/geometry.pt take.mp4 "A small red sphere passes behind a large cyan cube and a large yellow cylinder." --response output/native-v03/appearance/response.pt --quality studio --device cpu
    python native_v03/observe.py output/native-v03/observer-chroma/observer.pt take.mp4 red review --fixed-pass --device cpu

The first command writes a 32-frame silent video and a JSON scene plan. The second reads
the video alone and writes review/masks.mp4 and review/visibility.json. White highlights
the measured mask. The amber marker estimates the straight path even behind a blocker.
Use fresh output names. Omit both CPU options for automatic device selection.

## What to review

- output/native-v03/grade-hold/256x256.mp4 shows neutral, noir and
  reconstructed analysis frames. When you know the exact native grade,
  supply it to the observer. The review keeps the original footage on the left.
  Omit --grade when the preset is unknown. To try the noir example, run

      python native_v03/observe.py output/native-v03/observer-sphere-plus/observer.pt output/native-v03/grade-hold/256x256-0-noir.mp4 cyan restored --tracking-pass --infer-easing --grade noir --verifier output/native-v03/observer-hard-pilot/observer.pt --device cpu

- output/native-v03/palette-final/256x256.mp4 compares masks for similar
  colours. The four panels show input, an incorrect query with the original
  observer, the same query after training with similar colours, and the
  original mask for the selected colour. To check a cyan sphere passing
  behind a teal cylinder, run the following command. Repeat with teal and
  a new output folder to see a rejected query.

      python native_v03/observe.py output/native-v03/observer-sphere-plus/observer.pt output/native-v03/palette-final/256x256-1.mp4 cyan checked --tracking-pass --verifier output/native-v03/observer-hard-pilot/observer.pt --device cpu

- output/native-v03/posed-256x256/review.mp4 compares sideways camera
  travel, panning, dolly motion and alignment. Both objects stay still.
  In output/native-v03/truck-test/256x256.mp4 compare the original frame,
  colour mask and sphere mask. The amber cross estimates the hidden centre.
  To replay the first shot from the archive root, run

      python native_v03/observe.py output/native-v03/observer-sphere-plus/observer.pt output/native-v03/truck-test/256x256-0.mp4 red sideways --tracking-pass --infer-easing --device cpu

- output/native-v03/impact-final-256x256/sizes.mp4 shows all six ordered
  pairs of different sizes. Try "A small red ball collides with a large cyan
  sphere with a tracking camera" and switch the sizes to see how the paths change.
- For the newer opaque material model use --response
  output/native-v03/relight-632-components/response.pt in place of the original
  response path. See output/native-v03/relight-test-88139/review.mp4 for the
  shader reference, RGB training, component training and their two errors
  amplified 64 times. The differences at display brightness are small.
- output/native-v03/shadow-final-256/comparison.mp4 shows floor shadows,
  then shadows between objects, then the darkening amplified four times
  from left to right. Add --object-shadows to the studio command above to
  try this on a crossing. It takes extra rendering time.
- output/native-v03/composition/comparison.mp4 shows ordered crossings.
- output/native-v03/looks-dev/grades.mp4 compares neutral, full-strength and
  adapted colour grades. End a prompt with "in a dreamy mood" to try one.
- output/native-v03/cuts-256/cuts.mp4 shows six sequences with two camera
  changes each. Try "A red ball bounces right then cut to a tracking camera
  at frame 12 then cut to a fixed camera at frame 24".
- output/native-v03/ease-256/paths.mp4 shows varying speeds through occlusion.
  Run this from the extracted root to recover the first eased path.

      python native_v03/observe.py output/native-v03/observer-chroma/observer.pt output/native-v03/ease-256/0-1.mp4 green timing --fixed-pass --infer-easing --device cpu

- output/native-v03/rebound-256/retakes.mp4 compares three rebound heights.
  The top row uses the direct solver and the bottom row uses the learned controller.
  Try "A medium red ball bounces right with a 35 percent rebound" as the shot
  description. Add --controller output/native-v03/rebound-timing/controller.pt
  to use the optional learned controller.
- output/native-v03/light-test2/review.mp4 compares a fixed light, a sweeping
  light and camera range. Add --buffers to direct.py to export raw range and IDs.
- output/native-v03/registry-edit/paired.mp4 shows eight single-colour edits.
- output/native-v03/res-large-b/crossing.mp4 shows a three-object 832 × 480 shot.
  Use --resolution 832x480 for a wide take. The observer accepts all three native sizes.
- output/native-v03/track-d/256x256.mp4 compares the original video, chroma mask,
  first sphere mask and varied sphere mask on tracking-camera shots. For the
  included wide blue sphere clip, run the following command from the extracted root.

      python native_v03/observe.py output/native-v03/observer-sphere-plus/observer.pt output/native-v03/track-d/832x480-3.mp4 blue followed --tracking-pass --device cpu

- output/native-v03/visibility-repeated/review.mp4 shows the original shot, two learned
  masks and the fixed-camera motion filter from left to right.
- output/native-v03/grain-studio/rolling.png compares rolling with sliding in a
  tracking shot. Render the rolling take with learned wood from the kit root.

      python native_v03/direct.py output/native-v03/edges2/geometry.pt roll.mp4 "a large orange wooden ball rolls right with a tracking camera" --quality studio --texture output/native-v03/wood-uniform/texture.pt --device cpu

- Measure the rotation of a small wooden sphere from the included tracking
  video. Expect clockwise motion and implied travel near +3 world units.

      python native_v03/spin.py output/native-v03/spin-hold/256x256-0.mp4 small

- output/native-v03/reflection-final/256x256.mp4 compares sharp, reference
  and learned rough metal, followed by 32× absolute error. Try a new take.

      python native_v03/direct.py output/native-v03/edges2/geometry.pt metal.mp4 "a large yellow metal sphere stands still with an orbit camera" --quality studio --reflection output/native-v03/frost-informed/reflection.pt --roughness 0.18 --device cpu

- output/native-v03/finish-edit/256x256.mp4 shows a one-word finish edit
  from polished to satin to rough. Keep --reflection and omit --roughness
  to specify each finish in the prompt, for example “a polished red metal
  ball collides with a rough blue metal ball”.
- output/native-v03/timing-replay/timings.mp4 shows the same pair making
  contact on frames 13, 17 and 25. Try “a medium red ball collides with
  a large cyan sphere at frame 20”.
- For one small satin metal sphere, try the experimental material observer.
  This example follows a yellow sphere behind an orange cylinder. Open
  metal-review/masks.mp4 to check the detection and the estimated track.

      python native_v03/observe.py output/native-v03/observer-finishes/observer.pt output/native-v03/finish-cues-hold/256x256/41/take.mp4 yellow metal-review --tracking-pass --verifier output/native-v03/observer-foils/observer.pt --median-evidence --device cpu

- native_v03/README.md covers training, measurements and limitations. Commands there
  use native_v03 as the working directory. Earlier research stages may require
  regenerating their intermediate checkpoints.
- REVISION.txt identifies the source revision. SHA256SUMS lists file digests to check
  for accidental changes. The list does not establish who published the archive.

The renderer uses fitted geometry and learned opaque shading. Scripted motion, camera
planning and a restricted grammar determine what happens. This is a synthetic research
prototype with no general language or photoreal generation capability.

## Reflect a moving subject

    python native_v03/take.py "A red wooden sphere rolls in front of a large white metal cylinder" mirror-take --object-reflections --buffers --resolution 832x480

Use plain metal with an opaque companion. Named rough finishes and glass
are unsupported here. The buffer labels identify the visible metal surface
even where its reflection shows the ball.

## Track a sphere around reflective metal

    python native_v03/observe.py output/native-v03/observer-sphere-plus/observer.pt output/native-v03/guard-cli/take.mp4 green tracked-green --tracking-pass --reflector-guard --verifier output/native-v03/observer-foils/observer.pt --median-evidence --device cpu

For a new shot use take.py with both --object-reflections and --buffers.
Keep take.reflectors.npz alongside the original video. The optional guard
excludes visible non-spherical metal from sphere estimates. It uses renderer
information, so omit the flag for an independent RGB comparison. It cannot
remove reflections inside a metal sphere. Check the masks video before
relying on a colour decision, especially under backlighting.

## Move a light and inspect a backlit crossing

    python native_v03/take.py "A large orange wooden sphere stands still under light moving from front to back" overhead --resolution 832x480
    python native_v03/observe.py output/native-v03/observer-combined/observer.pt output/native-v03/return-hold/256x256/green-wood.mp4 green crossing --tracking-pass --reflector-guard --device cpu

The second example uses a known green cue. Inspect the white mask as
the ball reappears. Use the reflector guard when available. Even the
combined observer can confidently track a ball visible only in a mirror.

## Roll around an obstacle

    python native_v03/take.py "A medium orange wooden ball rolls clockwise around a large white metal cylinder" circle --object-reflections --motion-blur --buffers --resolution 832x480

Try counterclockwise or add "with a tracking camera". Rotation continues
through the turn, so the wood grain can differ when the ball returns
to its starting position. Compare the sharp and blurred versions side by
side in output/native-v03/shutter-v1/256x256/pairs.mp4.

## Focus a shot

    python native_v03/take.py "A medium orange wooden ball stands in front of a large green wooden cube" rack --focus first-to-second --aperture 0.16 --buffers --resolution 512x288

The orange ball starts sharp. Focus shifts to the cube over the shot.
For moving subjects, --focus first keeps the first named object in focus
even as another object passes in front of it. Omit --focus and --aperture
for the original pinhole view. Lens sampling adds substantial render time,
especially on CPU.

Add --lens-preview to a focused take for faster framing checks.
Omit that flag for full aperture sampling.

## Ground an opaque object

    python native_v03/take.py "A large orange wooden cube moves left under light moving from left to right" contact --ambient --buffers

Compare the soft shading near the floor with the moving direct shadow.
The included ambient-final/256x256/pairs.mp4 amplifies the difference
on the right. Glass shots do not support this option.

## Choose a studio floor

    python native_v03/take.py "A green ball rolls behind a large white metal cylinder with a tracking camera" tracking --floor oak --ambient --object-reflections --resolution 512x288 --buffers

Try stone or slate in place of oak. Omit --floor for the original grid.
The grain stays anchored as the camera moves. The metal can reflect
the ball. Its environment lighting still uses the original studio.
Use opaque subjects for --ambient and --object-reflections. To see
the floor through one glass object, omit both switches.

    python native_v03/take.py "A large white glass sphere moves right" crystal --motion-blur --floor oak --resolution 512x288 --buffers

Compare the original grid (left) with textured floors (right) in
floors-atlas/256x256/pairs.mp4 and glass-floor/256x256/pairs.mp4.
The depth and identity buffers record the front of the glass.

## Watch the grain rotate on contact

    python native_v03/take.py "A large yellow wooden sphere collides with a small white wooden ball at frame 22" impact --spin --motion-blur --resolution 832x480 --buffers

In output/native-v03/spin-hold-shutter/832x480/pairs.mp4 the original
shot is on the left and the spinning take is on the right. Watch how
the wood grain turns after a bounce and continues turning through a
collision. Omit --spin for the original sliding solver.

## Soften camera motion at impact

    python native_v03/take.py "A medium orange wooden sphere bounces right with a 72 percent rebound with a smooth tracking camera" follow --spin --motion-blur --floor oak --buffers --resolution 512x288

The camera anticipates the bounce, letting the ball move slightly away
from centre. For tighter centring, change “smooth tracking” to “tracking”.
Compare both views in output/native-v03/steady/512x288/pairs.mp4.

## Identify visible shapes from the video

    python native_v03/inspect_shapes.py output/native-v03/semantic-stage/shapes.pt output/native-v03/semantic-hold/256x256/8/take.mp4 shapes

Open shapes/shapes.mp4 to compare the red wooden ball and cube with
the predicted shapes. Turquoise marks spheres, orange marks cubes,
pink marks cylinders and violet marks cones. Dark blue is background.
The colours show shape classes regardless of the paint or material.
The original labels are in shapes/shapes.npz. The JSON file lists
the palette and pixel totals per frame. Objects of the same shape
share a label, so the totals cannot tell you how many there are.

To reduce label changes across adjacent frames, try this edited shot.

    python native_v03/inspect_shapes.py output/native-v03/semantic-stage/shapes.pt output/native-v03/temporal-held/256x256/8/take.mp4 steady-labels --temporal --cut 14

Frame 14 starts the tracking view. Repeat --cut for each new view.
Omit --cut for a continuous shot. This option revises the type of
visible shapes and preserves each frame's foreground mask.

## Compare two lighting checkpoints offline

Open output/native-v03/ab-review/panel/review.html in a browser that
supports WebP. Share only that HTML file with reviewers. Each pair
plays in lockstep. Pause and drag the frame slider to inspect contact
and occlusion. Rate each side on a five-point scale. Save scores after
all six shots, before closing the tab. No scores are uploaded.

Keep private.json separate until all ratings are recorded. From the
extracted root, substitute the path to your downloaded score file.

    python native_v03/blind_review.py score output/native-v03/ab-review/panel/private.json scores.json

This reports per-shot and mean ratings for each checkpoint along with
render time and retries. File names and cost data are hidden in the
review. The two native versions look very similar. Ties are valid.

## Try the compact material fit

    python native_v03/take.py "A large white metal cone stands still with a dolly in camera" cone --compact-response --resolution 512x288 --buffers

This optional checkpoint closely reproduces the synthetic shader for
rubber, plastic and sharp metal. It leaves wood, rough metal and glass
on their existing paths. See output/native-v03/compact-light/review.mp4
for the analytic target, default model, compact fit and two error views.

## Make the sides of a cube visible

    python native_v03/take.py "A large violet plastic cube moves right under light moving from right to left with a three-quarter left camera" product --buffers

Swap left for right to position the camera on the other side.
The subject follows the same path. Try a cut to the other view
at frame 16. See output/native-v03/quarter/256x256/pairs.mp4
for front and angled views of the same four shots.

## Light reflective surfaces

    python native_v03/take.py "A large orange metal cylinder stands still with an orbit camera" strip --environment softbox --compact-response --resolution 512x288
    python native_v03/take.py "A small red wooden sphere passes behind a large white glass cylinder" evening --environment sunset --floor slate --buffers

Try overcast for broad, cool reflections. Studio is the default. These
options affect reflections on plastic, glass and metal. The key
light, background and floor stay fixed.
See output/native-v03/env-balanced/256x256/pairs.mp4 for four comparisons.

## Adjust the spread of reflections

    python native_v03/take.py "A large satin blue metal cylinder stands still with an orbit camera" satin --environment softbox --resolution 512x288

Try polished or rough in place of satin. The kit automatically selects
the rough reflection weights for the requested environment. Nearby
object reflections still require sharp metal. See the three-way
comparison in output/native-v03/maps-held/256x256/comparison.mp4.
The order is dense reference, basic network and selected network.

## Preserve dark metal detail at sunset

    python native_v03/take.py "A medium polished orange metal cube moves left with a three-quarter right camera" warm --environment sunset-fill --buffers

Use sunset-fill to lift dark reflections and soften strong highlights.
Use sunset for deeper shadows. This affects reflective materials only.
See output/native-v03/fill-final/256x256/pairs.mp4 for matched examples.

## Describe the floor and reflections in the prompt

    python native_v03/take.py "A large polished orange metal cube moves left with a smooth stop on an oak floor with filled sunset reflections under light moving from front to back with a three-quarter right camera" warm-cube --buffers
    python native_v03/take.py "A small green plastic ball rolls behind a large white glass cylinder on a slate floor with softbox reflections with a tracking camera then cut to a fixed camera at frame 20 in a dreamy mood" reveal --buffers

Put the floor after the motion, then the reflections, key and camera.
Use oak, slate or stone. Choose studio, softbox, overcast, sunset or
filled sunset reflections. You can still use --floor or --environment.
Conflicting directions stop before rendering. The four-shot preview
is in output/native-v03/stage-verified/256x256/shots.mp4.

## Inspect glass and reflective metal

    python native_v03/inspect_shapes.py output/native-v03/semantic-mixed/shapes.pt output/native-v03/mixed-validation/256x256/glass-2/take.mp4 glass-labels --temporal

Use semantic-mixed for glass or unfamiliar reflections. For familiar
opaque shots, keep semantic-stage available. The new model learns
the first surface hit by the camera. A green ball seen through a glass
cube should be labelled as cube where it is behind the glass. See
output/native-v03/mixed-validation/256x256/compare.mp4 for the input,
reference, earlier observer and new observer in that order.

## Check metal shape labels at several scales

    python native_v03/inspect_shapes.py output/native-v03/semantic-mixed/shapes.pt output/native-v03/scale-validation/256x256/metal-5/take.mp4 metal-labels --temporal --multiscale

This optional second pass improves the metal suite at all three sizes.
It costs about four times as much inference as --temporal alone and
can reduce accuracy on glass and other materials. The foreground mask
is unchanged. For comparisons see output/native-v03/scale-validation/256x256/compare.mp4.

## Review subject visibility offline

Open output/native-v03/return-validation/visibility.html in your browser.
Select Errors, then use the two hidden intervals to review the sphere
as it returns behind each blocker. To rebuild from the included example
or your own buffered take, keep its MP4, JSON and NPZ files together.

    python native_v03/review_take.py output/native-v03/semantic-mixed/shapes.pt output/native-v03/return-validation/512x288/12/take.mp4 visibility.html --device cpu

Choose a new HTML filename each time. The reference tracks come from
the renderer. The observer only receives decoded frames and cut times.

## Direct focus in the prompt

    python native_v03/take.py "A large orange wooden ball stands in front of a large green wooden cube shifting focus from the first to the second subject from frame 12 to 21" focus-pull --lens-preview

Use "focusing on the first subject" to stay with the ball. First,
second and third refer to the order of subjects in the prompt.
Give the focus direction after camera cuts and before mood or grading.
Omit the frame interval to shift over the whole take. Remove
--lens-preview to use the full lens sampler. View both timings side
by side in output/native-v03/focus-clock/256x256/compare.mp4.

## Time a light sweep

    python native_v03/take.py "A large yellow rubber sphere stands still under light moving from front to back from frame 10 to 23" backlight

Use opposing directions on the front/back or left/right axis. The
light holds at its opening direction until frame 10 and reaches its
final direction on frame 23. Place the timing before any camera cue.
Omit the frame range for a full-shot sweep.

## Inspect surface motion

    python native_v03/motion_vectors.py output/native-v03/return-validation/512x288/12/take.mp4 vectors

For your own clips, render with --buffers and keep the MP4, JSON
and NPZ together. Open vectors/motion.mp4. Mint lines end at the
predicted position next frame. Pink marks rejected points. A gold
stripe marks the frame before a cut. The last frame is unmarked.
Use motion.npz for analysis and always apply the valid mask.
The motion comes from the scene and range buffers. Glass and metal
can show reflections that move differently from the surface.

See output/native-v03/vector-validation/transitions.mp4 for all eight
scenes with the decoded video beside the overlay.
