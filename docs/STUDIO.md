# 3D studio

Select **3D studio** in Video AI or send `engine: "photoreal"` to the Python preview endpoint. The studio consumes the shared registry-bound plan. It runs on the existing CPU renderer and requires no network model or GPU. It is an early rendering backend for a limited set of objects.

Try these briefs.

* “A red ball hits a blue ball with an impact sound. Fixed camera.”
* “A matte red ball passes behind a polished blue cube. Light from the right.”
* “A metallic green cube. Roughness 0.42. Warm light from the left.”
* “A red ball bounces twice to the right. Fixed camera.”

The preview's `studio` field identifies `analytic-studio.v1`, per-actor surface choices, key light, warmth, roughness and metalness. Named colors become surface albedos. The lit pixels change across each object. Use a solid frame for literal uniform RGB.

The camera uses orthographic projection. View rays intersect analytic spheres and rotated boxes. Lighting uses a GGX specular term, diffuse fill and reflected studio panels. The floor uses a seeded gradient, softened projected shadows and approximate color bleed. Bounce height affects contact shadows. This is direct lighting with approximations for the environment, not a general path tracer. Tracking centers the lead actor. Another subject can leave the frame.

Unsupported scenery and geometry use the existing enhanced renderer with an explicit warning. Generated geometry, materials and identity are limited. A passing collision report verifies two colored shapes, the transfer of motion and requested timing. It cannot certify photographic realism.

Run `python -m pytest tests/test_studio.py` with FFmpeg and ffprobe installed. The tests exercise stable geometry, lighting direction, named surface colors, numeric controls, fallback and measured motion after encoding.
