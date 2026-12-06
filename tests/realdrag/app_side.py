"""Real-pointer drag test, app side (run under an X server by test_real_drag.py)."""
# Runs the real window on an X server; writes geometry for the driver, then reports results.
import os, sys, json, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
OUT = sys.argv[1]
S = sys.argv[2]
LAYOUT = sys.argv[3] if len(sys.argv) > 3 else "DJ Booth"
ZONE = int(sys.argv[4]) if len(sys.argv) > 4 else 0
SWEEP = sys.argv[5].split(",") if len(sys.argv) > 5 else []  # e.g. "2,3,pad:right" (Shift held)
from PySide6.QtCore import QSettings, QTimer, QPoint
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv[:1])
from booth.theme import apply_dark_theme; apply_dark_theme(app)
from booth.layout import builtin_layouts
from booth.mainwindow import MainWindow
from booth.dragdiag import LOG
LOG.path = os.path.join(OUT, "drag_log.txt")
if os.path.exists(LOG.path): os.remove(LOG.path)
lay = next(l for l in builtin_layouts() if l.name == LAYOUT)
w = MainWindow([lay], [], S, settings=QSettings(tempfile.mktemp(suffix=".ini"), QSettings.IniFormat))
w.setGeometry(0, 0, 1500, 900); w.show(); w.raise_(); w.activateWindow()
def geometry():
    lst = w.bucket.list
    # first image item (skip the folder)
    for i in range(lst.count()):
        it = lst.item(i)
        if it.text().startswith("drag_me"):
            r = lst.visualItemRect(it)
            src = lst.viewport().mapToGlobal(r.center())
            break
    zr = w.canvas._zone_rect(ZONE).center().toPoint()
    dst = w.canvas.mapToGlobal(zr)
    geom = {"src": [src.x(), src.y()], "dst": [dst.x(), dst.y()]}
    if SWEEP:
        path = []
        for step in SWEEP:
            r = (w.canvas._pad_rect(step.split(":")[1]) if step.startswith("pad:")
                 else w.canvas._zone_rect(int(step)))
            g = w.canvas.mapToGlobal(r.center().toPoint())
            path.append([g.x(), g.y()])
        geom["sweep"] = path
    json.dump(geom, open(os.path.join(OUT, "geom.json"), "w"))
def report():
    top = w.comp.top(ZONE)
    json.dump({"placed": os.path.basename(top.path) if top else None,
               "zones": list(top.zones) if top else None,
               "status": w.statusBar().currentMessage()}, open(os.path.join(OUT, "result.json"), "w"))
    app.quit()
QTimer.singleShot(1500, geometry)
QTimer.singleShot(9000, report)
app.exec()
