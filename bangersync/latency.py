"""Acoustic latency measurement for multi-room speaker groups.

The problem
-----------
When an AirPlay 2 group contains a native receiver (a Sonos One) and a bridged
receiver (a Raspberry Pi feeding a Bluetooth or analogue speaker), AirPlay keeps
the two *receivers* in sync but knows nothing about the extra delay added after
the bridge hands audio to the speaker.  A Bluetooth A2DP link typically adds
100-250 ms; a USB DAC into a 3.5 mm jack adds 5-30 ms.  The result is a
noticeable slap echo between rooms.

The fix is a fixed compensating offset in the bridge's player
(``audio_backend_latency_offset_in_seconds`` in shairport-sync).  This module
measures the offset that is needed.

Method
------
Both speakers are fed the *same* signal, so a single microphone placed between
them records ``h_a(t) + h_b(t - D)`` where ``h_x`` are room impulse responses
and ``D`` is the inter-speaker delay we want.

1.  The test signal is a train of short logarithmic sine sweeps.  Convolving the
    recording with the time-reversed sweep (a matched filter) collapses each
    sweep into a sharp impulse, which sharpens the peaks and rejects noise.
2.  The matched-filter output is squared into an energy envelope.  Squaring
    discards the sweep's oscillatory correlation sidelobes, which otherwise
    produce a confident-looking false lock a few milliseconds out even when the
    speakers are perfectly aligned.
3.  The autocorrelation of that envelope has a peak at lag ``|D|``, because every
    impulse from speaker A pairs with the corresponding impulse from speaker B.
    The lag search starts at ``min_lag``, which defaults to 30 ms -- the
    precedence-effect fusion window, below which two arrivals are heard as one
    sound rather than as an echo.  That floor does double duty: it is the point
    below which a correction is not worth making, and it sits above the early
    room reflections that would otherwise outrank the true peak when one speaker
    is much quieter than the other.
4.  Autocorrelation is symmetric, so step 3 only recovers ``|D|`` -- it cannot
    say which speaker is late.  :func:`resolve_sign` recovers the sign from a
    second measurement taken with a deliberate probe offset applied to the
    bridge.  See that function for the derivation.

Everything here is pure NumPy and deterministic, so it is unit-testable against
synthetic recordings without any hardware attached.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np

DEFAULT_SR = 48_000

# A sweep long enough to carry energy through a small room, short enough that a
# reflection cannot smear one sweep into the next.
DEFAULT_SWEEP_SECONDS = 0.040
DEFAULT_F0 = 200.0
DEFAULT_F1 = 8_000.0
DEFAULT_GAP_SECONDS = 1.20
DEFAULT_PULSES = 8

# The precedence (Haas) fusion window.  Two arrivals closer together than this
# are heard as a single sound, so a residual below it needs no correction -- and
# a room's early reflections all fall inside it.
FUSION_WINDOW = 0.030
NEGLIGIBLE_DELAY = FUSION_WINDOW

DEFAULT_MIN_LAG = FUSION_WINDOW
DEFAULT_MAX_LAG = 0.500

# Floor on the autocorrelation baseline used for the confidence ratio.  Without
# it, a recording containing only one speaker divides a tiny peak by a tinier
# noise floor and reports spurious confidence.
CONFIDENCE_BASELINE_FLOOR = 0.01


@dataclasses.dataclass(frozen=True)
class DelayEstimate:
    """Result of :func:`estimate_abs_delay`.

    Attributes
    ----------
    seconds:
        Magnitude of the inter-speaker delay, ``|D|``.  Always non-negative --
        autocorrelation cannot recover the sign.
    confidence:
        Peak height over the baseline of the searched lag range.  A clean lock on
        two speakers runs in the tens; a recording with only one audible speaker
        scores well under 1.
    peak_lags:
        The strongest candidate lags in seconds, best first.  Useful for
        diagnosing a room whose reflections rival the true peak.
    """

    seconds: float
    confidence: float
    peak_lags: tuple[float, ...]

    @property
    def milliseconds(self) -> float:
        return self.seconds * 1000.0

    @property
    def is_reliable(self) -> bool:
        return self.confidence >= 3.0

    @property
    def is_negligible(self) -> bool:
        return self.seconds < NEGLIGIBLE_DELAY


def log_sweep(
    sr: int = DEFAULT_SR,
    duration: float = DEFAULT_SWEEP_SECONDS,
    f0: float = DEFAULT_F0,
    f1: float = DEFAULT_F1,
) -> np.ndarray:
    """A logarithmic sine sweep with raised-cosine fades at both ends.

    The fades matter: an abrupt start puts a broadband click at the edge of the
    sweep, and that click correlates with everything.
    """
    n = max(2, int(round(duration * sr)))
    t = np.arange(n, dtype=np.float64) / sr
    ratio = f1 / f0
    k = duration / math.log(ratio)
    phase = 2.0 * math.pi * f0 * k * (np.power(ratio, t / duration) - 1.0)
    sweep = np.sin(phase)

    fade_n = max(1, int(round(0.15 * n)))
    fade = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_n)))
    sweep[:fade_n] *= fade
    sweep[-fade_n:] *= fade[::-1]
    return sweep


def make_test_signal(
    sr: int = DEFAULT_SR,
    pulses: int = DEFAULT_PULSES,
    gap: float = DEFAULT_GAP_SECONDS,
    sweep: np.ndarray | None = None,
    lead_in: float = 1.0,
    amplitude: float = 0.7,
) -> np.ndarray:
    """Build the playable test signal: ``pulses`` sweeps spaced ``gap`` apart.

    The gap must stay comfortably larger than twice the largest delay you expect
    to measure, so that the periodic structure of the train cannot masquerade as
    an inter-speaker delay.  The lead-in gives Bluetooth links and AirPlay
    buffers time to settle before the first sweep.
    """
    if sweep is None:
        sweep = log_sweep(sr)
    gap_n = int(round(gap * sr))
    out = np.zeros(int(round(lead_in * sr)) + pulses * gap_n, dtype=np.float64)
    start = int(round(lead_in * sr))
    for i in range(pulses):
        at = start + i * gap_n
        out[at : at + sweep.size] += sweep
    return out * amplitude


def matched_filter(recording: np.ndarray, sweep: np.ndarray) -> np.ndarray:
    """Correlate the recording against the known sweep.

    Each played sweep collapses to a single sharp peak, so the output reads as a
    train of room impulse responses.
    """
    rec = np.asarray(recording, dtype=np.float64)
    if rec.size == 0:
        return rec
    rec = rec - rec.mean()
    # 'same' keeps the output aligned with the recording's own timebase, which is
    # what the autocorrelation step below assumes.
    return np.correlate(rec, np.asarray(sweep, dtype=np.float64), mode="same")


def _autocorrelate(x: np.ndarray, max_lag_n: int) -> np.ndarray:
    """Unbiased-enough autocorrelation for lags ``0..max_lag_n``, FFT-based."""
    x = x - x.mean()
    n = x.size
    size = 1 << int(np.ceil(np.log2(max(2, 2 * n))))
    spectrum = np.fft.rfft(x, size)
    acf = np.fft.irfft(spectrum * np.conjugate(spectrum), size)[: max_lag_n + 1]
    if acf[0] > 0:
        acf = acf / acf[0]
    return acf


def _refine_peak(curve: np.ndarray, index: int) -> float:
    """Parabolic interpolation around a discrete peak, for sub-sample precision."""
    if index <= 0 or index >= curve.size - 1:
        return float(index)
    y0, y1, y2 = curve[index - 1], curve[index], curve[index + 1]
    denom = y0 - 2.0 * y1 + y2
    if denom == 0:
        return float(index)
    return float(index) + 0.5 * (y0 - y2) / denom


def _top_peaks(curve: np.ndarray, count: int, min_separation: int) -> list[int]:
    """Indices of the ``count`` strongest local maxima, each separated in lag."""
    picked: list[int] = []
    work = curve.copy()
    for _ in range(count):
        idx = int(np.argmax(work))
        if not np.isfinite(work[idx]) or work[idx] <= -np.inf:
            break
        picked.append(idx)
        lo = max(0, idx - min_separation)
        hi = min(work.size, idx + min_separation + 1)
        work[lo:hi] = -np.inf
    return picked


def estimate_abs_delay(
    recording: np.ndarray,
    sr: int = DEFAULT_SR,
    sweep: np.ndarray | None = None,
    min_lag: float = DEFAULT_MIN_LAG,
    max_lag: float = DEFAULT_MAX_LAG,
) -> DelayEstimate:
    """Estimate ``|D|``, the magnitude of the delay between the two speakers.

    Parameters
    ----------
    recording:
        Mono microphone recording of both speakers playing
        :func:`make_test_signal` simultaneously.  Stereo input is mixed down.
    min_lag:
        Lags below this are ignored.  The 30 ms default is the fusion window (see
        the module docstring); lowering it exposes the measurement to early room
        reflections in exchange for resolving differences too small to hear.
    max_lag:
        Upper bound of the search.  Must stay well below the pulse gap of the
        test signal, or the train's own periodicity becomes a candidate peak.
        Raise it for the second pass of a calibration, where the probe offset is
        deliberately added on top of the delay being measured.
    """
    rec = np.asarray(recording, dtype=np.float64)
    if rec.ndim == 2:
        rec = rec.mean(axis=1)
    if sweep is None:
        sweep = log_sweep(sr)

    # Square into an energy envelope: peaks stay put, sweep sidelobes flatten.
    envelope = matched_filter(rec, sweep) ** 2
    max_lag_n = int(round(max_lag * sr))
    min_lag_n = max(1, int(round(min_lag * sr)))
    if envelope.size <= max_lag_n or max_lag_n <= min_lag_n:
        return DelayEstimate(0.0, 0.0, ())

    acf = _autocorrelate(envelope, max_lag_n)
    window = acf[min_lag_n : max_lag_n + 1]

    # A reflection arriving a few samples from the true peak is the same event,
    # not a rival candidate; separate candidates by 2 ms.
    separation = max(1, int(round(0.002 * sr)))
    peaks = _top_peaks(window, 3, separation)
    if not peaks:
        return DelayEstimate(0.0, 0.0, ())

    best = peaks[0]
    refined = _refine_peak(window, best)
    seconds = (refined + min_lag_n) / sr

    baseline = max(float(np.median(np.abs(window))), CONFIDENCE_BASELINE_FLOOR)
    confidence = max(0.0, float(window[best]) / baseline)

    lags = tuple((_refine_peak(window, p) + min_lag_n) / sr for p in peaks)
    return DelayEstimate(seconds=float(seconds), confidence=confidence, peak_lags=lags)


def choose_probe_offset(
    magnitude: float, floor: float = 0.020, ceiling: float = 0.250
) -> float:
    """Pick the probe offset used to disambiguate the sign of the delay.

    ``1.5 * |D|`` is the sweet spot.  With ``p = 1.5|D|`` the two hypotheses
    predict ``|D| + p = 2.5|D|`` and ``|p - |D|| = 0.5|D|`` -- a five-fold
    separation, which survives a noisy second measurement comfortably.  The
    clamps keep the probe both measurable and inside a sane playback range;
    :func:`resolve_sign` stays correct when the clamp binds because it compares
    against both predictions rather than assuming the 1.5 ratio.
    """
    return float(min(ceiling, max(floor, 1.5 * magnitude)))


def probe_search_ceiling(magnitude: float, probe_offset: float) -> float:
    """Lag ceiling the second calibration pass needs.

    The probe deliberately pushes the two speakers further apart, so the second
    measurement can land near ``|D| + p`` -- past the default ceiling.  Searching
    only to the default there would miss the peak entirely and invert the sign.
    """
    return float(max(DEFAULT_MAX_LAG, magnitude + probe_offset + 0.080))


@dataclasses.dataclass(frozen=True)
class SignResult:
    """Outcome of :func:`resolve_sign`."""

    sign: int  # +1 = bridge speaker is LATE, -1 = bridge speaker is EARLY
    margin: float  # how much better the winning hypothesis fit, 0..1
    predicted_late: float
    predicted_early: float

    @property
    def is_confident(self) -> bool:
        return self.margin >= 0.25


def resolve_sign(
    baseline_magnitude: float, probed_magnitude: float, probe_offset: float
) -> SignResult:
    """Recover which speaker is late, from two magnitude measurements.

    Let ``D`` be the signed delay (positive means the bridge speaker is late).
    Adding ``p`` to the bridge's latency offset delays the bridge further, so the
    second measurement sees ``D + p``.  Only magnitudes are observable:

    ==================  ==========================
    hypothesis          predicted second magnitude
    ==================  ==========================
    ``D = +m`` (late)   ``m + p``
    ``D = -m`` (early)  ``|p - m|``
    ==================  ==========================

    Whichever prediction lands closer to ``probed_magnitude`` wins.  Comparing
    against both predictions -- rather than just testing whether the magnitude
    grew -- is what keeps this correct when ``choose_probe_offset`` had to clamp
    and the convenient 1.5 ratio no longer holds.
    """
    predicted_late = baseline_magnitude + probe_offset
    predicted_early = abs(probe_offset - baseline_magnitude)

    err_late = abs(probed_magnitude - predicted_late)
    err_early = abs(probed_magnitude - predicted_early)

    spread = abs(predicted_late - predicted_early)
    margin = abs(err_late - err_early) / spread if spread > 0 else 0.0

    sign = 1 if err_late <= err_early else -1
    return SignResult(
        sign=sign,
        margin=float(min(1.0, margin)),
        predicted_late=float(predicted_late),
        predicted_early=float(predicted_early),
    )


def compensating_offset(
    current_offset: float, signed_delay: float, clamp: float = 1.0
) -> float:
    """The offset to write back, given the offset that was in force when measuring.

    ``signed_delay`` is measured *with* ``current_offset`` already applied, so the
    correction is simply to subtract it.  Positive ``signed_delay`` (bridge late)
    pulls the offset more negative, i.e. the bridge plays earlier.
    """
    return float(np.clip(current_offset - signed_delay, -clamp, clamp))
