"""Tests for the delay estimator, run against synthetic room recordings.

Every test here simulates a microphone hearing two speakers play the same test
signal, so the whole measurement chain is exercised with no hardware attached
and with the ground-truth delay known exactly.
"""

from __future__ import annotations

import numpy as np
import pytest

from bangersync import latency as L

SR = 48_000
RNG = np.random.default_rng(20260829)


def synth_recording(
    signed_delay: float,
    sr: int = SR,
    noise: float = 0.01,
    reflections: bool = True,
    level_b: float = 0.8,
    pulses: int = 6,
) -> np.ndarray:
    """A mic recording of two speakers, the second delayed by ``signed_delay``.

    A positive ``signed_delay`` means the bridge speaker (B) arrives late.  The
    microphone cannot tell which speaker is which, so the estimator only ever
    sees the magnitude -- which is exactly the ambiguity ``resolve_sign``
    exists to break.
    """
    sweep = L.log_sweep(sr)
    signal = L.make_test_signal(sr, pulses=pulses, sweep=sweep)

    pad = int(round(0.6 * sr))
    n = signal.size + 2 * pad
    rec = np.zeros(n)

    def add(src: np.ndarray, delay_s: float, gain: float) -> None:
        at = pad + int(round(delay_s * sr))
        if at < 0:
            src, at = src[-at:], 0
        end = min(n, at + src.size)
        rec[at:end] += gain * src[: end - at]

    add(signal, 0.0, 1.0)
    add(signal, signed_delay, level_b)

    if reflections:
        # Early room reflections off nearby surfaces: a few ms out, attenuated.
        for delay_s, gain in ((0.007, 0.35), (0.013, 0.22), (0.021, 0.15)):
            add(signal, delay_s, gain)
            add(signal, signed_delay + delay_s, gain * level_b)

    rec += noise * RNG.standard_normal(n)
    return rec


# --- signal generation -----------------------------------------------------


def test_sweep_fades_to_silence_at_both_ends():
    sweep = L.log_sweep(SR)
    assert abs(sweep[0]) < 1e-6
    assert abs(sweep[-1]) < 1e-6
    assert np.max(np.abs(sweep)) > 0.5


def test_test_signal_has_expected_pulse_count_and_spacing():
    sig = L.make_test_signal(SR, pulses=4, gap=1.0, lead_in=1.0)
    assert sig.size == int(round((1.0 + 4 * 1.0) * SR))
    assert np.max(np.abs(sig)) <= 0.7 + 1e-9


# --- magnitude estimation --------------------------------------------------


@pytest.mark.parametrize(
    "delay_ms", [35.0, 42.0, 90.0, 160.0, 220.0, 300.0, 410.0, 480.0]
)
def test_recovers_delay_magnitude_across_the_useful_range(delay_ms):
    """From the fusion window up to 480 ms, worse than any real Bluetooth link."""
    truth = delay_ms / 1000.0
    est = L.estimate_abs_delay(synth_recording(truth), SR)
    assert est.is_reliable, f"low confidence {est.confidence:.1f}"
    assert est.milliseconds == pytest.approx(delay_ms, abs=1.0)


def test_sign_of_the_true_delay_does_not_change_the_measured_magnitude():
    late = L.estimate_abs_delay(synth_recording(+0.150), SR)
    early = L.estimate_abs_delay(synth_recording(-0.150), SR)
    assert late.milliseconds == pytest.approx(150.0, abs=1.0)
    assert early.milliseconds == pytest.approx(150.0, abs=1.0)


def test_survives_a_quiet_second_speaker():
    """A bridge speaker at a quarter of the Sonos's level still locks.

    This is the case the 30 ms lag floor buys: at this level ratio the room's own
    early reflections carry more energy than the cross-term we want, so a search
    that started at a few milliseconds would lock onto a reflection instead.
    """
    est = L.estimate_abs_delay(synth_recording(0.180, level_b=0.25), SR)
    assert est.is_reliable
    assert est.milliseconds == pytest.approx(180.0, abs=1.5)


def test_survives_a_noisy_room():
    est = L.estimate_abs_delay(synth_recording(0.120, noise=0.12), SR)
    assert est.is_reliable
    assert est.milliseconds == pytest.approx(120.0, abs=2.0)


def test_reflections_do_not_win_over_the_true_peak():
    """Room reflections sit at 7/13/21 ms and must not beat a 200 ms delay."""
    est = L.estimate_abs_delay(synth_recording(0.200, reflections=True), SR)
    assert est.milliseconds == pytest.approx(200.0, abs=1.5)


def test_a_delay_inside_the_fusion_window_is_not_reported_as_actionable():
    """20 ms is heard as one sound, not an echo; there is nothing to correct."""
    assert not L.estimate_abs_delay(synth_recording(0.020), SR).is_reliable


def test_reflections_alone_are_never_mistaken_for_a_second_speaker():
    """Perfectly aligned speakers in a reflective room must not report a delay."""
    est = L.estimate_abs_delay(synth_recording(0.0), SR)
    assert not est.is_reliable


def test_reports_low_confidence_when_only_one_speaker_is_playing():
    sweep = L.log_sweep(SR)
    solo = L.make_test_signal(SR, pulses=6, sweep=sweep)
    solo = solo + 0.01 * RNG.standard_normal(solo.size)
    est = L.estimate_abs_delay(solo, SR)
    assert not est.is_reliable


def test_short_or_empty_input_degrades_gracefully():
    assert L.estimate_abs_delay(np.zeros(10), SR).confidence == 0.0
    assert L.estimate_abs_delay(np.array([]), SR).seconds == 0.0


def test_stereo_input_is_mixed_down():
    mono = synth_recording(0.100)
    stereo = np.stack([mono, mono], axis=1)
    assert L.estimate_abs_delay(stereo, SR).milliseconds == pytest.approx(100.0, abs=1.5)


# --- sign resolution -------------------------------------------------------


@pytest.mark.parametrize("truth_ms", [45.0, 130.0, 240.0])
@pytest.mark.parametrize("sign", [1, -1])
def test_end_to_end_sign_resolution(truth_ms, sign):
    """The full two-pass procedure, simulated end to end.

    Pass 1 measures the magnitude.  A probe offset is then applied to the bridge
    -- which delays speaker B by that amount -- and pass 2 measures again.  The
    two magnitudes must identify which speaker was late.
    """
    truth = sign * truth_ms / 1000.0

    first = L.estimate_abs_delay(synth_recording(truth), SR)
    probe = L.choose_probe_offset(first.seconds)

    # The probe pushes the speakers further apart, so pass two must search
    # further out than the default ceiling.
    second = L.estimate_abs_delay(
        synth_recording(truth + probe),
        SR,
        max_lag=L.probe_search_ceiling(first.seconds, probe),
    )
    result = L.resolve_sign(first.seconds, second.seconds, probe)

    assert result.sign == sign
    assert result.is_confident


def test_sign_resolution_is_arithmetically_correct_when_the_probe_is_clamped():
    """A 400 ms delay clamps the probe to 250 ms, breaking the 1.5x ratio.

    Comparing against both predictions rather than asking "did it grow?" is what
    keeps this case correct.
    """
    magnitude = 0.400
    probe = L.choose_probe_offset(magnitude)
    assert probe == 0.250  # clamped

    assert L.resolve_sign(magnitude, magnitude + probe, probe).sign == 1
    assert L.resolve_sign(magnitude, abs(probe - magnitude), probe).sign == -1


def test_probe_offset_stays_within_its_clamps():
    assert L.choose_probe_offset(0.0) == 0.020
    assert L.choose_probe_offset(0.100) == pytest.approx(0.150)
    assert L.choose_probe_offset(5.0) == 0.250


def test_sign_resolution_flags_an_ambiguous_measurement():
    """When the two predictions straddle the observation, margin collapses."""
    probe = 0.100
    midpoint = (0.150 + probe + abs(probe - 0.150)) / 2
    assert not L.resolve_sign(0.150, midpoint, probe).is_confident


# --- applying the correction -----------------------------------------------


def test_correction_cancels_the_measured_delay():
    # Bridge is 180 ms late with no offset applied: pull it 180 ms earlier.
    assert L.compensating_offset(0.0, 0.180) == pytest.approx(-0.180)
    # Bridge is 40 ms early: push it later.
    assert L.compensating_offset(0.0, -0.040) == pytest.approx(0.040)


def test_correction_accumulates_onto_the_offset_already_in_force():
    """A second calibration pass must refine, not restart from zero."""
    assert L.compensating_offset(-0.150, 0.020) == pytest.approx(-0.170)


def test_correction_is_clamped_to_a_sane_range():
    assert L.compensating_offset(0.0, 9.0) == pytest.approx(-1.0)


def test_a_converged_system_is_left_alone():
    """After a good calibration the residual falls inside the fusion window."""
    est = L.estimate_abs_delay(synth_recording(0.004, reflections=False), SR)
    assert not est.is_reliable or est.is_negligible


def test_probe_search_ceiling_covers_the_probed_delay():
    probe = L.choose_probe_offset(0.240)
    assert L.probe_search_ceiling(0.240, probe) > 0.240 + probe
    # Never narrows the default search.
    assert L.probe_search_ceiling(0.010, 0.020) == L.DEFAULT_MAX_LAG
