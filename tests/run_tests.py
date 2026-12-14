"""Z-ICP tests: alignment maths, OBJ round trip, and the plugin end to end against the real
server with a fake ZBrush.   Run:  python tests/run_tests.py
"""
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.join(HERE, "fake_zbrush"))
import icp_core  # noqa: E402
import zbrush.commands as zbc  # noqa: E402

PORT = 8791


def surface(u, v):
    """A lumpy, asymmetric blob (no symmetry, so the alignment is unique)."""
    r = 1 + 0.25 * np.sin(3 * u + 0.5) * np.cos(2 * v) + 0.15 * np.cos(5 * v + u) + 0.1 * np.sin(7 * u)
    return np.stack((1.3 * r * np.cos(u) * np.cos(v), r * np.sin(u) * np.cos(v) + 0.2 * np.sin(2 * u),
                     0.8 * r * np.sin(v) + 0.1 * np.cos(3 * u)), axis=-1)


def grid(nu, nv, u0, u1, phase):
    u = np.linspace(u0, u1, nu) + phase
    v = np.linspace(-1.2, 1.2, nv) + phase * 0.5
    U, V = np.meshgrid(u, v, indexing="ij")
    verts = surface(U, V).reshape(-1, 3)
    idx = np.arange(nu * nv).reshape(nu, nv)
    faces = np.stack((idx[:-1, :-1], idx[1:, :-1], idx[1:, 1:], idx[:-1, 1:]), axis=-1).reshape(-1, 4)
    return verts, faces.tolist()


def rigid(deg, axis, t):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    T = np.eye(4)
    T[:3, :3] = icp_core._rodrigues(np.radians(deg) * axis)
    T[:3, 3] = t
    return T


def ellipsoid(nu=200, nv=120):
    """Closed, symmetric test object (several equally good poses)."""
    u = np.linspace(0, 2 * np.pi, nu, endpoint=False)
    v = np.linspace(-1.45, 1.45, nv)
    U, V = np.meshgrid(u, v, indexing="ij")
    r = 1 + 0.08 * np.cos(4 * U)
    p = np.stack((2.0 * r * np.cos(U) * np.cos(V), 1.2 * r * np.sin(U) * np.cos(V), 0.8 * np.sin(V)), -1).reshape(-1, 3)
    idx = np.arange(nu * nv).reshape(nu, nv)
    nxt = np.roll(idx, -1, 0)
    f = np.stack((idx[:, :-1], nxt[:, :-1], nxt[:, 1:], idx[:, 1:]), -1).reshape(-1, 4)
    return p, f


LANDMARKS = [(0.4, -0.5), (1.1, 0.6), (1.9, -0.2), (1.5, 0.9), (0.8, 0.1)]


def make_scene(shared, seed=0):
    """Target covers u in [-0.6, 2.4], Source u in [0.2, 3.4]; Source is displaced by G."""
    rng = np.random.default_rng(seed)
    tv, tf = grid(260, 150, -0.6, 2.4, 0.0)
    sv, sf = grid(250, 140, 0.2, 3.4, 0.0037)
    G = rigid(35, (0.3, 1, 0.2), (0.9, -0.4, 0.6))
    truth = sv.copy()
    sv = icp_core.apply(G, sv)
    lm = np.array([surface(np.array(u), np.array(v)) for u, v in LANDMARKS])
    tgt_picks = lm + rng.normal(0, 0.006, lm.shape)            # sloppy clicks
    src_picks = icp_core.apply(G, lm) + rng.normal(0, 0.006, lm.shape)
    zbc.reset()
    a = (37.5, (12.0, -40.0, 7.0))
    b = a if shared else (55.25, (-3.0, 18.0, 91.0))
    zbc.SUBTOOLS.append(zbc.SubTool(101, tv, tf, *a))
    zbc.SUBTOOLS.append(zbc.SubTool(202, sv, sf, *b))
    return truth, src_picks, tgt_picks


def err(truth):
    return float(np.abs(zbc.SUBTOOLS[1].verts - truth).max())


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("  " + detail if detail else ""))
    if not ok:
        raise SystemExit(1)


def test_obj_roundtrip(tmp):
    make_scene(False)
    p, q = os.path.join(tmp, "a.obj"), os.path.join(tmp, "b.obj")
    zbc.select_subtool(0); zbc.set_next_filename(p); zbc.press("Tool:Export")
    o = icp_core.ObjFile(p)
    check("obj: vertex count", o.count == len(zbc.SUBTOOLS[0].verts))
    o.write(q, o.verts)
    o2 = icp_core.ObjFile(q)
    check("obj: positions survive rewrite", np.abs(o2.verts - o.verts).max() < 1e-9)
    strip = lambda d: b"\n".join(l for l in d.split(b"\n") if not l.startswith(b"v "))
    check("obj: non-vertex lines byte-identical", strip(o.data) == strip(o2.data))
    check("obj: CRLF kept", o2.data.count(b"\r\n") == o.data.count(b"\r\n"))
    # LF file with interleaved runs and vertex colours
    r = os.path.join(tmp, "c.obj")
    with open(r, "w", newline="") as f:
        f.write("# c\nv 1 2 3 0.5 0.5 0.5\nv 4 5 6 1 0 0\nvn 0 0 1\nv 7 8 9 0 1 0\nf 1 2 3")
    o3 = icp_core.ObjFile(r)
    check("obj: runs + colours", o3.count == 3 and o3.ncol == 6 and len(o3.runs) == 2)
    o3.write(r, o3.verts + 1)
    check("obj: rewrite runs", open(r).read() ==
          "# c\nv 2 3 4 0.5 0.5 0.5\nv 5 6 7 1 0 0\nvn 0 0 1\nv 8 9 10 0 1 0\nf 1 2 3")


def test_core_math():
    rng = np.random.default_rng(1)
    P = rng.normal(size=(6, 3))
    T = rigid(70, (1, 2, 3), (4, 5, 6)); T[:3, :3] *= 1.7
    check("umeyama: similarity", np.allclose(icp_core.umeyama(P, icp_core.apply(T, P), True), T, atol=1e-9))
    T[:3, :3] /= 1.7
    check("umeyama: rigid", np.allclose(icp_core.umeyama(P, icp_core.apply(T, P)), T, atol=1e-9))
    tv, _ = grid(200, 120, -0.6, 2.4, 0.0)
    sv, _ = grid(190, 110, 0.2, 3.4, 0.0037)
    D = rigid(4, (1, 0.3, 0.5), (0.05, -0.04, 0.03))
    for p2pl in (True, False):
        Tn, st = icp_core.icp(icp_core.apply(D, sv), tv, np.eye(4), iterations=80, overlap=0.6,
                              max_dist=0.3, samples=20000, point_to_plane=p2pl)
        e = np.abs(icp_core.apply(Tn @ D, sv) - sv).max()
        check(f"icp: {'plane' if p2pl else 'point'} recovers pose", e < (0.004 if p2pl else 0.02),
              f"max err {e:.5f}, rms {st['rms_before']:.4f}->{st['rms_after']:.4f}, it {st['iterations']}")


def test_plugin_end_to_end(tmp):
    proj = os.path.join(tmp, "proj")
    shutil.copytree(ROOT, proj, ignore=shutil.ignore_patterns("work", ".venv", "__pycache__"))
    with open(os.path.join(proj, "config.json"), "w") as f:
        json.dump({"python": sys.executable, "port": PORT, "verbose": True}, f)
    fake_picks = os.path.join(tmp, "fake_picks.json")
    os.environ["ZICP_FAKE_PICKS"] = fake_picks  # the server inherits it (see picker.py)
    make_scene(False)
    sys.path.insert(0, os.path.join(proj, "plugin"))
    plugin = importlib.import_module("z_icp")
    work = os.path.join(proj, "work")

    def fresh(shared, signs=None, goz=False):
        """goz: False = OBJ only, None = binary not yet checked, dict = given state."""
        truth, sp, tp = make_scene(shared)
        plugin.STATE.update(source_id=None, target_id=None, src_points=[], tgt_points=[],
                            signs=signs, undo=[], target_cache=None, merge=[], auto=None,
                            goz={"ok": goz, "sign_rel": [1, 1, 1]} if not isinstance(goz, dict) else goz)
        plugin.build_ui()
        zbc.set(plugin._item("Allow Scale"), 0)  # most cases below test rigid alignment
        zbc.select_subtool(1); zbc.click("Set Source")
        zbc.select_subtool(0); zbc.click("Set Target")
        return truth, sp, tp

    def pick(sp, tp, n=4):
        for i in range(n):
            zbc.select_subtool(1); zbc.TRANSPOSE[:3] = sp[i]; zbc.click("Add Point")
            zbc.select_subtool(0); zbc.TRANSPOSE[:3] = tp[i]; zbc.click("Add Point")

    def last():
        return zbc.MESSAGES[-1] if zbc.MESSAGES else ""

    try:
        plugin.build_ui()
        check("e2e: Allow Scale is on by default", plugin._switch("Allow Scale"))
        # 0. Pick In 3D View: the window is replaced by "clicks" on the given points
        truth, sp, tp = fresh(False)
        with open(fake_picks, "w") as f:
            json.dump({"source": np.asarray(sp[:4]).tolist(), "target": np.asarray(tp[:5]).tolist()}, f)  # one unmatched Target pick
        zbc.click("Pick In 3D View")
        os.remove(fake_picks)
        got = plugin.STATE["src_points"], plugin.STATE["tgt_points"]
        check("e2e: 3D view picks become the point pairs", len(got[0]) == len(got[1]) == 4
              and np.abs(np.array(got[0]) - np.array(sp[:4])).max() < 0.05
              and np.abs(np.array(got[1]) - np.array(tp[:4])).max() < 0.05,
              f"{len(got[0])}/{len(got[1])} | {last()[:80]!r}")
        zbc.click("Points + ICP")
        check("e2e: Points + ICP after 3D picking", err(truth) < 0.01, f"{err(truth):.5f}")

        # 1. different export scale/offset per SubTool, points then ICP as separate steps
        truth, sp, tp = fresh(False)
        check("e2e: starts displaced", err(truth) > 0.5)
        pick(sp, tp)
        check("e2e: counters", zbc.get(plugin._item("Src Pts")) == 4 and zbc.get(plugin._item("Tgt Pts")) == 4)
        zbc.click("Align Points")
        e1 = err(truth)
        check("e2e: point pairs", "Point pairs: 4" in last() and e1 < 0.05, f"max err {e1:.4f} | {last()!r}")
        check("e2e: signs learned from picks", plugin.STATE["signs"] == [1, -1, -1])
        moved = np.array(plugin.STATE["src_points"])
        check("e2e: stored source points follow the mesh", np.abs(moved - tp[:4]).max() < 0.05)
        zbc.click("ICP Refine")
        e2 = err(truth)
        check("e2e: ICP refine", "ICP:" in last() and e2 < 0.004, f"max err {e2:.5f} | {last()!r}")
        check("e2e: unchanged Target re-exported for its mask, search tree reused",
              [x for x in zbc.EXPORTS if x[0] == 101] == [(101, "obj")] * 2 and "Target reused" in last(),
              repr(zbc.EXPORTS))
        zbc.set(plugin._item("Ignore Masked"), 0)
        n = len(zbc.EXPORTS)
        zbc.click("ICP Refine")
        check("e2e: with Ignore Masked off the Target export is skipped",
              not [x for x in zbc.EXPORTS[n:] if x[0] == 101] and "Target reused" in last())
        zbc.click("Restore Source")
        rest = zbc.SUBTOOLS[1].imported_rest
        check("e2e: faces + polypaint untouched", b"#MRGB ffa0a0a0" in rest and rest.count(b"\nf ") == len(zbc.SUBTOOLS[1].faces))
        check("e2e: active subtool restored", zbc.get_active_subtool_index() == 0)
        zbc.click("Restore Source"); e = err(truth)
        check("e2e: restore step 1", abs(e - e1) < 1e-4, f"{e:.5f}")
        zbc.click("Restore Source")
        check("e2e: restore step 2", err(truth) > 0.5)

        # 2. one click, wrong axis convention saved -> must be corrected from the picks
        truth, sp, tp = fresh(False, signs=[1, 1, 1])
        pick(sp, tp, 5)
        zbc.click("Points + ICP")
        e = err(truth)
        check("e2e: Points + ICP with wrong saved flips", e < 0.004 and plugin.STATE["signs"] == [1, -1, -1], f"max err {e:.5f}")

        # 2b. Swap: the former Target moves onto the former Source, points are kept
        truth, sp, tp = fresh(False)
        pick(sp, tp, 5)
        before_src, before_tgt = zbc.SUBTOOLS[1].verts.copy(), zbc.SUBTOOLS[0].verts.copy()
        zbc.click("Swap Source / Target")
        zbc.click("Points + ICP")
        G = rigid(35, (0.3, 1, 0.2), (0.9, -0.4, 0.6))
        e = float(np.abs(zbc.SUBTOOLS[0].verts - icp_core.apply(G, before_tgt)).max())
        check("e2e: swap moves the other mesh", e < 0.004 and np.array_equal(zbc.SUBTOOLS[1].verts, before_src), f"max err {e:.5f}")
        zbc.click("Swap Source / Target"); zbc.click("Restore Source")
        check("e2e: restore after swapping back", np.abs(zbc.SUBTOOLS[0].verts - before_tgt).max() < 1e-4
              and len(plugin.STATE["tgt_points"]) == 5)

        # 2c. binary (GoZ) export: first run is cross-checked against OBJ, later runs use it alone
        truth, sp, tp = fresh(False, goz=None)
        pick(sp, tp, 5)
        zbc.click("Align Points")
        e1 = err(truth)
        check("e2e: GoZ trial run", e1 < 0.05 and "checked against OBJ: OK" in last()
              and plugin.STATE["goz"] == {"ok": True, "sign_rel": [1, 1, -1]}
              and plugin.STATE["signs"] == [1, -1, -1], f"{e1:.4f} {plugin.STATE['goz']} {last()!r}")
        check("e2e: trial exported Source in both formats", (202, "goz") in zbc.EXPORTS and (202, "obj") in zbc.EXPORTS)
        n = len(zbc.EXPORTS)
        zbc.click("ICP Refine")
        e = err(truth)
        check("e2e: GoZ-only ICP refine", e < 0.004 and sorted(zbc.EXPORTS[n:]) == [(101, "goz"), (202, "goz")]
              and "[binary]" in last() and "Target reused" in last(),
              f"max err {e:.5f} {zbc.EXPORTS[n:]} | {last()!r}")
        check("e2e: GoZ rest of file untouched", zbc.SUBTOOLS[1].imported_rest[:8] == __import__("struct").pack("<II", 30002, 16 + len(zbc.SUBTOOLS[1].verts) * 2))
        zbc.click("Restore Source"); e = err(truth)
        check("e2e: restore from GoZ backup", abs(e - e1) < 1e-4, f"{e:.5f}")
        zbc.click("Restore Source")
        check("e2e: restore from trial (OBJ) backup", err(truth) > 0.5)
        # moving the Target invalidates the reuse
        zbc.SUBTOOLS[0].verts = zbc.SUBTOOLS[0].verts + 0.01
        n = len(zbc.EXPORTS)
        zbc.click("Align Points")
        check("e2e: changed Target is re-exported", (101, "goz") in zbc.EXPORTS[n:])

        # 2e. Ignore Masked: a part of the Source that differs from the Target (a "moved limb")
        # spoils plain ICP; masking it on the Source restores the fit. Also a junk patch on
        # the Target is masked there.
        def masked_case(goz, mask_on, polypaint=True):
            truth, sp, tp = fresh(False, goz=goz)
            s, t = zbc.SUBTOOLS[1], zbc.SUBTOOLS[0]
            s.polypaint = t.polypaint = polypaint
            limb = np.arange(len(s.verts)) < len(s.verts) * 0.30     # low-u part = overlap zone
            s.verts[limb] += np.array([0.0, 0.12, 0.10])
            junk = np.arange(len(t.verts)) > len(t.verts) * 0.80
            t.verts[junk] += np.array([0.10, 0.0, -0.12])
            if mask_on:
                s.mask, t.mask = limb.copy(), junk.copy()
            pick(sp, tp, 5)
            zbc.click("Points + ICP")
            return float(np.abs(s.verts - truth)[~limb].max()), int(limb.sum()), int(junk.sum())

        e_plain, _, _ = masked_case({"ok": True, "sign_rel": [1, 1, -1]}, False)
        e_mask, n_s, n_t = masked_case({"ok": True, "sign_rel": [1, 1, -1]}, True)
        check("e2e: masking rescues the fit (binary)", e_mask < 0.004 and e_plain > 5 * e_mask
              and f"Source {n_s:,} / Target {n_t:,}" in last(), f"plain {e_plain:.4f} masked {e_mask:.5f}")
        e_obj, _, _ = masked_case(False, True)
        check("e2e: masking rescues the fit (OBJ with polypaint)", e_obj < 0.004, f"{e_obj:.5f}")
        e_np, _, _ = masked_case(False, True, polypaint=False)
        check("e2e: OBJ without mask data says so", "carried no mask" in last() and e_np > 5 * e_mask, f"{e_np:.4f}")
        truth, sp, tp = fresh(False, goz={"ok": True, "sign_rel": [1, 1, -1]})
        zbc.SUBTOOLS[1].mask[:] = True
        zbc.SUBTOOLS[1].verts = icp_core.apply(np.linalg.inv(rigid(35, (0.3, 1, 0.2), (0.9, -0.4, 0.6))), zbc.SUBTOOLS[1].verts)
        zbc.click("ICP Refine")
        check("e2e: fully masked Source is refused", "Almost all of the Source is masked" in last(), repr(last()[:60]))

        # 2d. binary export fallbacks: each ends up correct, in OBJ, with GoZ switched off
        for gmode, label in (("none", "no file"), ("text", "not GoZ"), ("bad_import", "bad import")):
            truth, sp, tp = fresh(False, goz=None)
            zbc.GOZ_MODE = gmode
            pick(sp, tp, 5)
            zbc.click("Points + ICP")
            e = err(truth)
            check(f"e2e: GoZ fallback ({label})", e < 0.004 and plugin.STATE["goz"]["ok"] is False, f"max err {e:.5f} | {last()[-90:]!r}")
            zbc.click("Restore Source")
            check(f"e2e: restore after fallback ({label})", err(truth) > 0.5)

        # 2e. Auto Align: no picks, large rotation, binary and OBJ (PCA normals)
        okgoz = {"ok": True, "sign_rel": [1, 1, -1]}
        for goz, label in ((okgoz, "binary"), (False, "OBJ")):
            truth, sp, tp = fresh(False, goz=goz)
            G2 = rigid(150, (0.6, 0.2, 1), (1.5, 0.3, -0.8))
            zbc.SUBTOOLS[1].verts = icp_core.apply(G2, truth)
            zbc.set(plugin._item("Allow Scale"), 1)  # must not matter: Auto Align is rigid
            zbc.click("Auto Align")
            zbc.set(plugin._item("Allow Scale"), 0)
            log = open(plugin.LOG_FILE, encoding="utf-8").read()
            check(f"e2e: Auto Align stays rigid with Allow Scale on ({label})",
                  "'allow_scale': False" in [l for l in log.splitlines()
                                             if "job: {'mode': 'auto'" in l][-1])
            e = err(truth)
            check(f"e2e: Auto Align ({label})", e < 0.004 and "pose 1 of" in last(), f"max err {e:.5f} | {last()[:120]!r}")
        n_c = len(plugin.STATE["auto"]["candidates"])
        zbc.click("Next Candidate")
        if n_c == 1:
            check("e2e: Next Candidate with a single pose", "only one plausible pose" in last())
        zbc.click("Restore Source")
        check("e2e: restore after Auto Align", err(truth) > 0.5 and plugin.STATE["auto"] is None)

        # 2f. symmetric object: Next Candidate steps through distinct poses and wraps around
        truth, sp, tp = fresh(False, goz=okgoz)
        ev, ef = ellipsoid()
        zbc.SUBTOOLS[0].verts, zbc.SUBTOOLS[0].faces = ev.copy(), ef.tolist()
        zbc.SUBTOOLS[1].verts, zbc.SUBTOOLS[1].faces = icp_core.apply(rigid(70, (0.2, 1, 0.3), (0.5, 0.2, -0.3)), ev), ef.tolist()
        from scipy.spatial import cKDTree
        ttree = cKDTree(ev)
        on_target = lambda: float(np.percentile(ttree.query(zbc.SUBTOOLS[1].verts)[0], 95))
        zbc.click("Auto Align")
        first = zbc.SUBTOOLS[1].verts.copy()
        n_c = len(plugin.STATE["auto"]["candidates"])
        check("e2e: symmetric Auto Align lands on the surface", on_target() < 0.02 and n_c >= 2, f"{on_target():.4f} candidates {n_c}")
        seen = [first]
        for k in range(1, n_c + 1):
            zbc.click("Next Candidate")
            pose_txt = f"pose {k % n_c + 1} of {n_c}"
            check(f"e2e: Next Candidate -> {pose_txt}", pose_txt in last() and on_target() < 0.02, f"{on_target():.4f} | {last()[:60]!r}")
            seen.append(zbc.SUBTOOLS[1].verts.copy())
        check("e2e: candidates differ", np.abs(seen[1] - seen[0]).max() > 0.5)
        check("e2e: wraps back to pose 1", np.abs(seen[-1] - first).max() < 0.01, f"{np.abs(seen[-1] - first).max():.4f}")
        zbc.click("Restore Source")
        check("e2e: restore steps back one candidate", np.abs(zbc.SUBTOOLS[1].verts - seen[-2]).max() < 1e-4
              and plugin.STATE["auto"]["index"] == n_c - 1)
        zbc.click("Next Candidate")
        check("e2e: Next Candidate after restore", np.abs(zbc.SUBTOOLS[1].verts - first).max() < 0.01)

        # 2g. Auto Align refuses a hopeless case (scale mismatch)
        truth, sp, tp = fresh(False, goz=okgoz)
        zbc.SUBTOOLS[1].verts = truth * 6.0
        zbc.click("Auto Align")
        check("e2e: Auto Align reports no match", "no reliable match" in last(), repr(last()[:80]))

        # 2h. Merge: scans win over the Target where they overlap; result lands as a new SubTool
        from scipy.spatial import cKDTree
        us = np.repeat(np.linspace(0.2, 3.4, 250) + 0.0037, 140)
        vs_ = np.tile(np.linspace(-1.2, 1.2, 140) + 0.0037 * 0.5, 250)
        ut = np.repeat(np.linspace(-0.6, 2.4, 260), 150)
        vt = np.tile(np.linspace(-1.2, 1.2, 150), 260)
        for goz, label in ((okgoz, "binary"), (False, "OBJ")):
            for fills in (True, False):
                truth, sp, tp = fresh(False, goz=goz)
                zbc.SUBTOOLS[1].verts = truth.copy()                 # Source already aligned
                import global_reg
                t0v = zbc.SUBTOOLS[0].verts
                tn0 = global_reg.vertex_normals(t0v, np.asarray(zbc.SUBTOOLS[0].faces))
                zbc.SUBTOOLS[0].verts = t0v + 0.015 * tn0  # "photogrammetry" sitting 0.015 off the true surface
                tgt_pts = zbc.SUBTOOLS[0].verts.copy()
                zbc.set(plugin._item("Merge Depth"), 10)
                zbc.set(plugin._item("Target Fills Gaps"), 1 if fills else 0)
                zbc.click("Merge")
                check("e2e: empty merge list refused", "merge list is empty" in last()) if fills and label == "binary" else None
                zbc.select_subtool(0); zbc.click("Add To Merge"); zbc.click("Add To Merge")
                check("e2e: Add To Merge toggles", plugin.STATE["merge"] == []) if fills and label == "binary" else None
                zbc.select_subtool(0); zbc.click("Add To Merge")
                zbc.select_subtool(1); zbc.click("Add To Merge")
                zbc.click("Merge")
                n_sub = zbc.get_subtool_count()
                new = zbc.SUBTOOLS[1]
                ok = n_sub == 3 and new.id not in (101, 202) and "Merged 2 SubTools" in last() and "WARNING" not in last()
                check(f"e2e: merge ({label}, fills={fills}) creates a new SubTool", ok, repr(last()[:160]))
                mtree = cKDTree(new.verts)
                mn = global_reg.vertex_normals(new.verts, np.asarray(new.faces))

                def surf_dist(pts):  # point-to-plane distance to the merged surface
                    _, j = mtree.query(pts)
                    return float(np.median(np.abs(np.einsum("ij,ij->i", pts - new.verts[j], mn[j]))))

                ov = (us > 0.6) & (us < 2.0) & (np.abs(vs_) < 1.0)
                d_scan = surf_dist(truth[ov])
                only_t = (ut < 0.0) & (np.abs(vt) < 1.0)
                d_fill = surf_dist(tgt_pts[only_t])
                if fills:
                    check(f"e2e: merge ({label}) follows the scan where it overlaps the Target",
                          d_scan < 0.002 and d_fill < 0.003, f"scan {d_scan:.4f} fill-only {d_fill:.4f}")
                else:
                    check(f"e2e: merge ({label}) averages when Target Fills Gaps is off",
                          d_scan > 0.004, f"scan {d_scan:.4f}")
                check("e2e: Merged.obj kept", os.path.isfile(os.path.join(work, "import", "Merged.obj")))
        zbc.set(plugin._item("Target Fills Gaps"), 1)
        # Duplicate failing must not overwrite anything
        truth, sp, tp = fresh(False, goz=okgoz)
        before = [st.verts.copy() for st in zbc.SUBTOOLS]
        plugin.STATE["merge"] = [101, 202]
        zbc.DUPLICATE_WORKS = False
        zbc.click("Merge")
        zbc.DUPLICATE_WORKS = True
        check("e2e: merge without a new SubTool leaves the others alone",
              "could not be created" in last() and all(np.array_equal(a, b.verts) for a, b in zip(before, zbc.SUBTOOLS)))
        plugin.STATE["merge"] = []

        # 2i. Allow Scale: ICP measures scale over the whole surface (noisy Source, sloppy picks)
        T0 = [[0.0, -1.2, 0.0, 3.0], [1.2, 0.0, 0.0, -1.0], [0.0, 0.0, 1.2, 0.5], [0, 0, 0, 1]]
        Ti = plugin._inv_sim4(T0)
        I = plugin._matmul4(T0, Ti)
        check("plugin: similarity inverse", max(abs(I[r][c] - (r == c)) for r in range(4) for c in range(4)) < 1e-12)
        for scale_on in (True, False):
            truth, sp, tp = fresh(False, goz=okgoz)
            S = np.eye(4); S[:3, :3] *= 1.03; ctr = truth.mean(axis=0); S[:3, 3] = ctr - 1.03 * ctr
            Gs = rigid(35, (0.3, 1, 0.2), (0.9, -0.4, 0.6)) @ S
            rngs = np.random.default_rng(5)
            zbc.SUBTOOLS[1].verts = icp_core.apply(Gs, truth) + rngs.normal(0, 0.01, truth.shape)
            lm = np.array([surface(np.array(u), np.array(v)) for u, v in LANDMARKS])
            sp = icp_core.apply(Gs, lm) + rngs.normal(0, 0.02, lm.shape)
            zbc.set(plugin._item("Allow Scale"), 1 if scale_on else 0)
            pick(sp, tp, 5)
            zbc.click("Points + ICP")
            V = zbc.SUBTOOLS[1].verts
            Vc = V - V.mean(axis=0); Tc = truth - truth.mean(axis=0)
            size_ratio = float(np.sqrt((Vc ** 2).sum() / (Tc ** 2).sum()))
            if scale_on:
                check("e2e: Allow Scale recovers a 3% size difference from the surface",
                      abs(size_ratio - 1) < 0.002 and "Scale: Source resized by" in last(),
                      f"size ratio {size_ratio:.5f} | {last()[:200]!r}")
            else:
                check("e2e: without Allow Scale the size is kept",
                      abs(size_ratio - 1.03) < 0.002 and "resized" not in last(), f"size ratio {size_ratio:.5f}")
                check("e2e: size difference without Allow Scale is pointed out",
                      "turn on Allow Scale" in last() and "larger than the Target" in last(), repr(last()[-200:]))
        zbc.set(plugin._item("Allow Scale"), 0)

        # 2j. SubTool names survive alignment, restore and merge; big files sit next to the ZTL
        tooldir = os.path.join(tmp, "my sculpt")
        os.makedirs(tooldir)
        zbc.TOOL_DIR = tooldir
        truth, sp, tp = fresh(False, goz=okgoz)
        zbc.SUBTOOLS[0].name, zbc.SUBTOOLS[1].name = "Head_scan", "Head_photogrammetry"
        pick(sp, tp, 5)
        zbc.click("Points + ICP")
        data = os.path.join(tooldir, "Z-ICP")
        names = [st.name for st in zbc.SUBTOOLS]
        check("e2e: SubTool names kept after alignment", names == ["Head_scan", "Head_photogrammetry"], repr(names))
        check("e2e: data folder next to the ZTL holds only the Target kept for reuse",
              sorted(os.listdir(data)) == ["import", "target.GoZ"]
              and not os.listdir(os.path.join(data, "import")), repr(os.listdir(data)))
        # ZBrush reports the imported file as the tool path afterwards: no nested data folders
        zbc.IMPORT_SETS_TOOL_PATH = True
        for _ in range(3):
            zbc.click("ICP Refine")
        zbc.IMPORT_SETS_TOOL_PATH = False
        nested = [r for r, ds, fs in os.walk(data) if "Z-ICP" in ds]
        check("e2e: repeated runs do not nest data folders", not nested and zbc.TOOL_DIR
              .startswith(data), repr(nested[:2]))
        zbc.TOOL_DIR = tooldir
        for _ in range(3):
            zbc.click("Restore Source")
        zbc.click("Restore Source")
        check("e2e: name kept after restore", zbc.SUBTOOLS[1].name == "Head_photogrammetry"
              and not os.path.exists(os.path.join(data, "backups"))
              and not os.listdir(os.path.join(data, "import")), repr(os.listdir(data)))
        zbc.select_subtool(0); zbc.click("Add To Merge")
        zbc.select_subtool(1); zbc.click("Add To Merge")
        zbc.set(plugin._item("Merge Depth"), 8)
        zbc.click("Merge")
        names = [st.name for st in zbc.SUBTOOLS]
        check("e2e: merged SubTool is called Merged, others keep their names",
              names == ["Head_scan", "Merged", "Head_photogrammetry"], repr(names))
        check("e2e: merge leaves only Merged.obj behind",
              sorted(os.listdir(os.path.join(data, "import"))) == ["Merged.obj"]
              and not [f for f in os.listdir(data) if f.startswith("merge_")], repr(os.listdir(data)))

        # 2k. small data folders: "backups" in config.json keeps mesh copies, Reuse Target off
        # keeps no Target copy, Clean Up empties the folder and Restore Source still works
        def backup_files():
            return [f for r, _d, fs in os.walk(os.path.join(data, "backups")) for f in fs]
        plugin.KEEP_BACKUPS = 1
        truth, sp, tp = fresh(False, goz=okgoz)
        pick(sp, tp, 5)
        zbc.click("Points + ICP")
        zbc.click("ICP Refine")
        u = plugin.STATE["undo"]
        check("e2e: backups=1 keeps one mesh copy", len(backup_files()) == 1
              and u[-1]["file"] and os.path.isfile(u[-1]["file"]) and not u[-2]["file"],
              repr(backup_files()))
        plugin.KEEP_BACKUPS = 0
        zbc.set(plugin._item("Reuse Target"), 0)
        zbc.click("ICP Refine")
        check("e2e: Reuse Target off keeps no Target copy, backups=0 none",
              not [f for f in os.listdir(data) if f.startswith("target")] and not backup_files(),
              repr(os.listdir(data)))
        zbc.set(plugin._item("Reuse Target"), 1)
        zbc.click("ICP Refine")
        old = os.path.join(data, "backups", "old", "Head_photogrammetry.obj")  # from 1.4 or older
        os.makedirs(os.path.dirname(old))
        with open(old, "w") as f:
            f.write("v 0 0 0\n")
        u.insert(0, {"file": old, "subtool_id": u[0]["subtool_id"], "src_points": []})
        zbc.OK_CANCEL[:] = [False]
        zbc.click("Clean Up")
        check("e2e: Clean Up asks first, Cancel keeps the files", "Delete 2 files" in last()
              and os.path.isfile(old) and os.path.isfile(os.path.join(data, "target.GoZ")), repr(last()))
        zbc.OK_CANCEL[:] = [True]
        zbc.click("Clean Up")
        check("e2e: Clean Up leaves only Merged.obj", os.listdir(data) == ["import"]
              and os.listdir(os.path.join(data, "import")) == ["Merged.obj"]
              and len(u) == 4 and plugin.STATE["target_cache"] is None,
              f"{os.listdir(data)} {os.listdir(os.path.join(data, 'import'))} {len(u)} {plugin.STATE['target_cache']}")
        for _ in range(4):
            zbc.click("Restore Source")
        check("e2e: Restore Source after Clean Up", err(truth) > 0.5 and not u
              and not backup_files() and os.listdir(data) == ["import"], f"{err(truth):.4f} {u}")
        zbc.click("Clean Up")
        check("e2e: nothing left to clean up", "Nothing to clean up" in last(), repr(last()))
        zbc.TOOL_DIR = ""

        # 3. shared export mapping, ICP only, no picks, wrong flips saved: still correct
        truth, sp, tp = fresh(True, signs=[1, 1, 1])
        small = rigid(3, (0.2, 1, 0.4), (0.04, 0.02, -0.03)) @ np.linalg.inv(rigid(35, (0.3, 1, 0.2), (0.9, -0.4, 0.6)))
        zbc.SUBTOOLS[1].verts = icp_core.apply(small, zbc.SUBTOOLS[1].verts)  # roughly pre-aligned
        zbc.click("ICP Refine")
        e = err(truth)
        check("e2e: ICP only, shared mapping", e < 0.004, f"max err {e:.5f} | {last()!r}")

        # 4. user errors come back as messages, not crashes
        truth, sp, tp = fresh(False)
        zbc.click("Align Points")
        check("e2e: too few pairs", "At least 3 point pairs" in last())
        pick(sp, tp, 3)
        zbc.select_subtool(1); zbc.click("Add Point")
        check("e2e: duplicate action line refused", "same action line" in last())
        off = sp + np.array([0.0, 0.9, 0.0])
        plugin.STATE["src_points"] = off[:3].tolist()
        zbc.click("Align Points")
        check("e2e: picks off the surface", "do not lie on the mesh" in last(), repr(last()[:70]))
        zbc.SUBTOOLS[1].verts = zbc.SUBTOOLS[1].verts + 50.0
        plugin.STATE["src_points"], plugin.STATE["tgt_points"] = [], []
        zbc.click("ICP Refine")
        check("e2e: ICP with no overlap", "no overlap" in last(), repr(last()[:70]))
        # quiet by default: a successful alignment is one note bar line, errors still pop up
        with open(os.path.join(proj, "config.json"), "w") as f:
            json.dump({"python": sys.executable, "port": PORT}, f)
        truth, sp, tp = fresh(False)
        pick(sp, tp)
        n_msg = len(zbc.MESSAGES)
        zbc.click("Points + ICP")
        check("e2e: quiet success goes to the note bar", len(zbc.MESSAGES) == n_msg
              and "aligned." in zbc.NOTEBAR[-1] and err(truth) < 0.01,
              f"{len(zbc.MESSAGES) - n_msg} new popups | {zbc.NOTEBAR[-1][:120]!r}")
        plugin.STATE["src_points"], plugin.STATE["tgt_points"] = [], []
        zbc.click("Align Points")
        check("e2e: errors still pop up when quiet", len(zbc.MESSAGES) == n_msg + 1
              and "At least 3 point pairs" in last())
        with open(os.path.join(proj, "config.json"), "w") as f:
            json.dump({"python": sys.executable, "port": PORT, "verbose": True}, f)
        zbc.press("Transform:Move"); zbc.click("Draw Mode")
        check("e2e: draw mode", "Draw mode" in zbc.NOTEBAR[-1] and zbc.get("Transform:Move") == 0)
        zbc.DRAW_PRESS_WORKS = False
        zbc.press("Transform:Move"); zbc.click("Draw Mode")
        check("e2e: draw mode via un-pressing Move", zbc.get("Transform:Move") == 0)
        zbc.DRAW_PRESS_WORKS = True
        zbc.click("Self Test")
        check("e2e: self test", os.path.isfile(os.path.join(work, "selftest.txt")))
    finally:
        zbc.click("Stop Server")
        time.sleep(0.5)
    check("e2e: server stopped", not plugin._server_alive())
    print(open(os.path.join(work, "server.log")).read()[-600:])


def test_server_follows_zbrush(tmp):
    """The server quits by itself once the process that started it (ZBrush) is gone."""
    fake_zbrush = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    work = os.path.join(tmp, "follow")
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "server", "icp_server.py"),
                            "--port", str(PORT + 1), "--workdir", work,
                            "--parent-pid", str(fake_zbrush.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(4)
        alive_before = srv.poll() is None
        fake_zbrush.kill(); fake_zbrush.wait()
        try:
            srv.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        check("server: keeps running while ZBrush runs", alive_before)
        check("server: stops when ZBrush closes", srv.poll() is not None)
    finally:
        for p in (srv, fake_zbrush):
            if p.poll() is None:
                p.kill()


def test_picker():
    import picker
    s, t, ns, nt = picker.pair_up([(0, 3), (1, 2), (0, 5), (1, 5), (0, 7)])  # S T S T S
    check("picker: pairs in pick order, extra pick dropped", (s, t, ns, nt) == ([3, 5], [2, 5], 3, 2))
    s, t, ns, nt = picker.pair_up([(0, 3), (0, 5), (0, 7), (1, 2), (1, 6), (1, 9)])  # S S S T T T
    check("picker: all on one scan first, then the other", (s, t) == ([3, 5, 7], [2, 6, 9]))
    check("picker: pair numbers count per scan",
          picker.pair_numbers([(0,), (0,), (1,), (0,), (1,), (1,)]) == [0, 1, 0, 2, 1, 2])
    page = open(os.path.join(ROOT, "server", "web_picker.html"), encoding="utf-8").read()
    check("picker: browser view uses the same pair colors",
          "[" + ", ".join(f'"{c}"' for c in picker.PAIR_COLORS) + "]" in " ".join(page.split()))
    check("picker: icon file there", os.path.isfile(picker.ICON))


def test_web_picker():
    """Pick In 3D View in the browser (open3d fallback): a stand-in browser talks to the page's
    local server the way web_picker.html does."""
    import threading
    import urllib.request
    import picker
    import web_picker
    rng = np.random.default_rng(7)
    src, tgt = rng.normal(size=(500, 3)), rng.normal(size=(700, 3)) * 50
    seen = {}

    def browser(url):
        def go():
            base, q = url.split("/?")
            get = lambda path: urllib.request.urlopen(f"{base}{path}{'&' if '?' in path else '?'}{q}").read()
            seen["page"] = b"Pick In 3D View" in get("/")
            meta = json.loads(get("/meta"))
            seen["meta"] = [(c["name"], c["mode"], c["can_shade"]) for c in meta["scans"]]
            info = json.loads(get("/info?scan=1&mode=points"))
            seen["pos"] = (info["nv"], len(np.frombuffer(get("/bin?scan=1&mode=points&what=pos"), "<f4")))
            seen["nosurf"] = "no faces" in json.loads(get("/info?scan=0&mode=mesh")).get("error", "")
            try:
                urllib.request.urlopen(f"{base}/meta?t=wrong")
                seen["token"] = False
            except Exception:
                seen["token"] = True
            picks = [[0, 3], [1, 4], [0, 10], [1, 20], [0, 30]]
            body = json.dumps({"picked": [p + [0, 0, 0] for p in picks], "done": True}).encode()
            urllib.request.urlopen(urllib.request.Request(f"{base}/picks?{q}", data=body)).read()
        threading.Thread(target=go, daemon=True).start()

    old_open, old_env = web_picker.webbrowser.open, os.environ.get("ZICP_PICKER")
    web_picker.webbrowser.open = browser
    os.environ["ZICP_PICKER"] = "browser"
    try:
        sp, tp, note = picker.pick_pairs(src, None, tgt, rng.normal(size=(700, 3)))
    finally:
        web_picker.webbrowser.open = old_open
        if old_env is None:
            os.environ.pop("ZICP_PICKER", None)
        else:
            os.environ["ZICP_PICKER"] = old_env
    check("web picker: page and data served", seen.get("page") and seen.get("meta") ==
          [("Source", "points", False), ("Target", "points", False)] and seen.get("pos") == (700, 2100),
          str(seen))
    check("web picker: no surface without faces", seen.get("nosurf") is True)
    check("web picker: wrong token refused", seen.get("token") is True)
    check("web picker: picks paired in order, extra dropped",
          np.allclose(sp, src[[3, 10]]) and np.allclose(tp, tgt[[4, 20]]) and "dropped" in note, note)
    # where open3d cannot load (as on a CPU without AVX), the browser takes over by itself
    o3d_ok = subprocess.run([sys.executable, "-c", "import open3d"], capture_output=True).returncode == 0
    if not o3d_ok:
        web_picker.webbrowser.open = browser
        picker.OPEN3D_BROKEN = ""
        try:
            sp, tp, note = picker.pick_pairs(src, None, tgt, None)
        finally:
            web_picker.webbrowser.open = old_open
        check("web picker: used by itself when open3d cannot load",
              len(sp) == 2 and "web browser" in note and picker.OPEN3D_BROKEN, note)
        picker.OPEN3D_BROKEN = ""
    # surfaces: quads split; small meshes start shaded, dense ones as points but can be shaded
    quads = np.array([[0, 1, 2, 3], [1, 4, 2, -1]])
    check("web picker: quads split into triangles", web_picker.triangles(quads).tolist()
          == [[0, 1, 2], [1, 4, 2], [0, 2, 3]] and web_picker.triangle_count(quads) == 3)
    g = np.stack(np.meshgrid(np.arange(300.0), np.arange(300.0)), -1).reshape(-1, 2)
    grid = np.hstack((g, np.zeros((len(g), 1))))
    ij = np.arange(90000).reshape(300, 300)[:-1, :-1].reshape(-1)
    gq = np.stack([ij, ij + 1, ij + 301, ij + 300], 1).astype(np.int32)
    old_max, web_picker.MAX_TRIS = web_picker.MAX_TRIS, 20000
    try:
        dense = web_picker.Scan("Target", grid, None, gq, np.arange(7), (1, -1, -1), 0.0)
        small = web_picker.Scan("Source", grid, None, gq[:10], np.arange(5), (1, -1, -1), 0.0)
        m = dense.build("mesh")
        check("web picker: dense mesh starts as points, shades on request",
              dense.start_mode() == "points" and len(dense.build("points")["idx"]) == 7
              and len(m["tris"]) == 2 * len(gq) and m["tris"].max() < len(m["idx"]))
        sm = small.build("mesh")
        check("web picker: small mesh starts shaded, same vertices",
              small.start_mode() == "mesh" and len(sm["tris"]) == 20
              and np.allclose(sm["pos"][sm["tris"][0]], small.display(gq[0, :3])))
        old_hard, web_picker.HARD_MAX_TRIS = web_picker.HARD_MAX_TRIS, 1000
        try:
            huge = web_picker.Scan("Target", grid, None, gq, np.arange(7), (1, -1, -1), 0.0)
            try:
                huge.build("mesh")
                refused = False
            except web_picker.WebPickError as e:
                refused = "more than a browser" in str(e)
        finally:
            web_picker.HARD_MAX_TRIS = old_hard
        check("web picker: too big for a surface is refused plainly", refused)
    finally:
        web_picker.MAX_TRIS = old_max
    lay = web_picker.layout(src, tgt, np.array([1.0, -1.0, -1.0]))
    check("web picker: scans side by side, Source left",
          lay[:500, 0].max() < lay[500:, 0].min())


def test_legacy(tmp):
    """Z-ICP Legacy: the ZScript plugin's mirror (tests/legacy_client.py) against the helper."""
    import re
    sys.path.insert(0, os.path.join(ROOT, "legacy"))
    import make_plugin
    from legacy_client import Client
    import legacy_bridge as lb

    # the ZScript itself: placeholders filled in, brackets balanced, routines defined first
    proj = os.path.join(tmp, "legacy proj")
    os.makedirs(proj)
    out = make_plugin.build(proj, os.path.join(tmp, "zsbuild"))
    zs = open(out, encoding="utf-8").read()
    check("legacy: plugin paths filled in", "@@" not in zs and os.path.join(proj, "work", "legacy") in zs)
    check("legacy: template is not a .txt (ZScript > Load must not list it)",
          not any(f.lower().endswith(".txt") for f in os.listdir(os.path.join(ROOT, "legacy"))))
    check("legacy: ZScript stops when loaded unfilled or moved",
          "[StrFind, #zTxt, #zLegacy] > -1" in zs and "[FileExists, #zHelper] == 0" in zs)
    os.makedirs(os.path.join(proj, "legacy"))
    stale = os.path.join(proj, "legacy", "ZIcpLegacy.template.txt")
    open(stale, "w").close()
    make_plugin.build(proj, os.path.join(tmp, "zsbuild"))
    check("legacy: old template .txt removed on install", not os.path.exists(stale))
    code = re.sub(r'"[^"\n]*"', '""', zs)
    code = re.sub(r"//[^\n]*", "", code)
    depth = 0
    for ch in code:
        depth += {"[": 1, "]": -1}.get(ch, 0)
        if depth < 0:
            break
    check("legacy: ZScript brackets balance", depth == 0, str(depth))
    defined, late = [], []
    for m in re.finditer(r"\[(RoutineDef|RoutineCall),\s*(\w+)", code):
        if m.group(1) == "RoutineDef":
            defined.append(m.group(2))
        elif m.group(2) not in defined:
            late.append(m.group(2))
    check("legacy: ZScript routines defined before use", not late, str(late))
    strings = re.findall(r'"([^"\n]*)"', zs)
    check("legacy: ZScript strings fit 255 characters", max(map(len, strings)) <= 255)
    check("legacy: message fitting", len(lb.fit_message("x" * 40 + "\n" + "y" * 300)) <= 250
          and lb.fit_message("a\nb") == "a\nb")

    # end to end with the helper as a separate process, started like ZBrush would
    shutil.copytree(os.path.join(ROOT, "server"), os.path.join(proj, "server"),
                    ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    os.environ["ZICP_FAKE_PICKS"] = os.path.join(tmp, "legacy_picks.json")  # the helper inherits it
    cfg = os.path.join(proj, "config.json")
    with open(cfg, "w") as f:  # full reports as dialogs, as the checks below read them
        json.dump({"verbose": True}, f)
    c = Client(proj)
    c.binary = 0  # OBJ first; binary export is tested further down
    truth, sp, tp = make_scene(False)
    zbc.TOOL_DIR = os.path.join(tmp, "scans")
    os.makedirs(zbc.TOOL_DIR)
    try:
        c.align(2)
        check("legacy: helper started on first use", c.launches == 1)
        check("legacy: needs Source first", "No Source" in c.messages[-1], c.messages[-1])
        zbc.select_subtool(1); c.simple(lb.A_SET_SOURCE)
        zbc.select_subtool(0); c.simple(lb.A_SET_TARGET)
        c.align(1)
        check("legacy: needs point pairs", "At least 3" in c.messages[-1], c.messages[-1])
        fake_picks = os.path.join(tmp, "legacy_picks.json")
        with open(fake_picks, "w") as f:
            json.dump({"source": np.asarray(sp[:4]).tolist(), "target": np.asarray(tp[:4]).tolist()}, f)
        c.align(5)
        os.remove(fake_picks)
        check("legacy: pick in 3D view", c.counts == (4, 4) and "4 point pairs picked" in c.messages[-1],
              f"{c.counts} {c.messages[-1]!r}")
        c.simple(lb.A_CLEAR)
        for i in range(4):
            zbc.select_subtool(1); c.add_point(sp[i])
            zbc.select_subtool(0); c.add_point(tp[i])
        check("legacy: point counters", c.counts == (4, 4), str(c.counts))
        check("legacy: helper reused", c.launches == 1)
        c.settings["Allow Scale"] = 0
        c.align(1)
        e1 = err(truth)
        check("legacy: align points", e1 < 0.05 and "Pairs: 4" in c.messages[-1], f"{e1:.4f} {c.messages[-1]!r}")
        check("legacy: SubTool keeps its name", zbc.SUBTOOLS[1].name == "SubTool202")
        ldata = os.path.join(zbc.TOOL_DIR, "Z-ICP")
        check("legacy: data folder next to the ZTL, only the Target kept",
              sorted(os.listdir(ldata)) == ["import", "target.obj"], repr(os.listdir(ldata)))
        c.align(3)
        e2 = err(truth)
        check("legacy: ICP refine", e2 < 0.004 and "ICP:" in c.messages[-1] and "ZBrush export" in c.messages[-1], f"{e2:.5f} {c.messages[-1]!r}")
        c.restore()
        check("legacy: restore one step", abs(err(truth) - e1) < 1e-4, f"{err(truth):.5f} vs {e1:.5f}")
        c.restore(); c.restore()
        check("legacy: restore to the start, then nothing left",
              err(truth) > 0.5 and "Nothing to restore" in c.messages[-1], c.messages[-1])
        c.settings["Allow Scale"] = 1
        c.align(2)
        check("legacy: points + ICP", err(truth) < 0.004, f"{err(truth):.5f} {c.messages[-1]!r}")
        # binary export: first run checked against OBJ, later runs binary only
        state_file = os.path.join(proj, "work", "legacy", "state.json")
        c.binary = 1
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: binary export checked on first use",
              "Binary export checked against OBJ: OK" in " ".join(c.messages[-2:])
              and json.load(open(state_file))["goz"]["ok"] is True
              and [e[1] for e in zbc.EXPORTS[n0:]] == ["goz", "goz", "obj", "obj"]
              and err(truth) < 0.004, f"{zbc.EXPORTS[n0:]} {c.messages[-2:]} {err(truth):.5f}")
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: binary run", [e[1] for e in zbc.EXPORTS[n0:]] == ["goz", "goz"]
              and err(truth) < 0.004, f"{zbc.EXPORTS[n0:]} {err(truth):.5f}")
        c.restore()
        check("legacy: restore after a binary run", err(truth) < 0.004)
        zbc.GOZ_MODE = "none"
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: no GoZ written -> retried with OBJ",
              json.load(open(state_file))["goz"]["ok"] is False and err(truth) < 0.004
              and zbc.EXPORTS[-2:] == [(101, "obj"), (202, "obj")], f"{zbc.EXPORTS[n0:]}")
        zbc.GOZ_MODE = "bad_import"
        c.binary = 0; c.align(3); c.binary = 1   # switch off and on: checked again
        c.align(3)
        check("legacy: bad binary import falls back to OBJ",
              "did not round-trip" in " ".join(c.messages[-2:]) and err(truth) < 0.004
              and json.load(open(state_file))["goz"]["ok"] is False, f"{c.messages[-2:]} {err(truth):.5f}")
        zbc.GOZ_MODE = "ok"
        c.binary = 0; c.align(3); c.binary = 1
        c.align(3)
        check("legacy: re-check after switching back on", json.load(open(state_file))["goz"]["ok"] is True)
        zbc.GOZ_MODE = "ok"
        c.binary = 0
        # Reuse Target: only when masks do not matter and the Target is unchanged
        c.settings["Ignore Masked"] = 0
        c.align(3)
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: Target export reused", zbc.EXPORTS[n0:] == [(202, "obj")]
              and "Target reused" in c.messages[-1] and err(truth) < 0.004, f"{zbc.EXPORTS[n0:]} {c.messages[-1]!r}")
        zbc.SUBTOOLS[0].verts = zbc.SUBTOOLS[0].verts * 1.0001
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: changed Target exported again", (101, "obj") in zbc.EXPORTS[n0:])
        zbc.SUBTOOLS[0].verts = zbc.SUBTOOLS[0].verts / 1.0001
        c.settings["Ignore Masked"] = 1
        n0 = len(zbc.EXPORTS)
        c.align(3)
        check("legacy: no reuse while masks matter", (101, "obj") in zbc.EXPORTS[n0:])
        # small data folder: "backups" keeps mesh copies, Reuse Target off keeps no Target
        # copy, Clean Up asks and empties the folder, Restore Source still works afterwards
        def lbackups():
            return [f for r_, _d, fs in os.walk(os.path.join(ldata, "backups")) for f in fs]
        with open(cfg, "w") as f:
            json.dump({"verbose": True, "backups": 1}, f)
        c.align(3); c.align(3); c.simple(lb.A_PING)
        check("legacy: backups=1 keeps one mesh copy", len(lbackups()) == 1, repr(lbackups()))
        with open(cfg, "w") as f:
            json.dump({"verbose": True}, f)
        c.reuse = 0
        c.align(3); c.simple(lb.A_PING)
        c.reuse = 1
        check("legacy: Reuse Target off keeps no Target copy, backups=0 none",
              not [f for f in os.listdir(ldata) if f.startswith("target")] and not lbackups(),
              repr(os.listdir(ldata)))
        c.align(3)
        c.cleanup(ok=False)
        check("legacy: Clean Up asks first", "Delete 1 file" in c.messages[-1]
              and os.path.isfile(os.path.join(ldata, "target.obj")), c.messages[-1])
        c.cleanup()
        check("legacy: Clean Up empties the data folder", not os.path.exists(ldata)
              and "Cleaned up" in c.messages[-1], c.messages[-1])
        e_before = err(truth)
        c.restore()
        check("legacy: Restore Source after Clean Up", err(truth) < 0.004 and abs(err(truth) - e_before) < 1e-3
              and "restored" in c.messages[-1], f"{err(truth):.5f} {c.messages[-1]!r}")
        c.simple(lb.A_PING)
        c.cleanup()
        check("legacy: nothing left to clean up", "Nothing to clean up" in c.messages[-1], c.messages[-1])
        zbc.select_subtool(1); c.simple(lb.A_UNDO_POINT)
        check("legacy: undo point", c.counts == (3, 4), str(c.counts))
        c.simple(lb.A_SWAP)
        check("legacy: swap keeps points", c.counts == (4, 3), str(c.counts))
        c.simple(lb.A_SWAP); c.simple(lb.A_CLEAR)
        check("legacy: clear points", c.counts == (0, 0))
        zbc.select_subtool(0)
        c.add_point(tp[0])
        c.add_point(tp[0])
        check("legacy: same action line twice refused", "same action line" in c.messages[-1])
        c.simple(lb.A_CLEAR)
        # Auto Align on a symmetric object, then Next Candidate
        p, f = ellipsoid()
        zbc.SUBTOOLS[0].verts, zbc.SUBTOOLS[0].faces = p, f.tolist()
        zbc.SUBTOOLS[1].verts = icp_core.apply(rigid(40, (0.2, 1, 0.4), (0.5, 0.3, -0.2)), p)
        zbc.SUBTOOLS[1].faces = f.tolist()
        zbc.SUBTOOLS[1].mask = np.zeros(len(p), bool)
        zbc.SUBTOOLS[0].mask = np.zeros(len(p), bool)
        c.align(4)
        check("legacy: auto align", "Auto Align: pose 1 of" in c.messages[-1], c.messages[-1])
        c.align(6)
        check("legacy: next candidate", "pose 2 of" in c.messages[-1], c.messages[-1])
        # default (not verbose): a routine success is one note-bar line, no dialog
        os.remove(cfg)
        n_msgs = len(c.messages)
        c.align(6)
        check("legacy: quiet success goes to the note bar", len(c.messages) == n_msgs
              and c.notes and c.notes[-1].startswith("Aligned. Auto Align: pose")
              and "Next Candidate" in c.notes[-1] and len(c.notes[-1]) < 200,
              repr(c.notes[-1:]))
        c.align(1)
        check("legacy: errors still pop up when quiet", len(c.messages) == n_msgs + 1,
              repr(c.messages[-1:]))
        with open(cfg, "w") as f:
            json.dump({"verbose": True}, f)
        state = json.load(open(os.path.join(proj, "work", "legacy", "state.json")))
        check("legacy: trash emptied after imports", len(state["trash"]) <= 2, str(state["trash"]))
        zbc.select_subtool(1)
        c.begin(20); c._info(10); c.txt = zbc.get_active_tool_path()
        st_, *_ , msg_, _ = c.send()
        check("legacy: self test", st_ == 0 and "Points 24000" in msg_
              and os.path.isfile(os.path.join(proj, "work", "legacy", "selftest.txt")), msg_)
        c.simple(lb.A_PING)
        check("legacy: ping", "helper" in c.messages[-1] and "running" in c.messages[-1])
    finally:
        c.stop()
        zbc.TOOL_DIR = ""
    check("legacy: helper stopped", all(p.poll() is not None for p in c.procs))
    c2 = Client(proj)
    c2.begin(lb.A_PING)
    st, *_ = c2.send(no_launch=True)
    check("legacy: no helper, no launch when asked not to", c2.launches == 0)


if __name__ == "__main__":
    tmp = tempfile.mkdtemp(prefix="zicp_")
    try:
        test_obj_roundtrip(tmp)
        test_core_math()
        test_picker()
        test_web_picker()
        test_server_follows_zbrush(tmp)
        test_plugin_end_to_end(tmp)
        test_legacy(tmp)
        print("\nALL TESTS PASSED")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
