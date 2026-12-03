"""Z-ICP - merge aligned scans into one watertight mesh (screened Poisson reconstruction).

All meshes are already in ZBrush's shared internal space. Scans can have priority over a
"fill" mesh (typically the photogrammetry Target): fill points are dropped wherever a scan
already covers the surface, so the accurate scans are not averaged with the noisier fill.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


class MergeError(Exception):
    pass


def _open3d():
    try:
        import open3d as o3d  # noqa: F401
    except ImportError:
        raise MergeError("Merging needs the open3d package in the server's Python. "
                         "Run install.bat again (it installs it), then press Stop Server.")
    return o3d


def _thin(pts, nrm, voxel):
    """One averaged point (and normal) per voxel."""
    key = np.floor((pts - pts.min(axis=0)) / voxel).astype(np.int64)
    dims = key.max(axis=0) + 1
    flat = (key[:, 0] * dims[1] + key[:, 1]) * dims[2] + key[:, 2]
    _, inv, cnt = np.unique(flat, return_inverse=True, return_counts=True)
    p = np.zeros((len(cnt), 3))
    n = np.zeros((len(cnt), 3))
    for ax in range(3):
        p[:, ax] = np.bincount(inv, weights=pts[:, ax]) / cnt
        n[:, ax] = np.bincount(inv, weights=nrm[:, ax])
    ln = np.linalg.norm(n, axis=1)
    ok = ln > 1e-12
    return p[ok], n[ok] / ln[ok, None]


def merge(items, depth=10, trim_pct=0.0, fill_priority=True, max_points=6_000_000,
          progress=None):
    """items: list of {"points": Nx3, "normals": Nx3, "fill": bool} in one space.

    Returns (verts Nx3, triangles Mx3, info).
    """
    def prog(f, t):
        if progress:
            progress(f, t)

    o3d = _open3d()
    allp = np.concatenate([it["points"] for it in items])
    lo, hi = allp.min(axis=0), allp.max(axis=0)
    cell = float(np.max(hi - lo)) / (2 ** depth)  # finest detail Poisson can represent
    info = {"depth": depth, "cell": cell, "inputs": len(items)}

    scans = [it for it in items if not it["fill"]]
    fills = [it for it in items if it["fill"]]
    pts, nrm = [], []
    for it in scans:
        pts.append(it["points"])
        nrm.append(it["normals"])
    dropped = 0
    if fills:
        if fill_priority and scans:
            prog(0.05, "Merge: finding what the scans already cover")
            sp = np.concatenate([it["points"] for it in scans])
            sp = sp[::max(1, len(sp) // 3_000_000)]
            tree = cKDTree(sp)
            # Wide enough to also catch photogrammetry that sits a little off the scan
            # surface (noise, small misalignment): 0.5% of the model size, or 4 cells.
            cover = max(4.0 * cell, 0.005 * float(np.linalg.norm(hi - lo)))
            for it in fills:
                d, _ = tree.query(it["points"], distance_upper_bound=cover, workers=-1)
                keep = ~np.isfinite(d)
                dropped += int((~keep).sum())
                pts.append(it["points"][keep])
                nrm.append(it["normals"][keep])
        else:
            for it in fills:
                pts.append(it["points"])
                nrm.append(it["normals"])
    P = np.concatenate(pts)
    N = np.concatenate(nrm)
    good = np.all(np.isfinite(P), axis=1) & (np.linalg.norm(N, axis=1) > 0.5)
    P, N = P[good], N[good]
    info["fill_points_dropped"] = dropped
    if len(P) < 100:
        raise MergeError("Too few points left to merge.")
    if len(P) > max_points:
        prog(0.1, "Merge: thinning points")
        P, N = _thin(P, N, cell * 0.5)
    info["points_used"] = int(len(P))

    prog(0.15, f"Merge: Poisson reconstruction (depth {depth}, {len(P):,} points)")
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(P)
    pcd.normals = o3d.utility.Vector3dVector(N)
    mesh, dens = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        pcd, depth=int(depth), scale=1.1, linear_fit=False)
    dens = np.asarray(dens)
    prog(0.85, "Merge: cleaning up")
    if trim_pct > 0 and len(dens):
        thr = np.quantile(dens, min(trim_pct, 50.0) / 100.0)
        mesh.remove_vertices_by_mask(dens < thr)
    mesh.remove_degenerate_triangles()
    mesh.remove_duplicated_vertices()
    mesh.remove_unreferenced_vertices()
    V = np.asarray(mesh.vertices)
    F = np.asarray(mesh.triangles)
    if len(F) == 0:
        raise MergeError("Poisson reconstruction produced an empty mesh.")
    info.update(vertices=int(len(V)), triangles=int(len(F)))
    return V, F, info


def write_goz(path, template: bytes, verts, tris, flip=False):
    """A GoZ file with new geometry. Header, name and settings chunks are copied from an
    exported GoZ of the host SubTool; per-vertex/per-face data (colour, mask, groups) is
    dropped because it does not match the new topology."""
    import os
    import struct
    keep = []
    pos = 32
    while pos + 8 <= len(template):
        tag, size = struct.unpack_from("<II", template, pos)
        if tag == 0 or size < 8:
            break
        if tag < 10000:  # name and settings chunks come before the geometry
            keep.append(template[pos:pos + size])
        pos += size
    f = tris[:, ::-1] if flip else tris
    f4 = np.full((len(f), 4), 0xFFFFFFFF, dtype="<u4")
    f4[:, :3] = f
    v = np.ascontiguousarray(verts, dtype="<f4")
    parts = [template[:32]] + keep + [
        struct.pack("<IIQ", 10001, 16 + len(v) * 12, len(v)), v.tobytes(),
        struct.pack("<IIQ", 20001, 16 + len(f4) * 16, len(f4)), f4.tobytes(),
        struct.pack("<II", 0, 0)]
    tmp = path + ".tmp"
    with open(tmp, "wb") as out:
        out.write(b"".join(parts))
    os.replace(tmp, path)


def write_obj(path, verts, tris, flip=False):
    import io
    import os
    f = tris[:, ::-1] if flip else tris
    tmp = path + ".tmp"
    with open(tmp, "wb") as out:
        out.write(b"# Z-ICP merged mesh\n")
        b = io.BytesIO()
        np.savetxt(b, verts, fmt="v %.7g %.7g %.7g")
        out.write(b.getvalue())
        b = io.BytesIO()
        np.savetxt(b, f + 1, fmt="f %d %d %d")
        out.write(b.getvalue())
    os.replace(tmp, path)
