# Booth Composer

A Windows desktop tool for building images for LED objects that have several sides but are
programmed as one screen: the DJ booths, 4-sided columns and outside corners. You drop a separate
image onto each side (or let one image span sides), preview it on a 3D model of the object and
export the finished file at the exact resolution.

![Booth Composer](docs/screenshot.png)

Pick the shape from the **Layout** dropdown in the toolbar:

| Layout | File | Zones (where you drop images) |
|---|---|---|
| **DJ Booth** | 960 × 384 | Left side 192 · Front 576 · Right side 192 |
| **Column (4 sides)** | 1280 × 960 | Side 1 · Side 2 · Side 3 · Side 4, each 320 × 960 |
| **Corner (2 sides)** | 640 × 1920 | Side 1 · Side 2, each 320 × 1920 (outside corner) |
| **Corner, top/bottom halves** | 640 × 1920 | four 320 × 960 quarters: Side 1/2 top, Side 1/2 bottom |

![Column and corner layouts](docs/shapes.png)

Switching layouts clears the zones (you're asked first). Tall shapes like the corner rearrange
the window so the editor gets the full height, with the 3D preview and media bucket on the right.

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
3. **One image across several zones.**
   * **All zones:** drop on the **"Drop here for all zones" bar** above the image.
   * **Shift-sweep:** while dragging, hold **Shift** over the first zone and sweep to the last.
     The image will cover everything from the zone where you pressed Shift to the zone under the
     pointer, always as one rectangle, and the highlight shows exactly what it will fill.
     Sweeping back shrinks it, and letting go of Shift goes back to a single zone. You can press
     Shift mid-drag. On the corner halves, top-left to bottom-right fills all four quarters, and
     top to bottom on one side makes it full height.
   * **Across the column's seam:** the column has a slim **wrap pad** at each end. The right pad
     stands for side 1 (where the file starts again) and the left pad for side 4. Sweep from side
     3 through side 4 onto the right pad for *Side 3 + Side 4 + Side 1*, or from side 2 onto the
     left pad for *Side 4 + Side 1 + Side 2*. Without Shift, dropping on a pad fills that one side.
   * **Right-click → Span across** lists every combination for a zone, if you'd rather pick
     from a menu.
   * A wrap can stay underneath while you drop something else on one zone. Transparent artwork
     (a PNG logo, say) keeps the wrap visible behind it.

   ![Shift-sweeping across the column's seam](docs/sweep.png)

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
   Shift-sweep a placed image across zones to **stretch** it; it keeps its fit and flip.
   **Delete** clears the selected zone only. On a wrap, that removes the wrap from that zone and
   leaves the others alone. The status bar says exactly what happened. **Undo/Redo** (Ctrl+Z /
   Ctrl+Y) covers everything.
6. **3D preview.** This folds the image onto a 3D model of the current shape. Drag to orbit,
   scroll to zoom, double-click to reset. The buttons match the shape: **Left / ¾ Left / Front /
   ¾ Right / Right** for the booth, **Side 1–4** for the column, **Side 1 / Corner / Side 2** for
   the corner. **Spin** rotates it slowly. **Save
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

Every shape wraps **continuously**: reading the file left to right goes round the object, so the
right edge of one side meets the left edge of the next. On the booth that's left side → front →
right side; on the column side 1 → 2 → 3 → 4 and back to 1; on the corner side 1 → side 2. Seen
from outside, each side reads normally.

If a side panel on a real object turns out **mirrored**, don't fix it with Flip. Flip changes the
artwork, and on a wrap it flips every side. Instead, add `"mirror": true` to that face in
`layouts.json`. The export is then corrected for the hardware on every job. The editor and 3D
preview keep showing the artwork the way the audience will see it, and an orange **MIRRORED IN
EXPORT** badge marks the zone.

### Image handling

* Files with a colour profile (Display P3 phone photos, Adobe RGB and so on) are converted to sRGB.
  Untagged files are used as they are.
* `@2x` / `@3x` files are used at their real pixel size.
* Photos are decoded at up to 2048 px on the long side (about 11 MB each). The cache keeps up to
  512 MB of images, so big photo folders don't exhaust memory.

## Changing or adding layouts (`layouts.json`)

The built-in shapes are listed above. To change one or add your own, edit `layouts.json`, either
next to the .exe or in `%APPDATA%\BoothComposer\`, then restart the app. A layout with the same
name as a built-in one replaces it.

```json
{
  "layouts": [
    {
      "name": "Column pairs (custom example)",
      "width": 1280, "height": 960,
      "cabinet": [320, 320],
      "faces": [
        { "name": "Side 1", "width": 320, "facing": 0 },
        { "name": "Side 2", "width": 320, "facing": 90 },
        { "name": "Side 3", "width": 320, "facing": 180 },
        { "name": "Side 4", "width": 320, "facing": -90 }
      ],
      "zones": [
        { "name": "Sides 2+3", "x": 320, "width": 640 },
        { "name": "Sides 4+1", "x": 960, "width": 640 }
      ]
    },
    {
      "name": "Corner, top/bottom halves",
      "width": 640, "height": 1920,
      "faces": [
        { "name": "Side 1", "width": 320, "facing": -45 },
        { "name": "Side 2", "width": 320, "facing": 45 }
      ],
      "split_rows": ["Top", "Bottom"]
    }
  ]
}
```

* **`faces`** are the physical sides, left to right in the file; their widths must add up to
  `width`. `facing` is the direction a side points: `0` front, `-90` left, `90` right, `180` back
  (the corner uses `-45` / `45` so its edge points at you). The 3D preview folds the image with
  these. If the sides go all the way round and meet, as on the column, the layout is treated as
  closed, so zones and spans can wrap from the right edge of the file to the left.
* **`zones`** (optional) are where images are dropped: rectangles with `x`, `y`, `width`,
  `height` (`y` defaults to 0 and `height` to full height). On a closed layout a zone may run past
  the right edge and continue on the left, like *Sides 4+1* above. Zones must cover the file
  exactly without overlapping. Leave `zones` out for one full-height zone per face.
* **`split_rows`** (optional) is a shortcut that cuts every face into equal rows, named in order.
* **`"mirror": true`** on a face flips that side in the exported file only. Use it for panels
  wired mirrored.
* **`cabinet`** is only used for the optional grid lines (**⋯ → Cabinet grid**). The built-in
  sizes are guesses: 192 × 192 for the booth, 320 × 320 for the column and corner.
* Older files that list the booth's sides under `"zones"` (name, width, facing) still work.
* A broken `layouts.json` never stops the app. Bad entries are skipped with a warning, and the
  built-in layouts are always available.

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

## Changes in 1.4.0

* **Shift-sweep:** hold Shift while dragging and sweep across zones to stretch one image over
  them, with a live highlight. It works on every shape, and on the column it crosses the seam
  using the new wrap pads at each end.
* Shift on its own no longer means "all zones". Use the bar above the image for that.
* Removed the *Column, sides 1+2 / 3+4* and *Column, sides 2+3 / 4+1* layouts, since sweeping
  covers them. Custom layouts with wrapping zones still work in `layouts.json`.
* New tests, including a real-mouse drag that holds the real Shift key across the column's seam.

## Changes in 1.3.0

* New shapes: **Column (4 sides)**, 1280 × 960, and **Corner (2 sides)**, 640 × 1920. Each has
  its own 3D preview and camera buttons.
* Split versions as separate layouts: **Column, sides 1+2 / 3+4**, **Column, sides 2+3 / 4+1**
  (*Sides 4+1* wraps across the file's edges) and **Corner, top/bottom halves** (four quarters).
* Images can span any group of zones that forms a rectangle: neighbouring column sides including
  4+1, the top or bottom half across the corner, or a full-height corner side.
* Tall shapes get a window arrangement with a full-height editor.
* `layouts.json` gains `faces`, rectangular `zones` and `split_rows`. Older files still load.
* The packaged-app self-test (`--smoke-test`) now renders and exports every built-in layout, and
  the real-mouse drag test also drags into the corner's bottom-right quarter.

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
booth/layout.py      faces, zones, spans (incl. wrapping) + built-in shapes + layouts.json
booth/media.py       MediaSource / ImageSource / cache (video plugs in here)
booth/model.py       placements, spans, fit modes, undo/redo
booth/compositor.py  renders the 960×384 output
booth/canvas.py      drop-zone editor
booth/bucket.py      folder thumbnail browser
booth/mockup.py      3D preview of any shape (QPainter, no GPU needed)
booth/mainwindow.py  window, toolbar, export
booth/smoke.py       --smoke-test self-check for packaged builds
tests/               pytest suite (incl. one test per review finding)
.github/workflows/   Windows build on GitHub Actions
build_exe.bat        PyInstaller build + self-test → dist\BoothComposer.exe
run.bat              run from source
```
