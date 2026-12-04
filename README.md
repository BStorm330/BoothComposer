# Booth Composer

A Windows desktop tool for building images for the LED DJ booths. The booth is driven as one
**960 × 384** screen that wraps around 5 cabinets: 1 on the left side, 3 on the front and 1 on
the right side. Booth Composer lets you drop a separate image onto each face, preview it on a 3D
booth and export the finished 960 × 384 file.

![Booth Composer](docs/screenshot.png)

| Pixels      | Zone       | Size      |
|-------------|------------|-----------|
| 0 – 191     | Left side  | 192 × 384 |
| 192 – 767   | Front      | 576 × 384 |
| 768 – 959   | Right side | 192 × 384 |

## Getting it running on Windows

**Option A: let GitHub build it (no Python needed).** Push this folder to a GitHub repository.
The included workflow (`.github/workflows/build-windows.yml`) runs on a Windows machine. It runs the
tests, builds `BoothComposer.exe` and launches the packaged .exe to self-test it. Open the run under
**Actions** and download **BoothComposer-windows** from *Artifacts*. Push a tag such as `v1.1.0`
to also get a GitHub Release with the zip attached.

**Option B: build it on a Windows PC.** With
[Python 3.10+](https://www.python.org/downloads/) installed (tick *Add python.exe to PATH*),
double-click **`build_exe.bat`**. A few minutes later, `dist\BoothComposer.exe` is ready and has
passed its self-test. Copy it anywhere, including to machines without Python. Keep `layouts.json`
next to it if you customise zones.

* `build_exe.bat folder` makes a folder build (`dist\BoothComposer\`) that starts faster than the
  single file.
* `BoothComposer.exe --smoke-test log.txt` re-runs the self-test on any PC. Exit code 0 means pass.

**Run from source.** Double-click **`run.bat`**. The first run sets up a local Python environment.

## Using it

1. **Media bucket (bottom).** Click **Browse…** (Ctrl+O) and pick a folder, or drag a folder in
   from File Explorer. Dropping a folder on the zones opens it here too. Double-click
   subfolders to go in, and use **↑ Up** or Backspace to go back. You can also paste a path. The
   bucket refreshes when files change and highlights images already in use.
2. **Fill the zones.** Drag thumbnails, or files straight from Explorer, onto a zone. Images
   **stretch to fill** the zone by default.
   * Drop **several files** at once and they fill zones left to right from where you drop.
   * Double-click a thumbnail to send it to the **selected zone** (outlined in blue). Click a zone
     or press 1–3 to select one.
   * Double-click a zone, or press Enter, to pick a file for **that zone only**. If the zone
     already has its own image, this replaces the file and keeps its fit and flip.
   * Drops always use the **New drops** setting in the toolbar. Only **Replace image…** keeps an
     image's previous fit and flip.
3. **Span / wrap.** Drop on the **"Drop here to wrap…" bar** above the canvas, or hold **Shift**
   while dropping, to stretch one image across all 960 px. Right-click → **Span across** also
   offers *Left side + Front* and *Front + Right side*. A wrap can stay underneath while you drop
   something else on the front. Transparent artwork (a PNG logo, say) keeps the wrap visible
   behind it.
4. **Per-zone options (right-click a zone).**
   * **Stretch to zone**: distorts the image to fill the zone exactly (default).
   * **Crop to fill**: keeps proportions and trims the edges.
   * **Fit (letterbox)**: keeps proportions and pads with the **Letterbox** colour from the toolbar.
   * **Flip horizontally**, **Replace image… (keeps fit and flip)**, **Show in Explorer** and
     **Remove image**.

   On a zone showing part of a wrap, the menu has two sections. **Front only** offers *Put
   another image on Front only…* and *Remove the wrap from Front only*. **Whole wrap** offers
   *Flip whole wrap*, *Replace wrap image…* and *Remove wrap from all 3 zones*. A zone where the
   wrap was removed can get it back with *Restore the wrap*.

   *New drops* in the toolbar sets the mode for future drops. **Apply to all** changes every
   placed image.
5. **Rearrange.** Drag one zone onto another to **swap** them. Hold **Ctrl** to **copy** instead.
   **Delete** clears the selected zone only. On a wrap, that removes the wrap from that zone and
   leaves the others alone. The status bar says exactly what happened. **Undo/Redo** (Ctrl+Z /
   Ctrl+Y) covers everything.
6. **Booth preview (right).** This folds the image onto a 3D booth. Drag to orbit, scroll to
   zoom, double-click to reset. Use the **Left / ¾ / Front / Right** presets or **Spin**. **Save
   mockup…** writes a 1920 × 1080 PNG you can send to a client for approval.
7. **Export.** **Export 960×384…** (Ctrl+E) saves PNG or JPG at exactly the booth resolution.
   **Copy image** (Ctrl+Shift+C) puts it on the clipboard. Empty zones export as black, and you're
   warned first.

   The editor, the 3D preview, the export and the saved mockup all come from **one render**.
   Edit a placed file in Photoshop and save, and the app picks up the change. It re-checks on
   every export, when the window regains focus and when you refresh the bucket.

Toolbar toggles: **Guides** (G) shows zone lines and labels, and **Booth preview** (P) shows or
hides the 3D panel. The 3D preview shows the image only. Cabinet seam lines, which are rarely
needed, are under **⋯ → Cabinet grid** (or press C) and appear in the editor only.

### Orientation assumption

The image wraps **continuously** around the booth: the right edge of the left-side image meets
the left edge of the front, and the right edge of the front meets the left edge of the right
side. Seen from outside, each side reads normally.

If a side panel on a real booth turns out **mirrored**, don't fix it with Flip. Flip changes the
artwork, and on a wrap it flips all three faces. Instead, add `"mirror": true` to that zone in
`layouts.json`. The export is then corrected for the hardware on every job. The editor and 3D
preview keep showing the artwork the way the audience will see it, and an orange **MIRRORED IN
EXPORT** badge marks the zone.

### Image handling

* Files with a colour profile (Display P3 phone photos, Adobe RGB and so on) are converted to sRGB.
  Untagged files are used as they are.
* `@2x` / `@3x` files are used at their real pixel size.
* Photos are decoded at up to 2048 px on the long side (about 11 MB each). The cache keeps up to
  512 MB of images, so big photo folders don't exhaust memory.

## Changing the zones (`layouts.json`)

Zones aren't hard-coded. Edit `layouts.json`, either next to the .exe or in
`%APPDATA%\BoothComposer\`, then restart the app:

```json
{
  "layouts": [
    {
      "name": "DJ Booth",
      "width": 960, "height": 384,
      "cabinet": [192, 192],
      "zones": [
        { "name": "Left side",  "width": 192, "facing": -90 },
        { "name": "Front",      "width": 576, "facing": 0 },
        { "name": "Right side", "width": 192, "facing": 90 }
      ]
    }
  ]
}
```

* Zones run left to right and must add up to `width`.
* `facing` is the direction the face points: `0` front, `-90` left, `90` right, `180` back. The 3D
  preview uses it to fold the booth, so other shapes also preview correctly (4-sided pillars,
  wider booths and so on).
* `"mirror": true` on a zone flips that zone in the exported file only. Use it for panels wired
  mirrored.
* A broken `layouts.json` never stops the app. Bad entries are skipped with a warning and the
  built-in DJ booth is always available.
* `cabinet` is only used for grid lines. It's set to 192 × 192 (5 × 2 cabinets), which is a guess.
  Change it if your cabinets differ.
* Add more entries to `layouts` and a **Layout** picker appears in the toolbar. A layout named
  `DJ Booth` replaces the built-in one.

## Adding video later

Video was planned for from the start:

* `booth/media.py`: every zone draws from a `MediaSource` with `frame(t)` and `duration`. Video
  support means a `VideoSource` (for example built on PyAV or Qt Multimedia's `QVideoSink`) plus
  adding its extensions to `VIDEO_EXTENSIONS`.
* `booth/compositor.py`: `render(comp, t)` already takes a time and skips its scaling cache for
  video frames.
* `booth/model.py`: `Placement` has a reserved spot for in-point and loop settings.
* Still needed: a play/scrub bar, and a movie export that calls `render(t)` per frame and pipes the
  frames to ffmpeg.

## Tests

```
pip install -r requirements.txt pytest
python -m pytest tests
```

`tests/test_review_findings.py` has one regression test per issue from the December 2026 review.
`tests/test_real_drag.py` drags with a real mouse pointer under Xvfb. It needs Linux, `xvfb-run` and
`pip install python-xlib`, and is skipped elsewhere.
Each was checked by putting the bug back and watching its test fail.

## Changes in 1.2.1

* **Drag and drop into the zones works.** It failed in 1.1.1 and 1.2.0, both from the media
  bucket and from File Explorer. Those drags enter the editor outside the zones, from below or
  from the side, and the editor refused the drag at that point. Qt then stopped sending the
  editor any updates for the rest of that drag, so it never noticed the pointer move over a zone.
  The editor now accepts the drag when it enters and checks on each move whether a drop is
  allowed there. A new test drags with a real mouse pointer through the system's drag-and-drop
  (on Linux under a virtual display), from a thumbnail to a zone.
* Drag diagnostics: when a drag doesn't land, the status bar says how far it got, and details go
  to `%APPDATA%\BoothComposer\drag_log.txt`. Open it from **⋯ → Open drag-and-drop log**.

## Changes in 1.2.0

* Drag images are smaller and sit beside the pointer.
* Drop a folder from File Explorer on the media bucket, or on the zones, to open it in the bucket.
* The 3D booth preview no longer draws cabinet seams. The editor's cabinet grid moved to the ⋯ menu.

## Changes in 1.1.1

* File paths are stored in one form. Files dropped from Explorer used to be stored as
  `C:/…/file.png` while everything else used `C:\…\file.png`. This was caught by the first
  Windows build.
* The GitHub workflow uses the Node 24 versions of the checkout, setup-python and upload-artifact
  actions.

## Changes in 1.1.0

* `@2x` artwork now fills its zone. It used to be drawn at half size.
* The editor, 3D preview, export and mockup share one fresh render. Placed files are watched
  for changes on disk.
* Transparent artwork no longer causes the layer underneath to be dropped.
* Double-click, Enter and Delete act on the clicked zone only. Whole-wrap actions are labelled
  as such.
* New drops always follow the toolbar setting. Only Replace keeps fit and flip.
* Colour-profiled images are converted to sRGB.
* `layouts.json` is validated, and the app falls back to the built-in layout instead of crashing.
* The image cache is limited by memory, and large photos are decoded smaller.
* Per-zone `"mirror"` in `layouts.json` corrects mirrored hardware.
* Added a GitHub Actions Windows build, a packaged-exe self-test (`--smoke-test`) and a test suite.

## Project layout

```
main.py              entry point
booth/layout.py      zone definitions + layouts.json loading
booth/media.py       MediaSource / ImageSource / cache (video plugs in here)
booth/model.py       placements, spans, fit modes, undo/redo
booth/compositor.py  renders the 960×384 output
booth/canvas.py      drop-zone editor
booth/bucket.py      folder thumbnail browser
booth/mockup.py      3D booth preview (QPainter, no GPU needed)
booth/mainwindow.py  window, toolbar, export
booth/smoke.py       --smoke-test self-check for packaged builds
tests/               pytest suite (incl. one test per review finding)
.github/workflows/   Windows build on GitHub Actions
build_exe.bat        PyInstaller build + self-test → dist\BoothComposer.exe
run.bat              run from source
```
