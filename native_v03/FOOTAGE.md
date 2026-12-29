# Private footage pilot

Start with three independent shoots of a plain tabletop and a single
coloured ball rolling behind a box. Use a different room or background
for each shoot. Include both directions, a pause behind the box, and
negative controls where the ball stays hidden. Keep the camera fixed for
one take and move it laterally for another. Leave at least one second of
unobstructed motion before and after each pass. Aim for 4–6 seconds per
clip, 24 or 30 fps, at least 832×480, steady exposure and no audio.
Avoid people, identifying information, logos and screens.

Keep source files and signed or recorded permissions outside the repository.
Record the source, owner and scope of allowed use, including model training,
with any restrictions. Have a human reviewer check the evidence before
setting training_approved to true. Use one shoot ID for all crops, retakes
and edits from the same session. Reserve a separate, untouched shoot for
the final test. Annotate visible frame ranges and shape labels independently
of model predictions. Do not use the final test to tune thresholds.

Make a private manifest.json containing a list with one entry per clip.
This incomplete example deliberately fails validation.

```json
[
  {
    "clip": "shoot-a/pass-01.mp4",
    "clip_sha256": "",
    "shoot": "shoot-a",
    "split": "train",
    "source": "",
    "owner": "",
    "reviewer": "",
    "training_approved": false,
    "evidence": "permissions/shoot-a.pdf",
    "evidence_sha256": ""
  }
]
```

Use lowercase SHA-256 digests of the reviewed files. Paths are relative to
the inventory directory. Include train, validation and test shoots. Run
`python footage.py /private/path/manifest.json` from native_v03. Success
prints grouped clip metadata, with no copies, uploads or training.
The check verifies explicit approval fields, hashes, decode length,
exact duplicate files and shoot separation. It cannot authenticate a
permission, identify mislabeled shoots or detect re-encoded duplicates.
No real-footage training loader is enabled.
