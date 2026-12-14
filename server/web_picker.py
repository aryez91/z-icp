"""Z-ICP - Pick In 3D View in the web browser: the fallback when open3d cannot load.

open3d's Windows builds need a CPU with AVX, so on older PCs (and some virtual machines) its
window cannot open. This shows the same side-by-side view in the default web browser instead
(WebGL, no extra Python packages): a small local web server on 127.0.0.1 serves the page
(web_picker.html) and the scans, and gets the picks back. Only this computer can reach it,
and a random token in the address keeps other web pages out.

Each scan is shown either as points (a subsample, as in the open3d window) or, when its faces
are known, as a shaded surface. Scans up to MAX_TRIS triangles start shaded; denser ones start
as points (they look solid anyway) and are loaded as surfaces only when the person asks (S),
up to HARD_MAX_TRIS.

run() blocks until the person presses Done, closes the tab, or the time runs out, and returns
the picks as (scan, vertex index) pairs, scan 0 = Source, 1 = Target, in pick order.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "web_picker.html")
MAX_TRIS = 1_000_000        # per scan: denser scans start as points (they look solid anyway)
HARD_MAX_TRIS = 30_000_000  # per scan: never sent as a surface, even when asked for
GONE_AFTER = 180.0   # no sign of the page for this long (tab closed, browser quit): finish
FIRST_CONTACT = 120.0  # the browser has this long to load the page


class WebPickError(Exception):
    pass


def triangles(faces):
    """(n, 3) or (n, 4) faces, -1 = no 4th corner -> (m, 3) triangles, or None."""
    if faces is None:
        return None
    f = np.asarray(faces)
    if f.ndim != 2 or f.shape[1] not in (3, 4) or not len(f):
        return None
    if f.shape[1] == 3:
        return f
    quad = f[:, 3] >= 0
    return np.vstack((f[:, :3], f[quad][:, [0, 2, 3]]))


def triangle_count(faces) -> int:
    if faces is None:
        return 0
    f = np.asarray(faces)
    if f.ndim != 2 or f.shape[1] not in (3, 4):
        return 0
    return len(f) + (int(np.count_nonzero(f[:, 3] >= 0)) if f.shape[1] == 4 else 0)


def _int8_normals(v):
    """Unit vectors -> int8 (zero rows stay zero: drawn unlit)."""
    ln = np.linalg.norm(v, axis=1, keepdims=True)
    ln[ln == 0] = 1.0
    return np.clip(np.round(v / ln * 127), -127, 127).astype("i1")


class Scan:
    """One scan's display data, built when first asked for and then kept."""

    def __init__(self, name, pts, nrm, faces, sub_idx, signs, x0):
        self.name = name
        self.pts = np.asarray(pts)
        self.nrm = None if nrm is None or len(nrm) != len(pts) else np.asarray(nrm)
        self.faces = faces
        self.sub_idx = np.asarray(sub_idx)
        self.signs = np.asarray(signs, float)
        self.ntris = triangle_count(faces)
        # placement from the whole scan, so points and surface line up exactly:
        # centred, scaled to diagonal 1, its left edge at x0, ZBrush's upright view axes
        lo, hi = self._bounds()
        self.size = float(np.linalg.norm(hi - lo)) or 1.0
        self.centre = (lo + hi) / 2
        self.half = (hi[0] - lo[0]) / self.size / 2
        self.shift = np.array([x0 + self.half, 0.0, 0.0])
        self.cache = {}
        self.lock = threading.Lock()

    def _bounds(self):
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        for at in range(0, len(self.pts), 2_000_000):  # no full-size temporary
            v = self.pts[at:at + 2_000_000] * self.signs
            lo, hi = np.minimum(lo, v.min(axis=0)), np.maximum(hi, v.max(axis=0))
        return lo, hi

    @property
    def can_shade(self):
        return self.faces is not None and 0 < self.ntris <= HARD_MAX_TRIS

    def start_mode(self):
        return "mesh" if self.faces is not None and 0 < self.ntris <= MAX_TRIS else "points"

    def display(self, idx):
        v = (self.pts[idx] * self.signs - self.centre) / self.size + self.shift
        return v.astype("<f4")

    def build(self, mode):
        """{"idx", "pos", "nrm", "tris"} for "points" or "mesh"; raises WebPickError."""
        with self.lock:
            if mode in self.cache:
                return self.cache[mode]
            try:
                d = self._build(mode)
            except MemoryError:
                raise WebPickError(f"Not enough memory to show the {self.name} as a surface. "
                                   "It stays as points.")
            self.cache[mode] = d
            return d

    def _build(self, mode):
        if mode == "points":
            idx = self.sub_idx
            nrm = _int8_normals(self.nrm[idx] * self.signs) if self.nrm is not None else None
            return {"idx": idx.astype("<u4"), "pos": self.display(idx), "nrm": nrm, "tris": None}
        if not self.can_shade:
            why = ("it has no faces" if self.faces is None else
                   f"it has {self.ntris / 1e6:.0f} million triangles, more than a browser "
                   f"can draw ({HARD_MAX_TRIS // 1_000_000} million)")
            raise WebPickError(f"The {self.name} cannot be shown as a surface: {why}.")
        tris = triangles(self.faces)
        if tris.min() < 0 or tris.max() >= len(self.pts):
            raise WebPickError(f"The {self.name}'s faces could not be read.")
        used = np.unique(tris)  # vertices on no face would only be loose dots
        remap = np.full(len(self.pts), -1, dtype=np.int64)
        remap[used] = np.arange(len(used))
        t = remap[tris].astype("<u4")
        del tris, remap
        if self.nrm is not None:
            n = self.nrm[used] * self.signs
        else:  # face normals summed per vertex
            p = self.display(used).astype(np.float64)
            n = np.zeros_like(p)
            for at in range(0, len(t), 1_000_000):
                c = t[at:at + 1_000_000].astype(np.int64)
                fn = np.cross(p[c[:, 1]] - p[c[:, 0]], p[c[:, 2]] - p[c[:, 0]])
                for k in range(3):
                    for ax in range(3):
                        n[:, ax] += np.bincount(c[:, k], weights=fn[:, ax], minlength=len(p))
        return {"idx": used.astype("<u4"), "pos": self.display(used), "nrm": _int8_normals(n),
                "tris": t}


def layout(src, tgt, signs):
    """Display positions of whole scans side by side (Source left), as the page shows them."""
    a = Scan("Source", src, None, None, np.arange(len(src)), signs, 0.0)
    b = Scan("Target", tgt, None, None, np.arange(len(tgt)), signs, 2 * a.half + 0.15)
    return np.vstack((a.display(np.arange(len(src))), b.display(np.arange(len(tgt)))))


class _Session:
    def __init__(self, scans, title):
        self.scans, self.title = scans, title
        self.token = secrets.token_urlsafe(16)
        self.picked: list = []  # [scan, vertex, x, y, z] as the page sent them
        self.done = False
        self.closed = False
        self.first_seen = 0.0
        self.last_seen = 0.0
        self.lock = threading.Lock()

    def seen(self):
        now = time.time()
        with self.lock:
            self.last_seen = now
            if not self.first_seen:
                self.first_seen = now


def _handler(s: _Session):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _query(self):
            q = parse_qs(urlparse(self.path).query)
            if q.get("t", [""])[0] != s.token:
                self.send_error(403)
                return None
            s.seen()
            return q

        def _send(self, body: bytes, ctype: str):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj):
            self._send(json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            if urlparse(self.path).path == "/favicon.ico":  # the tab's icon: no token needed
                ico = os.path.join(HERE, "z-icp.ico")
                if not os.path.isfile(ico):
                    return self.send_error(404)
                with open(ico, "rb") as f:
                    return self._send(f.read(), "image/x-icon")
            q = self._query()
            if q is None:
                return
            path = urlparse(self.path).path
            if path == "/":
                with open(PAGE, "rb") as f:
                    self._send(f.read(), "text/html; charset=utf-8")
            elif path == "/meta":
                self._json({"title": s.title, "picked": s.picked,
                            "scans": [{"name": c.name, "mode": c.start_mode(),
                                       "can_shade": c.can_shade, "tris": c.ntris}
                                      for c in s.scans]})
            elif path in ("/info", "/bin"):
                try:
                    c = s.scans[int(q.get("scan", ["0"])[0])]
                    mode = q.get("mode", ["points"])[0]
                    d = c.build(mode if mode in ("points", "mesh") else "points")
                except WebPickError as e:
                    return self._json({"error": str(e)})
                except (ValueError, IndexError):
                    return self.send_error(400)
                if path == "/info":
                    return self._json({"nv": int(len(d["idx"])), "normals": d["nrm"] is not None,
                                       "tris": 0 if d["tris"] is None else int(len(d["tris"]))})
                arr = d.get(q.get("what", [""])[0])
                if not isinstance(arr, np.ndarray):
                    return self.send_error(404)
                self._send(arr.tobytes(), "application/octet-stream")
            elif path == "/ping":
                self._json({})
            else:
                self.send_error(404)

        def do_POST(self):
            if self._query() is None:
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}")
                picked = []
                for p in d.get("picked", []):
                    sc, vi = int(p[0]), int(p[1])
                    if sc in (0, 1) and 0 <= vi < len(s.scans[sc].pts):
                        picked.append([sc, vi] + [float(x) for x in p[2:5]])
            except (ValueError, TypeError, IndexError):
                self.send_error(400)
                return
            with s.lock:
                s.picked = picked
                if d.get("done"):
                    s.done = True
                if d.get("closed"):
                    s.closed = True
            self._json({})
    return H


def run(src, src_nrm, tgt, tgt_nrm, signs, title: str, timeout: float = 3600.0,
        open_url=None, src_faces=None, tgt_faces=None, src_sub=None, tgt_sub=None):
    """Shows the view in the browser; returns ([(scan, vertex index), ...], time the page
    opened). *_sub: the vertices shown in points view (default: all)."""
    a = Scan("Source", src, src_nrm, src_faces,
             np.arange(len(src)) if src_sub is None else src_sub, signs, 0.0)
    b = Scan("Target", tgt, tgt_nrm, tgt_faces,
             np.arange(len(tgt)) if tgt_sub is None else tgt_sub, signs, 2 * a.half + 0.15)
    s = _Session([a, b], title)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(s))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={s.token}"

    def result():
        return [(p[0], p[1]) for p in s.picked], s.first_seen
    try:
        (open_url or webbrowser.open)(url)
        t0 = time.time()
        while True:
            time.sleep(0.1)
            now = time.time()
            with s.lock:
                if s.done or s.closed:
                    return result()
                if not s.first_seen and now - t0 > FIRST_CONTACT:
                    raise WebPickError("The 3D view could not open in your web browser. "
                                       "Is a default browser set in Windows?")
                if s.first_seen and now - s.last_seen > GONE_AFTER:
                    return result()  # tab closed without a goodbye
                if now - t0 > timeout:
                    raise WebPickError("The 3D view was open for over an hour and was closed.")
    finally:
        httpd.shutdown()
        httpd.server_close()
