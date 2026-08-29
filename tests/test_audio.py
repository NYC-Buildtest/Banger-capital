"""Tests for WAV I/O."""

from __future__ import annotations

import numpy as np
import pytest

from bangersync import audio as A
from bangersync import latency as L


def test_wav_round_trips_through_disk(tmp_path):
    original = L.make_test_signal(L.DEFAULT_SR, pulses=2)
    path = tmp_path / "signal.wav"
    A.write_wav(path, original, L.DEFAULT_SR)

    back, sr = A.read_wav(path)
    assert sr == L.DEFAULT_SR
    assert back.size == original.size
    # 16-bit quantisation, so compare within a quantum or two.
    assert np.max(np.abs(back - original)) < 1e-3


def test_written_signal_is_dual_mono_by_default(tmp_path):
    import wave

    path = tmp_path / "signal.wav"
    A.write_wav(path, L.make_test_signal(L.DEFAULT_SR, pulses=1), L.DEFAULT_SR)
    with wave.open(str(path)) as handle:
        assert handle.getnchannels() == 2


def test_stereo_is_mixed_to_mono_on_read(tmp_path):
    path = tmp_path / "stereo.wav"
    tone = np.sin(np.linspace(0, 200, 4800))
    A.write_wav(path, tone, 48_000, stereo=True)
    back, _ = A.read_wav(path)
    assert back.size == tone.size


def test_over_unity_input_is_normalised_not_clipped(tmp_path):
    path = tmp_path / "loud.wav"
    A.write_wav(path, np.array([2.0, -2.0, 1.0, -1.0]), 48_000, stereo=False)
    back, _ = A.read_wav(path)
    assert np.max(np.abs(back)) <= 1.0
    # Shape preserved rather than squared off at the rails.
    assert back[2] == pytest.approx(0.5, abs=1e-3)


def test_a_recorded_wav_survives_the_full_estimator(tmp_path):
    """The path a user actually takes: record to WAV, then analyse the file."""
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    from test_latency import synth_recording

    path = tmp_path / "capture.wav"
    A.write_wav(path, synth_recording(0.175) * 0.4, L.DEFAULT_SR, stereo=False)
    samples, sr = A.read_wav(path)
    est = L.estimate_abs_delay(samples, sr)
    assert est.is_reliable
    assert est.milliseconds == pytest.approx(175.0, abs=1.5)


def test_unreadable_file_raises_audio_error(tmp_path):
    (tmp_path / "junk.wav").write_bytes(b"not a wav")
    with pytest.raises(A.AudioError):
        A.read_wav(tmp_path / "junk.wav")


def test_clipping_is_detected():
    assert A.clipping_fraction(np.array([0.1, 0.2])) == 0.0
    assert A.clipping_fraction(np.array([1.0, 1.0, 0.0, 0.0])) == pytest.approx(0.5)
    assert A.clipping_fraction(np.array([])) == 0.0
