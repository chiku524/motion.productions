"""Check decoded audio timestamps before indexing the stream by sample count."""
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import subprocess

from ..media_streams import MultipleStreamsError


@dataclass(frozen=True)
class AudioClock:
    channels: int
    rate: int
    worst_block: int
    error_samples: float

    @property
    def continuous(self) -> bool:
        return self.error_samples <= 1


def inspect_audio(path: Path, seconds: float) -> AudioClock:
    """Compare each block's PTS with cumulative PCM length at the source rate.

    A leading offset is valid. The subsequent FFmpeg resampler preserves it.
    Packet duration alone can include the gap we want to detect.
    """
    command = ["ffprobe", "-v", "error", "-select_streams", "a",
               "-read_intervals", f"%+{seconds}", "-show_entries",
               "frame=pts,nb_samples:stream=channels,sample_rate,time_base", "-of", "json", str(path)]
    data = json.loads(subprocess.run(command, capture_output=True, timeout=15, check=True).stdout)
    if len(data.get("streams", [])) > 1:
        raise MultipleStreamsError("audio", len(data["streams"]))
    if not data.get("streams") or not data.get("frames"):
        raise ValueError("no decoded audio")
    stream = data["streams"][0]
    rate = int(stream["sample_rate"])
    tick = Fraction(stream["time_base"]) * rate
    if tick <= 0 or rate <= 0:
        raise ValueError("invalid audio time base")
    blocks = data["frames"]
    origin = int(blocks[0]["pts"])
    count = peak = worst = 0
    for i, block in enumerate(blocks):
        elapsed = int(block["pts"]) - origin
        error = abs(elapsed * tick.numerator - count * tick.denominator)
        if error > peak:
            worst, peak = i, error
        count += int(block["nb_samples"])
    return AudioClock(int(stream["channels"]), rate, worst, peak / tick.denominator)
