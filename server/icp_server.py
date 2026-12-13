"""Z-ICP - local alignment server.

ZBrush's embedded Python has no numpy/scipy, so the plugin exports the two SubTools as OBJ and
asks this small HTTP service (localhost only) to compute the alignment.

    python icp_server.py [--port 8765] [--workdir <folder>]

The ZBrush plugin talks to it through files in <workdir>/ipc (ZBrush's embedded Python cannot
reliably open sockets):
    heartbeat.json          written twice a second while the server is alive
    req_<id>.json           a job (or {"cmd": "shutdown"}) dropped by the plugin
    status_<id>.json        progress and result, written by the server

The same jobs are also available over HTTP for other clients (JSON):
    GET  /health            -> {"ok": true, "version": ..., "busy": bool}
    POST /align   {job}     -> {"job_id": "..."}        (see icp_core.run_alignment)
    GET  /job/<id>          -> {"state": "running|done|error", "progress": 0..1, "text": ...,
                                "result": {...} | "error": "..."}
    POST /shutdown          -> stops the server
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import icp_core  # noqa: E402

VERSION = "1.3.4"
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
WORK_LOCK = threading.Lock()  # one alignment at a time
WORKDIR = None


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def _write_json(path: str, obj) -> None:
    """Atomic write; retries because a reader on Windows may briefly hold the file open."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    for _ in range(50):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.02)
    os.remove(tmp)


def _run_job(job_id: str, job: dict, status_path: str | None = None) -> None:
    state = JOBS[job_id]
    last = [0.0]

    def publish(force=False):
        if status_path and (force or time.time() - last[0] > 0.15):
            last[0] = time.time()
            _write_json(status_path, state)

    def progress(frac, text):
        state["progress"], state["text"] = frac, text
        publish()

    try:
        _run_job_inner(job_id, job, state, progress)
    finally:
        publish(True)


def _run_job_inner(job_id, job, state, progress) -> None:
    with WORK_LOCK:
        try:
            log(f"job {job_id}: {job.get('mode')}  src={job.get('source_obj')}")
            result = icp_core.run_alignment(job, progress)
            state.update(state="done", progress=1.0, text="Done", result=result)
            log(f"job {job_id}: done in {result.get('seconds')} s")
            if WORKDIR:
                with open(os.path.join(WORKDIR, "last_result.json"), "w") as f:
                    json.dump(result, f, indent=1)
        except icp_core.AlignError as e:
            state.update(state="error", error=str(e), code=getattr(e, "code", ""))
            log(f"job {job_id}: {e}")
        except MemoryError:
            state.update(state="error", error=icp_core.OUT_OF_MEMORY)
            log(f"job {job_id}: out of memory\n{traceback.format_exc()}")
        except Exception as e:  # unexpected: give the plugin the details
            state.update(state="error", error=f"{type(e).__name__}: {e}",
                         traceback=traceback.format_exc())
            log(f"job {job_id}: FAILED\n{traceback.format_exc()}")


class Handler(BaseHTTPRequestHandler):
    server_version = "Z-ICP/" + VERSION

    def log_message(self, *a):  # keep the console quiet (the plugin polls a lot)
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send({"ok": True, "version": VERSION, "busy": WORK_LOCK.locked(),
                        "python": sys.version.split()[0]})
        elif self.path.startswith("/job/"):
            job = JOBS.get(self.path[5:])
            self._send(job if job else {"state": "error", "error": "unknown job"},
                       200 if job else 404)
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send({"error": "bad json"}, 400)
        if self.path == "/align":
            job_id = uuid.uuid4().hex[:12]
            _new_job(job_id, payload)
            self._send({"job_id": job_id})
        elif self.path == "/shutdown":
            self._send({"ok": True})
            log("shutdown requested")
            self.server.stop_event.set()
        else:
            self._send({"error": "not found"}, 404)


def _new_job(job_id: str, payload: dict, status_path: str | None = None) -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {"state": "running", "progress": 0.0, "text": "Queued"}
        for old in list(JOBS)[:-20]:
            JOBS.pop(old, None)
    threading.Thread(target=_run_job, args=(job_id, payload, status_path), daemon=True).start()


def _heartbeat_age(path: str) -> float:
    try:
        with open(path, "r", encoding="utf-8") as f:
            hb = json.load(f)
        return abs(time.time() - float(hb["time"])) if hb.get("pid") != os.getpid() else 1e9
    except (OSError, ValueError, KeyError):
        return 1e9


def pid_alive(pid: int) -> bool:
    """True while the process exists (used to follow ZBrush and quit when it closes)."""
    if os.name == "nt":
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if not h:  # 87 = invalid parameter: no such process; anything else, assume it runs
            return ctypes.get_last_error() != 87
        try:
            return k.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch_parent(pid: int, stop: threading.Event) -> None:
    """Stops the server once the program that started it (ZBrush) has closed."""
    while not stop.wait(3.0):
        if not pid_alive(pid):
            log(f"ZBrush (PID {pid}) has closed - stopping.")
            stop.set()


def ipc_loop(ipc: str, stop: threading.Event) -> None:
    """Serves jobs dropped as files by the ZBrush plugin."""
    hb_path = os.path.join(ipc, "heartbeat.json")
    last_hb = 0.0
    while not stop.is_set():
        now = time.time()
        if now - last_hb > 0.5:
            last_hb = now
            try:
                _write_json(hb_path, {"time": now, "pid": os.getpid(), "version": VERSION,
                                      "python": sys.version.split()[0],
                                      "busy": WORK_LOCK.locked()})
            except OSError as e:
                log("heartbeat failed:", e)
        try:
            names = [n for n in os.listdir(ipc) if n.startswith("req_") and n.endswith(".json")]
        except OSError:
            names = []
        for name in names:
            path = os.path.join(ipc, name)
            claimed = path + f".{os.getpid()}.claimed"
            try:
                os.replace(path, claimed)  # only one server instance wins
                with open(claimed, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                os.remove(claimed)
            except (OSError, ValueError):
                continue
            job_id = name[4:-5]
            if payload.get("cmd") == "shutdown":
                log("shutdown requested")
                stop.set()
            else:
                _new_job(job_id, payload, os.path.join(ipc, f"status_{job_id}.json"))
        time.sleep(0.1)
    try:
        os.remove(hb_path)
    except OSError:
        pass


def main() -> None:
    global WORKDIR
    ap = argparse.ArgumentParser(description="Z-ICP alignment server")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--parent-pid", type=int, default=0,
                    help="quit when this process (ZBrush) exits; 0 = keep running")
    args = ap.parse_args()
    WORKDIR = args.workdir
    stop = threading.Event()
    if args.parent_pid:
        threading.Thread(target=watch_parent, args=(args.parent_pid, stop), daemon=True).start()
    ipc = None
    if WORKDIR:
        ipc = os.path.join(WORKDIR, "ipc")
        os.makedirs(ipc, exist_ok=True)
        if _heartbeat_age(os.path.join(ipc, "heartbeat.json")) < 2.0:
            log("Another Z-ICP server is already running for this folder - exiting.")
            sys.exit(0)
        for old in os.listdir(ipc):  # leftovers of an earlier session
            if old.startswith(("req_", "status_")):
                try:
                    os.remove(os.path.join(ipc, old))
                except OSError:
                    pass

    httpd = None
    try:
        ThreadingHTTPServer.allow_reuse_address = False
        httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        httpd.stop_event = stop
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        log(f"Z-ICP server {VERSION} listening on http://127.0.0.1:{args.port}, "
            f"Python {sys.version.split()[0]} ({sys.executable})")
    except OSError as e:
        log(f"HTTP port {args.port} not available ({e}); serving file requests only.")
        if not ipc:
            sys.exit(2)
    if ipc:
        log(f"watching {ipc}")
    try:
        if ipc:
            ipc_loop(ipc, stop)
        else:
            while not stop.wait(0.5):
                pass
    except KeyboardInterrupt:
        pass
    if httpd:
        httpd.shutdown()
    log("server stopped")


if __name__ == "__main__":
    main()
