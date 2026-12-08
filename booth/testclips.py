"""Make small test clips the way phones and websites do. Used by the tests and
by the packaged app's smoke test (so it only needs PyAV and numpy)."""
from fractions import Fraction

import av
import numpy as np


def yuv_frame(rgb: np.ndarray, pix_fmt: str):
    f = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
    return f.reformat(format=pix_fmt)


def make(path, codec="libx264", size=(320, 180), fps=30, frames=30, pix_fmt="yuv420p", picture=None,
         audio=None, beep_at=None, rotation=0, hdr=None, options=None, container=None, video_start=0.0,
         audio_start=0.0):
    """picture(i, w, h) -> RGB uint8 array. audio: (codec, rate, layout) or None.
    hdr: 'hlg' or 'pq' to write 10-bit BT.2020 frames from picture() values taken as HDR signal levels.
    video_start / audio_start: seconds before that track's first frame (beep_at is on the clip's clock)."""
    w, h = size
    out = av.open(str(path), "w", format=container) if container else av.open(str(path), "w")
    vs = out.add_stream(codec, rate=Fraction(fps).limit_denominator(1001))
    vs.width, vs.height, vs.pix_fmt = w, h, pix_fmt
    cc = vs.codec_context
    cc.options = dict(options or {})
    if codec == "libx265":
        cc.options = {"preset": "ultrafast", "x265-params": "log-level=error", **(options or {})}
    if hdr:
        cc.color_trc = 18 if hdr == "hlg" else 16
        cc.color_primaries, cc.colorspace, cc.color_range = 9, 9, 1
    if rotation:
        vs.set_display_rotation(rotation)
    aus = None
    if audio:
        acodec, rate, layout = audio
        aus = out.add_stream(acodec, rate=rate)
        aus.layout = layout
    start = round(video_start * fps)
    for i in range(frames):
        rgb = picture(i, w, h) if picture else np.full((h, w, 3), (i * 7) % 256, np.uint8)
        if hdr:
            f = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb.astype(np.uint16) * 257), format="rgb48le")
            f = f.reformat(format=pix_fmt, dst_colorspace=av.video.reformatter.Colorspace.BT2020,
                           dst_color_range=av.video.reformatter.ColorRange.MPEG)
        else:
            f = yuv_frame(rgb, pix_fmt)
        f.pts = start + i
        for pkt in vs.encode(f):
            out.mux(pkt)
    if aus is not None:
        rate = aus.codec_context.sample_rate
        first = round(audio_start * rate)
        total = int(rate * frames / fps)
        t = (first + np.arange(total)) / rate
        tone = 0.02 * np.sin(2 * np.pi * 220 * t)
        if beep_at is not None:
            on = (t >= beep_at) & (t < beep_at + 0.1)
            tone[on] = 0.8 * np.sin(2 * np.pi * 1000 * t[on])
        chans = aus.layout.nb_channels
        data = np.tile(tone.astype(np.float32), (chans, 1))
        for i in range(0, total, 1024):  # PyAV converts to whatever the encoder needs
            af = av.AudioFrame.from_ndarray(np.ascontiguousarray(data[:, i:i + 1024]), format="fltp",
                                            layout=aus.layout.name)
            af.sample_rate = rate
            af.pts = first + i
            for pkt in aus.encode(af):
                out.mux(pkt)
        for pkt in aus.encode(None):
            out.mux(pkt)
    for pkt in vs.encode(None):
        out.mux(pkt)
    out.close()
    return str(path)


def bars(top=0, side=0, colour=(200, 160, 40)):
    """Letterbox/pillarbox picture function: black bars, coloured moving content."""
    def pic(i, w, h):
        img = np.zeros((h, w, 3), np.uint8)
        img[top:h - top, side:w - side] = colour
        x = side + (i * 5) % max(1, (w - 2 * side - 20))
        img[top + 10:top + 30, x:x + 20] = (255, 255, 255)
        return img
    return pic


def flash(at_frame, size_colour=(255, 255, 255)):
    """Black, with one white frame at ``at_frame`` (for checking sound sync)."""
    def pic(i, w, h):
        return np.full((h, w, 3), size_colour if i == at_frame else (0, 0, 0), np.uint8)
    return pic
