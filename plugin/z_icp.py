"""Z-ICP - point-pair + ICP alignment of SubTools, for ZBrush 2026/2027 (Python scripting).

Adds the sub-palette  ZPlugin > Z-ICP.

How it works
------------
ZBrush's Python API cannot read vertices, so this plugin:
  1. reads picked points from the Transpose action line (its start point snaps to the surface),
  2. exports the Source and Target SubTools (binary GoZ or OBJ) to a Z-ICP folder next to the ZTL,
  3. asks the local Z-ICP server (numpy/scipy, started automatically) for the alignment,
  4. re-imports the moved Source over the same SubTool (same topology, so polypaint, masks and
     subdivision levels survive).

ZBrush runs this file at startup once enable_autoload.bat has been run (it adds this folder
to ZBRUSH_PLUGIN_PATH). It can also be loaded by hand: ZScript > Python Scripting > Load.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

import zbrush.commands as zbc

__version__ = "1.4.0"

TITLE = "Z-ICP"
ROOT = "ZPlugin:Z-ICP"

try:
    PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:  # executed from a string: look for this file on ZBRUSH_PLUGIN_PATH
    PLUGIN_DIR = os.getcwd()
    for _p in os.environ.get("ZBRUSH_PLUGIN_PATH", "").split(os.pathsep):
        if _p and os.path.isfile(os.path.join(_p, "z_icp.py")):
            PLUGIN_DIR = _p
            break
PROJECT_DIR = os.path.dirname(PLUGIN_DIR)
_d = PLUGIN_DIR
for _ in range(4):  # the project folder is the ancestor that holds server/icp_server.py
    if os.path.isfile(os.path.join(_d, "server", "icp_server.py")):
        PROJECT_DIR = _d
        break
    _d = os.path.dirname(_d)
WORK_DIR = os.path.join(PROJECT_DIR, "work")  # logs, state, server link (small files)
STATE_FILE = os.path.join(WORK_DIR, "state.json")
CONFIG_FILE = os.path.join(PROJECT_DIR, "config.json")
SERVER_SCRIPT = os.path.join(PROJECT_DIR, "server", "icp_server.py")
LOG_FILE = os.path.join(WORK_DIR, "plugin.log")
DATA_FOLDER_NAME = "Z-ICP"  # created next to the ZTL for the big exchange files

# name: (default, step (0 = continuous), min, max, tooltip)
SLIDERS = {
    "ICP Iterations": (60, 1, 5, 300, "Maximum ICP iterations (stops earlier when converged)."),
    "Overlap %": (80, 1, 10, 100, "How much of the Source is expected to overlap the Target. "
                                  "The worst matches beyond this are ignored each iteration."),
    "Max Dist %": (3, 0, 0, 30, "Ignore matches farther apart than this % of the Target's "
                                  "size. 0 = no limit. Lower it for a tight final fit."),
    "Samples K": (50, 1, 5, 500, "Thousands of Source points sampled for ICP. More = slower, "
                                 "slightly more accurate."),
    "Merge Depth": (10, 1, 6, 13, "Detail of the merged mesh. 10 resolves about 1/1000 of the "
                                  "model's size; each step up doubles the detail and roughly "
                                  "quadruples the polygons and time."),
    "Trim %": (0, 0, 0, 20, "Cut away this % of the merged surface where the scans give the "
                            "least support (bridged holes). 0 keeps it watertight."),
}
SWITCHES = {
    "Allow Scale": (True, "Point pairs and ICP may also change the Source's size, e.g. to "
                          "fit photogrammetry to a scanner's true scale. ICP measures the "
                          "scale over the whole overlapping surface. Auto Align and Next "
                          "Candidate always keep the size (they are for scans at the same "
                          "scale). Turn off to keep the size in Points + ICP and ICP Refine too."),
    "Pt To Plane": (True, "Point-to-plane ICP (slides along surfaces, converges faster). "
                          "Turn off for very noisy scans."),
    "Ignore Masked": (True, "ICP skips masked areas on both SubTools, so parts that differ "
                            "between the scans (supports, a moved limb, noise) cannot pull "
                            "the fit. The whole Source still moves. Point pairs are not "
                            "affected."),
    "Binary Export": (True, "Exchange meshes with the server as binary GoZ files instead of "
                            "OBJ text: much faster on big scans. Checked against OBJ on first "
                            "use and switched off by itself if ZBrush handles it differently."),
    "Target Fills Gaps": (True, "When merging, the Target (e.g. photogrammetry) is only used "
                                "where no other scan covers the surface, so the more accurate "
                                "scans are not averaged with it."),
    "Reuse Target": (True, "Skip re-exporting the Target when it has not changed since the "
                           "last run. Turn off for one run after sculpting the Target."),
}


class UserError(Exception):
    """Shown to the user as a plain message."""


class ServerError(UserError):
    """An error reported by the alignment server; ``code`` names the ones we can react to."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class GozProblem(Exception):
    """The binary (GoZ) path did not work here; the caller falls back to OBJ."""


# ----------------------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------------------
def _log(*parts) -> None:
    try:
        os.makedirs(WORK_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + " ".join(str(p) for p in parts) + "\n")
            f.flush()
            os.fsync(f.fileno())  # must survive a hang/crash right after this line
    except OSError:
        pass


def _try(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _item(name: str) -> str:
    return f"{ROOT}:{name}"


def _status(text: str, progress: float = 0.0) -> None:
    _try(lambda: zbc.set_notebar_text(text, float(min(max(progress, 0.0), 1.0))))


def _load_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


STATE = {"source_id": None, "target_id": None, "src_points": [], "tgt_points": [], "auto": None, "merge": [],
         "signs": None, "undo": [], "goz": {"ok": None, "sign_rel": [1, 1, 1]},
         "target_cache": None}
STATE.update(_load_json(STATE_FILE, {}))
CONFIG = {"port": 8765, "python": "", "work_dir": "", "max_undo": 20, "backups": 0}
CONFIG.update(_load_json(CONFIG_FILE, {}))
MAX_UNDO = max(1, int(CONFIG.get("max_undo") or 20))
# Restore Source moves the Source back by the inverse of each alignment, so it needs no copy
# of the mesh. "backups": N in config.json also keeps a full copy for the last N alignments.
KEEP_BACKUPS = max(0, int(CONFIG.get("backups") or 0))


def _verbose() -> bool:
    """"verbose": true in config.json: every result in a dialog (for testing). Off by
    default: routine successes are one line in the note bar; errors and warnings pop up."""
    return bool(_load_json(CONFIG_FILE, {}).get("verbose"))


def _save_state() -> None:
    os.makedirs(WORK_DIR, exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(STATE, f, indent=1)


_REFRESHING = False


def _refresh_counts() -> None:
    """Shows the point counts in the two display sliders.

    zbc.set() fires the slider's own callback, so this must never re-enter itself and only
    writes when the value actually differs.
    """
    global _REFRESHING
    if _REFRESHING:
        return
    _REFRESHING = True
    try:
        for name, key in (("Src Pts", "src_points"), ("Tgt Pts", "tgt_points")):
            want = float(len(STATE[key]))
            if _try(lambda: float(zbc.get(_item(name)))) != want:
                _try(lambda: zbc.set(_item(name), want))
    finally:
        _REFRESHING = False


# ----------------------------------------------------------------------------------------
# ZBrush side
# ----------------------------------------------------------------------------------------
def _active_id() -> int:
    sid = int(zbc.get_subtool_id())
    if sid < 0 and int(zbc.get_active_subtool_index()) < 0:
        raise UserError("No active SubTool. Load a tool and enter Edit mode first.")
    return sid


def _index_of(subtool_id, what: str) -> int:
    if subtool_id is None:
        raise UserError(f"No {what} SubTool chosen yet. Select it and press 'Set {what}'.")
    idx = int(zbc.locate_subtool(int(subtool_id)))
    if idx < 0:
        raise UserError(f"The {what} SubTool is not in the active tool any more. "
                        f"Select it and press 'Set {what}' again.")
    return idx


def _role_of_active() -> str:
    sid = _active_id()
    if STATE["source_id"] is not None and sid == STATE["source_id"]:
        return "src"
    if STATE["target_id"] is not None and sid == STATE["target_id"]:
        return "tgt"
    raise UserError("The active SubTool is neither the Source nor the Target.\n"
                    "Select one of them (Alt+click it), or use Set Source / Set Target.")


NOT_A_MESH = ("The active tool is not a mesh that Z-ICP can read (ZBrush gave no points "
              "for it; the active tool is '{tool}').\n"
              "Load or select your scans first: both as SubTools of one PolyMesh3D tool, "
              "in Edit mode. A ZBrush primitive needs Tool > Make PolyMesh3D first.")


def _bbox() -> list:
    box = _try(lambda: list(zbc.query_mesh3d(2, 1)))
    if not box or len(box) != 6:
        try:
            box = list(zbc.query_mesh3d(2, None))
        except SystemError:  # ZBrush's reply when the active tool has no mesh
            tool = _try(lambda: zbc.get_active_tool_path(), "?")
            raise UserError(NOT_A_MESH.format(tool=tool))
    return [float(v) for v in box]


def _export_settings():
    names = ("Scale", "X Offset", "Y Offset", "Z Offset")
    vals = [_try(lambda n=n: float(zbc.get(f"Tool:Export:{n}"))) for n in names]
    return None if any(v is None for v in vals) else vals


def _subtool_info(index: int) -> dict:
    """Selects a SubTool and reads what the server needs to know about it."""
    if zbc.select_subtool(index) != 0:
        raise UserError(f"Could not select SubTool #{index}.")
    return {
        "bbox": _bbox(),
        "points": _try(lambda: int(zbc.query_mesh3d(0, None)[0])),
        "export": _export_settings(),
    }


def _export_active(path: str) -> None:
    """Exports the active SubTool; the file extension picks the format."""
    if os.path.exists(path):
        os.remove(path)
    zbc.set_next_filename(path)
    zbc.press("Tool:Export")
    zbc.set_next_filename("")
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        if path.lower().endswith(".goz"):
            raise GozProblem("ZBrush did not write a GoZ file")
        raise UserError(f"ZBrush did not write the export file:\n{path}\n"
                        "Is the SubTool a PolyMesh3D in Edit mode?")


def _import_error(source_id, points, want_bbox):
    """How far the freshly imported Source is from where it should be (None = fine)."""
    if _try(lambda: int(zbc.get_subtool_id())) != source_id:
        return "the import did not land on the Source SubTool"
    if points and _try(lambda: int(zbc.query_mesh3d(0, None)[0])) != points:
        return "the point count changed"
    got = _try(_bbox)
    if got and want_bbox:
        size = max(abs(want_bbox[3 + i] - want_bbox[i]) for i in range(3)) or 1.0
        off = max(abs(a - b) for a, b in zip(got, want_bbox)) / size
        if off > 0.01:
            _log("bbox mismatch", got, want_bbox)
            return f"its bounding box is {off * 100:.1f}% off"
    return None


_BAD_CHARS = '<>:"/\\|?*'


def _subtool_name() -> str:
    """Name of the active SubTool. ZBrush renames a SubTool after the file imported into it,
    so every file the plugin imports is named like this to keep the user's names."""
    name = os.path.basename(str(_try(zbc.get_active_tool_path, "") or "")) or "SubTool"
    name = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in name).strip(" .")
    return name or "SubTool"


def _writable_dir(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".write_test_{os.getpid()}")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def _data_dir() -> str:
    """Where the large export/import/backup files go: a Z-ICP folder next to the open
    ZTL when ZBrush reports one, else config.json's work_dir, else the plugin's work folder."""
    tool = str(_try(zbc.get_active_tool_path, "") or "")
    folder = os.path.dirname(tool)
    # After an import ZBrush reports the imported file as the tool path, which lies inside our
    # own data folder: climb out of it, or every run would nest a new data folder (and a new
    # copy of the Target) one level deeper.
    parts = os.path.normpath(folder).split(os.sep) if folder else []
    for k, part in enumerate(parts):
        if part.lower() in (DATA_FOLDER_NAME.lower(), "zbrushicp"):
            folder = os.sep.join(parts[:k]) or folder
            break
    work = os.path.normcase(os.path.abspath(WORK_DIR))
    if folder and os.path.normcase(os.path.abspath(folder)).startswith(work):
        folder = ""  # an import from the plugin's own work folder
    low = folder.lower()
    if (folder and os.path.isabs(folder) and os.path.isdir(folder)
            and "program files" not in low and "zbrush" not in os.path.basename(low)):
        cand = os.path.join(folder, DATA_FOLDER_NAME)
        if _writable_dir(cand):
            return cand
    if CONFIG.get("work_dir") and _writable_dir(CONFIG["work_dir"]):
        return CONFIG["work_dir"]
    os.makedirs(WORK_DIR, exist_ok=True)
    return WORK_DIR


def _remove(*paths) -> None:
    for p in paths:
        if p:
            _try(lambda p=p: os.remove(p))


def _drop_file(path) -> None:
    """Removes a file and the folders it leaves empty, up to the data folder."""
    if not path:
        return
    _remove(path)
    d = os.path.dirname(path)
    for _ in range(2):  # backups\<stamp>, then backups
        if not _try(lambda d=d: os.rmdir(d) or True, False):
            break
        d = os.path.dirname(d)


def _trim_undo() -> None:
    """At most MAX_UNDO steps, and mesh copies only on the newest KEEP_BACKUPS of them (plus
    the newest step when its import looked wrong). A step from before 1.5 is only a file:
    once its file goes, it and every older step go too."""
    undo = STATE["undo"]
    while len(undo) > MAX_UNDO:
        _drop_file(undo.pop(0).get("file"))
    for k in range(len(undo) - 1, -1, -1):
        step, age = undo[k], len(undo) - 1 - k
        if step.get("file") and age >= KEEP_BACKUPS and not (age == 0 and step.get("problem")):
            _drop_file(step["file"])
            step["file"] = None
            if "T" not in step:
                for old in undo[:k]:
                    _drop_file(old.get("file"))
                del undo[:k + 1]
                break


def _forget_other_target(data: str, keep: str) -> None:
    """The Target export is kept for Reuse Target, but only in the format in use now; with
    Reuse Target off it is not kept at all."""
    for ext in (".obj", ".GoZ"):
        path = os.path.join(data, "target" + ext)
        if os.path.normcase(path) != os.path.normcase(keep) or not _switch("Reuse Target"):
            if os.path.isfile(path):
                _remove(path)
                if os.path.normcase(path) == os.path.normcase(keep):
                    STATE["target_cache"] = None


def _import_over(index: int, path: str) -> None:
    if zbc.select_subtool(index) != 0:
        raise UserError(f"Could not select SubTool #{index}.")
    zbc.set_next_filename(path)
    zbc.press("Tool:Import")
    zbc.set_next_filename("")
    _try(lambda: zbc.update(1, True))


# ----------------------------------------------------------------------------------------
# server side
# ----------------------------------------------------------------------------------------
# The plugin and the server exchange files in work/ipc: opening sockets from ZBrush's embedded
# Python proved unreliable, plain files always work.
IPC_DIR = os.path.join(WORK_DIR, "ipc")
HEARTBEAT = os.path.join(IPC_DIR, "heartbeat.json")


def _heartbeat():
    """The server's heartbeat if it is fresh (server alive), else None."""
    hb = _load_json(HEARTBEAT, None)
    if hb and abs(time.time() - float(hb.get("time", 0))) < 3.0:
        return hb
    return None


def _server_alive() -> bool:
    return _heartbeat() is not None


def _send_request(req_id: str, payload: dict) -> None:
    os.makedirs(IPC_DIR, exist_ok=True)
    tmp = os.path.join(IPC_DIR, f"tmp_{req_id}.json")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, os.path.join(IPC_DIR, f"req_{req_id}.json"))


def _http_probe():
    """Only used by Self Test: can this Python reach the server's HTTP port at all?"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://127.0.0.1:{int(CONFIG.get('port', 8765))}/health"
    with opener.open(url, timeout=2) as r:
        return json.loads(r.read().decode())


def _python_exe() -> str:
    cands = [CONFIG.get("python") or "",
             os.path.join(PROJECT_DIR, "server", ".venv", "Scripts", "python.exe"),
             os.path.join(PROJECT_DIR, "server", ".venv", "bin", "python")]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return "python"


def _start_server() -> None:
    if _server_alive():
        return
    if not os.path.isfile(SERVER_SCRIPT):
        raise UserError(f"Server script not found:\n{SERVER_SCRIPT}")
    os.makedirs(WORK_DIR, exist_ok=True)
    # -I and a cleaned environment: ZBrush puts its own Python 3.11 library on PYTHONPATH,
    # which crashes any other Python version that inherits it.
    cmd = [_python_exe(), "-I", SERVER_SCRIPT, "--port", str(int(CONFIG.get("port", 8765))),
           "--workdir", WORK_DIR, "--parent-pid", str(os.getpid())]  # quits with ZBrush
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    _log("starting server:", cmd)
    try:
        out = open(os.path.join(WORK_DIR, "server.log"), "ab")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=flags, cwd=PROJECT_DIR, env=env)
    except Exception as e:
        raise UserError("Could not start the alignment server "
                        f"({type(e).__name__}: {e}).\n\nRun start_server.bat in\n{PROJECT_DIR}\n"
                        "and try again. If Python is not set up yet, run install.bat first.")
    for i in range(120):
        _status("Starting alignment server...", i / 120)
        if _server_alive():
            return
        time.sleep(0.25)
    raise UserError("The alignment server did not come up.\n"
                    f"Check the end of {os.path.join(WORK_DIR, 'server.log')}\n"
                    "or run start_server.bat by hand and try again.")


def _run_job(job: dict) -> dict:
    job_id = f"{int(time.time() * 1000):x}{os.getpid() % 0xffff:04x}"
    status_path = os.path.join(IPC_DIR, f"status_{job_id}.json")
    _send_request(job_id, job)
    t0 = time.time()
    dead_since = None
    try:
        while True:
            st = _load_json(status_path, None) or {}
            if st.get("state") == "done":
                return st["result"]
            if st.get("state") == "error":
                if st.get("traceback"):
                    _log("server traceback:\n" + st["traceback"])
                raise ServerError(st.get("error", "Unknown server error"), st.get("code", ""))
            _status(f"{TITLE}: {st.get('text', 'waiting for server')}",
                    float(st.get("progress", 0.0)))
            if _server_alive():
                dead_since = None
            else:
                dead_since = dead_since or time.time()
                if time.time() - dead_since > 15:
                    raise UserError("The alignment server stopped responding.\n"
                                    f"Check {os.path.join(WORK_DIR, 'server.log')}")
            if time.time() - t0 > 3600:
                raise UserError("Alignment timed out after an hour.")
            time.sleep(0.2)
    finally:
        _try(lambda: os.remove(status_path))


# ----------------------------------------------------------------------------------------
# actions
# ----------------------------------------------------------------------------------------
def _apply4(T, p):
    return [T[r][0] * p[0] + T[r][1] * p[1] + T[r][2] * p[2] + T[r][3] for r in range(3)]


def _slider(name: str) -> float:
    return float(_try(lambda: zbc.get(_item(name)), SLIDERS[name][0]))


def _switch(name: str) -> bool:
    return bool(_try(lambda: zbc.get(_item(name)), SWITCHES[name][0]))


def _disable_goz(reason: str) -> None:
    _log("binary export disabled:", reason)
    STATE["goz"] = {"ok": False, "sign_rel": [1, 1, 1], "reason": reason}
    STATE["target_cache"] = None
    _save_state()


def _matmul4(A, B):
    return [[sum(A[r][k] * B[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _inv_sim4(T):
    """Inverse of a rotation + uniform scale + translation 4x4."""
    m = [row[:3] for row in T[:3]]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
           - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    s2 = abs(det) ** (2.0 / 3.0) or 1.0  # scale squared
    R = [[T[c][r] / s2 for c in range(3)] for r in range(3)]  # (sR)^-1 = R^T / s
    t = [-sum(R[r][k] * T[k][3] for k in range(3)) for r in range(3)]
    return [R[0] + [t[0]], R[1] + [t[1]], R[2] + [t[2]], [0.0, 0.0, 0.0, 1.0]]


def _store_picks(result: dict, src_file: str, src_alt, restore_idx: int) -> str:
    """Keeps the pairs picked in the 3D window as the Source/Target landmarks."""
    _remove(src_file, src_alt)
    _try(lambda: zbc.select_subtool(restore_idx))
    sp, tp = result.get("source_points") or [], result.get("target_points") or []
    extra = f"\n{result['note']}" if result.get("note") else ""
    if not sp:
        zbc.message_ok("No point pairs were picked, so the points are unchanged." + extra, TITLE)
        return ""
    STATE["src_points"], STATE["tgt_points"] = sp, tp
    _save_state()
    _refresh_counts()
    if len(sp) < 3 or extra or _verbose():
        zbc.message_ok(f"{len(sp)} point pair{'s' if len(sp) != 1 else ''} picked." + extra +
                       ("\nAt least 3 are needed: press Pick In 3D View again." if len(sp) < 3
                        else ""), TITLE)
    return f"{TITLE}: {len(sp)} point pairs picked in the 3D view."


def _align(mode: str, force_obj: bool = False, init=None, candidate=None):
    src_idx = _index_of(STATE["source_id"], "Source")
    tgt_idx = _index_of(STATE["target_id"], "Target")
    if src_idx == tgt_idx:
        raise UserError("Source and Target are the same SubTool.")
    ns, nt = len(STATE["src_points"]), len(STATE["tgt_points"])
    if mode in ("points", "points_icp"):
        if ns != nt:
            raise UserError(f"Point pairs don't match up: {ns} on Source, {nt} on Target.\n"
                            "Pick them in the same order on both.")
        if ns < 3:
            raise UserError(f"At least 3 point pairs are needed (have {ns}).")
    restore_idx = int(zbc.get_active_subtool_index())
    _start_server()
    t_begin = time.time()

    goz = STATE.setdefault("goz", {"ok": None, "sign_rel": [1, 1, 1]})
    use_goz = not force_obj and _switch("Binary Export") and goz.get("ok") is not False
    trial = use_goz and goz.get("ok") is None  # first time: cross-check against OBJ
    ext = ".GoZ" if use_goz else ".obj"
    data = _data_dir()
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
    zbc.select_subtool(src_idx)
    src_name = _subtool_name()
    os.makedirs(os.path.join(data, "import"), exist_ok=True)
    src_file = os.path.join(data, "source" + ext)
    tgt_file = os.path.join(data, "target" + ext)
    out_file = os.path.join(data, "import", src_name + ext)
    src_alt = os.path.join(data, "source_check.obj") if trial else None
    out_alt = None
    if trial:
        os.makedirs(os.path.join(data, "import_obj"), exist_ok=True)
        out_alt = os.path.join(data, "import_obj", src_name + ".obj")

    try:
        _status(f"{TITLE}: exporting Target...", 0.02)
        tgt_info = _subtool_info(tgt_idx)
        stamp_tgt = {"id": STATE["target_id"], "file": tgt_file, "info": tgt_info}
        ignore_masked = _switch("Ignore Masked") and mode not in ("points", "pick")
        # A mask change is invisible from here, so the Target is always re-exported when masks
        # matter (cheap in binary; the server still reuses its search tree if nothing changed).
        reused = (_switch("Reuse Target") and not ignore_masked
                  and STATE.get("target_cache") == stamp_tgt and os.path.isfile(tgt_file))
        if not reused:
            STATE["target_cache"] = None
            _export_active(tgt_file)
            STATE["target_cache"] = stamp_tgt
            _save_state()
        _status(f"{TITLE}: exporting Source...", 0.05)
        src_info = _subtool_info(src_idx)
        _export_active(src_file)
        if trial:
            _export_active(src_alt)
    except GozProblem as e:
        _disable_goz(str(e))
        return _align(mode, True, init, candidate)
    t_export = time.time()

    shared = (src_info["export"] is not None and tgt_info["export"] is not None
              and abs(src_info["export"][0]) > 0
              and all(abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))
                      for a, b in zip(src_info["export"], tgt_info["export"])))
    use_pts = mode in ("points", "points_icp") or (ns and nt and ns == nt)
    job = {
        "mode": mode,
        "source_obj": src_file, "target_obj": tgt_file, "output_obj": out_file,
        "source_alt": src_alt, "output_alt": out_alt,
        "sign_rel": goz.get("sign_rel"),
        "source_bbox": src_info["bbox"], "target_bbox": tgt_info["bbox"],
        "source_point_count": src_info["points"], "target_point_count": tgt_info["points"],
        "source_points": STATE["src_points"] if use_pts else [],
        "target_points": STATE["tgt_points"] if use_pts else [],
        "shared_mapping": shared,
        "signs": STATE.get("signs"),
        # Auto Align is the same-scale path: it and its candidates never resize the Source
        "allow_scale": _switch("Allow Scale") and mode != "auto" and candidate is None,
        "ignore_masked": ignore_masked,
        "init_transform": init,
        "icp": {
            "iterations": int(_slider("ICP Iterations")),
            "overlap": _slider("Overlap %") / 100.0,
            "max_dist_pct": _slider("Max Dist %"),
            "samples": int(_slider("Samples K") * 1000),
            "point_to_plane": _switch("Pt To Plane"),
        },
    }
    _log("job:", {k: v for k, v in job.items() if not k.endswith("_points")})
    try:
        result = _run_job(job)
    except ServerError as e:
        _remove(src_file, src_alt)
        if use_goz and e.code == "goz_unsupported":
            _disable_goz(str(e))
            return _align(mode, True, init, candidate)
        raise
    except Exception:
        _remove(src_file, src_alt)
        raise
    _log("result:", {k: v for k, v in result.items() if k not in ("sign_scores",)})
    t_solve = time.time()
    if mode == "pick":
        return _store_picks(result, src_file, src_alt, restore_idx)

    # the undo step: the move itself (Restore Source applies its inverse), no mesh copy
    step = {"file": None, "T": result["transform_internal"], "signs": result.get("signs"),
            "data": data, "subtool_id": STATE["source_id"],
            "src_points": [list(p) for p in STATE["src_points"]],
            "auto": json.loads(json.dumps(STATE.get("auto")))}
    STATE["undo"].append(step)

    _status(f"{TITLE}: importing aligned Source...", 0.95)
    _import_over(src_idx, out_file)
    problem = _import_error(STATE["source_id"], src_info["points"], result.get("expected_bbox"))
    note = ""
    if trial:
        if problem:  # GoZ came back wrong: use the OBJ copy of the same result instead
            _disable_goz(f"import check failed: {problem}")
            _import_over(src_idx, out_alt)
            problem = _import_error(STATE["source_id"], src_info["points"],
                                    result.get("expected_bbox"))
            note = ("\n\nBinary export did not round-trip correctly in this ZBrush, so it "
                    "is now off and OBJ was used instead.")
        else:
            STATE["goz"] = {"ok": True, "sign_rel": result.get("sign_rel", [1, 1, 1])}
            if _verbose():
                note = "\n\nBinary export checked against OBJ: OK. Later runs will be faster."
    _remove(out_file, out_alt)  # only needed for the import; scans make these big
    # A full copy of the untouched export is kept only when asked for ("backups" in
    # config.json) or when the import looks wrong: undoing a move cannot repair a mesh
    # that ZBrush changed on import. Named after the SubTool so restoring keeps its name.
    keep = src_alt if trial else src_file
    if (KEEP_BACKUPS or problem) and os.path.isfile(keep):
        bdir = os.path.join(data, "backups", stamp)
        os.makedirs(bdir, exist_ok=True)
        step["file"] = os.path.join(bdir, src_name + os.path.splitext(keep)[1])
        step["problem"] = bool(problem)
        os.replace(keep, step["file"])
    _remove(src_file, src_alt)
    _trim_undo()
    _forget_other_target(data, tgt_file)
    warn = ""
    if problem:
        warn = (f"\n\nWARNING: after import {problem}. ZBrush may have changed the mesh on "
                "import. Use 'Restore Source' if it looks wrong.")

    T = result["transform_internal"]
    STATE["src_points"] = [_apply4(T, p) for p in STATE["src_points"]]
    # Auto Align remembers its candidate poses (relative to where the Source was when it ran)
    # and how far the Source has moved since, so Next Candidate can jump between them.
    auto = STATE.get("auto")
    if mode == "auto":
        info = result["auto"]
        auto = STATE["auto"] = {"source_id": STATE["source_id"],
                                "candidates": [c["T"] for c in info["candidates"]],
                                "overlaps": [c["overlap"] for c in info["candidates"]],
                                "index": 0, "total": T}
    elif auto and auto.get("source_id") == STATE["source_id"]:
        auto["total"] = _matmul4(T, auto["total"])
        if candidate is not None:
            auto["index"] = candidate
    if result.get("sign_source") == "picked-points":
        STATE["signs"] = result["signs"]
    _save_state()
    _try(lambda: zbc.select_subtool(restore_idx))
    t_end = time.time()

    u = float(result.get("unit_scale", 1.0))
    lines = []
    if mode == "auto" or candidate is not None:
        n_c = len(auto["candidates"])
        k = auto["index"]
        lines.append(f"Auto align: pose {k + 1} of {n_c},  "
                     f"{auto['overlaps'][k] * 100:.0f}% of the Source lies on the Target.")
        if n_c > 1:
            lines.append("Wrong orientation? Press 'Next Candidate'.")
    lm = result.get("landmarks")
    if lm:
        lines.append(f"Point pairs: {lm['pairs']},  RMS error {lm['rms'] * u:.4g},  "
                     f"worst {lm['max'] * u:.4g}")
        if abs(lm.get("scale", 1.0) - 1.0) > 1e-9:
            lines.append(f"Source scaled by {lm['scale']:.5f}")
        est = float(lm.get("scale_estimate", 1.0))
        if not _switch("Allow Scale") and abs(est - 1.0) > 0.01:
            rel = (1.0 / est - 1.0) * 100  # est resizes the Source onto the Target
            warn += (f"\n\nThe point pairs suggest the Source is {abs(rel):.1f}% "
                     f"{'larger' if rel > 0 else 'smaller'} than the Target. If the scans should match in size, turn on Allow Scale, press "
                     "Restore Source and align again.")
    ic = result.get("icp")
    if ic:
        lines.append(f"ICP: {ic['iterations']} iterations"
                     f"{' (converged)' if ic['converged'] else ''},  "
                     f"RMS {ic['rms_before'] * u:.4g} -> {ic['rms_after'] * u:.4g}")
        if ic.get("scaled"):
            sc_total = ic["scale_change"] * (lm.get("scale", 1.0) if lm else 1.0)
            lines.append(f"Scale: Source resized by {sc_total:.5f} "
                         f"({(sc_total - 1) * 100:+.2f}%), measured over the whole overlap.")
        elif not ic["converged"] and ic["iterations"] >= int(_slider("ICP Iterations")):
            warn += ("\n\nICP did not settle within the iteration limit. If the scans differ "
                     "in size, turn on Allow Scale; otherwise improve the starting position "
                     "(better point pairs or Auto Align) and press ICP Refine.")
        if ic.get("scaled"):
            if abs(sc_total - 1) > 0.10:
                warn += ("\n\nWARNING: that is a large size change. If both scans should "
                         "have the same scale, turn Allow Scale off and Restore Source.")
    mk = result.get("masked")
    if mk:
        if mk["source"] or mk["target"]:
            lines.append(f"Masked points ignored: Source {mk['source']:,} / "
                         f"Target {mk['target']:,}")
        if not (mk["source_has_mask_data"] and mk["target_has_mask_data"]):
            lines.append("Note: this export format carried no mask for "
                         + " and ".join(n for n, k in (("the Source", "source_has_mask_data"),
                                                      ("the Target", "target_has_mask_data"))
                                        if not mk[k]) + ", so nothing was ignored there.")
    lines.append("(distances in the model's export units)")
    lines.append(f"Time {t_end - t_begin:.1f} s:  export {t_export - t_begin:.1f}"
                 f"{' (Target reused)' if reused or result.get('target_cached') else ''},  solve {t_solve - t_export:.1f},  "
                 f"import {t_end - t_solve:.1f}   [{'binary' if use_goz else 'OBJ'}]")
    _log("timing:", lines[-1], result.get("timing"))
    if _verbose() or warn or note or (mk and not (mk["source_has_mask_data"]
                                                 and mk["target_has_mask_data"])):
        zbc.message_ok("\n".join(lines) + note + warn, TITLE)
        return None
    # routine success: one line in the note bar instead of a dialog
    short = []
    if mode == "auto" or candidate is not None:
        short.append(f"pose {auto['index'] + 1} of {len(auto['candidates'])}, "
                     f"{auto['overlaps'][auto['index']] * 100:.0f}% on Target")
    if lm:
        short.append(f"{lm['pairs']} pairs RMS {lm['rms'] * u:.3g}")
    if ic:
        short.append(f"ICP RMS {ic['rms_before'] * u:.3g} -> {ic['rms_after'] * u:.3g}")
        if ic.get("scaled"):
            short.append(f"scale {(sc_total - 1) * 100:+.2f}%")
    hint = ("  Wrong way? Next Candidate." if (mode == "auto" or candidate is not None)
            and len(auto["candidates"]) > 1 else "")
    return f"{TITLE}: aligned. {', '.join(short)}.  {t_end - t_begin:.1f} s.{hint}"


def _next_step() -> str:
    """One line for the note bar that says what to do next, from the current state."""
    if STATE.get("source_id") is None:
        return "Next: select the scan that should move and press Set Source."
    if STATE.get("target_id") is None:
        return "Next: select the reference scan and press Set Target."
    undo = STATE.get("undo") or []
    if undo and undo[-1].get("subtool_id") == STATE["source_id"]:
        return "Next: ICP Refine to tighten the fit, Restore Source to step back, or Merge."
    ns, nt = len(STATE.get("src_points") or []), len(STATE.get("tgt_points") or [])
    if ns or nt:
        if ns >= 3 and ns == nt:
            return "Next: Points + ICP (Allow Scale on fixes a size difference)."
        return ("Next: pick the same landmarks in the same order on both, 3 or more "
                f"(Source {ns} / Target {nt}), or use Pick In 3D View.")
    return ("Next: same scale? press Auto Align. Different scale? Pick In 3D View and "
            "pick 3+ point pairs.")


def _guard(fn):
    """Wraps a UI callback: user errors become messages, crashes get logged."""
    def wrapper(*args):
        note = ""
        try:
            note = fn(*args) or ""
        except UserError as e:
            _log("user error:", e)
            zbc.message_ok(str(e), TITLE)
        except Exception as e:
            _log(traceback.format_exc())
            zbc.message_ok(f"Unexpected error: {type(e).__name__}: {e}\n\nDetails in\n{LOG_FILE}",
                           TITLE)
        finally:
            # a returned string stays in the note bar as feedback, followed by what to do next
            hint = _try(_next_step, "")
            _status(f"{note}   {hint}" if note and hint else (note or hint), 0.0)
    wrapper.__name__ = getattr(fn, "__name__", "callback")
    wrapper.__wrapped__ = fn
    return wrapper


@_guard
def on_set_source(sender: str):
    STATE["source_id"] = _active_id()
    if STATE["target_id"] == STATE["source_id"]:
        STATE["target_id"] = None
    STATE["src_points"] = []
    STATE["auto"] = None
    _save_state()
    _refresh_counts()
    return f"{TITLE}: Source set (this mesh will move)."


@_guard
def on_set_target(sender: str):
    STATE["target_id"] = _active_id()
    if STATE["source_id"] == STATE["target_id"]:
        STATE["source_id"] = None
    STATE["tgt_points"] = []
    STATE["auto"] = None
    _save_state()
    _refresh_counts()
    return f"{TITLE}: Target set (this mesh stays put)."


@_guard
def on_swap(sender: str):
    if STATE["source_id"] is None or STATE["target_id"] is None:
        raise UserError("Set both a Source and a Target first.")
    STATE["source_id"], STATE["target_id"] = STATE["target_id"], STATE["source_id"]
    STATE["src_points"], STATE["tgt_points"] = STATE["tgt_points"], STATE["src_points"]
    STATE["auto"] = None
    _save_state()
    _refresh_counts()
    moving = "the active SubTool" if _try(_active_id) == STATE["source_id"] else "the other SubTool"
    return f"{TITLE}: swapped - {moving} is now the Source (it will move). Points kept."


@_guard
def on_pick_mode(sender: str) -> None:
    # Only switch to Move. Earlier versions also forced the Gizmo off from here, which left
    # ZBrush in an odd state (orange dot cursor), so that is now left to the user (Y).
    _log("pick mode: before", {p: _try(lambda p=p: zbc.get(p)) for p in
                               ("Transform:Draw Pointer", "Transform:Move", "Transform:Gizmo 3D")})
    _try(lambda: zbc.press("Transform:Move"))
    zbc.message_ok(
        "Pick mode (Move with the action line).\n\n"
        "1. Select the Source or Target SubTool (Alt+click it).\n"
        "2. Click-drag a short line that STARTS exactly on the landmark.\n"
        "3. Press 'Add Point'.\n\n"
        "Pick the same landmarks in the same order on both SubTools (3 or more).\n"
        "If you see the Gizmo instead of a line, press Y to switch it off.\n"
        "When done, press 'Draw Mode' (or Q) to sculpt and mask again.", TITLE)


@_guard
def on_draw_mode(sender: str):
    """Leaves Pick Mode: back to ZBrush's normal Draw mode (what Q does), where the brush
    sculpts and Ctrl+drag masks, instead of Move mode where a drag draws the action line."""
    draw, move = "Transform:Draw Pointer", "Transform:Move"

    def in_move():
        return _try(lambda: zbc.get(move), 0) > 0

    _log("draw mode: exists", _try(lambda: zbc.exists(draw)), "move =", _try(lambda: zbc.get(move)),
         "draw =", _try(lambda: zbc.get(draw)))
    # ZBrush builds differ in which of these actually switches the mode, so try them in turn
    # and stop as soon as Move is no longer the active mode.
    attempts = (("press draw", lambda: zbc.press(draw)),
                ("set draw", lambda: zbc.set(draw, 1)),
                ("un_press move", lambda: zbc.un_press(move)),
                ("toggle move", lambda: zbc.toggle(move)))
    readable = in_move()  # False: not in Move, or this ZBrush does not report button states
    for label, fn in attempts if readable else attempts[:3]:
        _try(fn)
        _log("draw mode:", label, "-> move =", _try(lambda: zbc.get(move)),
             "draw =", _try(lambda: zbc.get(draw)))
        if readable and not in_move():
            break
    if in_move():
        raise UserError("Could not switch back to Draw mode from the plugin.\n"
                        "Press Q on the keyboard instead.")
    return f"{TITLE}: Draw mode (if the brush still draws a line, press Q)."


@_guard
def on_add_point(sender: str):
    role = _role_of_active()
    if not _try(zbc.is_transpose_shown, True):
        raise UserError("No action line. Press 'Pick Mode', then click-drag a line that starts "
                        "on the landmark.")
    line = list(zbc.get_transpose())
    p = [float(line[0]), float(line[1]), float(line[2])]
    pts = STATE["src_points" if role == "src" else "tgt_points"]
    other = STATE["tgt_points" if role == "src" else "src_points"]
    for q in pts[-1:] + other[-1:]:
        if max(abs(a - b) for a, b in zip(p, q)) < 1e-7:
            raise UserError("That is the same action line as the previous point.\n"
                            "Draw a new line on the next landmark first.")
    pts.append(p)
    _save_state()
    _refresh_counts()
    name = "Source" if role == "src" else "Target"
    _log(f"point {name} #{len(pts)}: {p}")
    return (f"{TITLE}: {name} point #{len(pts)} added   "
            f"(Source {len(STATE['src_points'])} / Target {len(STATE['tgt_points'])})")


@_guard
def on_pick_3d(sender: str):
    return _align("pick")


@_guard
def on_undo_point(sender: str):
    role = _role_of_active()
    pts = STATE["src_points" if role == "src" else "tgt_points"]
    if pts:
        pts.pop()
        _save_state()
    _refresh_counts()
    return (f"{TITLE}: Source {len(STATE['src_points'])} / "
            f"Target {len(STATE['tgt_points'])} points")


@_guard
def on_clear_points(sender: str):
    STATE["src_points"], STATE["tgt_points"] = [], []
    _save_state()
    _refresh_counts()
    return f"{TITLE}: all points cleared."


@_guard
def on_align_points(sender: str) -> None:
    return _align("points")


@_guard
def on_align_both(sender: str) -> None:
    return _align("points_icp")


@_guard
def on_align_icp(sender: str) -> None:
    return _align("icp")


@_guard
def on_auto_align(sender: str) -> None:
    return _align("auto")


@_guard
def on_next_candidate(sender: str) -> None:
    auto = STATE.get("auto")
    if not auto or auto.get("source_id") != STATE["source_id"]:
        raise UserError("Run 'Auto Align' first.")
    n = len(auto["candidates"])
    if n < 2:
        raise UserError("Auto Align found only one plausible pose for these meshes.\n"
                        "If it is wrong, use point pairs instead.")
    k = (auto["index"] + 1) % n
    init = _matmul4(auto["candidates"][k], _inv_sim4(auto["total"]))
    return _align("icp", init=init, candidate=k)


def _all_subtool_ids() -> list:
    back = int(zbc.get_active_subtool_index())
    ids = []
    for i in range(int(zbc.get_subtool_count())):
        zbc.select_subtool(i)
        ids.append(int(zbc.get_subtool_id()))
    zbc.select_subtool(back)
    return ids


def _merge_summary() -> str:
    lst = STATE.setdefault("merge", [])
    tgt = " (incl. Target)" if STATE["target_id"] in lst else ""
    return f"{TITLE}: merge list has {len(lst)} SubTool{'s' if len(lst) != 1 else ''}{tgt}."


@_guard
def on_add_merge(sender: str):
    sid = _active_id()
    lst = STATE.setdefault("merge", [])
    if sid in lst:
        lst.remove(sid)
        verb = "removed from"
    else:
        lst.append(sid)
        verb = "added to"
    _save_state()
    return f"{TITLE}: active SubTool {verb} the merge list. " + _merge_summary()[len(TITLE) + 2:]


@_guard
def on_clear_merge(sender: str):
    STATE["merge"] = []
    _save_state()
    return _merge_summary()


@_guard
def on_merge(sender: str) -> None:
    lst = [sid for sid in STATE.setdefault("merge", [])
           if int(zbc.locate_subtool(int(sid))) >= 0]
    if len(lst) != len(STATE["merge"]):
        STATE["merge"] = lst
        _save_state()
    if not lst:
        raise UserError("The merge list is empty. Select each SubTool to merge and press "
                        "'Add To Merge'.")
    restore_idx = int(zbc.get_active_subtool_index())
    _start_server()
    t_begin = time.time()
    goz = STATE.get("goz") or {}
    use_goz = _switch("Binary Export") and goz.get("ok") is True
    ext = ".GoZ" if use_goz else ".obj"
    fill_on = _switch("Target Fills Gaps")
    data = _data_dir()
    items = []
    for k, sid in enumerate(lst):
        idx = int(zbc.locate_subtool(int(sid)))
        _status(f"{TITLE}: exporting {k + 1} of {len(lst)}...", 0.02 + 0.08 * k / len(lst))
        info = _subtool_info(idx)
        path = os.path.join(data, f"merge_{k}{ext}")
        try:
            _export_active(path)
        except GozProblem as e:
            _disable_goz(str(e))
            return on_merge.__wrapped__(sender)
        items.append({"file": path, "bbox": info["bbox"], "points": info["points"],
                      "fill": bool(fill_on and sid == STATE["target_id"])})
    host = lst.index(STATE["target_id"]) if STATE["target_id"] in lst else 0
    os.makedirs(os.path.join(data, "import"), exist_ok=True)
    out_obj = os.path.join(data, "import", "Merged.obj")  # the new SubTool is named after it
    job = {"mode": "merge", "items": items, "host_index": host, "output_obj": out_obj,
           "signs": STATE.get("signs"),
           "sign_rel": goz.get("sign_rel", [1, 1, 1]) if use_goz else [1, 1, 1],
           "depth": int(_slider("Merge Depth")), "trim_pct": _slider("Trim %"),
           "fill_priority": True, "ignore_masked": _switch("Ignore Masked")}
    _log("merge job:", {k: v for k, v in job.items() if k != "items"}, len(items), "items")
    try:
        result = _run_job(job)
    finally:
        _remove(*[it["file"] for it in items])
    _log("merge result:", result)
    t_solve = time.time()

    # The merged mesh goes into a duplicate of the host SubTool, so it shares its export
    # scale and lands in place.
    host_idx = int(zbc.locate_subtool(int(lst[host])))
    ids_before = set(_all_subtool_ids())
    zbc.select_subtool(host_idx)
    count0 = int(zbc.get_subtool_count())
    zbc.press("Tool:SubTool:Duplicate")
    new_idx = -1
    if int(zbc.get_subtool_count()) == count0 + 1:
        if int(zbc.get_subtool_id()) not in ids_before:
            new_idx = int(zbc.get_active_subtool_index())
        else:
            for i, sid in enumerate(_all_subtool_ids()):
                if sid not in ids_before:
                    new_idx = i
                    break
    if new_idx < 0:
        raise UserError("The merge worked, but a new SubTool for it could not be created.\n"
                        f"The merged mesh is saved in real-world units as\n{out_obj}\n"
                        "Import it yourself (Tool > Import into a new tool, then SubTool > "
                        "Append).")
    _status(f"{TITLE}: importing merged mesh...", 0.97)
    _import_over(new_idx, result["output_obj"])
    if result["output_obj"] != out_obj:
        _remove(result["output_obj"])  # the GoZ used for import; Merged.obj is kept
    mi = result["merge"]
    warn = ""
    got_pts = _try(lambda: int(zbc.query_mesh3d(0, None)[0]))
    if got_pts is not None and got_pts != mi["vertices"]:
        warn = ("\n\nWARNING: the new SubTool has a different point count than the merged "
                f"mesh; ZBrush may have refused the import. Load {out_obj} by hand.")
    else:
        got = _try(_bbox)
        want = result["expected_bbox"]
        if got and want:
            size = max(abs(want[3 + i] - want[i]) for i in range(3)) or 1.0
            off = max(abs(a - b) for a, b in zip(got, want)) / size
            if off > 0.01:
                warn = (f"\n\nWARNING: the merged SubTool is {off * 100:.1f}% away from "
                        "where it should be.")
    _try(lambda: zbc.select_subtool(restore_idx if restore_idx < new_idx else restore_idx + 1))
    u = float(result.get("unit_scale", 1.0))
    lines = [f"Merged {len(lst)} SubTool{'s' if len(lst) != 1 else ''} into a new SubTool: "
             f"{mi['vertices']:,} points, {mi['triangles']:,} triangles.",
             f"Detail: about {mi['cell'] * u:.3g} units (Merge Depth {mi['depth']}), "
             f"from {mi['points_used']:,} input points."]
    if mi.get("fill_points_dropped"):
        lines.append(f"Target points replaced by scans where they overlap: "
                     f"{mi['fill_points_dropped']:,}.")
    if mi.get("masked_points_left_out"):
        lines.append(f"Masked points left out: {mi['masked_points_left_out']:,}.")
    lines.append(f"Also saved in export (real-world) units as\n{out_obj}")
    lines.append(f"Time {time.time() - t_begin:.1f} s (merge {t_solve - t_begin:.1f}).")
    _log("merge done:", lines)
    zbc.message_ok("\n".join(lines) + warn, TITLE)


def _restore_by_move(step: dict, idx: int, force_obj: bool = False) -> None:
    """Restore Source without a backup file: export the Source as it is now, let the server
    move it back by the inverse of that alignment, import the result."""
    _start_server()
    goz = STATE.get("goz") or {}
    use_goz = not force_obj and _switch("Binary Export") and goz.get("ok") is True
    ext = ".GoZ" if use_goz else ".obj"
    data = step.get("data")
    if not (data and os.path.isdir(data) and _writable_dir(data)):
        data = _data_dir()
    info = _subtool_info(idx)
    name = _subtool_name()
    os.makedirs(os.path.join(data, "import"), exist_ok=True)
    src_file = os.path.join(data, "source" + ext)
    out_file = os.path.join(data, "import", name + ext)
    _status(f"{TITLE}: exporting Source...", 0.05)
    try:
        _export_active(src_file)
    except GozProblem as e:
        _disable_goz(str(e))
        return _restore_by_move(step, idx, True)
    job = {"mode": "undo", "source_obj": src_file, "output_obj": out_file,
           "source_bbox": info["bbox"], "source_point_count": info["points"],
           "signs": step.get("signs"), "sign_rel": goz.get("sign_rel") if use_goz else None,
           "transform_internal": step["T"]}
    try:
        result = _run_job(job)
    finally:
        _remove(src_file)
    _status(f"{TITLE}: importing restored Source...", 0.95)
    try:
        _import_over(idx, out_file)
    finally:
        _remove(out_file)
    problem = _import_error(step["subtool_id"], info["points"], result.get("expected_bbox"))
    if problem:
        _log("restore import problem:", problem)
        zbc.message_ok(f"WARNING: after Restore Source {problem}. Check the Source "
                       "SubTool before you go on.", TITLE)


@_guard
def on_restore(sender: str) -> None:
    if not STATE["undo"]:
        raise UserError("Nothing to restore.")
    step = STATE["undo"][-1]
    if "T" not in step and not (step.get("file") and os.path.isfile(step["file"])):
        STATE["undo"].pop()
        _save_state()
        raise UserError("The backup file is gone.")
    idx = _index_of(step["subtool_id"], "Source")
    back = int(zbc.get_active_subtool_index())
    if step.get("file") and os.path.isfile(step["file"]):
        _import_over(idx, step["file"])
    else:
        _restore_by_move(step, idx)
    STATE["undo"].pop()
    _drop_file(step.get("file"))
    if "auto" in step:
        STATE["auto"] = step["auto"]
    if step["subtool_id"] == STATE["source_id"]:
        STATE["src_points"] = step.get("src_points", [])
    elif step["subtool_id"] == STATE["target_id"]:  # roles were swapped since
        STATE["tgt_points"] = step.get("src_points", [])
    _save_state()
    _refresh_counts()
    _try(lambda: zbc.select_subtool(back))
    if _verbose():
        zbc.message_ok("SubTool restored to its position before the last alignment.", TITLE)
    return f"{TITLE}: Source restored to its position before the last alignment."


def _made_files(data: str) -> list:
    """The files Z-ICP writes into a data folder, except import\Merged.obj (a result)."""
    found = []
    try:
        names = os.listdir(data)
    except OSError:
        return found
    for n in names:
        low = n.lower()
        if (low in ("target.obj", "target.goz", "source.obj", "source.goz", "source_check.obj",
                    "verify.obj") or (low.startswith("merge_") and low.endswith((".obj", ".goz")))):
            found.append(os.path.join(data, n))
    for sub in ("import", "import_obj", "backups"):
        for root, _dirs, files in os.walk(os.path.join(data, sub)):
            for n in files:
                if n.lower().endswith((".obj", ".goz")) and not (
                        sub == "import" and root == os.path.join(data, sub) and n == "Merged.obj"):
                    found.append(os.path.join(root, n))
    return found


def _remove_empty_dirs(data: str) -> None:
    for sub in ("backups", "import_obj", "import"):
        for root, _dirs, _files in sorted(os.walk(os.path.join(data, sub)), reverse=True):
            _try(lambda r=root: os.rmdir(r))
    _try(lambda: os.rmdir(data))


@_guard
def on_cleanup(sender: str):
    data = _data_dir()
    files = _made_files(data)
    if not files:
        _remove_empty_dirs(data)
        zbc.message_ok(f"Nothing to clean up in\n{data}", TITLE)
        return ""
    mb = sum(_try(lambda f=f: os.path.getsize(f), 0) for f in files) / 1e6
    if not zbc.message_ok_cancel(
            f"Delete {len(files)} file{'s' if len(files) != 1 else ''} ({mb:,.0f} MB) that "
            f"Z-ICP wrote to\n{data}\n\nThe Target is simply exported again on the next run, "
            "and Restore Source keeps working. import\\Merged.obj is kept.", TITLE):
        return ""
    gone = set()
    for f in files:
        if _try(lambda f=f: os.remove(f) or True, False):
            gone.add(os.path.normcase(f))
    _remove_empty_dirs(data)
    STATE["target_cache"] = None
    undo = STATE["undo"]
    for k in range(len(undo) - 1, -1, -1):
        f = undo[k].get("file")
        if f and (os.path.normcase(f) in gone or not os.path.isfile(f)):
            undo[k]["file"] = None
            if "T" not in undo[k]:  # a step from an older version: nothing left to restore
                del undo[:k + 1]
                break
    _save_state()
    return f"{TITLE}: cleaned up, {mb:,.0f} MB freed."


@_guard
def on_start_server(sender: str) -> None:
    _start_server()
    info = _heartbeat() or {}
    zbc.message_ok(f"Alignment server is running (v{info.get('version')}, "
                   f"Python {info.get('python')}).", TITLE)


@_guard
def on_stop_server(sender: str) -> None:
    if _server_alive():
        _send_request(f"stop{int(time.time() * 1000):x}", {"cmd": "shutdown"})
        for _ in range(30):
            if not os.path.exists(HEARTBEAT):
                break
            time.sleep(0.1)
    zbc.message_ok("Alignment server stopped.", TITLE)


@_guard
def on_self_test(sender: str) -> None:
    """Dumps everything the plugin reads from ZBrush, to diagnose API differences."""
    rep = [f"Z-ICP {__version__} self test  {time.strftime('%Y-%m-%d %H:%M:%S')}"]

    def probe(label, fn):
        try:
            rep.append(f"{label}: {fn()!r}")
        except Exception as e:
            rep.append(f"{label}: FAILED {type(e).__name__}: {e}")

    probe("zbrush version", lambda: zbc.zbrush_info(0))
    probe("python", lambda: sys.version)
    probe("plugin dir", lambda: PLUGIN_DIR)
    probe("python exe for server", _python_exe)
    probe("active tool path", zbc.get_active_tool_path)
    probe("active SubTool name (for import files)", _subtool_name)
    probe("data folder (big files)", _data_dir)
    probe("subtool count", zbc.get_subtool_count)
    probe("active subtool index", zbc.get_active_subtool_index)
    probe("active subtool id", zbc.get_subtool_id)
    probe("point count", lambda: zbc.query_mesh3d(0, None))
    for m in (0, 1, 2, 3):
        probe(f"bbox mode {m}", lambda m=m: zbc.query_mesh3d(2, m))
    probe("bbox default", lambda: zbc.query_mesh3d(2, None))
    probe("export scale/offset", _export_settings)
    probe("is_transpose_shown", zbc.is_transpose_shown)
    probe("get_transpose", zbc.get_transpose)
    probe("get_transform", zbc.get_transform)
    for path in ("Tool:Export", "Tool:Import", "Transform:Move", "Transform:Draw Pointer", "Transform:Gizmo 3D",
                 "Tool:Export:Scale", "Tool:Export:X Offset", ROOT):
        probe(f"exists {path}", lambda path=path: zbc.exists(path))
    probe("gizmo value", lambda: zbc.get("Transform:Gizmo 3D"))
    probe("binary export state", lambda: STATE.get("goz"))
    probe("state", lambda: STATE)
    probe("server alive", _server_alive)
    probe("server heartbeat", lambda: _load_json(HEARTBEAT, None))
    probe("http probe (informational)", _http_probe)
    os.makedirs(WORK_DIR, exist_ok=True)
    path = os.path.join(WORK_DIR, "selftest.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    zbc.message_ok(f"Self test written to\n{path}", TITLE)


def _on_count_slider(sender: str, value: float) -> None:
    _refresh_counts()  # the two counters are read-only displays


def _noop(sender: str, value=None) -> None:
    pass


def _on_binary_switch(sender: str, value=None) -> None:
    """Switching Binary Export (back) on makes the next run re-check it against OBJ."""
    if value and (STATE.get("goz") or {}).get("ok") is False:
        STATE["goz"] = {"ok": None, "sign_rel": [1, 1, 1]}
        STATE["target_cache"] = None
        _try(_save_state)


# ----------------------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------------------
def _ui(label: str, fn):
    """Runs one UI-building call, logging before and after so a hang can be pinned down."""
    _log("ui ->", label)
    ok = fn()
    _log("ui <-", label, ok)
    return ok


def build_ui() -> None:
    _log(f"Z-ICP {__version__} building UI from {PLUGIN_DIR}")
    if _ui("exists root", lambda: _try(lambda: zbc.exists(ROOT), False)):
        _ui("close root", lambda: _try(lambda: zbc.close(ROOT)))
    _ui("add_subpalette", lambda: zbc.add_subpalette(ROOT, 0))

    def button(name, tip, fn, width=1.0):
        _ui(f"button {name}", lambda: zbc.add_button(_item(name), tip, fn, False, width))

    def slider(name, cur, step, lo, hi, tip, fn, width):
        _ui(f"slider {name}",
            lambda: zbc.add_slider(_item(name), cur, int(step), lo, hi, tip, fn, False, width))

    def header(name, tip):
        # ZBrush has no text labels: a disabled full-width button works as a section title
        _ui(f"header {name}", lambda: zbc.add_button(_item(name), tip, _noop, True, 1.0))

    header("1 - Set Source + Target", "Select the scan that should move and press Set Source, "
           "then select the reference scan and press Set Target. Both must be SubTools of "
           "the same tool.")
    button("Set Source", "The active SubTool becomes the Source: the mesh that will be moved.",
           on_set_source, 0.5)
    button("Set Target", "The active SubTool becomes the Target: the reference that stays put.",
           on_set_target, 0.5)
    button("Swap Source / Target", "Exchange the two roles and keep the picked points: the other "
                                   "mesh becomes the one that moves.", on_swap)
    header("2a - Same Scale - Auto Align", "When both scans already have the same size: no "
           "points to pick. Mask parts that differ and turn on Ignore Masked.")
    button("Auto Align", "Find the Source's pose on the Target automatically (no point pairs, "
                         "no scaling), then refine it with ICP. Mask parts that differ.",
           on_auto_align, 0.5)
    button("Next Candidate", "Try Auto Align's next most likely pose, for symmetric shapes "
                             "that landed the wrong way round.", on_next_candidate, 0.5)
    header("2b - Other Scale - Points", "When the sizes differ (photogrammetry without scale) "
           "or Auto Align fails: Pick In 3D View (or Pick Mode + Add Point) for 3 or more "
           "matching landmarks, then press Points + ICP. Allow Scale (on by default) fixes the "
           "size.")
    button("Pick In 3D View", "Open both scans side by side in their own window: Shift+click "
           "a spot on the Source (left), then the same spot on the Target (right), 3 or more "
           "times (or several on one, then the same ones on the other: same number = one pair), "
           "then press Done. Replaces the points picked so far.", on_pick_3d)
    button("Pick Mode", "Switch to Move with the action line, used to pick landmark points.",
           on_pick_mode, 0.5)
    button("Draw Mode", "Leave Pick Mode: back to normal Draw mode for sculpting and masking "
                        "(same as pressing Q).", on_draw_mode, 0.5)
    button("Add Point", "Store the START of the current action line as the next landmark of the "
                        "active SubTool (Source or Target).", on_add_point, 0.5)
    button("Undo Point", "Remove the last landmark of the active SubTool.", on_undo_point, 0.5)
    slider("Src Pts", 0, 1, 0, 99, "Landmarks picked on the Source (display only).",
           _on_count_slider, 0.5)
    slider("Tgt Pts", 0, 1, 0, 99, "Landmarks picked on the Target (display only).",
           _on_count_slider, 0.5)
    button("Clear Points", "Remove all landmarks on both SubTools.", on_clear_points)
    button("Align Points", "Move the Source so its landmarks land on the Target's landmarks.",
           on_align_points, 0.5)
    button("Points + ICP", "Point-pair alignment followed by ICP refinement.", on_align_both, 0.5)
    header("3 - Fine Tune", "ICP Refine tightens an alignment that is already close. Press it "
           "again after changing a setting. Restore Source steps back.")
    button("ICP Refine", "Refine the Source's current position with ICP. The meshes must already "
                         "be roughly aligned.", on_align_icp, 0.5)
    button("Restore Source", "Put the Source back where it was before the last alignment "
                             f"(up to {MAX_UNDO} steps).", on_restore, 0.5)
    header("Settings", "These apply to Auto Align, Points + ICP and ICP Refine.")
    merge_ui = ("Merge Depth", "Trim %", "Target Fills Gaps")

    def switch(name):
        state, tip = SWITCHES[name]
        _ui(f"switch {name}", lambda: zbc.add_switch(
            _item(name), state, tip, _on_binary_switch if name == "Binary Export" else _noop,
            False, 0.5))

    for name in SWITCHES:
        if name not in merge_ui:
            switch(name)
    for name, (cur, step, lo, hi, tip) in SLIDERS.items():
        if name not in merge_ui:
            slider(name, cur, step, lo, hi, tip, _noop, 1.0)
    # merging
    header("4 - Merge (optional)", "Fuse aligned scans into one watertight SubTool: Add To "
           "Merge on each SubTool, then Merge.")
    for name in ("Merge Depth", "Trim %"):
        cur, step, lo, hi, tip = SLIDERS[name]
        slider(name, cur, step, lo, hi, tip, _noop, 0.5)
    switch("Target Fills Gaps")
    button("Add To Merge", "Add the active SubTool to the merge list (press again to remove "
                           "it).", on_add_merge, 0.5)
    button("Clear Merge", "Empty the merge list.", on_clear_merge, 0.5)
    button("Merge", "Fuse the SubTools on the merge list into one new watertight SubTool "
                    "(Poisson reconstruction). Masked areas are left out.", on_merge, 0.5)
    header("Help", "Self Test writes a diagnostics report. The server starts by itself "
           "when needed.")
    button("Start Server", "Start the local alignment server (done automatically when needed).",
           on_start_server, 0.5)
    button("Stop Server", "Stop the local alignment server.", on_stop_server, 0.5)
    button("Self Test", "Write a diagnostics report to work/selftest.txt.", on_self_test, 0.5)
    button("Clean Up", "Delete the exports Z-ICP keeps in the Z-ICP folder next to this ZTL "
                       "(the Target copy for Reuse Target, leftovers, backups). Asks first. "
                       "Restore Source keeps working.", on_cleanup, 0.5)
    _ui("refresh counters", _refresh_counts)
    _status(f"{TITLE} {__version__} ready.   {_try(_next_step, '')}")
    _log(f"Z-ICP {__version__} loaded")

build_ui()
