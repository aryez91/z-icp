"""Z-ICP - Pick In 3D View in the web browser: the fallback when open3d cannot load.

open3d's Windows builds need a CPU with AVX, so on older PCs (and some virtual machines) its
window cannot open. This shows the same side-by-side view in the default web browser instead
(WebGL, no extra Python packages): a small local web server on 127.0.0.1 serves the page
(web_picker.html) and the points, and gets the picks back. Only this computer can reach it,
and a random token in the address keeps other web pages out.

run() blocks until the person presses Done, closes the tab, or the time runs out, and returns
the picked display indices in the same form as the open3d window: indices below n_src are on
the Source, the rest on the Target (minus n_src).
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
GONE_AFTER = 180.0   # no sign of the page for this long (tab closed, browser quit): finish
FIRST_CONTACT = 120.0  # the browser has this long to load the page


class WebPickError(Exception):
    pass


def layout(src, tgt, signs):
    """Display positions: each scan centred, scaled to diagonal 1, side by side along X with a
    15% gap, in ZBrush's upright view axes (same as the open3d window)."""
    out, x = [], 0.0
    for pts in (src, tgt):
        v = np.asarray(pts, float) * signs
        lo, hi = v.min(axis=0), v.max(axis=0)
        size = float(np.linalg.norm(hi - lo)) or 1.0
        v = (v - (lo + hi) / 2) / size
        half = (hi[0] - lo[0]) / size / 2
        v[:, 0] += x + half
        x += 2 * half + 0.15
        out.append(v)
    return np.vstack(out).astype("<f4")


def _normals(nrm, n, signs):
    """int8 unit normals in display axes, or None."""
    if nrm is None or len(nrm) != n:
        return None
    v = np.asarray(nrm, float) * signs
    ln = np.linalg.norm(v, axis=1, keepdims=True)
    ln[ln == 0] = 1.0
    return np.clip(np.round(v / ln * 127), -127, 127).astype("i1")


class _Session:
    def __init__(self, pos, nrm, n_src, title):
        self.pos, self.nrm, self.n_src, self.title = pos, nrm, n_src, title
        self.token = secrets.token_urlsafe(16)
        self.picked: list[int] = []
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

        def _ok(self):
            q = parse_qs(urlparse(self.path).query)
            if q.get("t", [""])[0] != s.token:
                self.send_error(403)
                return False
            s.seen()
            return True

        def _send(self, body: bytes, ctype: str):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._ok():
                return
            path = urlparse(self.path).path
            if path == "/":
                with open(PAGE, "rb") as f:
                    self._send(f.read(), "text/html; charset=utf-8")
            elif path == "/meta":
                meta = {"n": int(len(s.pos)), "n_src": int(s.n_src), "title": s.title,
                        "normals": s.nrm is not None, "picked": s.picked}
                self._send(json.dumps(meta).encode(), "application/json")
            elif path == "/pos":
                self._send(s.pos.tobytes(), "application/octet-stream")
            elif path == "/nrm" and s.nrm is not None:
                self._send(s.nrm.tobytes(), "application/octet-stream")
            elif path == "/ping":
                self._send(b"{}", "application/json")
            else:
                self.send_error(404)

        def do_POST(self):
            if not self._ok():
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}")
                picked = [int(i) for i in d.get("picked", []) if 0 <= int(i) < len(s.pos)]
            except (ValueError, TypeError):
                self.send_error(400)
                return
            with s.lock:
                s.picked = picked
                if d.get("done"):
                    s.done = True
                if d.get("closed"):
                    s.closed = True
            self._send(b"{}", "application/json")
    return H


def run(src, src_nrm, tgt, tgt_nrm, signs, title: str, timeout: float = 3600.0,
        open_url=None) -> tuple[list[int], float]:
    """Shows the view in the browser; returns (picked display indices, time the page opened)."""
    signs = np.asarray(signs, float)
    pos = layout(src, tgt, signs)
    n_src = len(src)
    ns, nt = _normals(src_nrm, len(src), signs), _normals(tgt_nrm, len(tgt), signs)
    nrm = np.vstack([ns, nt]) if ns is not None and nt is not None else None
    s = _Session(pos, nrm, n_src, title)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(s))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={s.token}"
    try:
        (open_url or webbrowser.open)(url)
        t0 = time.time()
        while True:
            time.sleep(0.1)
            now = time.time()
            with s.lock:
                if s.done or s.closed:
                    return list(s.picked), s.first_seen
                if not s.first_seen and now - t0 > FIRST_CONTACT:
                    raise WebPickError("The 3D view could not open in your web browser. "
                                       "Is a default browser set in Windows?")
                if s.first_seen and now - s.last_seen > GONE_AFTER:
                    return list(s.picked), s.first_seen  # tab closed without a goodbye
                if now - t0 > timeout:
                    raise WebPickError("The 3D view was open for over an hour and was closed.")
    finally:
        httpd.shutdown()
        httpd.server_close()
