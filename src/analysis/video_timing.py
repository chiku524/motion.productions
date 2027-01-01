"""Measure MP4 presentation times without letting the decoder adjust cadence."""
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import subprocess

import numpy as np

from ..media_streams import MultipleStreamsError


@dataclass(frozen=True)
class VideoClock:
    rate: float
    packets: int
    worst_frame: int
    error_frames: float

    @property
    def continuous(self) -> bool:
        return self.error_frames <= .1 + 1e-9


def inspect_video(path: Path, frames: int, *, prefix: bool = False) -> VideoClock:
    """Measure presentation error against a uniform timeline starting at zero."""
    # MP4/H.264 packets arrive in decode order. One extra detects overflow on
    # complete deliveries. For a capped sample, read ahead for reordered frames
    # before sorting and trimming to the requested presentation interval.
    limit = frames + (16 if prefix else 1)
    command = ["ffprobe", "-v", "error", "-select_streams", "v",
               "-read_intervals", f"%+#{limit}", "-show_entries",
               "packet=pts:stream=avg_frame_rate,time_base", "-of", "json", str(path)]
    try:
        data = json.loads(subprocess.run(command, capture_output=True, timeout=15, check=True).stdout)
        if len(data["streams"]) > 1:
            raise MultipleStreamsError("video", len(data["streams"]))
        stream = data["streams"][0]
        rate = float(Fraction(stream["avg_frame_rate"]))
        tick = float(Fraction(stream["time_base"]))
        pts = np.sort([float(p["pts"]) for p in data["packets"]]) * tick
    except MultipleStreamsError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("Cannot read video presentation timestamps") from exc
    if not len(pts) or not np.isfinite(pts).all() or tick <= 0 or not 1 <= rate <= 120:
        raise ValueError("Invalid video timestamps")
    if prefix:
        pts = pts[:frames]
    error = np.abs(pts * rate - np.arange(len(pts)))
    worst = int(error.argmax())
    return VideoClock(rate, len(pts), worst, float(error[worst]))
