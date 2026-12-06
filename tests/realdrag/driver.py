"""Moves the real X pointer: press on a thumbnail, drag up to a zone, release.

With a "sweep" path it presses the real Shift key over the first point and
keeps it held while sweeping through the rest, like a person would."""
import json, time, os, sys
OUT = sys.argv[1]
from Xlib import X, display
from Xlib.ext import xtest
d = display.Display()
for _ in range(50):
    if os.path.exists(os.path.join(OUT, "geom.json")): break
    time.sleep(0.1)
time.sleep(0.3)
g = json.load(open(os.path.join(OUT, "geom.json")))
def move(x, y):
    xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y)); d.sync()
(sx, sy), (tx, ty) = g["src"], g["dst"]
move(sx, sy); time.sleep(0.3)
xtest.fake_input(d, X.ButtonPress, 1); d.sync(); time.sleep(0.2)
def glide(x0, y0, x1, y1, steps=30):
    for i in range(1, steps + 1):
        move(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps); time.sleep(0.03)
path = g.get("sweep")
if not path:
    glide(sx, sy, tx, ty)
    time.sleep(0.4)
    xtest.fake_input(d, X.ButtonRelease, 1); d.sync()
else:
    from Xlib import XK
    shift = d.keysym_to_keycode(XK.string_to_keysym("Shift_L"))
    glide(sx, sy, *path[0])
    time.sleep(0.3)
    xtest.fake_input(d, X.KeyPress, shift); d.sync(); time.sleep(0.2)
    move(path[0][0] + 1, path[0][1]); time.sleep(0.2)
    x, y = path[0]
    for nx, ny in path[1:]:
        glide(x, y, nx, ny, 20); x, y = nx, ny; time.sleep(0.2)
    time.sleep(0.3)
    xtest.fake_input(d, X.ButtonRelease, 1); d.sync(); time.sleep(0.2)
    xtest.fake_input(d, X.KeyRelease, shift); d.sync()
print("drag sent", g)
