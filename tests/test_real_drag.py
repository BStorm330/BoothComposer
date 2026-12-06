"""Drag with a real mouse pointer, through the platform's own drag-and-drop.

The simulated drop tests hand events straight to the canvas, which is how the
1.1.1 bug slipped through: drags from the media bucket enter the canvas below
the zones, the enter was refused, and Qt then stopped sending move events.
This test drives the real X pointer under Xvfb, so the whole path runs:
press on a thumbnail, drag up, release on a zone. Skipped where Xvfb or
python-xlib aren't available (e.g. the Windows build).
"""
import os
import shutil
import subprocess
import sys
import json

import pytest

from conftest import solid

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("xvfb-run"),
                    reason="needs Linux with xvfb-run")
@pytest.mark.parametrize("layout_name, zone", [("DJ Booth", 0), ("Corner, top/bottom halves", 3)])
def test_real_pointer_drag_from_bucket_lands_in_zone(tmp_path, layout_name, zone):
    pytest.importorskip("Xlib")
    media = tmp_path / "media"
    media.mkdir()
    solid(media / "drag_me.png", 200, 400, (0, 150, 220))
    solid(media / "other.png", 400, 200, (220, 60, 0))
    out = tmp_path / "out"
    out.mkdir()
    app = os.path.join(HERE, "realdrag", "app_side.py")
    driver = os.path.join(HERE, "realdrag", "driver.py")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    script = (f'"{sys.executable}" "{app}" "{out}" "{media}" "{layout_name}" {zone} & APP=$!; '
              f'"{sys.executable}" "{driver}" "{out}"; wait $APP')
    subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24", "bash", "-c", script],
                   env=env, timeout=90, capture_output=True)
    result_file = out / "result.json"
    assert result_file.exists(), "app did not report (no X server?)"
    result = json.loads(result_file.read_text())
    log = (out / "drag_log.txt").read_text() if (out / "drag_log.txt").exists() else ""
    assert result["placed"] == "drag_me.png", f"{result}\n{log}"


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("xvfb-run"),
                    reason="needs Linux with xvfb-run")
def test_real_pointer_shift_sweep_across_the_column_seam(tmp_path):
    """Real drag holding the real Shift key: side 3 -> side 4 -> right wrap pad."""
    pytest.importorskip("Xlib")
    media = tmp_path / "media"
    media.mkdir()
    solid(media / "drag_me.png", 600, 300, (0, 150, 220))
    out = tmp_path / "out"
    out.mkdir()
    app = os.path.join(HERE, "realdrag", "app_side.py")
    driver = os.path.join(HERE, "realdrag", "driver.py")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    script = (f'"{sys.executable}" "{app}" "{out}" "{media}" "Column (4 sides)" 0 "2,3,pad:right" & APP=$!; '
              f'"{sys.executable}" "{driver}" "{out}"; wait $APP')
    subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24", "bash", "-c", script],
                   env=env, timeout=90, capture_output=True)
    result = json.loads((out / "result.json").read_text())
    log = (out / "drag_log.txt").read_text() if (out / "drag_log.txt").exists() else ""
    assert result["placed"] == "drag_me.png" and result["zones"] == [0, 2, 3], f"{result}\n{log}"

