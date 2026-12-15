"""Z-ICP - alignment core (no ZBrush dependency).

Landmark (point pair) registration + trimmed ICP for meshes exported from ZBrush as OBJ.

Only vertex lines of the OBJ are touched: everything else in the file (faces, UVs, polypaint
#MRGB blocks, groups) is copied byte-for-byte, so the result re-imports onto the same SubTool
with identical topology and vertex order.

Coordinate spaces
-----------------
* export space   : coordinates as written in the OBJ file (real-world units).
* internal space : ZBrush's own coordinates, i.e. what the viewport shows and what
                   ``get_transpose()`` / ``query_mesh3d()`` return. All SubTools of a tool share
                   it, so this is where the alignment is solved.

The two are related per SubTool by ``export = s * (sign * internal) + offset`` (uniform scale,
optional axis flips, offset). ``s`` and ``offset`` are measured from the bounding boxes, the axis
flips are detected from the picked points (they must lie on the surface).
"""
from __future__ import annotations

import hashlib
import io
import itertools
import math
import os
import re
import struct
import time

import numpy as np
from scipy.spatial import cKDTree

import global_reg
import merge as merge_mod

DEFAULT_SIGNS = (1.0, -1.0, -1.0)  # ZBrush internal space has Y and Z flipped vs. OBJ export.


class AlignError(Exception):
    """An error that should be shown to the user as-is. ``code`` lets the plugin react."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------------------
# OBJ reading / writing (vertex lines only)
# --------------------------------------------------------------------------------------
class ObjFile:
    """Parses the ``v`` lines of an OBJ and can rewrite the file with new positions."""

    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        if not self.data:
            raise AlignError(f"File is empty: {path}")
        self._parse()

    def _parse(self) -> None:
        data = self.data
        buf = np.frombuffer(data, dtype=np.uint8)
        n = buf.size
        nl = np.flatnonzero(buf == 10)
        starts = np.concatenate((np.zeros(1, dtype=np.int64), nl + 1))
        ends = np.concatenate((nl, np.array([n], dtype=np.int64)))
        ok = starts < n - 1
        starts, ends = starts[ok], ends[ok]
        is_v = (buf[starts] == 118) & ((buf[starts + 1] == 32) | (buf[starts + 1] == 9))
        vidx = np.flatnonzero(is_v)
        if vidx.size == 0:
            raise AlignError(f"No vertices found in {os.path.basename(self.path)}")

        breaks = np.flatnonzero(np.diff(vidx) != 1)
        first = np.concatenate((vidx[:1], vidx[breaks + 1]))
        last = np.concatenate((vidx[breaks], vidx[-1:]))

        self.runs: list[tuple[int, int, int]] = []  # (byte start, byte end, vertex count)
        chunks = []
        ncol = None
        for f_, l_ in zip(first, last):
            a, b = int(starts[f_]), int(ends[l_])
            block = data[a:b]
            if ncol is None:
                ncol = len(data[a:int(ends[f_])].split()) - 1
                if ncol < 3:
                    raise AlignError("Malformed vertex line in OBJ.")
            arr = np.fromstring(block.replace(b"v", b" ").decode("ascii", "replace"),
                                dtype=np.float64, sep=" ")
            count = int(l_ - f_ + 1)
            if arr.size != count * ncol:
                raise AlignError("OBJ vertex lines have inconsistent column counts.")
            chunks.append(arr.reshape(count, ncol))
            self.runs.append((a, b, count))
        full = chunks[0] if len(chunks) == 1 else np.concatenate(chunks, axis=0)
        self.ncol = ncol
        self.verts = np.ascontiguousarray(full[:, :3])
        self.extra = np.ascontiguousarray(full[:, 3:]) if ncol > 3 else None
        a0, b0, _ = self.runs[0]
        self.newline = "\r\n" if b"\r" in data[a0:min(b0, a0 + 4096)] else "\n"

    @property
    def count(self) -> int:
        return int(self.verts.shape[0])

    @property
    def mask(self):
        """True where a vertex is masked, from ZBrush's #MRGB block (MMRRGGBB per vertex;
        MM = ff means unmasked). None when the file has no such block."""
        if not hasattr(self, "_mask"):
            self._mask = None
            hexes = b"".join(line[6:].strip() for line in self.data.split(b"\n")
                             if line.startswith(b"#MRGB "))
            if len(hexes) == self.count * 8:
                try:
                    m = np.frombuffer(bytes.fromhex(hexes.decode("ascii")), dtype=np.uint8)
                    self._mask = m.reshape(-1, 4)[:, 0] < 128
                except ValueError:
                    pass
        return self._mask

    def faces(self):
        """Faces as an (n, 4) int64 array (-1 = no 4th corner), or None if unusable."""
        if hasattr(self, "_faces"):
            return self._faces
        self._faces = None
        rows = re.findall(rb"^f[ \t]+([^\r\n]*)", self.data, re.M)
        if not rows:
            return None
        rows = [re.sub(rb"/\S*", b"", r).split() for r in rows]
        out = np.full((len(rows), 4), -1, dtype=np.int32)
        by_len: dict = {}
        for i, r in enumerate(rows):
            by_len.setdefault(len(r), []).append(i)
        for k, idx in by_len.items():
            if k not in (3, 4):
                continue  # n-gons are skipped (ZBrush exports tris and quads)
            vals = np.array(b" ".join(b" ".join(rows[i]) for i in idx).split(), dtype=np.int64)
            out[np.asarray(idx), :k] = vals.reshape(-1, k) - 1
        out = out[out[:, 2] >= 0]
        if len(out) and out[:, :3].min() >= 0 and out.max() < self.count:
            self._faces = out
        return self._faces

    def write(self, path: str, verts: np.ndarray) -> None:
        if verts.shape != self.verts.shape:
            raise AlignError("Internal error: vertex count changed.")
        full = verts if self.extra is None else np.hstack((verts, self.extra))
        fmt = "v " + " ".join(["%.9g"] * self.ncol)
        tmp = path + ".tmp"
        with open(tmp, "wb") as out:
            pos = 0
            row = 0
            for a, b, count in self.runs:
                out.write(self.data[pos:a])
                bio = io.BytesIO()
                np.savetxt(bio, full[row:row + count], fmt=fmt, newline=self.newline)
                blk = bio.getvalue()
                if blk.endswith(b"\n"):
                    blk = blk[:-1]  # the run's span stops before its final '\n' (keeps any '\r')
                out.write(blk)
                pos = b
                row += count
            out.write(self.data[pos:])
        os.replace(tmp, path)


# --------------------------------------------------------------------------------------
# GoZ binary reading / writing (vertex block only)
# --------------------------------------------------------------------------------------
class GozFile:
    """ZBrush's binary GoZ mesh. Only the float32 vertex block is read and replaced.

    Layout: a 32 byte header starting with ``GoZb``, then chunks of
    ``tag:uint32, size:uint32 (whole chunk), payload``. The vertex chunk (tag 10001) holds
    ``count:uint64`` followed by ``count`` x 3 float32. Everything else is copied untouched.
    """

    VERTS = 10001
    FACES = 20001  # count:uint64, then 4 x uint32 per face (0xffffffff = triangle)
    MASK = 30002  # uint16 per vertex, 65535 = unmasked

    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as f:
            data = f.read()
        self.data = data

        def bad(why):
            return AlignError(f"Unexpected GoZ file layout ({why}).", code="goz_unsupported")

        if data[:4] != b"GoZb":
            raise bad("no GoZb header")
        pos, n, found = 32, len(data), None
        self.mask = None  # True where masked; None when the file carries no mask
        self._faces_at = None
        while pos + 8 <= n:
            tag, size = struct.unpack_from("<II", data, pos)
            if tag == 0:
                break
            if size < 8 or pos + size > n:
                if found:
                    break  # the vertices are safe; ignore whatever follows
                raise bad("broken chunk")
            if tag == self.VERTS and not found:
                count = struct.unpack_from("<Q", data, pos + 8)[0] if size >= 16 else 0
                if count == 0 or size != 16 + count * 12:
                    raise bad("vertex chunk size")
                found = (pos + 16, int(count))
            elif tag == self.FACES and size >= 16:
                fc = struct.unpack_from("<Q", data, pos + 8)[0]
                if size == 16 + fc * 16:
                    self._faces_at = (pos + 16, int(fc))
            elif tag == self.MASK and found and size == 16 + found[1] * 2:
                raw = np.frombuffer(data, dtype="<u2", count=found[1], offset=pos + 16)
                self.mask = raw < 32768
            pos += size
        if not found:
            raise bad("no vertex chunk")
        self.offset, cnt = found
        self.verts = np.frombuffer(data, dtype="<f4", count=cnt * 3,
                                   offset=self.offset).reshape(-1, 3).astype(np.float64)

    @property
    def count(self) -> int:
        return int(self.verts.shape[0])

    def faces(self):
        """Faces as an (n, 4) int64 array, -1 where a triangle has no 4th corner; or None."""
        if self._faces_at is None:
            return None
        at, fc = self._faces_at
        # read as int32 straight from the file data, no copy: 0xFFFFFFFF ("no 4th corner")
        # reads as -1 (a scan has far fewer than 2**31 vertices)
        f = np.frombuffer(self.data, dtype="<i4", count=fc * 4, offset=at).reshape(-1, 4)
        if f[:, :3].min() < 0 or f.max() >= self.count:
            return None
        return f

    def write(self, path: str, verts: np.ndarray) -> None:
        if verts.shape != self.verts.shape:
            raise AlignError("Internal error: vertex count changed.")
        end = self.offset + self.count * 12
        tmp = path + ".tmp"
        with open(tmp, "wb") as out:
            out.write(self.data[:self.offset])
            out.write(np.ascontiguousarray(verts, dtype="<f4").tobytes())
            out.write(self.data[end:])
        os.replace(tmp, path)


def load_mesh(path: str):
    """Opens an exported mesh, whichever of the two formats it is."""
    if not os.path.isfile(path):
        raise AlignError(f"Export file not found: {path}")
    with open(path, "rb") as f:
        magic = f.read(4)
    if magic == b"GoZb":
        return GozFile(path)
    if path.lower().endswith(".goz"):
        raise AlignError("ZBrush did not write a GoZ binary file.", code="goz_unsupported")
    return ObjFile(path)


# The Target does not move between runs, so its parsed mesh and search structures are kept.
_CACHE: dict = {}


def _file_key(path: str):
    st = os.stat(path)
    return (os.path.abspath(path), st.st_mtime_ns, st.st_size)


def _digest(mesh) -> str:
    h = hashlib.blake2b(digest_size=16)
    h.update(np.ascontiguousarray(mesh.verts).tobytes())
    if mesh.mask is not None:
        h.update(np.packbits(mesh.mask).tobytes())
    return h.hexdigest()


def load_target(path: str):
    """Returns (mesh, was_cached). A re-exported file with identical vertices and mask still
    counts as cached, so the search structures built for it are kept."""
    key = _file_key(path)
    if _CACHE.get("key") == key:
        return _CACHE["mesh"], True
    mesh = load_mesh(path)
    digest = _digest(mesh)
    if _CACHE.get("digest") == digest:
        _CACHE.update(key=key)
        return _CACHE["mesh"], True
    _CACHE.clear()
    _CACHE.update(key=key, digest=digest, mesh=mesh, derived={})
    return mesh, False


def _target_derived(name, build):
    d = _CACHE.setdefault("derived", {})
    if name not in d:
        d.clear() if len(d) > 4 else None
        d[name] = build()
    return d[name]


def axis_relation(a: np.ndarray, b: np.ndarray):
    """Per-axis sign linking two exports of the same mesh (b = k * a + c), or None."""
    if a.shape != b.shape:
        return None
    step = max(1, len(a) // 200000)
    a, b = a[::step], b[::step]
    signs = []
    for ax in range(3):
        x, y = a[:, ax], b[:, ax]
        vx = float(np.var(x))
        if vx <= 0:
            signs.append(1.0)
            continue
        k = float(np.mean((x - x.mean()) * (y - y.mean())) / vx)
        res = float(np.sqrt(np.mean((y - (k * (x - x.mean()) + y.mean())) ** 2)))
        if abs(k) < 1e-12 or res > 1e-3 * (float(np.ptp(y)) or 1.0):
            return None
        signs.append(1.0 if k > 0 else -1.0)
    return signs


# --------------------------------------------------------------------------------------
# internal <-> export mapping
# --------------------------------------------------------------------------------------
class Mapping:
    """export = s * (sig * internal) + o"""

    def __init__(self, s: float = 1.0, sig=(1.0, 1.0, 1.0), o=(0.0, 0.0, 0.0)):
        self.s = float(s)
        self.sig = np.asarray(sig, dtype=np.float64)
        self.o = np.asarray(o, dtype=np.float64)

    def to_export(self, p: np.ndarray) -> np.ndarray:
        return self.s * (np.asarray(p, dtype=np.float64) * self.sig) + self.o

    def to_internal(self, p: np.ndarray) -> np.ndarray:
        return (np.asarray(p, dtype=np.float64) - self.o) * (self.sig / self.s)

    def matrix(self) -> np.ndarray:
        m = np.eye(4)
        m[:3, :3] = np.diag(self.s * self.sig)
        m[:3, 3] = self.o
        return m


def calibrate(export_bbox, internal_bbox, sig) -> Mapping:
    """Measures scale/offset between the spaces from the two bounding boxes."""
    if internal_bbox is None:
        return Mapping()
    ib = np.asarray(internal_bbox, dtype=np.float64).reshape(-1)
    if ib.size != 6 or not np.all(np.isfinite(ib)):
        raise AlignError(f"Unexpected bounding box from ZBrush: {internal_bbox!r}")
    imin, imax = np.minimum(ib[:3], ib[3:]), np.maximum(ib[:3], ib[3:])
    emin, emax = np.asarray(export_bbox[0], float), np.asarray(export_bbox[1], float)
    ext_i, ext_e = imax - imin, emax - emin
    if ext_i.max() <= 0 or ext_e.max() <= 0:
        raise AlignError("Mesh has zero size.")
    s = float(ext_e.sum() / ext_i.sum())
    big = ext_i > 1e-3 * ext_i.max()
    ratio = ext_e[big] / ext_i[big] / s
    if np.any(np.abs(ratio - 1.0) > 0.03):
        raise AlignError(
            "The exported mesh does not match the SubTool's bounding box in ZBrush "
            f"(axis ratios {np.round(ext_e / np.maximum(ext_i, 1e-30), 5).tolist()}). "
            "Make sure nothing is hidden or partially masked-out on the SubTool and try again.")
    sig = np.asarray(sig, dtype=np.float64)
    o = (emin + emax) / 2 - s * sig * (imin + imax) / 2
    m = Mapping(s, sig, o)
    m._ebox, m._ibox = (emin, emax), ib
    return m


def _bbox(v: np.ndarray):
    return v.min(axis=0), v.max(axis=0)


def _subsample(v: np.ndarray, n: int, rng) -> np.ndarray:
    if v.shape[0] <= n:
        return v
    return v[rng.choice(v.shape[0], size=n, replace=False)]


def detect_signs(cands, saved, default=DEFAULT_SIGNS):
    """Picks the axis-flip convention under which the picked points lie on the surfaces.

    ``cands`` is a list of (export_verts_tree, export_bbox, internal_bbox, picks_internal, diag).
    Returns (signs, relative_residual, info).
    """
    prior = tuple(saved) if saved is not None else tuple(default)
    scores = {}
    for sig in itertools.product((1.0, -1.0), repeat=3):
        tot, cnt = 0.0, 0
        for tree, ebox, ibox, picks, diag in cands:
            if picks is None or len(picks) == 0:
                continue
            m = calibrate(ebox, ibox, sig)
            d, _ = tree.query(m.to_export(picks))
            tot += float(np.sum(d / diag))
            cnt += len(picks)
        scores[sig] = tot / max(cnt, 1)
    best = min(scores, key=scores.get)
    # Prefer the known convention unless another one is clearly better (symmetric meshes tie).
    if scores[prior] <= max(1.5 * scores[best], 1e-4):
        best = prior
    return best, scores[best], {str(tuple(int(x) for x in k)): round(v, 6) for k, v in scores.items()}


def detect_signs_shared(ebox_a, ibox_a, ebox_b, ibox_b, prior):
    """When two SubTools share one export mapping, the right flips make their offsets agree."""
    sig = list(prior)
    ia, ib = np.asarray(ibox_a, float), np.asarray(ibox_b, float)
    ext = max(np.ptp(np.asarray(ebox_a), axis=0).max(), 1e-30)
    for ax in range(3):
        diff = {}
        for sg in (1.0, -1.0):
            test = list(sig)
            test[ax] = sg
            ma, mb = calibrate(ebox_a, ia, test), calibrate(ebox_b, ib, test)
            diff[sg] = abs(ma.o[ax] - mb.o[ax]) / ext
        good = min(diff, key=diff.get)
        other = -good
        if diff[good] < 1e-3 and diff[other] > 20 * max(diff[good], 1e-5):
            sig[ax] = good
    return tuple(sig)


# --------------------------------------------------------------------------------------
# rigid / similarity math
# --------------------------------------------------------------------------------------
def apply(T: np.ndarray, p: np.ndarray) -> np.ndarray:
    return p @ T[:3, :3].T + T[:3, 3]


def umeyama(src: np.ndarray, dst: np.ndarray, with_scale: bool = False) -> np.ndarray:
    """Least-squares similarity/rigid transform mapping src -> dst (4x4)."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    mu_s, mu_d = src.mean(axis=0), dst.mean(axis=0)
    xs, xd = src - mu_s, dst - mu_d
    cov = xd.T @ xs / len(src)
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    c = 1.0
    if with_scale:
        var = (xs ** 2).sum() / len(src)
        c = float(np.trace(np.diag(D) @ S) / var) if var > 0 else 1.0
    T = np.eye(4)
    T[:3, :3] = c * R
    T[:3, 3] = mu_d - c * R @ mu_s
    return T


def _rodrigues(w: np.ndarray) -> np.ndarray:
    th = float(np.linalg.norm(w))
    if th < 1e-12:
        return np.eye(3)
    k = w / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


class _Normals:
    """Lazily estimated (PCA) normals for the target points that actually get matched."""

    def __init__(self, pts: np.ndarray, tree: cKDTree, k: int = 12):
        self.pts, self.tree, self.k = pts, tree, min(k, len(pts))
        self.n = np.zeros_like(pts)
        self.have = np.zeros(len(pts), dtype=bool)

    def get(self, idx: np.ndarray) -> np.ndarray:
        need = np.unique(idx[~self.have[idx]])
        for i in range(0, len(need), 50000):
            part = need[i:i + 50000]
            _, nb = self.tree.query(self.pts[part], k=self.k, workers=-1)
            q = self.pts[nb]
            q = q - q.mean(axis=1, keepdims=True)
            cov = np.einsum("nki,nkj->nij", q, q)
            _, vec = np.linalg.eigh(cov)
            self.n[part] = vec[:, :, 0]
            self.have[part] = True
        return self.n[idx]


def build_target(tgt: np.ndarray, target_cap: int = 1500000):
    """Search structures for the fixed mesh: (points, kd-tree, lazy normals)."""
    Q = _subsample(tgt, int(target_cap), np.random.default_rng(11))
    tree = cKDTree(Q)
    return Q, tree, _Normals(Q, tree)


TIGHTEN_ITERATIONS = 10


def icp(src, tgt, T0, iterations=60, overlap=0.8, max_dist=0.0, samples=50000,
        point_to_plane=True, target_cap=1500000, progress=None, seed=1, target_struct=None,
        allow_scale=False, max_scale_step=0.01):
    """Trimmed ICP. Returns (T, stats). ``max_dist`` <= 0 disables the distance gate.

    ``target_struct`` is an optional (points, kd-tree, normals) tuple from build_target().
    With ``allow_scale`` a uniform scale is estimated as well (about the matched points'
    centre, at most ``max_scale_step`` per iteration so it cannot run away).
    """
    rng = np.random.default_rng(seed)
    P0 = _subsample(src, int(samples), rng)
    Q, tree, nrm = target_struct or build_target(tgt, target_cap)
    normals = nrm if point_to_plane and len(Q) >= 6 else None
    overlap = float(min(max(overlap, 0.05), 1.0))
    T = np.array(T0, dtype=np.float64)
    scale0 = float(np.cbrt(abs(np.linalg.det(T[:3, :3])))) or 1.0
    diag = float(np.linalg.norm(Q.max(axis=0) - Q.min(axis=0)))

    def match(Tc, gate):
        P = apply(Tc, P0)
        if gate > 0:  # a bounded search is much faster for points far from the Target
            d, j = tree.query(P, k=1, workers=-1, distance_upper_bound=gate)
            mask = np.isfinite(d)
            j = np.where(mask, j, 0)
        else:
            d, j = tree.query(P, k=1, workers=-1)
            mask = np.ones(len(d), bool)
        if mask.sum() >= 10:
            thr = np.quantile(d[mask], overlap)
            mask &= d <= thr
        return P, d, j, mask

    def rms_of(Tc):
        _, d, _, mask = match(Tc, max_dist)
        if mask.sum() < 3:
            return float("nan"), 0.0
        return float(np.sqrt(np.mean(d[mask] ** 2))), float(mask.sum() / len(d) / overlap)

    rms_start, _ = rms_of(T)
    it_done, prev_rms, converged = 0, None, False
    iterations = int(max(1, iterations))
    for it in range(iterations):
        # Start with a relaxed distance gate and tighten it over the first few iterations
        # (at most 10), so that a high iteration limit does not delay convergence.
        f = max(0.0, 1.0 - it / max(1.0, min(TIGHTEN_ITERATIONS, iterations * 0.5)))
        gate = max_dist * (1.0 + 2.0 * f) if max_dist > 0 else 0.0
        P, d, j, mask = match(T, gate)
        if mask.sum() < 10:
            if it == 0:
                raise AlignError(
                    "ICP found no overlap between the meshes within the Max Distance. "
                    "Pre-align with point pairs first, or raise Max Dist %.")
            break
        p, q = P[mask], Q[j[mask]]
        c = p.mean(axis=0)  # solve about the matched points' centre: keeps scale and shift apart
        pc, qc = p - c, q - c
        ds = 0.0
        if normals is not None:
            n = normals.get(j[mask])
            A = np.hstack((np.cross(pc, n), n))
            if allow_scale:
                A = np.hstack((A, np.einsum("ij,ij->i", pc, n)[:, None]))
            b = np.einsum("ij,ij->i", qc - pc, n)
            x, *_ = np.linalg.lstsq(A, b, rcond=None)
            R = _rodrigues(x[:3])
            if allow_scale:
                ds = float(np.clip(x[6], -max_scale_step, max_scale_step))
            dT = np.eye(4)
            dT[:3, :3] = (1.0 + ds) * R
            dT[:3, 3] = x[3:6]
        else:
            dT = umeyama(pc, qc, allow_scale)
            if allow_scale:
                sc = float(np.cbrt(np.linalg.det(dT[:3, :3])))
                sc_c = float(np.clip(sc, 1 - max_scale_step, 1 + max_scale_step))
                dT[:3, :3] *= sc_c / sc
                ds = sc_c - 1.0
        to_c, from_c = np.eye(4), np.eye(4)
        to_c[:3, 3], from_c[:3, 3] = -c, c
        dT = from_c @ dT @ to_c
        T = dT @ T
        it_done = it + 1
        rms = float(np.sqrt(np.mean(d[mask] ** 2)))
        if progress:
            progress(it_done / iterations, f"ICP {it_done}/{iterations}  rms {rms:.5g}")
        Rn = dT[:3, :3] / (1.0 + ds)
        ang = math.acos(min(1.0, max(-1.0, (np.trace(Rn) - 1) / 2)))
        move = float(np.linalg.norm(dT[:3, 3] + (dT[:3, :3] - np.eye(3)) @ np.zeros(3)))
        if f == 0.0 and ang < 1e-6 and move < 1e-7 * diag and abs(ds) < 1e-7:
            converged = True
            break
        if f == 0.0 and prev_rms is not None and abs(prev_rms - rms) < 1e-7 * diag and it > 5:
            converged = True
            break
        prev_rms = rms

    # keep the rotation part exactly orthonormal, times one uniform scale
    U, _, Vt = np.linalg.svd(T[:3, :3])
    scale = float(np.cbrt(abs(np.linalg.det(T[:3, :3])))) if allow_scale else scale0
    T[:3, :3] = scale * (U @ Vt)
    rms_end, inlier = rms_of(T)
    return T, {"iterations": it_done, "converged": converged, "rms_before": rms_start,
               "rms_after": rms_end, "inlier_ratio": inlier, "samples": int(len(P0)),
               "target_points": int(len(Q)), "scale_change": scale / scale0,
               "scaled": bool(allow_scale)}


# --------------------------------------------------------------------------------------
# auto align (global registration)
# --------------------------------------------------------------------------------------
def _normals(mesh, verts_internal):
    faces = mesh.faces() if hasattr(mesh, "faces") else None
    if faces is not None:
        return global_reg.vertex_normals(verts_internal, faces)
    return None


def _auto_align(src, tgt, Vs, Mt, s_mask, t_mask, prog):
    """Rigid pose of the Source on the Target with no picks. Returns (T, info for the result)."""
    prog(0.2, "Auto align: preparing")
    t_key = ("auto_target", round(Mt.s, 12), tuple(Mt.sig), tuple(np.round(Mt.o, 9)),
             t_mask is not None)

    def target_cloud():
        Vt = Mt.to_internal(tgt.verts)
        n = _normals(tgt, Vt)
        keep = slice(None) if t_mask is None else ~t_mask
        Vt = Vt[keep]
        n = global_reg.pca_normals(Vt) if n is None else n[keep]
        return Vt, n

    Vt, tn = _target_derived(t_key, target_cloud)
    sn = _normals(src, Vs)
    keep = slice(None) if s_mask is None else ~s_mask
    sp = Vs[keep]
    sn = global_reg.pca_normals(sp) if sn is None else sn[keep]
    try:
        cands, info = global_reg.global_register(
            sp, sn, Vt, tn, progress=lambda f, t: prog(0.2 + 0.13 * f, t))
    except ValueError as e:
        raise AlignError(f"Auto Align could not run: {e}.")
    if not cands or cands[0]["overlap"] < 0.25:
        best = cands[0]["overlap"] if cands else 0.0
        raise AlignError(
            "Auto Align found no reliable match "
            f"(best: {best * 100:.0f}% of the Source lies on the Target).\n"
            "Check that both scans are at the same scale and overlap well, mask away parts "
            "that differ, or use point pairs.")
    info["candidates"] = cands
    info["index"] = 0
    return np.asarray(cands[0]["T"]), info


# --------------------------------------------------------------------------------------
# the whole job
# --------------------------------------------------------------------------------------
def run_merge(job: dict, progress=None) -> dict:
    """Merges several SubTools into one mesh, written in the host SubTool's export space."""
    t_start = time.time()

    def prog(frac, text):
        if progress:
            progress(float(frac), text)

    items = job.get("items") or []
    if not items:
        raise AlignError("Nothing to merge.")
    rel = np.asarray(job.get("sign_rel") or [1, 1, 1], dtype=np.float64)
    signs = tuple(float(x) * float(r) for x, r in zip(job.get("signs") or DEFAULT_SIGNS, rel))
    host = int(job.get("host_index", 0))
    clouds, mappings, masked = [], [], 0
    for k, it in enumerate(items):
        prog(0.02 + 0.1 * k / len(items), f"Merge: reading mesh {k + 1} of {len(items)}")
        mesh = load_mesh(it["file"])
        want = it.get("points")
        if want and int(want) != mesh.count:
            raise AlignError(f"Merge item {k + 1}: ZBrush reports {int(want)} points but the "
                             f"export has {mesh.count}. Show all of it and try again.")
        M = calibrate(_bbox(mesh.verts), it["bbox"], signs) if it.get("bbox") else Mapping()
        V = M.to_internal(mesh.verts)
        n = _normals(mesh, V)
        if n is None:
            n = global_reg.pca_normals(V)
        elif np.prod(M.sig) < 0:  # a mirroring mapping turns the face winding inside out
            n = -n
        keep = np.ones(len(V), bool)
        if job.get("ignore_masked") and getattr(mesh, "mask", None) is not None:
            keep = ~mesh.mask
            masked += int(mesh.mask.sum())
        clouds.append({"points": V[keep], "normals": n[keep], "fill": bool(it.get("fill"))})
        mappings.append(M)
    try:
        V, F, info = merge_mod.merge(
            clouds, depth=int(job.get("depth", 10)), trim_pct=float(job.get("trim_pct", 0.0)),
            fill_priority=bool(job.get("fill_priority", True)),
            progress=lambda f, t: prog(0.12 + 0.8 * f, t))
    except merge_mod.MergeError as e:
        raise AlignError(str(e))
    prog(0.93, "Merge: writing mesh")
    Mh = mappings[host]
    flip = bool(np.prod(Mh.sig) < 0)
    E = Mh.to_export(V)
    out = job["output_obj"]
    host_mesh = load_mesh(items[host]["file"])
    if isinstance(host_mesh, GozFile):
        # same format as the exports, so ZBrush maps it back exactly like them
        out = os.path.splitext(out)[0] + ".GoZ"
        merge_mod.write_goz(out, host_mesh.data, E, F, flip=flip)
        # plus a plain OBJ for use elsewhere (OBJ axis convention)
        merge_mod.write_obj(os.path.splitext(out)[0] + ".obj", E * rel, F,
                            flip=flip != bool(np.prod(rel) < 0))
    else:
        merge_mod.write_obj(out, E, F, flip=flip)
    info["masked_points_left_out"] = masked
    return {
        "mode": "merge", "output_obj": out, "merge": info,
        "expected_bbox": np.concatenate((V.min(axis=0), V.max(axis=0))).tolist(),
        "unit_scale": Mh.s, "seconds": round(time.time() - t_start, 2),
    }


OUT_OF_MEMORY = ("Out of memory: these scans are too large for the free memory on this PC. "
                 "Close other programs (or restart ZBrush) and try again, or use a lower "
                 "subdivision level or a decimated copy of the larger scan.")


def _run_pick(src, tgt, Vs, Vt, signs, sign_source, prog, t_start, timing=None,
              work_dir=None) -> dict:
    """Opens the 3D window to pick point pairs; returns them in ZBrush's internal space."""
    import picker  # noqa: E402  (same folder; only needed here)
    prog(0.3, "Pick point pairs in the 3D window, then close it")
    timing = dict(timing or {})
    t0 = time.time()
    try:
        ns, nt = _normals(src, Vs), _normals(tgt, Vt)
        timing["normals"] = round(time.time() - t0, 2)
        sf = src.faces() if hasattr(src, "faces") else None
        tf = tgt.faces() if hasattr(tgt, "faces") else None
        sp, tp, note = picker.pick_pairs(Vs, ns, Vt, nt, view_signs=DEFAULT_SIGNS,
                                         src_faces=sf, tgt_faces=tf, work_dir=work_dir)
        if picker.LAST_OPENED:
            timing["window_open"] = round(picker.LAST_OPENED - t0, 2)
    except picker.PickError as e:
        raise AlignError(str(e))
    return {"mode": "pick", "source_points": sp, "target_points": tp, "note": note,
            "timing": timing,
            "signs": list(signs), "sign_source": sign_source,
            "seconds": round(time.time() - t_start, 2)}


def run_undo(job: dict, progress=None) -> dict:
    """Restore Source without a backup file: moves the Source back by the inverse of the
    alignment's own transform (``transform_internal`` of that run). Only the Source is read."""
    t_start = time.time()
    if progress:
        progress(0.1, "Reading source mesh")
    src = load_mesh(job["source_obj"])
    want = job.get("source_point_count")
    if want and int(want) != src.count:
        raise AlignError(
            f"Source: ZBrush reports {int(want)} points but the export has {src.count}. "
            "Part of the SubTool is probably hidden - show everything and try again.")
    rel = np.ones(3)
    if isinstance(src, GozFile):
        rel = np.asarray(job.get("sign_rel") or [1, 1, 1], dtype=np.float64)
    signs = tuple(float(x) * float(r) for x, r in zip(job.get("signs") or DEFAULT_SIGNS, rel))
    Ms = calibrate(_bbox(src.verts), job.get("source_bbox"), signs)
    T = np.linalg.inv(np.asarray(job["transform_internal"], dtype=np.float64))
    if progress:
        progress(0.6, "Writing restored mesh")
    Vn = apply(T, Ms.to_internal(src.verts))
    src.write(job["output_obj"], Ms.to_export(Vn))
    if progress:
        progress(1.0, "Done")
    return {"mode": "undo", "output_obj": job["output_obj"], "transform_internal": T.tolist(),
            "expected_bbox": np.concatenate((Vn.min(axis=0), Vn.max(axis=0))).tolist(),
            "source_points_count": src.count, "seconds": round(time.time() - t_start, 2)}


def run_alignment(job: dict, progress=None) -> dict:
    if job.get("mode") == "merge":
        return run_merge(job, progress)
    if job.get("mode") == "undo":
        return run_undo(job, progress)
    t_start = time.time()

    def prog(frac, text):
        if progress:
            progress(float(frac), text)

    mode = job.get("mode", "points_icp")
    if mode not in ("points", "icp", "points_icp", "auto", "pick"):
        raise AlignError(f"Unknown mode {mode!r}")
    use_points = mode in ("points", "points_icp")
    use_icp = mode not in ("points", "pick")
    rng = np.random.default_rng(7)

    timing = {}
    t0 = time.time()
    prog(0.02, "Reading source mesh")
    src = load_mesh(job["source_obj"])
    timing["read_source"] = round(time.time() - t0, 2)
    t0 = time.time()
    prog(0.12, "Reading target mesh")
    tgt, tgt_cached = load_target(job["target_obj"])
    timing["read_target"] = round(time.time() - t0, 2)
    if isinstance(src, GozFile) != isinstance(tgt, GozFile):
        raise AlignError("Source and Target were exported in different formats.")

    # ``signs`` in the job and in the result use the OBJ convention; ``rel`` converts them to
    # the convention of the files actually used (GoZ may flip axes differently).
    alt = None
    rel = np.ones(3)
    if isinstance(src, GozFile):
        rel = np.asarray(job.get("sign_rel") or [1, 1, 1], dtype=np.float64)
        if job.get("source_alt"):  # first GoZ run: measure the relation against an OBJ export
            alt = ObjFile(job["source_alt"])
            measured = axis_relation(alt.verts, src.verts)
            if measured is None:
                raise AlignError("GoZ and OBJ exports of the Source do not match.",
                                 code="goz_unsupported")
            rel = np.asarray(measured)
    for name, obj, key in (("Source", src, "source_point_count"), ("Target", tgt, "target_point_count")):
        want = job.get(key)
        if want and int(want) != obj.count:
            raise AlignError(
                f"{name}: ZBrush reports {int(want)} points but the export has {obj.count}. "
                "Part of the SubTool is probably hidden - show everything (Ctrl+Shift+click on "
                "empty canvas) and run again.")

    sp = np.asarray(job.get("source_points") or [], dtype=np.float64).reshape(-1, 3)
    tp = np.asarray(job.get("target_points") or [], dtype=np.float64).reshape(-1, 3)
    if use_points:
        if len(sp) != len(tp):
            raise AlignError(f"Point pairs don't match up: {len(sp)} source vs {len(tp)} target.")
        if len(sp) < 3:
            raise AlignError("At least 3 point pairs are needed.")

    s_ebox, t_ebox = _bbox(src.verts), _bbox(tgt.verts)
    s_ibox, t_ibox = job.get("source_bbox"), job.get("target_bbox")
    have_internal = s_ibox is not None and t_ibox is not None
    saved = job.get("signs")
    signs = tuple(float(x) * float(r) for x, r in zip(saved or DEFAULT_SIGNS, rel))
    sign_info, pick_residual, sign_source = None, None, "saved" if saved else "default"
    shared = bool(job.get("shared_mapping"))

    if have_internal:
        calibrate(s_ebox, s_ibox, signs)  # validates the bounding boxes early
        calibrate(t_ebox, t_ibox, signs)
        if shared:
            new = detect_signs_shared(s_ebox, s_ibox, t_ebox, t_ibox, signs)
            if new != signs:
                signs, sign_source = new, "export-offsets"
        if len(sp) or len(tp):
            prog(0.2, "Calibrating coordinates")
            s_diag = float(np.linalg.norm(s_ebox[1] - s_ebox[0]))
            t_diag = float(np.linalg.norm(t_ebox[1] - t_ebox[0]))
            t_tree = _target_derived(
                "sign_tree", lambda: cKDTree(_subsample(tgt.verts, 300000,
                                                        np.random.default_rng(5))))
            cands = [(cKDTree(_subsample(src.verts, 300000, rng)), s_ebox, s_ibox, sp, s_diag),
                     (t_tree, t_ebox, t_ibox, tp, t_diag)]
            new, pick_residual, sign_info = detect_signs(cands, signs)
            if new != signs:
                signs, sign_source = new, "picked-points"
            elif len(sp) + len(tp) >= 3:
                sign_source = "picked-points"
            if use_points and pick_residual > 0.05:
                raise AlignError(
                    "The picked points do not lie on the mesh surfaces (coordinate calibration "
                    f"failed, residual {pick_residual:.3f} of the mesh size). Re-pick the points "
                    "with the action line starting ON the surface. If it keeps happening, press "
                    "Self Test and check work/selftest.txt.")
        Ms, Mt = calibrate(s_ebox, s_ibox, signs), calibrate(t_ebox, t_ibox, signs)
        if shared:  # one mapping for both keeps the result independent of the flip convention
            Ms = Mt  # the Target's: it does not move, so its cached structures stay valid
    else:
        Ms, Mt = Mapping(), Mapping()

    Vs = Ms.to_internal(src.verts)
    if mode == "pick":
        # the window's hand-over file goes next to the exports (the data folder), not to the
        # system TEMP folder, which is usually on a small C: drive
        return _run_pick(src, tgt, Vs, Mt.to_internal(tgt.verts), signs, sign_source, prog,
                         t_start, timing, work_dir=os.path.dirname(os.path.abspath(job["source_obj"])))
    T = np.eye(4)
    result: dict = {"mode": mode}

    if use_points:
        prog(0.3, "Solving point pairs")
        T = umeyama(sp, tp, bool(job.get("allow_scale")))
        err = np.linalg.norm(apply(T, sp) - tp, axis=1)
        result["landmarks"] = {
            "pairs": int(len(sp)),
            "rms": float(np.sqrt(np.mean(err ** 2))),
            "max": float(err.max()),
            "per_pair": [float(e) for e in err],
            "scale": float(np.cbrt(abs(np.linalg.det(T[:3, :3])))),
            # what the pairs say about size even when scaling is off (for a hint)
            "scale_estimate": float(np.cbrt(abs(np.linalg.det(umeyama(sp, tp, True)[:3, :3])))),
        }

    if use_icp:
        p = job.get("icp") or {}
        t0 = time.time()
        # Masked areas are left out of ICP on both meshes (the whole Source still moves).
        s_mask = t_mask = None
        if job.get("ignore_masked"):
            s_mask = src.mask if src.mask is not None and src.mask.any() else None
            t_mask = tgt.mask if tgt.mask is not None and tgt.mask.any() else None
            result["masked"] = {
                "source": int(s_mask.sum()) if s_mask is not None else 0,
                "target": int(t_mask.sum()) if t_mask is not None else 0,
                "source_has_mask_data": src.mask is not None,
                "target_has_mask_data": tgt.mask is not None,
            }
            for name, m, total in (("Source", s_mask, src.count), ("Target", t_mask, tgt.count)):
                if m is not None and total - int(m.sum()) < 100:
                    raise AlignError(f"Almost all of the {name} is masked, nothing is left for "
                                     "ICP. Clear or invert the mask, or turn off Ignore Masked.")
        Vs_icp = Vs if s_mask is None else Vs[~s_mask]
        if mode == "icp" and job.get("init_transform") is not None:
            T = np.asarray(job["init_transform"], dtype=np.float64)
        if mode == "auto":
            t1 = time.time()
            T, result["auto"] = _auto_align(src, tgt, Vs, Mt, s_mask, t_mask, prog)
            timing["auto_align"] = round(time.time() - t1, 2)
        prog(0.33, "Target search structure" + (" (reused)" if tgt_cached else ""))
        m_key = ("icp", round(Mt.s, 12), tuple(Mt.sig), tuple(np.round(Mt.o, 9)),
                 t_mask is not None)
        struct_ = _target_derived(m_key, lambda: build_target(
            Mt.to_internal(tgt.verts if t_mask is None else tgt.verts[~t_mask])))
        timing["target_struct"] = round(time.time() - t0, 2)
        t0 = time.time()
        Q = struct_[0]
        t_diag_i = float(np.linalg.norm(Q.max(axis=0) - Q.min(axis=0)))
        max_dist = float(p.get("max_dist_pct", 3.0)) / 100.0 * t_diag_i
        T, stats = icp(Vs_icp, None, T, target_struct=struct_,
                       iterations=int(p.get("iterations", 60)),
                       overlap=float(p.get("overlap", 0.8)),
                       max_dist=max_dist,
                       samples=int(p.get("samples", 50000)),
                       point_to_plane=bool(p.get("point_to_plane", True)),
                       allow_scale=bool(job.get("allow_scale")),
                       progress=lambda f, t: prog(0.35 + 0.45 * f, t))
        stats["max_dist"] = max_dist
        result["icp"] = stats
        timing["icp"] = round(time.time() - t0, 2)

    prog(0.82, "Writing aligned mesh")
    Vn = apply(T, Vs)
    out = job["output_obj"]
    t0 = time.time()
    src.write(out, Ms.to_export(Vn))
    obj_signs = tuple(float(x) * float(r) for x, r in zip(signs, rel))
    if alt is not None and job.get("output_alt"):  # same result as OBJ, as a safety net
        M_alt = calibrate(_bbox(alt.verts), s_ibox, obj_signs) if have_internal else Mapping()
        alt.write(job["output_alt"], M_alt.to_export(Vn))
    timing["write"] = round(time.time() - t0, 2)

    A = Ms.matrix()
    unit = Ms.s  # internal units -> export (real-world) units
    for key in ("landmarks", "icp"):
        if key in result:
            result[key]["unit_scale"] = unit
    result.update({
        "output_obj": out,
        "transform_internal": T.tolist(),
        "transform_export": (A @ T @ np.linalg.inv(A)).tolist(),
        "expected_bbox": np.concatenate((Vn.min(axis=0), Vn.max(axis=0))).tolist(),
        "signs": [int(x) for x in obj_signs],
        "sign_rel": [int(x) for x in rel],
        "format": "goz" if isinstance(src, GozFile) else "obj",
        "target_cached": bool(tgt_cached),
        "timing": timing,
        "sign_source": sign_source,
        "sign_scores": sign_info,
        "pick_residual": pick_residual,
        "source_points_count": src.count,
        "target_points_count": tgt.count,
        "unit_scale": unit,
        "seconds": round(time.time() - t_start, 2),
    })
    prog(1.0, "Done")
    return result
