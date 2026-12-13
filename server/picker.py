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
import time

import numpy as np

MAX_POINTS = 800000  # per scan, for a responsive window
TITLE = ("Z-ICP: Shift+click the LEFT scan (Source), then the same spot on the RIGHT "
         "(Target). Repeat 3+ times. Shift+right-click undoes. Close when done.")


LAST_OPENED = 0.0  # time.time() when the last window was up (for the timing report)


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
               timeout=3600.0, src_faces=None, tgt_faces=None):
    """Shows both point sets side by side and returns the picked pairs as
    (source points, target points, note) in the coordinates given. With faces ((n, 3) or
    (n, 4), -1 = no 4th corner) the browser view draws shaded surfaces instead of points."""
    global LAST_OPENED, OPEN3D_BROKEN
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
    s_n = np.asarray(src_nrm, float)[si] if src_nrm is not None else None
    t_n = np.asarray(tgt_nrm, float)[ti] if tgt_nrm is not None else None
    note = ""
    res = None
    if not _browser_only():
        res, why = _open3d_window(src_pts[si], s_n, tgt_pts[ti], t_n, view_signs, timeout)
        if res is None:  # open3d cannot run on this PC: same view in the web browser instead
            OPEN3D_BROKEN = why
            note = "(open3d cannot run on this PC, so the 3D view opened in your web browser.)"
    if res is None:
        import web_picker  # same folder: same view in the browser, surfaces where faces are known
        try:
            picks, opened = web_picker.run(
                src_pts, src_nrm, tgt_pts, tgt_nrm, view_signs, TITLE, timeout,
                src_faces=src_faces, tgt_faces=tgt_faces, src_sub=si, tgt_sub=ti)
        except web_picker.WebPickError as e:
            raise PickError(str(e))
        LAST_OPENED = float(opened or 0.0)
        s = [v for sc, v in picks if sc == 0]
        t = [v for sc, v in picks if sc == 1]
        return src_pts[s[:len(t)]].tolist(), tgt_pts[t[:len(s)]].tolist(), \
            _join(note, _unmatched(len(s), len(t)))
    LAST_OPENED = float(res.get("opened") or 0.0)
    s, t, ns, nt = pair_up(res["picked"], int(len(si)))
    return src_pts[si[s]].tolist(), tgt_pts[ti[t]].tolist(), _join(note, _unmatched(ns, nt))


def _unmatched(ns: int, nt: int) -> str:
    if ns == nt:
        return ""
    k = abs(ns - nt)
    return (f"{ns} points on the Source and {nt} on the Target: the last "
            f"{k} unmatched pick{'s were' if k > 1 else ' was'} dropped.")


def _join(a: str, b: str) -> str:
    return f"{a} {b}" if a and b else a or b


OPEN3D_BROKEN = ""  # why open3d could not run, once known: skip straight to the browser


def _browser_only() -> bool:
    """Browser view when open3d is known not to work, or asked for: "picker": "browser" in
    config.json (or the environment variable ZICP_PICKER=browser)."""
    if OPEN3D_BROKEN or os.environ.get("ZICP_PICKER", "").lower() == "browser":
        return True
    try:
        cfg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
        return str(json.load(open(cfg)).get("picker", "")).lower() == "browser"
    except (OSError, ValueError, AttributeError):
        return False


def _open3d_window(src, s_n, tgt, t_n, view_signs, timeout):
    """Runs the open3d window in its own process. Returns (result, "") when it ran, or
    (None, reason) when open3d cannot run here (fall back to the browser); raises PickError
    for other failures."""
    with tempfile.TemporaryDirectory(prefix="zicp_pick_") as tmp:
        inp, out = os.path.join(tmp, "in.npz"), os.path.join(tmp, "out.json")
        np.savez(inp, src=src, tgt=tgt,
                 src_n=s_n if s_n is not None else np.zeros(0),
                 tgt_n=t_n if t_n is not None else np.zeros(0),
                 signs=np.asarray(view_signs, float))
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: no console
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), inp, out],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise PickError("The 3D view was open for over an hour and was closed.")
        res = json.load(open(out)) if os.path.isfile(out) else None
    if res is not None and not res.get("error"):
        return res, ""
    err = ((res or {}).get("error") or p.stderr.decode("utf-8", "replace")[-800:]).strip()
    # open3d failed to load or to make a window, or its process died at once (a CPU without
    # AVX can crash it outright): the browser view still works
    if (res or {}).get("fallback") or (res is None and time.time() - t0 < 30):
        return None, err or f"the open3d process ended with code {p.returncode}"
    raise PickError(f"The 3D view could not open: {err or 'unknown error'}")


def _foreground(title: str) -> None:
    """Best effort: bring the 3D window in front of ZBrush (Windows only).

    Windows does not let a background process take the focus, so a plain SetForegroundWindow
    leaves the window behind ZBrush. A topmost window is in front anyway, and borrowing the
    foreground window's input queue lets it take the focus too."""
    if os.name != "nt":
        return
    import ctypes
    import time
    from ctypes import wintypes as w

    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.FindWindowW.restype = w.HWND
    u.FindWindowW.argtypes = (w.LPCWSTR, w.LPCWSTR)
    u.SetWindowPos.argtypes = (w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_uint)
    u.GetForegroundWindow.restype = w.HWND
    u.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.c_void_p)
    u.GetWindowThreadProcessId.restype = w.DWORD
    for name in ("ShowWindow", "SetForegroundWindow", "BringWindowToTop", "SetFocus"):
        getattr(u, name).argtypes = (w.HWND,) + ((ctypes.c_int,) if name == "ShowWindow" else ())
    u.FlashWindow.argtypes = (w.HWND, w.BOOL)
    TOPMOST, NOTOPMOST = w.HWND(-1), w.HWND(-2)
    flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW

    def lift(h) -> bool:
        u.ShowWindow(h, 9)  # SW_RESTORE
        u.SetWindowPos(h, TOPMOST, 0, 0, 0, 0, flags)
        u.SetWindowPos(h, NOTOPMOST, 0, 0, 0, 0, flags)
        fg = u.GetForegroundWindow()
        me, other = k.GetCurrentThreadId(), u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(other and other != me and u.AttachThreadInput(me, other, True))
        try:
            u.keybd_event(0x12, 0, 0, 0)  # an Alt tap also unlocks SetForegroundWindow
            u.keybd_event(0x12, 0, 2, 0)
            u.SetForegroundWindow(h)
            u.BringWindowToTop(h)
            u.SetFocus(h)
        finally:
            if attached:
                u.AttachThreadInput(me, other, False)
        return u.GetForegroundWindow() == h

    def own_window():
        """This process's visible top-level window, in case the title lookup misses."""
        found = []
        proto = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        u.IsWindowVisible.argtypes = (w.HWND,)

        def cb(hwnd, _):
            pid = w.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.addressof(pid))
            if pid.value == os.getpid() and u.IsWindowVisible(hwnd):
                found.append(hwnd)
                return False
            return True

        u.EnumWindows(proto(cb), 0)
        return found[0] if found else None

    # Called right after the window is created, before its event loop starts: open3d's run()
    # holds Python's lock, so nothing can be done from a thread once it runs. The window stays
    # topmost while it is open; ZBrush waits for it anyway.
    try:
        h = None
        for _ in range(40):
            h = u.FindWindowW(None, title) or own_window()
            if h:
                break
            time.sleep(0.05)
        if not h:
            return
        lift(h)
        u.SetWindowPos(h, TOPMOST, 0, 0, 0, 0, flags)
        if u.GetForegroundWindow() != h:
            u.FlashWindow(h, True)  # in front but without focus: blink in the taskbar too
    except Exception:
        pass


def open3d_error(e: ImportError) -> str:
    """Why open3d cannot be used, naming the Python, so a wrong one is easy to spot."""
    py = f"Python {sys.version.split()[0]} at {sys.executable}"
    if isinstance(e, ModuleNotFoundError) and getattr(e, "name", "") == "open3d":
        return (f"open3d is not installed in the Python Z-ICP is using ({py}). "
                "Close ZBrush, run install.bat again, then start ZBrush.")
    if "DLL" in str(e):
        return ("open3d did not load: the Microsoft Visual C++ runtime is probably missing. "
                "Install https://aka.ms/vs/17/release/vc_redist.x64.exe and try again. "
                f"({py}: {str(e)[:120]})")
    return f"open3d is installed but did not load ({py}): {str(e)[:200]}"


def _window(inp: str, out: str) -> None:
    try:
        import open3d as o3d
    except ImportError as e:
        json.dump({"error": open3d_error(e), "fallback": True}, open(out, "w"))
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
        json.dump({"error": "open3d could not create an OpenGL window on this computer.",
                   "fallback": True}, open(out, "w"))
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
    opened = time.time()
    vis.run()  # until the window is closed
    picked = [int(i) for i in vis.get_picked_points()]
    vis.destroy_window()
    json.dump({"picked": picked, "opened": opened}, open(out, "w"))


if __name__ == "__main__":
    try:
        _window(sys.argv[1], sys.argv[2])
    except Exception as e:  # report instead of dying silently
        json.dump({"error": f"{type(e).__name__}: {e}"}, open(sys.argv[2], "w"))
