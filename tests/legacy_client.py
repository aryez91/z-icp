"""A line-by-line Python stand-in for legacy/ZIcpLegacy.template.zs, driving the fake ZBrush.

ZScript cannot run outside ZBrush, so the tests run this mirror of it instead: same request
slots, same file order, same waiting and launching rules, float32 numbers like ZScript's
MemWrite. Keep it in step with the ZScript when either changes.
"""
import os
import struct
import subprocess
import sys
import time

import zbrush.commands as zbc

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))
import legacy_bridge as lb  # noqa: E402

ROOT = "ZPlugin:Z-ICP Legacy"
SETTINGS = {"ICP Iterations": 60, "Overlap %": 80, "Max Dist %": 3, "Samples K": 50,
            "Allow Scale": 1, "Pt To Plane": 1, "Ignore Masked": 1}
BINARY_SLOT = 45


class Client:
    def __init__(self, project: str, launch=True):
        self.project = project
        self.dir = os.path.join(project, "work", "legacy")
        os.makedirs(self.dir, exist_ok=True)
        self.seq = 1000
        self.launch = launch      # False: like a ZBrush where ShellExecute does nothing
        self.launches = 0
        self.settings = dict(SETTINGS)
        self.binary = 1           # the Binary Export switch
        self.reuse = 1            # the Reuse Target switch
        self.last_target = None   # zLT / zLTPath: the Target as it was when last exported
        self.messages, self.notes = [], []
        self.counts = (0, 0)
        self.procs = []

    def p(self, name):
        return os.path.join(self.dir, name)

    # -- zBegin / zPut / zSend ------------------------------------------------------------
    def begin(self, action):
        self.seq += 1
        self.slots = [0.0] * lb.REQ_SLOTS
        self.slots[:4] = [7001, 1, self.seq, action]
        self.slots[4] = zbc.SUBTOOLS[zbc.ACTIVE].id
        self.slots[41] = zbc.zbrush_info(0)
        self.txt = "-"

    def put(self, slot, val):
        self.slots[slot] = struct.unpack("<f", struct.pack("<f", float(val)))[0]

    def _start_helper(self):
        """What legacy/start_helper.bat does."""
        self.launches += 1
        if self.launch:
            self.procs.append(subprocess.Popen(
                [sys.executable, "-I", os.path.join(os.path.dirname(HERE), "server", "legacy_bridge.py"),
                 "--workdir", os.path.join(self.project, "work")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def send(self, no_launch=False):
        with open(self.p("request.txt"), "wb") as f:
            f.write(self.txt.encode(lb.TEXT_ENC) + b"\0")
        with open(self.p("request.bin"), "wb") as f:
            f.write(lb.encode_slots(self.slots, lb.REQ_SLOTS, lb.INT_REQ))
        claimed = launched = False
        for i in range(80000):
            r = self._read_reply()
            if r:
                break
            try:
                seq, frac = struct.unpack("<ff", open(self.p("progress.bin"), "rb").read()[:8])
                claimed = claimed or seq == self.seq
            except (OSError, struct.error):
                pass
            if not claimed and not no_launch and not launched and i >= 10:
                self._start_helper()
                launched = True
            if not claimed and i >= (40 if no_launch else 800):
                return 1, "", "", "The Z-ICP helper did not start." if not no_launch else "", None
            time.sleep(0.05)
        status, paths, msg, slots = r
        self.counts = (int(slots[12]), int(slots[13]))
        return status, paths[0], paths[1], msg, slots

    def _read_reply(self):
        try:
            data = open(self.p("reply.bin"), "rb").read()
        except OSError:
            return None
        if len(data) < 64:
            return None
        s = lb.decode_slots(data, lb.REPLY_SLOTS, lb.INT_REPLY)
        if s[0] != 7002 or s[1] != self.seq:
            return None
        raw = open(self.p("reply.txt"), "rb").read().split(b"\0")[0].decode(lb.TEXT_ENC)
        p1, p2, msg = (raw.split("\n", 2) + ["", ""])[:3]
        assert len(msg) <= 255, len(msg)
        return int(s[2]), (p1, p2), msg, s

    def show(self, status, msg):
        """zShow: errors and normal messages are dialogs; "~..." is a note-bar line."""
        if status != 1 and msg.startswith("~"):
            self.notes.append(msg[1:])
        elif status == 1 or msg:
            self.messages.append(msg)

    # -- the buttons -----------------------------------------------------------------------
    def simple(self, action):
        self.begin(action)
        status, _, _, msg, _ = self.send()
        self.show(status, msg)
        return status

    def add_point(self, xyz):
        self.begin(lb.A_ADD_POINT)
        zbc.TRANSPOSE[:3] = list(xyz)
        for k in range(3):
            self.put(6 + k, zbc.TRANSPOSE[k])
        self.put(9, 1)
        status, _, _, msg, _ = self.send()
        self.show(status, msg)

    def _info(self, base):
        st = zbc.SUBTOOLS[zbc.ACTIVE]
        e = st.scale * st.verts * zbc.SIG + st.offset  # what ZBrush reports is internal
        box = list(st.verts.min(axis=0)) + list(st.verts.max(axis=0))
        for k in range(6):
            self.put(base + k, box[k])
        self.put(base + 6, len(st.verts))
        for k, v in enumerate([st.scale, *st.offset]):
            self.put(base + 7 + k, v)
        self.put(base + 11, 1)
        del e

    def align(self, mode):
        """zAlign: one retry when binary export turns out not to work."""
        for _ in range(2):
            status = self.align_once(mode)
            if status != lb.S_RETRY:
                return status
        return status

    def _export(self, path):
        zbc.set_next_filename(path); zbc.press("Tool:Export"); zbc.set_next_filename("")

    def align_once(self, mode):
        back = zbc.ACTIVE
        self.begin(lb.A_PREPARE)
        self.put(5, mode)
        self.put(BINARY_SLOT, self.binary)
        self.put(46, self.reuse)
        self.put(40, self.settings["Ignore Masked"])
        self.txt = zbc.get_active_tool_path()
        status, p1, p2, msg, s = self.send()
        ok = False
        trial, alt = False, ""
        if status == lb.S_EXPORT:
            trial, alt = bool(s[15]), msg
            reuse = bool(s[16])
            ids = [st.id for st in zbc.SUBTOOLS]
            si = ids.index(s[3]) if s[3] in ids else -1
            ti = ids.index(s[4]) if s[4] in ids else -1
            if si < 0 or ti < 0:
                status, msg = 1, "The Source or Target SubTool is not in the active tool any more."
            else:
                ok = True
        if ok:
            id1, id2 = s[3], s[4]
            self.begin(lb.A_RUN)
            self.put(5, mode)
            self.put(BINARY_SLOT, self.binary)
            zbc.select_subtool(ti); self._info(22)
            st = zbc.SUBTOOLS[ti]
            cur = (tuple(self.slots[22:29]), st.scale, tuple(st.offset), id2, p2)
            if reuse and cur == self.last_target:
                self.put(47, 1)
            else:
                self._export(p2)
                self.last_target = cur
            zbc.select_subtool(si); self._info(10)
            self._export(p1)
            if trial:
                self._export(alt)
            self.txt = zbc.get_active_tool_path()
            for k, name in enumerate(SETTINGS):
                self.put(34 + k, self.settings[name])
            self.slots[43], self.slots[44] = id1, id2
            status, p1, p2, msg, s = self.send()
            if status == lb.S_IMPORT:
                trial, verify = bool(s[15]), p2
                self._import(p1, s)
                if trial:
                    msg_a = msg
                    self._export(verify)  # the imported Source is still selected
                    self.begin(lb.A_VERIFY)
                    st2, q1, _, m2, s2 = self.send()
                    if st2 == lb.S_IMPORT:
                        self._import(q1, s2)
                    self.show(st2, m2)
                    msg, status = msg_a, lb.S_IMPORT
        zbc.select_subtool(back)
        if status != lb.S_RETRY:
            self.show(status, msg)
        return status

    def _import(self, path, s):
        ids = [st.id for st in zbc.SUBTOOLS]
        if s[3] not in ids:
            return
        zbc.select_subtool(ids.index(s[3]))
        zbc.set_next_filename(path); zbc.press("Tool:Import"); zbc.set_next_filename("")

    def restore(self):
        back = zbc.ACTIVE
        self.begin(lb.A_RESTORE)
        status, p1, p2, msg, s = self.send()
        if status == lb.S_EXPORT:  # no backup copy: export the Source, the helper moves it back
            ids = [st.id for st in zbc.SUBTOOLS]
            if s[3] not in ids:
                status, msg = 1, "The SubTool to restore is not in the active tool any more."
            else:
                sid, path = s[3], p1
                self.begin(lb.A_RESTORE_RUN)
                zbc.select_subtool(ids.index(sid)); self._info(10)
                self._export(path)
                self.slots[43] = sid
                self.txt = zbc.get_active_tool_path()
                status, p1, p2, msg, s = self.send()
        if status == lb.S_IMPORT:
            self._import(p1, s)
        zbc.select_subtool(back)
        self.show(status, msg)
        return status

    def cleanup(self, ok=True):
        """zCleanUp: the helper asks (S_CONFIRM), MessageOKCancel, then the real request."""
        self.begin(lb.A_CLEANUP)
        self.put(5, 0)
        self.txt = zbc.get_active_tool_path()
        status, _, _, msg, _ = self.send()
        if status == lb.S_CONFIRM:
            self.messages.append(msg)
            if ok:
                self.begin(lb.A_CLEANUP)
                self.put(5, 1)
                self.txt = zbc.get_active_tool_path()
                status, _, _, msg, _ = self.send()
                self.show(status, msg)
        else:
            self.show(status, msg)
        return status

    def stop(self):
        self.begin(lb.A_STOP)
        self.send(no_launch=True)
        for p in self.procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
