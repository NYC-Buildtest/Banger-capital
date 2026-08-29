"""End-to-end tests of the command line, using synthetic recordings on disk."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from bangersync import audio, cli, config, latency

sys.path.insert(0, str(Path(__file__).parent))
from test_latency import synth_recording  # noqa: E402
from test_config import STOCK  # noqa: E402

SR = latency.DEFAULT_SR


@pytest.fixture
def conf(tmp_path):
    path = tmp_path / "shairport-sync.conf"
    path.write_text(STOCK)
    return path


def record_to(path: Path, signed_delay: float, **kw) -> Path:
    audio.write_wav(path, synth_recording(signed_delay, **kw) * 0.4, SR, stereo=False)
    return path


def test_signal_command_writes_a_playable_wav(tmp_path):
    out = tmp_path / "sig.wav"
    assert cli.main(["signal", "-o", str(out), "--pulses", "3"]) == 0
    samples, sr = audio.read_wav(out)
    assert sr == SR and samples.size > 0


def test_offset_reports_an_unset_offset(conf, capsys):
    assert cli.main(["offset", "--config", str(conf)]) == 0
    assert "no latency offset set" in capsys.readouterr().err


def test_offset_sets_and_then_reads_back(conf, capsys):
    assert cli.main(["offset", "--config", str(conf), "--set", "-185", "--no-restart"]) == 0
    assert config.read_offset(conf.read_text()) == pytest.approx(-0.185)

    cli.main(["offset", "--config", str(conf)])
    assert "-185 ms" in capsys.readouterr().err


def test_offset_dry_run_changes_nothing(conf):
    cli.main(["offset", "--config", str(conf), "--set", "-185", "--dry-run"])
    assert config.read_offset(conf.read_text()) is None


def test_offset_on_a_missing_config_exits_cleanly(tmp_path, capsys):
    assert cli.main(["offset", "--config", str(tmp_path / "nope.conf")]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_analyze_reports_the_magnitude_but_refuses_to_guess_direction(conf, tmp_path, capsys):
    rec = record_to(tmp_path / "a.wav", 0.180)
    assert cli.main(["analyze", str(rec), "--config", str(conf)]) == 0
    err = capsys.readouterr().err
    assert "180 ms" in err
    assert "cannot say which one is late" in err


@pytest.mark.parametrize("sign,expected_word", [(1, "late"), (-1, "early")])
def test_analyze_two_passes_recovers_the_direction(sign, expected_word, conf, tmp_path, capsys):
    truth = sign * 0.180
    probe = latency.choose_probe_offset(0.180)

    first = record_to(tmp_path / "a.wav", truth)
    second = record_to(tmp_path / "b.wav", truth + probe)

    assert cli.main([
        "analyze", str(first),
        "--probe-recording", str(second),
        "--probe", str(probe * 1000),
        "--config", str(conf),
    ]) == 0
    err = capsys.readouterr().err
    assert f"180 ms {expected_word}" in err
    # A late bridge is pulled earlier, and vice versa.
    assert ("--set -180" if sign > 0 else "--set 180") in err


@pytest.mark.parametrize("scenario", ["already-synced", "only-one-speaker"])
def test_analyze_does_not_claim_a_delay_it_cannot_see(scenario, conf, tmp_path, capsys):
    """These two cases are acoustically identical from one microphone.

    A perfectly aligned pair and a single audible speaker both produce a
    recording with no autocorrelation peak, so the tool must report the
    ambiguity rather than inventing a direction -- and must not call either one
    an error.
    """
    rec = tmp_path / "rec.wav"
    if scenario == "already-synced":
        record_to(rec, 0.0)
    else:
        audio.write_wav(rec, latency.make_test_signal(SR, pulses=6) * 0.4, SR, stereo=False)

    assert cli.main(["analyze", str(rec), "--config", str(conf)]) == 0
    err = capsys.readouterr().err
    assert "No delay found" in err
    assert "already in sync, or only" in err
    assert "--set" not in err


def test_analyze_accounts_for_the_offset_already_in_force(conf, tmp_path, capsys):
    """A second calibration must refine the live offset, not replace it."""
    config.update_file(conf, -0.100, backup=False)
    probe = latency.choose_probe_offset(0.050)
    first = record_to(tmp_path / "a.wav", 0.050)
    second = record_to(tmp_path / "b.wav", 0.050 + probe)

    cli.main([
        "analyze", str(first), "--probe-recording", str(second),
        "--probe", str(probe * 1000), "--config", str(conf),
    ])
    # -100 ms already applied, 50 ms still late -> -150 ms.
    assert "--set -150" in capsys.readouterr().err


def test_analyze_rejects_a_corrupt_recording(conf, tmp_path, capsys):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not a wav at all")
    assert cli.main(["analyze", str(bad), "--config", str(conf)]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_doctor_runs_and_reports(capsys):
    cli.main(["doctor", "--config", "/nonexistent.conf"])
    err = capsys.readouterr().err
    assert "shairport-sync installed" in err
    assert "config present" in err
