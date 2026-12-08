"""Normalize videos for the BrightSign XT1145 (booth/videonorm.py and the Batch page)."""
import hashlib
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

av = pytest.importorskip("av")

from booth import hdr  # noqa: E402
from booth import videonorm as V  # noqa: E402
from clips import bars, flash, make  # noqa: E402
from conftest import pump, wait_for  # noqa: E402

AAC = ("aac", 48000, "stereo")


# ------------------------------------------------------------------ helpers
def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(path, opts=None, out=None, crop_ok=True, **kw):
    opts = opts or V.Options()
    plan = V.analyse(path, opts)
    res = V.process(plan, opts, Path(out or Path(path).parent / "output"), set(), crop_ok, **kw)
    return plan, res


def info(path) -> dict:
    c = av.open(str(path))
    try:
        v = c.streams.video[0]
        vc = v.codec_context
        d = {"codec": vc.name, "profile": vc.profile, "size": (vc.width, vc.height), "pix_fmt": vc.pix_fmt,
             "fps": Fraction(v.average_rate), "trc": vc.color_trc, "colorspace": vc.colorspace,
             "tag": vc.codec_tag, "audio": None}
        if c.streams.audio:
            a = c.streams.audio[0].codec_context
            d["audio"] = (a.name, a.sample_rate, a.layout.nb_channels)
        d["frames"] = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
    finally:
        c.close()
    return d


def flash_and_beep(path) -> tuple[float, float]:
    """Time of the brightest picture and of the first loud sound."""
    c = av.open(str(path))
    lum = [(float(f.time), f.to_ndarray(format="gray").mean()) for f in c.decode(video=0)]
    c.close()
    c = av.open(str(path))
    onset = None
    for f in c.decode(audio=0):
        arr = f.to_ndarray()[0]
        idx = np.nonzero(np.abs(arr) > 0.4)[0]
        if idx.size:
            onset = float(f.time) + idx[0] / f.sample_rate
            break
    c.close()
    return max(lum, key=lambda x: x[1])[0], onset


def corner_marker(i, w, h):
    """Dark grey picture with a red block in the stored top-left corner."""
    img = np.full((h, w, 3), 60, np.uint8)
    img[: h // 4, : w // 4] = (230, 20, 20)
    return img


# ----------------------------------------------------------- copy or convert
def test_clips_that_play_are_copied_untouched(tmp_path):
    fine = make(tmp_path / "fine.mp4", audio=AAC)
    m4v = make(tmp_path / "phone.m4v", audio=AAC)
    plan, res = run(fine)
    assert plan.reasons == [] and plan.crop is None
    assert not res.changed and res.out.name == "fine.mp4" and sha(res.out) == sha(fine)
    _, res = run(m4v)
    assert res.out.name == "phone.mp4" and sha(res.out) == sha(m4v)     # .m4v is MP4 by another name
    assert not list((tmp_path / "output").glob("*.part"))


def test_reasons_for_the_xt1145(tmp_path):
    clips = {
        "av1.webm": dict(codec="libsvtav1", audio=("libopus", 48000, "stereo"), options={"preset": "12"}),
        "mp3.mp4": dict(audio=("libmp3lame", 44100, "stereo")),
        "prores.mov": dict(codec="prores_ks", pix_fmt="yuv422p10le", audio=("pcm_s16le", 48000, "stereo")),
        "slowmo.mp4": dict(fps=120, frames=24, audio=AAC),
        "old.avi": dict(codec="mpeg4", size=(320, 176)),
        "hdr.mov": dict(codec="libx265", pix_fmt="yuv420p10le", hdr="hlg"),
        "sideways.mp4": dict(rotation=-90),
        "vp9.webm": dict(codec="libvpx-vp9", audio=("libopus", 48000, "stereo"),
                         options={"deadline": "realtime", "cpu-used": "8"}),
    }
    got = {}
    for name, kw in clips.items():
        kw.setdefault("frames", 6)
        make(tmp_path / name, **kw)
        got[name] = V.reasons(V.probe(tmp_path / name), V.Options())
    assert got["av1.webm"] == ["AV1 video"]                     # Opus in WebM is fine on the XTx44
    assert got["mp3.mp4"] == ["MP3 audio"]
    assert got["prores.mov"] == ["ProRes video", "4:2:2 colour", "uncompressed audio"]
    assert got["slowmo.mp4"] == ["120 fps (the player tops out at 60)"]
    assert got["old.avi"] == ["AVI files don't play", "MPEG-4 Part 2 video"]
    assert got["hdr.mov"] == ["HDR (HLG / Dolby Vision)"]
    assert got["sideways.mp4"] == ["stored sideways (phone rotation flag 90°)"]
    assert got["vp9.webm"] == []                                 # VP9 + Opus in WebM plays
    off = V.Options(convert_unplayable=False, hdr_to_sdr=False, bake_rotation=False)
    for name in ("mp3.mp4", "hdr.mov", "sideways.mp4"):
        assert V.reasons(V.probe(tmp_path / name), off) == []


def test_reasons_from_stream_details():
    p = V.Probe(path=Path("x.mp4"), ext=".mp4", codec="h264", profile="High", level=51,
                width=3840, height=2160, pix_fmt="yuv420p", fps=Fraction(30), audio=None)
    assert V.reasons(p, V.Options()) == []
    p.fps = Fraction(60)
    assert V.reasons(p, V.Options()) == ["H.264 above 1080p at more than 30 fps"]
    p.codec, p.profile, p.level = "hevc", "Main 10", 153
    assert V.reasons(p, V.Options()) == []
    p.level = 156
    assert V.reasons(p, V.Options()) == ["H.265 level 5.2"]
    p.level, p.width, p.height = 153, 7680, 4320
    assert V.reasons(p, V.Options()) == ["bigger than 4096×2160"]
    p.width, p.height, p.codec, p.profile, p.level, p.fps = 1920, 1080, "h264", "High 4:2:2", 40, Fraction(30)
    assert V.reasons(p, V.Options()) == ["H.264 High 4:2:2 profile"]
    p.profile = "High"
    p.audio = {"codec": "aac", "profile": "HE-AAC", "channels": 2, "rate": 48000, "bit_rate": 64000}
    assert V.reasons(p, V.Options()) == ["HE-AAC audio"]
    p.audio.update(profile="LC", bit_rate=320_000)
    assert V.reasons(p, V.Options()) == ["AAC audio at 320 kbps (max 288)"]
    p.audio.update(bit_rate=256_000)
    assert V.reasons(p, V.Options(max_size="hd")) == []
    p.width, p.height = 2560, 1440
    assert V.reasons(p, V.Options(max_size="hd")) == ["bigger than 1920×1080"]
    p.width, p.height = 1080, 1920                               # upright HD (the tall corner) fits
    assert V.reasons(p, V.Options(max_size="hd")) == []
    p.width, p.height = 1440, 2560
    assert V.reasons(p, V.Options(max_size="hd")) == ["bigger than 1080×1920"]


def test_output_is_h264_mp4_the_player_takes(tmp_path):
    src = make(tmp_path / "av1.webm", "libsvtav1", (320, 180), 30, 15, audio=("libopus", 48000, "stereo"),
               options={"preset": "12"})
    _, res = run(src)
    assert res.changed and res.out.name == "av1.mp4" and not res.error
    d = info(res.out)
    assert (d["codec"], d["profile"], d["pix_fmt"]) == ("h264", "High", "yuv420p")
    assert (d["trc"], d["colorspace"]) == (1, 1)                   # tagged BT.709
    assert d["fps"] == 30 and len(d["frames"]) == 15 and d["audio"] == ("aac", 48000, 2)
    data = res.out.read_bytes()
    assert data.find(b"moov") < data.find(b"mdat")                  # starts playing before it's all read
    assert res.actions[:2] == ["Why: AV1 video", "Converted to H.264 MP4 (320×180, 30 fps)"]
    assert "Sound Opus → AAC" in res.actions


def test_4k_above_30fps_becomes_h265_and_hd_option_scales(tmp_path):
    fast = make(tmp_path / "fast.mov", "prores_ks", (2560, 1440), 60, 3, "yuv422p10le")
    _, res = run(fast)
    d = info(res.out)
    assert d["codec"] == "hevc" and d["profile"] == "Main" and d["size"] == (2560, 1440) and d["tag"] == "hvc1"
    slow = make(tmp_path / "slow.mov", "prores_ks", (2560, 1440), 30, 3, "yuv422p10le")
    _, res = run(slow)
    assert info(res.out)["codec"] == "h264"
    plan, res = run(fast, V.Options(max_size="hd"), out=tmp_path / "hd")
    d = info(res.out)
    assert d["codec"] == "h264" and d["size"] == (1920, 1080) and "Scaled to 1920×1080" in res.actions
    tall = make(tmp_path / "tall.mov", "prores_ks", (1440, 2560), 30, 2, "yuv422p10le")
    _, res = run(tall, V.Options(max_size="hd"), out=tmp_path / "hd")
    assert info(res.out)["size"] == (1080, 1920)


# ----------------------------------------------------------------- picture
@pytest.mark.parametrize("kind,signal,expect", [
    ("hlg", 191, 241),   # HLG 75% = reference white (just under full, to leave room for highlights)
    ("hlg", 97, 109),    # HLG 38% = mid grey
    ("pq", 148, 241),    # PQ 203 nits = reference white
    ("pq", 130, 190),    # PQ 100 nits
])
def test_hdr_comes_out_standard_range(tmp_path, kind, signal, expect):
    src = make(tmp_path / f"{kind}.mov", "libx265", (320, 180), 30, 4, "yuv420p10le",
               picture=lambda i, w, h: np.full((h, w, 3), signal, np.uint8), hdr=kind)
    plan, res = run(src)
    assert plan.reasons == [f"HDR ({hdr.kind(hdr.TRC_HLG if kind == 'hlg' else hdr.TRC_PQ)})"]
    d = info(res.out)
    assert d["trc"] == 1
    centre = d["frames"][0][90, 160].astype(int)
    assert abs(centre - expect).max() <= 6, centre
    assert abs(plan.thumb.getpixel((160, 90))[0] - expect) <= 6     # the review thumbnail too


def test_hdr_tonemap_colours():
    lut16 = lambda v: np.array([[v]], np.uint16)  # noqa: E731
    red = hdr.tonemap(np.dstack([lut16(0xBFFF), lut16(0), lut16(0)]), hdr.TRC_HLG)[0, 0]
    assert red[0] > 240 and red[1] == 0 and red[2] == 0                  # BT.2020 red stays red
    bright = hdr.tonemap(np.full((1, 1, 3), 0xFFFF, np.uint16), hdr.TRC_PQ)[0, 0]
    assert (bright == 255).all()                                          # 10,000 nits rolls off to white
    assert (hdr.tonemap(np.zeros((1, 1, 3), np.uint16), hdr.TRC_HLG) == 0).all()
    def pq(nits):  # SMPTE ST 2084, nits -> 16-bit signal
        m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 32, 3424 / 4096, 2413 / 128, 2392 / 128
        y = (nits / 10000) ** m1
        return round(65535 * ((c1 + c2 * y) / (1 + c3 * y)) ** m2)
    assert abs(hdr.pq_to_nits(np.array([pq(203) / 65535]))[0] - 203) < 1
    grey = [int(hdr.tonemap(np.full((1, 1, 3), pq(n), np.uint16), hdr.TRC_PQ)[0, 0, 0]) for n in (300, 500, 800)]
    assert grey[0] < grey[1] < grey[2] < 255                              # highlights keep their detail


def test_hdr_option_off_copies_but_still_converts_when_needed(tmp_path):
    hlg = make(tmp_path / "hlg.mov", "libx265", (320, 180), 30, 4, "yuv420p10le",
               picture=lambda i, w, h: np.full((h, w, 3), 191, np.uint8), hdr="hlg")
    off = V.Options(hdr_to_sdr=False)
    _, res = run(hlg, off)
    assert not res.changed and sha(res.out) == sha(hlg)                   # the player shows HDR as it is
    mp3 = make(tmp_path / "hlg_mp3.mov", "libx265", (320, 180), 30, 4, "yuv420p10le",
               picture=lambda i, w, h: np.full((h, w, 3), 191, np.uint8), hdr="hlg",
               audio=("libmp3lame", 44100, "stereo"))
    _, res = run(mp3, off)
    assert res.changed and abs(int(info(res.out)["frames"][0][90, 160, 0]) - 241) <= 6  # 8-bit output is SDR


def test_phone_rotation_is_applied(tmp_path):
    src = make(tmp_path / "phone.mov", size=(320, 180), frames=4, picture=corner_marker, rotation=-90, audio=AAC)
    plan, res = run(src)
    assert V.probe(src).rotation == 90 and plan.probe.upright_size == (180, 320)
    d = info(res.out)
    assert d["size"] == (180, 320)
    f = d["frames"][0]
    assert f[10, 170, 0] > 200 and f[10, 170, 1] < 60        # stored top-left shows top-right (90° clockwise)
    assert f[10, 10, 0] < 100 and f[310, 10, 0] < 100
    assert "Rotation applied (90°)" in res.actions


def test_interlaced_footage_is_deinterlaced(tmp_path):
    def fields(i, w, h):
        """A block moving right; the second field is half a frame later, so it sits 20 px further on."""
        img = np.zeros((h, w, 3), np.uint8)
        x = 100 + 40 * i
        img[100:476:2, x:x + 200] = 220
        img[101:476:2, x + 20:x + 220] = 220
        return img

    def comb(frame, i):
        x = 100 + 40 * i                                      # where the two fields disagree
        band = frame[150:420, x + 4:x + 16, 1].astype(float)
        return np.abs(np.diff(band, axis=0)).mean()

    def camcorder(path, interlaced):
        out = av.open(str(path), "w")
        vs = out.add_stream("mpeg2video", rate=25)
        vs.width, vs.height, vs.pix_fmt = 720, 576, "yuv420p"
        vs.codec_context.options = {"flags": "+ildct+ilme"} if interlaced else {}
        for i in range(8):
            f = av.VideoFrame.from_ndarray(fields(i, 720, 576), format="rgb24").reformat(format="yuv420p")
            f.pts = i
            for pkt in vs.encode(f):
                out.mux(pkt)
        for pkt in vs.encode(None):
            out.mux(pkt)
        out.close()
        return path
    src = camcorder(tmp_path / "camcorder.mpg", True)
    assert V.probe(src).interlaced
    _, res = run(src)
    frames = info(res.out)["frames"]
    assert len(frames) == 8 and max(comb(f, i) for i, f in enumerate(frames)) < 30   # no comb lines left
    assert "Deinterlaced" in res.actions
    plain = camcorder(tmp_path / "progressive.mpg", False)   # same picture, not marked interlaced: left alone
    _, res = run(plain, out=tmp_path / "p")
    assert "Deinterlaced" not in res.actions and comb(info(res.out)["frames"][3], 3) > 150


# -------------------------------------------------------------- black bars
def test_letterbox_and_pillarbox_are_found(tmp_path):
    lb = make(tmp_path / "letterbox.mp4", size=(640, 360), frames=20, picture=bars(top=45))
    pb = make(tmp_path / "pillarbox.mp4", size=(640, 360), frames=20, picture=bars(side=80))
    plan = V.analyse(lb, V.Options())
    assert plan.crop == (0, 46, 640, 314)
    L, T, R, B = V.analyse(pb, V.Options()).crop
    assert (T, B) == (0, 360) and 80 <= L <= 84 and 556 <= R <= 560 and (R - L) % 2 == 0
    assert V.analyse(lb, V.Options(detect_crop=False)).crop is None
    sug = plan.suggestion()
    assert sug.crop == plan.crop and sug.size == (640, 360) and sug.thumb.size == (640, 360)
    _, res = run(lb)
    d = info(res.out)
    assert d["size"] == (640, 268)
    assert d["frames"][5][:4].max() > 100 and d["frames"][5][-4:].max() > 100   # no black left at the edges
    _, res = run(lb, out=tmp_path / "declined", crop_ok=False)
    assert not res.changed and sha(res.out) == sha(lb) and res.actions[-1] == "Crop skipped"


def test_bar_edges_are_trimmed_on_big_clips(tmp_path):
    """Analysis looks at a small copy, where the bar edge blurs: the crop trims a little extra."""
    src = make(tmp_path / "big.mp4", size=(1920, 1080), frames=8, picture=bars(top=139, colour=(120, 120, 120)),
               options={"crf": "35"})
    L, T, R, B = V.analyse(src, V.Options()).crop
    assert (L, R) == (0, 1920) and 140 <= T <= 146 and 934 <= B <= 940
    c = av.open(src)
    f = next(c.decode(video=0)).to_ndarray(format="rgb24")
    c.close()
    assert f[T:B, :, :].max(axis=2).min(axis=1).min() > 60       # no dark edge row left inside the crop


def test_crop_turn_and_shrink_together(tmp_path):
    """Sideways phone clip with bars, shrunk for HD: the work happens at the smaller size."""
    def picture(i, w, h):
        img = np.zeros((h, w, 3), np.uint8)
        img[:, 200:w - 200] = (40, 160, 220)
        img[:, 1816:1824] = 255          # a line 3/4 of the way down the picture once upright
        return img
    src = make(tmp_path / "phone.mov", "prores_ks", (2560, 1440), 30, 3, "yuv422p10le", picture=picture,
               rotation=-90)
    opts = V.Options(max_size="hd")
    plan = V.analyse(src, opts)
    L, T, R, B = plan.crop
    assert (L, R) == (0, 1440) and 200 <= T <= 206 and 2354 <= B <= 2360   # bars at top and bottom once upright
    res = V.process(plan, opts, tmp_path / "out", set())
    d = info(res.out)
    w, h = d["size"]
    assert w == 1080 and abs(h - round(1080 * (B - T) / 1440)) <= 2
    f = d["frames"][1]
    for row in (f[1], f[h // 2], f[-2]):                       # coloured from edge to edge, no bars left
        assert row[:, 2].min() > 150
    line = int(np.argmax(f[:, :, 0].astype(int).min(axis=1)))
    assert abs(line - round((1820 - T) * h / (B - T))) <= 3  # nothing stretched or cut off


def test_no_crop_for_dark_scenes_or_slivers(tmp_path):
    def dark_middle(i, w, h):
        img = np.full((h, w, 3), (40, 120, 200), np.uint8)
        img[60:120, 100:220] = 0                              # black object, not bars
        return img

    def night(i, w, h):
        return np.full((h, w, 3), 8, np.uint8)                # a night shot is all near-black
    assert V.analyse(make(tmp_path / "a.mp4", frames=8, picture=dark_middle), V.Options()).crop is None
    assert V.analyse(make(tmp_path / "b.mp4", frames=8, picture=night), V.Options()).crop is None
    assert V.analyse(make(tmp_path / "c.mp4", frames=8, picture=bars(top=1)), V.Options()).crop is None

    def skyline(i, w, h):
        img = np.zeros((h, w, 3), np.uint8)                   # black night sky over a few city lights
        for y in range(100, 176, 4):
            for x in range((y // 4 % 3) * 4 + i, w - 2, 12):
                img[y:y + 2, x:x + 2] = 220
        return img
    assert V.analyse(make(tmp_path / "d.mp4", frames=8, picture=skyline), V.Options()).crop is None


def test_samples_spread_through_the_clip(tmp_path):
    """Phone and web clips have a keyframe every second or more: samples must not all be that keyframe."""
    src = make(tmp_path / "gop.mp4", size=(160, 90), frames=60,
               picture=lambda i, w, h: np.full((h, w, 3), i * 4, np.uint8), options={"g": "60"})
    levels = [round(float(f.mean()) / 4) for f in V.sample_frames(V.probe(src))]
    assert len(set(levels)) == 10 and levels == sorted(levels)
    assert levels[0] <= 6 and levels[-1] >= 51                    # from the start to the end


def test_bars_only_count_when_black_in_every_lit_sample():
    full = np.full((90, 160, 3), 150, np.uint8)
    boxed = full.copy()
    boxed[:20] = boxed[-20:] = 0
    fade = np.zeros_like(full)                                # fades are skipped, not counted as bars
    assert V.detect_bars([boxed, fade, boxed], (320, 180)) == (0, 42, 320, 138)
    assert V.detect_bars([boxed, full], (320, 180)) is None   # one full-frame shot: no bars


# ---------------------------------------------------- frame rate and sound
@pytest.mark.parametrize("fps,frames,expect_fps,expect_frames", [
    (120, 48, 60, 24), (30, 15, 30, 15), (Fraction(30000, 1001), 15, Fraction(30000, 1001), 15),
    (25, 10, 25, 10), (240, 48, 60, 12), ("webm", 30, Fraction(30000, 1001), 30)])
def test_constant_frame_rate(tmp_path, fps, frames, expect_fps, expect_frames):
    def numbered(i, w, h):
        """Picture i lights cell i of an 8 × 8 grid, so each output frame says which picture it is."""
        img = np.full((h, w, 3), 40, np.uint8)
        cw, ch = w // 8, h // 8
        img[(i // 8) * ch:(i // 8 + 1) * ch, (i % 8) * cw:(i % 8 + 1) * cw] = 230
        return img

    def which(f):
        cells = f[:88, :, 1].astype(float).reshape(8, 11, 8, 20).mean(axis=(1, 3))
        return int(np.argmax(cells))
    if fps == "webm":    # WebM keeps times in whole milliseconds: 33, 67, 100, ... must not add frames
        fps = Fraction(30000, 1001)
        src = make(tmp_path / "c.webm", "libvpx", (160, 90), fps, frames, picture=numbered,  # VP8: converted
                   options={"deadline": "realtime", "crf": "4", "b": "2M"})
    else:
        src = make(tmp_path / "c.mov", "prores_ks", (160, 90), fps, frames, "yuv422p10le", picture=numbered)
    _, res = run(src)
    d = info(res.out)
    assert d["fps"] == expect_fps and len(d["frames"]) == expect_frames
    shown = [which(f) for f in d["frames"]]
    every = round(float(Fraction(fps) / expect_fps))
    assert shown == [j * every for j in range(expect_frames)]   # no repeats, no skips
    assert V.output_rate(Fraction(fps)) == expect_fps


def test_output_rate_rounds_to_standard_rates():
    assert V.output_rate(Fraction(2997, 100)) == Fraction(30000, 1001)
    assert V.output_rate(Fraction(59.94)) == Fraction(60000, 1001)
    assert V.output_rate(Fraction(24)) == 24 and V.output_rate(Fraction(50)) == 50
    assert V.output_rate(Fraction(100)) == 50 and V.output_rate(Fraction(144)) == 48


@pytest.mark.parametrize("name,kw", [
    ("mp3.mp4", dict(audio=("libmp3lame", 44100, "stereo"))),
    ("late_video.mp4", dict(audio=("libmp3lame", 48000, "stereo"), video_start=0.5)),
    ("late_sound.mov", dict(codec="prores_ks", pix_fmt="yuv422p10le", audio=("pcm_s16le", 48000, "stereo"),
                            audio_start=0.4)),
    ("av1.webm", dict(codec="libsvtav1", audio=("libopus", 48000, "stereo"), options={"preset": "12"})),
    ("hevc120.mov", dict(codec="libx265", fps=120, frames=240, audio=AAC)),
    ("pcm.mov", dict(codec="prores_ks", pix_fmt="yuv422p10le", audio=("pcm_s16le", 44100, "mono"))),
])
def test_sound_stays_in_sync(tmp_path, name, kw):
    fps = kw.get("fps", 30)
    frames = kw.pop("frames", 60)
    at = round((1.0 - kw.get("video_start", 0.0)) * fps)    # the picture that goes with the beep at 1 s
    src = make(tmp_path / name, size=(160, 90), frames=frames, picture=flash(at), beep_at=1.0, **kw)
    _, res = run(src)
    assert res.changed and not res.error
    pic, beep = flash_and_beep(res.out)
    assert beep is not None and abs(pic - beep) < 0.02, (pic, beep)


def test_sound_formats(tmp_path):
    cases = {
        "mono.mov": (("pcm_s16le", 44100, "mono"), ("aac", 48000, 1), "Sound uncompressed → AAC"),
        "surround.mov": (("pcm_s16le", 48000, "5.1"), ("aac", 48000, 2), "Sound uncompressed → AAC"),
        "mp3.avi": (("libmp3lame", 44100, "stereo"), ("aac", 48000, 2), "Sound MP3 → AAC"),
        "aac.mov": (AAC, ("aac", 48000, 2), "Sound kept (AAC)"),
    }
    for name, (audio, expect, note) in cases.items():
        codec = "mpeg4" if name.endswith(".avi") else "prores_ks"
        pix = "yuv420p" if codec == "mpeg4" else "yuv422p10le"
        src = make(tmp_path / name, codec, (160, 96), 30, 10, pix, audio=audio, beep_at=0.1)
        _, res = run(src)
        assert info(res.out)["audio"] == expect and note in res.actions, (name, res.actions)
        c = av.open(str(res.out))
        loud = max(float(np.abs(f.to_ndarray()).max()) for f in c.decode(audio=0))
        c.close()
        assert loud > 0.3, name                                  # the sound is really there
    silent = make(tmp_path / "silent.mov", "prores_ks", (160, 96), 30, 5, "yuv422p10le")
    _, res = run(silent)
    assert info(res.out)["audio"] is None and not res.error


# ------------------------------------------------------- files and failures
def test_cancel_leaves_no_partial_file(tmp_path):
    src = make(tmp_path / "long.mov", "prores_ks", (320, 180), 30, 90, "yuv422p10le", audio=AAC)
    seen = []
    _, res = run(src, progress=seen.append, cancel=lambda: bool(seen))
    assert res.error == "Stopped" and seen
    assert not list((tmp_path / "output").iterdir())


def test_failed_copy_keeps_the_old_result(tmp_path, monkeypatch):
    import shutil
    src = make(tmp_path / "fine.mp4", size=(160, 96), frames=4)
    _, first = run(src)
    before = sha(first.out)
    real = shutil.copy2

    def disk_full(a, b, **kw):
        Path(b).write_bytes(Path(a).read_bytes()[:100])
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(shutil, "copy2", disk_full)
    _, res = run(src)
    monkeypatch.setattr(shutil, "copy2", real)
    assert "No space left" in res.error
    assert sha(first.out) == before and not list(first.out.parent.glob("*.part"))


def test_broken_and_shared_names(tmp_path):
    (tmp_path / "broken.mp4").write_bytes(b"\0" * 2048)
    (tmp_path / "notes.txt").write_text("not a clip")
    make(tmp_path / "party.mov", "prores_ks", (160, 96), 30, 3, "yuv422p10le")
    make(tmp_path / "party.mp4", size=(160, 96), frames=3)
    files = V.gather(tmp_path)
    assert [f.name for f in files] == ["broken.mp4", "party.mov", "party.mp4"]
    from booth.normalize import shared_stems
    shared = shared_stems(files)
    results = {f.name: V.process(V.analyse(f, V.Options()), V.Options(), tmp_path / "out", shared) for f in files}
    assert results["broken.mp4"].error and results["broken.mp4"].out is None
    assert results["party.mov"].out.name == "party (mov).mp4"
    assert results["party.mp4"].out.name == "party (mp4).mp4"


def test_rerun_waits_for_an_open_result(tmp_path):
    """Windows won't replace a file that's open (the Compose page lets go of idle clips after a second)."""
    import threading
    copy = make(tmp_path / "a.webm", "libvpx-vp9", (160, 96), 30, 4, options={"deadline": "realtime"})
    mp3 = make(tmp_path / "b.mp4", size=(160, 96), frames=4, audio=("libmp3lame", 44100, "stereo"))
    for src in (copy, mp3):
        _, first = run(src)
        reader = av.open(str(first.out))
        threading.Timer(0.5, reader.close).start()          # let go shortly, like the app does
        _, again = run(src)
        assert not again.error and again.out == first.out, again.error
        assert not list(first.out.parent.glob("*.part"))
    reader = av.open(str(first.out))                         # never let go: a clear error, nothing lost
    try:
        _, stuck = run(mp3)
    finally:
        reader.close()
    if stuck.error:                                          # Windows (and the Windows rule in conftest)
        assert "open in another program" in stuck.error and first.out.exists()
    assert not list(first.out.parent.glob("*.part"))


# --------------------------------------------------------------- the page
def wait_idle(qapp, panel, timeout=60):
    return wait_for(qapp, lambda: not panel.busy, timeout=timeout)


def test_video_page_review_flow(qapp, window, tmp_path):
    src = tmp_path / "clips"
    src.mkdir()
    make(src / "b_letterbox.webm", "libsvtav1", (640, 360), 30, 20, picture=bars(top=45),
         audio=("libopus", 48000, "stereo"), options={"preset": "12"})
    make(src / "a_pillar.mp4", size=(640, 360), frames=20, picture=bars(side=80), audio=AAC)
    make(src / "fine.mp4", size=(320, 180), frames=10, audio=AAC)
    make(src / "mp3.mp4", size=(320, 180), frames=10, audio=("libmp3lame", 44100, "stereo"))
    window.open_batch_for(str(src), "videos")
    p = window.batch.videos
    assert window.on_batch and window.batch.stack.currentWidget() is p
    assert p.folder() == src and "4 clips" in p.count_label.text()
    p.start()
    assert wait_for(qapp, lambda: p._phase == "review" and p._queued == 0, timeout=60)
    assert [c.sug.path.name for c in p.cards] == ["a_pillar.mp4", "b_letterbox.webm"]
    assert (src / "output" / "fine.mp4").exists() and (src / "output" / "mp3.mp4").exists()   # didn't wait
    assert not (src / "output" / "a_pillar.mp4").exists()
    a, b = p.cards
    assert "black bars" in a.crop.text() and b.findChild(type(p.status), "dim") is not None
    a.set_all(False)                                                 # keep the pillarbox
    p.write_reviewed()
    assert wait_idle(qapp, p) and p._phase == "done" and not p.cards
    out = src / "output"
    assert sha(out / "a_pillar.mp4") == sha(src / "a_pillar.mp4")
    assert info(out / "b_letterbox.mp4")["size"] == (640, 268)       # AV1 converted and cropped
    log = p.log.toPlainText()
    assert "a_pillar.mp4: copied unchanged (crop skipped)" in log
    assert "Done: 2 converted, 2 copied unchanged, 0 errors." in log
    assert p.progress.value() == p.progress.maximum()


def test_video_page_size_option_and_stop(qapp, window, tmp_path):
    src = tmp_path / "clips"
    src.mkdir()
    for i in range(3):
        make(src / f"c{i}.mov", "prores_ks", (640, 360), 30, 120, "yuv422p10le", audio=AAC)
    p = window.batch.videos
    p.size_box.setCurrentIndex(p.size_box.findData("hd"))
    assert window.settings.value("batch/video/max_size") == "hd" and p.options().max_size == "hd"
    p.set_folder(str(src))
    p.start()
    assert not p.size_box.isEnabled()
    assert wait_for(qapp, lambda: p._current is not None, timeout=60)
    assert "Converting c" in p.status.text()
    p.stop()
    assert not p.busy and p.start_btn.isEnabled() and p.size_box.isEnabled()
    pump(qapp, 1.5)
    out = src / "output"
    assert not list(out.glob("*.part"))
    assert len(list(out.glob("*.mp4"))) < 3


def test_quit_asks_while_converting(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    src = tmp_path / "clips"
    src.mkdir()
    make(src / "c.mov", "prores_ks", (640, 360), 30, 300, "yuv422p10le")
    p = window.batch.videos
    p.set_folder(str(src))
    p.start()
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.No))
    window.close()
    assert asked and "still running" in asked[0] and window.isVisible() and p.busy
    p.stop()
