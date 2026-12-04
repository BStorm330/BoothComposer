"""Moves the real X pointer: press on a thumbnail, drag up to the left zone, release."""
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
steps = 30
for i in range(1, steps + 1):
    move(sx + (tx - sx) * i / steps, sy + (ty - sy) * i / steps); time.sleep(0.04)
time.sleep(0.4)
xtest.fake_input(d, X.ButtonRelease, 1); d.sync()
print("drag sent", g)
