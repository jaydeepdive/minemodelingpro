"""What would actually be mined, as opposed to what is in the ground.

Jordan: "is it possible for us to visualize what would actually be mined in a
mining scenario (in this case an underground mining scenario, but sometimes open
pit in other models)".

A resource is rock above a cut-off. A mine is a set of shapes a machine can
physically extract: stopes that are big enough to drill and blast and that carry
the waste trapped inside them, or a pit whose walls stand up. The difference is
usually large and always in the same direction — a mining shape holds LESS metal
at a LOWER grade than the resource it is cut from, because it takes dilution it
cannot avoid and leaves ore it cannot reach.

Two deliberate limits, because the alternative is a number that looks like an
engineering study and is not one:

- **The pit here is not an optimised pit.** A Lerchs-Grossmann shell maximises
  value against metal prices, mining and processing costs, recoveries and
  haulage. MMP knows none of those. What this computes is the SMALLEST pit at a
  given wall angle that contains the ore above a cut-off — a geometric lower
  bound on the excavation, which is a real and checkable quantity, and it is
  reported as that and never as a pit design.
- **Stopes here are contiguous volumes of mineable size, not a stope layout.**
  No one has chosen a mining method, a level spacing, a pillar or an access. What
  this answers is "how much of this deposit sits in pieces big enough to mine at
  all", which is the question a reader asking about a mining scenario is usually
  asking first, and the one that separates a deposit from a scatter of intercepts.
"""
import numpy as np

# A stope has to be big enough to drill, blast and muck. These are deliberately
# permissive — the point is to exclude a scatter of isolated blocks, not to
# impose someone's mine design.
MIN_STOPE_M3 = 750.0        # about 2,000 t of rock
MIN_STOPE_SPAN_M = 10.0     # in each of its two longest directions
PIT_SLOPE_DEG = 50.0        # overall wall angle; rock-dependent, stated not assumed


def _grid(ijk, shape=None):
    """A dense boolean lattice from sparse block indices."""
    ijk = np.asarray(ijk, np.int64)
    if shape is None:
        shape = tuple(ijk.max(0) + 1)
    return shape


# A dense lattice over a whole property is the thing that kills the modeller.
# 600 x 300 x 200 cells is 36 million, and the first version of this allocated six
# dense arrays over it — 540 MB on a box with 1,048 MB, on top of a build already
# peaking near 880 MB. The kernel stops it without a message, which from the
# project page is indistinguishable from "the model will not load". Only the three
# arrays connected-component labelling genuinely needs are dense now; everything
# else is computed on the sparse block list.
# 40 million was too permissive and let the worst case through. sudbury-area-wm
# spans 63 x 53 km, and at a 5 m block its lattice is about 32 million cells --
# UNDER the old cap, and still fatal: a bool lattice is only 32 MB, but
# binary_fill_holes and label each want their own typed copy, and something on
# the way out asks for a (31,979,772, 2) float64, which is 488 MB on its own.
# The cell count was never the cost; the number of arrays of that many cells is.
#
# 8 million keeps the labelling pipeline inside a few hundred megabytes, which
# is what a 1 GB modeller can actually spend. A lattice past it declines, and
# declining is right: a body needing 8 million cells at its own block size is a
# regional compilation rather than a mine plan, and a stope outline over 63 km
# of basin would be a drawing, not a mining scenario.
LATTICE_MAX_CELLS = 8_000_000


def lattice_ok(dims):
    """Is a dense lattice of this shape something the modeller can hold?

    Every dense step here allocates ONE ARRAY PER CELL and several of them at
    once, so the cell count is only the unit of cost; the multiplier is how many
    copies the pipeline wants. 32 million cells is a 32 MB bool lattice and a
    976 MB (cells, 4) float64 on the way out of the same function.

    `stopes` has asked this since the OOM that took the modeller out; `pit_shell`
    and `ground_from_collars` did NOT, and that is how sudbury-area-wm -- 230
    collars over 63 x 53 km at a 5 m block -- reached a 32 million cell lattice
    and killed the whole nightly build with a SIGKILL that no try/except can see.
    A dense lattice is now asked for in one place, and all three ask.
    """
    try:
        a, b, c = (int(v) for v in dims)
    except (TypeError, ValueError):
        return False
    return a > 0 and b > 0 and c > 0 and (a * b * c) <= LATTICE_MAX_CELLS


def stopes(ijk, grade, block, cutoff, min_m3=MIN_STOPE_M3,
           min_span_m=MIN_STOPE_SPAN_M, dilute=True):
    """Contiguous volumes of ore big enough to be mined, with their own dilution.

    Returns ``(label_per_block, stats)``. ``label_per_block`` is 0 where the block
    is in no stope and 1..n for the stope it belongs to; ``stats`` carries, per
    stope, its block counts, volume, dilution and mean grade.

    `dilute` fills holes: a below-cut-off block completely enclosed by one stope is
    mined whether anyone wants it or not, so it is carried, and it is what makes
    the stope grade lower than the resource grade it came from. That is the whole
    point of the exercise and must not be optimised away.
    """
    from scipy import ndimage
    ijk = np.asarray(ijk, np.int64)
    g = np.asarray(grade, float)
    bx, by, bz = [float(v) for v in block]
    vol = bx * by * bz
    if not len(ijk):
        return np.zeros(0, np.int32), []
    dims = tuple(int(v) for v in (ijk.max(0) + 1))
    if not lattice_ok(dims):
        # a lattice this size cannot be labelled inside the modeller's memory, and
        # being killed is worse than declining
        return np.zeros(len(ijk), np.int32), []
    I, J, K = ijk[:, 0], ijk[:, 1], ijk[:, 2]
    sel = np.isfinite(g) & (g >= float(cutoff))
    ore = np.zeros(dims, bool)
    ore[I[sel], J[sel], K[sel]] = True

    body = ndimage.binary_fill_holes(ore) if dilute else ore
    lab, n = ndimage.label(body, structure=np.ones((3, 3, 3), bool))
    del body
    if not n:
        return np.zeros(len(ijk), np.int32), []

    # from here on everything is per BLOCK, not per cell
    per = lab[I, J, K].astype(np.int64)
    del lab
    cnt = np.bincount(per, minlength=n + 1)
    # a stope's extent, from the blocks in it rather than from a dense slice
    big = np.full(n + 1, -1 << 30, np.int64); sml = np.full(n + 1, 1 << 30, np.int64)
    spans = []
    for ax, step in ((I, bx), (J, by), (K, bz)):
        hi = big.copy(); lo = sml.copy()
        np.maximum.at(hi, per, ax); np.minimum.at(lo, per, ax)
        spans.append((hi - lo + 1) * step)
    S = np.vstack(spans)                       # 3 x (n+1), metres
    gg = np.where(np.isfinite(g), g, 0.0)
    gsum = np.bincount(per, weights=gg, minlength=n + 1)
    osum = np.bincount(per, weights=np.where(sel, gg, 0.0), minlength=n + 1)
    ocnt = np.bincount(per, weights=sel.astype(float), minlength=n + 1)

    keep = np.zeros(n + 1, bool)
    for li in range(1, n + 1):
        if cnt[li] * vol < float(min_m3):
            continue
        sp = np.sort(S[:, li])[::-1]
        if sp[1] < float(min_span_m):          # long in one direction only
            continue
        keep[li] = True
    remap = np.zeros(n + 1, np.int32)
    remap[keep] = np.arange(1, int(keep.sum()) + 1, dtype=np.int32)
    out = []
    for li in np.flatnonzero(keep):
        c = int(cnt[li])
        out.append({"id": int(remap[li]), "blocks": c,
                    "ore_blocks": int(ocnt[li]),
                    "volume_m3": round(c * vol, 1),
                    "dilution": round(1.0 - ocnt[li] / c, 4) if c else 0.0,
                    "grade": round(float(gsum[li] / c), 4) if c else None,
                    "ore_grade": (round(float(osum[li] / ocnt[li]), 4)
                                  if ocnt[li] else None)})
    return remap[per].astype(np.int32), out


def _cone_dilate(D, bx, by, t, passes=2):
    """Max-plus dilation of `D` by a cone of slope `t`, in O(cells).

    The obvious way to do this is `grey_dilation` with a cone footprint, and it is
    what the first version did — but the footprint is the pit's own radius, so the
    cost is cells x footprint and it grows with the square of depth over block
    size: 8 seconds on a 300x200x80 lattice at 5 m blocks, and far worse on a deep
    pit. A cone is a distance, so it propagates instead: two raster passes, and
    within each row the one-dimensional max-plus scan is exact because
    max over k<=j of (P[k] - s(j-k)) is a running maximum of P[k] + s*k.

    Chamfer 3x3 steps overestimate a diagonal slightly; the cone-volume check in
    the tests holds it to the closed form."""
    P = np.array(D, float, copy=True)
    ni, nj = P.shape
    jx = np.arange(nj) * (t * by)
    hyp = float(np.hypot(bx, by)) * t
    dx, dy = bx * t, by * t

    def scan_row(row):
        f = np.maximum.accumulate(row + jx) - jx
        rj = jx[::-1]
        b = np.maximum.accumulate((row + rj)[::-1])[::-1] - rj
        return np.maximum(f, b)

    def from_neighbour(cur, nb):
        out = np.maximum(cur, nb - dx)
        out[1:] = np.maximum(out[1:], nb[:-1] - hyp)
        out[:-1] = np.maximum(out[:-1], nb[1:] - hyp)
        return out

    for _ in range(max(1, passes)):
        for i in range(ni):
            if i:
                P[i] = from_neighbour(P[i], P[i - 1])
            P[i] = scan_row(P[i])
        for i in range(ni - 2, -1, -1):
            P[i] = scan_row(from_neighbour(P[i], P[i + 1]))
    return P


def pit_shell(ijk, grade, block, origin, cutoff, surface_z,
              slope_deg=PIT_SLOPE_DEG):
    """The smallest pit at this wall angle that contains the ore above `cutoff`.

    Not an optimised pit — see this module's docstring. `surface_z` is the ground
    elevation per block column, as an (ni, nj) array or a callable (x, y) -> z;
    columns with no ground known take no part, because a pit with no surface to
    start from is not a pit.

    Returns ``(inside_per_block, stats)`` where `inside_per_block` is a boolean
    aligned to `ijk`, and `stats` carries the excavated volume, the ore inside it
    and the strip ratio. The waste is computed GEOMETRICALLY, from the excavation
    the wall angle forces, because the block model only covers the mineralised
    envelope and counting only the blocks it happens to contain would report a
    strip ratio of nearly zero on every deposit.
    """
    from scipy import ndimage
    ijk = np.asarray(ijk, np.int64)
    g = np.asarray(grade, float)
    bx, by, bz = [float(v) for v in block]
    ox, oy, oz = [float(v) for v in origin]
    if not len(ijk):
        return np.zeros(0, bool), {}
    dims = tuple(int(v) for v in (ijk.max(0) + 1))
    if not lattice_ok(dims):
        # a pit over a lattice this size is not a mine plan: sudbury-area-wm
        # would need a nested pass over 135 million columns to find its ground
        # before allocating anything. Declining is the answer, and before this
        # test existed there was no answer at all -- the process was killed.
        return np.zeros(len(ijk), bool), {}
    ni, nj, nk = dims
    I, J, K = ijk[:, 0], ijk[:, 1], ijk[:, 2]

    # ground elevation over the BLOCK lattice
    if callable(surface_z):
        xs = ox + (np.arange(ni) + 0.5) * bx
        ys = oy + (np.arange(nj) + 0.5) * by
        Z = np.full((ni, nj), np.nan)
        for a in range(ni):
            for b in range(nj):
                v = surface_z(xs[a], ys[b])
                if v is not None and np.isfinite(v):
                    Z[a, b] = v
    else:
        Z = np.asarray(surface_z, float)
        if Z.shape != (ni, nj):
            return np.zeros(len(ijk), bool), {}
    if not np.isfinite(Z).any():
        return np.zeros(len(ijk), bool), {}

    sel = np.isfinite(g) & (g >= float(cutoff))
    zc = oz + (K + 0.5) * bz
    depth = Z[I, J] - zc                       # positive below ground
    ok = sel & np.isfinite(depth) & (depth > 0)
    if not ok.any():
        return np.zeros(len(ijk), bool), {}

    # THE PIT IS WIDER THAN THE DEPOSIT, and that is the whole cost of it.
    #
    # A 50 m deep pit with 45-degree walls reaches 50 m further out than its
    # deepest ore in every direction, which on a block lattice sized to the
    # mineralised envelope is well outside the lattice. Computing the shell only
    # where there are blocks truncates the cone at the orebody's own edge and
    # reports a fraction of the rock that has to move — the strip ratio comes
    # out near zero on every deposit, which is exactly the flattering kind of
    # wrong this module exists to avoid. So the shell is built on a padded grid.
    t = np.tan(np.radians(float(slope_deg)))
    maxd = float(depth[ok].max())
    reach = maxd / max(t, 1e-6)
    ri = max(1, min(int(np.ceil(reach / bx)) + 1, 400))
    rj = max(1, min(int(np.ceil(reach / by)) + 1, 400))
    D = np.full((ni + 2 * ri, nj + 2 * rj), -np.inf)
    np.maximum.at(D, (I[ok] + ri, J[ok] + rj), depth[ok])
    # ground outside the lattice is taken from its edge: the DEM beyond the
    # drilling is not known here, and replicating the margin is the assumption
    # that changes the answer least
    Zp = np.pad(Z, ((ri, ri), (rj, rj)), mode="edge")

    P = _cone_dilate(D, bx, by, t)
    P = np.where(np.isfinite(P) & (P > 0), P, 0.0)         # no pit where no ore
    inside = np.isfinite(depth) & (depth > 0) & (depth <= P[I + ri, J + rj])

    cell_area = bx * by
    excavated = float(P[np.isfinite(Zp)].sum() * cell_area)
    ore_blocks = int((inside & sel).sum())
    ore_vol = ore_blocks * bx * by * bz
    waste = max(0.0, excavated - ore_vol)
    gv = g[inside & sel]
    return inside, {
        "slope_deg": float(slope_deg),
        "cutoff": float(cutoff),
        "max_depth_m": round(float(P.max()), 1),
        "excavated_m3": round(excavated),
        "ore_m3": round(ore_vol),
        "waste_m3": round(waste),
        "strip_ratio": round(waste / ore_vol, 2) if ore_vol > 0 else None,
        "ore_blocks": ore_blocks,
        "grade": round(float(gv.mean()), 4) if gv.size else None,
        "note": ("the smallest pit at this wall angle that contains the ore above "
                 "this cut-off — a geometric lower bound on the excavation, not an "
                 "optimised pit design"),
    }


def ground_from_collars(holes, origin, block, dims, k=4, power=2.0):
    """Ground elevation over a block lattice, from the collars around each column.

    The same inverse-distance over the nearest few collars that
    `targets.surface_from_collars` does one point at a time, done for the whole
    lattice at once: a pit needs a ground surface at every column it touches, and
    a quarter of a million scalar calls is not the way to get one.

    Returns an (ni, nj) array, NaN where no collar is near enough to answer, or
    None when the lattice is too large to hold one (see `lattice_ok`).
    """
    if not lattice_ok(dims):
        return None
    xy, z = [], []
    for h in holes or []:
        try:
            xy.append([float(h["x"]), float(h["y"])]); z.append(float(h["z"]))
        except (KeyError, TypeError, ValueError):
            continue
    ni, nj = int(dims[0]), int(dims[1])
    if len(xy) < 1:
        return np.full((ni, nj), np.nan)
    from scipy.spatial import cKDTree
    XY = np.asarray(xy, float); Z = np.asarray(z, float)
    bx, by = float(block[0]), float(block[1])
    ox, oy = float(origin[0]), float(origin[1])
    xs = ox + (np.arange(ni) + 0.5) * bx
    ys = oy + (np.arange(nj) + 0.5) * by
    GX, GY = np.meshgrid(xs, ys, indexing="ij")
    pts = np.column_stack([GX.ravel(), GY.ravel()])
    kk = int(min(max(1, k), len(Z)))
    d, i = cKDTree(XY).query(pts, k=kk)
    if kk == 1:
        d = d[:, None]; i = i[:, None]
    # beyond this the collars say nothing about the ground, and a pit floated on
    # an invented surface is worse than no pit
    far = d.min(1) > max(bx, by) * 40
    w = 1.0 / np.maximum(d, 1e-6) ** power
    out = (w * Z[i]).sum(1) / w.sum(1)
    out[far] = np.nan
    return out.reshape(ni, nj)
