"""Z-ICP - pick point pairs in a separate 3D window (open3d).

The server calls pick_pairs(); it runs this file as its own process, so the window cannot
disturb the server and a crash in the graphics driver cannot take the server down.

In the window the Source sits on the left (orange) and the Target on the right (grey),
both shown at the same size whatever their real scale, as points or (S) shaded surfaces.
Shift+left-click a spot on the Source, then the same spot on the Target, and repeat; or pick
several on one scan, then the same ones on the other in the same order. Each pair gets one
number and one color on both scans. Shift+right-click (or Ctrl+Z) removes the last pick.
Press Done or close the window when done.

The window uses open3d's newer GUI (Filament renderer), which can draw text labels; the older
open3d visualizer cannot, and colors its picks by itself.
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
TITLE = "Z-ICP: Pick In 3D View"


LAST_OPENED = 0.0  # time.time() when the last window was up (for the timing report)


class PickError(Exception):
    pass


def _subsample(n: int, cap: int, seed: int) -> np.ndarray:
    if n <= cap:
        return np.arange(n)
    return np.sort(np.random.default_rng(seed).choice(n, cap, replace=False))


def pair_up(picked):
    """[(scan, vertex index), ...] in pick order (scan 0 = Source, 1 = Target) ->
    (source indices, target indices, picks on the Source, picks on the Target): the k-th pick
    on the Source pairs with the k-th on the Target, whatever order they were picked in."""
    s = [int(v) for sc, v in picked if sc == 0]
    t = [int(v) for sc, v in picked if sc == 1]
    k = min(len(s), len(t))
    return s[:k], t[:k], len(s), len(t)


def pick_pairs(src_pts, src_nrm, tgt_pts, tgt_nrm, view_signs=(1.0, -1.0, -1.0),
               timeout=3600.0, src_faces=None, tgt_faces=None, work_dir=None):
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
    note = ""
    res = None
    if not _browser_only():
        res, why = _open3d_window(src_pts, src_nrm, src_faces, si, tgt_pts, tgt_nrm, tgt_faces,
                                  ti, view_signs, timeout, work_dir)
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
    else:
        LAST_OPENED = float(res.get("opened") or 0.0)
        picks = res["picked"]
    s, t, ns, nt = pair_up(picks)
    return src_pts[s].tolist(), tgt_pts[t].tolist(), _join(note, _unmatched(ns, nt))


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


def _shadeable(faces):
    """Faces worth sending to the window (int32), or an empty array: none, or too many."""
    import web_picker
    if faces is None or not 0 < web_picker.triangle_count(faces) <= web_picker.HARD_MAX_TRIS:
        return np.zeros(0, np.int32)
    return np.asarray(faces, np.int32)


def _open3d_window(src, s_n, s_f, si, tgt, t_n, t_f, ti, view_signs, timeout, work_dir=None):
    """Runs the open3d window in its own process. Returns (result, "") when it ran, or
    (None, reason) when open3d cannot run here (fall back to the browser); raises PickError
    for other failures. result["picked"]: [(scan, vertex index), ...] in pick order."""
    def nrm(n, p):
        return np.asarray(n, np.float32) if n is not None and len(n) == len(p) else np.zeros(0)
    # work_dir: Z-ICP's data folder; the system TEMP folder only as a last resort
    where = work_dir if work_dir and os.path.isdir(work_dir) else None
    with tempfile.TemporaryDirectory(prefix="zicp_pick_", dir=where) as tmp:
        inp, out = os.path.join(tmp, "in.npz"), os.path.join(tmp, "out.json")
        # float32 is plenty for display; the picks come back as vertex numbers
        np.savez(inp, src=np.asarray(src, np.float32), tgt=np.asarray(tgt, np.float32),
                 src_n=nrm(s_n, src), tgt_n=nrm(t_n, tgt),
                 src_f=_shadeable(s_f), tgt_f=_shadeable(t_f), src_sub=si, tgt_sub=ti,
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
        _set_icon(h)
        lift(h)
        u.SetWindowPos(h, TOPMOST, 0, 0, 0, 0, flags)
        if u.GetForegroundWindow() != h:
            u.FlashWindow(h, True)  # in front but without focus: blink in the taskbar too
    except Exception:
        pass


ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "z-icp.ico")


def _app_id() -> None:
    """Windows: the window gets its own taskbar button (with Z-ICP's icon) instead of being
    grouped under Python. Call before the window opens."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Z-ICP.PickIn3DView")
        except Exception:
            pass


def _set_icon(h) -> None:
    """Windows: Z-ICP's icon (server/z-icp.ico, if there) on the window and its taskbar button."""
    if os.name != "nt" or not os.path.isfile(ICON):
        return
    try:
        import ctypes
        from ctypes import wintypes as w
        u = ctypes.windll.user32
        u.LoadImageW.restype = w.HANDLE
        u.LoadImageW.argtypes = (w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
        u.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        u.SetClassLongPtrW.argtypes = (w.HWND, ctypes.c_int, ctypes.c_void_p)
        u.SetClassLongPtrW.restype = ctypes.c_void_p
        # (WM_SETICON kind, class slot, GetSystemMetrics size index): big, then small
        for kind, slot, metric in ((1, -14, 11), (0, -34, 49)):
            size = u.GetSystemMetrics(metric)
            ico = u.LoadImageW(None, ICON, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if ico:
                u.SendMessageW(h, 0x0080, kind, ico)  # WM_SETICON
                u.SetClassLongPtrW(h, slot, ico)  # GCLP_HICON / GCLP_HICONSM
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


# One color per pair, the same in this window and in the browser view (web_picker.html):
# pair 1 on the Source and pair 1 on the Target share a color and a number. None of them is
# the Source's orange or the Target's grey.
PAIR_COLORS = ["#ff4d6d", "#3dd9ff", "#9dff4d", "#c77dff", "#ffe44d",
               "#6fa8ff", "#ff7cf0", "#2ee6a8", "#ffffff"]
MESH_COLORS = [(1.0, 0.55, 0.15), (0.62, 0.64, 0.68)]  # Source orange, Target grey
HELP = ("Shift+click a spot on the LEFT scan (Source), then the same spot on the RIGHT "
        "(Target), 3+ times. Or pick several on one scan first, then the same ones on the "
        "other in the same order: the same number and color is one pair.",
        "Shift+right-click or Ctrl+Z: undo  ·  drag: rotate  ·  Ctrl+drag or middle-drag: pan  ·  "
        "wheel: zoom  ·  S: shaded / points  ·  R: reset view  ·  +/-: point size")


def pair_color(k: int):
    h = PAIR_COLORS[k % len(PAIR_COLORS)]
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def pair_numbers(picked):
    """[(scan, ...), ...] in pick order -> each pick's pair number, from 0: the k-th pick on
    a scan belongs to pair k."""
    cnt, out = [0, 0], []
    for p in picked:
        out.append(cnt[p[0]])
        cnt[p[0]] += 1
    return out


def _window(inp: str, out: str) -> None:
    try:
        import open3d as o3d
        import open3d.visualization.gui as gui
        import open3d.visualization.rendering as rendering
    except ImportError as e:
        json.dump({"error": open3d_error(e), "fallback": True}, open(out, "w"))
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I leaves this folder out
    from scipy.spatial import cKDTree
    import web_picker

    d = np.load(inp)
    sig = d["signs"]
    faces = [d["src_f"] if d["src_f"].size else None, d["tgt_f"] if d["tgt_f"].size else None]
    nrm = [d["src_n"] if d["src_n"].size else None, d["tgt_n"] if d["tgt_n"].size else None]
    # the same placement as the browser view: each scan at the same size (display only: the
    # picks go back as vertex numbers), side by side, Source left
    a = web_picker.Scan("Source", d["src"], nrm[0], faces[0], d["src_sub"], sig, 0.0)
    b = web_picker.Scan("Target", d["tgt"], nrm[1], faces[1], d["tgt_sub"], sig, 2 * a.half + 0.15)
    scans = [a, b]

    app = gui.Application.instance
    _app_id()
    # if the graphics driver takes the process down while the window opens (no Vulkan or
    # OpenGL 4.1), this note is what the server finds: the browser view takes over
    json.dump({"error": "open3d's window could not start on this graphics card.",
               "fallback": True}, open(out, "w"))
    try:
        app.initialize()
        win = app.create_window(TITLE, 1400, 850)
    except Exception as e:  # no usable OpenGL here: the browser view takes over
        json.dump({"error": f"open3d could not open its window: {e}", "fallback": True},
                  open(out, "w"))
        return
    em = win.theme.font_size
    scene = gui.SceneWidget()
    scene.scene = rendering.Open3DScene(win.renderer)
    scene.scene.set_background([0.16, 0.16, 0.17, 1.0])
    scene.scene.set_lighting(rendering.Open3DScene.LightingProfile.NO_SHADOWS,
                             np.array([0.4, -0.6, -0.7], np.float32))
    scene.scene.scene.set_indirect_light_intensity(12000)  # softer: the colors stay visible
    panel = gui.Vert(0.25 * em, gui.Margins(0.5 * em, 0.4 * em, 0.5 * em, 0.4 * em))
    panel.background_color = gui.Color(0.08, 0.08, 0.09, 0.9)
    for line in HELP:
        panel.add_child(gui.Label(line))
    row = gui.Horiz(0.5 * em)
    status = gui.Label("")
    status.text_color = gui.Color(1, 1, 1)
    view_btn, undo_btn, done_btn = gui.Button("Points"), gui.Button("Undo"), gui.Button("Done")
    row.add_child(status)
    row.add_stretch()
    for btn in (view_btn, undo_btn, done_btn):
        btn.horizontal_padding_em = 0.8
        row.add_child(btn)
    panel.add_child(row)
    win.add_child(scene)
    win.add_child(panel)

    def on_layout(ctx):
        # the 3D view fills the window and the bar lies over its top: open3d draws the number
        # labels in the wrong place when the view does not start at the window's corner
        r = win.content_rect
        h = panel.calc_preferred_size(ctx, gui.Widget.Constraints()).height
        scene.frame = r
        panel.frame = gui.Rect(r.x, r.y, r.width, h)
    win.set_on_layout(on_layout)

    st = {"mode": [s.start_mode() for s in scans], "size": 2.0, "ctrl": False,
          "picked": [], "marks": [], "serial": 0, "trees": {}, "opened": 0.0, "note": "", "note_until": 0.0}
    view_btn.text = "Points" if "mesh" in st["mode"] else "Shaded"
    view_btn.enabled = any(s.can_shade for s in scans)

    def material(kind, color=None):
        m = rendering.MaterialRecord()
        m.shader = kind
        m.point_size = st["size"] * win.scaling
        if color is not None:
            m.base_color = [*color, 1.0]
        return m

    def show(k):
        """(Re)loads scan k in its current mode."""
        name = f"scan{k}"
        if scene.scene.has_geometry(name):
            scene.scene.remove_geometry(name)
        try:
            g = scans[k].build(st["mode"][k])
        except web_picker.WebPickError as e:
            st["mode"][k] = "points"
            flash(str(e).replace("than a browser can draw", "than this view can draw"))
            g = scans[k].build("points")
        pos = g["pos"].astype(np.float64)
        n = g["nrm"].astype(np.float64) / 127 if g["nrm"] is not None else None
        if g["tris"] is None:
            geo = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(pos))
            if n is not None:
                geo.normals = o3d.utility.Vector3dVector(n)
            mat = material("defaultLit" if n is not None else "defaultUnlit", MESH_COLORS[k])
        else:
            geo = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(pos),
                                            o3d.utility.Vector3iVector(g["tris"].astype(np.int32)))
            geo.vertex_normals = o3d.utility.Vector3dVector(n)
            mat = material("defaultLit", MESH_COLORS[k])
        scene.scene.add_geometry(name, geo, mat)

    def tree(k):
        key = (k, st["mode"][k])
        if key not in st["trees"]:
            st["trees"][key] = cKDTree(scans[k].build(st["mode"][k])["pos"])
        return st["trees"][key], scans[k].build(st["mode"][k])["idx"]

    def reset_view():
        bb = scene.scene.bounding_box
        scene.setup_camera(45.0, bb, bb.get_center())
        scene.look_at(bb.get_center(), bb.get_center() + [0, 0, 1.6 * max(bb.get_extent()[:2])],
                      [0, 1, 0])

    def flash(msg):
        st["note"], st["note_until"] = msg, time.time() + 7
        update_status()

    def update_status():
        ns = sum(1 for p in st["picked"] if p[0] == 0)
        nt = len(st["picked"]) - ns
        txt = f"Source {ns}  ·  Target {nt}"
        if ns != nt:
            nxt = ("Target", nt + 1) if ns > nt else ("Source", ns + 1)
            txt += f"   (next: point {nxt[1]} on the {nxt[0]})"
        elif ns >= 3:
            txt += "   ✓ enough pairs: press Done, or add more"
        if st["note"] and time.time() < st["note_until"]:
            txt = st["note"]
        status.text = txt
        win.set_needs_layout()

    def save(closed=False):
        json.dump({"picked": [[int(p[0]), int(p[1])] for p in st["picked"]],
                   "opened": st["opened"], "closed": closed}, open(out, "w"))

    def redraw_marks():
        for name, lbl in st["marks"]:
            scene.scene.remove_geometry(name)
            scene.remove_3d_label(lbl)
        st["marks"] = []
        r = 0.009
        for p, k in zip(st["picked"], pair_numbers(st["picked"])):
            c = pair_color(k)
            ball = o3d.geometry.TriangleMesh.create_sphere(r, 12)
            ball.translate(p[2])
            st["serial"] += 1  # a fresh name each time: a reused one can keep its old color
            name = f"pick{st['serial']}"
            scene.scene.add_geometry(name, ball, material("unlitSolidColor", c))
            lbl = scene.add_3d_label(p[2] + np.array([1.2 * r, 1.2 * r, 2 * r]), str(k + 1))
            lbl.color = gui.Color(*c)
            lbl.scale = 1.3
            st["marks"].append((name, lbl))
        update_status()
        save()

    def undo():
        if st["picked"]:
            st["picked"].pop()
            redraw_marks()

    def add_pick(world):
        k = 0 if world[0] < scans[1].shift[0] - scans[1].half - 0.075 else 1
        t, idx = tree(k)
        dist, i = t.query(world)
        if dist > 0.05:  # nothing of that scan near where the click landed
            return
        pos = scans[k].display(np.array([idx[i]]))[0].astype(np.float64)
        st["picked"].append((k, int(idx[i]), pos))
        redraw_marks()

    # open3d 0.20 gives the depth as distance in front of the camera (inf = nothing),
    # 0.19 as 0..1 (1 = nothing)
    linear_depth = tuple(int(v) for v in o3d.__version__.split(".")[:2]) >= (0, 20)

    def unproject(x, y, z, fw, fh):
        cam = scene.scene.camera
        if not linear_depth:
            return np.asarray(cam.unproject(x, y, z, fw, fh), float)
        # the ray through the pixel, cut where it is z in front of the camera
        p0 = np.asarray(cam.unproject(x, y, 0.0, fw, fh), float)
        p1 = np.asarray(cam.unproject(x, y, 0.5, fw, fh), float)
        V = np.asarray(cam.get_view_matrix(), float)
        z0, z1 = (V @ np.r_[p0, 1.0])[2], (V @ np.r_[p1, 1.0])[2]
        return p0 + (-z - z0) / (z1 - z0) * (p1 - p0)

    def pick_at(x, y):
        fw, fh = scene.frame.width, scene.frame.height

        def got_depth(img):
            dep = np.asarray(img, np.float32)
            empty = np.inf if linear_depth else 1.0
            # the depth image can be in device pixels while events are in window units
            sx, sy = dep.shape[1] / fw, dep.shape[0] / fh
            px, py = int(x * sx), int(y * sy)
            rad = max(2, int(6 * sx))
            x0, y0 = max(0, px - rad), max(0, py - rad)
            near = dep[y0:py + rad + 1, x0:px + rad + 1]
            hits = np.argwhere(near < empty)
            if not len(hits):
                return  # empty space
            # the pixel clicked, or where it is empty (between two points), the nearest pixel
            # that shows something
            yy, xx = hits[np.argmin(((hits - [py - y0, px - x0]) ** 2).sum(axis=1))]
            hit = unproject((x0 + xx + 0.5) / sx, (y0 + yy + 0.5) / sy, float(near[yy, xx]), fw, fh)
            app.post_to_main_thread(win, lambda: add_pick(hit))
        scene.scene.scene.render_to_depth_image(got_depth)

    def on_mouse(e):
        if e.type == gui.MouseEvent.Type.BUTTON_DOWN and e.is_modifier_down(gui.KeyModifier.SHIFT):
            if e.is_button_down(gui.MouseButton.LEFT):
                pick_at(e.x - scene.frame.x, e.y - scene.frame.y)
                return gui.Widget.EventCallbackResult.CONSUMED
            if e.is_button_down(gui.MouseButton.RIGHT):
                undo()
                return gui.Widget.EventCallbackResult.CONSUMED
        return gui.Widget.EventCallbackResult.IGNORED

    def set_mode(mode):
        for k, s in enumerate(scans):
            if mode == "points" or s.can_shade:
                st["mode"][k] = mode
        view_btn.text = "Points" if "mesh" in st["mode"] else "Shaded"
        for k in range(2):
            show(k)
        update_status()

    def toggle_view():
        if view_btn.enabled:
            set_mode("points" if "mesh" in st["mode"] else "mesh")

    def point_size(f):
        st["size"] = float(np.clip(st["size"] * f, 1.0, 12.0))
        for k in range(2):
            if st["mode"][k] == "points":
                show(k)

    def on_key(e):
        if e.key in (gui.KeyName.LEFT_CONTROL, gui.KeyName.RIGHT_CONTROL):
            st["ctrl"] = e.type == gui.KeyEvent.DOWN
            return gui.Widget.EventCallbackResult.IGNORED
        if e.type != gui.KeyEvent.DOWN:
            return gui.Widget.EventCallbackResult.IGNORED
        if e.key == gui.KeyName.Z and st["ctrl"]:
            undo()
        elif e.key == gui.KeyName.S:
            toggle_view()
        elif e.key == gui.KeyName.R:
            reset_view()
        elif e.key in (gui.KeyName.EQUALS, gui.KeyName.PLUS):
            point_size(1.4)
        elif e.key == gui.KeyName.MINUS:
            point_size(1 / 1.4)
        else:
            return gui.Widget.EventCallbackResult.IGNORED
        return gui.Widget.EventCallbackResult.CONSUMED  # no other key does anything here

    def on_close():
        save(closed=True)
        return True

    scene.set_on_mouse(on_mouse)
    scene.set_on_key(on_key)
    view_btn.set_on_clicked(toggle_view)
    undo_btn.set_on_clicked(undo)
    done_btn.set_on_clicked(win.close)
    win.set_on_close(on_close)
    for k in range(2):
        show(k)
    reset_view()
    update_status()
    save()
    # not app.run(): it holds Python's lock, so the window could not be brought forward
    for _ in range(3):
        app.run_one_tick()
    _foreground(TITLE)
    st["opened"] = time.time()
    save()
    while app.run_one_tick():
        if st["note"] and time.time() > st["note_until"]:
            st["note"] = ""
            update_status()



if __name__ == "__main__":
    try:
        _window(sys.argv[1], sys.argv[2])
    except Exception as e:  # report instead of dying silently
        json.dump({"error": f"{type(e).__name__}: {e}"}, open(sys.argv[2], "w"))
