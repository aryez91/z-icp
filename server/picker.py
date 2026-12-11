"""Z-ICP - pick point pairs in a separate 3D window (open3d).

The server calls pick_pairs(); it runs this file as its own process, so the window cannot
disturb the server and a crash in the graphics driver cannot take the server down.

In the window the Source sits on the left (orange) and the Target on the right (grey),
both shown at the same size whatever their real scale.
Shift+left-click a spot on the Source, then the same spot on the Target, and repeat.
Shift+right-click removes the last pick. Close the window when done.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

import numpy as np

MAX_POINTS = 800000  # per scan, for a responsive window
TITLE = ("Z-ICP: Shift+click the LEFT scan (Source), then the same spot on the RIGHT "
         "(Target). Repeat 3+ times. Shift+right-click undoes. Close when done.")


class PickError(Exception):
    pass


def _subsample(n: int, cap: int, seed: int) -> np.ndarray:
    if n <= cap:
        return np.arange(n)
    return np.sort(np.random.default_rng(seed).choice(n, cap, replace=False))


def pair_up(picked, n_src: int):
    """Picked display indices -> (source indices, target indices), paired in pick order."""
    s = [i for i in picked if i < n_src]
    t = [i - n_src for i in picked if i >= n_src]
    k = min(len(s), len(t))
    return s[:k], t[:k], len(s), len(t)


def pick_pairs(src_pts, src_nrm, tgt_pts, tgt_nrm, view_signs=(1.0, -1.0, -1.0),
               timeout=3600.0):
    """Shows both point sets side by side and returns the picked pairs as
    (source points, target points, note) in the coordinates given."""
    src_pts, tgt_pts = np.asarray(src_pts, float), np.asarray(tgt_pts, float)
    fake = os.environ.get("ZICP_FAKE_PICKS", "")
    if fake and os.path.isfile(fake):  # tests: "click" the points nearest to the given ones
        from scipy.spatial import cKDTree
        f = json.load(open(fake))
        s = cKDTree(src_pts).query(np.asarray(f["source"], float).reshape(-1, 3))[1]
        t = cKDTree(tgt_pts).query(np.asarray(f["target"], float).reshape(-1, 3))[1]
        k = min(len(s), len(t))
        return src_pts[s[:k]].tolist(), tgt_pts[t[:k]].tolist(), ""
    si = _subsample(len(src_pts), MAX_POINTS, 1)
    ti = _subsample(len(tgt_pts), MAX_POINTS, 2)
    with tempfile.TemporaryDirectory(prefix="zicp_pick_") as tmp:
        inp, out = os.path.join(tmp, "in.npz"), os.path.join(tmp, "out.json")
        np.savez(inp, src=src_pts[si], tgt=tgt_pts[ti],
                 src_n=np.asarray(src_nrm, float)[si] if src_nrm is not None else np.zeros(0),
                 tgt_n=np.asarray(tgt_nrm, float)[ti] if tgt_nrm is not None else np.zeros(0),
                 signs=np.asarray(view_signs, float))
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: no console
        try:
            p = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), inp, out],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise PickError("The 3D view was open for over an hour and was closed.")
        res = json.load(open(out)) if os.path.isfile(out) else None
        if res is None or res.get("error"):
            err = (res or {}).get("error") or p.stderr.decode("utf-8", "replace")[-800:]
            raise PickError(f"The 3D view could not open: {err.strip() or 'unknown error'}")
    s, t, ns, nt = pair_up(res["picked"], int(len(si)))
    note = ""
    if ns != nt:
        note = (f"{ns} points on the Source and {nt} on the Target: the last "
                f"{abs(ns - nt)} unmatched pick{'s were' if abs(ns - nt) > 1 else ' was'} dropped.")
    return src_pts[si[s]].tolist(), tgt_pts[ti[t]].tolist(), note


def _foreground(title: str) -> None:
    """Best effort: bring the new window in front of ZBrush (Windows only).

    Windows does not let a background process take the focus, so SetForegroundWindow alone
    usually leaves the window behind ZBrush. Making it topmost for a moment puts it on top
    anyway, and a synthetic Alt press lets SetForegroundWindow give it the focus too."""
    if os.name != "nt":
        return
    try:
        import ctypes
        import time
        u = ctypes.windll.user32
        h = 0
        for _ in range(40):  # the window can take a moment to appear
            h = u.FindWindowW(None, title)
            if h:
                break
            time.sleep(0.05)
        if not h:
            return
        u.ShowWindow(h, 9)  # SW_RESTORE
        flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
        u.SetWindowPos(h, -1, 0, 0, 0, 0, flags)  # HWND_TOPMOST
        u.SetWindowPos(h, -2, 0, 0, 0, 0, flags)  # HWND_NOTOPMOST: stays on top, not pinned
        u.keybd_event(0x12, 0, 0, 0)  # Alt down / up
        u.keybd_event(0x12, 0, 2, 0)
        u.SetForegroundWindow(h)
        u.BringWindowToTop(h)
        if u.GetForegroundWindow() != h:
            u.FlashWindow(h, True)  # at least blink in the taskbar
    except Exception:
        pass


def _window(inp: str, out: str) -> None:
    try:
        import open3d as o3d
    except ImportError:
        json.dump({"error": "open3d is not installed. Run install.bat again."}, open(out, "w"))
        return
    d = np.load(inp)
    sig = d["signs"]
    # Each scan is shown at the same size (display only: the picks are returned by index, in
    # the original coordinates), so a tiny photogrammetry mesh next to a full-size scan is
    # just as easy to click. Side by side along X, centred in Y and Z, 15% gap.
    clouds, x = [], 0.0
    parts = [(d["src"], d["src_n"], (1.0, 0.55, 0.15)), (d["tgt"], d["tgt_n"], (0.72, 0.74, 0.78))]
    for pts, nrm, color in parts:
        v = pts * sig  # ZBrush's internal axes -> upright view
        lo, hi = v.min(axis=0), v.max(axis=0)
        size = float(np.linalg.norm(hi - lo)) or 1.0
        v = (v - (lo + hi) / 2) / size  # centred, diagonal 1
        half = (hi[0] - lo[0]) / size / 2
        v[:, 0] += x + half
        x += 2 * half + 0.15
        pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(v))
        if len(nrm) == len(pts):
            pc.normals = o3d.utility.Vector3dVector(nrm * sig)
        pc.paint_uniform_color(color)
        clouds.append(pc)
    both = clouds[0] + clouds[1]  # one cloud: indices below len(src) are the Source

    vis = o3d.visualization.VisualizerWithEditing()
    if not vis.create_window(window_name=TITLE, width=1400, height=850):
        json.dump({"error": "no OpenGL window could be created on this computer."},
                  open(out, "w"))
        return
    vis.add_geometry(both)
    opt = vis.get_render_option()
    if opt is not None:
        opt.point_size = 2.0
        opt.background_color = np.array([0.16, 0.16, 0.17])
    ctl = vis.get_view_control()
    ctl.set_front([0.0, 0.0, 1.0])
    ctl.set_up([0.0, 1.0, 0.0])
    vis.poll_events()
    vis.update_renderer()
    _foreground(TITLE)
    vis.run()  # until the window is closed
    picked = [int(i) for i in vis.get_picked_points()]
    vis.destroy_window()
    json.dump({"picked": picked}, open(out, "w"))


if __name__ == "__main__":
    try:
        _window(sys.argv[1], sys.argv[2])
    except Exception as e:  # report instead of dying silently
        json.dump({"error": f"{type(e).__name__}: {e}"}, open(sys.argv[2], "w"))
