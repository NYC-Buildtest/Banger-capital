"""Read and write the latency offset in a shairport-sync configuration file.

shairport-sync uses libconfig syntax.  The key this module owns lives in the
``general`` block::

    general = {
      name = "Hyperboom";
      audio_backend_latency_offset_in_seconds = -0.185;
    };

A negative value makes the bridge play *earlier*, which is what compensates for
a downstream Bluetooth or DAC delay.

The file is edited in place rather than regenerated, so hand-written settings and
comments elsewhere in it survive a calibration run.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

OFFSET_KEY = "audio_backend_latency_offset_in_seconds"
DEFAULT_CONFIG_PATH = Path("/etc/shairport-sync.conf")

# Matches `key = -0.185;` with any spacing, capturing the value.
_ASSIGNMENT = re.compile(
    rf"^(?P<indent>[ \t]*){re.escape(OFFSET_KEY)}[ \t]*=[ \t]*"
    rf"(?P<value>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)[ \t]*;",
    re.MULTILINE,
)

# Opening line of the `general` block, e.g. `general = {` or `general={`.
_GENERAL_OPEN = re.compile(r"^[ \t]*general[ \t]*=[ \t]*\{[ \t]*$", re.MULTILINE)


class ConfigError(RuntimeError):
    """The configuration file could not be parsed or updated safely."""


def read_offset(text: str) -> float | None:
    """Current offset in seconds, or ``None`` if the key is absent.

    Commented-out assignments are ignored -- the stock shairport-sync config
    ships this key commented out, and treating that as a live value would make
    every first calibration compute its correction from a phantom baseline.
    """
    for match in _ASSIGNMENT.finditer(text):
        line_start = text.rfind("\n", 0, match.start()) + 1
        if "//" in text[line_start : match.start()]:
            continue
        if text[line_start : match.start()].lstrip().startswith("#"):
            continue
        return float(match.group("value"))
    return None


def set_offset(text: str, seconds: float) -> str:
    """Return ``text`` with the offset set to ``seconds``.

    Updates the assignment in place if it is already live, otherwise inserts it
    at the top of the ``general`` block.
    """
    rendered = f"{seconds:.6f}".rstrip("0").rstrip(".")
    if rendered in ("", "-0"):
        rendered = "0.0"

    existing = read_offset(text)
    if existing is not None:
        replaced: list[str] = []

        def _sub(match: re.Match[str]) -> str:
            line_start = text.rfind("\n", 0, match.start()) + 1
            prefix = text[line_start : match.start()]
            if "//" in prefix or prefix.lstrip().startswith("#"):
                return match.group(0)
            if replaced:  # only the first live assignment wins
                return match.group(0)
            replaced.append("x")
            return f"{match.group('indent')}{OFFSET_KEY} = {rendered};"

        return _ASSIGNMENT.sub(_sub, text)

    opener = _GENERAL_OPEN.search(text)
    if opener is None:
        raise ConfigError(
            "no `general = {` block found; this does not look like a "
            "shairport-sync configuration file"
        )
    insert_at = opener.end()
    line = f"\n\t{OFFSET_KEY} = {rendered}; // set by `bangersync calibrate`"
    return text[:insert_at] + line + text[insert_at:]


def update_file(path: Path, seconds: float, backup: bool = True) -> float | None:
    """Write the offset into ``path`` atomically. Returns the previous value.

    The write goes to a temporary file in the same directory and is then renamed
    over the original, so an interrupted run cannot leave shairport-sync with a
    half-written config that it will refuse to start on.
    """
    path = Path(path)
    try:
        text = path.read_text()
    except FileNotFoundError as exc:
        raise ConfigError(f"{path} does not exist") from exc

    previous = read_offset(text)
    updated = set_offset(text, seconds)

    if backup:
        shutil.copy2(path, path.with_suffix(path.suffix + ".bangersync.bak"))

    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".bangersync-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(updated)
        shutil.copymode(path, tmp)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return previous
