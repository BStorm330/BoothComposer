# Booth Composer

A Windows desktop tool for building images and videos for LED objects that have several sides
but are programmed as one screen: the DJ booths, 4-sided columns and outside corners. You drop a
separate image or video onto each side (or let one span sides), preview it on a 3D model of the
object and export the finished PNG, JPG or MP4 at the exact resolution. The **Batch** tab has tools
that work on whole folders: normalizing images and videos so the LED player takes them, and a
photo carousel that moves photos round the column.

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
to also get a GitHub Release with `BoothComposer.exe` attached (and a zip with the exe and this
README).

**Option B: build it on a Windows PC.** With
[Python 3.10+](https://www.python.org/downloads/) installed (tick *Add python.exe to PATH*),
double-click **`build_exe.bat`**. A few minutes later, `dist\BoothComposer.exe` is ready and has
passed its self-test. It's a single self-contained file: copy it anywhere, including to machines
without Python. It needs no other files; settings are kept in Windows' own settings store.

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

### Video

![Videos playing in the booth](docs/video.png)

* **Drop videos like images.** MP4, MOV, M4V, MKV, WebM, AVI, WMV, MPG and MTS files show in the
  bucket with a ▶ mark and their length. They go into zones, spans, Shift-sweeps and the column
  wrap exactly like images, and use the same fit modes and flip. Mix stills and videos freely.
* **Play bar.** When any zone holds a video, a bar appears under the editor: **Play / Pause**
  (Space), drag to scrub, **Home** to jump to the start, and the export **frame rate** (24, 25,
  29.97, 30, 50, 59.94 or 60 fps; 30 by default). The 3D preview plays along.
* **Timing.** The piece is as long as its longest clip. Every clip starts at 0:00 together, shorter
  clips loop, and stills stay up the whole time.
* **Export (Ctrl+E)** offers **MP4** when there's video: H.264 (High profile, 4:2:0), BT.709
  colours, limited range, high quality (CRF 16), a keyframe every 2 seconds, no audio. Mirrored
  faces are applied to every frame, as with images. A progress window shows the frame count and
  has Cancel. Nothing is written until the export finishes, so cancelling never leaves a broken
  file or overwrites an older one. The same dialog can still save a PNG/JPG of the current frame,
  and **Copy image** copies the current frame.
* **Smooth preview, exact export.** While playing, clips are decoded ahead on background threads.
  A slow PC skips preview frames rather than freezing the window. The export renders every frame
  exactly, so it may take longer than real time on a slow PC but never drops frames.
* **Colours and rotation.** Phone clips are turned upright. Each clip is read with the colour
  matrix it is tagged with; untagged clips get what players assume (BT.709 for HD, BT.601 for SD).
* **Edit clips in place.** A paused clip's file is closed about a second after it was last read,
  and immediately when you switch to another app. You can re-render the clip over the same file;
  the app notices and reloads it. While playing, the files are in use, and Windows may refuse to
  save over them, so pause first.
* H.264 needs an even width and height. All built-in layouts are even; a custom odd-sized layout
  can still export images.

## Batch page

The tabs at the top switch between **Compose** (the editor) and **Batch** (tools that work on a
whole folder). The Compose toolbar and its shortcuts are off while you're on Batch.

![Batch page with the review grid](docs/batch.png)

### Normalize images for the LED player

Makes every image in a folder playable. This replaces the standalone `image_formatter.py` script:
same rules, with the fixes below, and nothing to install.

| The player accepts | |
|---|---|
| BMP | 8, 16, 24 or 32 bit |
| PNG | 8, 16 or 24 bit, no transparency |
| JPEG | RGB only |
| Size | at most 4096 × 2160 |

1. Pick the folder: **Browse…**, type or paste a path, **Use bucket folder**, or right-click in the
   media bucket and choose **Normalize images in this folder…** (or in a subfolder).
2. Results go to an `output` folder inside it (**Change…** to pick another). Originals are never
   changed, and every file ends up in the output, including copies of ones that were already
   fine. Running again overwrites the previous results. If two files share a name (`photo.heic`
   and `photo.jpg`), their outputs are `photo (heic).jpg` and `photo (jpg).jpg`.
3. Tick the processes you want (remembered next time) and press **Start**:
   * **Convert to BMP / PNG / JPEG.** Photos (HEIC, WebP, TIFF, JPEG 2000, CMYK or greyscale JPEG)
     become RGB JPEG. Graphics, palettes, 1-bit and deep-colour PNGs become 24-bit PNG.
     Anything with real transparency becomes 32-bit BMP. Transparency where every pixel is
     opaque is dropped, so the file stays PNG.
   * **Convert colour profiles to sRGB.** LED players ignore profiles, so Display P3 phone photos,
     Adobe RGB and CMYK files would otherwise look washed out or wrong.
   * **Apply EXIF rotation** to the pixels.
   * **Suggest rotations from faces** and **Suggest cropping black borders**: these go to review.
   * **Downscale** to fit 4096 × 2160.
4. Files that need no decision are written straight away. Rotation and crop suggestions collect in
   the **Review** grid, each showing before → after. Everything starts ticked: untick what you
   don't want (or **Untick all**), then **Write reviewed files**. You can start reviewing while the
   rest of the folder is still being analysed.
5. **Open output in bucket** jumps back to Compose with the results in the bucket, ready to drag
   into zones. The **Log** tab lists what happened to every file.

The face check uses OpenCV's YuNet model, which ships inside the app (no download, works
offline). If no face is found at any angle there's no suggestion, which keeps landscapes, logos
and pets from being "corrected". The border check treats near-black edges as bars, so a photo or
gradient with a very dark edge can get a crop suggestion. That's why crops go to review.

Fixed compared with `image_formatter.py` 1.0.0:
* 48-bit and 64-bit PNGs were copied as "unchanged" (Pillow reads them as ordinary RGB). The real
  bit depth is now read from the file.
* 16-bit greyscale TIFFs came out pure white. They're now scaled to 8 bits.
* Colour profiles were dropped and never converted. They're now converted to sRGB.
* A typed or pasted folder sent its output to the previous folder. The output now follows the folder.
* Up to ~33 full-size photos were held in memory while waiting for an answer. Now each of the 3
  workers holds one, and files waiting for review keep only a thumbnail.
* Stop left a background thread stuck. Stopping is now clean, and you can start again straight away.
* The face check turned full-size photos three times before shrinking them. It now shrinks first.
* Re-running piled up "(1)" copies. It now overwrites the previous output.
* Grey + transparency PNGs counted as supported though the spec says no alpha.

### Normalize videos for the LED player

Makes every clip in a folder play on the BrightSign XT1145. Phone videos and social downloads
usually play already; the ones that don't are iPhone HDR, clips stored sideways, AV1/VP8 WebM
downloads, old AVI/WMV/MPG files, 120/240 fps slow motion, and pro formats like ProRes.

![Normalize videos](docs/batch_video.png)

| The XT1145 plays | |
|---|---|
| Video | H.264 (Main, High), H.265 (Main, Main 10, up to level 5.1), VP9 |
| Picture | 4:2:0, 8 or 10 bit, up to 4096 × 2160 at 60 fps |
| Files | .mp4 .mov .mkv .webm .ts |
| Sound | AAC up to 288 kbps; Opus in WebM |

It works like the image tool (same folder, output, review and log), with these differences:

* **Clips that already play are copied untouched**, byte for byte. `.m4v` files are copied as `.mp4`.
* **Everything else becomes an H.264 MP4**: High profile, 8-bit 4:2:0, BT.709 colour, a steady
  frame rate, and AAC sound at 48 kHz. The file can start playing before it's fully read
  ("fast start"). 4K clips above 30 fps become H.265 instead: several BrightSign models stop at
  4K30 for H.264, and BrightSign doesn't publish H.264 4K limits for the XT1145.
* **The sound always stays.** AAC is kept as it is. MP3, Opus, AC-3, PCM, FLAC and so on are
  converted to AAC (stereo at 256 kbps, mono at 128 kbps). Surround is mixed down to stereo for
  the TVs and the house sound system. Picture and sound stay in sync, including clips where the
  sound starts before or after the picture.
* Options (remembered next time):
  * **Convert clips the player can't take**: codec, file type, 4:2:2/4:4:4 colour, over 60 fps
    (120 → 60, 240 → 60), or sound the player won't take.
  * **Convert HDR to standard range**: iPhone 12 and later record Dolby Vision HDR by default (it
    plays as HLG), and HDR10 clips use PQ. On LED walls and most TVs these look flat and washed out.
    The conversion keeps whites bright, gives highlights up to 1000 nits their own shades instead of
    flat white, and converts the wider BT.2020 colours to BT.709. With this off, HDR clips that
    otherwise play are copied as they are. Clips that are converted for another reason always come
    out standard range.
  * **Fix phone clips stored sideways**: phones often store video sideways with a "rotate when
    playing" flag. The clip is written upright instead.
  * **Suggest cropping black bars**: letterbox, pillarbox (portrait phone video on a 16:9 canvas)
    or both. About ten frames from across the clip are checked, and a row or column only counts as
    a bar if it's black in all of them, so a dark scene isn't mistaken for bars. Crops go to review.
  * **Largest size**: 4K (4096 × 2160) or HD (1920 × 1080). HD is a lot faster to convert and gives
    smaller files, and the LED objects have fewer pixels than HD anyway; keep 4K for clips that
    also go to 4K TVs. HD also allows an upright 1080 × 1920 clip (the tall corner). The size
    limit applies to clips converted for another reason too, and clips bigger than the limit are
    always converted.
* Camcorder, TV and DVD footage that's interlaced is deinterlaced when converted.
* Files that need no decision convert in the background while you review the rest. Crop cards say
  **Also: …** when the clip is converted anyway (unticking the crop then only skips the crop).
  The status line shows which clip is converting and how far along it is.
* 4K conversion is slow, 4K HDR especially (on a 2-core test machine about 5 frames a second;
  the HD setting made the same clip about 3 times faster). Stop is safe at any point: no
  half-written files are left behind, and files already written stay. Closing the app asks first
  while a conversion is running.

### Photo carousel

Moves a folder of photos round the column (or any layout) for the player. Pick the folder (or
right-click it in the media bucket: **Photo carousel from this folder…**), choose what to make and
press **Start**. The preview shows the pictures as they're made.

![Photo carousel](docs/batch_carousel.png)

**Make** (what comes out, in a `carousel` folder next to the photos):

* **Video: photos move from side to side** (the default): one MP4 that loops seamlessly. Each
  photo starts on side 1, slides (or crossfades) to side 2, 3, 4 and then off, with the next photo
  following it onto side 1. On the column, a photo leaving side 4 carries on round the corner.
  With 40 photos, 3 s still and a 0.7 s slide, the video is 2 min 28 s.
* **Images: photos move from side to side**: the same steps as numbered still images
  (`Column (4 sides) carousel 001.jpg`, …), one per photo, for the player's own slideshow. Image 2
  shows photo 2 on side 1, photo 1 on side 2 and so on.
* **Images: each photo on one side only**: one photo per side, each photo used once (40 photos make
  10 images on the column). If the photos don't divide evenly, the last image is topped up with
  photos from the start.

The other settings (all remembered):

* **Layout**: the column is chosen first. Any layout works, and **All layouts (one of each)** makes
  one for every layout. The booth goes left side → front → right side.
* **Path** (only for layouts with top and bottom rows, like the corner halves):
  * **Bottom row, then top row** (the default): side 1 bottom → side 2 bottom → off the right
    edge, in again at the left of side 1 top → side 2 top → off. Everything slides left to right.
  * **Top row, then bottom row**: the same, starting on the top row.
  * **Both rows at once**: two photos travel side by side, one along each row. The video is half
    as long, because two new photos come in at every step.
  * **Both rows at once, opposite ways**: the top row moves left to right, the bottom row right to
    left.
  * **Up each side in turn**: side 1 bottom → side 1 top → side 2 bottom → side 2 top, everything
    sliding upwards.
  * **Snake**: along the top, down, and back along the bottom (the 1.8.0 behaviour).
* **Order**: **Shuffle** (a new order every run, the default), **File name** (IMG_2 before IMG_10)
  or **Date taken** (from the camera's EXIF, else the file's date).
* **Direction**: side 1 → 4, or the other way round (the whole route backwards).
* Video only: **Transition** (Slide or Crossfade), **Still for** (3 s), **Transition time** (0.7 s)
  and **Frame rate** (30 or 60 fps; 60 makes slides smoother and the file bigger).

Photos are **stretched to fill** each side, whatever their shape, so the whole photo is always
visible. On a 320 × 960 column side that squeezes landscape photos a lot. Cropping to faces or
subjects could be added later. Phone photos are turned upright, HEIC works, and colour profiles
are converted to sRGB, as in the normalize tool.

Moving round needs at least one photo per side (4 for the column), so no photo is ever on two
sides at once. When you run it again, the images from the last run go to the Recycle Bin once the
new ones are ready, so the folder never mixes old and new numbered images. Nothing else in the
folder is touched. Stop is
safe: the file being made is discarded, and earlier results stay as they were.

## Changing or adding layouts (optional `layouts.json`)

The app doesn't need this file: all the shapes above are built into the .exe. It's only for
adding a new shape or changing one (a different panel size, a mirrored side) without a new build.
Create `layouts.json` in `%APPDATA%\BoothComposer\` (paste that into Explorer's address bar), then
restart the app. That keeps the .exe a single file you can move around; a `layouts.json` next to
the .exe is read too. A layout with the same name as a built-in one replaces it.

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

## How video works inside

* `booth/video.py`: `VideoSource` (PyAV / FFmpeg) gives exact frames for export and scrubbing, and
  live frames from a read-ahead thread while playing. It decodes frames just big enough for the
  layout. `Mp4Writer` writes the H.264 file. Without PyAV the app still runs, with stills only.
* `booth/compositor.py`: `render(comp, t, live)` draws every zone at time `t`, and `duration(comp)`
  gives the length (the longest clip).
* `booth/transport.py`: the play bar. `booth/mainwindow.py` runs the clock and the export.
* Ideas for later: per-clip start offset, trim, speed and "play once", and other export formats
  (ProRes is already in the bundled FFmpeg).
* Licence note: the packaged app includes FFmpeg built with x264 and libheif built with x265, both
  GPL-licensed. That's no issue for in-house use. If you ever distribute the .exe outside your
  company, GPL terms apply. The YuNet face model is MIT-licensed (`assets/models/LICENSE-yunet.txt`).

## Tests

```
pip install -r requirements.txt pytest
python -m pytest tests
```

`tests/test_review_findings.py` has one regression test per issue from the December 2026 review.
`tests/test_batch.py` covers the Batch page and every normalize rule and fix above.
`tests/test_videonorm.py` covers the video tool: what gets copied and why the rest is converted, HDR
values, rotation, deinterlacing, black-bar detection, steady frame rates (each output frame checked),
sound formats and sync, Stop and failures, and the page itself. Its test clips are made on the fly
by `booth/testclips.py`, which the packaged self-test uses too.
`tests/test_carousel.py` covers the carousel: the walk and slide direction on every layout (wrapping
zones and mirrored faces included), that every photo visits every side once, the order options,
upright/stretched photos, the images and video it writes (each checked side by side), stopping,
and the page.
`tests/test_video.py` covers video: exact frames, looping, colours both ways, rotation, playback
that never blocks the window, MP4 export (frame count, mirrors, cancel) and video in the bucket.
`tests/test_real_drag.py` drags with a real mouse pointer under Xvfb. It needs Linux, `xvfb-run` and
`pip install python-xlib`, and is skipped elsewhere.
Each was checked by putting the bug back and watching its test fail.

## Changes in 1.8.1

* Photo carousel: a **Path** setting for layouts with top and bottom rows. The corner halves now
  go side 1 bottom → side 2 bottom → side 1 top → side 2 top by default, with everything sliding
  left to right. Other paths: top row first, both rows at once (same way or opposite ways), up
  each side, or the old snake.
* `layouts.json` is no longer shipped: the .exe is a single self-contained file and all the shapes
  are built in. The file is still read if you create one to add your own shape.

## Changes in 1.8.0

* **Photo carousel**, the third Batch tool: moves a folder of photos round the column (or any
  layout) as a looping video with slides or crossfades, as numbered images where each photo visits
  every side, or as images with one photo per side. Order (shuffle, file name, date taken),
  direction, timing and frame rate are settings. See *Photo carousel* above.
* Right-click a folder in the media bucket: **Photo carousel from this folder…**.

## Changes in 1.7.0

* **Normalize videos for the LED player**, the second Batch tool. Clips that play on the XT1145
  are copied untouched; the rest become H.264 MP4 with the sound kept: iPhone HDR to standard
  range, sideways phone clips turned upright, black bars cropped (you review), 120/240 fps to 60,
  interlaced footage deinterlaced, AV1/VP8/WMV/AVI/MPG/ProRes and other formats converted, and an
  HD size limit for faster, smaller files. See *Normalize videos* above.
* Right-click in the media bucket now offers **Normalize images…** and **Normalize videos…** for
  the folder (or a subfolder).
* Review cards list anything else that happens to the file (**Also: …**), and the progress bar
  moves while files wait for review.
* Closing the app while a batch tool is running asks first.
* The packaged self-test also normalizes a folder of clips (AV1 + Opus, iPhone HDR shot upright,
  letterbox) and checks the sound sync.

## Changes in 1.6.0

* **Batch page** (tabs at the top) with the first tool: **Normalize images for the LED player**, built
  from `image_formatter.py` with its bugs fixed, a review grid instead of one pop-up per image,
  and HEIC/OpenCV/face model bundled. See *Batch page* above.
* Right-click in the media bucket → **Normalize this folder…**.
* The packaged self-test now also normalizes a folder (HEIC, CMYK, transparency, downscale, crop).

## Changes in 1.5.0

* **Video.** Drop videos into zones, spans and sweeps like images, play and scrub them in the
  editor and 3D preview, and export an H.264 MP4 at 24–60 fps. Stills and videos mix freely; the
  longest clip sets the length and shorter ones loop. See *Video* above.
* Bucket thumbnails keep their shape. Very wide or tall files used to squeeze the other
  thumbnails and cut off their names.
* `run.bat` installs new requirements (PyAV) into an existing set-up automatically.
* Paused clips let go of their files, so other programs can save over them (Windows refuses to
  replace a file that's open).
* The packaged self-test now also writes, plays, scrubs and exports a clip.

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
booth/media.py       MediaSource / ImageSource / cache
booth/video.py       VideoSource (PyAV/FFmpeg), read-ahead playback, MP4 writer
booth/transport.py   play / scrub bar
booth/batchpage.py   Batch page: tool list, Normalize images / videos panels, review grid
booth/normalize.py   image normalize rules (from image_formatter.py, with fixes)
booth/videonorm.py   video normalize rules for the BrightSign XT1145
booth/hdr.py         HDR (HLG / PQ) to standard range
booth/testclips.py   makes small test clips (tests and the packaged self-test)
booth/carousel.py    photo carousel: the walk, slides and fades, images and video
booth/carouselpage.py  the Photo carousel tool on the Batch page
booth/facedetect.py  face-based rotation check (OpenCV YuNet)
assets/models/       the YuNet face model (MIT licence)
booth/model.py       placements, spans, fit modes, undo/redo
booth/compositor.py  renders the output at any time t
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
