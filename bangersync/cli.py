"""Command line interface for bangersync."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import audio, config, latency

DEFAULT_RESTART_CMD = "sudo systemctl restart shairport-sync"
DEFAULT_SIGNAL_PATH = Path("bangersync-test-signal.wav")


# --- output helpers --------------------------------------------------------


def say(message: str = "") -> None:
    print(message, file=sys.stderr)


def step(number: int, total: int, message: str) -> None:
    say(f"\n[{number}/{total}] {message}")


def describe(est: latency.DelayEstimate) -> str:
    return f"{est.milliseconds:.0f} ms apart (confidence {est.confidence:.0f})"


class Abort(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(2)
        self.message = message


# --- shared plumbing -------------------------------------------------------


def restart_service(command: str, dry_run: bool = False) -> None:
    if dry_run:
        say(f"      (dry run) would run: {command}")
        return
    say(f"      restarting bridge: {command}")
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    if result.returncode != 0:
        raise Abort(
            f"failed to restart the bridge player ({command}):\n"
            f"{result.stderr.strip() or result.stdout.strip()}\n"
            "Pass --restart-cmd if your setup starts shairport-sync differently, "
            "or --no-restart to apply offsets by hand."
        )


def capture(seconds: float, sr: int, device: str | int | None, label: str) -> np.ndarray:
    say(f"      recording {seconds:.0f}s ...")
    samples = audio.record(seconds, sr, device)
    clipped = audio.clipping_fraction(samples)
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    if clipped > 0.001:
        say(f"      warning: {clipped * 100:.1f}% of {label} is clipped -- lower the volume")
    elif peak < 0.02:
        say(f"      warning: {label} is very quiet (peak {peak:.3f}) -- raise the volume")
    return samples


def build_signal(args: argparse.Namespace) -> tuple[np.ndarray, np.ndarray]:
    sweep = latency.log_sweep(args.rate)
    signal = latency.make_test_signal(args.rate, pulses=args.pulses, sweep=sweep)
    return signal, sweep


def signal_duration(signal: np.ndarray, sr: int) -> float:
    return signal.size / sr


# --- commands --------------------------------------------------------------


def cmd_signal(args: argparse.Namespace) -> int:
    signal, _ = build_signal(args)
    audio.write_wav(args.output, signal, args.rate)
    say(f"Wrote {args.output} ({signal_duration(signal, args.rate):.1f}s).")
    say("AirPlay it to the group containing your Sonos and the bridge, then")
    say("record the room with `bangersync calibrate` or your phone.")
    return 0


def cmd_offset(args: argparse.Namespace) -> int:
    path = Path(args.config)
    if args.set is None:
        try:
            current = config.read_offset(path.read_text())
        except FileNotFoundError:
            raise Abort(f"{path} does not exist")
        if current is None:
            say(f"{path}: no latency offset set (effectively 0 ms).")
        else:
            say(f"{path}: {current * 1000:+.0f} ms")
        return 0

    if args.dry_run:
        current = config.read_offset(path.read_text())
        before = "unset" if current is None else f"{current * 1000:+.0f} ms"
        say(f"(dry run) {path}: {before} -> {args.set:+.0f} ms; nothing written")
        return 0

    previous = config.update_file(path, args.set / 1000.0, backup=not args.no_backup)
    before = "unset" if previous is None else f"{previous * 1000:+.0f} ms"
    say(f"{path}: {before} -> {args.set:+.0f} ms")
    if not args.no_restart:
        restart_service(args.restart_cmd, args.dry_run)
    return 0


def _analyse(samples: np.ndarray, sr: int, args: argparse.Namespace, **kw) -> latency.DelayEstimate:
    _, sweep = build_signal(args)
    if sr != args.rate:
        sweep = latency.log_sweep(sr)
    return latency.estimate_abs_delay(samples, sr, sweep=sweep, min_lag=args.min_lag / 1000.0, **kw)


def cmd_analyze(args: argparse.Namespace) -> int:
    """Report the delay from recordings made elsewhere (a phone, a laptop)."""
    first_samples, sr = audio.read_wav(args.recording)
    first = _analyse(first_samples, sr, args)

    say(f"\nPass 1: {describe(first)}")
    if first.peak_lags[1:]:
        others = ", ".join(f"{lag * 1000:.0f} ms" for lag in first.peak_lags[1:])
        say(f"        runner-up candidates: {others}")

    if not first.is_reliable or first.is_negligible:
        say("\nNo delay found above the 30 ms fusion window.")
        say("From a single microphone that means one of two things, and they are")
        say("acoustically identical: the speakers are already in sync, or only")
        say("one of them was actually audible. Confirm by ear that both were")
        say("playing; if they were, you are done. If the room was very loud or")
        say("the mic sat right next to one speaker, see docs/TROUBLESHOOTING.md.")
        return 0

    if args.probe_recording is None:
        say(f"\nThe two speakers are {first.milliseconds:.0f} ms apart, but a single")
        say("recording cannot say which one is late.")
        say("Either supply --probe-recording, or use `bangersync calibrate`.")
        return 0

    probe = args.probe / 1000.0 if args.probe is not None else latency.choose_probe_offset(first.seconds)
    probe_samples, probe_sr = audio.read_wav(args.probe_recording)
    second = _analyse(
        probe_samples,
        probe_sr,
        args,
        max_lag=latency.probe_search_ceiling(first.seconds, probe),
    )
    say(f"Pass 2: {describe(second)} (probe {probe * 1000:+.0f} ms)")

    result = latency.resolve_sign(first.seconds, second.seconds, probe)
    return _report(first, result, config.read_offset(Path(args.config).read_text()) or 0.0, args)


def _report(
    first: latency.DelayEstimate,
    result: latency.SignResult,
    current_offset: float,
    args: argparse.Namespace,
) -> int:
    signed = result.sign * first.seconds
    which = "late" if result.sign > 0 else "early"
    say(f"\nThe bridge speaker is {first.milliseconds:.0f} ms {which}.")
    if not result.is_confident:
        say("Warning: the two hypotheses fit almost equally well, so the")
        say(f"direction is a guess. Predicted {result.predicted_late * 1000:.0f} ms if late,")
        say(f"{result.predicted_early * 1000:.0f} ms if early. Re-run before trusting it.")

    new_offset = latency.compensating_offset(current_offset, signed)
    say(f"Recommended offset: {new_offset * 1000:+.0f} ms "
        f"(currently {current_offset * 1000:+.0f} ms)")
    say(f"\nApply it with:\n  bangersync offset --set {new_offset * 1000:.0f}")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    """Measure and correct the bridge's latency, end to end."""
    config_path = Path(args.config)
    if not args.dry_run and not config_path.exists():
        raise Abort(f"{config_path} does not exist -- run install/install.sh first")

    current = config.read_offset(config_path.read_text()) if config_path.exists() else None
    current = current or 0.0

    signal, _ = build_signal(args)
    duration = signal_duration(signal, args.rate)
    audio.write_wav(args.signal_path, signal, args.rate)

    say("bangersync calibration")
    say("=" * 60)
    say(f"config          {config_path}")
    say(f"current offset  {current * 1000:+.0f} ms")
    say(f"test signal     {args.signal_path} ({duration:.0f}s)")
    say("")
    say("Put the microphone roughly midway between the two speakers, and set")
    say("both to a normal, similar listening level.")

    step(1, 4, "First measurement")
    _prompt(args, duration)
    first = _analyse(capture(duration + 2.0, args.rate, args.device, "pass 1"), args.rate, args)
    say(f"      {describe(first)}")

    if not first.is_reliable or first.is_negligible:
        say("\nNo delay found above the 30 ms fusion window -- either the two")
        say("speakers are already in sync, or only one was audible. A single")
        say("microphone cannot tell those apart, so confirm by ear that both")
        say("were playing before treating this as done.")
        return 0

    if args.assume is not None:
        result = latency.SignResult(
            sign=1 if args.assume == "late" else -1, margin=1.0,
            predicted_late=0.0, predicted_early=0.0,
        )
        step(2, 4, f"Direction supplied by --assume {args.assume}; skipping probe pass")
    else:
        probe = latency.choose_probe_offset(first.seconds)
        step(2, 4, f"Probe pass (temporarily shifting the bridge {probe * 1000:+.0f} ms)")
        if not args.dry_run:
            config.update_file(config_path, current + probe, backup=False)
        restart_service(args.restart_cmd, args.dry_run)
        try:
            _prompt(args, duration)
            second = _analyse(
                capture(duration + 2.0, args.rate, args.device, "pass 2"),
                args.rate,
                args,
                max_lag=latency.probe_search_ceiling(first.seconds, probe),
            )
            say(f"      {describe(second)}")
            result = latency.resolve_sign(first.seconds, second.seconds, probe)
        finally:
            # Never leave the deliberately-wrong probe offset in place.
            if not args.dry_run:
                config.update_file(config_path, current, backup=False)

    step(3, 4, "Result")
    signed = result.sign * first.seconds
    new_offset = latency.compensating_offset(current, signed)
    which = "late" if result.sign > 0 else "early"
    say(f"      bridge speaker is {first.milliseconds:.0f} ms {which}")
    if not result.is_confident:
        say("      warning: direction is uncertain; re-run if it sounds wrong")
    say(f"      offset {current * 1000:+.0f} ms -> {new_offset * 1000:+.0f} ms")

    step(4, 4, "Applying")
    if args.dry_run:
        say("      (dry run) nothing written")
        return 0
    config.update_file(config_path, new_offset, backup=not args.no_backup)
    restart_service(args.restart_cmd, args.dry_run)
    say("\nDone. Play something with a strong beat and walk between the rooms.")
    say("If it still slaps, run `bangersync calibrate` again -- corrections")
    say("accumulate onto the offset already in force.")
    return 0


def _prompt(args: argparse.Namespace, duration: float) -> None:
    if args.yes:
        return
    say(f"      Play {args.signal_path} to the AirPlay group, then press Enter.")
    try:
        input()
    except EOFError:
        pass


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check that the pieces this tool depends on are actually present."""
    ok = True

    def check(label: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        say(f"  [{'ok' if passed else 'XX'}] {label}" + (f" -- {detail}" if detail else ""))

    say("bangersync doctor\n")
    say("Bridge software")
    binary = shutil.which("shairport-sync")
    check("shairport-sync installed", binary is not None, binary or "run install/install.sh")
    if binary:
        version = subprocess.run([binary, "-V"], capture_output=True, text=True).stdout.strip()
        check("built with AirPlay 2", "airplay-2" in version, version.split()[0] if version else "")
    check("nqptp installed", shutil.which("nqptp") is not None,
          "required for AirPlay 2 clock sync")

    say("\nConfiguration")
    path = Path(args.config)
    check("config present", path.exists(), str(path))
    if path.exists():
        offset = config.read_offset(path.read_text())
        check("latency offset set", offset is not None,
              f"{offset * 1000:+.0f} ms" if offset is not None else "run `bangersync calibrate`")

    say("\nMeasurement")
    try:
        import sounddevice  # noqa: F401
        check("sounddevice available", True)
    except Exception:
        check("sounddevice available", False,
              "needed only for live recording; `pip install 'bangersync[record]'`")

    say("")
    return 0 if ok else 1


# --- argument parsing ------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bangersync",
        description="Measure and correct the latency of a bridged AirPlay 2 speaker.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", default=str(config.DEFAULT_CONFIG_PATH),
                       help="shairport-sync config file (default: %(default)s)")
        p.add_argument("--rate", type=int, default=latency.DEFAULT_SR,
                       help="sample rate in Hz (default: %(default)s)")
        p.add_argument("--pulses", type=int, default=latency.DEFAULT_PULSES,
                       help="sweeps in the test signal (default: %(default)s)")
        p.add_argument("--min-lag", type=float, default=latency.DEFAULT_MIN_LAG * 1000,
                       help="ignore delays below this many ms (default: %(default)s)")

    def restartable(p: argparse.ArgumentParser) -> None:
        p.add_argument("--restart-cmd", default=DEFAULT_RESTART_CMD,
                       help="command that restarts the bridge (default: %(default)s)")
        p.add_argument("--no-restart", action="store_true",
                       help="write the config but do not restart")
        p.add_argument("--no-backup", action="store_true", help="skip the .bak copy")
        p.add_argument("--dry-run", action="store_true",
                       help="measure and report without changing anything")

    p_sig = sub.add_parser("signal", help="write the test signal to a WAV file")
    common(p_sig)
    p_sig.add_argument("-o", "--output", type=Path, default=DEFAULT_SIGNAL_PATH)
    p_sig.set_defaults(func=cmd_signal)

    p_cal = sub.add_parser("calibrate", help="measure and apply the latency offset")
    common(p_cal)
    restartable(p_cal)
    p_cal.add_argument("--device", default=None, help="input device name or index")
    p_cal.add_argument("--signal-path", type=Path, default=DEFAULT_SIGNAL_PATH)
    p_cal.add_argument("--assume", choices=["late", "early"], default=None,
                       help="skip the probe pass; you already know which speaker lags")
    p_cal.add_argument("-y", "--yes", action="store_true",
                       help="do not wait for Enter between passes")
    p_cal.set_defaults(func=cmd_calibrate)

    p_an = sub.add_parser("analyze", help="analyse recordings made elsewhere")
    common(p_an)
    p_an.add_argument("recording", type=Path)
    p_an.add_argument("--probe-recording", type=Path, default=None,
                      help="second recording, taken with a probe offset applied")
    p_an.add_argument("--probe", type=float, default=None,
                      help="probe offset used, in ms")
    p_an.set_defaults(func=cmd_analyze)

    p_off = sub.add_parser("offset", help="show or set the latency offset")
    common(p_off)
    restartable(p_off)
    p_off.add_argument("--set", type=float, default=None, metavar="MS",
                       help="offset in ms (negative makes the bridge play earlier)")
    p_off.set_defaults(func=cmd_offset)

    p_doc = sub.add_parser("doctor", help="check the local setup")
    common(p_doc)
    p_doc.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Abort as exc:
        say(f"\nerror: {exc.message}")
        return 2
    except (audio.AudioError, config.ConfigError) as exc:
        say(f"\nerror: {exc}")
        return 2
    except KeyboardInterrupt:
        say("\ninterrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
