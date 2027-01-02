"""
Sound v2 synth: build audio that aims at specific sound.L1 cells (see src/knowledge/keyspace.py).

Closed loop: for each target cell a small deterministic grid of (tone frequency, noise ratio, noise colour)
candidates is rendered, MEASURED with the same function the extractor uses (src/audio/features.py) and the
candidate that lands in the cell most often is used. Cells the grid cannot hit are reported, never faked:
the registry only ever records what the extractor measures from the decoded clip.

Deterministic for a given seed; peak is limited to PEAK_CEILING so clips never clip.
"""
from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from ..knowledge import keyspace as K
from .features import FFT_MAX, has_cell_signal, measure_audio_frame

PEAK_CEILING = 10 ** (-1.0 / 20.0)  # -1 dBFS
_TRIALS = 3
_RATIOS = (0.0, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 25.0, 60.0)
_COLOURS = ("white", "low", "high", "vlow", "vhigh")


def _rng(seed: int, *salt: Any) -> np.random.Generator:
    key = "|".join(str(x) for x in (int(seed), *salt)).encode()
    return np.random.default_rng(int.from_bytes(hashlib.blake2b(key, digest_size=8).digest(), "big"))


def _noise(rng: np.random.Generator, n: int, colour: str, sr: int) -> np.ndarray:
    w = rng.standard_normal(n)
    if colour != "white":
        spec = np.fft.rfft(w)
        f = np.fft.rfftfreq(n, 1.0 / sr)
        shape = {
            "low": 1.0 / (1.0 + f / 300.0),
            "vlow": 1.0 / (1.0 + (f / 300.0) ** 2),
            "high": f / 2000.0 + 0.02,
            "vhigh": (f / 2000.0) ** 2 + 0.002,
        }[colour]
        spec *= shape
        w = np.fft.irfft(spec, n)
    rms = float(np.sqrt(np.mean(w ** 2))) or 1.0
    return w / rms


def render_frame(
    rng: np.random.Generator, n: int, sr: int, *, freq: float, noise_ratio: float, colour: str,
    amplitude: float, attack_ratio: float,
) -> np.ndarray:
    """One frame (n samples, int16 units, float64). RMS ~= amplitude*32768 unless the peak ceiling bites."""
    length = n
    smooth = colour in ("smooth", "overtone")
    if colour == "gated" or (smooth and noise_ratio):
        # Keep the full envelope and whole cycles in the extractor's
        # analysis window even when a video frame is longer.
        n = min(n, FFT_MAX)
    t = np.arange(n) / sr
    if colour == "periodic" or smooth:
        # Whole cycles keep the carrier concentrated in its own octave.
        # A fixed offset keeps exact zero samples from counting twice as
        # sign changes when the carrier and frame length share factors.
        offset = .37 if smooth else 0.
        phase = 2 * np.pi * round(freq * n / sr) * np.arange(n) / n
        tone = np.sin(phase + offset)
        if colour == "overtone":
            # A quieter harmonic can add crossings while the requested
            # pitch remains the strongest peak.
            harmonic = round(sr/(4*freq))
            tone += .8*np.sin(harmonic*phase + .71)
    elif colour == "gated":
        # Two smooth bursts keep the carrier dominant while reducing zero
        # crossings. A quiet fundamental keeps the gaps stable through AAC.
        phase = 2 * np.pi * np.arange(n) / n
        # Smooth the gate and raise the fundamental for short frames,
        # where a few codec-induced crossings can change the cell.
        short = n < sr/30
        edge, slope, base = (.50, 2, .18) if short else (.57, 4, .12)
        gate = np.clip((-np.cos(2 * phase) - edge) * slope, 0, 1)
        tone = np.sin(round(freq * n / sr) * phase) * gate + base * np.sin(phase)
    else:
        tone = np.sqrt(2.0) * np.sin(2 * np.pi * freq * t + rng.uniform(0, 2 * np.pi))
    noise_colour = "white" if smooth or colour == "periodic" else colour
    x = tone + noise_ratio * _noise(rng, n, noise_colour, sr) if noise_ratio > 0 else tone
    # first-half vs second-half level share -> measured attack_ratio
    r = min(0.97, max(0.03, attack_ratio))
    long_tone = (colour == "periodic" or smooth) and n > FFT_MAX
    if smooth and not long_tone:
        # Match the mean level of each half with one smooth modulation cycle.
        # Equal levels at both ends avoid high-frequency leakage at the join.
        # Leave a 7% floor at the trough. Near-zero carrier levels let
        # AAC residue dominate crossing counts under steep attacks.
        env = .5 + np.clip((r-.5)*np.pi/2, -.43, .43)*np.sin(2*np.pi*np.arange(n)/n)
    else:
        env = np.empty(n)
        half = FFT_MAX // 2 if long_tone else max(1, n // 2)
        env[:half] = r
        env[half:] = 1.0 - r
        k = FFT_MAX // 8 if long_tone else max(1, n // 64)
        env = np.convolve(np.pad(env, (k, k), mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")[:n]
    if long_tone:
        # The extractor measures only the first window. Taper both ends
        # of that window to suppress leakage from fractional cycles.
        env[FFT_MAX:] = .5
        edge = k
        ramp = np.sin(np.linspace(0, np.pi/2, edge))**2
        env[:edge] *= ramp
        env[FFT_MAX-edge:FFT_MAX] *= ramp[::-1]
        env[-edge:] *= ramp[::-1]
        end = min(edge, n-FFT_MAX)
        env[FFT_MAX:FFT_MAX+end] *= ramp[:end]
    x = x * env
    if length > n:
        x = np.resize(x, length)
        # A partial repetition can end mid-burst. Fade the last 2 ms.
        fade = min(length-n, max(1, round(.002*sr)))
        x[-fade:] *= np.linspace(1., 0., fade)
    rms = float(np.sqrt(np.mean(x ** 2))) or 1.0
    x = x * (amplitude * 32768.0 / rms)
    peak = float(np.max(np.abs(x))) or 1.0
    if peak > PEAK_CEILING * 32767.0:
        x = x * (PEAK_CEILING * 32767.0 / peak)
    return x


def _hit(x: np.ndarray, sr: int, ordinal: int) -> bool:
    pcm = np.round(x)
    if not has_cell_signal(pcm):
        return False
    m = measure_audio_frame(pcm, sr)
    key = K.sound_v2_key(m["amplitude"], m["peak_hz"], m["spectral_flatness"], m["attack_ratio"], m["zcr"])
    return K.sound_v2_key_to_ordinal(key) == ordinal


def _candidates(ordinal: int, sr: int, fps: float, channel_handoff: bool) -> list[dict[str, Any]]:
    c = K.sound_v2_cell_center(ordinal)
    _, band, flatness, _, zcr = K.decode_sound_v2_ordinal(ordinal)
    lo = 0.0 if band == 0 else K.SOUND_V2_BAND_EDGES[band - 1]
    hi = K.SOUND_V2_BAND_EDGES[band] if band < len(K.SOUND_V2_BAND_EDGES) else 16000.0
    freqs = [c["peak_hz"], max(lo, 40.0) * 1.15, hi * 0.87]
    out = []
    for ratio in _RATIOS:
        for colour in _COLOURS if ratio > 0 else ("white",):
            for f in freqs:
                out.append({"freq": float(min(max(f, 30.0), 20000.0)), "noise_ratio": ratio, "colour": colour})
    if flatness == 0 and zcr < 2:
        # When even the lowest full sine exceeds the crossing limit,
        # try the first whole cycle count in the band. A half-bin offset
        # keeps rounding from sending a short burst below its octave.
        # Channel handoffs alternate with silence. Keep the established
        # carrier there to avoid AAC spill into the inactive speaker.
        if not channel_handoff and fps > 30 and 2*lo >= sr*K.SOUND_V2_ZCR_EDGES[zcr]:
            freqs.append(lo + fps/2)
        out.extend({"freq": f, "noise_ratio": 0.0, "colour": "gated"} for f in sorted(freqs))
    return out


def plan_cell(ordinal: int, *, sr: int = 44100, fps: float = 24.0, seed: int = 0,
              channel_handoff: bool = False, periodic: bool = False) -> dict[str, Any]:
    """Pick the best candidate for a cell by measuring it. Returns params + expected hit rate (0..1)."""
    c = K.sound_v2_cell_center(ordinal)
    best: dict[str, Any] | None = None
    options = _candidates(ordinal, sr, fps, channel_handoff)
    # A whole-cycle carrier limits leakage into adjacent FFT bins. Append it
    # before sorting to preserve the seeded noise candidates' original indices.
    bins = dict(zip(K.SOUND_V2_FIELDS, K.decode_sound_v2_ordinal(ordinal)))
    carrier = tonal_carrier(bins, sr, single=True)
    overtone = (bins["zcr"] == 3 and bins["band"] in (4, 5) and sr == 44100 and bins["flat"] > 0)
    if (carrier is not None or overtone) and bins["flat"]:
        # With a coherent tone the peak grows with N samples, while white
        # noise per FFT bin grows with sqrt(N). Scale the RMS ratio to hold
        # the noise floor relative to the mean spectral magnitude.
        ratio = (0., .47, 1.2, 4.1)[bins["flat"]] / np.sqrt(min(FFT_MAX, sr/fps))
        # During the quiet half of a rising frame, AAC residue and noise
        # can push slow crossings above 6% even with ample flatness.
        if fps > 30 and bins["flat"] == 3 and bins["attack"] == 0 and bins["zcr"] == 1:
            ratio *= .69
        if overtone:
            carrier = c["peak_hz"]
            ratio *= 1.8
        colour = "overtone" if overtone else "smooth"
        if periodic and sr/fps > FFT_MAX:
            # Mixed layers need whole cycles across the entire frame for
            # separation, even when the extractor sees a shorter window.
            colour = "periodic"
            # The tapered analysis window and AAC both suppress the
            # measured floor, particularly against a louder low tone.
            if bins["flat"] == 2:
                ratio *= 1.25
            if bins["flat"] == 3 and bins["zcr"] == 1:
                # Allow for extra crossings near the tapered edges.
                carrier = (carrier + K.SOUND_V2_BAND_EDGES[bins["band"]-1])/2
            options = []
        options.extend({"freq": carrier, "noise_ratio": float(ratio*factor),
                        "colour": colour}
                       for factor in (1., 1.3, .8, 1.6, .6))
    elif carrier is not None and not bins["flat"]:
        if sr/fps <= FFT_MAX:
            options.append({"freq": carrier, "noise_ratio": 0., "colour": "smooth"})
        options.append({"freq": carrier, "noise_ratio": 0., "colour": "periodic"})

    # Prefer whole-cycle carriers over three lucky random starting phases.
    def priority(item):
        candidate = item[1]
        if candidate["noise_ratio"] > 0 and candidate["colour"] not in ("smooth", "overtone"):
            return 2
        return 1 if candidate["colour"] == "white" else 0

    for i, cand in sorted(enumerate(options), key=priority):
        hits = 0
        for trial in range(_TRIALS):
            n = max(256, round((trial + 1) * sr / fps) - round(trial * sr / fps))
            rng = _rng(seed, ordinal, i, trial)
            x = render_frame(rng, n, sr, amplitude=c["amplitude"], attack_ratio=c["attack_ratio"], **cand)
            hits += int(_hit(x, sr, ordinal))
        if best is None or hits > best["hits"]:
            best = {**cand, "hits": hits}
        if hits == _TRIALS:
            break
    assert best is not None
    return {
        "ordinal": ordinal,
        "cell_id": K.sound_v2_cell_id(ordinal),
        "amplitude": c["amplitude"],
        "attack_ratio": c["attack_ratio"],
        "freq": best["freq"],
        "noise_ratio": best["noise_ratio"],
        "colour": best["colour"],
        "expected_hit_rate": best["hits"] / _TRIALS,
    }


def tonal_carrier(bins, sample_rate=44100, *, single=False, slot=None):
    """Midpoint of frequencies compatible with both the octave and a sine's crossing rate."""
    band, zcr = bins["band"], bins["zcr"]
    if not bins["amp"] or (not single and (bins["flat"] or not 2 <= band <= 6)):
        return None
    crossings = (0., *K.SOUND_V2_ZCR_EDGES, 1.)
    edges = (0., *K.SOUND_V2_BAND_EDGES, 12800.)
    low = max(edges[band], crossings[zcr] * sample_rate / 2)
    high = min(edges[band+1], crossings[zcr+1] * sample_rate / 2)
    if slot is not None:
        index, count = slot
        width = (high - low) / count
        low, high = low + index*width, low + (index+1)*width
    # Mixes require extra separation. A single tone is measured before use.
    return (low + high) / 2 if high - low >= (80 if single else 120) else None


def synth_v2_cells(
    ordinals: list[int], duration_ms: int, *, seed: int = 0, sample_rate: int = 44100, fps: float = 24.0,
    switch_seconds: float | list[float] | None = None, periodic: bool = False, channel_handoff: bool = False,
    tone_slot: tuple[int, int] | None = None,
):
    """Mono 16-bit audio split evenly for surveys or at requested changes.

    Returns (segment, plans). Frames are 1/fps long so the extractor's per-frame measurement sees them as
    rendered. Surveys budget at least two frames per cell and drop excess targets.
    """
    from pydub import AudioSegment

    want = round(sample_rate * duration_ms / 1000)
    total = max(1, int(round(duration_ms / 1000.0 * fps)))
    cells = [int(o) for o in ordinals]
    if switch_seconds is None:
        cells = list(dict.fromkeys(cells))[: max(1, total // 2)]
        per, extra = divmod(total, max(1, len(cells)))
        lengths = [per + int(i < extra) for i in range(len(cells))]
    else:
        switches = switch_seconds if isinstance(switch_seconds, list) else [switch_seconds]
        if len(cells) != len(switches) + 1 or any(a == b for a, b in zip(cells, cells[1:])):
            raise ValueError("Each timed change must switch to a different sound cell")
        if any(not 0 < t < u for t, u in zip(switches, switches[1:] + [float("inf")])):
            raise ValueError("Sound changes must increase")
        # Subframe phases can collapse on the encoded grid. Verification
        # reports insufficient evidence instead of failing the entire mux.
        edges = [0, *(min(total, round(t * fps)) for t in switches), total]
        lengths = [b - a for a, b in zip(edges, edges[1:])]
    # Repeated cues share the deterministic calibration, while each phase
    # still gets its own noise stream and exact sample interval.
    calibrated = {}
    for o in dict.fromkeys(cells):
        if periodic:
            bins = dict(zip(K.SOUND_V2_FIELDS, K.decode_sound_v2_ordinal(o)))
            if bins["flat"]:
                calibrated[o] = plan_cell(o, sr=sample_rate, fps=fps, seed=seed, periodic=True)
                continue
            freq = tonal_carrier(bins, sample_rate, slot=tone_slot)
            if freq is None:
                raise ValueError("No separated tonal carrier for this cell")
            calibrated[o] = dict(K.sound_v2_cell_center(o), ordinal=o, freq=freq, colour="periodic", noise_ratio=0.)
        else:
            calibrated[o] = plan_cell(o, sr=sample_rate, fps=fps, seed=seed, channel_handoff=channel_handoff)
    plans = [calibrated[o].copy() for o in cells]
    chunks: list[np.ndarray] = []
    start = 0
    for pi, p in enumerate(plans):
        for fi in range(lengths[pi]):
            frame = len(chunks) + 1
            end = want if frame == total else round(frame * sample_rate / fps)
            n = end - start
            start = end
            if n <= 0:
                continue
            rng = _rng(seed, "frame", p["ordinal"], pi, fi)
            chunks.append(render_frame(
                rng, n, sample_rate, freq=p["freq"], noise_ratio=p["noise_ratio"], colour=p["colour"],
                amplitude=p["amplitude"], attack_ratio=p["attack_ratio"],
            ))
    pcm = np.concatenate(chunks) if chunks else np.zeros(want)
    pcm = np.clip(np.round(pcm), -32768, 32767).astype("<i2")
    seg = AudioSegment(data=pcm.tobytes(), sample_width=2, frame_rate=sample_rate, channels=1)
    return seg, plans
