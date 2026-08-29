"""Tests for editing the shairport-sync configuration file."""

from __future__ import annotations

import pytest

from bangersync import config as C

STOCK = """\
// Sample configuration for shairport-sync.

general = {
\tname = "Hyperboom";
//\tpassword = "secret";
//\taudio_backend_latency_offset_in_seconds = 0.0;
};

alsa = {
\toutput_device = "bluealsa";
};
"""


def test_reads_a_live_offset():
    text = 'general = {\n\taudio_backend_latency_offset_in_seconds = -0.185;\n};\n'
    assert C.read_offset(text) == pytest.approx(-0.185)


def test_ignores_the_commented_out_stock_assignment():
    """The stock config ships this key commented out.

    Reading it as live would make the first calibration compute its correction
    against a baseline that is not actually in force.
    """
    assert C.read_offset(STOCK) is None


@pytest.mark.parametrize("comment", ["//", "#"])
def test_ignores_both_comment_styles(comment):
    text = f"general = {{\n\t{comment}\taudio_backend_latency_offset_in_seconds = -0.5;\n}};\n"
    assert C.read_offset(text) is None


def test_inserts_the_key_when_absent():
    out = C.set_offset(STOCK, -0.185)
    assert C.read_offset(out) == pytest.approx(-0.185)
    # Inserted inside the general block, not at file scope.
    assert out.index("audio_backend_latency_offset_in_seconds = -0.185") < out.index("};")


def test_insertion_preserves_the_rest_of_the_file():
    out = C.set_offset(STOCK, -0.185)
    assert 'name = "Hyperboom";' in out
    assert 'output_device = "bluealsa";' in out
    assert "// Sample configuration" in out


def test_updates_a_live_assignment_in_place_without_duplicating():
    text = C.set_offset(STOCK, -0.185)
    again = C.set_offset(text, -0.200)
    assert C.read_offset(again) == pytest.approx(-0.200)
    live = [ln for ln in again.splitlines() if "latency_offset" in ln and not ln.strip().startswith(("//", "#"))]
    assert len(live) == 1


def test_a_live_assignment_wins_over_a_commented_one():
    text = C.set_offset(STOCK, -0.185)
    assert "//\taudio_backend_latency_offset_in_seconds = 0.0;" in text
    assert C.read_offset(text) == pytest.approx(-0.185)


def test_updating_does_not_uncomment_the_stock_line():
    out = C.set_offset(C.set_offset(STOCK, -0.185), -0.300)
    assert "//\taudio_backend_latency_offset_in_seconds = 0.0;" in out


@pytest.mark.parametrize("value", [0.0, -0.185, 0.042, -1.0, 0.5])
def test_values_round_trip(value):
    assert C.read_offset(C.set_offset(STOCK, value)) == pytest.approx(value)


def test_negative_zero_is_not_emitted():
    assert "-0;" not in C.set_offset(STOCK, -0.0)


def test_rejects_a_file_that_is_not_a_shairport_config():
    with pytest.raises(C.ConfigError):
        C.set_offset("nothing to see here\n", -0.1)


def test_update_file_writes_and_returns_the_previous_value(tmp_path):
    path = tmp_path / "shairport-sync.conf"
    path.write_text(STOCK)

    assert C.update_file(path, -0.185) is None
    assert C.read_offset(path.read_text()) == pytest.approx(-0.185)

    assert C.update_file(path, -0.200) == pytest.approx(-0.185)
    assert C.read_offset(path.read_text()) == pytest.approx(-0.200)


def test_update_file_leaves_a_backup(tmp_path):
    path = tmp_path / "shairport-sync.conf"
    path.write_text(STOCK)
    C.update_file(path, -0.185)
    backup = path.with_suffix(".conf.bangersync.bak")
    assert backup.read_text() == STOCK


def test_update_file_leaves_no_temp_files_behind(tmp_path):
    path = tmp_path / "shairport-sync.conf"
    path.write_text(STOCK)
    C.update_file(path, -0.185, backup=False)
    assert [p.name for p in tmp_path.iterdir()] == ["shairport-sync.conf"]


def test_update_file_reports_a_missing_config_clearly(tmp_path):
    with pytest.raises(C.ConfigError, match="does not exist"):
        C.update_file(tmp_path / "nope.conf", -0.1)
