"""A tiny stand-in for zbrush.commands, just enough to run the plugin outside ZBrush.

It mimics what matters for Z-ICP: SubTools live in a shared *internal* space, every SubTool
has its own export scale/offset, OBJ export flips Y/Z, and import maps the file back with the
SubTool's own scale/offset.
"""
import os
import struct

import numpy as np

SIG = np.array([1.0, -1.0, -1.0])       # OBJ export flips Y and Z
GOZ_SIG = np.array([1.0, -1.0, 1.0])    # pretend GoZ flips differently, to exercise sign_rel
DUPLICATE_WORKS = True
DRAW_PRESS_WORKS = True  # False: pressing Draw does nothing (only un-pressing Move works)
GOZ_MODE = "ok"   # ok | none (no file written) | text (not a GoZ file) | bad_import
EXPORTS: list = []  # (subtool id, extension) of every export, for the tests


def _goz_bytes(e, faces, mask):
    head = b"GoZb 1.0 ZBrush GoZ Binary".ljust(32, b".")
    name = b"GoZMesh_fake\x00\x00\x00\x00"
    out = [head, struct.pack("<II", 1, 16 + len(name)), b"\x00" * 8, name,
           struct.pack("<III", 5001, 12, 0),
           struct.pack("<IIQ", 10001, 16 + len(e) * 12, len(e)), e.astype("<f4").tobytes()]
    f = np.array([list(x) + [0xFFFFFFFF] * (4 - len(x)) for x in faces], dtype="<u4")
    m = np.where(mask, 0, 65535).astype("<u2")
    out += [struct.pack("<IIQ", 30002, 16 + len(m) * 2, len(m)), m.tobytes()]
    out += [struct.pack("<IIQ", 20001, 16 + f.size * 4, len(f)), f.tobytes(),
            struct.pack("<II", 0, 0)]
    return b"".join(out)


def _goz_verts(data):
    assert data[:4] == b"GoZb"
    pos = 32
    while True:
        tag, size = struct.unpack_from("<II", data, pos)
        if tag == 10001:
            n = struct.unpack_from("<Q", data, pos + 8)[0]
            return np.frombuffer(data, "<f4", n * 3, pos + 16).reshape(-1, 3).astype(float), data[pos + size:]
        pos += size


class SubTool:
    def __init__(self, sid, verts, faces, scale, offset):
        self.id, self.verts, self.faces = sid, np.array(verts, float), faces
        self.scale, self.offset = float(scale), np.array(offset, float)
        self.mask = np.zeros(len(self.verts), bool)   # True = masked
        self.name = f"SubTool{sid}"
        self.polypaint = True                          # OBJ only writes #MRGB with polypaint


SUBTOOLS: list = []
ACTIVE = 0
NEXT_FILE = ""
TRANSPOSE = [0.0] * 16
UI: dict = {}
CALLBACKS: dict = {}
SLIDER_CB: dict = {}
MESSAGES: list = []
NOTEBAR: list = []


def reset():
    global ACTIVE, NEXT_FILE
    global GOZ_MODE
    SUBTOOLS.clear(); UI.clear(); CALLBACKS.clear(); SLIDER_CB.clear(); MESSAGES.clear(); NOTEBAR.clear()
    EXPORTS.clear()
    ACTIVE, NEXT_FILE, GOZ_MODE = 0, "", "ok"


def _norm(path):
    return path.replace(" ", "").lower()


def click(name):
    """Test helper: press a plugin button by its label."""
    for path, fn in CALLBACKS.items():
        if path.endswith(":" + _norm(name)):
            return fn(path)
    raise KeyError(name)


# --- gui ---
def add_subpalette(path, title_mode=0, *a): UI[_norm(path)] = 0.0; return True
def add_button(path, info="", fn=None, disabled=False, width=0.0, *a):
    UI[_norm(path)] = 0.0; CALLBACKS[_norm(path)] = fn; return True
def add_slider(path, cur, res, lo, hi, info="", fn=None, disabled=False, width=0.0, *a):
    assert isinstance(res, int); UI[_norm(path)] = float(cur); SLIDER_CB[_norm(path)] = fn; return True
def add_switch(path, state, info="", fn=None, disabled=False, width=0.0, *a):
    UI[_norm(path)] = float(bool(state)); return True
def exists(path): return _norm(path) in UI or _norm(path) in ("tool:export", "tool:import", "transform:move", "transform:drawpointer", "tool:subtool:duplicate")
def close(path, *a): pass
def toggle(path): UI[_norm(path)] = 0.0 if UI.get(_norm(path)) else 1.0
def un_press(path): UI[_norm(path)] = 0.0
def update(*a): pass
def message_ok(message="", title=""): MESSAGES.append(message)
OK_CANCEL = [True]  # answers for message_ok_cancel, last one repeats
def message_ok_cancel(message="", title=""):
    MESSAGES.append(message)
    return OK_CANCEL.pop(0) if len(OK_CANCEL) > 1 else OK_CANCEL[0]
def set_notebar_text(text, progress=0.0): NOTEBAR.append(text)
def zbrush_info(i): return 2027.0
IMPORT_SETS_TOOL_PATH = False
TOOL_DIR = ""  # folder of the "saved ZTL"; ZBrush reports <folder>\<active SubTool name>


def get_active_tool_path():
    return os.path.join(TOOL_DIR, SUBTOOLS[ACTIVE].name) if TOOL_DIR else SUBTOOLS[ACTIVE].name
def get_transform(): return [0.0] * 9


def get(path):
    p = _norm(path)
    st = SUBTOOLS[ACTIVE]
    if p == "tool:export:scale": return st.scale
    for i, ax in enumerate("xyz"):
        if p == f"tool:export:{ax}offset": return float(st.offset[i])
    return UI[p]


def set(path, h=None, v=None):
    UI[_norm(path)] = float(h)
    fn = SLIDER_CB.get(_norm(path))
    if fn:  # real ZBrush runs the slider's callback when a script sets it
        fn(path, float(h))


def set_next_filename(path="", template=""):
    global NEXT_FILE
    NEXT_FILE = path


def press(path):
    global ACTIVE
    p = _norm(path)
    st = SUBTOOLS[ACTIVE]
    global TOOL_DIR
    if p == "tool:import":  # like ZBrush: the SubTool takes the imported file's name
        st.name = os.path.splitext(os.path.basename(NEXT_FILE))[0]
        if IMPORT_SETS_TOOL_PATH:  # and the tool path then points at the imported file
            TOOL_DIR = os.path.dirname(NEXT_FILE)
    goz = NEXT_FILE.lower().endswith(".goz")
    if p == "tool:export" and goz:
        EXPORTS.append((st.id, "goz"))
        if GOZ_MODE == "none":
            return
        if GOZ_MODE == "text":
            open(NEXT_FILE, "w").write("# not a goz file\nv 0 0 0\n")
            return
        e = st.scale * st.verts * GOZ_SIG + st.offset
        open(NEXT_FILE, "wb").write(_goz_bytes(e, st.faces, st.mask))
    elif p == "tool:import" and goz:
        e, rest = _goz_verts(open(NEXT_FILE, "rb").read())
        if len(e) != len(st.verts):  # different topology: the SubTool's mesh is replaced
            tag, size, n = struct.unpack_from("<IIQ", rest, 0)
            assert tag == 20001
            f = np.frombuffer(rest, "<u4", n * 4, 16).reshape(-1, 4)
            st.faces = [[int(i) for i in row if i != 0xFFFFFFFF] for row in f]
            st.mask = np.zeros(len(e), bool)
        st.imported_rest = rest
        st.verts = (e - st.offset) * GOZ_SIG / st.scale
        if GOZ_MODE == "bad_import":
            st.verts = st.verts * 1.3 + 0.5
    elif p == "tool:export":
        EXPORTS.append((st.id, "obj"))
        e = st.scale * st.verts * SIG + st.offset
        with open(NEXT_FILE, "w", newline="") as f:
            f.write("# The units used in this file are centimeters.\r\n\r\n")
            f.write(f"#Vertex Count {len(e)}\r\n#Face Count {len(st.faces)}\r\n")
            for x, y, z in e:
                f.write(f"v {x:.6f} {y:.6f} {z:.6f}\r\n")
            if st.polypaint:
                f.write("# The following MRGB block contains ZBrush Vertex Color (Polypaint) and masking output\r\n")
                hx = ["00a0a0a0" if m else "ffa0a0a0" for m in st.mask]
                for i in range(0, len(hx), 64):
                    f.write("#MRGB " + "".join(hx[i:i + 64]) + "\r\n")
            f.write("g default\r\n")
            for face in st.faces:
                f.write("f " + " ".join(str(int(i) + 1) for i in face) + "\r\n")
    elif p == "tool:import":
        vs, rest, fs = [], [], []
        with open(NEXT_FILE, "rb") as f:
            for line in f.read().split(b"\n"):
                if line.startswith(b"v "):
                    vs.append([float(t) for t in line.split()[1:4]])
                else:
                    rest.append(line)
                    if line.startswith(b"f "):
                        fs.append([int(t.split(b"/")[0]) - 1 for t in line.split()[1:]])
        e = np.array(vs)
        if len(e) != len(st.verts):  # different topology: the SubTool's mesh is replaced
            st.faces = fs
            st.mask = np.zeros(len(e), bool)
        st.imported_rest = b"\n".join(rest)
        st.verts = (e - st.offset) * SIG / st.scale
    elif p == "tool:subtool:duplicate":
        c = SubTool(max(x.id for x in SUBTOOLS) + 1, st.verts.copy(), list(st.faces),
                    st.scale, st.offset)
        c.name = st.name + "1"
        if DUPLICATE_WORKS:
            SUBTOOLS.insert(ACTIVE + 1, c)
            ACTIVE += 1
    elif p == "transform:move":
        UI["transform:move"], UI["transform:drawpointer"] = 1.0, 0.0
    elif p == "transform:drawpointer":
        if DRAW_PRESS_WORKS:
            UI["transform:move"], UI["transform:drawpointer"] = 0.0, 1.0
    else:
        raise KeyError(path)


# --- modeling ---
def get_subtool_count(index=-1): return len(SUBTOOLS)
def get_active_subtool_index(): return ACTIVE
def get_subtool_id(index=-1, subToolIndex=-1): return SUBTOOLS[ACTIVE if subToolIndex < 0 else subToolIndex].id
def locate_subtool(sid):
    return next((i for i, s in enumerate(SUBTOOLS) if s.id == sid), -1)


def select_subtool(index=-1):
    global ACTIVE
    if 0 <= index < len(SUBTOOLS):
        ACTIVE = index
        return 0
    return -1


def query_mesh3d(prop, index=None):
    v = SUBTOOLS[ACTIVE].verts
    if prop == 0: return [float(len(v))]
    if prop == 2: return [*v.min(axis=0), *v.max(axis=0)]
    raise KeyError(prop)


def is_transpose_shown(): return True
def get_transpose(): return list(TRANSPOSE)
