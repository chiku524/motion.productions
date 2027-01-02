"""Measure MP4 presentation times without letting the decoder adjust cadence."""
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import subprocess

import numpy as np

from ..media_streams import MultipleStreamsError

MAX_SECONDS = 60
MAX_FPS = 120
PROBE_FRAMES = (MAX_SECONDS + 1) * MAX_FPS


class VideoGeometryError(ValueError):
    """Decoded pixel distances or frame positions need a display conversion."""

    def __init__(self, field, value):
        self.observed = {field: value}
        super().__init__(f"Unsupported video geometry ({field}={value})")


def _check_geometry(stream):
    # Native MP4 deliveries can omit the aspect ratios. A declared
    # display ratio must still agree with the decoded pixel grid.
    for field in ("sample_aspect_ratio", "display_aspect_ratio"):
        value = stream.get(field)
        if value in (None, "N/A", "0:1"):
            continue
        try:
            a, b = map(int, value.split(":"))
            expected = (Fraction(1) if field == "sample_aspect_ratio"
                        else Fraction(stream["width"], stream["height"]))
            if a > 0 and b > 0 and Fraction(a, b) == expected:
                continue
        except (AttributeError, TypeError, ValueError, KeyError, ZeroDivisionError):
            pass
        raise VideoGeometryError(field, value)

    order = stream.get("field_order")
    if order not in (None, "unknown", "progressive"):
        raise VideoGeometryError("field_order", order)

    # FFmpeg autorotation handles right-angle turns and reflections. A
    # rotation angle alone cannot distinguish these from scaling or shear.
    for side in stream.get("side_data_list", []):
        if side.get("side_data_type") != "Display Matrix":
            continue
        try:
            # ffprobe prints three labelled rows, with 16.16 scale
            # entries and a 2.30 homogeneous coordinate.
            rows = side["displaymatrix"].strip().splitlines()
            a, b, u, c, d, v, x, y, w = (int(n) for row in rows for n in row.split(":")[1].split())
            unit = 1 << 16
            if (sorted(map(abs, (a, b, c, d))) == [0, 0, unit, unit]
                    and abs(a*d - b*c) == unit**2 and (u, v, x, y, w) == (0, 0, 0, 0, 1 << 30)):
                continue
        except (AttributeError, IndexError, KeyError, ValueError):
            pass
        raise VideoGeometryError("display_matrix", "nonstandard or unreadable")


@dataclass(frozen=True)
class VideoClock:
    rate: float
    packets: int
    worst_frame: int
    error_frames: float
    read_ahead: bool = False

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
               "packet=pts:stream=avg_frame_rate,time_base,width,height,sample_aspect_ratio,"
               "display_aspect_ratio,field_order:stream_side_data=side_data_type,displaymatrix",
               "-of", "json", str(path)]
    try:
        data = json.loads(subprocess.run(command, capture_output=True, timeout=15, check=True).stdout)
        if len(data["streams"]) > 1:
            raise MultipleStreamsError("video", len(data["streams"]))
        stream = data["streams"][0]
        _check_geometry(stream)
        rate = float(Fraction(stream["avg_frame_rate"]))
        tick = float(Fraction(stream["time_base"]))
        pts = np.sort([float(p["pts"]) for p in data["packets"]]) * tick
    except (MultipleStreamsError, VideoGeometryError):
        raise
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("Cannot read video presentation timestamps") from exc
    if not len(pts) or not np.isfinite(pts).all() or tick <= 0 or not 1 <= rate <= MAX_FPS:
        raise ValueError("Invalid video timestamps")
    read_ahead = prefix and len(pts) > frames
    if prefix:
        pts = pts[:frames]
    error = np.abs(pts * rate - np.arange(len(pts)))
    worst = int(error.argmax())
    return VideoClock(rate, len(pts), worst, float(error[worst]), read_ahead)
