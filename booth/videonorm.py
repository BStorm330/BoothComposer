"""Normalize videos for the BrightSign XT1145 (batch tool).

What the XT1145 (Series 4, XTx44) plays, per BrightSign's video specs:
    video     H.264 (Main/High), H.265 (Main/Main 10) or VP9; 4:2:0, 8 or 10 bit
    size      up to 4096 x 2160 at 60 fps
    container MP4, MOV, MKV, WebM, TS
    audio     AAC up to 288 kbps (Opus only inside WebM)

Clips that already fit are copied untouched. The rest are converted to an
MP4 that every BrightSign model plays: H.264 High, 8-bit 4:2:0 BT.709,
constant frame rate, AAC audio. 4K above 30 fps is written as H.265 Main
instead: BrightSign caps H.264 at 4K30 on several models and doesn't give
H.264 4K limits for the XT1145. On the way:

* HDR (iPhone Dolby Vision/HLG, HDR10) is converted to standard range (hdr.py),
* phone clips stored sideways get the rotation applied to the pixels,
* black bars (letterbox/pillarbox) are cropped when you approve it,
* frame rates above 60 are divided down (120 -> 60, 240 -> 60), clips above the
  size limit (4K, or HD when chosen) are scaled down,
* interlaced camcorder/TV/DVD footage is deinterlaced,
* the sound is kept and stays in sync: AAC as it is, anything else becomes AAC.
"""
from __future__ import annotations

import math
import shutil
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import hdr
from .normalize import FileResult, Suggestion, _replace, output_path

try:
    import av
    from av.video.reformatter import ColorRange, Colorspace, Interpolation
    from .video import _matrix, _range
    AVAILABLE = True
except Exception:  # pragma: no cover
    av = None
    AVAILABLE = False

INPUT_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".asf", ".flv", ".f4v", ".3gp", ".3g2",
    ".mts", ".m2ts", ".ts", ".mpg", ".mpeg", ".vob", ".ogv", ".mxf", ".dv",
}
PLAYABLE_CONTAINERS = {".mp4", ".mov", ".mkv", ".webm", ".ts"}
MP4_ALIASES = {".m4v"}             # MP4 under another name: copied as .mp4
SIZES = {"4k": (4096, 2160), "hd": (1920, 1080)}
MAX_FPS = 60.5
AAC_MAX_BITRATE = 288_000
HD_PIXELS = 1920 * 1088            # above this, H.264 is kept to 30 fps (H.265 for faster 4K)
STANDARD_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
                  Fraction(50), Fraction(60000, 1001), Fraction(60)]
CODEC_NAMES = {"av1": "AV1", "libdav1d": "AV1", "prores": "ProRes", "dnxhd": "DNxHD", "mpeg4": "MPEG-4 Part 2",
               "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-1", "wmv1": "WMV", "wmv2": "WMV", "wmv3": "WMV",
               "vc1": "VC-1", "msmpeg4v3": "DivX 3", "flv1": "Flash", "theora": "Theora", "vp8": "VP8",
               "mjpeg": "Motion JPEG", "cfhd": "CineForm", "hap": "HAP", "h263": "H.263", "dvvideo": "DV"}
AUDIO_NAMES = {"mp3": "MP3", "ac3": "Dolby Digital", "eac3": "Dolby Digital Plus", "opus": "Opus",
               "vorbis": "Vorbis", "flac": "FLAC", "alac": "Apple Lossless", "pcm": "uncompressed",
               "amr": "AMR", "wma": "WMA", "dts": "DTS", "aac": "AAC"}
BAR_LEVEL = 24          # 0-255: at or below counts as black (video black is noisy)
BAR_RATIO = 0.98        # a row/column must be this black in every sample
EPS = 1e-6


@dataclass
class Options:
    convert_unplayable: bool = True  # codec, container, audio or frame rate the player can't take
    hdr_to_sdr: bool = True
    bake_rotation: bool = True       # convert clips that are only "sideways" because of a phone flag
    detect_crop: bool = True
    max_size: str = "4k"             # "4k" (4096 x 2160) or "hd" (1920 x 1080)


@dataclass
class Probe:
    path: Path
    ext: str = ""
    codec: str = ""
    profile: str = ""
    level: int = 0
    width: int = 0          # as stored
    height: int = 0
    pix_fmt: str = ""
    fps: Fraction = Fraction(30)
    duration: float = 0.0
    trc: int = 0
    rotation: int = 0       # clockwise degrees needed to show it upright
    sar: float = 1.0
    interlaced: bool = False  # camcorder / TV / DVD footage
    audio: dict | None = None
    error: str | None = None

    @property
    def display_size(self) -> tuple[int, int]:
        """Stored size with square pixels (anamorphic clips widened)."""
        w = round(self.width * self.sar) if abs(self.sar - 1) > 1e-3 else self.width
        return max(2, w), max(2, self.height)

    @property
    def upright_size(self) -> tuple[int, int]:
        w, h = self.display_size
        return (h, w) if self.rotation in (90, 270) else (w, h)


@dataclass
class Plan:
    """What analysis decided for one clip."""
    probe: Probe
    reasons: list[str] = field(default_factory=list)   # why it must be converted
    crop: tuple | None = None                          # suggested crop (upright coordinates)
    thumb: object = None                               # PIL image of a typical frame, upright

    def suggestion(self) -> Suggestion:
        return Suggestion(path=self.probe.path, size=self.probe.upright_size, crop=self.crop,
                          thumb=self.thumb, notes=list(self.reasons))


def gather(folder) -> list[Path]:
    root = Path(folder)
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir()
             if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in INPUT_EXTENSIONS]
    return sorted(files, key=lambda p: p.name.lower())


# ------------------------------------------------------------------- probing
def _codec_name(name: str) -> str:
    return CODEC_NAMES.get(name, name.upper() if name else "unknown")


def _audio_name(name: str) -> str:
    for prefix, label in AUDIO_NAMES.items():
        if name.startswith(prefix):
            return label
    return name.upper() or "unknown"


def probe(path) -> Probe:
    p = Probe(path=Path(path), ext=Path(path).suffix.lower())
    if not AVAILABLE:
        p.error = "video support isn't installed"
        return p
    try:
        c = av.open(str(path))
    except Exception as exc:
        p.error = f"Can't read: {exc}"
        return p
    try:
        if not c.streams.video:
            p.error = "No video track"
            return p
        vs = c.streams.video[0]
        cc = vs.codec_context
        p.codec, p.profile, p.level = cc.name or "", cc.profile or "", int(cc.level or 0)
        p.width, p.height, p.pix_fmt = cc.width, cc.height, cc.pix_fmt or ""
        rate = vs.average_rate or vs.guessed_rate or vs.base_rate
        p.fps = Fraction(rate).limit_denominator(1001) if rate and float(rate) > 0 else Fraction(30)
        if vs.duration:
            p.duration = float(vs.duration * vs.time_base)
        elif c.duration:
            p.duration = c.duration / 1_000_000
        p.trc = int(cc.color_trc or 0)
        sar = vs.sample_aspect_ratio or cc.sample_aspect_ratio
        p.sar = float(sar) if sar and float(sar) > 0 else 1.0
        try:
            for f in c.decode(vs):  # rotation and colour tags arrive with the frames
                rot = getattr(f, "rotation", 0) or 0
                p.rotation = int(round(-float(rot) / 90.0)) * 90 % 360
                p.trc = p.trc or int(f.color_trc or 0)
                p.width, p.height = p.width or f.width, p.height or f.height
                p.pix_fmt = p.pix_fmt or f.format.name
                p.interlaced = bool(getattr(f, "interlaced_frame", False))
                break
        except Exception as exc:
            p.error = f"Can't decode the video: {exc}"
            return p
        if c.streams.audio:
            streams = list(c.streams.audio)
            a = next((s for s in streams if s.disposition & 1), streams[0])  # the default track
            ac = a.codec_context
            p.audio = {"codec": ac.name or "", "profile": ac.profile or "",
                       "channels": ac.layout.nb_channels if ac.layout else 2,
                       "rate": ac.sample_rate or 48000, "bit_rate": a.bit_rate or ac.bit_rate or 0}
    finally:
        c.close()
    return p


def reasons(p: Probe, opts: Options) -> list[str]:
    """Why this clip must be converted for the XT1145 (empty: it plays as it is)."""
    out: list[str] = []
    if p.error:
        return out
    if opts.convert_unplayable:
        if p.ext not in PLAYABLE_CONTAINERS and p.ext not in MP4_ALIASES:
            out.append(f"{p.ext.lstrip('.').upper()} files don't play")
        if p.codec == "h264":
            if p.profile not in ("Constrained Baseline", "Main", "High"):
                out.append(f"H.264 {p.profile or 'unknown'} profile")
            elif p.level > 52:
                out.append(f"H.264 level {p.level / 10:g}")
            elif p.width * p.height > HD_PIXELS and float(p.fps) > 30.5:
                out.append("H.264 above 1080p at more than 30 fps")
        elif p.codec == "hevc":
            if p.profile not in ("Main", "Main 10"):
                out.append(f"H.265 {p.profile or 'unknown'} profile")
            elif p.level > 153:  # level 5.1
                out.append(f"H.265 level {p.level / 30:g}")
        elif p.codec in ("vp9", "libvpx-vp9"):
            if p.profile not in ("Profile 0", "Profile 2"):
                out.append(f"VP9 {p.profile}")
        else:
            out.append(f"{_codec_name(p.codec)} video")
        fmt = p.pix_fmt
        if fmt and fmt not in ("yuv420p", "yuvj420p", "yuv420p10le", "yuv420p10be", "nv12", "p010le"):
            sub = "4:2:2" if "422" in fmt else "4:4:4" if "444" in fmt else ""
            out.append(f"{sub} colour" if sub else f"{fmt} pixel format")
        if float(p.fps) > MAX_FPS:
            out.append(f"{float(p.fps):.4g} fps (the player tops out at 60)")
        a = p.audio
        if a:
            name = a["codec"]
            if name.startswith("aac"):
                if a["profile"] and a["profile"] != "LC":
                    out.append(f"{a['profile']} audio")
                elif a["bit_rate"] > AAC_MAX_BITRATE:
                    out.append(f"AAC audio at {a['bit_rate'] // 1000} kbps (max 288)")
            elif not (name.startswith("opus") and p.ext == ".webm"):
                out.append(f"{_audio_name(name)} audio")
    w, h = p.display_size
    max_w, max_h = limits(opts, w, h)
    if w > max_w or h > max_h:
        out.append(f"bigger than {max_w}×{max_h}")
    if opts.hdr_to_sdr and hdr.is_hdr(p.trc):
        out.append(f"HDR ({hdr.kind(p.trc)})")
    if opts.bake_rotation and p.rotation:
        out.append(f"stored sideways (phone rotation flag {p.rotation}°)")
    return out


# --------------------------------------------------------------- frames
def frame_rgb(f, p: Probe, size: tuple[int, int] | None = None, sdr: bool = True) -> np.ndarray:
    """Decoded frame -> upright 8-bit RGB (BT.709), HDR converted when ``sdr``."""
    w, h = size or p.display_size
    if sdr and hdr.is_hdr(p.trc or f.color_trc):
        rgb16 = f.reformat(width=w, height=h, format="rgb48le", src_colorspace=Colorspace.BT2020,
                           dst_colorspace=Colorspace.BT2020, src_color_range=_range(f),
                           dst_color_range=ColorRange.JPEG, interpolation=Interpolation.BICUBIC).to_ndarray()
        rgb = hdr.tonemap(rgb16, int(p.trc or f.color_trc))
    else:
        kw = dict(width=w, height=h, format="rgb24", interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)
        if not f.format.is_rgb:
            m = _matrix(f)
            kw.update(src_colorspace=m, dst_colorspace=m, src_color_range=_range(f), dst_color_range=ColorRange.JPEG)
        rgb = f.reformat(**kw).to_ndarray()
    if p.rotation:
        rgb = np.rot90(rgb, k=-(p.rotation // 90))  # clockwise
    return np.ascontiguousarray(rgb)


def sample_frames(p: Probe, count: int = 10, width: int = 960) -> list[np.ndarray]:
    """``count`` frames spread through the clip, small, upright and in SDR."""
    dw, dh = p.display_size
    s = min(1.0, width / max(dw, dh))
    size = (max(2, round(dw * s) // 2 * 2), max(2, round(dh * s) // 2 * 2))
    frames: list[np.ndarray] = []
    c = av.open(str(p.path))
    try:
        vs = c.streams.video[0]
        vs.thread_type = "AUTO"
        start = float((vs.start_time or 0) * vs.time_base)
        times = [p.duration * (i + 0.5) / count for i in range(count)] if p.duration > 0 else [0.0]
        reach = 2.0                    # seconds we're willing to decode forward to a sample
        slack = p.duration / count / 2 if p.duration > 0 else 0.0  # near enough: keeps long clips quick
        decoder, now = None, None      # frames from the last seek, and the time reached
        for t in times:
            if decoder is None or now is None or not (0 <= t - now <= reach):
                # A seek lands on the keyframe before t, which can be seconds early.
                try:
                    c.seek(int((start + t) / vs.time_base), stream=vs, backward=True, any_frame=False)
                except Exception:
                    break
                decoder, now = c.decode(vs), None
            chosen, budget = None, max(60, round(float(p.fps) * reach))
            for f in decoder:
                chosen = f
                now = float(f.time) - start if f.time is not None else None
                budget -= 1
                if now is None or now >= t - slack - 1e-3 or budget <= 0:
                    break
            if chosen is None:
                break                  # end of the clip
            frames.append(frame_rgb(chosen, p, size))
    finally:
        c.close()
    return frames


def detect_bars(frames: list[np.ndarray], full: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Crop box (in ``full``-size upright coordinates) that removes rows and
    columns black in every non-dark sample, or None. Even sizes, as H.264 needs."""
    lit = [f for f in frames if f.mean() > 18]  # skip fades and night shots
    if not lit:
        return None
    rows = cols = None
    for f in lit:
        black = f.max(axis=2) <= BAR_LEVEL
        r, c = black.mean(axis=1) >= BAR_RATIO, black.mean(axis=0) >= BAR_RATIO
        rows = r if rows is None else rows & r
        cols = c if cols is None else cols & c
    h, w = rows.size, cols.size

    def run(mask) -> int:
        n = 0
        for v in mask:
            if not v:
                break
            n += 1
        return n
    top, bottom, left, right = run(rows), run(rows[::-1]), run(cols), run(cols[::-1])
    if top + bottom >= h * 0.75 or left + right >= w * 0.75:
        return None  # most of the picture: dark content, not bars
    if (top + bottom) * w + (left + right) * h < 0.02 * w * h:
        return None  # a line or two at the edge isn't worth a review
    W, H = full
    sx, sy = W / w, H / h
    pad_x, pad_y = math.ceil(sx), math.ceil(sy)  # bar edges blur when shrunk: trim a pixel more
    L = math.ceil(left * sx) + (pad_x if left else 0)
    T = math.ceil(top * sy) + (pad_y if top else 0)
    R = math.floor(W - right * sx) - (pad_x if right else 0)
    B = math.floor(H - bottom * sy) - (pad_y if bottom else 0)
    L, T = L + L % 2, T + T % 2
    R, B = R - (R - L) % 2, B - (B - T) % 2
    if R - L < 16 or B - T < 16:
        return None
    return (L, T, R, B)


def analyse(path, opts: Options) -> Plan:
    from PIL import Image
    p = probe(path)
    plan = Plan(probe=p)
    if p.error:
        return plan
    plan.reasons = reasons(p, opts)
    try:
        frames = sample_frames(p)
    except Exception:
        frames = []
    if frames:
        best = max(frames, key=lambda f: float(f.mean()))
        plan.thumb = Image.fromarray(best)
        if opts.detect_crop:
            plan.crop = detect_bars(frames, p.upright_size)
    return plan


# ------------------------------------------------------------------ writing
class Cancelled(Exception):
    pass


def output_rate(fps: Fraction) -> Fraction:
    """Standard constant rate nearest the source; above 60 it's divided down (120 -> 60)."""
    f = float(fps) if fps else 30.0
    if f > MAX_FPS:
        f /= math.ceil(f / MAX_FPS)
    best = min(STANDARD_RATES, key=lambda r: abs(float(r) - f))
    return best if abs(float(best) - f) / f < 0.02 else Fraction(round(f)) or Fraction(30)


def limits(opts: Options, w: int, h: int) -> tuple[int, int]:
    """Largest width and height. HD also allows 1080 × 1920 upright (the tall corner)."""
    max_w, max_h = SIZES.get(opts.max_size, SIZES["4k"])
    if opts.max_size == "hd" and h > w:
        max_w, max_h = max_h, max_w
    return max_w, max_h


def output_size(p: Probe, crop, opts: Options) -> tuple[int, int]:
    w, h = p.upright_size
    if crop:
        w, h = crop[2] - crop[0], crop[3] - crop[1]
    max_w, max_h = limits(opts, w, h)
    s = min(1.0, max_w / w, max_h / h)
    return max(2, int(w * s) // 2 * 2), max(2, int(h * s) // 2 * 2)


class _Deinterlacer:
    """Interlaced pictures (camcorders, TV, DVD) -> progressive, one frame per
    frame. Pictures not marked interlaced pass through untouched. If the
    filter can't be set up, frames pass through as they are."""

    def __init__(self, stream):
        self.used = False
        try:
            g = av.filter.Graph()
            src = g.add_buffer(template=stream)
            de = g.add("bwdif", "mode=send_frame:deint=interlaced")
            sink = g.add("buffersink")
            src.link_to(de)
            de.link_to(sink)
            g.configure()
            self.graph = g
        except Exception:
            self.graph = None

    def push(self, frame):
        if self.graph is None:
            return [frame] if frame is not None else []
        try:
            self.graph.push(frame)
        except Exception:
            self.graph = None  # format changed mid-clip: stop filtering
            return [frame] if frame is not None else []
        out = []
        while True:
            try:
                out.append(self.graph.pull())
            except (av.error.BlockingIOError, av.error.EOFError):
                break
            except Exception:
                break
        if frame is not None and frame.interlaced_frame:
            self.used = True
        return out


def convert(p: Probe, opts: Options, out: Path, crop=None, progress=None, cancel=None) -> list[str]:
    """Write ``p`` to ``out`` as a BrightSign-ready MP4. Returns what changed."""
    # The output is always 8-bit standard range: an HDR clip that has to be
    # converted for another reason is brought to standard range too. The option
    # only decides whether HDR on its own is a reason to convert.
    sdr = hdr.is_hdr(p.trc)
    out_w, out_h = output_size(p, crop, opts)
    fps = output_rate(p.fps)
    step = 1.0 / float(fps)
    hevc = out_w * out_h > HD_PIXELS and float(fps) > 30.5
    notes: list[str] = []
    tmp = out.with_name(out.name + ".part")
    src = av.open(str(p.path))
    dst = None
    try:
        vs = src.streams.video[0]
        vs.thread_type = "AUTO"
        streams = list(src.streams.audio)
        aus = next((s for s in streams if s.disposition & 1), streams[0]) if streams else None
        dst = av.open(str(tmp), "w", format="mp4", options={"movflags": "+faststart"})
        ov = dst.add_stream("libx265" if hevc else "libx264", rate=fps)
        ov.width, ov.height, ov.pix_fmt = out_w, out_h, "yuv420p"
        occ = ov.codec_context
        occ.colorspace, occ.color_primaries, occ.color_trc, occ.color_range = 1, 1, 1, 1
        occ.gop_size = max(1, round(float(fps)) * 2)
        if hevc:
            occ.options = {"crf": "20", "preset": "superfast", "profile": "main", "x265-params":
                           "log-level=error:max-merge=2:level-idc=5.1:vbv-maxrate=40000:vbv-bufsize=80000:"
                           "colorprim=bt709:transfer=bt709:colormatrix=bt709"}
            ov.codec_tag = "hvc1"
        else:
            rate = "50M" if out_w * out_h > HD_PIXELS else "20M" if out_w * out_h > 1280 * 720 else "12M"
            occ.options = {"crf": "18", "preset": "veryfast", "profile": "high", "maxrate": rate,
                           "bufsize": str(int(rate[:-1]) * 2) + "M"}
        oa = resampler = None
        if aus is not None:
            ch = aus.codec_context.layout.nb_channels if aus.codec_context.layout else 2
            layout = "mono" if ch == 1 else "stereo"
            oa = dst.add_stream("aac", rate=48000)
            oa.layout = layout
            oa.bit_rate = 128_000 if layout == "mono" else 256_000
            resampler = av.AudioResampler(format="fltp", layout=layout, rate=48000)

        # Work at the output scale: when shrinking (4K -> HD) the HDR maths, turning and
        # cropping then run on a quarter of the pixels.
        up_w, up_h = p.upright_size
        shrink = min(1.0, out_w / ((crop[2] - crop[0]) if crop else up_w))
        dw, dh = p.display_size
        work = (max(2, round(dw * shrink)), max(2, round(dh * shrink))) if shrink < 0.999 else None
        box = crop
        if crop and work:
            ww, wh = (work[1], work[0]) if p.rotation in (90, 270) else work
            box = (min(ww - 2, round(crop[0] * shrink)), min(wh - 2, round(crop[1] * shrink)),
                   min(ww, round(crop[2] * shrink)), min(wh, round(crop[3] * shrink)))
        fast = not sdr and not p.rotation and box is None and abs(p.sar - 1) < 1e-3
        state = {"n": 0, "t0": None, "prev": None, "prev_t": 0.0, "cache": None, "a_samples": 0,
                 "a_drop": None, "a_wait": []}
        total = max(1, round(p.duration * float(fps)))

        def make(f):
            if fast and _matrix(f) == Colorspace.ITU709:
                return f.reformat(width=out_w, height=out_h, format="yuv420p", src_colorspace=Colorspace.ITU709,
                                  dst_colorspace=Colorspace.ITU709, src_color_range=_range(f),
                                  dst_color_range=ColorRange.MPEG,
                                  interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)
            rgb = frame_rgb(f, p, size=work, sdr=sdr)
            if box:
                rgb = rgb[box[1]:box[3], box[0]:box[2]]
            vf = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
            return vf.reformat(width=out_w, height=out_h, format="yuv420p", src_colorspace=Colorspace.ITU709,
                               dst_colorspace=Colorspace.ITU709, src_color_range=ColorRange.JPEG,
                               dst_color_range=ColorRange.MPEG,
                               interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)

        def emit(f):
            if state["cache"] is None or state["cache"][0] is not f:
                state["cache"] = (f, make(f))
            yf = state["cache"][1]
            yf.pts = state["n"]
            state["n"] += 1
            for pkt in ov.encode(yf):
                dst.mux(pkt)
            if progress and state["n"] % 15 == 0:
                progress(min(0.99, state["n"] / total))

        def audio_out(frame):
            for rf in resampler.resample(frame):
                drop = state["a_drop"]
                if drop:
                    arr = rf.to_ndarray()
                    k = min(drop, arr.shape[1])
                    state["a_drop"] = drop - k
                    if k == arr.shape[1]:
                        continue
                    rf = av.AudioFrame.from_ndarray(np.ascontiguousarray(arr[:, k:]), format="fltp",
                                                   layout=oa.layout.name)
                    rf.sample_rate = 48000
                rf.pts = state["a_samples"]
                rf.time_base = Fraction(1, 48000)
                state["a_samples"] += rf.samples
                for pkt in oa.encode(rf):
                    dst.mux(pkt)

        def audio_in(frame):
            if state["t0"] is None:  # wait until the first picture sets time zero
                state["a_wait"].append(frame)
                return
            if state["a_drop"] is None:  # first sound: line it up with the first picture
                lead = (float(frame.time) if frame.time is not None else state["t0"]) - state["t0"]
                if lead > 0:
                    gap = round(lead * 48000)
                    silence = av.AudioFrame.from_ndarray(np.zeros((oa.layout.nb_channels, gap), np.float32),
                                                         format="fltp", layout=oa.layout.name)
                    silence.sample_rate = 48000
                    state["a_drop"] = 0
                    audio_out_raw(silence)
                else:
                    state["a_drop"] = round(-lead * 48000)
            audio_out(frame)

        def audio_out_raw(frame):
            frame.pts = state["a_samples"]
            frame.time_base = Fraction(1, 48000)
            state["a_samples"] += frame.samples
            for pkt in oa.encode(frame):
                dst.mux(pkt)

        def video_in(f):
            t = float(f.time) if f.time is not None else state["prev_t"] + 1.0 / max(1.0, float(p.fps))
            if state["t0"] is None:
                state["t0"] = t
                for waiting in state["a_wait"]:
                    audio_in(waiting)
                state["a_wait"].clear()
            rel = t - state["t0"]
            if state["prev"] is not None:
                # Constant frame rate: each output tick shows the source frame nearest to it,
                # so frames are repeated or skipped as needed (and rounded timestamps don't add any).
                mid = (state["prev_t"] + rel) / 2
                while state["n"] * step < mid - EPS:
                    emit(state["prev"])
            state["prev"], state["prev_t"] = f, rel

        deint = _Deinterlacer(vs) if p.interlaced else None

        def picture_in(fr):
            for out_f in (deint.push(fr) if deint else (fr,)):
                video_in(out_f)

        demux = [vs] + ([aus] if aus is not None else [])
        for packet in src.demux(*demux):
            if cancel is not None and cancel():
                raise Cancelled()
            try:
                frames = packet.decode()
            except av.error.FFmpegError:
                continue  # skip a damaged packet
            for fr in frames:
                if packet.stream is vs:
                    picture_in(fr)
                elif oa is not None:
                    audio_in(fr)
        if deint:
            for out_f in deint.push(None):
                video_in(out_f)
        if state["prev"] is not None:
            last = state["prev_t"] + 0.5 / max(1.0, float(p.fps))
            while state["n"] * step < last - EPS:
                emit(state["prev"])
        if state["n"] == 0:
            raise RuntimeError("no pictures could be decoded")
        for pkt in ov.encode(None):
            dst.mux(pkt)
        if oa is not None:
            for waiting in state["a_wait"]:  # audio-only stragglers if video never started
                audio_in(waiting)
            for rf in resampler.resample(None):
                audio_out_raw(rf)
            for pkt in oa.encode(None):
                dst.mux(pkt)
        dst.close()
        dst = None
        src.close()
        _replace(tmp, out)
    except BaseException:
        if dst is not None:
            try:
                dst.close()
            except Exception:
                pass
        try:
            src.close()
        except Exception:
            pass
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise

    codec = "H.265" if hevc else "H.264"
    if deint and deint.used:
        notes.append("Deinterlaced")
    if sdr:
        notes.append(f"HDR ({hdr.kind(p.trc)}) → standard range")
    if p.rotation:
        notes.append(f"Rotation applied ({p.rotation}°)")
    if crop:
        w, h = p.upright_size
        notes.append(f"Cropped black bars {w}×{h} → {crop[2] - crop[0]}×{crop[3] - crop[1]}")
    before = (crop[2] - crop[0], crop[3] - crop[1]) if crop else p.upright_size
    if (out_w, out_h) != before and (abs(out_w - before[0]) > 1 or abs(out_h - before[1]) > 1):
        notes.append(f"Scaled to {out_w}×{out_h}")
    if abs(float(fps) - float(p.fps)) > 0.01:
        notes.append(f"Frame rate {float(p.fps):.4g} → {float(fps):.4g}")
    if p.audio:
        a = p.audio
        same = a["codec"].startswith("aac") and a["channels"] <= 2
        notes.append("Sound kept (AAC)" if same else f"Sound {_audio_name(a['codec'])} → AAC")
    notes.insert(0, f"Converted to {codec} MP4 ({out_w}×{out_h}, {float(fps):.4g} fps)")
    if progress:
        progress(1.0)
    return notes


def _copy(src: Path, out: Path) -> None:
    """Copy through a temporary file, so a stop or crash never leaves half a clip."""
    tmp = out.with_name(out.name + ".part")
    try:
        shutil.copy2(src, tmp)
        _replace(tmp, out)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def process(plan: Plan, opts: Options, out_dir: Path, shared: set[str], crop_ok: bool = True,
            progress=None, cancel=None) -> FileResult:
    """Copy the clip if it plays as it is, otherwise convert it."""
    p = plan.probe
    res = FileResult(path=p.path)
    if p.error:
        res.error = p.error
        return res
    crop = plan.crop if crop_ok else None
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        if plan.reasons or crop:
            res.out = output_path(p.path, ".mp4", out_dir, shared)
            res.actions = [f"Why: {', '.join(plan.reasons)}"] if plan.reasons else []
            res.actions += convert(p, opts, res.out, crop, progress, cancel)
            res.changed = True
        else:
            ext = ".mp4" if p.ext in MP4_ALIASES else p.path.suffix
            res.out = output_path(p.path, ext, out_dir, shared)
            _copy(p.path, res.out)
            res.actions = ["Plays as it is (copied)"]
        if plan.crop and not crop_ok:
            res.actions.append("Crop skipped")
    except Cancelled:
        res.error = "Stopped"
    except Exception as exc:
        res.error = f"Couldn't convert: {type(exc).__name__}: {exc}"
    return res
