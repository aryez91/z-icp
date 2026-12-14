"""Z-ICP Legacy helper: the Python half of Z-ICP for ZBrush 2021 to 2025 (ZScript, no Python).

ZScript can export and import meshes, read the action line and draw a palette, but it has no
JSON, no real strings (255 characters at most) and no maths library. So the ZScript plugin
(legacy/ZIcpLegacy.txt) only does the ZBrush side, and this helper keeps all the state (Source
and Target, point pairs, undo steps, Auto Align candidates) and runs the same alignment code as
the Python plugin (icp_core.py).

The two talk through small files in <work>/legacy/:

    request.txt    a tool path (text), written by ZScript before request.bin
    request.bin    REQ_SLOTS 4-byte slots (float32, ids int32), written by ZScript; its arrival
                   is the signal. The helper claims it by renaming it.
    progress.bin   [seq, fraction] float32, rewritten while a request runs (also "claimed")
    progress.txt   what the helper is doing, for ZBrush's note bar
    reply.txt      line 1 and 2: file paths, the rest: the message (<= 250 characters)
    reply.bin      REPLY_SLOTS slots, written last: its matching seq tells ZScript it is done

    python legacy_bridge.py --workdir <Z-ICP>/work        serve requests until ZBrush closes
    python legacy_bridge.py --workdir <...> --once        serve one request and quit (tests)

Only one helper runs per work folder (a lock file); it stops a few seconds after the last
ZBrush process has closed, or after LEGACY_IDLE_HOURS without a request.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

VERSION = "1.4.0"
MAGIC_REQ, MAGIC_REPLY, PROTOCOL = 7001.0, 7002.0, 1.0
REQ_SLOTS, REPLY_SLOTS = 48, 20
INT_REQ = {4, 43, 44}          # request slots holding int32 SubTool ids
INT_REPLY = {3, 4}             # reply slots holding int32 SubTool ids
MSG_MAX = 250                  # ZScript strings hold 255 characters
LEGACY_IDLE_HOURS = 6.0
QUIET = "~"  # a message starting with this goes to ZBrush's note bar instead of a dialog


CONFIG_PATH = ""  # <Z-ICP>\config.json, next to the work folder (set by serve())


def verbose() -> bool:
    """"verbose": true in config.json: every result in a dialog, with timings (for testing).
    Off by default: routine successes are one line in the note bar; errors and warnings
    still pop up."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return bool(json.load(f).get("verbose"))
    except (OSError, ValueError, AttributeError):
        return False


OUT_OF_MEMORY = ("Out of memory: these scans are too large for the free memory on this PC. "
                 "Close other programs (or restart ZBrush) and try again, or use a lower "
                 "subdivision level or a decimated copy of the larger scan.")
MAX_UNDO = 20  # undo steps are the moves themselves, no mesh copies (see restore)

# actions (request slot 3)
A_PING, A_SET_SOURCE, A_SET_TARGET, A_SWAP, A_ADD_POINT, A_UNDO_POINT, A_CLEAR = range(1, 8)
A_PREPARE, A_RUN, A_RESTORE, A_VERIFY, A_SELFTEST, A_STOP = 10, 11, 12, 13, 20, 99
A_RESTORE_RUN, A_CLEANUP = 14, 15
# modes (request slot 5)
MODES = {1: "points", 2: "points_icp", 3: "icp", 4: "auto", 5: "pick", 6: "next"}
# reply status (reply slot 2)
S_DONE, S_ERROR, S_EXPORT, S_IMPORT, S_RETRY, S_CONFIRM = 0, 1, 2, 3, 4, 5

TEXT_ENC = "mbcs" if os.name == "nt" else "utf-8"  # ZScript writes the ANSI code page
_BAD_CHARS = '<>:"/\\|?*'


class UserError(Exception):
    """Shown in ZBrush as the message."""


# ----------------------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------------------
def _atomic_write(path: str, data: bytes) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    for _ in range(100):  # ZBrush may be reading the old file this very moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.02)
    os.remove(tmp)
    raise OSError(f"could not replace {path}")


def _remove(*paths) -> None:
    for p in paths:
        if p:
            try:
                os.remove(p)
            except OSError:
                pass


def made_files(data: str) -> list:
    """The files Z-ICP writes into a data folder, except import\\Merged.obj (a result).
    Same list as Clean Up in the Python plugin."""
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


def remove_empty_dirs(data: str) -> None:
    for sub in ("backups", "import_obj", "import"):
        for root, _dirs, _files in sorted(os.walk(os.path.join(data, sub)), reverse=True):
            try:
                os.rmdir(root)
            except OSError:
                pass
    try:
        os.rmdir(data)
    except OSError:
        pass


def decode_slots(data: bytes, count: int, int_slots) -> list:
    data = data[:count * 4].ljust(count * 4, b"\0")
    out = []
    for i in range(count):
        fmt = "<i" if i in int_slots else "<f"
        out.append(struct.unpack_from(fmt, data, i * 4)[0])
    return out


def encode_slots(values: list, count: int, int_slots) -> bytes:
    vals = list(values) + [0.0] * (count - len(values))
    return b"".join(struct.pack("<i" if i in int_slots else "<f",
                                int(v) if i in int_slots else float(v))
                    for i, v in enumerate(vals[:count]))


def read_text(path: str) -> str:
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    raw = raw.split(b"\0", 1)[0]
    try:
        return raw.decode(TEXT_ENC).strip()
    except (UnicodeDecodeError, LookupError):
        return raw.decode("latin-1").strip()


def fit_message(text: str, limit: int = MSG_MAX) -> str:
    """ZScript strings stop at 255 characters: keep whole lines while they fit."""
    text = text.replace("\r", "").strip()
    if len(text) <= limit:
        return text
    tail = "\n(More in work\\legacy\\report.txt)"
    out = ""
    for line in text.split("\n"):
        cand = f"{out}\n{line}" if out else line
        if len(cand) + len(tail) > limit:
            break
        out = cand
    return (out or text[:limit - len(tail)]) + tail


def subtool_name(tool_path: str) -> str:
    """ZBrush renames a SubTool after the file imported into it, so imports are named
    like the SubTool (same rule as the Python plugin)."""
    name = os.path.basename(tool_path.replace("\\", os.sep).replace("/", os.sep)) or "SubTool"
    name = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in name).strip(" .")
    return name or "SubTool"


def apply4(T, p):
    return [T[r][0] * p[0] + T[r][1] * p[1] + T[r][2] * p[2] + T[r][3] for r in range(3)]


def matmul4(A, B):
    return [[sum(A[r][k] * B[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def inv_sim4(T):
    """Inverse of a rotation + uniform scale + translation 4x4."""
    m = [row[:3] for row in T[:3]]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
           - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    s2 = abs(det) ** (2.0 / 3.0) or 1.0
    R = [[T[c][r] / s2 for c in range(3)] for r in range(3)]
    t = [-sum(R[r][k] * T[k][3] for k in range(3)) for r in range(3)]
    return [R[0] + [t[0]], R[1] + [t[1]], R[2] + [t[2]], [0.0, 0.0, 0.0, 1.0]]


def zbrush_running() -> bool | None:
    """True/False on Windows (any process whose exe name starts with ZBrush), None elsewhere."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snap in (None, wintypes.HANDLE(-1).value):
            return True
        try:
            e = PE()
            e.dwSize = ctypes.sizeof(PE)
            ok = k.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                if e.szExeFile.lower().startswith("zbrush"):
                    return True
                ok = k.Process32NextW(snap, ctypes.byref(e))
            return False
        finally:
            k.CloseHandle(snap)
    except Exception:
        return True  # cannot tell: keep running (the idle timeout still applies)


# ----------------------------------------------------------------------------------------
# the helper
# ----------------------------------------------------------------------------------------
class Bridge:
    def __init__(self, workdir: str):
        self.work = os.path.abspath(workdir)
        self.dir = os.path.join(self.work, "legacy")
        os.makedirs(self.dir, exist_ok=True)
        self.state_file = os.path.join(self.dir, "state.json")
        self.config = self._load_json(os.path.join(os.path.dirname(self.work), "config.json"), {})
        self.state = {"source_id": None, "target_id": None, "src_points": [], "tgt_points": [],
                      "signs": None, "undo": [], "auto": None, "pending": None, "trash": []}
        self.state.update(self._load_json(self.state_file, {}))
        self.seq = 0.0

    # -- files ---------------------------------------------------------------------------
    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def p(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def save(self) -> None:
        with open(self.state_file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1)
        os.replace(self.state_file + ".tmp", self.state_file)

    def log(self, *parts) -> None:
        try:
            with open(self.p("helper.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + " ".join(map(str, parts)) + "\n")
        except OSError:
            pass

    def progress(self, frac: float, text: str) -> None:
        try:
            with open(self.p("progress.txt"), "wb") as f:
                f.write(text[:200].encode(TEXT_ENC, "replace") + b"\0")
            _atomic_write(self.p("progress.bin"), struct.pack("<ff", self.seq, float(frac)))
        except OSError:
            pass

    def reply(self, status: int, message: str = "", path1: str = "", path2: str = "",
              id1: int = 0, id2: int = 0, expected_points: int = 0, expected_bbox=None,
              trial: bool = False, reuse: bool = False) -> None:
        full = message.strip()
        msg = fit_message(full)
        if msg != full:
            with open(self.p("report.txt"), "w", encoding="utf-8") as f:
                f.write(full + "\n")
        # no empty lines: ZScript reads them one by one and an empty one may not advance
        text = f"{path1 or '-'}\n{path2 or '-'}\n{msg}".encode(TEXT_ENC, "replace") + b"\0"
        _atomic_write(self.p("reply.txt"), text)
        box = list(expected_bbox) if expected_bbox else [0.0] * 6
        slots = [MAGIC_REPLY, self.seq, status, id1, id2, expected_points, *box,
                 len(self.state["src_points"]), len(self.state["tgt_points"]),
                 1.0 if expected_bbox else 0.0, 1.0 if trial else 0.0, 1.0 if reuse else 0.0]
        _atomic_write(self.p("reply.bin"), encode_slots(slots, REPLY_SLOTS, INT_REPLY))

    # -- one request ---------------------------------------------------------------------
    def claim(self):
        """Takes request.bin if there is one; returns (slots, text) or None."""
        src = self.p("request.bin")
        if not os.path.exists(src):
            return None
        claimed = src + f".{os.getpid()}.claimed"
        try:
            os.replace(src, claimed)
            with open(claimed, "rb") as f:
                data = f.read()
        except OSError:
            return None
        try:
            if len(data) < REQ_SLOTS * 4:  # caught while ZBrush was still writing it
                time.sleep(0.1)
                with open(claimed, "rb") as f:
                    data = f.read()
            os.remove(claimed)
        except OSError:
            pass
        _remove(self.p("reply.bin"))  # nothing stale may be mistaken for this request's answer
        return decode_slots(data, REQ_SLOTS, INT_REQ), read_text(self.p("request.txt"))

    def handle(self, r: list, text: str) -> None:
        self.seq = float(r[2])
        if r[0] != MAGIC_REQ:
            self.log("ignored request with bad magic", r[:4])
            return
        self.progress(0.0, "Z-ICP: working...")
        self._empty_trash()
        try:
            self.dispatch(int(round(r[3])), r, text)
        except UserError as e:
            self.log("user error:", e)
            self.reply(S_ERROR, str(e))
        except MemoryError:
            self.log(traceback.format_exc())
            self.reply(S_ERROR, OUT_OF_MEMORY)
        except Exception as e:
            self.log(traceback.format_exc())
            self.reply(S_ERROR, f"Unexpected error: {type(e).__name__}: {e}\n"
                                "Details in work\\legacy\\helper.log")

    def dispatch(self, action: int, r: list, text: str) -> None:
        st = self.state
        active = int(r[4])
        if action == A_PING:
            return self.reply(S_DONE, f"Z-ICP Legacy helper {VERSION} is running "
                                      f"(Python {sys.version.split()[0]}).")
        if action == A_STOP:
            self.reply(S_DONE, "Z-ICP Legacy helper stopped.")
            raise SystemExit(0)
        if action in (A_SET_SOURCE, A_SET_TARGET):
            if not active:
                raise UserError("No active SubTool. Load a tool and enter Edit mode first.")
            mine, other = ("source_id", "target_id") if action == A_SET_SOURCE else ("target_id", "source_id")
            st[mine] = active
            if st[other] == active:
                st[other] = None
            st["src_points" if action == A_SET_SOURCE else "tgt_points"] = []
            st["auto"] = None
            self.save()
            return self.reply(S_DONE, "")
        if action == A_SWAP:
            if st["source_id"] is None or st["target_id"] is None:
                raise UserError("Set both a Source and a Target first.")
            st["source_id"], st["target_id"] = st["target_id"], st["source_id"]
            st["src_points"], st["tgt_points"] = st["tgt_points"], st["src_points"]
            st["auto"] = None
            self.save()
            return self.reply(S_DONE, "")
        if action == A_ADD_POINT:
            role = self._role(active)
            if not r[9]:
                raise UserError("No action line. Press Pick Mode, then click-drag a line that "
                                "starts on the landmark.")
            pnt = [float(r[6]), float(r[7]), float(r[8])]
            pts = st[role]
            other = st["tgt_points" if role == "src_points" else "src_points"]
            for q in pts[-1:] + other[-1:]:
                if max(abs(a - b) for a, b in zip(pnt, q)) < 1e-6:
                    raise UserError("That is the same action line as the previous point.\n"
                                    "Draw a new line on the next landmark first.")
            pts.append(pnt)
            self.save()
            return self.reply(S_DONE, "")
        if action == A_UNDO_POINT:
            pts = st[self._role(active)]
            if pts:
                pts.pop()
                self.save()
            return self.reply(S_DONE, "")
        if action == A_CLEAR:
            st["src_points"], st["tgt_points"] = [], []
            self.save()
            return self.reply(S_DONE, "")
        if action == A_PREPARE:
            return self.prepare(MODES.get(int(round(r[5])), ""), text, bool(r[45]),
                                reuse_switch=bool(r[46]), ignore_masked=bool(r[40]))
        if action == A_RUN:
            return self.run(r, text)
        if action == A_RESTORE:
            return self.restore()
        if action == A_RESTORE_RUN:
            return self.restore_run(r, text)
        if action == A_CLEANUP:
            return self.cleanup(text, bool(r[5]))
        if action == A_VERIFY:
            return self.verify()
        if action == A_SELFTEST:
            return self.selftest(r, text)
        raise UserError(f"Unknown request {action}. Are plugin and helper the same version?")

    def _role(self, active: int) -> str:
        st = self.state
        if st["source_id"] is not None and active == st["source_id"]:
            return "src_points"
        if st["target_id"] is not None and active == st["target_id"]:
            return "tgt_points"
        raise UserError("The active SubTool is neither the Source nor the Target.\n"
                        "Select one of them, or use Set Source / Set Target.")

    def _empty_trash(self) -> None:
        """Files ZBrush has imported by now (restored backups, aligned meshes)."""
        trash = self.state.get("trash") or []
        if trash:
            for path in trash:
                _remove(path)
                try:
                    os.rmdir(os.path.dirname(path))
                except OSError:
                    pass
            self.state["trash"] = []
            self.save()

    # -- data folder ----------------------------------------------------------------------
    def data_dir(self, tool_path: str) -> str:
        """Same rule as the Python plugin: a Z-ICP folder next to the open ZTL if possible,
        else config.json's work_dir, else work/legacy."""
        folder = os.path.dirname(tool_path) if tool_path and ("\\" in tool_path or "/" in tool_path) else ""
        parts = os.path.normpath(folder).split(os.sep) if folder else []
        for k, part in enumerate(parts):
            if part.lower() in ("z-icp", "zbrushicp"):
                folder = os.sep.join(parts[:k]) or folder
                break
        if folder and os.path.normcase(os.path.abspath(folder)).startswith(os.path.normcase(self.work)):
            folder = ""
        low = folder.lower()
        if (folder and os.path.isabs(folder) and os.path.isdir(folder)
                and "program files" not in low and "zbrush" not in os.path.basename(low)):
            cand = os.path.join(folder, "Z-ICP")
            if self._writable(cand):
                return cand
        if self.config.get("work_dir") and self._writable(self.config["work_dir"]):
            return self.config["work_dir"]
        return self.dir

    @staticmethod
    def _writable(path: str) -> bool:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, f".write_test_{os.getpid()}")
            with open(probe, "w") as f:
                f.write("x")
            os.remove(probe)
            return True
        except OSError:
            return False

    # -- alignment ------------------------------------------------------------------------
    def prepare(self, mode: str, tool_path: str, binary: bool = False,
                reuse_switch: bool = False, ignore_masked: bool = False) -> None:
        """Checks what can be checked before ZBrush spends time exporting, then says where
        to export to."""
        st = self.state
        if not mode:
            raise UserError("Unknown alignment mode.")
        for key, what in (("source_id", "Source"), ("target_id", "Target")):
            if st[key] is None:
                raise UserError(f"No {what} SubTool chosen yet. Select it and press 'Set {what}'.")
        ns, nt = len(st["src_points"]), len(st["tgt_points"])
        init, candidate = None, None
        if mode in ("points", "points_icp"):
            if ns != nt:
                raise UserError(f"Point pairs don't match up: {ns} on Source, {nt} on Target.\n"
                                "Pick them in the same order on both.")
            if ns < 3:
                raise UserError(f"At least 3 point pairs are needed (have {ns}).")
        if mode == "next":
            auto = st.get("auto")
            if not auto or auto.get("source_id") != st["source_id"]:
                raise UserError("Run 'Auto Align' first.")
            n = len(auto["candidates"])
            if n < 2:
                raise UserError("Auto Align found only one plausible pose for these meshes.\n"
                                "If it is wrong, use point pairs instead.")
            candidate = (auto["index"] + 1) % n
            init = matmul4(auto["candidates"][candidate], inv_sim4(auto["total"]))
        data = self.data_dir(tool_path)
        # Binary export (GoZ) as in the Python plugin: checked against OBJ on first use, and off
        # for good if ZBrush handles it differently. Turning the switch off and on re-checks.
        goz = st.setdefault("goz", {"ok": None, "sign_rel": [1, 1, 1]})
        if binary and goz.get("ok") is False and st.get("binary_was_off"):
            goz.update(ok=None, sign_rel=[1, 1, 1])
        st["binary_was_off"] = not binary
        use_goz = binary and goz.get("ok") is not False
        trial = use_goz and goz.get("ok") is None
        ext = ".GoZ" if use_goz else ".obj"
        src_file, tgt_file = os.path.join(data, "source" + ext), os.path.join(data, "target" + ext)
        alt = os.path.join(data, "source_check.obj") if trial else ""
        # Reuse Target: ZScript may skip the Target's export if it is unchanged since that file
        # was written (it compares point count, bounding box and export settings). Not when
        # masks matter: a mask change cannot be seen from ZScript.
        real_mode = "icp" if mode == "next" else mode
        masks_matter = ignore_masked and real_mode not in ("points", "pick")
        reuse = bool(reuse_switch and not masks_matter and os.path.isfile(tgt_file)
                     and st.get("target_file_ok") == tgt_file)
        # ZScript cannot delete files: clear the old exports so a failed export is noticed
        _remove(src_file, alt, *([] if reuse else [tgt_file]))
        st["target_file_ok"] = None
        st["pending"] = {"mode": "icp" if mode == "next" else mode, "init": init,
                         "candidate": candidate, "data": data, "goz": use_goz, "trial": trial,
                         "source_id": st["source_id"], "target_id": st["target_id"],
                         "reuse": bool(reuse_switch), "seq": self.seq, "time": time.time()}
        self.save()
        # with a trial, the message line carries the path of the extra OBJ export
        self.reply(S_EXPORT, alt, src_file, tgt_file, st["source_id"], st["target_id"], trial=trial,
                   reuse=reuse)

    def _goz_failed(self, why: str) -> None:
        """Binary export does not work in this ZBrush: OBJ from now on, and ZScript retries."""
        self.log("binary export disabled:", why)
        self.state["goz"] = {"ok": False, "sign_rel": [1, 1, 1], "reason": why}
        self.save()
        self.reply(S_RETRY, "Binary export does not work in this ZBrush; using OBJ.")

    def run(self, r: list, tool_path: str) -> None:
        import icp_core  # numpy/scipy: only loaded when there is maths to do

        st = self.state
        pend = st.get("pending")
        if not pend or pend["source_id"] != int(r[43]) or pend["target_id"] != int(r[44]):
            raise UserError("The Source or Target changed during the export. Press again.")
        st["pending"] = None
        export_s = max(0.0, time.time() - float(pend.get("time") or time.time()))
        mode, data = pend["mode"], pend["data"]
        candidate = pend["candidate"]
        use_goz, trial = bool(pend.get("goz")), bool(pend.get("trial"))
        ext = ".GoZ" if use_goz else ".obj"
        src_file = os.path.join(data, "source" + ext)
        tgt_file = os.path.join(data, "target" + ext)
        src_alt = os.path.join(data, "source_check.obj") if trial else None
        for f, what in ((src_file, "Source"), (tgt_file, "Target"), (src_alt, "Source (OBJ check)")):
            if f and (not os.path.isfile(f) or os.path.getsize(f) == 0):
                if use_goz and f != src_alt:
                    return self._goz_failed(f"ZBrush wrote no GoZ file for the {what}")
                raise UserError(f"ZBrush did not write the {what} export:\n{f}\n"
                                "Is it a PolyMesh3D in Edit mode?")
        st["target_file_ok"] = tgt_file  # complete and matching what ZScript remembers
        target_reused = bool(r[47])
        src_name = subtool_name(tool_path)
        os.makedirs(os.path.join(data, "import"), exist_ok=True)
        out_file = os.path.join(data, "import", src_name + ext)
        out_alt = None
        if trial:
            os.makedirs(os.path.join(data, "import_obj"), exist_ok=True)
            out_alt = os.path.join(data, "import_obj", src_name + ".obj")

        def info(base):
            exp = [float(r[base + 7 + i]) for i in range(4)] if r[base + 11] else None
            return {"bbox": [float(v) for v in r[base:base + 6]], "points": int(round(r[base + 6])),
                    "export": exp}

        si, ti = info(10), info(22)
        shared = (si["export"] is not None and ti["export"] is not None and abs(si["export"][0]) > 0
                  and all(abs(a - b) <= 1e-5 * max(1.0, abs(a), abs(b))
                          for a, b in zip(si["export"], ti["export"])))
        ns, nt = len(st["src_points"]), len(st["tgt_points"])
        use_pts = mode in ("points", "points_icp") or (ns and nt and ns == nt)
        allow_scale = bool(r[38]) and mode != "auto" and candidate is None
        ignore_masked = bool(r[40]) and mode not in ("points", "pick")
        job = {
            "mode": mode, "source_obj": src_file, "target_obj": tgt_file, "output_obj": out_file,
            "source_bbox": si["bbox"], "target_bbox": ti["bbox"],
            "source_point_count": si["points"] or None, "target_point_count": ti["points"] or None,
            "source_points": st["src_points"] if use_pts else [],
            "target_points": st["tgt_points"] if use_pts else [],
            "shared_mapping": shared, "signs": st.get("signs"),
            "allow_scale": allow_scale, "ignore_masked": ignore_masked,
            "init_transform": pend["init"],
            "source_alt": src_alt, "output_alt": out_alt,
            "sign_rel": (st.get("goz") or {}).get("sign_rel") or [1, 1, 1],
            "icp": {"iterations": int(round(r[34])), "overlap": float(r[35]) / 100.0,
                    "max_dist_pct": float(r[36]), "samples": int(round(r[37] * 1000)),
                    "point_to_plane": bool(r[39])},
        }
        self.log("job:", {k: v for k, v in job.items() if not k.endswith("_points")})
        t0 = time.time()
        try:
            result = icp_core.run_alignment(job, lambda f, t: self.progress(f, f"Z-ICP: {t}"))
        except icp_core.AlignError as e:
            if use_goz and getattr(e, "code", "") == "goz_unsupported":
                return self._goz_failed(str(e))
            raise UserError(str(e))
        self.log("result:", {k: v for k, v in result.items() if k not in ("sign_scores",)})
        with open(os.path.join(self.dir, "last_result.json"), "w") as f:
            json.dump(result, f, indent=1)

        if mode == "pick":
            _remove(src_file, src_alt)
            sp, tp = result.get("source_points") or [], result.get("target_points") or []
            note = f"\n{result['note']}" if result.get("note") else ""
            if not sp:
                return self.reply(S_DONE, "No point pairs were picked, so the points are unchanged." + note)
            st["src_points"], st["tgt_points"] = sp, tp
            self.save()
            more = "\nAt least 3 are needed: press Pick In 3D View again." if len(sp) < 3 else ""
            n_txt = f"{len(sp)} point pair{'s' if len(sp) != 1 else ''} picked."
            if not (note or more or verbose()):
                return self.reply(S_DONE, QUIET + n_txt)
            tm = result.get("timing") or {}
            when = (f"\n(ZBrush export {export_s:.1f} s, reading {tm.get('read_source', 0) + tm.get('read_target', 0):.1f} s, "
                    f"window open after {tm.get('window_open', 0):.1f} s more)" if tm.get("window_open") else "")
            return self.reply(S_DONE, n_txt + note + more + (when if verbose() else ""))

        # The undo step is the move itself: Restore Source applies its inverse. A full copy of
        # the untouched export (named after the SubTool) only with "backups": N in config.json.
        step = {"file": None, "T": result["transform_internal"], "signs": result.get("signs"),
                "data": data, "subtool_id": st["source_id"],
                "src_points": [list(p) for p in st["src_points"]],
                "auto": json.loads(json.dumps(st.get("auto")))}
        keep = src_alt if trial else src_file  # OBJ while binary export is unproven
        if self.keep_backups():
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
            bdir = os.path.join(data, "backups", stamp)
            os.makedirs(bdir, exist_ok=True)
            step["file"] = os.path.join(bdir, src_name + os.path.splitext(keep)[1])
            os.replace(keep, step["file"])
        _remove(src_file, src_alt)
        st["undo"].append(step)
        self.trim_undo()
        # the Target export stays for Reuse Target, in the format in use only
        for t_ext in (".obj", ".GoZ"):
            t_path = os.path.join(data, "target" + t_ext)
            if t_path != tgt_file or not pend.get("reuse", True):
                _remove(t_path)
                if t_path == tgt_file:
                    st["target_file_ok"] = None

        T = result["transform_internal"]
        st["src_points"] = [apply4(T, p) for p in st["src_points"]]
        auto = st.get("auto")
        if mode == "auto":
            a = result["auto"]
            auto = st["auto"] = {"source_id": st["source_id"],
                                 "candidates": [c["T"] for c in a["candidates"]],
                                 "overlaps": [c["overlap"] for c in a["candidates"]],
                                 "index": 0, "total": T}
        elif auto and auto.get("source_id") == st["source_id"]:
            auto["total"] = matmul4(T, auto["total"])
            if candidate is not None:
                auto["index"] = candidate
        if result.get("sign_source") == "picked-points":
            st["signs"] = result["signs"]
        st["last_check"] = {"source_bbox_before": si["bbox"], "expected_bbox": result.get("expected_bbox"),
                            "shared_mapping": shared, "mode": mode}
        st.setdefault("trash", []).append(out_file)  # imported by ZBrush right after this
        self.save()
        verify = ""
        if trial:  # ZScript imports the GoZ, exports it again as OBJ, and A_VERIFY compares
            verify = os.path.join(data, "verify.obj")
            _remove(verify)
            st["goz_trial"] = {"output_alt": out_alt, "verify": verify, "sign_rel": result.get("sign_rel"),
                               "source_id": st["source_id"]}
        self.save()
        msg = self.summary(mode, candidate, result, bool(r[38]), int(round(r[34])),
                           time.time() - t0, export_s, target_reused)
        self.reply(S_IMPORT, msg, out_file, verify, st["source_id"], 0,
                   int(result.get("source_points_count") or si["points"]),
                   result.get("expected_bbox"), trial=trial)

    def verify(self) -> None:
        """After the first binary round trip: does the GoZ that ZBrush imported match the
        same result written as OBJ? If not, binary export goes off and the OBJ is imported."""
        import icp_core
        import numpy as np

        st = self.state
        t = st.pop("goz_trial", None)
        if not t:
            raise UserError("Nothing to check.")
        why = ""
        try:
            got, want = icp_core.ObjFile(t["verify"]).verts, icp_core.ObjFile(t["output_alt"]).verts
            if len(got) != len(want):
                why = "the point count changed"
            else:
                size = float(np.linalg.norm(want.max(axis=0) - want.min(axis=0))) or 1.0
                off = float(np.abs(got - want).max()) / size
                if off > 1e-4:
                    why = f"the result moved by {off * 100:.3f}% of its size"
        except icp_core.AlignError as e:
            why = str(e)
        st.setdefault("trash", []).append(t["verify"])
        if not why:
            st["trash"].append(t["output_alt"])
            st["goz"] = {"ok": True, "sign_rel": t.get("sign_rel") or [1, 1, 1]}
            self.save()
            return self.reply(S_DONE, ("" if verbose() else QUIET) +
                              "Binary export checked against OBJ: OK. Later runs will be faster.")
        self.log("binary export disabled:", why)
        st["goz"] = {"ok": False, "sign_rel": [1, 1, 1], "reason": why}
        st["trash"].append(t["output_alt"])  # imported now, removed on the next request
        self.save()
        self.reply(S_IMPORT, "Binary export did not round-trip correctly in this ZBrush, so it is "
                             "now off and the OBJ copy was used instead.",
                   t["output_alt"], "", t["source_id"])

    def summary(self, mode, candidate, result, allow_scale_switch, max_iter, seconds,
                export_s=0.0, target_reused=False) -> str:
        """Short result text (ZScript can show 255 characters)."""
        st = self.state
        u = float(result.get("unit_scale", 1.0))
        lines, warn = [], []
        auto = st.get("auto")
        if (mode == "auto" or candidate is not None) and auto:
            k, n_c = auto["index"], len(auto["candidates"])
            lines.append(f"Auto Align: pose {k + 1} of {n_c}, {auto['overlaps'][k] * 100:.0f}% on Target."
                         + (" Wrong way? Next Candidate." if n_c > 1 else ""))
        lm = result.get("landmarks")
        if lm:
            lines.append(f"Pairs: {lm['pairs']}, RMS {lm['rms'] * u:.3g}, worst {lm['max'] * u:.3g}")
            est = float(lm.get("scale_estimate", 1.0))
            if not allow_scale_switch and abs(est - 1.0) > 0.01:
                rel = (1.0 / est - 1.0) * 100
                warn.append(f"Pairs say Source is {abs(rel):.1f}% {'larger' if rel > 0 else 'smaller'}: "
                            "turn on Allow Scale?")
        ic = result.get("icp")
        sc_total = None
        if ic:
            lines.append(f"ICP: {ic['iterations']} it{' (converged)' if ic['converged'] else ''}, "
                         f"RMS {ic['rms_before'] * u:.3g} -> {ic['rms_after'] * u:.3g}")
            if ic.get("scaled"):
                sc_total = ic["scale_change"] * (lm.get("scale", 1.0) if lm else 1.0)
                lines.append(f"Scale {sc_total:.5f} ({(sc_total - 1) * 100:+.2f}%)")
            elif not ic["converged"] and ic["iterations"] >= max_iter:
                warn.append("ICP did not settle: improve the start or press ICP Refine again.")
        elif lm and abs(lm.get("scale", 1.0) - 1.0) > 1e-9:
            lines.append(f"Scale {lm['scale']:.5f}")
        if sc_total is not None and abs(sc_total - 1) > 0.10:
            warn.append("Large size change! Same scale expected? Allow Scale off + Restore.")
        mk = result.get("masked")
        if mk and (mk["source"] or mk["target"]):
            lines.append(f"Masked ignored: {mk['source']:,} / {mk['target']:,}")
        tm = result.get("timing") or {}
        read = float(tm.get("read_source", 0)) + float(tm.get("read_target", 0)) + float(tm.get("write", 0))
        lines.append(f"Time: ZBrush export {export_s:.1f} s{' (Target reused)' if target_reused else ''}, "
                     f"helper {seconds:.1f} s (files {read:.1f} s)")
        if not warn and not verbose():  # routine success: one line for the note bar
            short = [lines[0].split(" Wrong way?")[0].rstrip(".")] if (mode == "auto" or candidate is not None) and auto else []
            if lm:
                short.append(f"{lm['pairs']} pairs RMS {lm['rms'] * u:.3g}")
            if ic:
                short.append(f"ICP RMS {ic['rms_before'] * u:.3g} -> {ic['rms_after'] * u:.3g}")
            if sc_total is not None:
                short.append(f"scale {(sc_total - 1) * 100:+.2f}%")
            hint = "  Wrong way? Next Candidate." if auto and len(auto["candidates"]) > 1 and \
                (mode == "auto" or candidate is not None) else ""
            return QUIET + "Aligned. " + ", ".join(short) + f".  {seconds + export_s:.1f} s." + hint
        full = "\n".join(lines + warn)
        if len(full) > MSG_MAX:  # keep the warnings, drop detail lines from the end
            while lines and len("\n".join(lines + warn)) > MSG_MAX:
                lines.pop()
            full = "\n".join(lines + warn)
        return full

    def selftest(self, r: list, tool_path: str) -> None:
        """What the ZScript read from ZBrush, to diagnose differences between versions."""
        rep = [f"Z-ICP Legacy helper {VERSION} self test  {time.strftime('%Y-%m-%d %H:%M:%S')}",
               f"python: {sys.version}  ({sys.executable})",
               f"zbrush version: {r[41]}",
               f"active SubTool id: {int(r[4])}   index: {r[31]}",
               f"active tool path: {tool_path!r}   -> name {subtool_name(tool_path)!r}",
               f"bbox (Mesh3DGet 2, 1): {r[10:16]}",
               f"bbox (Mesh3DGet 2):    {r[22:28]}   returned {r[28]}",
               f"point count: {r[16]} (via zInfo)  {r[30]} (direct, Mesh3DGet returned {r[29]})",
               f"export scale/offset: {r[17:21]}",
               f"transpose shown: {r[9]}   start: {r[6:9]}   length: {r[32]}",
               f"data folder: {self.data_dir(tool_path)}",
               f"state: {json.dumps({k: v for k, v in self.state.items() if k not in ('undo', 'last_check')})}",
               f"undo steps: {len(self.state['undo'])}",
               f"last alignment (bbox ZBrush reported before, bbox expected after import): "
               f"{json.dumps(self.state.get('last_check'))}"]
        path = self.p("selftest.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(rep) + "\n")
        self.reply(S_DONE, "Self test written to work\\legacy\\selftest.txt\n"
                           f"Points {int(r[16])}, bbox {'OK' if any(r[10:16]) else 'EMPTY'}, "
                           f"export scale {r[17]:.4g}.")

    @staticmethod
    def _config_int(key: str, default: int, low: int) -> int:
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                return max(low, int(json.load(f).get(key) or default))
        except (OSError, ValueError, TypeError, AttributeError):
            return default

    def keep_backups(self) -> int:
        return self._config_int("backups", 0, 0)

    def trim_undo(self) -> None:
        """At most MAX_UNDO steps; mesh copies only on the newest "backups" of them. A step
        from before this version is only a file: once that goes, it and all older steps go."""
        undo, trash = self.state["undo"], self.state.setdefault("trash", [])
        while len(undo) > self._config_int("max_undo", MAX_UNDO, 1):
            old = undo.pop(0)
            if old.get("file"):
                trash.append(old["file"])
        keep = self.keep_backups()
        for k in range(len(undo) - 1, -1, -1):
            step = undo[k]
            if step.get("file") and len(undo) - 1 - k >= keep:
                trash.append(step["file"])
                step["file"] = None
                if "T" not in step:
                    trash.extend(o["file"] for o in undo[:k] if o.get("file"))
                    del undo[:k + 1]
                    break

    def _step_done(self, step) -> None:
        st = self.state
        st["undo"].pop()
        if "auto" in step:
            st["auto"] = step["auto"]
        if step["subtool_id"] == st["source_id"]:
            st["src_points"] = step.get("src_points", [])
        elif step["subtool_id"] == st["target_id"]:  # roles were swapped since
            st["tgt_points"] = step.get("src_points", [])

    def restore(self) -> None:
        st = self.state
        if not st["undo"]:
            raise UserError("Nothing to restore.")
        step = st["undo"][-1]
        if step.get("file") and os.path.isfile(step["file"]):
            self._step_done(step)
            st.setdefault("trash", []).append(step["file"])
            self.save()
            return self.reply(S_IMPORT, ("" if verbose() else QUIET) +
                              "SubTool restored to its position before the last alignment.",
                              step["file"], "", step["subtool_id"])
        if "T" not in step:
            st["undo"].pop()
            self.save()
            raise UserError("The backup file is gone.")
        # no copy: ZScript exports the Source as it is now (A_RESTORE_RUN), the helper moves
        # it back. The message is for a plugin loaded from an older version, which shows it.
        data = step.get("data") or ""
        if not (data and os.path.isdir(data) and self._writable(data)):
            data = self.dir
        goz = st.get("goz") or {}
        ext = ".GoZ" if goz.get("ok") is True and not st.get("binary_was_off") else ".obj"
        src_file = os.path.join(data, "source" + ext)
        _remove(src_file)
        st["restoring"] = {"file": src_file, "subtool_id": step["subtool_id"], "seq": self.seq}
        self.save()
        self.reply(S_EXPORT, "This Z-ICP Legacy plugin is older than its helper: run install.bat "
                             "again, then ZScript > Load legacy\\build\\ZIcpLegacy.txt.",
                   src_file, "", step["subtool_id"])

    def restore_run(self, r: list, tool_path: str) -> None:
        import icp_core

        st = self.state
        pend = st.pop("restoring", None)
        if not pend or not st["undo"] or pend["subtool_id"] != int(r[43]):
            self.save()
            raise UserError("Restore Source was interrupted. Press it again.")
        step = st["undo"][-1]
        src_file = pend["file"]
        if not os.path.isfile(src_file) or os.path.getsize(src_file) == 0:
            self.save()
            raise UserError(f"ZBrush did not write the Source export:\n{src_file}")
        data = os.path.dirname(src_file)
        os.makedirs(os.path.join(data, "import"), exist_ok=True)
        out_file = os.path.join(data, "import", subtool_name(tool_path) + os.path.splitext(src_file)[1])
        box = [float(v) for v in r[10:16]]
        job = {"mode": "undo", "source_obj": src_file, "output_obj": out_file,
               "source_bbox": box if any(box) else None,
               "source_point_count": int(round(r[16])) or None,
               "signs": step.get("signs"), "transform_internal": step["T"],
               "sign_rel": (st.get("goz") or {}).get("sign_rel") or [1, 1, 1]}
        try:
            result = icp_core.run_undo(job, lambda f, t: self.progress(f, f"Z-ICP: {t}"))
        except icp_core.AlignError as e:
            self.save()
            raise UserError(str(e))
        finally:
            _remove(src_file)
        self._step_done(step)
        st.setdefault("trash", []).append(out_file)  # imported by ZBrush right after this
        self.save()
        self.reply(S_IMPORT, ("" if verbose() else QUIET) +
                   "SubTool restored to its position before the last alignment.",
                   out_file, "", step["subtool_id"],
                   expected_points=int(result.get("source_points_count") or 0))

    def cleanup(self, tool_path: str, confirmed: bool) -> None:
        """Clean Up: asks first (S_CONFIRM), deletes when pressed OK."""
        data = self.data_dir(tool_path)
        files = made_files(data)
        if not files:
            remove_empty_dirs(data)
            return self.reply(S_DONE, f"Nothing to clean up in {data}")
        size = 0
        for f in files:
            try:
                size += os.path.getsize(f)
            except OSError:
                pass
        mb = size / 1e6
        if not confirmed:
            return self.reply(S_CONFIRM, f"Delete {len(files)} file{'s' if len(files) != 1 else ''} "
                                         f"({mb:,.0f} MB) that Z-ICP wrote to {data}? The Target is "
                                         "exported again on the next run and Restore Source keeps "
                                         "working. import\\Merged.obj is kept.")
        gone = set()
        for f in files:
            try:
                os.remove(f)
                gone.add(f)
            except OSError:
                pass
        remove_empty_dirs(data)
        st = self.state
        st["target_file_ok"] = None
        undo = st["undo"]
        for k in range(len(undo) - 1, -1, -1):
            f = undo[k].get("file")
            if f and (f in gone or not os.path.isfile(f)):
                undo[k]["file"] = None
                if "T" not in undo[k]:
                    del undo[:k + 1]
                    break
        self.save()
        self.reply(S_DONE, ("" if verbose() else QUIET) + f"Cleaned up, {mb:,.0f} MB freed.")


# ----------------------------------------------------------------------------------------
# process
# ----------------------------------------------------------------------------------------
def _lock(path: str):
    """An exclusive lock held for the process lifetime; None if another helper has it."""
    f = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def serve(workdir: str, once: bool = False, idle_hours: float = LEGACY_IDLE_HOURS) -> int:
    global CONFIG_PATH
    CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(workdir)), "config.json")
    b = Bridge(workdir)
    lock = _lock(b.p("helper.lock"))
    if lock is None:
        return 0  # another helper is already serving this folder
    b.log(f"helper {VERSION} started, Python {sys.version.split()[0]} ({sys.executable}), "
          f"pid {os.getpid()}")
    try:  # a request left over from an earlier session must not run now
        if time.time() - os.path.getmtime(b.p("request.bin")) > 60:
            _remove(b.p("request.bin"))
    except OSError:
        pass
    last_req = last_check = time.time()
    try:
        while True:
            got = b.claim()
            now = time.time()
            if got:
                last_req = now
                try:
                    b.handle(*got)
                except SystemExit:
                    b.log("stop requested")
                    return 0
                if once:
                    return 0
                continue
            if once and now - last_req > 30:
                return 1
            if now - last_check > 5:
                last_check = now
                if zbrush_running() is False:
                    b.log("ZBrush has closed - stopping")
                    return 0
                if now - last_req > idle_hours * 3600:
                    b.log("idle - stopping")
                    return 0
            time.sleep(0.05)
    finally:
        lock.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Z-ICP Legacy helper (for the ZScript plugin)")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--once", action="store_true", help="serve one request, then quit")
    args = ap.parse_args()
    sys.exit(serve(args.workdir, args.once))


if __name__ == "__main__":
    main()
