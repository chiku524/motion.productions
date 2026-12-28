"""Build a reproducible, local-only native research archive from a committed revision."""

import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import zipfile


# Include inference weights and a small set of recorded comparisons. Never glob run folders.
ARTIFACTS = {
    "native_v01/native-v01.pt": "native-v01/native-v01.pt",
    "native_v02/native-v02.pt": "native-v02/native-v02.pt",
}
for name in (
    "edges2/geometry.pt",
    "semantic-pilot/shapes.pt",
    "semantic-pilot/config.json",
    "semantic-stage/shapes.pt",
    "semantic-stage/config.json",
    "shape-validation/256x256/metrics.json",
    "shape-validation/512x288/metrics.json",
    "shape-validation/832x480/metrics.json",
    "shape-validation/256x256/compare.mp4",
    "semantic-hold/256x256/8/take.mp4",
    "temporal-held/256x256/metrics.json",
    "temporal-held/512x288/metrics.json",
    "temporal-held/832x480/metrics.json",
    "temporal-held/256x256/compare.mp4",
    "temporal-held/256x256/8/take.mp4",
    "steady/layouts.json",
    "steady/256x256/results.json",
    "steady/512x288/results.json",
    "steady/832x480/results.json",
    "steady/512x288/pairs.mp4",
    "spin-bounce/256x256/metrics.json",
    "spin-bounce/512x288/metrics.json",
    "spin-bounce/832x480/metrics.json",
    "spin-collision/256x256/metrics.json",
    "spin-collision/512x288/metrics.json",
    "spin-collision/832x480/metrics.json",
    "spin-bounce-shutter/256x256/metrics.json",
    "spin-collision-shutter/256x256/metrics.json",
    "spin-bounce-shutter/256x256/matched.json",
    "spin-collision-shutter/256x256/matched.json",
    "spin-hold-shutter/512x288/metrics.json",
    "spin-hold-shutter/832x480/metrics.json",
    "spin-hold-shutter/832x480/pairs.mp4",
    "spin-samples.png",
    "floors-atlas/reference.json",
    "floors-atlas/256x256/pairs.mp4",
    "floors-atlas/256x256/metrics.json",
    "floors-atlas/512x288/metrics.json",
    "floors-atlas/832x480/metrics.json",
    "glass-floor/reference.json",
    "glass-floor/256x256/pairs.mp4",
    "glass-floor/256x256/metrics.json",
    "glass-floor/512x288/metrics.json",
    "glass-floor/832x480/metrics.json",
    "ab-review/256x256/comparison.json",
    "ab-review/512x288/comparison.json",
    "ab-review/832x480/comparison.json",
    "ab-review/panel/review.html",
    "ab-review/panel/private.json",
    "ambient-edges/ambient.pt",
    "ambient-pilot/ambient.pt",
    "ambient-edges/metrics.json",
    "ambient-edges/hold.json",
    "ambient-edges/hold-final.json",
    "ambient-edges/contact-final.json",
    "ambient-final/256x256/pairs.mp4",
    "ambient-final/256x256/metrics.json",
    "ambient-final/512x288/metrics.json",
    "ambient-final/832x480/metrics.json",
    "focus-rings/256x256/metrics.json",
    "focus-rings/512x288/metrics.json",
    "focus-rings/832x480/metrics.json",
    "focus-rings/512x288/pull-lens/take.mp4",
    "focus-rings/256x256/joint-lens/take.mp4",
    "focus-reference.json",
    "preview-hold/metrics.json",
    "circle-series/256x256/metrics.json",
    "circle-series/512x288/metrics.json",
    "circle-series/832x480/metrics.json",
    "shutter-v1/256x256/pairs.mp4",
    "shutter-v1/256x256/error.json",
    "shutter-impacts/256x256/error.json",
    "shutter-impacts/256x256/pairs.mp4",
    "mirror-hold2/256x256.mp4",
    "mirror-hold2/metrics.json",
    "guard-final/front/256x256/metrics.json",
    "guard-final/back/256x256/metrics.json",
    "guard-final/front/832x480/metrics.json",
    "guard-final/back/832x480/metrics.json",
    "guard-cli/take.mp4",
    "guard-cli/take.reflectors.npz",
    "wood-uniform/texture.pt",
    "frost-informed/reflection.pt",
    "frost-informed/held.mp4",
    "frost-informed/held.json",
    "frost-informed/test.json",
    "frost-bands/test.json",
    "reflection-final/results.json",
    "finish-edit/edits.json",
    "finish-edit/256x256.mp4",
    "reflection-final/256x256.mp4",
    "frost-informed/mixed.mp4",
    "wood-uniform/face.json",
    "wood-uniform/report.json",
    "grain-studio/256x256.mp4",
    "grain-studio/256x256.json",
    "grain-studio/512x288.json",
    "grain-studio/832x480.json",
    "grain-studio/rolling.png",
    "spin-hold/256x256-0.mp4",
    "spin-hold/results.json",
    "pass-grain-hold/results.json",
    "pass-grain-hold/512x288-1-rolls.mp4",
    "pass-grain-hold/512x288-1-passes.mp4",
    "grade-hold/grades.json",
    "grade-hold/256x256.mp4",
    "grade-hold/256x256-0-noir.mp4",
    "observer-hard-pilot/observer.pt",
    "observer-finishes/observer.pt",
    "observer-foils/observer.pt",
    "observer-floors/observer.pt",
    "observer-pairs/observer.pt",
    "shadow-cues/256x256/metrics.json",
    "shadow-cues/512x288/metrics.json",
    "shadow-cues/832x480/metrics.json",
    "shadow-cues/hold-512x288/metrics.json",
    "shadow-cues/hold-vote/summary.json",
    "shadow-cues/review/white.mp4",
    "shadow-cues/review/shots.json",
    "floor-cues/grid/256x256/metrics.json",
    "floor-cues/textured/256x256/metrics.json",
    "floor-cues/textured/256x256/comparison.mp4",
    "floor-cues/textured/512x288/metrics.json",
    "floor-cues/textured/832x480/metrics.json",
    "floor-cues/grid/832x480/metrics.json",
    "observer-spec-dev/observer.pt",
    "observer-combined/observer.pt",
    "observer-combined/absent.json",
    "depth-keys/256x256/metrics.json",
    "depth-keys/832x480/metrics.json",
    "depth-keys/256x256/wooden-front/take.mp4",
    "return-hold/256x256/metrics.json",
    "return-hold/832x480/metrics.json",
    "return-hold/256x256/green-wood.mp4",
    "return-hold/256x256/green-wood.reflectors.npz",
    "combined-regression/256x256/metrics.json",
    "combined-regression/832x480/metrics.json",
    "finish-cues/512x288/metrics.json",
    "finish-cues-hold/256x256/metrics.json",
    "finish-cues-hold/832x480/metrics.json",
    "finish-cues-hold/256x256/41/take.mp4",
    "finish-cues-hold/256x256/41/yellow/masks.mp4",
    "palette-final/256x256-1.mp4",
    "palette-final/256x256.mp4",
    "palette-final/palette.json",
    "posed-256x256/review.mp4",
    "posed-256x256/results.json",
    "posed-512x288/results.json",
    "posed-832x480/results.json",
    "truck-test/256x256.mp4",
    "truck-test/256x256-0.mp4",
    "truck-test/metrics.json",
    "truck-test144/metrics.json",
    "impact-final-256x256/sizes.mp4",
    "impact-final-256x256/sizes.json",
    "impact-final-512x288/sizes.json",
    "impact-final-832x480/sizes.json",
    "timing-replay/timings.mp4",
    "timing-256x256/sizes.json",
    "timing-512x288/sizes.json",
    "timing-832x480/sizes.json",
    "wide-square/metrics.json",
    "wide-fit/metrics.json",
    "widehold-square/metrics.json",
    "widehold-fit/metrics.json",
    "widehold-check/comparison.json",
    "wide-square/832x480-3.mp4",
    "wide-fit/832x480-3.mp4",
    "shadow-final-256/comparison.mp4",
    "shadow-final-256.json",
    "shadow-final-512.json",
    "shadow-final-832.json",
    "looks-dev/grades.mp4",
    "looks-dev/results.json",
    "looks-512/results.json",
    "looks-832/results.json",
    "cuts-256/cuts.mp4",
    "cuts-256/cuts.json",
    "cuts-512/cuts.json",
    "cuts-832/cuts.json",
    "rebound/controller.pt",
    "rebound/test-68310.json",
    "rebound-timing/controller.pt",
    "rebound-timing/test-68310.json",
    "rebound-256/retakes.mp4",
    "rebound-256/metrics.json",
    "rebound-512/metrics.json",
    "rebound-832/metrics.json",
    "ease-256/paths.mp4",
    "ease-256/0-1.mp4",
    "ease-256/results.json",
    "ease-512/results.json",
    "ease-832/results.json",
    "appearance/response.pt",
    "relight-components/response.pt",
    "relight-632-components/response.pt",
    "relight-632-components/matched/paired.json",
    "relight-632-rgb/response.pt",
    "relight-633-components/response.pt",
    "relight-633-rgb/response.pt",
    "relight-test-88139/metrics.json",
    "relight-test-88139/review.mp4",
    "relight-test-88140/metrics.json",
    "observer-chroma/observer.pt",
    "observer-context/observer.pt",
    "observer/observer.pt",
    "observer-sphere/observer.pt",
    "observer-sphere-plus/observer.pt",
    "track-d/metrics.json",
    "track-e/metrics.json",
    "track-d/256x256.mp4",
    "track-d/832x480-3.mp4",
    "composition/comparison.mp4",
    "composition/held/results.json",
    "appearance/matched/paired.mp4",
    "appearance/matched/paired.json",
    "visibility-repeated/review.mp4",
    "visibility-repeated/results.json",
    "visibility-final/results.json",
    "light-test2/review.mp4",
    "light-test2/results.json",
    "light-test1/results.json",
    "registry-edit/paired.mp4",
    "registry-edit/results.json",
    "res-b/results.json",
    "res-c/results.json",
    "res-large-b/results.json",
    "res-large-c/results.json",
    "res-large-b/crossing.mp4",
    "res-large-b/crossing.json",
):
    ARTIFACTS["output/native-v03/" + name] = "native-v03/" + name


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(output, destination):
    repo = Path(__file__).resolve().parents[1]

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo)

    revision = git("rev-parse", "HEAD").decode().strip()
    sources = git("archive", "--format=zip", revision, "native_v01", "native_v02", "native_v03")
    with zipfile.ZipFile(io.BytesIO(sources)) as source:
        files = {
            name: source.read(name)
            for name in source.namelist()
            if Path(name).suffix in {".py", ".json", ".md"} or name == "native_v03/review.html"
        }
    for name, path in ARTIFACTS.items():
        files[name] = (output / path).read_bytes()
    files["REVISION.txt"] = (revision + "\n").encode()
    files["START.md"] = files["native_v03/QUICKSTART.md"]
    files["SHA256SUMS"] = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    with zipfile.ZipFile(destination, "x") as archive:
        for name in sorted(files):
            archive.writestr(zipfile.ZipInfo(name), files[name], compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(destination) as archive:
        assert archive.testzip() is None
        for key, data in files.items():
            if archive.read(key) != data:
                raise IOError(key)
    print(revision, len(files), digest(destination.read_bytes()))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path, help="Parent of native-v01, native-v02 and native-v03")
    p.add_argument("destination", type=Path, help="New zip path")
    build(**vars(p.parse_args()))
