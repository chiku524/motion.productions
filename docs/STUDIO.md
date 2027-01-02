# 3D studio

Select **3D studio** in Video AI or send `engine: "photoreal"` to the Python preview endpoint. The studio consumes the shared registry-bound plan. It runs on the existing CPU renderer and requires no network model or GPU. It is an early rendering backend for a limited set of objects.

Try these briefs.

* “A red ball hits a blue ball with an impact sound. Fixed camera.”
* “A matte red ball passes behind a polished blue cube. Light from the right.”
* “A metallic green cube. Roughness 0.42. Warm light from the left.”
* “A red cube moves right. Light from the left. Fixed camera.” The [box lighting check](OUTPUT_VERIFICATION.md#light-direction-on-a-box) compares the two visible faces after encoding.
* “A red ball orbits a mirror white ball once clockwise. Fixed camera.”
* “A red cube orbits a mirror white ball once clockwise. Fixed camera.”
* “A red ball passes in front of a mirror white cube. Fixed camera.”
* “A red ball bounces twice to the right. Fixed camera.”

The preview's `studio` field identifies `analytic-studio.v1`, per-actor surface choices, key light, warmth, roughness and metalness. Named colors become surface albedos. The lit pixels change across each object. Use a solid frame for literal uniform RGB.

The camera uses orthographic projection. View rays intersect analytic spheres and rotated boxes. Lighting uses a GGX specular term, diffuse fill and reflected studio panels. The floor uses a seeded gradient, softened projected shadows and approximate color bleed. Bounce height affects contact shadows. Tracking centers the lead actor. Another subject can leave the frame.

## Daylight ocean

Try “Ocean waves. Fixed camera.” or “The sea.” A semantic or interpretation alias bound to the ocean setting also works. The studio preview shows `studio.ocean`. The procedural and studio engines share the same CPU surface for blended shots with a static camera, no text and up to two supported foreground shapes or a [straight collision chain of three to six balls](COMPOSITION.md#longer-chains-and-named-participants).

The renderer projects rays onto a plane 1.6 metres below the eye. Twelve seeded wave components evolve at speeds determined by their wavelengths using deep-water gravity-wave dispersion. Their slopes control a Fresnel approximation and the broken reflection of the sun. Short waves fade toward the horizon. The [decoded water check](OUTPUT_VERIFICATION.md#daylight-ocean) measures the sky and the moving surface separately.

This is a daylight setting with a flat geometric horizon. The shading approximates wave slopes without displacing the mesh. It has no breaking foam, shoreline, underwater view, object buoyancy or reflected foreground geometry. More complex scenes remain on the existing scene path.

### Ocean foreground

Try “A matte red ball moves up in the ocean. Diameter 22% of frame width. Light from the right. Fixed camera.” A single ball or cube can move across the horizon or remain stationary. Both engines resolve registry colors and setting aliases. In the studio, the ocean image is converted to linear light before blending the silhouette. Diffuse fill on the underside approximates reflected daylight. The studio omits the floor and its projected shadow.

The subject appears in front of the waves. It does not displace water, cast reflections into it or sink below its surface. A neutral floor is unavailable for measuring light color or shadow softness. The [decoded check](OUTPUT_VERIFICATION.md#water-behind-a-subject) separates subject motion from changes in the water.

### Two subjects over water

Try “A glossy red ball moves up, then at 0.75 seconds a matte green cube moves down in the ocean. Light from the right. Fixed camera.” Both actors share the daylight setting. You can also use simultaneous moves, paired percentage paths, relative placement, following or a non-mirror orbit.

The [paired water check](OUTPUT_VERIFICATION.md#water-behind-two-subjects) needs enough open sky and water around both subjects. Large objects can obscure them. Movement and lighting are evaluated separately from the waves. The subjects remain in front of the surface without wakes or water contact.

For a straight transfer between three to six balls, the studio uses the same daylight surface and analytic sphere shading. The balls travel across the foreground without splashes or reflections in the water. Other groups of three or more objects remain outside this ocean mode.

## Starfield

Try “A glossy yellow ball moves down in space. Diameter 26% of frame width. Light from the right. Fixed camera.” The plan can also resolve a named color and a semantic or interpretation alias for space. A supported studio preview shows `studio.starfield` set to true. For straight vertical moves, the planner uses the output aspect ratio and requested size to keep the silhouette inside the frame. It warns when there is less than 30% of frame height available for travel.

The studio converts the seeded sky to linear radiance and caches the most recent view. Objects occlude the lights. The backdrop replaces the floor and projected shadows. The material still reflects studio panels. Stars do not illuminate the objects or appear in their reflections. Without a neutral floor, the verifier marks light color and shadow softness unsupported. It can still measure key direction and finish.

### Camera pans in space

Try “A red ball orbits a green cube once clockwise in space. Camera pans right.” The studio and procedural renderer share the horizontal pan. The camera moves 14% of frame width over the shot. Each view projects the same seeded lights at the new camera position. World-space actions shift with the sky. Explicit percentage paths stay at their requested screen coordinates. A sky-only pan also works. The studio recomputes the view on the CPU for each camera position.

The [decoded pan check](OUTPUT_VERIFICATION.md#starfield-pans) measures apparent translation. The sky has a single depth and no parallax, and a pan does not rotate the studio lights. A camera pan and a fixed camera in the same brief conflict.

### Tracking a subject in space

Try “A red cube moves left in space. Follow the cube.” or “A glossy red ball moves right in space. Tracking camera.” For a single move left, right, up or down the camera follows the sampled subject position. The sphere or box stays centered as the field of stars crosses the frame. The procedural renderer uses the same subject motion to determine camera smear. Both engines support registry colors and setting aliases.

The [tracking check](OUTPUT_VERIFICATION.md#horizontal-camera-tracking) requires both subject centering and independent camera travel. Use a single camera instruction. For [vertical tracking](OUTPUT_VERIFICATION.md#vertical-camera-tracking), try “A red ball moves up in space. Follow the ball.” Switching subjects, diagonal tracking and tracking along a percentage path remain unsupported.

## Rain and snow

> A glossy red cube moves right in the snow. Warm light from the right. Fixed camera.

A studio shot with supported geometry can use rain or snow directly or through a semantic or interpretation alias. Look for `studio.weather` in the preview. The planner omits automatically generated scenery such as clouds for these shots. An explicitly requested unsupported actor such as a tree still triggers the procedural fallback.

Seeded streaks or drifting flakes occupy a single plane behind the subjects. The studio composites them in linear light before shading the visible object surfaces and applying the display transform. Opaque subjects therefore block the precipitation. This is a studio effect. It does not simulate wet materials, splashes, accumulation, particle reflections or a three-dimensional outdoor environment. See [decoded weather checks](OUTPUT_VERIFICATION.md#weather-settings).

## Ball diameter

> A red ball moves right. Diameter 20% of frame width. Fixed camera.

For a single ball, including [timed bounces](COMPOSITION.md#fixed-diameter-during-a-bounce), set a diameter from 10% to 26% of frame width. At 1280×720 a 20% request sets the sphere radius to 128 pixels. The planner records the fraction as a geometry binding and holds the scale constant. The procedural renderer uses the same width and disables random radius variation for that ball. The studio uses the radius for shading and shadow projection. During a bounce the shadow follows the adjusted contact plane. Pick a saturated color or registry alias for [decoded size verification](OUTPUT_VERIFICATION.md#measuring-ball-diameter). Keep the ball in frame throughout its route.

## Sizing two subjects

`A red ball left of a blue cube with centers 40% apart. Diameter 20% of frame width. Width 16% of frame width. Fixed camera.`

For a static horizontal arrangement or a single horizontal following action with one ball and one box, give both dimensions in either order. Each can span 10% to 26% of frame width. Diameter binds to the ball and width to the box by subject ID. The studio compensates for box rotation even when the box appears second. Both engines preserve the requested center spacing. Leave at least 3% of frame width between edges so the silhouettes stay distinct. If the sizes would bring the edges too close, the planner warns and applies neither override.

Try `A red cube follows a blue ball to the left with centers 30% apart. Width 26% of frame width. Diameter 10% of frame width. Fixed camera.` Both centers travel together. The outermost center stays at least 14% of frame width from the edge, increasing to 15% for the largest size. The default following distance of 22% can be too small for a large pair. Give a larger center spacing in this case.

### Vertical pair dimensions

Try “A red ball follows a green cube up with centers 40% apart. Diameter 12% of frame width. Width 18% of frame width. Fixed camera.” You can also use “down”, “above” or “below”. Both sizes use frame width. Vertical center spacing uses frame height.

The planner reserves 3% of frame height between silhouettes and 1.5% at the top and bottom. It accounts for the pitched cube by allowing 2% extra height relative to its projected width. It checks the wider of the configured aspect ratio and 16:9 so the shot also fits a standard studio upgrade and local feedback replay. A tall frame may therefore have unused space. If either size would violate these limits the planner warns and leaves both sizes at their defaults.

Other moving pairs and pairs of the same shape still use default sizes. See [decoded measurements](OUTPUT_VERIFICATION.md#two-subject-dimensions).

## Projected box width

> A blue cube moves right. Width 20% of frame width. Fixed camera.

For one non-bouncing cube or box, specify the horizontal span of its full silhouette from 10% to 26% of the frame width. Use one size request per shot. The geometry binding records the requested fraction. The procedural renderer uses half that fraction as the horizontal radius. In the studio a rotated cube shows more than one face, so the planner divides this radius by the sum of the absolute horizontal projections of the cube’s three axes. Both renderers therefore target a 256-pixel span in a 1280-pixel frame at 20%. [Decoded verification](OUTPUT_VERIFICATION.md#measuring-box-width) checks the visible result. The height follows the geometry and camera angle.

## Lighting two subjects

Try “A blue cube follows a red ball to the right with centers 40% apart. Warm light from the left. Fixed camera.” The studio uses a shared key light. For placement, following, independent moves, paths and non-mirror orbits the [decoded checks](OUTPUT_VERIFICATION.md#lighting-on-two-subjects) measure direction on each shape and cast on the surrounding scenery. For [paired shadows](OUTPUT_VERIFICATION.md#paired-shadows), try “A blue cube follows a red ball to the right with centers 40% apart. Cool hard light from the left. Fixed camera.” Change hard to soft to broaden both shadows. Keep enough space beside each subject to measure the floor.

Try “A glossy red ball moves right while a matte blue ball moves left. Warm hard light from the left. Fixed camera.” For a timed handoff, try “A matte red ball moves from (20%, 25%) to (80%, 25%), then at 0.75 seconds a glossy blue ball moves from (80%, 70%) to (20%, 70%). Cool soft light from the right. Fixed camera.” During an orbit one subject can briefly obscure the other’s floor sample. The [shadow check](OUTPUT_VERIFICATION.md#partial-shadow-visibility) still needs direct evidence from both subjects in at least 80% of every window.

Try “A red cube orbits a blue ball twice clockwise with a radius of 27%. Warm hard light from the left. Fixed camera.” In non-mirror two-object studio orbits, requesting hard or soft light can reduce both default subject sizes to leave room for the shadows. The planner preserves the center path and radius, accounting for the projected height of a tilted cube on a 16:9 frame. Very wide frames, large orbits and small output sizes can still leave too little measurable floor.

## Finishes on two subjects

Try “A glossy Bright Ember ball follows a matte blue ball with centers 40% apart. Warm light from the right. Fixed camera.” Bind Bright Ember to RGB (240, 48, 18) or substitute a known color. Put the finish immediately before the color of each sphere or box. A finish word inside a resolved color name such as Matte Ember stays part of the name.

The [decoded finish checks](OUTPUT_VERIFICATION.md#finishes-in-pairs) evaluate each requested subject independently. Try “A matte red cube left of a glossy blue cube. Light from the right. Fixed camera.”

For nonmetal boxes the studio adds a nearby rectangular light to the reflected environment. Each reflected ray intersects a plane three object radii toward the camera. A tilted luminous strip produces a highlight across the broad face. Increasing roughness spreads and dims it. The light follows the box in local coordinates, an approximation for product shots. Its reflection does not establish the position of a shared light in world space. See [box finish verification](OUTPUT_VERIFICATION.md#box-finish).

Try “A glossy red ball orbits a matte blue ball twice clockwise with a radius of 27%. Fixed camera.” The [orbit finish checks](OUTPUT_VERIFICATION.md#orbit-finishes) follow the moving sphere and its center separately. Replace “matte blue ball” with “mirror white ball” to check the outer sphere's finish together with the moving reflection.

## Shadow softness

Try “A Bright Ember cube moves right. Hard warm light from the left. Fixed camera.” Swap “Hard” for “Soft” to broaden the shadow and the specular highlight. The color and softness words can appear in either order. The preview records `lightSize` as 0.15 for hard light or 0.54 for soft light. The [independent shadow check](OUTPUT_VERIFICATION.md#hard-and-soft-studio-shadows) measures the encoded floor shadow.

## Light color

Use “Warm light from the left” or “Cool lighting from the right” to control the key and surrounding studio tint. The preview reports warmth as +1 for warm and −1 for cool. The renderer excludes bound color and sound names when interpreting these words, so a color named Warm Ember leaves the lighting choice open. A single saturated ball or cube supports [separate measurements of direction and cast](OUTPUT_VERIFICATION.md#warm-and-cool-studio-lighting).

## Reflections on spheres and boxes

Use `mirror white ball` or `mirror white cube` for a neutral reflective surface. Other registry colors tint the reflection. In scenes with multiple objects, the preview lists the IDs of spheres and boxes with roughness below 0.28 under `studio.reflectors`. On these surfaces, the renderer traces a reflected ray from each visible point and uses the nearest sphere or box it hits. The reflection follows that object's position and color. Increasing roughness attenuates fine reflections. At 0.28 and above only the studio environment contributes to reflections.

Reflected rays use the same three rotated box axes as the primary view. The last entry plane determines which face receives light. Tests cover rays parallel to a face, corners beyond the inscribed sphere and the nearest hit in either object order.

On a flat face, rays can share a direction while originating at different points. The renderer recovers each point's depth from the primary box intersection. The tilted face catches the [passing ball](OUTPUT_VERIFICATION.md#mirror-box-pass) for only part of its journey.

This is one specular bounce with approximate diffuse lighting on the reflected object. Relative depth comes from the scene layers. Bevel shading on secondary hits, shadows in reflections and recursive reflections remain outside this model.

In the two-second mirror example at 720p, the decoded central sphere contained a red reflection in all 48 frames. The measured reflection moved right, down, left and up at successive quarter turns. Its centroid covered 0.989 clockwise turns in a controlled crop. The [independent reflection check](OUTPUT_VERIFICATION.md#mirror-orbits) also located the neutral disk and detected the aligned reflection in all 48 frames without a supplied crop.

Unsupported scenery and geometry use the existing enhanced renderer with an explicit warning. Generated geometry, materials and identity are limited. A passing collision report verifies two colored shapes, the transfer of motion and requested timing. It cannot certify photographic realism.

Run `python -m pytest tests/test_studio.py` with FFmpeg and ffprobe installed. The tests exercise stable geometry, lighting direction, named surface colors, numeric controls, fallback and measured motion after encoding.
