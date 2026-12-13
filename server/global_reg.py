"""Z-ICP - global (coarse) registration: rigid alignment without a starting guess.

FPFH features + RANSAC, then every promising pose is refined with a short ICP and ranked by
how much of the Source ends up lying on the Target. The caller runs the full ICP on the winner.

Pure numpy/scipy, so the server needs no extra packages.

References: Rusu et al., "Fast Point Feature Histograms (FPFH) for 3D Registration" (2009).
"""
from __future__ import annotations

import math

import numpy as np
from scipy.spatial import cKDTree

BINS = 11


# --------------------------------------------------------------------------------------
# point clouds
# --------------------------------------------------------------------------------------
def vertex_normals(verts: np.ndarray, faces: np.ndarray, chunk: int = 1_000_000) -> np.ndarray:
    """Area-weighted vertex normals from triangle/quad faces (n x 3 or n x 4, -1 = none).
    Works through the faces in chunks in float32, so a scan with tens of millions of faces
    needs little memory beyond the result."""
    f = np.asarray(faces)
    nv = len(verts)
    n = np.zeros((nv, 3), dtype=np.float64)
    for at in range(0, len(f), chunk):
        fc = f[at:at + chunk]
        a = verts[fc[:, 0]].astype(np.float32)
        ea = verts[fc[:, 1]].astype(np.float32) - a
        eb = verts[fc[:, 2]].astype(np.float32)
        eb -= a
        fn = np.cross(ea, eb)
        del ea
        if fc.shape[1] == 4:
            quad = fc[:, 3] >= 0
            if quad.any():  # second triangle of each quad
                fn[quad] += np.cross(eb[quad], verts[fc[quad, 3]].astype(np.float32) - a[quad])
        del a, eb
        for k in range(fc.shape[1]):
            idx = fc[:, k]
            ok = idx >= 0
            for ax in range(3):
                n[:, ax] += np.bincount(idx[ok], weights=fn[ok, ax], minlength=nv)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n /= np.maximum(ln, 1e-30)
    return n


def pca_normals(pts: np.ndarray, k: int = 16) -> np.ndarray:
    """Normals from local PCA, flipped to point away from the cloud's centre (no faces)."""
    tree = cKDTree(pts)
    _, nb = tree.query(pts, k=min(k, len(pts)), workers=-1)
    q = pts[nb] - pts[nb].mean(axis=1, keepdims=True)
    _, vec = np.linalg.eigh(np.einsum("nki,nkj->nij", q, q))
    n = vec[:, :, 0]
    flip = np.einsum("ij,ij->i", n, pts - pts.mean(axis=0)) < 0
    n[flip] *= -1
    return n


def voxel_down(pts: np.ndarray, nrm: np.ndarray, voxel: float):
    """Averages points (and normals) per voxel."""
    key = np.floor((pts - pts.min(axis=0)) / voxel).astype(np.int64)
    dims = key.max(axis=0) + 1
    flat = (key[:, 0] * dims[1] + key[:, 1]) * dims[2] + key[:, 2]
    _, inv, cnt = np.unique(flat, return_inverse=True, return_counts=True)
    out_p = np.zeros((len(cnt), 3))
    out_n = np.zeros((len(cnt), 3))
    for ax in range(3):
        out_p[:, ax] = np.bincount(inv, weights=pts[:, ax]) / cnt
        out_n[:, ax] = np.bincount(inv, weights=nrm[:, ax])
    ln = np.linalg.norm(out_n, axis=1)
    keep = ln > 1e-12
    return out_p[keep], out_n[keep] / ln[keep, None]


def pick_voxel(pts: np.ndarray, target_count: int = 6000) -> float:
    """A voxel size that leaves roughly ``target_count`` points on a surface scan."""
    rng = np.random.default_rng(0)
    sample = pts if len(pts) <= 200000 else pts[rng.choice(len(pts), 200000, replace=False)]
    diag = float(np.linalg.norm(np.ptp(sample, axis=0)))
    voxel = diag / 60.0
    for _ in range(12):
        n = len(np.unique(np.floor(sample / voxel).astype(np.int64), axis=0))
        n *= len(pts) / len(sample) if len(sample) < len(pts) and n > 0.5 * len(sample) else 1
        ratio = n / target_count
        if 0.7 < ratio < 1.4:
            break
        voxel *= math.sqrt(ratio)  # surface: count ~ 1 / voxel^2
    return voxel


# --------------------------------------------------------------------------------------
# FPFH
# --------------------------------------------------------------------------------------
def _spfh(pts, nrm, nb, valid):
    n, k = nb.shape
    ps = np.repeat(pts[:, None, :], k, axis=1)
    ns = np.repeat(nrm[:, None, :], k, axis=1)
    pt, nt = pts[nb], nrm[nb]
    d = pt - ps
    dist = np.linalg.norm(d, axis=2)
    valid = valid & (dist > 1e-12)
    d = d / np.maximum(dist, 1e-12)[..., None]
    # pick the source of each pair so the angle between its normal and the line is smaller
    swap = np.abs(np.einsum("nki,nki->nk", ns, d)) < np.abs(np.einsum("nki,nki->nk", nt, d))
    u = np.where(swap[..., None], nt, ns)
    other = np.where(swap[..., None], ns, nt)
    dd = np.where(swap[..., None], -d, d)
    v = np.cross(u, dd)
    vn = np.linalg.norm(v, axis=2)
    valid &= vn > 1e-12
    v = v / np.maximum(vn, 1e-12)[..., None]
    w = np.cross(u, v)
    alpha = np.einsum("nki,nki->nk", v, other)
    phi = np.einsum("nki,nki->nk", u, dd)
    theta = np.arctan2(np.einsum("nki,nki->nk", w, other), np.einsum("nki,nki->nk", u, other))
    hist = np.zeros((n, 3 * BINS))
    rows = np.repeat(np.arange(n)[:, None], k, axis=1)
    for i, (val, lo, hi) in enumerate(((alpha, -1, 1), (phi, -1, 1), (theta, -math.pi, math.pi))):
        b = np.clip(((val - lo) / (hi - lo) * BINS).astype(np.int64), 0, BINS - 1) + i * BINS
        np.add.at(hist, (rows[valid], b[valid]), 1.0)
    cnt = np.maximum(valid.sum(axis=1, keepdims=True), 1)
    return hist / cnt * 100.0


def fpfh(pts: np.ndarray, nrm: np.ndarray, radius: float, max_nn: int = 64) -> np.ndarray:
    tree = cKDTree(pts)
    dist, nb = tree.query(pts, k=min(max_nn + 1, len(pts)), distance_upper_bound=radius,
                          workers=-1)
    dist, nb = dist[:, 1:], nb[:, 1:]  # drop the point itself
    valid = np.isfinite(dist)
    nb = np.where(valid, nb, 0)
    spfh = _spfh(pts, nrm, nb, valid)
    w = np.where(valid, 1.0 / np.maximum(dist, 1e-12), 0.0)
    cnt = np.maximum(valid.sum(axis=1, keepdims=True), 1)
    feat = spfh + np.einsum("nk,nkf->nf", w, spfh[nb]) / cnt
    for i in range(3):  # each angle histogram sums to 100
        blk = feat[:, i * BINS:(i + 1) * BINS]
        s = blk.sum(axis=1, keepdims=True)
        feat[:, i * BINS:(i + 1) * BINS] = blk / np.maximum(s, 1e-12) * 100.0
    return feat


# --------------------------------------------------------------------------------------
# RANSAC
# --------------------------------------------------------------------------------------
def _kabsch_batch(a: np.ndarray, b: np.ndarray):
    """Rigid transforms mapping a[i] -> b[i] for batches of 3-point sets (B x 3 x 3)."""
    ma, mb = a.mean(axis=1, keepdims=True), b.mean(axis=1, keepdims=True)
    h = np.einsum("bki,bkj->bij", b - mb, a - ma)
    u, _, vt = np.linalg.svd(h)
    s = np.ones((len(a), 3))
    s[:, 2] = np.sign(np.linalg.det(u @ vt))
    r = u @ (s[:, :, None] * vt)
    t = mb[:, 0] - np.einsum("bij,bj->bi", r, ma[:, 0])
    return r, t


def _to4(r, t):
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = r, t
    return T


def ransac(src, tgt, corr, dist_thr, iterations=100000, batch=4000, keep=40, seed=0):
    """Returns up to ``keep`` (inlier_count, 4x4) hypotheses, best first."""
    rng = np.random.default_rng(seed)
    cs, ct = src[corr[:, 0]], tgt[corr[:, 1]]
    m = len(corr)
    if m < 3:
        return []
    test_idx = rng.choice(m, size=min(m, 1500), replace=False)
    ts, tt = cs[test_idx], ct[test_idx]
    found = []
    done = 0
    while done < iterations:
        b = min(batch, iterations - done)
        done += b
        pick = rng.integers(0, m, size=(b, 3))
        a, c = cs[pick], ct[pick]
        # edge-length check: a rigid motion keeps the triangle's sides
        la = np.linalg.norm(a - np.roll(a, 1, axis=1), axis=2)
        lc = np.linalg.norm(c - np.roll(c, 1, axis=1), axis=2)
        ok = np.all((np.minimum(la, lc) >= 0.9 * np.maximum(la, lc)) &
                    (la > 2 * dist_thr), axis=1)
        if not ok.any():
            continue
        r, t = _kabsch_batch(a[ok], c[ok])
        moved = np.einsum("bij,nj->bni", r, ts) + t[:, None, :]
        score = (np.linalg.norm(moved - tt[None], axis=2) < dist_thr).sum(axis=1)
        top = np.argsort(-score)[:keep]
        found += [(int(score[i]), r[i], t[i]) for i in top]
        found.sort(key=lambda x: -x[0])
        found = found[:keep * 3]
    # full score for the best ones
    out = []
    for _, r, t in found[:keep * 3]:
        n_in = int((np.linalg.norm(cs @ r.T + t - ct, axis=1) < dist_thr).sum())
        out.append((n_in, _to4(r, t)))
    out.sort(key=lambda x: -x[0])
    return out[:keep]


# --------------------------------------------------------------------------------------
# refinement and ranking
# --------------------------------------------------------------------------------------
def _rot_angle(R):
    return math.degrees(math.acos(min(1.0, max(-1.0, (np.trace(R) - 1) / 2))))


def _different(T, others, angle_deg, dist):
    for o in others:
        dR = T[:3, :3] @ o[:3, :3].T
        if _rot_angle(dR) < angle_deg and np.linalg.norm(T[:3, 3] - o[:3, 3]) < dist:
            return False
    return True


def _quick_icp(src, tgt_tree, tgt, tgt_n, T, iters, gate):
    for _ in range(iters):
        P = src @ T[:3, :3].T + T[:3, 3]
        d, j = tgt_tree.query(P, workers=-1)
        m = d < gate
        if m.sum() < 10:
            break
        p, q, n = P[m], tgt[j[m]], tgt_n[j[m]]
        A = np.hstack((np.cross(p, n), n))
        bvec = np.einsum("ij,ij->i", q - p, n)
        x, *_ = np.linalg.lstsq(A, bvec, rcond=None)
        th = float(np.linalg.norm(x[:3]))
        R = np.eye(3)
        if th > 1e-12:
            k = x[:3] / th
            K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
            R = np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K
        dT = _to4(R, x[3:])
        T = dT @ T
        if th < 1e-6 and np.linalg.norm(x[3:]) < 1e-4 * gate:
            break
    return T


def _evaluate(src, src_n, tgt_tree, tgt_n, T, thr):
    """Fraction of Source points that land on the Target (with agreeing normals), and RMS."""
    P = src @ T[:3, :3].T + T[:3, 3]
    N = src_n @ T[:3, :3].T
    d, j = tgt_tree.query(P, workers=-1)
    ok = (d < thr) & (np.einsum("ij,ij->i", N, tgt_n[j]) > 0.5)
    rms = float(np.sqrt(np.mean(d[ok] ** 2))) if ok.any() else float("inf")
    return float(ok.mean()), rms


def global_register(src_pts, src_nrm, tgt_pts, tgt_nrm, target_points=4000, max_points=25000,
                    candidates=5, iterations=100000, progress=None, seed=0):
    """Rigid alignment of Source onto Target without a starting pose.

    Returns (list of candidate dicts best first, info). Each candidate:
    {"T": 4x4 list, "overlap": 0..1, "rms": float}.
    """
    def prog(f, t):
        if progress:
            progress(f, t)

    prog(0.0, "Auto align: downsampling")
    # Detail is set by the smaller mesh (often a fragment of a bigger scan); the bigger one is
    # capped so feature computation stays quick.
    voxel = max(pick_voxel(src_pts, target_points), pick_voxel(tgt_pts, max_points))
    sp, sn = voxel_down(src_pts, src_nrm, voxel)
    tp, tn = voxel_down(tgt_pts, tgt_nrm, voxel)
    if len(sp) < 30 or len(tp) < 30:
        raise ValueError("too few points after downsampling")

    prog(0.15, "Auto align: shape features")
    radius = 5.0 * voxel
    fs = fpfh(sp, sn, radius)
    ft = fpfh(tp, tn, radius)

    prog(0.4, "Auto align: matching features")
    ftree = cKDTree(ft)
    _, j = ftree.query(fs, workers=-1)
    _, i_back = cKDTree(fs).query(ft, workers=-1)
    all_corr = np.stack((np.arange(len(sp)), j), axis=1)
    mutual = all_corr[i_back[j] == np.arange(len(sp))]
    corr = mutual if len(mutual) >= 100 else all_corr

    prog(0.5, "Auto align: RANSAC")
    hyps = ransac(sp, tp, corr, dist_thr=1.5 * voxel, iterations=iterations, seed=seed)
    if not hyps and corr is mutual:
        hyps = ransac(sp, tp, all_corr, dist_thr=1.5 * voxel, iterations=iterations, seed=seed)

    prog(0.75, "Auto align: checking candidates")
    ttree = cKDTree(tp)
    seeds = []
    for _, T in hyps:
        if _different(T, seeds, 10.0, 3 * voxel):
            seeds.append(T)
        if len(seeds) >= 15:
            break
    results = []
    for k, T in enumerate(seeds):
        T = _quick_icp(sp, ttree, tp, tn, T, 30, 4 * voxel)
        T = _quick_icp(sp, ttree, tp, tn, T, 20, 2 * voxel)
        ov, rms = _evaluate(sp, sn, ttree, tn, T, 1.5 * voxel)
        results.append({"T": T, "overlap": ov, "rms": rms})
        prog(0.75 + 0.25 * (k + 1) / max(len(seeds), 1), "Auto align: checking candidates")
    results.sort(key=lambda r: (-round(r["overlap"], 3), r["rms"]))
    final = []
    for r in results:
        if _different(r["T"], [f["T"] for f in final], 5.0, 2 * voxel):
            final.append(r)
        if len(final) >= candidates:
            break
    info = {"voxel": voxel, "source_points": int(len(sp)), "target_points": int(len(tp)),
            "correspondences": int(len(corr)), "hypotheses": int(len(hyps))}
    return [{"T": f["T"].tolist(), "overlap": f["overlap"], "rms": f["rms"]} for f in final], info
