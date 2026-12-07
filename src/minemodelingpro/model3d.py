"""3D deposit models — one per project, from every source MMP holds.

Pipeline per project (see ``projects.assemble`` for how sources are unified):

  1. collars  — one local metre frame (x east, y north, z = masl). Collars without
     an elevation are draped on the real DEM; mine-grid elevations that disagree
     with the DEM by >150 m are replaced by the DEM so holes start at surface.
  2. intervals — per element, overlapping reports of the same hole are resolved
     into non-overlapping downhole SEGMENTS: an interval inside a longer one is its
     "including" and splits it (the parent's remainder grade is back-calculated so
     metal is conserved). These segments colour the drill traces by grade.
  3. composites — each assayed hole is composited at the block height; stretches
     between reported intercepts are below the reporting threshold and are
     composited as zero grade, which keeps grade from smearing through waste.
  4. block model — inverse-distance (power 2) on the technical report's own block
     size (parent block from the 43-101 when we hold one; otherwise the median
     43-101 block size for that commodity), constrained to within ~¾ of the drill
     spacing of real composites and informed by ≥2 holes.
  5. grade-tonnage — tonnes, grade and CONTAINED METAL above every cut-off, set
     beside the published resource from the project's own technical report.

The model page is a self-contained three.js viewer (``model3d_viewer.html``).
Grades are for visualisation, not a mineral resource estimate.
"""
import os
import sys
import threading
import re
import time
import io
import json
import math
import base64
import datetime
from collections import Counter, defaultdict

import numpy as np

from minemodelingpro import projects as P
from minemodelingpro import holeid
from minemodelingpro import params as PARAMS
from minemodelingpro import regional as REG

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_VIEWER_TMPL = os.path.join(_HERE, "model3d_viewer.html")

# ------------------------------------------------------------- model version
# A model is a stored artifact, not a live calculation: improving the estimator
# does not change a block model that was written last week. The public gallery
# is rebuilt nightly so it follows along on its own, but a client's private model
# sat at whatever the code was on the day they pressed the button — which meant
# every improvement needed them to notice and click "Rebuild model".
#
# Bump this whenever a change alters what a model CONTAINS — the estimator, the
# wireframe, the reach, which metal is primary, the deposit style, the block
# sizing. The worker compares it against the version stamped on each stored model
# and rebuilds the ones that are behind, so an improvement reaches every model,
# public and private, without anyone being told to go and press a button.
# Do NOT bump it for a viewer or page change: those are re-rendered anyway and a
# rebuild costs the client's data a trip through the estimator for nothing.
#
#  5 — zones, per-body wireframes (2026-10-25)
#  6 — ore floors carry their units; the deposit suite is judged by grade
#      (gallium at crustal background was taking primary metal, and a lab package
#      reporting phosphorus was making vein properties sedimentary phosphate)
#  7 — the wireframe is carried to the viewer, so the body the model imagined can
#      be drawn over the blocks instead of only inferred from where they stop
#  8 — each wireframe cell carries the zone it belongs to, so the envelope can be
#      read and isolated body by body rather than as one shape
#  9 — zone membership is judged over the distance continuity is actually
#      inferred, in the deposit's own anisotropic frame, instead of borrowing the
#      wireframe's much tighter link reach (which split single lenses into many)
# 10 — a composite is the length-weighted average of everything it spans, not the
#      grade of whichever segment its midpoint happened to land in
# 11 — detection-limit fill is read as not-detected instead of as grade (a metal
#      reported at "<10" and exported as 10 was being modelled as 10 g/t ore)
# 12 — a project with no map position gets its ground surface interpolated from
#      the collar elevations instead of being drawn against a flat datum
# 13 — mineralisation belonging to no named zone is drawn as the separate bodies
#      it is, instead of as one sheet triangulated across the whole property
# 17 — a vein is modelled as a vein: hangingwall and footwall contacts, a
#      reference surface through them and an interpolated thickness, instead of
#      a Delaunay triangulation of intercept midpoints that used a fifth of the
#      drilling and gave every triangle one thickness
# 16 — the alpha criterion is tested in the ROCK and in the deposit's own
#      anisotropic frame, not in the body's two-dimensional shadow: a vein
#      system was being welded into one sheet across the barren ground between
#      its veins, and the estimator was clipped to that shape
# 15 — the model says where the next hole goes: the rim of the body, stepped out
#      one drill spacing onto ground no existing hole passes through
# 14 — the wireframe's own geometry is carried to the viewer: the triangulated
#      surface at the thickness each intercept shows, instead of that shape
#      sampled to points and snapped to the block lattice, which flattened every
#      pinch and swell a vein has into the same row of boxes
# 18 — a vein is carried as far as the zone finder says the body continues,
#      not as far as the old triangulation was allowed to close a face, and the
#      lattice it is drawn on is sized by the data's own spacing instead of by
#      that distance; the wall contacts it is fitted through ride along, so a
#      reader can see where the surface is measured and where it is guessed
# 19 — a body's veins are carried separately rather than welded into one
#      solid: each face and each contact says which vein it belongs to, so one
#      vein of nine can be looked at on its own
# 20 — a vein's plane is found from its own wall contacts instead of taken from
#      the principal axes of the drilled cloud, which on a wide shallow property
#      always reads flat-lying; and a surface needs three contacts, so a lone
#      intercept is no longer drawn as a disc the width of the reach
# 21 — a body that is not a tabular vein is modelled as a signed FIELD and
#      isosurfaced, instead of triangulated: it uses the holes that cut nothing
#      as evidence of where the body is not, and a shape that folds costs no
#      more than a flat one. Halves the bodies that got no shape at all.
MODEL_VERSION = 33

# How much of a metal a cap may remove before restriction is switched on as well.
# cap_metal_guard's own ceiling is a tenth (sanity.METAL_AT_RISK); this is the
# point at which the cap stops looking like outlier trimming and starts looking
# like a second population being truncated. Measured, not assumed — see the
# corpus run in CLAUDE.md. MMP_RESTRICT=off restores the old behaviour.
RESTRICT_WHEN_CAP_TAKES = 0.05
# the most domain cells to send to a browser; beyond this the envelope is drawn
# on a coarser lattice, which is a picture of the same shape
BODY_MAX_CELLS = 120_000
# triangles in the body's surface. A sheet through a few hundred intercepts is a
# couple of thousand; the cap is for a solid through a porphyry's worth of them.
SURFACE_MAX_TRIS = 400_000
# The wall contacts a vein is built through. Two points per intercept, drawn so
# a reader can see WHERE the surface is held and where it is interpolated —
# "there's no connection points" was the complaint that put them on the page.
CONTACT_MAX_PTS = 120_000
# how many separate bodies to triangulate out of the mineralisation that belongs
# to no named zone; the rest are carried as the intercepts they are
LEFTOVER_MAX_BODIES = 400

# ------------------------------------------------------------ element settings
BINS = {
    "Au": [0.1, 0.3, 0.5, 1, 2, 5, 10], "AuEq": [0.1, 0.3, 0.5, 1, 2, 5, 10],
    "Ag": [5, 15, 30, 60, 100, 200, 500], "AgEq": [5, 15, 30, 60, 100, 200, 500],
    "Cu": [0.05, 0.1, 0.2, 0.4, 0.7, 1, 2], "CuEq": [0.05, 0.1, 0.2, 0.4, 0.7, 1, 2],
    "Ni": [0.1, 0.2, 0.3, 0.5, 1, 2], "NiEq": [0.1, 0.2, 0.3, 0.5, 1, 2],
    "Zn": [0.25, 0.5, 1, 2, 4, 8], "ZnEq": [0.5, 1, 2, 4, 8, 12], "Pb": [0.25, 0.5, 1, 2, 4, 8],
    "Co": [0.02, 0.05, 0.1, 0.2, 0.4], "Mo": [0.01, 0.02, 0.05, 0.1, 0.2],
    "U3O8": [0.02, 0.05, 0.1, 0.5, 1, 5], "Li2O": [0.2, 0.5, 0.8, 1.2, 1.6, 2],
    "Pt": [0.1, 0.3, 0.5, 1, 2, 5], "Pd": [0.1, 0.3, 0.5, 1, 2, 5], "PGE": [0.1, 0.3, 0.5, 1, 2, 5],
    "3E": [0.1, 0.3, 0.5, 1, 2, 5], "PGM": [0.1, 0.3, 0.5, 1, 2, 5],
    "Sn": [0.1, 0.2, 0.5, 1, 2], "W": [0.05, 0.1, 0.2, 0.5, 1], "WO3": [0.05, 0.1, 0.2, 0.5, 1],
    "Sb": [0.5, 1, 2, 4, 8], "TREO": [0.2, 0.5, 1, 2, 5], "REO": [0.2, 0.5, 1, 2, 5],
    "Fe": [15, 20, 25, 30, 40], "Mn": [5, 10, 15, 20, 30], "V2O5": [0.2, 0.4, 0.6, 0.8, 1.2],
    "Cg": [2, 4, 8, 12, 20], "P2O5": [2, 4, 6, 10, 15],
}
PALETTE = ["#3b4cc0", "#2c9fd0", "#2fb38a", "#9bcf3c", "#f2cf1d", "#f39a1f", "#e0521b", "#b8123a", "#7a0b6e"]
ELEMENT_PRIORITY = ["Au", "Cu", "Ni", "Ag", "Zn", "U3O8", "Li2O", "Pb", "Co", "Mo", "Pt", "Pd", "PGE", "3E",
                    "Sn", "W", "WO3", "Sb", "TREO", "REO", "V2O5", "Fe", "Mn", "Cg", "P2O5",
                    "AuEq", "CuEq", "AgEq", "ZnEq", "NiEq"]
PRECIOUS = {"Au", "Ag", "Pt", "Pd", "AuEq", "AgEq", "PGE", "3E", "PGM"}
LB_METALS = {"Cu", "Ni", "Zn", "Pb", "Co", "Mo", "U3O8", "CuEq", "ZnEq", "NiEq", "Sn", "W", "WO3", "Sb", "V2O5"}
DENSITY = {"Zn": 3.0, "Pb": 3.0, "ZnEq": 3.0, "Ni": 2.9, "NiEq": 2.9, "Fe": 3.4, "Mn": 3.0, "Li2O": 2.7}
# typical 43-101 parent block when no report block is known (overridden by the median
# of extracted report block sizes for the commodity at build time)
DEFAULT_BLOCK = {"Au": [10, 10, 5], "Ag": [5, 5, 5], "Cu": [15, 15, 10], "Ni": [10, 10, 10],
                 "Zn": [5, 5, 5], "Pb": [5, 5, 5], "U3O8": [5, 5, 2.5], "Li2O": [5, 5, 5]}


def bins_for(el, grades):
    b = BINS.get(el)
    if b:
        return list(b)
    g = np.asarray([x for x in grades if x > 0], float)
    if len(g) < 5:
        return [0.1, 0.5, 1, 2, 5]
    q = np.unique(np.round(np.percentile(g, [20, 40, 60, 75, 90, 97]), 3))
    return [float(x) for x in q if x > 0] or [0.1, 0.5, 1]


def contained_unit(el, unit):
    if el in PRECIOUS or unit == "g/t":
        return "oz"
    if el in LB_METALS:
        return "lb"
    return "t"


def contained(tonnes, grade, el, unit):
    cu = contained_unit(el, unit)
    if cu == "oz":
        return tonnes * grade / 31.1034768
    if cu == "lb":
        return tonnes * grade / 100.0 * 2204.62262
    return tonnes * grade / 100.0


# ------------------------------------------------------------------ helpers
def _b64(arr):
    return base64.b64encode(np.ascontiguousarray(arr).tobytes()).decode("ascii")


def _dir(az, dip):
    az = math.radians(az if az is not None else 0.0)
    dp = math.radians(dip if dip is not None else -90.0)
    return (math.cos(dp) * math.sin(az), math.cos(dp) * math.cos(az), math.sin(dp))


def min_curve(stations, depth):
    """Minimum-curvature desurvey. stations: [(md, az, dip)] sorted, dip negative
    down. Returns (md[], dx[], dy[], dz[]) offsets from the collar (x east, y
    north, z up), extended to `depth` on the last orientation."""
    st = [s for s in stations if s[0] is not None]
    if not st:
        return None
    if st[0][0] > 0:
        st = [(0.0, st[0][1], st[0][2])] + st
    if depth > st[-1][0]:
        st = st + [(float(depth), st[-1][1], st[-1][2])]
    md = [0.0]; x = [0.0]; y = [0.0]; z = [0.0]
    for (m1, a1, d1), (m2, a2, d2) in zip(st, st[1:]):
        L = m2 - m1
        if L <= 0:
            continue
        i1, i2 = math.radians(90 + d1), math.radians(90 + d2)      # inclination from vertical
        A1, A2 = math.radians(a1), math.radians(a2)
        cb = math.cos(i2 - i1) - math.sin(i1) * math.sin(i2) * (1 - math.cos(A2 - A1))
        b = math.acos(max(-1.0, min(1.0, cb)))
        rf = 1.0 if b < 1e-6 else 2 / b * math.tan(b / 2)
        dn = L / 2 * (math.sin(i1) * math.cos(A1) + math.sin(i2) * math.cos(A2)) * rf
        de = L / 2 * (math.sin(i1) * math.sin(A1) + math.sin(i2) * math.sin(A2)) * rf
        dv = L / 2 * (math.cos(i1) + math.cos(i2)) * rf
        md.append(m2); x.append(x[-1] + de); y.append(y[-1] + dn); z.append(z[-1] - dv)
    return np.array(md), np.array(x), np.array(y), np.array(z)


def _segments(ivs, max_grade=None):
    """Resolve overlapping intervals of ONE hole/element into non-overlapping
    segments. Longest first; an interval inside an accepted segment is an
    'including' and splits it (parent remainder grade back-calculated).

    The back-calculation is where impossible grades are manufactured. When the
    'including' interval is nearly the whole of its host — 9.9 m of a 10 m intercept
    — the remainder is a tenth of a metre carrying all of the host's remaining
    metal, and the arithmetic hands back 50% copper off two perfectly ordinary
    numbers. So the remainder has to be long enough to mean something before it is
    trusted, and it is capped at what the element can physically reach. These were
    the last impossible grades left in the gallery after the unit repairs."""
    ivs = sorted(ivs, key=lambda x: (-(x["to"] - x["from"]), x["from"]))
    segs = []            # [from, to, grade]
    for x in ivs:
        f, t, g = float(x["from"]), float(x["to"]), float(x["grade"])
        if t <= f or g < 0:
            continue
        host = None
        overlap = False
        for s in segs:
            if f >= s[0] - 1e-6 and t <= s[1] + 1e-6:
                host = s
                break
            if f < s[1] and t > s[0]:
                overlap = True
        if host is not None:
            L, l = host[1] - host[0], t - f
            # a sliver of remainder cannot carry a meaningful back-calculated grade
            if L - l < max(0.25, 0.08 * L):
                segs.remove(host)
                segs.append([host[0], host[1], g] if l / L > 0.8 else host)
                continue
            rem = max(0.0, (L * host[2] - l * g) / (L - l))
            if max_grade and rem > max_grade:
                rem = min(rem, float(max_grade))
            segs.remove(host)
            if f - host[0] > 0.05:
                segs.append([host[0], f, rem])
            segs.append([f, t, g])
            if host[1] - t > 0.05:
                segs.append([t, host[1], rem])
        elif not overlap:
            segs.append([f, t, g])
    segs.sort()
    return segs


def _spacing(hole_centroids):
    c = np.asarray(hole_centroids, float)
    if len(c) < 2:
        return 60.0
    from scipy.spatial import cKDTree
    d, _ = cKDTree(c).query(c, k=2)
    nn = d[:, 1]
    nn = nn[nn > 0.5]
    return float(np.median(nn)) if len(nn) else 60.0


# ------------------------------------------------------------- block estimate
# How confidently a block was estimated, in the words a resource statement uses.
# These are MMP's own confidence tiers on public data, not CIM categories assigned
# by a qualified person — the model page says so.
CLASSES = ("well drilled", "moderately drilled", "thinly drilled")


def _limit_per_hole(hid_cols, near, max_per_hole):
    """Keep at most `max_per_hole` samples from any one drill hole.

    Without this an inverse-distance estimate is not really inverse-distance: a
    single densely sampled hole can supply every one of the nearest neighbours, and
    the block simply inherits that hole's grade while a second hole fifteen metres
    away counts for nothing. It is the practical form of the declustering the CIM
    guidelines ask for — clustered data must not be allowed to carry weight in
    proportion to how clustered it is. Columns arrive sorted by distance, so the
    samples kept are the closest ones from each hole."""
    keep = near.copy()
    k = hid_cols.shape[1]
    for j in range(1, k):
        seen = np.zeros(len(hid_cols), np.int16)
        for i in range(j):
            seen += (keep[:, i] & (hid_cols[:, i] == hid_cols[:, j])).astype(np.int16)
        keep[:, j] &= seen < max_per_hole
    return keep



# How far mineralisation may be carried between holes, by deposit style.
#
# Measured, not assumed. 796 of the extracted technical reports state the search
# range their own estimate used, and 149 of those are projects MMP also models,
# so the range can be read as a multiple of the drill spacing MMP measures from
# the same collars. The qualified persons who filed these resources searched a
# median 1.4x the spacing on an orogenic gold vein and 5.9x on a porphyry. MMP
# was estimating out to 0.75x, capped at 70 m, on every deposit on earth — a
# median envelope of 31 m, clamped at the cap on 134 of 612 projects — which is
# why its tonnages came up short against the statements they are checked against.
#
#   style: (multiple of drill spacing, cap in metres)
# The cap is the upper quartile of what reports of that style actually state, so
# a project drilled unusually tightly stays tight and one drilled on a wide grid
# is not carried further than its peers' own estimates go.
STYLE_REACH = {
    "orogenic":  (1.4, 70.0),
    "vms":       (2.2, 200.0),
    "bulk":      (2.2, 175.0),
    "sedex":     (2.5, 175.0),
    "laterite":  (2.5, 150.0),
    "pegmatite": (2.7, 140.0),
    "phosphate": (3.0, 300.0),
    "skarn":     (3.7, 130.0),
    "vein":      (4.7, 100.0),
    "iron":      (5.0, 200.0),
    "porphyry":  (5.9, 250.0),
}
REACH_DEFAULT = (2.5, 150.0)


def reach_for_style(style, spacing, block_max=5.0):
    """The outermost distance a block may sit from a composite, for this style.

    This is the inferred-resource reach: the distance at which a filing of this
    kind still carries grade between holes. The two tighter tiers are fractions
    of it (see `_passes`), so one number sets the whole ladder."""
    k, cap = STYLE_REACH.get(str(style or "").lower(), REACH_DEFAULT)
    return float(np.clip(k * float(spacing or 50.0), 1.6 * float(block_max), cap))


def _passes(radius, max_gap, min_holes, min_samples, given=None):
    """Three estimation passes of decreasing confidence, inside one envelope.

    A single pass with one rule gives every block the same standing, which is both
    less honest and less complete than what a resource estimate does. P&E estimate
    Murray Brook in three passes — tight and sample-hungry first, then progressively
    longer with fewer samples required — and classify each block by the pass that
    reached it. Requiring two holes everywhere, as MMP did, also silently drops the
    blocks that only one hole can speak for: real rock, worth showing, worth
    labelling as thinly drilled rather than leaving out.

    The last pass keeps today's envelope (``max_gap``), so nothing is estimated
    further from the drilling than before — the passes only tier what is inside it."""
    if given:
        return [(float(r), float(gp), int(mh), int(ms)) for r, gp, mh, ms in given][:3]
    # Tiers are decided by HOW MANY HOLES see the block and how close they are, not
    # by how many composites fall inside the radius. Sample counts measure how much
    # assay detail a filing happened to print — a report publishing significant
    # intercepts gives barely one interval per hole — so a sample-count rule grades
    # MMP's paperwork rather than the deposit's drilling. Hole count and distance are
    # properties of the drill pattern itself, which is what classification turns on:
    # P&E's own measured rule at Murray Brook is four holes at under 25 m spacing.
    # All three passes count holes over the same search radius — roughly 1.6 x the
    # drill spacing — and differ in how many of them must see the block. Tiering by a
    # shrinking radius instead was self-defeating: the envelope is already about
    # three quarters of the drill spacing, so "within half of that" is closer than
    # any second hole ever gets, and the top tier stayed empty no matter how the
    # sample counts moved.
    # Now that the envelope is the style's own inferred reach rather than three
    # quarters of the drill spacing, the tiers can be what a classification
    # actually is: how close the drilling is AND how much of it sees the block.
    # A block beside several holes is well drilled; one carried most of a reach
    # out from a single hole is not, and says so.
    return [(radius, max_gap * 0.35, max(3, min_holes + 1), 3),
            (radius, max_gap * 0.65, max(2, min_holes), 2),
            (radius, max_gap, 1, 2)]
def frame_from_trend(dip, dip_direction, plunge=0.0):
    """The body's own axes from a stated orientation, as rows (major, intermediate,
    across).

    This is the structural trend a geologist states rather than one inferred from
    the samples: dip, the azimuth it dips towards, and the rotation of the long
    axis within that plane. Principal components of the mineralised cloud are a
    good stand-in when a body is well sampled and a poor one when it is not — a
    handful of holes on one section have no shape to measure, and the trend they
    imply is the drill pattern's, not the deposit's.

    East-north-up, with the across-thickness axis last because that is the one the
    wireframe inflates along."""
    import math
    th = math.radians(float(dip_direction) % 360.0)
    dl = math.radians(min(max(float(dip), 0.0), 90.0))
    pl = math.radians(min(max(float(plunge or 0.0), -90.0), 90.0))
    # down-dip, strike, and the normal to the plane
    down = np.array([math.sin(th) * math.cos(dl), math.cos(th) * math.cos(dl),
                     -math.sin(dl)])
    strike = np.array([-math.cos(th), math.sin(th), 0.0])
    nrm = np.cross(strike, down)
    for v in (down, strike, nrm):
        n = np.linalg.norm(v)
        if n > 0:
            v /= n
    major = math.cos(pl) * strike + math.sin(pl) * down
    inter = -math.sin(pl) * strike + math.cos(pl) * down
    major /= np.linalg.norm(major)
    inter /= np.linalg.norm(inter)
    nrm = np.cross(major, inter)
    nrm /= np.linalg.norm(nrm)
    return np.vstack([major, inter, nrm])


def anisotropy(pts, g, ratios, trend=None):
    """The deposit's own frame, and the search ellipsoid in it.

    A vein is continuous along strike and down dip and stops abruptly across it. An
    isotropic search cannot express that: any reach long enough to follow the vein
    also bridges to the next one through barren rock, which is how a 1.4 m vein
    system came to be modelled over ninety-five times the volume of its filed
    resource. So the mineralised composites are given their own axes — principal
    components of the above-zero cloud, longest first — and the search is stretched
    along them by the style's ratios.

    Returns a matrix that maps world coordinates into a space where the search
    ellipsoid is the unit sphere, or None when the cloud has no usable shape."""
    try:
        a0 = np.asarray(ratios, float) if ratios is not None else None
        if trend and trend.get("dip") is not None and trend.get("dip_direction") is not None:
            # stated by a person who has seen the rock; it wins over the samples
            if a0 is None or a0.min() <= 0:
                return None, None
            return frame_from_trend(trend["dip"], trend["dip_direction"],
                                    trend.get("plunge") or 0.0), a0
        P = np.asarray(pts, float)[np.asarray(g, float) > 0]
        if len(P) < 12:
            return None, None
        P = P - P.mean(0)
        _u, sv, vt = np.linalg.svd(P, full_matrices=False)
        if sv[0] <= 0 or not np.isfinite(sv).all():
            return None, None
        a = np.asarray(ratios, float)
        # a style with no ratios made this nan rather than None: nan fails every
        # comparison, so it passed the guard and reached the callers as a
        # 0-dimensional array they then indexed
        if a.ndim != 1 or a.size != 3 or not np.isfinite(a).all() or a.min() <= 0:
            return None, None
        # rows of vt are the body's axes, longest first; scale each by its ratio
        return vt, a
    except Exception:
        return None, None


def body_cells(dom, lo, bsz, dilate=1):
    """The block cells the modelled body itself occupies, as sorted keys.

    The bound stated at the grid's own resolution, which is the only way it can
    be both tight and safe. A distance test cannot be: the wireframe fills the
    body on its own in-plane lattice, so any tolerance loose enough to keep a
    body's interior blocks is loose enough to admit blocks well outside it —
    bounding a 3 m vein that way left it 56 m thick, because the tolerance it
    needed ALONG the body became its tolerance ACROSS it.

    A cell either holds part of the body or it does not. `dilate` grows the set
    by one cell in each direction so a block whose centre falls just outside a
    body thinner than the block is not lost, which is the one thing a
    rasterisation can get wrong.
    """
    dom = np.asarray(dom, float)
    bsz = np.asarray(bsz, float)
    c = np.floor((dom - np.asarray(lo, float)) / bsz).astype(np.int64)
    c = np.unique(c, axis=0)
    if dilate:
        # One offset at a time, not all twenty-seven at once. Materialising the
        # dilated set in one array is 27 copies of it before the unique, which
        # on a large body is hundreds of megabytes and took the modeller out —
        # and a build killed by the kernel reads from the page as a job that
        # never ends.
        r = np.arange(-int(dilate), int(dilate) + 1)
        off = np.stack(np.meshgrid(r, r, r, indexing="ij"), -1).reshape(-1, 3)
        acc = c
        for o in off:
            if not o.any():
                continue
            acc = np.unique(np.concatenate([acc, c + o[None, :]]), axis=0)
        c = acc
    origin = c.min(0)
    c = c - origin
    span = c.max(0) + 1
    keys = c[:, 0] * (span[1] * span[2]) + c[:, 1] * span[2] + c[:, 2]
    return np.sort(keys), span, origin


def _cell_keys(fine, origin, span):
    """Block indices as the same int64 keys, with -1 for cells off the body's
    own lattice so they can never match."""
    f = np.asarray(fine, np.int64) - np.asarray(origin, np.int64)
    bad = np.any((f < 0) | (f >= np.asarray(span, np.int64)), axis=1)
    k = f[:, 0] * (span[1] * span[2]) + f[:, 1] * span[2] + f[:, 2]
    k[bad] = -1
    return k


def trend_metrics(pts, g, rot, aniso):
    """A search metric per neighbourhood, instead of one for the whole deposit.

    The search ellipsoid is oriented by the principal axes of the whole
    mineralised cloud, once. That is right for a slab and wrong for anything
    that bends, and the error is not small: measured on 14 drilled properties
    the local across-body direction sits a median of 50 to 71 degrees off the
    global one, with the local neighbourhoods themselves tightly planar. One
    ellipsoid is therefore searching ACROSS the body in one half of a deposit
    and ALONG it in the other.

    For a SURFACE that turned out not to matter — a signed-distance field
    interpolates geometry, so it barely cares which way the search points
    (`implicit.py` has that measurement). For a GRADE it matters a great deal,
    because the value really does vary along the structure. Measured at real
    block centres, the share of each block's own neighbours that changes tracks
    how anisotropic the style is:

        porphyry (1.00, 0.96, 0.90)   overlap 1.00   median grade change  0.9%
        skarn    (1.00, 0.92, 0.75)   overlap 0.85                        4.9%
        sedex    (1.00, 0.95, 0.45)   overlap 0.71                       10.0%
        vein     (1.00, 0.90, 0.22)   overlap 0.26                       53.9%

    On a vein three quarters of each block's neighbour set changes. The mean
    grade moves 3%, so this is a REDISTRIBUTION rather than an inflation, which
    is exactly why it is scored against the filed statements before it ships.

    Returns (anchors, metric per anchor) or None. The metric is symmetric and
    positive definite, which is what makes this tractable: tensors average
    cleanly between anchors, with no rotation to orthonormalise.
    """
    try:
        from minemodelingpro import implicit as IM
        P = np.asarray(pts, float)
        ore = P[np.asarray(g, float) > 0]
        tr = IM.trend(ore)
        if tr is None:
            return None
        A, RR = tr
        a = np.asarray(aniso, float)
        a = np.where(a > 1e-6, a, 1.0)
        Wl = np.stack([(RR[i].T / a) @ RR[i] for i in range(len(A))])
        if not np.isfinite(Wl).all():
            return None
        return np.asarray(A, float), Wl
    except Exception:
        return None


def _knn_varying(ctr, pts, ptree, A, Wl, upper, k):
    """The k nearest composites to each block, each in ITS OWN neighbourhood's
    metric, in the shape a single global query would have returned.

    Blocks are grouped by nearest anchor so that one tree serves a whole cell —
    a per-block metric cannot share a tree, and the anchor frames are smoothed
    against their neighbours upstream, so adjacent cells' metrics already agree
    closely and there is no surface here for a seam to move.

    Each cell's tree is built over only the composites that cell could reach:
    its blocks' bounding box, grown by the search radius. That is exact — the
    anisotropy's largest ratio is 1.0, so nothing inside the ellipsoid lies
    further away in the world than `upper` — and it is what keeps this from
    holding one tree per anchor over every composite on the property, which on
    a client database would be most of a gigabyte.
    """
    from scipy.spatial import cKDTree
    n = len(ctr)
    dd = np.full((n, k), np.inf)
    ii = np.zeros((n, k), np.int64)
    own = cKDTree(A).query(ctr, k=1)[1]
    for a in np.unique(own):
        sel = np.nonzero(own == a)[0]
        C = ctr[sel]
        lo = C.min(0) - upper
        hi = C.max(0) + upper
        mask = np.all((pts >= lo) & (pts <= hi), axis=1)
        cand = np.nonzero(mask)[0]
        if not len(cand):
            continue
        Wa = Wl[int(a)]
        kk = int(min(k, len(cand)))
        d, j = cKDTree(pts[cand] @ Wa.T).query(C @ Wa.T, k=kk,
                                               distance_upper_bound=upper)
        if kk == 1:
            d, j = d[:, None], j[:, None]
        ok = np.isfinite(d)
        cols = np.arange(kk)
        dd[np.ix_(sel, cols)] = d
        ii[np.ix_(sel, cols)] = np.where(ok, cand[np.where(ok, j, 0)], 0)
    return dd, ii


def estimate_blocks(pts, g, hid, block, spacing, max_cells=6_000_000, opts=None,
                    domain_pts=None, domain_radius=None, domain_reach=None,
                    domain_surf=None):
    """Grade estimate on a regular grid of `block` (bx,by,bz) cells, only within
    max_gap of real composites and informed by >= min_holes holes. Returns
    (origin, block, ijk, grade, params).

    `opts` (per-project settings) can set radius_m, max_gap_m, min_holes,
    min_samples, power and method ("idw" | "nn" | "mean"); anything absent is
    derived from the drill spacing as before."""
    from scipy.spatial import cKDTree
    from scipy import ndimage
    o = opts or {}
    bx, by, bz = [float(v) for v in block]
    bmax = max(bx, by, bz)
    # Two different distances, and running them together is how a model either
    # comes up short or invents a deposit.
    #
    # INSIDE the body — the gaps between holes — the estimate should carry as far
    # as a filing of this kind carries it: that is `domain_reach`, set from the
    # style's own measured search range, and it is what fills the ground between
    # holes that are a reasonable distance apart.
    #
    # OUTSIDE it, every metre is extrapolation past the last hole, and the right
    # leash is the project's own drill spacing. The old rule — three quarters of
    # the spacing, capped at 70 m for every deposit on earth — was too tight for
    # both jobs at once; the cap alone clamped 134 of 612 projects, most of them
    # the big low-grade ones where the gaps are widest.
    max_gap = float(o.get("max_gap_m") or np.clip(spacing * 0.75, 1.6 * bmax, 70.0))
    radius = float(o.get("radius_m") or np.clip(spacing * 1.6, 4 * bmax, 160.0))
    radius = max(radius, max_gap)
    min_holes = int(o.get("min_holes") or 2)
    min_samples = int(o.get("min_samples") or 3)
    power = float(o.get("power") if o.get("power") is not None else 2.0)
    method = o.get("method") or "idw"
    max_per_hole = int(o.get("max_per_hole") or 4)
    # OUTLIER RESTRICTION.
    #
    # A composite above the cap informs a nearby block at its full measured grade
    # and a distant one at the cap. That is the standard treatment for a bonanza
    # sample and it is the one this deposit type needs: hard capping answers "do
    # not let one sample run away with the model" by deleting the metal, which on
    # a narrow vein system removes up to 37% of it and flattens the high-grade
    # core the drilling actually found.
    #
    # The distance is measured in the SAME space the search uses — the deposit's
    # own frame when there is anisotropy — exactly like `radius_m`. That is the
    # geologically right answer as well as the consistent one: a bonanza shoot
    # runs along its structure, not across it.
    g_full = o.get("grades_uncapped")
    cap_at = o.get("top_cut")
    restrict_m = float(o.get("outlier_restrict_m") or 0.0)
    _hot = None
    if g_full is not None and cap_at and restrict_m > 0:
        g_full = np.asarray(g_full, float)
        if len(g_full) == len(g) and (g_full > float(cap_at)).any():
            _hot = g_full > float(cap_at)

    def _restricted(gg, iis_, dd_):
        """This block's sample grades, with any outlier held to the cap once it is
        further away than the restriction allows."""
        gv = gg[iis_]
        if _hot is None:
            return gv
        return np.where(_hot[iis_] & (dd_ <= restrict_m), g_full[iis_], gv)

    passes = _passes(radius, max_gap, min_holes, min_samples, o.get("passes"))
    # the deposit's own frame: searching a vein in world axes bridges between veins
    rot, aniso = (None, None)
    if o.get("anisotropy"):
        rot, aniso = anisotropy(pts, g, o["anisotropy"], trend=o.get("trend"))
    # The deposit is where the skeleton says it is; the composites say what grade it
    # carries. Keeping the two apart is what lets a block between two holes be
    # estimated at all — before this every block had to sit within a search distance
    # of a sample, so the model was a string of bubbles around intercepts and, on
    # sparsely published projects, covered a twentieth of the deposit.
    dom = np.asarray(domain_pts, float) if domain_pts is not None and len(domain_pts) else None
    dr = float(domain_radius or max_gap)
    # The skeleton ADDS reach; it must never take any away. Seeding the candidate
    # search from the skeleton alone shrank every model — a skeleton is a handful of
    # intercept centroids and the links between them, where the composites are
    # thousands of points — and the measured error went from 0.54 to 0.11. The
    # deposit is the union: everything near real data, plus everything inside the
    # body the data describes.
    seeds = np.concatenate([pts, dom]) if dom is not None else pts
    seed_reach = max(max_gap, dr) if dom is not None else max_gap
    # How far to look for composites when a block is inside the body. Membership
    # alone changed nothing, because the binding constraint was never membership —
    # a block halfway between two holes eighty metres apart has no sample inside a
    # thirty-seven metre search however certain we are that it is ore. To estimate
    # the middle of a link the search has to reach the ends of it.
    d_reach = float(domain_reach or max(radius, dr))
    pad = max(max_gap, dr)
    lo = np.minimum(pts.min(0), seeds.min(0)) - pad
    hi = np.maximum(pts.max(0), seeds.max(0)) + pad
    dims = np.ceil((hi - lo) / [bx, by, bz]).astype(int) + 1
    coarsened = 1.0
    while dims.max() > 65000:                  # uint16 cell index limit (>300 km at 5 m)
        bx, by, bz = bx * 2, by * 2, bz * 2
        coarsened *= 2
        dims = np.ceil((hi - lo) / [bx, by, bz]).astype(int) + 1
    # coarse occupancy -> EDT to find candidate regions
    f = 1
    while (np.ceil(dims / f)).prod() > max_cells:
        f += 1
    cd = np.ceil(dims / f).astype(int)
    occ = np.zeros(cd, dtype=bool)
    ci = np.floor((seeds - lo) / (np.array([bx, by, bz]) * f)).astype(int)
    ci = np.clip(ci, 0, cd - 1)
    occ[ci[:, 0], ci[:, 1], ci[:, 2]] = True
    dist = ndimage.distance_transform_edt(~occ, sampling=(bx * f, by * f, bz * f))
    cdiag = math.sqrt((bx * f) ** 2 + (by * f) ** 2 + (bz * f) ** 2)
    cand_c = np.argwhere(dist <= seed_reach + cdiag)
    # How many fine blocks those candidate regions could hold. A property drilled
    # over twenty kilometres on a three-metre block is tens of millions of blocks,
    # each carrying a grade, a class and an index — enough to exhaust the machine
    # and take the whole build down with it, which is what it did. Coarsening the
    # block is the honest response: a model of the right extent at a coarser block
    # beats no model at all, and every page says what block it used.
    MAXB = int(o.get("max_blocks") or 4_000_000)
    while len(cand_c) * (f ** 3) > MAXB and max(bx, by, bz) < 400.0:
        bx, by, bz = bx * 1.6, by * 1.6, bz * 1.6
        coarsened *= 1.6
        dims = np.ceil((hi - lo) / [bx, by, bz]).astype(int) + 1
        f = 1
        while (np.ceil(dims / f)).prod() > max_cells:
            f += 1
        cd = np.ceil(dims / f).astype(int)
        occ = np.zeros(cd, dtype=bool)
        ci = np.floor((seeds - lo) / (np.array([bx, by, bz]) * f)).astype(int)
        ci = np.clip(ci, 0, cd - 1)
        occ[ci[:, 0], ci[:, 1], ci[:, 2]] = True
        dist = ndimage.distance_transform_edt(~occ, sampling=(bx * f, by * f, bz * f))
        cdiag = math.sqrt((bx * f) ** 2 + (by * f) ** 2 + (bz * f) ** 2)
        cand_c = np.argwhere(dist <= seed_reach + cdiag)
    # expand to fine cells
    off = np.stack(np.meshgrid(np.arange(f), np.arange(f), np.arange(f), indexing="ij"), -1).reshape(-1, 3)
    if rot is not None:
        # map into the space where the search ellipsoid is a sphere of radius `radius`
        W = (rot.T / aniso) @ rot          # symmetric: world -> search space
        tree = cKDTree(pts @ W.T)
    else:
        W = None
        tree = cKDTree(pts)
    dtree = cKDTree(dom @ W.T if (dom is not None and W is not None) else dom) \
        if dom is not None else None
    # The deposit's orientation WHERE EACH BLOCK IS, for choosing and weighting
    # that block's composites. Off by default: this is the tonnage path, and a
    # redistribution of which samples inform which block can move a filing
    # either way, so it ships on a corpus score and nothing less.
    tmet = None
    GRADETREND = (os.environ.get("MMP_GRADETREND") or "").lower()
    if W is not None and GRADETREND in ("on", "weight"):
        tmet = trend_metrics(pts, g, rot, aniso)
    wtree = cKDTree(pts) if tmet is not None else None
    # THE BODY AS A BOUND, not only as extra reach.
    #
    # A block joins the model by being within `max_gap` of a composite in the
    # stretched frame, and nothing in that test refers to the width the core
    # measured. The wireframe does know it — it is built from the logged walls
    # with an interpolated thickness — and it has been forbidden from removing
    # anything: "the skeleton ADDS reach; it must never take any away". That
    # rule was right when the skeleton was a handful of intercept centroids and
    # seeding from it shrank every model. It is wrong now that the domain is a
    # real surface, and what it costs is measurable: against the true widths
    # the reports themselves state, the block model is a median 5.1x too thick,
    # and profiled across its own plane it is ONE continuous slab, not several
    # veins. Avino's 3.0 m vein comes out 74 m across; Doc-Hans's 2.1 m vein
    # comes out 186 m across.
    #
    # The bound is in WORLD distance, not the stretched frame: "inside the
    # body" is a geometric question, and measuring it in a frame that inflates
    # across-body distance 4.5x would bound the body tightly across and loosely
    # along, which is the opposite of what a tabular deposit needs.
    bkeys = bspan = borigin = None
    bshield = None
    if dom is not None and os.environ.get("MMP_BODYBOUND") != "off":
        # ONLY the parts of the domain that are a surface. A body one or two
        # holes have seen comes back as the intercepts themselves, which is the
        # honest picture of it and the wrong thing to bound a block model to:
        # bounding to a string of points down a drill hole confines the model to
        # the holes. Measured, Desmaraisville fell to 0.034 of its filed tonnage
        # and Bama Star to 0.192 that way, both of them carrying a dozen
        # surfaceless bodies.
        dsurf = dom
        if domain_surf is not None and len(domain_surf) == len(dom):
            m_ = np.asarray(domain_surf, bool)
            dsurf = dom[m_] if m_.any() else np.zeros((0, 3))
        if len(dsurf) >= 8:
            bkeys, bspan, borigin = body_cells(dsurf, lo, np.array([bx, by, bz]),
                                               dilate=1)
        # THE BOUND MAY ONLY SPEAK WHERE THE BODY WAS DRAWN.
        #
        # A body that one or two holes have seen gets no surface — three
        # intercepts are needed for a triangle — so it contributes no fill
        # points and has no cells. Bounding blocks to cells it does not have
        # deletes it: measured, Desmaraisville went from 1.070 to 0.013 of its
        # filed tonnage and Bama Star from 0.603 to 0.076, both of them
        # projects carrying a dozen bodies with no surface between them. That
        # is not the bound working, it is the bound answering a question the
        # wireframe never asked.
        #
        # So a block is bounded only when its own nearest composite sits inside
        # the body. Where the drilling is modelled, the model is held to it;
        # where it is not, nothing is taken away — which is the old rule kept
        # exactly where it was right.
        if bkeys is not None:
            try:
                ck_p = _cell_keys(
                    np.floor((pts - lo) / np.array([bx, by, bz])).astype(np.int64),
                    borigin, bspan)
                inside_p = np.zeros(len(pts), bool)
                gp = ck_p >= 0
                if gp.any():
                    ps_ = np.clip(np.searchsorted(bkeys, ck_p[gp]), 0, len(bkeys) - 1)
                    inside_p[gp] = bkeys[ps_] == ck_p[gp]
                bshield = inside_p
            except Exception:
                bkeys = None
    ijk_out, g_out, c_out = [], [], []
    # Blocks are estimated in chunks, and the chunk is sized by the arrays the
    # search builds, not by the block count: every block carries its 24 nearest
    # samples, so a chunk costs 24 numbers per block several times over. At
    # 400,000 blocks a chunk that was half a gigabyte in flight on a deposit that
    # otherwise fits in memory — the modeller has a gigabyte, and the kernel
    # kills it without a word, which reads from the page as a job that never ends.
    CH = max(1, int(os.environ.get("MMP_BLOCK_CHUNK", "60000")) // len(off))
    for s in range(0, len(cand_c), CH):
        cc = cand_c[s:s + CH]
        fine = (cc[:, None, :] * f + off[None, :, :]).reshape(-1, 3)
        fine = fine[(fine < dims).all(1)]
        ctr = lo + (fine + 0.5) * [bx, by, bz]
        in_domain = None
        if dom is not None:
            dsd, _di = dtree.query(ctr @ W.T if W is not None else ctr, k=1,
                                   distance_upper_bound=dr)
            in_domain = np.isfinite(dsd)
        in_body = None
        if bkeys is not None:
            ck = _cell_keys(fine, borigin, bspan)
            in_body = np.zeros(len(fine), bool)
            good = ck >= 0
            if good.any():
                pos = np.clip(np.searchsorted(bkeys, ck[good]), 0, len(bkeys) - 1)
                in_body[good] = bkeys[pos] == ck[good]
        # the last pass reaches further for its samples, because inside the body the
        # nearest hole may be most of a drill spacing away
        up = max(radius, d_reach) if dom is not None else radius
        # WHICH samples inform a block and HOW FAR the body carries are two
        # different questions, and one distance was answering both. The varying
        # frame is right about the first — it picks the composites that lie
        # along the structure the block sits on — and changing the second with
        # it moves the deposit's EXTENT, because the pass tiers gate on this
        # same distance. The global frame is the drilled cloud's principal
        # axes, so it points along the DRILL PATTERN; drilling crosses the
        # geology, which is why a search aligned with the pattern finds samples
        # easily and one aligned with the rock does not. `weight` keeps the
        # measured extent and takes only the better choice of samples.
        dd = ii = None
        if tmet is not None:
            dl, il = _knn_varying(ctr, pts, wtree, tmet[0], tmet[1], up, 24)
            if GRADETREND == "weight":
                dd, ii = tree.query(ctr @ W.T if W is not None else ctr, k=24,
                                    distance_upper_bound=up)
                loc = (dl, il)
            else:
                dd, ii = dl, il
                loc = None
        else:
            dd, ii = tree.query(ctr @ W.T if W is not None else ctr, k=24,
                                distance_upper_bound=up)
            loc = None
        near = np.isfinite(dd)
        iis0 = np.where(near, ii, 0)
        hh = np.where(near, hid[iis0], -1)
        near = _limit_per_hole(hh, near, max_per_hole)
        hh = np.where(near, hh, -1)
        dd = np.where(near, dd, np.inf)
        hs = np.sort(hh, axis=1)
        nuniq = (np.diff(hs, axis=1) != 0).sum(1) + 1 - (hs[:, 0] == -1)
        nsamp = near.sum(1)
        cls = np.zeros(len(fine), np.uint8)
        for pi, (p_rad, p_gap, p_holes, p_samp) in enumerate(passes, 1):
            if (cls > 0).all():
                break
            ok = ((cls == 0) & near[:, 0] & (dd[:, 0] <= p_gap)
                  & (nsamp >= p_samp) & (nuniq >= p_holes))
            if dom is not None and pi == len(passes):
                # the last pass also takes the body itself: inside the skeleton a
                # block is real rock however far the nearest sample happens to be,
                # and the tier records that it is thinly drilled. OR, not AND —
                # this pass widens the deposit, it does not narrow it.
                ok |= ((cls == 0) & in_domain & near[:, 0]
                       & (dd[:, 0] <= d_reach)
                       & (nsamp >= p_samp) & (nuniq >= p_holes))
            # a pass only counts samples inside its own, shorter range
            if p_rad < radius:
                ok &= (np.where(near, dd, np.inf) <= p_rad).sum(1) >= p_samp
            # and the body has the last word on where it is — but only where
            # there IS a body. A block whose nearest composite was never
            # modelled (a lens one hole has seen) is left to the old rule.
            if in_body is not None:
                judged = (bshield[iis0[:, 0]] & near[:, 0]) if bshield is not None \
                    else np.ones(len(fine), bool)
                ok &= (in_body | ~judged)
            cls[ok] = pi
        keep = cls > 0
        if not keep.any():
            continue
        if loc is not None:
            # the gate decided WHICH blocks exist; the estimate now uses the
            # samples the block's own neighbourhood says belong to it
            dl, il = loc
            dg, ig = dd[keep], ii[keep]
            dd, ii = dl[keep], il[keep]
            nearl = np.isfinite(dd)
            hhl = np.where(nearl, hid[np.where(nearl, ii, 0)], -1)
            nearl = _limit_per_hole(hhl, nearl, max_per_hole)
            dd = np.where(nearl, dd, np.inf)
            # A block the gate admitted has to come back with a grade. Its own
            # neighbourhood can be empty where the global ellipsoid's was not —
            # the two point differently, which is the whole point — and a block
            # with no samples left divides by zero and reports NaN, which reads
            # downstream as a hole in the deposit rather than as a missing
            # estimate. Those blocks keep the samples the gate used.
            bare = ~nearl.any(1)
            if bare.any():
                dd[bare], ii[bare] = dg[bare], ig[bare]
            fine, cls = fine[keep], cls[keep]
        else:
            dd, ii, fine, cls = dd[keep], ii[keep], fine[keep], cls[keep]
        nearm = np.isfinite(dd)
        iis = np.where(nearm, ii, 0)
        gv = _restricted(g, iis, dd)
        if method == "nn":
            est = gv[:, 0]
        elif method == "mean":
            w = nearm.astype(float)
            est = (w * gv).sum(1) / w.sum(1)
        else:
            w = np.where(nearm, 1.0 / np.maximum(dd, 0.5) ** power, 0.0)
            est = (w * gv).sum(1) / w.sum(1)
        ijk_out.append(fine.astype(np.int32)); g_out.append(est.astype(np.float32))
        c_out.append(cls)
    if ijk_out:
        ijk = np.concatenate(ijk_out); gr = np.concatenate(g_out)
        cl = np.concatenate(c_out)
    else:
        ijk = np.zeros((0, 3), np.int32); gr = np.zeros(0, np.float32)
        cl = np.zeros(0, np.uint8)
    params = {"block": [bx, by, bz], "radius_m": round(radius, 1), "max_gap_m": round(max_gap, 1),
              "spacing_m": round(spacing, 1), "power": power, "min_holes": min_holes,
              "min_samples": min_samples, "method": method, "coarsened": coarsened,
              "max_per_hole": max_per_hole,
              "outlier_restrict_m": (round(restrict_m, 1) if _hot is not None else None),
              "outliers_restricted": (int(_hot.sum()) if _hot is not None else 0),
              "domain_radius_m": round(dr, 1) if dom is not None else None,
              "domain_reach_m": round(d_reach, 1) if dom is not None else None,
              "anisotropy": [round(float(x), 2) for x in aniso] if aniso is not None else None,
              "trend_anchors": int(len(tmet[0])) if tmet is not None else None,
              "trend_mode": GRADETREND or None,
              "body_cells": int(len(bkeys)) if bkeys is not None else None,
              "passes": [{"range_m": round(r, 1), "max_gap_m": round(gp, 1),
                          "min_holes": mh, "min_samples": ms, "class": CLASSES[i]}
                         for i, (r, gp, mh, ms) in enumerate(passes)]}
    return lo, (bx, by, bz), ijk, gr, params, cl


def grade_at(pts, g, hid, centres, opts=None, params=None):
    """Estimate a grade at given block centres, with the same rules the block model
    used. This is what lets every metal be reported on ONE tonnage: the deposit is a
    single body, so the rock does not change between metals — only the grade in it
    does, and whether that metal was assayed there at all.

    Returns an array aligned to `centres`, NaN where the metal has no data close
    enough to estimate."""
    from scipy.spatial import cKDTree
    o = dict(params or {})
    o.update({k: v for k, v in (opts or {}).items() if v is not None})
    radius = float(o.get("radius_m") or 60.0)
    max_gap = float(o.get("max_gap_m") or 30.0)
    min_holes = int(o.get("min_holes") or 2)
    min_samples = int(o.get("min_samples") or 3)
    power = float(o.get("power") if o.get("power") is not None else 2.0)
    method = o.get("method") or "idw"
    out = np.full(len(centres), np.nan, np.float32)
    if not len(pts):
        return out
    tree = cKDTree(pts)
    CH = 200_000
    for s in range(0, len(centres), CH):
        ctr = centres[s:s + CH]
        dd, ii = tree.query(ctr, k=16, distance_upper_bound=radius)
        near = np.isfinite(dd)
        keep = near[:, 0] & (dd[:, 0] <= max_gap) & (near.sum(1) >= min_samples)
        if not keep.any():
            continue
        idx = np.where(keep)[0]
        dd_, ii_ = dd[keep], ii[keep]
        nearm = np.isfinite(dd_)
        iis = np.where(nearm, ii_, 0)
        hh = np.where(nearm, hid[iis], -1)
        hs = np.sort(hh, axis=1)
        nuniq = (np.diff(hs, axis=1) != 0).sum(1) + 1 - (hs[:, 0] == -1)
        k2 = nuniq >= min_holes
        if not k2.any():
            continue
        idx, dd_, iis, nearm = idx[k2], dd_[k2], iis[k2], nearm[k2]
        if method == "nn":
            w = nearm.astype(float)
            est = g[iis[:, 0]]
        elif method == "mean":
            w = nearm.astype(float)
            est = (w * g[iis]).sum(1) / w.sum(1)
        else:
            w = np.where(nearm, 1.0 / np.maximum(dd_, 0.5) ** power, 0.0)
            est = (w * g[iis]).sum(1) / w.sum(1)
        out[s + idx] = est.astype(np.float32)
    return out


def _composite_el(per_hole, H, clen, gap_fill=True, margin=None, max_grade=None):
    """Downhole composites for one element: fixed-length samples along every hole
    that assayed it, with un-assayed ground carried as zero grade.

    ``margin`` limits how far those zeros run. A technical report usually prints
    significant intercepts rather than the whole assay file, so compositing the
    entire hole at zero grade buries a 6 m intercept in 300 m of invented barren
    rock and drags the interpolated grade down with it. Scored against the filings,
    that showed up as MMP needing an extreme cut-off to reach a filed grade and then
    finding almost no tonnage there. Keeping the zeros but stopping them a search
    distance beyond the reported intervals preserves what they are for — bounding
    the deposit, since MMP has no mineralisation wireframe — without the dilution.

    Pulled out of ``build_project`` so that a metal MMP does not draw as its own
    block model can still be composited and estimated on another metal's blocks
    (see ``grade_at``) — that is what puts every metal on one deposit tonnage.

    Returns ``(segments, pts, grades, hole_ids, zone_centres)``."""
    segs_out = []          # [hole_idx, from, to, grade]
    comp_p, comp_g, comp_h, cent = [], [], [], []
    for hi, ivs in per_hole.items():
        segs = _segments(ivs, max_grade=max_grade)
        if not segs:
            continue
        h = H[hi]
        depth = max(h["depth"], segs[-1][1])
        for s in segs:
            segs_out.append([hi, round(s[0], 2), round(s[1], 2), round(s[2], 4)])
        # composites along the full hole; gaps between intercepts = 0 grade
        n = max(1, int(math.ceil(depth / clen)))
        mids = (np.arange(n) + 0.5) * clen
        mids = mids[mids < depth]
        if len(mids) == 0:
            mids = np.array([depth / 2.0])
        # A composite is the LENGTH-WEIGHTED average of everything it spans, not
        # a sample of whatever segment its midpoint happens to sit in. Taking the
        # midpoint's segment loses a vein entirely when the midpoint misses it
        # and multiplies it by clen/width when it hits: one metre of 1,000 g/t in
        # a 5 m composite scored either 0 or 5,000 g/t-metres depending on where
        # the vein sat in the hole. On narrow veins — 1 m assays, 5 m composites —
        # that is the whole deposit.
        if os.environ.get("MMP_COMPOSITE") == "midpoint":
            # the old behaviour, kept only so the change can be A/B'd honestly
            gg = np.zeros(len(mids))
            if not gap_fill:
                keep_m = np.zeros(len(mids), bool)
                for s in segs:
                    keep_m |= (mids >= s[0]) & (mids < s[1])
                mids = mids[keep_m] if keep_m.any() else mids[:1]
                gg = np.zeros(len(mids))
            for s in segs:
                m = (mids >= s[0]) & (mids < s[1])
                gg[m] = s[2]
                if not m.any():
                    mid = (s[0] + s[1]) / 2
                    j = min(len(mids) - 1, int(mid // clen))
                    gg[j] = max(gg[j], s[2] * (s[1] - s[0]) / clen)
            xyz = hole_xyz(h, mids)
            comp_p.append(xyz); comp_g.append(gg); comp_h.append(np.full(len(mids), hi))
            pos = gg > 0
            if pos.any():
                cent.append(xyz[pos].mean(0))
            continue
        bin_hi = None                    # see MMP_HOLEID below
        edges = np.arange(len(mids) + 1) * clen + (mids[0] - clen / 2.0)
        acc = np.zeros(len(mids))            # grade x metres in each composite
        cov = np.zeros(len(mids))            # metres of assay in each composite
        for s in segs:
            a, b, gv = float(s[0]), float(s[1]), float(s[2])
            if b <= edges[0] or a >= edges[-1]:
                continue
            # NOT `hi`: that is the HOLE INDEX this loop is running under, and
            # naming the last composite bin `hi` overwrote it — so every hole
            # that reached the line below carried a BIN NUMBER as its hole id.
            # `comp_h` is what tells the estimator which samples came from the
            # same hole, so `max_per_hole` has been limiting by composite bin
            # rather than by hole, and anything else keyed on `hid` was reading
            # a number that means nothing. Found when a filter on hole ids
            # removed the wrong holes and moved a client's tonnage 47%.
            lo = max(0, int(np.searchsorted(edges, a, "right") - 1))
            bin_hi = min(len(mids), int(np.searchsorted(edges, b, "left")))
            for j in range(lo, max(lo + 1, bin_hi)):
                if j >= len(mids):
                    break
                ov = min(b, edges[j + 1]) - max(a, edges[j])
                if ov > 0:
                    acc[j] += ov * gv
                    cov[j] += ov
        if gap_fill:
            # un-assayed ground inside a composite is barren, so the divisor is
            # the whole composite length — that is what the zero-fill means
            gg = acc / clen
        else:
            keep_m = cov > 0
            if not keep_m.any():
                keep_m[:1] = True
            mids = mids[keep_m]
            gg = np.divide(acc[keep_m], np.maximum(cov[keep_m], 1e-9))
        if margin and len(mids):
            near = np.zeros(len(mids), bool)
            for s in segs:
                near |= (mids >= s[0] - margin) & (mids <= s[1] + margin)
            if near.any():
                mids, gg = mids[near], gg[near]
        xyz = hole_xyz(h, mids)
        # MMP_HOLEID=bin restores the bug this replaced, so the change can be
        # A/B'd against the filed statements like every other one in this file.
        _hid = bin_hi if (os.environ.get("MMP_HOLEID") == "bin"
                          and bin_hi is not None) else hi
        comp_p.append(xyz); comp_g.append(gg); comp_h.append(np.full(len(mids), _hid))
        pos = gg > 0
        if pos.any():
            cent.append(xyz[pos].mean(0))
    return segs_out, comp_p, comp_g, comp_h, cent


# ---------------------------------------------------------------- build model
def _primary_commodity(ds):
    c = [x for x in (ds.get("commodities") or []) if x]
    return Counter(c).most_common(1)[0][0] if c else None


def auto_params(ds):
    """Where a project's parameters start before anyone adjusts them.

    1. the project's **most recent technical report** — its parent block size,
       density, composite length, search range, grade cap, reporting cut-off
       (``projects._report_params`` picks these newest-first);
    2. failing that, what is **typical for the region and commodity**, measured
       across the whole 43-101 corpus (``minemodelingpro.regional``).

    Returns ``(params, sources)``; `sources` labels each key for the model page.
    """
    out, src = {}, {}
    rp = dict(ds.get("report_params") or {})
    rfrom = ds.get("report_params_from") or {}
    for k, v in rp.items():
        if v is None:
            continue
        out[k] = v
        d = (rfrom.get(k) or {}).get("date") or ""
        src[k] = "technical report" + (f" ({d[:4]})" if len(d) >= 4 else "")
    el = _primary_commodity(ds)
    tp, label = REG.typical(ds.get("region"), el)
    for k in ("block", "density"):            # geometry/material norms only:
        if k in tp and k not in out:          # radius and composites follow the
            out[k] = tp[k]                    # project's own measured spacing
            src[k] = label
    return PARAMS.validate(out)[0], src


def _snap(v):
    std = [2, 2.5, 3, 4, 5, 6, 6.25, 8, 10, 12, 12.5, 15, 20, 25]
    return min(std, key=lambda s: abs(s - v))


MAX_BY_METAL = 24


# How MMP's drill-density tiers read against the CIM definitions. This is a
# READING, offered for context, and the distinction is not a formality: a CIM
# category is assigned by a qualified person weighing geological and grade
# continuity, sampling quality, QA/QC, density and metallurgy. Drill density is
# one input to that judgement and the only one MMP measures. So a tier may be
# compared to a category and must never be reported as one.
CIM_READING = {
    "well drilled":       ("indicated in character",
                           "several holes see each block and the nearest is close"),
    "moderately drilled": ("inferred to indicated in character",
                           "fewer holes see the block, or the nearest is further off"),
    "thinly drilled":     ("inferred at best",
                           "one hole carried most of a search out to reach it"),
}
CIM_CAVEAT = ("MMP's own drill-density tiers, read against the CIM definitions for "
              "context. A CIM category is assigned by a qualified person on "
              "continuity, QA/QC, density and metallurgy — not on drill spacing "
              "alone — so none of this is a mineral resource and none of it may be "
              "reported as one.")


def tier_rules(passes, spacing):
    """What each confidence tier actually required, in metres and holes.

    The tiers were being shown as three names and three tonnages, which tells a
    reader there is a classification and not what it means. The rule behind each
    one is already measured — a distance and a hole count — so it can simply be
    said."""
    out = []
    for i, p in enumerate(passes or []):
        name = p.get("class") if isinstance(p, dict) else CLASSES[min(i, 2)]
        gap = (p.get("max_gap_m") if isinstance(p, dict) else None)
        mh = (p.get("min_holes") if isinstance(p, dict) else None)
        ms = (p.get("min_samples") if isinstance(p, dict) else None)
        cim, why = CIM_READING.get(name, ("", ""))
        out.append({"class": name, "within_m": gap, "min_holes": mh,
                    "min_samples": ms, "cim": cim, "why": why,
                    "spacing_ratio": (round(gap / spacing, 2)
                                      if gap and spacing else None)})
    return out


def _class_grades(cls_sorted, vals_sorted, ks):
    """The average grade inside each confidence tier at each cut-off.

    Tonnes alone cannot answer the question a reader actually has, which is
    whether the well-drilled rock is the good rock."""
    if cls_sorted is None or vals_sorted is None or not len(cls_sorted):
        return None
    out = {}
    v = np.asarray(vals_sorted, float)
    v = np.where(np.isfinite(v), v, 0.0)
    for pi, name in enumerate(CLASSES, 1):
        m = (cls_sorted == pi)
        cc = np.cumsum(m.astype(np.int64))
        cs = np.cumsum(np.where(m, v, 0.0))
        row = []
        for k in ks:
            n = int(cc[k - 1]) if k > 0 else 0
            row.append(round(float(cs[k - 1]) / n, 4) if n else None)
        out[name] = row
    return out


def _class_split(cls_sorted, ks, bt):
    """Tonnes by confidence tier at each cut-off.

    A resource statement is not one number — Murray Brook is 17.5 Mt measured,
    5.6 Mt indicated and 0.1 Mt inferred — because how well a tonne is known matters
    as much as that it is there. The tier comes from which estimation pass reached
    the block (see ``_passes``)."""
    if cls_sorted is None or not len(cls_sorted):
        return None
    out = {}
    for pi, name in enumerate(CLASSES, 1):
        cc = np.cumsum((cls_sorted == pi).astype(np.int64))
        out[name] = [round(int(cc[k - 1]) * bt) if k > 0 else 0 for k in ks]
    return out


def _own_series(vals, bt, el, unit, n_cuts=26):
    """A grade-tonnage curve over the deposit's blocks, cut on one metal's grade.

    Fine enough to interpolate: the reporting-bin series is half a dozen points,
    and a filed grade falling between two of them clamped to the end of the curve
    instead of landing between them."""
    v = np.asarray(vals, float)
    ok = np.isfinite(v) & (v > 0)
    if ok.sum() < 8:
        return None
    vs = np.sort(v[ok])[::-1]
    csum = np.cumsum(vs)
    # cut-offs spread through the metal's own distribution, plus zero
    qs = np.unique(np.round(np.percentile(vs, np.linspace(0.5, 99.5, n_cuts - 1)), 5))
    cuts = np.unique(np.concatenate([[0.0], qs]))
    out_c, out_t, out_g = [], [], []
    for c in cuts:
        k = int(len(vs)) if c <= 0 else int(np.searchsorted(-vs, -c, "right"))
        if k <= 0:
            continue
        out_c.append(round(float(c), 5))
        out_t.append(round(k * bt))
        out_g.append(round(float(csum[k - 1] / k), 4))
    if len(out_c) < 3:
        return None
    return {"cuts": out_c, "tonnes": out_t, "grade": out_g}


def mem_budget_mb():
    """How much memory this process may use, as the container reports it.

    The modeller runs in a container with a hard limit and no warning before the
    kernel enforces it, so the few decisions that trade memory for completeness
    ask this rather than assuming a desktop."""
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            v = open(p).read().strip()
            if v and v != "max" and 0 < int(v) < (1 << 50):
                return int(v) / 1e6
        except Exception:
            pass
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) / 1000.0
    except Exception:
        pass
    return 2048.0


def _by_metal(primary, grids, by_el, units, key2i, H, PS, margin=None, style=None,
              med_w=None, verbose=False):
    """Every metal reported on ONE deposit tonnage.

    A deposit is a single body of rock. Estimating each metal on its own blocks
    gives each metal its own tonnage, which is wrong on its face: the rock does
    not change between metals, only the grade in it does — and whether that metal
    was assayed there at all. So this takes the primary metal's blocks as *the*
    deposit, then estimates every other metal at those same block centres
    (``grade_at``). At each cut-off the tonnage is the primary's tonnage, and each
    metal contributes a grade, a contained quantity, and the share of that tonnage
    where it was actually assayed ("coverage") — because a metal measured in a
    third of the holes cannot honestly claim the whole deposit's tonnes.

    Returns ``None`` when there is nothing to put on one basis.
    """
    gp = grids.get(primary)
    if not gp or not len(gp.get("gr", ())):
        return None
    nblk = len(gp["gr"])
    if nblk > 2_000_000:                     # a nightly build of every project must still finish
        return None
    lo, bsz, ijk, gr = gp["lo"], gp["bsz"], gp["ijk"], gp["gr"]
    bt, clen = gp["bt"], gp["clen"]
    centres = lo + (ijk.astype(np.float32) + 0.5) * np.asarray(bsz, np.float32)

    # cut-offs: the reporting bins, compact enough for a table on a phone
    el0 = units.get(primary) or "g/t"
    cuts = sorted({round(float(c), 4) for c in
                   [0.0] + list(gp.get("bins") or PS.get("bins") or []) +
                   ([float(PS["default_cutoff"])] if PS.get("default_cutoff") is not None else [])})
    if len(cuts) < 3:
        q = [float(np.percentile(gr[gr > 0], x)) for x in (50, 75, 90, 95)] if (gr > 0).any() else []
        cuts = sorted({round(c, 4) for c in cuts + q})
    cuts = cuts[:10]


    # blocks sorted by primary grade: a cut-off is then a prefix, so every metal's
    # grade and coverage at every cut-off comes out of one cumulative sum
    order = np.argsort(-gr)
    grs = gr[order]
    ks = []
    for c in cuts:
        ks.append(int((grs > 0).sum()) if c <= 0 else int(np.searchsorted(-grs, -c, "right")))
    tonnes = [round(k * bt) for k in ks]

    # Ordered by whether the metal is ore here, then by how many holes carry it —
    # counted off the columns, so ranking nineteen metals does not build nineteen
    # metals' worth of rows. Coverage alone cannot order a laboratory package:
    # every element in it was assayed on every hole.
    tbl = getattr(by_el, "table", None)
    def _rank(e):
        sig = tbl.ore_fraction(e) if tbl is not None else 1.0
        n = len(by_el.keys_of(e)) if hasattr(by_el, "keys_of") else len({x["key"] for x in by_el[e]})
        return -(n * (0.05 + sig))
    want = [primary] + sorted([e for e in by_el if e != primary], key=_rank)
    metals, order_out, by_metal_grades = {}, [], {}
    tcp = float(PS.get("top_cut_pct") or 99.5)
    # Every metal the drilling assayed is reported over the one deposit tonnage.
    # A multi-element package is most of why a client uploads their database at
    # all: the grade-tonnage table for the metal they are chasing is the point,
    # and the by-products beside it are what make the deposit worth mining. How
    # many fit is a question about this machine, not about the deposit, so it is
    # asked of the machine — a worker with a gigabyte reports fewer rather than
    # being killed halfway through reporting all of them.
    cap = PS.get("max_by_metal") or os.environ.get("MMP_MAX_BY_METAL")
    # This cap was set to 8 below 1.8 GB back when every metal's intervals were
    # dictionaries. Measured again on the columnar table at a client's scale
    # (602 holes, 910,224 intervals, 27 elements): reporting 24 metals adds
    # **0 MB** — it reuses the primary's blocks and estimates a grade at their
    # centres, so it costs time, not memory. Cutting a client to 8 metals on a
    # 1 GB box bought nothing and took away the one check that catches a wrong
    # primary metal, which has now been wrong twice (copper, then gallium).
    cap = int(cap) if cap else (MAX_BY_METAL if mem_budget_mb() >= 900 else 12)
    for el in want[:cap]:
        unit = units.get(el) or ("g/t" if el in PRECIOUS else "%")
        if el == primary:
            vals_unsorted = gr.astype(np.float64)
            vals = gr[order].astype(np.float64)
            ok = np.ones(len(vals), bool)
        else:
            per_hole = defaultdict(list)
            for x in by_el[el]:
                if x["key"] in key2i:
                    per_hole[key2i[x["key"]]].append(x)
            if len(per_hole) < 2:
                continue
            from minemodelingpro import sanity as _SAN
            _, cp, cg, ch, _ = _composite_el(per_hole, H, clen,
                                             gap_fill=PS.get("gap_fill") is not False,
                                             margin=margin,
                                             max_grade=_SAN.MAX_PLAUSIBLE.get(el.replace("Eq", "")))
            if not cp:
                continue
            pts = np.concatenate(cp); g = np.concatenate(cg); hid = np.concatenate(ch)
            if (g > 0).sum() < 3:
                continue
            top = float(np.percentile(g[g > 0], tcp)) if (g > 0).sum() > 20 else float(g.max())
            g = np.minimum(g, top)
            # The primary's own search rules, but at the last pass's tolerance: the
            # block is already inside the deposit — the primary put it there — so the
            # question for a second metal is only "is there enough data to say what
            # its grade is here", not "does this rock exist". Holding secondary
            # metals to the strict first-pass rule left them NaN on blocks the
            # deposit plainly occupies, which quietly understated every contained
            # figure and every dollar of NSR.
            o = dict(gp.get("opts") or {})
            o.update({"min_holes": 1, "min_samples": 2})
            est = grade_at(pts, g, hid, centres, params=o)
            vals_unsorted = est.astype(np.float64)
            vals = est[order].astype(np.float64)
            ok = np.isfinite(vals)
            if not ok.any():
                continue
        by_metal_grades[el] = vals_unsorted
        csum = np.cumsum(np.where(ok, vals, 0.0))
        ccnt = np.cumsum(ok.astype(np.int64))
        row = {"unit": unit, "contained_unit": contained_unit(el, unit),
               "grade": [], "contained": [], "coverage": [], "tonnes": []}
        for k in ks:
            if k <= 0:
                row["grade"].append(None); row["contained"].append(None)
                row["coverage"].append(0.0); row["tonnes"].append(0)
                continue
            n = int(ccnt[k - 1]); ssum = float(csum[k - 1])
            if n == 0:
                row["grade"].append(None); row["contained"].append(None)
                row["coverage"].append(0.0); row["tonnes"].append(0)
                continue
            gavg = ssum / n
            tn = n * bt                       # tonnes this metal was actually measured over
            row["grade"].append(round(gavg, 4))
            row["contained"].append(round(contained(tn, gavg, el, unit)))
            row["coverage"].append(round(n / k, 4))
            row["tonnes"].append(round(tn))
        if not any(v for v in row["contained"]):
            continue
        # The same deposit, selected on THIS metal.
        #
        # Every series above is cut on the primary metal's grade, which is right
        # for "what else is in the rock a copper cut-off selects" and wrong for
        # reproducing a filed statement about a second metal. Raising a lead
        # cut-off does not concentrate copper: Murray Brook's copper spans
        # 0.22-0.48% along its lead curve and can never reach the 0.51% its own
        # filing reports, so the comparison ran off the end of the curve and
        # scored a sound model at 0.004x. Copper cut on copper spans 0.37-3.01%
        # on the same blocks.
        #
        # So each metal also gets a curve over the deposit's blocks ordered by
        # its OWN grade. The tonnage is still the deposit's — one body of rock —
        # and only the selection changes.
        own = _own_series(vals_unsorted, bt, el, unit)
        if own:
            row["own"] = own
        metals[el] = row
        order_out.append(el)
    if len(metals) < 1:
        return None
    out = {"basis": primary, "basis_unit": el0, "cuts": cuts, "tonnes": tonnes,
           "density": gp.get("dens"), "tonnes_per_block": round(bt, 1),
           "order": order_out, "metals": metals,
           "classes": _class_split(gp["cls"][order] if gp.get("cls") is not None
                                   and len(gp["cls"]) == len(gr) else None, ks, bt),
           "classes_grade": _class_grades(gp["cls"][order] if gp.get("cls") is not None
                                          and len(gp["cls"]) == len(gr) else None,
                                          gr[order], ks),
           "tier_rules": tier_rules((gp.get("opts") or {}).get("passes")
                                    or (gp.get("passes")),
                                    (gp.get("opts") or {}).get("spacing_m")),
           "spacing_m": (gp.get("opts") or {}).get("spacing_m"),
           "cim_caveat": CIM_CAVEAT}
    val = _by_value(grids, by_metal_grades, order_out, units, bt, PS,
                    cls=gp.get("cls") if gp.get("cls") is not None
                    and len(gp["cls"]) == len(gr) else None, verbose=verbose)
    if val:
        out["value"] = val
    meth = _by_method(gp, by_metal_grades, order_out, units, bt,
                      val.get("_values") if val else None, cuts, H, style, med_w, PS)
    if val:
        val.pop("_values", None)          # a block-length array, not for the page
    if meth:
        out["method"] = meth
    return out


def _by_method(gp, grades, order, units, bt, value, basis_cuts, H, style, med_w, PS):
    """The same deposit split the way a company would present it: what an open pit
    could reach, and what would have to be mined from underground at a higher
    cut-off. See minemodelingpro.mining_method for why the split is geometric."""
    from minemodelingpro import mining_method as MM
    from scipy.spatial import cKDTree
    try:
        lo, bsz, ijk = gp["lo"], gp["bsz"], gp["ijk"]
        if ijk is None or not len(ijk):
            return None
        centres = lo + (ijk.astype(np.float32) + 0.5) * np.asarray(bsz, np.float32)
        # the surface above each block: the nearest collar's elevation
        cz = np.asarray([[h["x"], h["y"]] for h in H], float)
        czz = np.asarray([h["z"] for h in H], float)
        _d, idx = cKDTree(cz).query(centres[:, :2], k=1)
        is_pit, limit = MM.split(centres, czz[idx], style, med_w)
        if is_pit is None:
            return None
        # the value of each block, when there is a value model, else the basis grade
        v = value if value is not None else gp["gr"].astype(np.float64)
        cut = PS.get("value_cutoff") if value is not None else None
        if cut is None:
            cut = basis_cuts[1] if len(basis_cuts) > 1 else basis_cuts[0]
        out = {"limit_m": limit, "note": MM.describe(limit, style),
               "basis": "value" if value is not None else "grade"}
        for name, mask in (("open_pit", is_pit), ("underground", ~is_pit)):
            c = MM.cutoff_for("underground" if name == "underground" else "pit", cut)
            sel = mask & (np.asarray(v, float) >= c)
            n = int(sel.sum())
            row = {"cutoff": c, "tonnes": round(n * bt), "blocks": n, "metals": {}}
            for el in order:
                g = grades.get(el)
                if g is None:
                    continue
                gv = np.asarray(g, float)[sel]
                gv = gv[np.isfinite(gv)]
                if not len(gv):
                    continue
                unit = units.get(el) or ("g/t" if el in PRECIOUS else "%")
                gm = float(gv.mean()); tn = len(gv) * bt
                row["metals"][el] = {"grade": round(gm, 4), "unit": unit,
                                     "contained": round(contained(tn, gm, el, unit)),
                                     "contained_unit": contained_unit(el, unit),
                                     "coverage": round(len(gv) / max(n, 1), 3)}
            out[name] = row
        return out
    except Exception:
        return None


def _by_value(grids, grades, order, units, bt, PS, cls=None, verbose=False):
    """The same deposit, cut in dollars per tonne instead of on one metal's grade.

    This is the correction Murray Brook forced. P&E report 23.1 Mt there at a
    CAD$23/t NSR cut-off; MMP reported 4.8 Mt from the same drilling because it cut
    at 0.1% Cu, and copper is barely a third of that rock's value — every zinc-rich,
    copper-poor block fell out. Cut on NSR instead and the same block model reports
    21.3 Mt. Nothing about the estimate changed; the question put to it did.

    So wherever a deposit carries more than one metal worth money, the cut-off
    belongs in dollars, and ideally in the report's own formula — then MMP's tonnage
    and the published tonnage are the same measurement."""
    from minemodelingpro import nsr as NSR
    model = PS.get("nsr")
    approx = False
    if not model or not model.get("factors"):
        met = PS.get("metallurgy") or {}
        model = NSR.indicative([e for e in order], {e: units.get(e) for e in order},
                               recoveries=(met or {}).get("recoveries"))
        approx = True
    if not model:
        return None
    have = {e: g for e, g in grades.items() if g is not None}
    if sum(1 for e in model["factors"] if e in have) < 2:
        return None                           # one priced metal is a grade cut-off
    v = NSR.value(have, model)
    if v is None or not np.isfinite(v).any():
        return None
    pos = v[v > 0]
    if not len(pos):
        return None
    top = float(np.percentile(pos, 99.5))
    cuts = [0.0] + [round(float(x), 1) for x in np.linspace(top / 8.0, top * 0.75, 7)]
    cog = PS.get("value_cutoff")
    if cog:
        cuts.append(round(float(cog), 1))
    cuts = sorted({round(c, 1) for c in cuts})
    order_v = np.argsort(-v)
    vs = v[order_v]
    ks = [int((vs > 0).sum()) if c <= 0 else int(np.searchsorted(-vs, -c, "right"))
          for c in cuts]
    rows = {}
    for el in order:
        g = have.get(el)
        if g is None:
            continue
        vals = np.asarray(g, np.float64)[order_v]
        ok = np.isfinite(vals)
        csum = np.cumsum(np.where(ok, vals, 0.0)); ccnt = np.cumsum(ok.astype(np.int64))
        unit = units.get(el) or ("g/t" if el in PRECIOUS else "%")
        r = {"unit": unit, "contained_unit": contained_unit(el, unit),
             "grade": [], "contained": [], "coverage": [], "tonnes": [],
             "priced": el in model["factors"]}
        for k in ks:
            if k <= 0 or int(ccnt[k - 1]) == 0:
                r["grade"].append(None); r["contained"].append(None)
                r["coverage"].append(0.0); r["tonnes"].append(0); continue
            n = int(ccnt[k - 1]); gavg = float(csum[k - 1]) / n; tn = n * bt
            r["grade"].append(round(gavg, 4))
            r["contained"].append(round(contained(tn, gavg, el, unit)))
            r["coverage"].append(round(n / k, 4))
            r["tonnes"].append(round(tn))
        rows[el] = r
    nsr_avg = []
    for k in ks:
        nsr_avg.append(round(float(vs[:k].mean()), 2) if k > 0 else None)
    return {"_values": v, "currency": model.get("currency") or "$", "formula": NSR.describe(model),
            "classes": _class_split(cls[order_v] if cls is not None else None, ks, bt),
            "factors": model["factors"], "approximate": bool(approx or model.get("approximate")),
            "covers": NSR.covered(have, model), "source": model.get("source"),
            "cuts": cuts, "tonnes": [round(k * bt) for k in ks], "nsr": nsr_avg,
            "cutoff": round(float(cog), 1) if cog else None,
            "order": [e for e in order if e in rows], "metals": rows}


def _rss_mb():
    """This process's resident size. Cheap enough to read at every phase, and
    the only number that says whether the modeller fits in the box it has."""
    try:
        for ln in open("/proc/self/status"):
            if ln.startswith("VmRSS:"):
                return int(ln.split()[1]) / 1024.0
    except Exception:
        pass
    return 0.0


class Phases:
    """Where a build's minutes went, in a form the project card can show.

    "Why is this taking nine minutes" was unanswerable from outside: the log said
    only how many blocks came out. Profiled at a client's scale (602 holes,
    915,040 intervals, 27 elements) the answer is roughly 40% the per-metal
    table, 40% the block estimation and 20% compositing — but that is this
    deposit on this day, and the point of the timer is that it never has to be
    guessed again."""

    def __init__(self):
        self.t = {}
        self.mb = {}
        self._t0 = time.time()
        self._m0 = _rss_mb()
        self.start_mb = self._m0

    def mark(self, name):
        now, m = time.time(), _rss_mb()
        self.t[name] = self.t.get(name, 0.0) + (now - self._t0)
        # what this phase ADDED and did not give back — the number that decides
        # whether a 1 GB container survives
        self.mb[name] = max(self.mb.get(name, 0.0), m - self._m0)
        self._t0, self._m0 = now, m

    def summary(self, top=5):
        if not self.t:
            return ""
        total = sum(self.t.values())
        rows = sorted(self.t.items(), key=lambda kv: -kv[1])[:top]
        return "%.0fs: " % total + ", ".join("%s %.0fs" % (k, v) for k, v in rows if v >= 0.5)



def _mine_width(PS=None):
    """The minimum mining width this build used — the project's, else the default.

    `veins.build` scopes the module constant for the duration of a build and puts
    it back, so asking the module afterwards reports the default however the
    project was set. The page then said 2 m while the shape had been opened to 4,
    which is the kind of quiet disagreement between a number and a picture that
    this file keeps having to fix."""
    try:
        w = (PS or {}).get("mine_width_m")
        if w and float(w) > 0:
            return float(w)
    except Exception:
        pass
    try:
        from minemodelingpro import veins as _V
        return float(_V.MINE_WIDTH_M)
    except Exception:
        return None


def _pack_solid(dom_mesh, max_tris):
    """A set of per-body meshes, quantised the way the page reads them.

    The same packing the geological surface gets — sorted by body and, within a
    body, by vein, so either can be drawn alone, and thinned evenly rather than
    truncated so no body falls off the end of the sort.
    """
    MV = np.concatenate([m[0] for m in dom_mesh])
    FA, ZS, VS, off = [], [], [], 0
    for v, f, zid, fv in dom_mesh:
        FA.append(np.asarray(f, np.int64) + off)
        ZS.append(np.full(len(f), zid, np.int32))
        VS.append(np.asarray(fv, np.int32))
        off += len(v)
    FA = np.concatenate(FA); ZS = np.concatenate(ZS); VS = np.concatenate(VS)
    o = np.lexsort((VS, ZS))
    FA, ZS, VS = FA[o], ZS[o], VS[o]
    dropped = 0
    if len(FA) > max_tris:
        take = np.linspace(0, len(FA) - 1, max_tris).astype(int)
        dropped = int(len(FA) - len(take))
        FA, ZS, VS = FA[take], ZS[take], VS[take]
    used, flat = np.unique(FA.ravel(), return_inverse=True)
    MV, FA = MV[used], flat.reshape(-1, 3)
    lo3 = MV.min(0)
    sc = np.maximum(MV.max(0) - lo3, 1e-6) / 65535.0
    QV = np.clip(np.round((MV - lo3) / sc), 0, 65535).astype(np.uint16)

    def _runs(key, extra=None):
        out, i = [], 0
        while i < len(key):
            j = i
            while j < len(key) and key[j] == key[i]:
                j += 1
            g = {"id": int(key[i]), "start": int(i * 3), "count": int((j - i) * 3)}
            if extra is not None:
                g["body"] = int(extra[i])
            out.append(g)
            i = j
        return out

    wide = len(MV) > 65535
    return {"origin": [round(float(x), 3) for x in lo3],
            "scale": [float(x) for x in sc],
            "v": _b64(QV), "nv": int(len(MV)),
            "f": _b64(FA.astype(np.uint32 if wide else np.uint16)),
            "wide": bool(wide), "tris": int(len(FA)), "dropped": dropped,
            "bodies": int(len({g["id"] for g in _runs(ZS)})),
            "groups": _runs(ZS), "veins": _runs(VS, ZS)}


def surface_payload(dom_mesh, dom_cont, dom_vparts, dom_thick, dom_method,
                    dom_mesh_mine=None, mine_vol=None, mine_width=None):
    """The body's geometry as the page receives it.

    Lifted out of build_project so it can be exercised on its own: it is the
    only place that decides how triangles and contacts are grouped — by body,
    and within a body by vein — and that grouping is what lets a reader show
    one vein of nine. The page-level checks for it were running over committed
    pages, and no committed page carries a surface yet, so they were checking
    nothing. `dom_mesh` is (verts, faces, body id, face->vein), `dom_cont` is
    (hangingwall, footwall, body id, contact->vein).
    """
    MV = np.concatenate([m[0] for m in dom_mesh])
    FA, ZS, VS, off = [], [], [], 0
    for v, f, zid, fv in dom_mesh:
        FA.append(np.asarray(f, np.int64) + off)
        ZS.append(np.full(len(f), zid, np.int32))
        VS.append(np.asarray(fv, np.int32))
        off += len(v)
    FA = np.concatenate(FA)
    ZS = np.concatenate(ZS)
    VS = np.concatenate(VS)
    # Triangles grouped by body and, within a body, by vein, so
    # either can be drawn alone. The sort carries the vein tag
    # with it and the groups are read back off the sorted arrays
    # AFTER thinning — the thinning drops faces, so any boundary
    # worked out before it would be pointing at the wrong ones.
    ordr = np.lexsort((VS, ZS))
    FA, ZS, VS = FA[ordr], ZS[ordr], VS[ordr]
    dropped = 0
    if len(FA) > SURFACE_MAX_TRIS:
        # thin evenly within each body rather than truncating,
        # which would drop whole bodies off the end of the sort
        take = np.linspace(0, len(FA) - 1, SURFACE_MAX_TRIS).astype(int)
        dropped = int(len(FA) - len(take))
        FA, ZS, VS = FA[take], ZS[take], VS[take]
    used, flat = np.unique(FA.ravel(), return_inverse=True)
    MV, FA = MV[used], flat.reshape(-1, 3)
    lo3, hi3 = MV.min(0), MV.max(0)
    sc = np.maximum(hi3 - lo3, 1e-6) / 65535.0
    QV = np.clip(np.round((MV - lo3) / sc), 0, 65535).astype(np.uint16)

    def _runs(key, extra=None):
        """Contiguous runs of `key`, as draw ranges in indices."""
        out, i = [], 0
        while i < len(key):
            j = i
            while j < len(key) and key[j] == key[i]:
                j += 1
            g = {"id": int(key[i]), "start": int(i * 3),
                 "count": int((j - i) * 3)}
            if extra is not None:
                g["body"] = int(extra[i])
            out.append(g)
            i = j
        return out

    groups = _runs(ZS)
    veins = _runs(VS, ZS)
    wide = len(MV) > 65535
    out = {
        "origin": [round(float(x), 3) for x in lo3],
        "scale": [float(x) for x in sc],
        "v": _b64(QV), "nv": int(len(MV)),
        "f": _b64(FA.astype(np.uint32 if wide else np.uint16)),
        "wide": bool(wide),
        "tris": int(len(FA)),
        "dropped": dropped,
        "bodies": int(len(groups)),
        "groups": groups,
        # one entry per vein, in the same draw-range form, with
        # the body it sits in. A body of one vein still gets
        # one, so the page needs no special case.
        "veins": veins,
        "vein_info": [q for q in dom_vparts
                      if q["id"] in {g["id"] for g in veins}],
    }
    # a caller that predates a method simply has no count for it
    dm = {"vein": 0, "alpha": 0, "implicit": 0}
    dm.update(dom_method or {})
    out["method"] = max(dm, key=lambda k: dm[k])
    out["from_veins"] = int(dm["vein"])
    out["from_implicit"] = int(dm["implicit"])
    if dom_thick:
        tv = np.concatenate(dom_thick)
        out["thickness_m"] = {
            "n": int(len(tv)), "min": round(float(tv.min()), 1),
            "median": round(float(np.median(tv)), 1),
            "max": round(float(tv.max()), 1)}
    # ---- the contacts the surface is held by
    # A surface with nothing on it reads as a guess everywhere.
    # These are the measured wall positions: hangingwall and
    # footwall, one pair per intercept, grouped by body so a
    # single vein can be shown with its own control points.
    if dom_cont:
        CV, CZ, CW = [], [], []
        for hw, fw, zid, cvn in dom_cont:
            n = min(len(hw), len(fw))
            if not n:
                continue
            pair = np.empty((n * 2, 3), float)
            pair[0::2] = hw[:n]
            pair[1::2] = fw[:n]
            CV.append(pair)
            CZ.append(np.full(n * 2, zid, np.int32))
            # a wall and its partner belong to the same vein
            cw = (np.asarray(cvn, np.int32)[:n] if cvn is not None
                  and len(cvn) >= n else np.zeros(n, np.int32))
            CW.append(np.repeat(cw, 2))
        if CV:
            CV = np.concatenate(CV)
            CZ = np.concatenate(CZ)
            CW = np.concatenate(CW)
            # by body, then by vein, matching the triangles. A
            # contact belonging to no built vein sorts last
            # under -1 and is still drawn: it was measured.
            o = np.lexsort((CW, CZ))
            CV, CZ, CW = CV[o], CZ[o], CW[o]
            if len(CV) > CONTACT_MAX_PTS:
                # thin in pairs, so a wall never loses its partner
                k = np.linspace(0, len(CV) // 2 - 1,
                                CONTACT_MAX_PTS // 2).astype(int)
                k = np.stack([k * 2, k * 2 + 1], 1).ravel()
                CV, CZ, CW = CV[k], CZ[k], CW[k]
            clo, chi = CV.min(0), CV.max(0)
            csc = np.maximum(chi - clo, 1e-6) / 65535.0

            def _cruns(key):
                out, i = [], 0
                while i < len(key):
                    j = i
                    while j < len(key) and key[j] == key[i]:
                        j += 1
                    out.append({"id": int(key[i]), "start": int(i),
                                "count": int(j - i)})
                    i = j
                return out

            out["contacts"] = {
                "origin": [round(float(x), 3) for x in clo],
                "scale": [float(x) for x in csc],
                "p": _b64(np.clip(np.round((CV - clo) / csc), 0,
                                  65535).astype(np.uint16)),
                "n": int(len(CV)), "groups": _cruns(CZ),
                "veins": _cruns(CW)}
    # ---- the mining shape
    # The vein opened out to the narrowest width a stope can be taken at. It is
    # a SEPARATE solid, carried beside the geological one rather than replacing
    # it, because "what the rock is" and "what would be mined" are different
    # questions and a reader has to be able to see them apart.
    if dom_mesh_mine:
        try:
            out["mine"] = _pack_solid(dom_mesh_mine, SURFACE_MAX_TRIS)
            if mine_width:
                out["mine"]["width_m"] = round(float(mine_width), 2)
            if mine_vol and float(mine_vol[0] or 0) > 0:
                vo, vm = float(mine_vol[0]), float(mine_vol[1])
                out["mine"]["vol_ore_m3"] = round(vo, 1)
                out["mine"]["vol_mine_m3"] = round(vm, 1)
                out["mine"]["dilution_pct"] = round(100.0 * (vm - vo) / vo, 1)
        except Exception:
            out.pop("mine", None)
    return out

def build_project(ds, max_elements=3, verbose=False, settings=None):
    """Build one project model. `settings` (or data/keep/mmp_model_params.json via
    the project slug, or ds["params"] from an imported dataset) overrides any of
    the data-driven defaults — see minemodelingpro.params."""
    # The region chooses the block size and the bulk density whenever no report
    # states them (auto_params -> regional), so it has to be the region the
    # drilling is actually IN. It was read off the dataset here and then
    # recomputed from the coordinates nine hundred lines later, at output time,
    # and the two disagreed: a silver camp at Cobalt, Ontario was modelled on a
    # block size and density "typical for deposits in British Columbia" and then
    # labelled Ontario on the page. Resolve it once, from the coordinates,
    # before anything reads it.
    fr = ds["frame"]
    region = ds.get("region")
    _la, _lo = fr.get("lat0"), fr.get("lon0")
    if _la is not None and _lo is not None:
        try:
            from minemodelingpro import terrain as _t
            region = _t.region_of(_la, _lo) or region
        except Exception:
            pass
    if region and region != ds.get("region"):
        ds = {**ds, "region": region}
    base, base_src = auto_params(ds)
    PS, PORIGIN = PARAMS.layered(ds.get("slug"), base=base,
                                 extra={**(ds.get("params") or {}), **(settings or {})})
    max_elements = int(PS.get("max_elements") or max_elements)
    holes = [h for h in ds["holes"].values() if h.get("_ok")]
    if not holes:
        raise ValueError("no located holes")
    key2i = {h["key"]: i for i, h in enumerate(holes)}
    # --- intervals by element (only those on located holes)
    # The rows stay in columns and are built into row objects one element at a
    # time, as the estimator asks for them. by_el answers exactly as the
    # dictionary of lists it replaces did.
    from minemodelingpro.ivtable import Intervals, ByElement
    PH = Phases()
    table = Intervals.coerce(ds["intervals"])
    table.restrict_keys(set(key2i))
    by_el = ByElement(table)
    units = {e: (table.unit_of(e) or ("g/t" if e in PRECIOUS else "%")) for e in table.elements()}
    if not by_el:
        raise ValueError("no intervals on located holes")
    # repair or drop grades that cannot be true before they reach a model: a column
    # of parts per million read as per cent sets the grade, the cut-off, the cap and
    # the tonnage, all wrong, and nothing downstream can tell
    from minemodelingpro import sanity as SANITY
    integrity, _dropped = SANITY.fix_table(table, verbose=verbose)
    for _el in _dropped:
        units.pop(_el, None)
    if not by_el:
        raise ValueError("every element's grades were impossible for their unit")
    # primary element: the published resource's commodity when known, else most data
    res_unit = next((r.get("contained_unit") for r in ds.get("resources") or []), None)
    res_el = next((r.get("element") for r in ds.get("resources") or [] if r.get("element")), None)

    def score(el):
        n = len(table.keys_of(el))
        # A laboratory package assays every element on every hole, so counting
        # holes ties them all and the generic priority list decides — which is how
        # a silver mine came to be reported in copper. What breaks the tie is
        # whether the metal ever reaches a grade worth mining here.
        sig = table.ore_fraction(el)
        pri = ELEMENT_PRIORITY.index(el) if el in ELEMENT_PRIORITY else 50
        bonus = 0
        if res_unit == "oz" and el in ("Au", "Ag"):
            bonus = 1.5
        if res_unit == "lb" and el in LB_METALS:
            bonus = 1.3
        if res_el and el == res_el:
            bonus = 2.5
        elif el in (ds.get("commodities") or []):
            bonus = max(bonus, 2.0)
        if el.endswith("Eq"):
            bonus = 0.6
        return n * (0.05 + sig) * (bonus or 1.0) - pri * 0.01
    els = sorted([e for e in by_el if by_el.count(e) >= 4], key=score, reverse=True)[:max_elements]
    if not els:
        els = sorted(by_el, key=score, reverse=True)[:1]
    if PS.get("elements"):                      # explicit element list from project settings
        want = [e for e in PS["elements"] if e in by_el]
        if want:
            els = want[:max_elements]

    # --- collar elevations / depths
    geo = fr["kind"] == "geo"
    lat0, lon0 = fr.get("lat0"), fr.get("lon0")
    dem_z = [None] * len(holes)
    if geo:
        try:
            from minemodelingpro import terrain
            lats = [lat0 + h["y"] / fr["mN"] for h in holes]
            lons = [lon0 + h["x"] / fr["mE"] for h in holes]
            span = max(np.ptp([h["x"] for h in holes]), np.ptp([h["y"] for h in holes]), 200)
            zz = terrain.zoom_for(max(span / 150, 10), lat0)
            dz = terrain.elevations(lats, lons, max(zz, 13))
            dem_z = [None if not np.isfinite(v) else float(v) for v in dz]
        except Exception as e:
            if verbose:
                print("  dem collars failed", e)
    max_to = defaultdict(float, table.max_to_by_key())
    zs_known = [h.get("z") for h in holes if h.get("z") is not None]
    zfallback = float(np.median(zs_known)) if zs_known else 0.0
    H = []
    for i, h in enumerate(holes):
        z = h.get("z")
        dz = dem_z[i]
        if dz is not None and (z is None or abs(z - dz) > 150):
            z = dz
        if z is None:
            z = zfallback
        mt = max_to.get(h["key"], 0.0)
        d = h.get("depth")
        if d is None or d > 3000 or d < mt or (mt > 0 and d > mt * 6 and d > 800):
            d = mt * 1.04 + 2 if mt > 0 else (d if d and d <= 3000 else 0.0)
        dip = h.get("dip")
        if dip is not None and dip > 0:
            dip = -dip
        rec = {"id": str(h["id"]), "x": float(h["x"]), "y": float(h["y"]), "z": float(z),
               "az": h.get("az") if h.get("az") is not None else 0.0,
               "dip": dip if dip is not None else -90.0, "depth": float(d), "key": h["key"],
               "src": sorted(h.get("src") or [])}
        sv = h.get("survey") or []
        if sv:
            # a collar table of x/y/z alone says nothing about where the hole went;
            # the shallowest survey station does, even when it is the only one
            rec["depth"] = max(rec["depth"], max(s_[0] for s_ in sv))
            if h.get("az") is None:
                rec["az"] = sv[0][1]
            if h.get("dip") is None:
                rec["dip"] = sv[0][2]
            if len(sv) >= 2:
                rec["path"] = min_curve([(0.0, rec["az"], rec["dip"])]
                                        + [s_ for s_ in sv if s_[0] > 0], rec["depth"])
        H.append(rec)
    # --- holes that tested SURFACE MATERIAL, not rock in place
    #
    # A tailings or waste pile sitting on the property is a real thing with a
    # real grade, and it is not part of an in-situ resource. Blended in, it
    # quietly moves the tonnage and the grade of a number someone is going to
    # put in front of a client. Measured on a 602-hole Cobalt-camp property:
    # 101 holes prefixed LT, every one of them 0.0 to 4.6 m deep against a
    # 180 m median for the other 501, carrying 10.5% of the metal above
    # cut-off at 25.2 g/t where the deposit averages 33.
    #
    # Which holes those are is a question only the owner of the data can
    # answer, so it is a project parameter and never a guess: `surface_holes`
    # is a list of hole-id prefixes or exact ids, matched case-insensitively.
    # The holes stay on the page as drilling — they were drilled, and hiding
    # them would be its own lie — but their composites do not reach the
    # estimator, so the in-situ model is in-situ.
    _surf_pat = [str(x).strip().upper() for x in (PS.get("surface_holes") or [])
                 if str(x).strip()]
    surf_hole = np.zeros(len(H), bool)
    if _surf_pat:
        for _i, _h in enumerate(H):
            _id = str(_h.get("id") or "").upper()
            if any(_id == q or _id.startswith(q) for q in _surf_pat):
                surf_hole[_i] = True

    # --- recentre the frame on the drilling
    cx = float(np.median([h["x"] for h in H])); cy = float(np.median([h["y"] for h in H]))
    for h in H:
        h["x"] -= cx; h["y"] -= cy
    if geo:
        lat0 = lat0 + cy / fr["mN"]; lon0 = lon0 + cx / fr["mE"]

    # ---- what kind of deposit is this? Settle it before anything that depends on
    # it, because the style sets the density, how far mineralisation is carried from
    # an intercept, and how big a block may be. Treating a 1 m vein as a bulk body
    # invented tonnage and destroyed grade in the same step.
    from minemodelingpro import deposit_style as DSTY
    _pe = els[0] if els else next(iter(by_el), None)
    _iv = by_el.get(_pe) or []
    _w = [float(x["to"]) - float(x["from"]) for x in _iv
          if x.get("to") is not None and x.get("from") is not None]
    _g = [float(x.get("grade") or 0) for x in _iv]
    _from_report = (ds.get("report_params") or {}).get("deposit_style")
    _stated = PS.get("deposit_style") or _from_report
    _suite = set(by_el) | {e for r in (ds.get("sources") or []) for e in (r.get("suite") or [])} \
        | set(ds.get("suite") or [])
    # What the suite is EVIDENCE of is a different question from what is in it. A
    # modern lab package reports phosphorus on every sample, and "P2O5 is present"
    # returned sedimentary phosphate for a silver-cobalt vein property — the same
    # presence-not-grade mistake that made background gallium the primary metal.
    # An element only speaks to the deposit type where it reaches a grade worth
    # mining; one we hold no assays for cannot be checked and is left to speak.
    _ore_suite = {e for e in _suite
                  if e not in by_el or table.ore_fraction(e) > 0}
    skey, sdef, swhy, sconf = DSTY.classify(_w, _g, _ore_suite or _suite, stated=_stated,
                                            nearby=ds.get("nearby_style"))
    # PORIGIN says where the value came from: "auto" means the report supplied it,
    # anything else means a person set it for this project
    if _stated and skey == _from_report and PORIGIN.get("deposit_style", "auto") == "auto":
        # it came from the technical report's own words, which is evidence, not a
        # hand setting — the page says which, so the distinction has to be right
        sconf, swhy = "report", f"the technical report describes a {sdef['label']}"
    med_w = float(np.median([x for x in _w if x > 0])) if any(x > 0 for x in _w) else None
    mean_by_el = {}
    for _e in table.elements():
        _g = table.grades(_e)
        _g = _g[np.isfinite(_g) & (_g > 0)]
        if len(_g):
            mean_by_el[_e] = round(float(np.mean(_g)), 4)
    style_info = DSTY.describe(skey, swhy, sconf)

    # how far the zero-filled gaps may run past a reported intercept. One drill
    # spacing suits a massive sulphide lens; for a vein it inflates the modelled
    # volume by the ratio of the spacing to the vein width, which is where the
    # worst errors measured against filed statements came from.
    collar_sp = _spacing([[h["x"], h["y"]] for h in H])
    gap_margin = (float(PS["gap_fill_margin_m"]) if PS.get("gap_fill_margin_m")
                  else DSTY.halo_for(skey, med_w, collar_sp))
    style_info["halo_m"] = gap_margin
    if PS.get("dip") is not None and PS.get("dip_direction") is not None:
        style_info["trend"] = {"dip": PS.get("dip"), "dip_direction": PS.get("dip_direction"),
                               "plunge": PS.get("plunge") or 0.0,
                               "source": "set for this project"}
    style_info["median_intercept_m"] = round(med_w, 2) if med_w else None

    # --- per element: segments, composites, blocks, GT curve
    elements = {}
    grids = {}
    for el in els:
        unit = units.get(el) or "g/t"
        per_hole = defaultdict(list)
        for x in by_el[el]:
            per_hole[key2i[x["key"]]].append(x)
        # block size: whoever set it (see auto_params for where it starts), and
        # failing that one the deposit's own bodies can contain
        blk = PS.get("block") or DSTY.block_for(skey, med_w) or DEFAULT_BLOCK.get(el) or [10, 10, 5]
        blk = [float(v) for v in blk]
        clen = float(PS.get("composite_m") or max(1.0, min(blk[2], 5.0)))
        segs_out, comp_p, comp_g, comp_h, cent = _composite_el(
            per_hole, H, clen, gap_fill=PS.get("gap_fill") is not False,
            margin=gap_margin, max_grade=SANITY.MAX_PLAUSIBLE.get(el.replace("Eq", "")))
        if not segs_out:
            continue
        grades = [s[3] for s in segs_out]
        bins = [float(b) for b in PS["bins"]] if (PS.get("bins") and el == els[0]) else bins_for(el, grades)
        el_out = {"unit": unit, "bins": bins, "colors": PALETTE[:len(bins) + 1][-(len(bins) + 1):]
                  if len(bins) + 1 <= len(PALETTE) else PALETTE,
                  "segments": segs_out, "n_holes": len(per_hole),
                  "stats": {"max": round(float(np.max(grades)), 3),
                            "mean": round(float(np.mean(grades)), 3),
                            "p50": round(float(np.median(grades)), 3)}}
        # colours: map bins onto the palette evenly (low = blue, high = magenta)
        nb = len(bins)
        idx = np.linspace(0, len(PALETTE) - 1, nb).round().astype(int)
        el_out["colors"] = [PALETTE[i] for i in idx]
        n_assayed_holes = len([c for c in comp_p if len(c)])
        if n_assayed_holes >= 4 and len(cent) >= 3:
            pts = np.concatenate(comp_p); g = np.concatenate(comp_g); hid = np.concatenate(comp_h)
            if surf_hole.any():
                _k = ~surf_hole[np.clip(hid, 0, len(surf_hole) - 1)]
                if _k.sum() >= 8:            # never estimate off nothing
                    pts, g, hid = pts[_k], g[_k], hid[_k]
                    # `cent` is appended only for holes that carried grade, so
                    # it is NOT indexed by hole — rebuilding it from what is
                    # left is the only filter that cannot silently misalign.
                    cent = [pts[(hid == _h) & (g > 0)].mean(0)
                            for _h in np.unique(hid)
                            if ((hid == _h) & (g > 0)).any()]
                    _nsurf = int(surf_hole.sum())
                    if el == els[0]:
                        integrity.append({
                            "level": "repaired", "element": el,
                            "message": (f"{_nsurf} hole"
                                        f"{'s' if _nsurf != 1 else ''} named as "
                                        "surface material were excluded from the "
                                        "in-situ estimate; they are still drawn")})
            tcp = float(PS.get("top_cut_pct") or 99.5)
            # The percentile is taken over the MINERALISED samples, not over every
            # assay in the file — see sanity.cap_grade. MMP_TOPCUT=all restores
            # the old population so the two stay measurable against each other.
            _capnote = None
            if PS.get("top_cut") is not None:
                top = float(PS["top_cut"])
            elif (g > 0).sum() > 20:
                if (os.environ.get("MMP_TOPCUT") or "").lower() == "all":
                    top = float(np.percentile(g[g > 0], tcp))
                else:
                    top, _capnote = SANITY.cap_grade(
                        el, g, unit, pct=tcp,
                        cutoff=PS.get("mining_cutoff") or el_out.get("default_cutoff"))
                    top = float(top if top else np.percentile(g[g > 0], tcp))
            else:
                top = float(g.max())
            top, _capwhy = SANITY.top_cut_floor(g[g > 0], top)
            if _capwhy:
                integrity.append({"level": "repaired", "element": el, "message": _capwhy})
            if _capnote:
                integrity.append({"level": "check", "element": el,
                                  "message": el + ": " + _capnote})
            # HOW MUCH METAL MAY A CAP TAKE? A cap that truncates a third of the
            # deposit's silver is not trimming outliers, it is modelling a
            # different deposit — and no percentile fixes that, because the fault
            # is truncation itself when the high grade is a second population.
            _abandoned = False
            if PS.get("top_cut") is None:
                _newtop, _guard = SANITY.cap_metal_guard(g, None, top)
                if _guard:
                    integrity.append({"level": "check", "element": el,
                                      "message": el + ": " + _guard})
                if _newtop is None:
                    top = float(np.max(g[np.isfinite(g)])) if np.isfinite(g).any() else top
                    _abandoned = True
                else:
                    top = float(_newtop)
            # A second population left uncapped must still not be smeared across
            # the property, so restriction takes over the job the cap was doing
            # badly: full grade close in, the ordinary population's ceiling
            # beyond. Only when the project has not set it itself.
            if _abandoned and PS.get("outlier_restrict_m") is None:
                _auto = _restrict_distance(sdef)
                PS = dict(PS); PS["outlier_restrict_m"] = round(_auto, 1)
                integrity.append({
                    "level": "check", "element": el,
                    "message": (f"{el}: outlier restriction switched on at "
                                f"{_auto:.0f} m, so the uncapped high grade "
                                f"informs its own vein at full value and the "
                                f"ordinary population's ceiling beyond it")})
            # WHAT THE CAP TAKES AWAY, said out loud.
            #
            # Capping every composite at the 99.5th percentile is standard and
            # protects a disseminated estimate from a handful of outliers. On a
            # bonanza vein it does something else entirely, because there the high
            # grade IS the deposit: measured on built models, capping costs a
            # porphyry 1.4% of its metal and Huajoto's narrow vein system 37.2% —
            # six composites out of 1,048. Nothing said so. A reader looking at a
            # 2.70 Moz headline beside an 89,125 g/t assay could not tell that the
            # estimator never saw that number.
            g_raw = g
            g = np.minimum(g, top)
            _m_raw = float(g_raw[g_raw > 0].sum())
            _m_cap = float(g[g > 0].sum())
            cap_n = int((g_raw > top).sum())
            cap_loss = (1.0 - _m_cap / _m_raw) if _m_raw > 0 else 0.0
            if cap_n and cap_loss >= 0.02:
                integrity.append({
                    "level": "check", "element": el,
                    "message": (f"{el}: the grade cap at {top:,.1f} {unit} holds "
                                f"{cap_n} composite(s) down and removes "
                                f"{100 * cap_loss:.1f}% of the {el} the assays "
                                f"report. On a bonanza vein that is the orebody, "
                                f"not an outlier — set 'top_cut', or set "
                                f"'outlier_restrict_m' to keep the high grade "
                                f"close to where it was measured")})
            # A CAP THAT STAYS INSIDE ITS BUDGET IS STILL DELETING AN OREBODY.
            #
            # cap_metal_guard refuses a cap that would remove more than a tenth
            # of the contained metal, and that ceiling did its job: Langis caps
            # at 8,818 g/t and removes exactly 10%. But "inside the budget" is
            # not the same as "trimming outliers" — ten per cent of the silver,
            # taken off the samples that carry the vein, is the deposit being
            # modelled smaller than it was drilled. The message above has been
            # telling a READER to set outlier_restrict_m; there is no reason the
            # build cannot act on its own advice.
            #
            # So when the cap is doing real work, restriction takes over the part
            # of the job truncation does badly: the high-grade composite informs
            # its own vein at its measured value and the ordinary population's
            # ceiling beyond it. The metal stays in the model and stays local.
            # Only when the project has not set either knob itself — a stated
            # top_cut is the qualified person's decision and is left alone.
            if (cap_n and cap_loss >= RESTRICT_WHEN_CAP_TAKES
                    and PS.get("outlier_restrict_m") is None
                    and PS.get("top_cut") is None
                    and (os.environ.get("MMP_RESTRICT") or "").lower() != "off"):
                _auto = _restrict_distance(sdef)
                PS = dict(PS); PS["outlier_restrict_m"] = round(_auto, 1)
                integrity.append({
                    "level": "check", "element": el,
                    "message": (f"{el}: the cap removes {100 * cap_loss:.1f}% of "
                                f"the {el} assayed, so outlier restriction is "
                                f"switched on at {_auto:.0f} m — the high grade "
                                f"informs its own vein at the value measured and "
                                f"the cap only beyond that reach")})
            spacing = float(PS.get("spacing_m") or _spacing(cent))
            eopts = dict(PS)
            eopts.setdefault("anisotropy", sdef.get("anisotropy"))
            # OUTLIER RESTRICTION, the alternative to flattening the peak.
            #
            # A hard cap answers "this sample must not run away with the deposit"
            # by deleting the metal. Restriction answers the same question by
            # limiting how FAR the metal travels: within `outlier_restrict_m` a
            # high-grade composite informs the estimate at its full measured
            # value, and beyond it at the cap. The bonanza enriches its own vein
            # instead of being smeared across the property or thrown away.
            eopts["grades_uncapped"] = g_raw
            eopts["top_cut"] = top
            eopts["outlier_restrict_m"] = float(PS.get("outlier_restrict_m") or 0.0)
            # a stated structural trend, if the project carries one
            eopts["trend"] = {k: PS.get(k) for k in ("dip", "dip_direction", "plunge")} \
                if PS.get("dip") is not None and PS.get("dip_direction") is not None else None
            # The deposit's own wireframe: a surface (or, for a body with no
            # plane to it, a solid) through the mineralised intercepts, inflated
            # to the thickness those intercepts show, so the ground a geologist
            # would draw a body through is inside the model instead of falling
            # outside every search.
            #
            # It took four measured corrections to earn its place. It replaced the
            # composite reach instead of extending it; then membership was never
            # the binding constraint; then the link reach was measured on composite
            # spacing rather than on the distance between the intercepts being
            # linked; and finally — the one that mattered — it joined intercepts
            # with LINES, and a line has no area. Three holes define a patch of
            # ground, not two, so inflating a line gave a sleeve a few metres wide
            # that added nothing to a model whose composites already carried that
            # halo. Triangulating a surface through the intercepts instead moved
            # every project with a filed statement towards its filed tonnage and
            # none away: Aurmac 0.83 -> 1.01, Empire 0.89 -> 1.07, Murray Brook
            # 0.70 -> 0.74, and the median distance from the filed figure from
            # 0.391 to 0.371.
            #
            # Where a project publishes five mineralised intercepts of a six
            # hundred million tonne deposit it still adds nothing, and that is
            # correct: the alpha criterion drops any patch wider than the drill
            # pattern rather than closing the body over ground nobody has tested.
            # What those projects need is more drilling in the model, not a longer
            # reach in the estimator.
            from minemodelingpro import domain as DOM
            from minemodelingpro import zones as ZON
            zone_pts, zone_lab, zone_list = None, None, []
            # how far this deposit's own kind of filing carries grade between holes
            el_reach = float(PS.get("max_gap_m") or PS.get("reach_m") or
                             reach_for_style(skey, spacing, max(blk)))
            # `dom_surf` marks which domain points came from a real surface, and
            # it was only ever bound inside the zoned branch — so an element that
            # took any other path reached the estimator call with the name
            # undefined and the build died with UnboundLocalError. Initialised
            # with its siblings: no surface flags is "I don't know", not a crash.
            dom_pts, dom_info, dom_zone, dom_surf = (None, None, None, None)
            dom_mesh = []
            dom_mesh_mine = []
            dom_mine_pts = []
            dom_mine_vol = [0.0, 0.0]        # ore m3, mined m3
            dom_body_vol = [0.0, 0]          # true body m3, bodies with no solid
            dom_vol_how = {}                 # how each body's volume was obtained
            dom_cont = []
            dom_vparts = []
            dom_vseq = [0]          # vein ids run across the whole element

            dom_thick = []
            dom_method = {"vein": 0, "alpha": 0, "implicit": 0}

            def _keep_mesh(inf, zid):
                """Lift a body's geometry out of its info block, under its own id.

                A body is frequently several veins, and the vein is the thing a
                geologist reads — so each face and each contact also carries
                WHICH vein it belongs to. The ids are made unique across the
                element here rather than inside the builder, which only ever
                sees one body at a time.
                """
                mv = (inf or {}).pop("_mesh", None)
                mvm = (inf or {}).pop("_mesh_mine", None)
                fvm = (inf or {}).pop("_face_vein_mine", None)
                pmine = (inf or {}).pop("_pts_mine", None)
                tv = (inf or {}).pop("_thick", None)
                ct = (inf or {}).pop("_contacts", None)
                fvn = (inf or {}).pop("_face_vein", None)
                cvn = (inf or {}).pop("_contact_vein", None)
                vps = (inf or {}).pop("_vein_parts", None) or []
                base = dom_vseq[0]
                centres = {}
                if ct is not None and len(ct[0]):
                    n = len(ct[0])
                    cv = (np.asarray(cvn, np.int32) if cvn is not None
                          and len(cvn) == n else np.zeros(n, np.int32))
                    cv = np.where(cv < 0, -1, cv + base)
                    dom_cont.append((np.asarray(ct[0], float),
                                     np.asarray(ct[1], float), int(zid), cv))
                    # where each vein sits, so a drill target can be oriented
                    # to cut THAT vein rather than the deposit's average
                    cmid = (np.asarray(ct[0], float) + np.asarray(ct[1], float)) / 2.0
                    for v in np.unique(cv):
                        if v >= 0:
                            centres[int(v)] = cmid[cv == v].mean(0)
                _md = (inf or {}).get("mode")
                dom_method[_md if _md in dom_method else "alpha"] += 1
                if tv is not None and len(tv):
                    dom_thick.append(np.asarray(tv, float))
                if mv is not None and len(mv[1]):
                    nf = len(mv[1])
                    # a body with no vein split — the triangulated path — is one
                    # vein, so every face still has an id and the page needs no
                    # special case for it
                    fv = (np.asarray(fvn, np.int32) if fvn is not None
                          and len(fvn) == nf else np.zeros(nf, np.int32))
                    dom_mesh.append((mv[0], mv[1], int(zid), fv + base))
                if mvm is not None and len(mvm[1]):
                    nfm = len(mvm[1])
                    fm = (np.asarray(fvm, np.int32) if fvm is not None
                          and len(fvm) == nfm else np.zeros(nfm, np.int32))
                    dom_mesh_mine.append((mvm[0], mvm[1], int(zid), fm + base))
                if pmine is not None and len(pmine):
                    dom_mine_pts.append(np.asarray(pmine, float))
                dom_mine_vol[0] += float((inf or {}).get("vol_ore_m3") or 0.0)
                dom_mine_vol[1] += float((inf or {}).get("vol_mine_m3") or 0.0)
                # the body's own volume, totalled while each surface is in hand
                _bvol = (inf or {}).get("volume_m3")
                if _bvol:
                    dom_body_vol[0] += float(_bvol)
                    _vh = (inf or {}).get("volume_from") or "?"
                    dom_vol_how[_vh] = dom_vol_how.get(_vh, 0) + 1
                else:
                    dom_body_vol[1] += 1
                for q in (vps or [{"vein": 0}]):
                    e = {"id": int(base + int(q.get("vein") or 0)),
                         "body": int(zid),
                         "holes": q.get("n_contacts"),
                         "span_m": q.get("span_m"),
                         "thick_m": q.get("thick_m")}
                    # the vein's own attitude, where it was found as a plane
                    # through the contacts rather than assumed from the cloud
                    if q.get("dip") is not None:
                        e["dip"], e["dip_dir"] = q.get("dip"), q.get("dip_dir")
                    if q.get("closed_by"):
                        e["closed_by"] = int(q["closed_by"])
                    # how the body was described, so a reader can tell a vein
                    # drawn flat from one followed round its own bend
                    if q.get("unrolled"):
                        e["unrolled"] = True
                    if q.get("planar") is not None:
                        e["planar"] = q.get("planar")
                    # and whether plane-fitting had split it into stretches
                    # that one curved sheet turned out to hold
                    if q.get("rejoined"):
                        e["rejoined"] = int(q["rejoined"])
                    if q.get("draped"):
                        e["draped"] = True
                    # which fitter produced this vein — spine, drape, sheets or
                    # rejoin. Without it, finding out which code path built a
                    # body costs a full rebuild.
                    if q.get("by"):
                        e["by"] = q["by"]
                    c = centres.get(e["id"])
                    if c is not None:
                        e["centre"] = [round(float(x), 1) for x in c]
                    dom_vparts.append(e)
                dom_vseq[0] = base + max(1, int((inf or {}).get("veins") or 1))
            rot_d, an_d = None, None
            if PS.get("domain") is not False:
                rot_d, an_d = anisotropy(pts, g, eopts.get("anisotropy"),
                                         trend=eopts.get("trend"))
                # The body's own shape stays a geological question: how far a
                # unit of this kind can be carried between two holes before the
                # link is invention. Letting the estimator's reach raise this cap
                # was a mistake measured at Blue Moon, whose tonnage went to 121x
                # its filing because the wireframe linked a vein across a hundred
                # metres. The estimator may search further than the body is drawn;
                # it may not redraw the body.
                reach = DOM.reach_for(PS.get("link_reach_m") or spacing,
                                      style_reach=sdef.get("halo_max_m", 0) * 3 or None)
                # the logged geology where the project states which units are ore,
                # the grade threshold otherwise
                lp, lh, lu = logged_body(ds, H, key2i, PS.get("domain_units"))
                if lp is not None and len(lp) >= 6:
                    dom_pts, dom_info = DOM.wireframe(
                        lp, np.ones(len(lp)), lh, 0.5, rot=rot_d, aniso=an_d,
                        reach=reach, step=max(float(blk[0]), 3.0),
                        thickness=PS.get("true_width_m"))
                    _keep_mesh(dom_info, 0)
                    if dom_info:
                        dom_info["from"] = "logged geology"
                        dom_info["units"] = lu
                else:
                    # One body per zone. A property is not a deposit: triangulating
                    # every mineralised intercept together draws a sheet across the
                    # ground between two lenses a kilometre apart and fills it with
                    # grade. Each zone gets its own surface, and the project is the
                    # union of them.
                    mz = g > max(bins[0], 1e-9)
                    # "May I draw a solid between these two holes?" and "are these
                    # the same body?" are different questions and were sharing one
                    # answer. The wireframe's reach is deliberately tight — a long
                    # one invents rock (Blue Moon, 121x). But a step-out hole
                    # exists precisely to prove continuity across more ground than
                    # that, so judging zone membership by it split single lenses
                    # into a dozen "zones" every time a step-out was longer than
                    # the link reach, which is most of the time. Zone membership
                    # uses the distance over which this style's own filings infer
                    # continuity, in the deposit's frame: generous along strike and
                    # down dip, tight across. The wireframe keeps its own bound.
                    zreach = max(float(reach), float(el_reach))
                    # The mineralised INTERVALS, keyed by hole, so the vein
                    # builder can take a hangingwall and a footwall contact from
                    # each one. `segs_out` is (hole index, from, to, grade).
                    _thr = max(bins[0], 1e-9)
                    _msegs = [s for s in segs_out if s[3] >= _thr]
                    # desurveyed once per HOLE, not once per interval:
                    # `hole_xyz` is vectorised and a property has thousands
                    _smid = np.zeros((len(_msegs), 3))
                    if _msegs:
                        _byh = defaultdict(list)
                        for n, sg in enumerate(_msegs):
                            _byh[sg[0]].append(n)
                        for _hi, _ns in _byh.items():
                            _mm = np.array([(_msegs[n][1] + _msegs[n][2]) / 2.0
                                            for n in _ns], float)
                            _smid[_ns] = hole_xyz(H[_hi], _mm)

                    def _at(hi, m):
                        return hole_xyz(H[hi], np.asarray([float(m)]))[0]

                    # Every hole's path, sampled. A hole that went through
                    # where a vein would be and cut nothing is evidence the
                    # vein is not there — the same evidence Leapfrog uses to
                    # pinch a vein out, and MMP already holds it. Without it a
                    # vein runs to wherever the search reach gives out, which
                    # is a property of the setting rather than of the deposit.
                    _tp, _th = [], []
                    for _h in (H or []):
                        _L = float(_h.get("depth") or 0.0)
                        if _L <= 0:
                            continue
                        _n = int(min(max(_L / 5.0, 2), 400))
                        try:
                            _tp.append(hole_xyz(_h, np.linspace(0.0, _L, _n)))
                        except Exception:
                            continue
                        _th.append(np.full(_n, len(_th), np.int32))
                    _traces = ((np.vstack(_tp), np.concatenate(_th))
                               if _tp else None)

                    def _segs_for(mask):
                        """The intervals whose midpoints fall in this body."""
                        return [(_msegs[i][0], _msegs[i][1], _msegs[i][2], _msegs[i][3])
                                for i in np.nonzero(mask)[0]]
                    leftover_bodies = 0
                    flat_bodies = 0
                    zlab, zlist = ZON.find(pts[mz], hid[mz], zreach,
                                           rot=rot_d, aniso=an_d)
                    _vbudget = int(max(3_000, 300_000 // max(1, len(zlist or []))))
                    # and one MESH budget between them: an implicit surface is
                    # a face per surface cell, so thirty bodies at sixty
                    # thousand faces each is a three-megabyte page on a phone
                    _fbudget = int(max(2_500, 90_000 // max(1, len(zlist or []))))
                    PH.mark("zones")
                    zone_pts, zone_lab = pts[mz], zlab
                    # which zone each composite belongs to — asked once, not once
                    # per zone, which was a KD-tree query per body on a property
                    # that can have fifty of them
                    zof = ZON.assign(pts, zone_pts, zlab, zreach, rot=rot_d, aniso=an_d)
                    _szone = (ZON.assign(_smid, zone_pts, zlab, zreach, rot=rot_d,
                                         aniso=an_d) if len(_smid)
                              else np.zeros(0, np.int32))
                    parts, zinfo, part_zone, part_surf = [], [], [], []
                    for z in (zlist or []):
                        belong = zof == z["id"]
                        if belong.sum() < (1 if len(_smid) else 6):
                            continue
                        zsg = _segs_for(_szone == z["id"]) if len(_smid) else None
                        zp, zi = DOM.wireframe(
                            pts[belong], g[belong], hid[belong], max(bins[0], 1e-9),
                            rot=rot_d, aniso=an_d, reach=reach,
                            step=max(float(blk[0]), 3.0),
                            thickness=PS.get("true_width_m") or med_w,
                            segments=zsg, at=_at, vein_nodes=_vbudget,
                            vein_reach=zreach, style=skey, traces=_traces,
                            face_budget=_fbudget,
                            mine_width=PS.get("mine_width_m"))
                        # BEFORE _keep_mesh, which pops `_mesh` out of the
                        # info dict — reading it afterwards gave False for
                        # every body and the bound then had nothing to bound to
                        _surfaced = bool((zi or {}).get("_mesh") is not None)
                        _keep_mesh(zi, z["id"])
                        if zp is not None and len(zp):
                            if len(zp) <= 2:
                                flat_bodies += 1          # one or two holes: no surface
                            parts.append(zp)
                            # every point of this body remembers whose body it is,
                            # so the envelope can be read zone by zone instead of
                            # as one undifferentiated shape
                            part_zone.append(np.full(len(zp), int(z["id"]), np.int32))
                            # and whether a SURFACE was actually built for it. A
                            # body one or two holes have seen comes back as the
                            # intercepts themselves, which is the right picture
                            # and the wrong thing to bound a block model to:
                            # bounding to a string of points down a drill hole
                            # confines the model to the holes.
                            part_surf.append(np.full(len(zp), _surfaced))
                            zinfo.append({**{k: v for k, v in z.items() if k != "idx"},
                                          "points": int(len(zp))})
                            zone_list.append({k: v for k, v in z.items() if k != "idx"})
                    # Mineralisation that belongs to no zone is still mineralisation.
                    # Dropping it is how splitting a property into bodies shrank the
                    # models that were already short — the zones must take rock away
                    # from the bridges between them, never from the drilling itself.
                    if parts:
                        left = (zof == 0) & mz
                        # Mineralisation belonging to no named body was being
                        # triangulated as ONE body across the whole property —
                        # a single sheet 1,940 m across Castle and 6,825 m
                        # across White, where the named zones held two cells
                        # each. That is exactly the failure the zone split
                        # exists to prevent, reintroduced for the remainder,
                        # and it is what made a wireframe look nothing like the
                        # veins it was drawn from. The leftovers are split into
                        # connected bodies at the WIREFRAME's own reach — the
                        # distance a solid may be drawn over — so none of the
                        # rock is dropped and none of it is bridged across
                        # ground nobody tested. Every one of them is still
                        # zone 0: shown, labelled as unzoned, never hidden.
                        if left.any() and os.environ.get("MMP_LEFTOVER") == "sheet":
                            # the behaviour this replaced, kept so the change
                            # stays A/B-able against the filed statements
                            near = ZON.assign(pts, pts[left],
                                              np.ones(int(left.sum()), int),
                                              zreach, rot=rot_d, aniso=an_d) > 0
                            lp, _li = DOM.wireframe(
                                pts[near], g[near], hid[near], max(bins[0], 1e-9),
                                rot=rot_d, aniso=an_d, reach=reach,
                                step=max(float(blk[0]), 3.0),
                                thickness=PS.get("true_width_m") or med_w,
                        mine_width=PS.get("mine_width_m"))
                            _lsurf = bool((_li or {}).get("_mesh") is not None)
                            _keep_mesh(_li, 0)
                            if lp is not None and len(lp):
                                parts.append(lp)
                                part_zone.append(np.zeros(len(lp), np.int32))
                                part_surf.append(np.full(len(lp), _lsurf))
                                leftover_bodies = 1
                        elif left.any():
                            # Built exactly as a named zone is: cluster the
                            # leftover intercepts at the continuity distance,
                            # then give each body the composites that belong to
                            # it before triangulating. Clustering at the
                            # wireframe's tighter reach instead, without that
                            # second step, left most components under three
                            # points and collapsed White's shape from 8,173
                            # cells to 12 — trading one fiction for another.
                            lpts, lhid = pts[left], hid[left]
                            llab, llist = ZON.find(lpts, lhid, zreach, min_holes=1,
                                                   min_points=1, rot=rot_d, aniso=an_d)
                            lof = ZON.assign(pts, lpts, llab, zreach,
                                             rot=rot_d, aniso=an_d)
                            # the same question for the intervals, asked once
                            _lsz = (ZON.assign(_smid, lpts, llab, zreach, rot=rot_d,
                                               aniso=an_d) if len(_smid)
                                    else np.zeros(0, np.int32))
                            big = sorted((lz for lz in (llist or [])),
                                         key=lambda lz: -int((lof == lz["id"]).sum()))
                            nbod = 0
                            placed = np.zeros(len(lpts), bool)
                            for lz in big[:LEFTOVER_MAX_BODIES]:
                                w = lof == lz["id"]
                                if w.sum() < (1 if len(_smid) else 3):
                                    continue
                                lsg = (_segs_for(_lsz == lz["id"]) if len(_smid) else None)
                                lp, _li = DOM.wireframe(
                                    pts[w], g[w], hid[w], max(bins[0], 1e-9),
                                    rot=rot_d, aniso=an_d, reach=reach,
                                    step=max(float(blk[0]), 3.0),
                                    thickness=PS.get("true_width_m") or med_w,
                                    segments=lsg, at=_at, vein_nodes=_vbudget,
                                    vein_reach=zreach, style=skey, traces=_traces,
                                    face_budget=_fbudget,
                                    mine_width=PS.get("mine_width_m"))
                                _lsurf = bool((_li or {}).get("_mesh") is not None)
                                _keep_mesh(_li, 0)
                                if lp is not None and len(lp):
                                    if len(lp) <= 2:
                                        flat_bodies += 1
                                    parts.append(lp)
                                    part_zone.append(np.zeros(len(lp), np.int32))
                                    part_surf.append(np.full(len(lp), _lsurf))
                                    placed |= (llab == lz["id"])
                                    nbod += 1
                            # a lone intercept is a point of the body and
                            # nothing can be triangulated through it. It is
                            # carried as itself rather than dropped.
                            if (~placed).any():
                                parts.append(lpts[~placed])
                                part_zone.append(np.zeros(int((~placed).sum()), np.int32))
                                part_surf.append(np.zeros(int((~placed).sum()), bool))
                                nbod += 1
                            leftover_bodies = nbod
                    if parts:
                        dom_pts = np.concatenate(parts)
                        dom_zone = np.concatenate(part_zone) if part_zone else None
                        dom_surf = (np.concatenate(part_surf)
                                    if len(part_surf) == len(parts) and part_surf else None)
                        dom_info = {"from": "mineralised intercepts, zone by zone",
                                    "intercepts": int(mz.sum()), "zones": zinfo,
                                    "bodies": len(parts),
                                    "unzoned": int(leftover_bodies),
                                    # bodies one or two holes have seen. A surface
                                    # needs three intercepts; with fewer, the body
                                    # is drawn as the intersections themselves
                                    # rather than as a sheet invented through them
                                    "no_surface": int(flat_bodies)}
                    else:
                        dom_pts, dom_info = DOM.wireframe(
                            pts, g, hid, max(bins[0], 1e-9), rot=rot_d, aniso=an_d,
                            reach=reach, step=max(float(blk[0]), 3.0),
                            thickness=PS.get("true_width_m") or med_w,
                        mine_width=PS.get("mine_width_m"))
                        _keep_mesh(dom_info, 0)
                        if dom_info:
                            dom_info["from"] = "mineralised intercepts"
                # How THICK the body is, and how far to look for grade inside it.
                # Both were wrong, which is why the skeleton measured neutral: a
                # domain the thickness of the composite halo is a sleeve a few
                # metres wide around a line, and adds almost no rock to a model
                # whose composites already carry that halo. The body is as thick as
                # the intercepts say it is; and to estimate the middle of a link the
                # search has to reach the ends of it, so the reach follows the link
                # length rather than the drill spacing.
                # the cloud now fills the body rather than tracing its spine, so
                # membership is "inside this wireframe", a block's own size, not
                # "within a halo of a line"
                dom_r = max(0.75 * float(max(blk)), 2.0)
                # what a filing of this kind searches, which is the distance it
                # carries grade across a gap inside the body it has drawn
                dom_reach = max(float(PS.get("radius_m") or 0.0), el_reach)
                _k, _cap = STYLE_REACH.get(str(skey or "").lower(), REACH_DEFAULT)
                reach_why = ("the search range this project's report states"
                             if PS.get("radius_m") else
                             "%g x the %.0f m drill spacing, what %s filings search"
                             % (_k, spacing, skey or "these"))
                if dom_info:
                    dom_info["thickness_m"] = round(dom_r, 1)
                    dom_info["grade_reach_m"] = round(dom_reach, 1)
                    dom_info["grade_reach_why"] = reach_why
            lo, bsz, ijk, gr, params, bcls = estimate_blocks(
                pts, g, hid, blk, spacing, opts=eopts,
                domain_pts=dom_pts, domain_radius=dom_r,
                domain_surf=dom_surf,
                domain_reach=dom_reach)
            if dom_info:
                params["domain"] = dom_info
                # THE RASTERISATION, MEASURED AGAINST THE BODY ITSELF.
                #
                # Tonnage in this model is a block count times one scalar, and
                # that count is the body rasterised at the lattice's own
                # resolution: a whole block is in the deposit or out of it, so a
                # 3 m vein inside a 12 m block is modelled four times too thick.
                # Measured, the whole answer moves by up to 3.34x with the block
                # size alone (scripts/blocksize_invariance.py).
                #
                # The wireframe knows better, because it is a closed surface with
                # a real thickness on it. REPORTED, NOT APPLIED: correcting the
                # tonnage is a change to every figure on every page and belongs
                # with the invariance test, not with the measurement. What this
                # does is make the discrepancy visible per project instead of
                # leaving it to be rediscovered on one deposit at a time.
                if dom_body_vol[0] > 0:
                    _bv = float(dom_body_vol[0])
                    _blv = float(np.prod(np.asarray(bsz, float))) * int(len(ijk))
                    dom_info["volume_m3"] = round(_bv, 1)
                    dom_info["block_volume_m3"] = round(_blv, 1)
                    dom_info["block_over_body"] = round(_blv / _bv, 2)
                    # a body whose surface is not a watertight solid has no
                    # volume, so the total is an undercount and the ratio above
                    # is an upper bound rather than a measurement
                    if dom_body_vol[1]:
                        dom_info["bodies_without_a_solid"] = int(dom_body_vol[1])
                    if dom_vol_how:
                        dom_info["volume_from"] = dict(dom_vol_how)
            grids[el] = {"lo": lo, "bsz": bsz, "ijk": ijk, "gr": gr, "clen": clen,
                         "opts": {k: v for k, v in params.items() if k != "passes"},
                         # the passes travel beside opts rather than inside it:
                         # `opts` is echoed onto the page as the parameter table
                         # and a list of dicts does not belong there, but the
                         # tier rules are read from exactly these numbers
                         "passes": params.get("passes"),
                         "bins": list(bins), "cls": bcls}
            params["top_cut"] = round(top, 3)
            params["top_cut_n"] = cap_n
            params["top_cut_removed_pct"] = round(100 * cap_loss, 2)
            params["outlier_restrict_m"] = (round(float(eopts["outlier_restrict_m"]), 1)
                                            or None)
            params["composite_m"] = clen
            params["block_source"] = (base_src.get("block") if PORIGIN.get("block") == "auto"
                                      else "project settings" if PS.get("block")
                                      else "default for " + el)
            params["gap_fill"] = PS.get("gap_fill") is not False
            params["gap_fill_margin_m"] = round(gap_margin, 1)
            params["custom"] = sorted(k for k in PS if k in PARAMS.ALL
                                      and PORIGIN.get(k) != "auto")
            params["auto"] = {k: v for k, v in base_src.items() if PORIGIN.get(k) == "auto"}
            # density follows the WHOLE rock, not just the element being drawn: a
            # massive sulphide is dense because of its combined sulphide content, so
            # the copper model and the zinc model must use the same tonnes per cubic
            # metre or the deposit weighs different amounts depending which metal
            # you are looking at
            # The regional median beats the style's own density, measured. Letting
            # the deposit style supply it instead — on the grounds that a copper-zinc
            # massive sulphide is 3.2 t/m³ and the corpus average is 2.7, and that
            # the style is now read from the qualified person's own deposit-type
            # section — is better reasoned and came out slightly worse: over the
            # projects where the comparison is valid, |log error| 0.978 -> 1.005 and
            # the count within 1.5x of filed 48 -> 44. The regional medians are
            # measured on the same corpus that filed the statements, which is
            # apparently worth more than the physics. So a density from the regional
            # table still counts as stated. 239 of 595 models rest on it.
            dens, dens_why = DSTY.density_for(skey, mean_by_el, stated=PS.get("density"))
            params["density_source"] = dens_why
            bt = bsz[0] * bsz[1] * bsz[2] * dens
            # grade-tonnage curve over all estimated blocks
            gmax = float(np.percentile(gr, 99.5)) if len(gr) else 0.0
            cuts = sorted(set([0.0] + [round(b, 4) for b in bins] +
                              list(np.round(np.linspace(0, max(gmax, bins[-1]), 48), 4))))
            gt = []
            for c in cuts:
                m = gr >= c if c > 0 else gr > 0
                t = float(m.sum()) * bt
                ag = float(gr[m].mean()) if m.any() else 0.0
                gt.append([round(c, 4), round(t), round(ag, 4), round(contained(t, ag, el, unit))])
            # ship only blocks at/above the lowest bin (cap count for the browser)
            show = bins[0]
            keep = gr >= show
            cap = 110_000 if el == els[0] else 35_000
            while keep.sum() > cap:
                show *= 1.25
                keep = gr >= show
            grids[el].update({"bt": bt, "dens": dens, "unit": unit})
            PH.mark("estimate")
            if el == els[0]:
                el_out["check"] = _self_check(el, segs_out, pts, g, hid, lo, bsz,
                                              ijk, gr, params)
            # Which zone each block belongs to, so one model can be read whole or
            # a body at a time. The project total is still the project total —
            # this is a decomposition of it, not a second model.
            bzone = None
            if zone_list and zone_pts is not None and len(zone_pts):
                ctr = lo + (ijk.astype(np.float64) + 0.5) * np.asarray(bsz, float)
                bzone = ZON.assign(ctr, zone_pts, zone_lab, dom_reach or el_reach,
                                   rot=rot_d, aniso=an_d)
                try:
                    el_out["zones"] = ZON.summarise(
                        zone_list, bzone, gr, bt, [r[0] for r in gt][:10], el, unit, contained)
                except Exception as _ze:
                    print(f"[model3d] zone summary failed: {type(_ze).__name__}: {str(_ze)[:90]}",
                          flush=True)
            # ---- which solid each block falls in
            # "The mineralised body" and "the shape that would be mined" are
            # different tonnages, and a reader has to be able to see them apart
            # at whatever cut-off they choose — so the split is carried per
            # block and summed in the page, not frozen into one headline here.
            # 0 outside both, 1 inside the vein, 2 in the mining shape only
            # (that is the dilution: wall rock carried for access, at whatever
            # grade the estimator gave it, never assumed barren).
            bshape = None
            try:
                if dom_pts is not None and len(dom_pts):
                    ore_src = np.asarray(dom_pts, float)
                    if (dom_surf is not None and len(dom_surf) == len(ore_src)
                            and np.asarray(dom_surf, bool).any()):
                        ore_src = ore_src[np.asarray(dom_surf, bool)]

                    def _in_solid(src, ik, dilate=0):
                        if src is None or len(src) < 8:
                            return np.zeros(len(ik), bool)
                        ck_, sp_, or_ = body_cells(src, lo, bsz, dilate=dilate)
                        if ck_ is None or not len(ck_):
                            return np.zeros(len(ik), bool)
                        key = _cell_keys(ik, or_, sp_)
                        got = np.zeros(len(ik), bool)
                        ok_ = key >= 0
                        if ok_.any():
                            ps_ = np.clip(np.searchsorted(ck_, key[ok_]), 0, len(ck_) - 1)
                            got[ok_] = ck_[ps_] == key[ok_]
                        return got

                    ik_keep = ijk[keep].astype(np.int64)
                    in_ore = _in_solid(ore_src, ik_keep)
                    mine_src = (np.concatenate(dom_mine_pts) if dom_mine_pts
                                else None)
                    in_mine = (_in_solid(mine_src, ik_keep) if mine_src is not None
                               else np.zeros(len(ik_keep), bool))
                    # AGAINST the vein, as distinct from away from it.
                    #
                    # Measured on a 602-hole property: of the blocks above
                    # cut-off that no solid encloses, 65% of the metal sits
                    # EXACTLY ONE CELL out — on 10 x 10 x 6 m blocks, within
                    # 10 m of the vein. That is wall rock against the body, and
                    # it is also what the block model's own bound admits by the
                    # nearest-composite rule. Reporting it in the same bucket
                    # as material a hundred metres away made a 22% figure that
                    # a reader cannot act on: two thirds of it is the boundary
                    # of the thing they are looking at, and one third is ore
                    # the body genuinely failed to reach. Those are different
                    # problems and now read as different numbers.
                    near = np.zeros(len(ik_keep), bool)
                    if mine_src is not None:
                        near = _in_solid(mine_src, ik_keep, dilate=1)
                    elif len(ore_src):
                        near = _in_solid(ore_src, ik_keep, dilate=1)
                    bshape = np.where(
                        in_ore, 1,
                        np.where(in_mine, 2, np.where(near, 3, 0))).astype(np.uint8)
            except Exception as _se:
                print(f"[model3d] block/solid split failed: "
                      f"{type(_se).__name__}: {str(_se)[:90]}", flush=True)
                bshape = None
            el_out["blocks"] = {"zone": (_b64(bzone[keep].astype(np.uint8))
                                         if bzone is not None else None),
                                "cls": (_b64(bcls[keep].astype(np.uint8))
                                       if len(bcls) == len(gr) else None),
                                "classes": list(CLASSES),
                                "origin": [round(float(v), 2) for v in lo], "size": list(bsz),
                                "ijk": _b64(ijk[keep].astype(np.uint16)), "g": _b64(gr[keep].astype(np.float32)),
                                "shape": (_b64(bshape) if bshape is not None else None),
                                "shape_n": ([int((bshape == 0).sum()), int((bshape == 1).sum()),
                                             int((bshape == 2).sum()), int((bshape == 3).sum())]
                                            if bshape is not None else None),
                                "n": int(keep.sum()), "n_total": int(len(gr)), "shown_from": round(show, 4),
                                "tonnes_per_block": round(bt, 1), "density": dens, "params": params}
            # ---- WHAT WOULD BE MINED, as opposed to what is in the ground.
            #
            # A resource is rock above a cut-off; a mine is a set of shapes a
            # machine can physically extract. Until now the page answered the
            # second question with the first one and a depth threshold — "above
            # 80 m is open pit" — which is not a pit and says nothing about
            # whether the rock below sits in pieces big enough to mine.
            #
            # Computed for the PRIMARY metal only, at the reporting cut-off, and
            # both answers are deliberately conservative readings rather than
            # designs (see minemodelingpro.mining).
            if el == els[0]:
                try:
                    from minemodelingpro import mining as MINE
                    mcut = PS.get("mining_cutoff")
                    if mcut is None:
                        mcut = el_out.get("default_cutoff")
                    if mcut is None:
                        mcut = float(bins[1]) if len(bins) > 1 else float(bins[0])
                    mcut = float(mcut)
                    slab, sstats = MINE.stopes(ijk, gr, bsz, mcut)
                    mining_out = {"cutoff": round(mcut, 4),
                                  "cutoff_unit": unit,
                                  "min_stope_m3": MINE.MIN_STOPE_M3,
                                  "stopes": sstats[:200],
                                  "n_stopes": len(sstats)}
                    if sstats:
                        _sb = sum(x["blocks"] for x in sstats)
                        _so = sum(x["ore_blocks"] for x in sstats)
                        mining_out["tonnes"] = round(_sb * bt)
                        mining_out["ore_tonnes"] = round(_so * bt)
                        mining_out["dilution"] = (round(1.0 - _so / _sb, 4)
                                                  if _sb else 0.0)
                        _gm = gr[(slab > 0)]
                        _gm = _gm[np.isfinite(_gm)]
                        mining_out["grade"] = (round(float(_gm.mean()), 4)
                                               if _gm.size else None)
                    gz = MINE.ground_from_collars(H, lo, bsz,
                                                  (ijk[:, 0].max() + 1,
                                                   ijk[:, 1].max() + 1))
                    pin, pstats = MINE.pit_shell(
                        ijk, gr, bsz, lo, mcut, gz,
                        slope_deg=float(PS.get("pit_slope_deg")
                                        or MINE.PIT_SLOPE_DEG))
                    if pstats:
                        pstats["tonnes"] = round(int(pin.sum()) * bt)
                        mining_out["pit"] = pstats
                    el_out["blocks"]["stope"] = (_b64(np.minimum(slab[keep], 255)
                                                      .astype(np.uint8))
                                                 if slab is not None and
                                                 len(slab) == len(gr) else None)
                    el_out["blocks"]["pit"] = (_b64(pin[keep].astype(np.uint8))
                                               if pin is not None and
                                               len(pin) == len(gr) else None)
                    el_out["mining"] = mining_out
                except Exception as _me:
                    if verbose:
                        print("  [mining] skipped: %s: %s"
                              % (type(_me).__name__, str(_me)[:120]), flush=True)
            # ---- the body the model imagined, carried to the viewer
            # The wireframe decided which blocks exist and was then thrown away,
            # so a gap in the block model was unreadable: nobody could tell a
            # place the estimator declined to fill from a place the body never
            # reached. Sent on the block grid, deduped, so the viewer can draw
            # the envelope over the blocks and the two can be compared.
            if dom_pts is not None and len(dom_pts):
                dijk = np.floor((np.asarray(dom_pts, float) - lo) / bsz).astype(np.int64)
                dz = (np.asarray(dom_zone, np.int32) if dom_zone is not None
                      and len(dom_zone) == len(dijk) else np.zeros(len(dijk), np.int32))
                # NOT clipped to where blocks were estimated: a body that reaches
                # past the last block is the thing worth seeing
                ok = (dijk >= 0).all(1) & (dijk < 65535).all(1)
                dijk, dz = dijk[ok], dz[ok]
                if len(dijk):
                    # where two bodies share a cell the named one wins the label,
                    # so a zone is never shown as unzoned ground
                    ordr = np.argsort(dz == 0, kind="stable")
                    dijk, dz = dijk[ordr], dz[ordr]
                    _u, first = np.unique(dijk, axis=0, return_index=True)
                    dijk, dz = dijk[first], dz[first]
                    if len(dijk) > BODY_MAX_CELLS:       # thin on a coarser lattice
                        k = int(np.ceil((len(dijk) / BODY_MAX_CELLS) ** (1 / 3)))
                        coarse = dijk // k
                        ordr = np.argsort(dz == 0, kind="stable")
                        coarse, dz2 = coarse[ordr], dz[ordr]
                        _u, first = np.unique(coarse, axis=0, return_index=True)
                        dijk, dz = coarse[first] * k, dz2[first]
                    zc = {}
                    for zid in np.unique(dz):
                        w = dz == zid
                        c = lo + (dijk[w].mean(0) + 0.5) * bsz
                        zc[int(zid)] = {"id": int(zid),
                                        "name": ("unzoned" if zid == 0 else "Zone %d" % zid),
                                        "cells": int(w.sum()),
                                        "centre": [round(float(v), 1) for v in c]}
                    # How much of this shape the estimate actually fills, counted
                    # HERE because only the build has every block: the viewer
                    # carries the blocks above the display threshold, so a ratio
                    # computed there compares a whole shape against a cut-off
                    # slice and reads as a wireframe three times too big.
                    filled = None
                    try:
                        bk = set(map(tuple, ijk.tolist()))
                        filled = int(sum(1 for c in map(tuple, dijk.tolist()) if c in bk))
                    except Exception:
                        filled = None
                    el_out["body"] = {
                        "origin": [round(float(v), 2) for v in lo], "size": list(bsz),
                        # cells of the shape that got an estimated grade, over all
                        # blocks rather than the ones currently on screen
                        "filled": filled,
                        "ijk": _b64(dijk.astype(np.uint16)), "n": int(len(dijk)),
                        # one zone id per cell, so the envelope reads body by body
                        "zone": _b64(np.clip(dz, 0, 255).astype(np.uint8)),
                        "zones": [zc[k] for k in sorted(zc, key=lambda i: (i == 0, i))],
                        "from": (dom_info or {}).get("from"),
                        "bodies": (dom_info or {}).get("bodies"),
                        "unzoned": (dom_info or {}).get("unzoned"),
                        "no_surface": (dom_info or {}).get("no_surface"),
                        "reach_m": round(float(reach), 1) if dom_pts is not None else None,
                    }
            # ---- the same body as geometry
            # The cells above are the shape on the block lattice; this is the
            # shape itself. A vein that pinches to half a metre between two holes
            # and swells to thirty in a third is the single most important thing
            # a drill section shows, and rounding it to the nearest 5 m block
            # erased it — in both directions, since a thin vein was also drawn
            # as wide as a block. The triangles are the ones the alpha criterion
            # already accepted, so this stops where the drilling stops.
            if dom_mesh:
                try:
                    el_out["surface"] = surface_payload(
                        dom_mesh, dom_cont, dom_vparts, dom_thick, dom_method,
                        dom_mesh_mine=dom_mesh_mine, mine_vol=dom_mine_vol,
                        mine_width=_mine_width(PS))
                except Exception as exc:                 # geometry is a bonus layer
                    if verbose:
                        print("    surface skipped: %s" % exc)
            # ---- where the next hole goes
            # The block model answers what is here; the question a company asks
            # is where to drill, and the answer is at the EDGE of the model,
            # where the body is still carrying grade when the drilling stops.
            # The alpha criterion already found that edge — it is what stops the
            # wireframe — so this reads its rim and steps one drill spacing out
            # from the intercepts on it, onto ground no existing hole passes
            # through. Nothing is extrapolated: the estimate does not go past
            # the edge, which is what the edge means.
            try:
                from minemodelingpro import targets as TGT
                tcent, thole, twid, tgr = DOM.intercepts_g(
                    pts, g, hid, max(bins[0], 1e-9))
                if len(tcent) >= 4:
                    ridx, rdir = DOM.boundary_of(tcent, rot_d, reach)
                    tg_rows = TGT.propose(
                        tcent, tgr, twid, thole, ridx, rdir,
                        TGT.hole_samples(H), step=float(max(spacing, 20.0)),
                        dip=PS.get("dip"), dip_direction=PS.get("dip_direction"),
                        normal=(rot_d[2] if rot_d is not None else None),
                        # Each modelled vein's own plane. Without these the
                        # across-axis of the whole deposit was used, and on a
                        # wide shallow property that axis is vertical — which
                        # is why every proposed hole came back vertical, and
                        # nobody drills a vertical hole into a steep vein.
                        planes=[q for q in dom_vparts
                                if q.get("dip") is not None and q.get("centre")],
                        surface=TGT.surface_from_collars(H),
                        max_targets=12)
                    if tg_rows:
                        el_out["targets"] = {
                            "rows": tg_rows,
                            "step_m": round(float(max(spacing, 20.0)), 1),
                            "rim": int(len(ridx)),
                            # a hole is oriented if it was aimed at something:
                            # the project's stated attitude, or the attitude
                            # the model measured for the vein it tests
                            "oriented": bool((PS.get("dip") is not None
                                              and PS.get("dip_direction") is not None)
                                             or any(r.get("attitude_from")
                                                    for r in tg_rows)),
                            "with_collar": sum(1 for r in tg_rows if r.get("collar")),
                        }
            except Exception as exc:                 # targeting is a bonus layer
                if verbose:
                    print("    targets skipped: %s" % exc)
            PH.mark("targets")
            PH.mark("wireframe")
            el_out["gt"] = gt
            if PS.get("default_cutoff") is not None:
                el_out["default_cutoff"] = float(PS["default_cutoff"])
            el_out["contained_unit"] = contained_unit(el, unit)
        elements[el] = el_out
    if not elements:
        raise ValueError("no modelable element")
    primary = els[0] if els[0] in elements else next(iter(elements))
    PH.mark("other")
    try:
        by_metal = _by_metal(primary, grids, by_el, units, key2i, H, PS,
                             margin=gap_margin, style=skey, med_w=med_w, verbose=verbose)
    except Exception as e:                   # never lose a model over its summary table
        by_metal = None
        print(f"[model3d] {ds.get('slug')}: by_metal failed: {type(e).__name__}: {str(e)[:140]}",
              flush=True)
    PH.mark("metal table")

    try:
        _cover = _coverage(ds, grids, primary, (grids.get(primary) or {}).get("dens"))
    except Exception as e:
        _cover = None
        print(f"[model3d] {ds.get('slug')}: coverage failed: {type(e).__name__}: {str(e)[:120]}",
              flush=True)

    # --- terrain over a padded footprint
    terr = None
    xs = [h["x"] for h in H]; ys = [h["y"] for h in H]
    if geo:
        try:
            from minemodelingpro import terrain
            w = max(max(xs) - min(xs), max(ys) - min(ys), 300.0)
            pad = max(400.0, 0.35 * w)
            t = terrain.grid(lat0, lon0, min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad, n_max=200)
            if t:
                terr = {k: v for k, v in t.items() if k != "z"}
                terr["z"] = _b64(t["z"].astype(np.float32))
                terr["from"] = "dem"
        except Exception as e:
            if verbose:
                print("  terrain failed", e)
    if terr is None:
        # No map position (a local mine grid, an ambiguous UTM zone) or no DEM
        # tile. The collars are still surveyed points ON the topography, so the
        # ground can be interpolated from their own elevations. Without this the
        # deposit is drawn against a flat datum, which misplaces every intercept
        # in depth — the one thing a reader checks first.
        try:
            from minemodelingpro import terrain
            t = terrain.from_collars(xs, ys, [h["z"] for h in H])
            if t:
                terr = {k: v for k, v in t.items() if k != "z"}
                terr["z"] = _b64(t["z"].astype(np.float32))
                # say what it is and what it cost, because a collar elevation can
                # be wrong and dropping one silently hides a bad record
                note = (f"Ground interpolated from {t['n']} collar elevations "
                        f"({t['relief_m']:.0f} m of relief) — this grid has no map "
                        f"position, so no elevation model could be read for it.")
                if t.get("dropped"):
                    note += (f" {t['dropped']} collar"
                             f"{'s' if t['dropped'] != 1 else ''} whose stated elevation "
                             f"no surface could pass through were left out.")
                terr["note"] = note
                if verbose:
                    print(f"  terrain from {t['n']} collar elevations "
                          f"({t['nx']}x{t['ny']} at {t['dx']:.0f} m, "
                          f"{t['dropped']} dropped)")
        except Exception as e:
            if verbose:
                print("  collar terrain failed", e)
    # already resolved from the frame before the parameters were chosen; the
    # frame's centre can shift during the build (recentring), so take the better
    # position if there is one, but never fall back to a stale dataset label.
    if geo:
        try:
            from minemodelingpro import terrain as _t
            region = _t.region_of(lat0, lon0) or region
        except Exception:
            pass
    hole_rows = []
    for h in H:
        row = [h["id"], round(h["x"], 2), round(h["y"], 2), round(h["z"], 2), round(h["az"], 1),
               round(h["dip"], 1), round(h["depth"], 1)]
        if h.get("path") is not None:
            pm, px, py, pz = h["path"]
            row.append([round(float(v), 2) for t in zip(pm, px, py, pz) for v in t])   # md,dx,dy,dz,...
        hole_rows.append(row)
    return _finish({
        "slug": ds["slug"], "project": ds["name"], "company": ds.get("company"), "region": region,
        "kinds": ds.get("kinds"), "updated": ds.get("updated"),
        "generated": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "model_version": MODEL_VERSION,
        # where the build's minutes went, so "why is this slow" is a number
        "timings": {k: round(v, 1) for k, v in PH.t.items()},
        "memory_mb": {k: round(v) for k, v in PH.mb.items()},
        "peak_mb": round(_rss_mb()),
        "build_summary": PH.summary(),
        "frame": {"kind": fr["kind"], "lat0": round(lat0, 6) if geo else None, "lon0": round(lon0, 6) if geo else None,
                  "grid": fr.get("grid")},
        "holes": hole_rows, "elements": elements, "primary": primary, "by_metal": by_metal,
        "style": style_info, "metallurgy": PS.get("metallurgy") or ds.get("metallurgy"),
        "rock_units": ds.get("rock_units"),
        # what covers the ground between the holes, and what the rock itself is.
        # Neither is an assay, so neither reaches the estimator here — the two
        # numbers that ARE model inputs (density, overburden depth) arrive as
        # settings, through model_params, like every other stated parameter.
        "geophysics": ds.get("geophysics") or None,
        "rock": ds.get("rock") or None,
        "rock_from": ds.get("rock_from") or None,
        "coverage": _cover,
        "track_record": _validation(),
        "integrity": integrity or None,
        "settings": {k: v for k, v in PS.items() if k in PARAMS.ALL},
        "param_sources": {k: (base_src.get(k) if o == "auto" else o)
                          for k, o in PORIGIN.items() if k in PARAMS.ALL},
        "terrain": terr, "sources": ds["sources"], "resources": ds.get("resources") or [],
        "counts": {"holes": len(H), "assayed_holes": len({s[0] for e in elements.values() for s in e["segments"]}),
                   "intervals": sum(len(e["segments"]) for e in elements.values()),
                   "surveyed": sum(1 for h in H if h.get("path") is not None),
                   "blocks": (elements[primary].get("blocks") or {}).get("n_total", 0),
                   "reports": sum(1 for s in ds["sources"] if s["kind"].startswith("NI")),
                   "releases": sum(1 for s in ds["sources"] if s["kind"] == "news release")},
    })


def logged_body(ds, H, key2i, units, step=2.0):
    """Points along the logged geology units a project calls its mineralised body.

    This is the right way round, and the way a geologist works: the ROCK defines
    the domain and the assays only say what grade is in it. MMP's own wireframe
    has to pick its body by grade threshold, because a technical report publishes
    assays and not a logged geology file — but an imported dataset usually logs
    both, and then guessing is unnecessary.

    Returns (points, hole_index, matched_units) sampled down each logged interval
    so the body's thickness comes out of the logging rather than an assumption."""
    rows = ds.get("lithology") or []
    want = {str(u).strip().lower() for u in (units or []) if str(u).strip()}
    if not rows or not want:
        return None, None, None
    pts, hid, got = [], [], set()
    for x in rows:
        rock = str(x.get("rock") or "").strip().lower()
        alt = str(x.get("alt") or "").strip().lower()
        if rock not in want and alt not in want:
            continue
        hi = key2i.get(x.get("key"))
        if hi is None:
            continue
        h = H[hi]
        a, b = float(x["from"]), float(x["to"])
        if not (b > a):
            continue
        n = max(2, int(math.ceil((b - a) / max(step, 0.5))) + 1)
        md = np.linspace(a, b, n)
        md = md[md <= max(h["depth"], b)]
        if not len(md):
            continue
        xyz = hole_xyz(h, md)
        pts.append(xyz)
        hid.append(np.full(len(md), hi))
        got.add(rock if rock in want else alt)
    if not pts:
        return None, None, None
    return np.concatenate(pts), np.concatenate(hid), sorted(got)


def _coverage(ds, grids, primary, dens):
    """How much of the deposit the model actually reaches.

    The measured driver of MMP's error is not grade but reach: across the projects
    with a filed statement, the grade-matched error correlates at +0.91 with the
    share of the deposit's volume the model covers at all. Until now that share
    could only be computed where somebody had filed a tonnage — which is precisely
    the case MMP does not need help with.

    A report's own description of the body gives the same check without a filed
    statement: "traced over 1,200 m of strike, to 450 m depth, true widths of 2 to
    15 m" is a slab, and a model that fills a fiftieth of that slab is reaching a
    corner of its deposit whatever its grades say. It cuts the other way too — a
    model far larger than the described body is estimating ground the report says
    is barren.

    Reported, never applied: this does not change an estimate, it says how much of
    the deposit the estimate is of."""
    from minemodelingpro import extent as EXT
    st = ds.get("extent") or None
    g = (grids or {}).get(primary) or {}
    ijk, bsz = g.get("ijk"), g.get("bsz")
    out = {}
    if st:
        out["stated"] = st
        out["stated_text"] = EXT.describe(st)
        out["stated_from"] = ds.get("extent_from")
    if ijk is not None and len(ijk) and bsz is not None:
        bv = float(bsz[0]) * float(bsz[1]) * float(bsz[2])
        c = ijk.astype(float) * np.asarray(bsz, float)
        span = c.max(0) - c.min(0) + np.asarray(bsz, float)
        # the body's own long axis, not the map's: a vein striking north-east spans
        # the same distance in x and y while being one body half as long
        horiz = float(np.hypot(span[0], span[1]))
        out["model"] = {"volume_m3": round(len(ijk) * bv),
                        "strike_m": round(max(float(span[0]), float(span[1])), 1),
                        "diagonal_m": round(horiz, 1),
                        "depth_m": round(float(span[2]), 1),
                        "blocks": int(len(ijk))}
    sv = EXT.volume(st) if st else None
    if sv:
        out["stated_volume_m3"] = round(sv)
        if dens:
            out["stated_tonnes"] = round(sv * float(dens))
        mv = (out.get("model") or {}).get("volume_m3")
        if mv:
            out["volume_ratio"] = round(mv / sv, 3)
    sm = (st or {}).get("strike", {}).get("median") if st else None
    mm = (out.get("model") or {}).get("strike_m")
    if sm and mm:
        out["strike_ratio"] = round(mm / float(sm), 3)
    return out or None


def _self_check(el, segs, pts, g, hid, lo, bsz, ijk, gr, params):
    """Checks that need no filed statement to be useful.

    This is the case MMP exists for: a deposit nobody has published a resource on.
    Nothing external can be compared against, but two internal comparisons still
    say a great deal, and the CIM guidelines ask for both.

    **Global bias against a nearest-neighbour model.** Inverse distance smooths;
    nearest neighbour does not. If the two disagree badly on the mean grade of the
    same blocks, the estimate is smoothing or diluting rather than interpolating.

    **Composites against raw assays.** Compositing is supposed to regularise the
    sampling, not change what it says. MMP fills un-assayed ground with zero grade
    to bound the deposit, and this measures what that costs — the dilution the
    accuracy scoring eventually found the hard way, visible here directly."""
    out = {}
    try:
        if len(gr):
            centres = lo + (ijk.astype(np.float32) + 0.5) * np.asarray(bsz, np.float32)
            o = dict(params); o["method"] = "nn"
            nn = grade_at(pts, g, hid, centres, params=o)
            ok = np.isfinite(nn)
            if ok.sum() > 50:
                a, b = float(gr[ok].mean()), float(nn[ok].mean())
                out["idw_mean"] = round(a, 4)
                out["nn_mean"] = round(b, 4)
                out["bias_pct"] = round((a - b) / b * 100.0, 1) if b else None
    except Exception:
        pass
    try:
        raw = np.asarray([s[3] for s in segs], float)
        wts = np.asarray([max(s[2] - s[1], 0.01) for s in segs], float)
        if len(raw) and wts.sum():
            rm = float((raw * wts).sum() / wts.sum())
            cm = float(g.mean()) if len(g) else 0.0
            out["assay_mean"] = round(rm, 4)
            out["composite_mean"] = round(cm, 4)
            out["dilution_pct"] = round((1 - cm / rm) * 100.0, 1) if rm else None
    except Exception:
        pass
    return out or None


def _finish(model):
    """A last look for anything implausible that survived the repairs, so a model
    that is wrong says so instead of being presented as sound."""
    from minemodelingpro import sanity as SANITY
    flags = list(model.get("integrity") or [])
    flags += SANITY.check_model(model)
    model["integrity"] = flags or None
    model["ok"] = not any(f.get("level") == "bad" for f in flags)
    return model


def hole_xyz(h, md):
    """3D positions at measured depths along a hole (min-curvature path when the
    hole has a downhole survey, else straight on collar azimuth/dip)."""
    md = np.asarray(md, float)
    p = h.get("path")
    if p is not None:
        pm, px, py, pz = p
        if md.size and md.max() > pm[-1]:
            # extend on the last leg direction
            v = np.array([px[-1] - px[-2], py[-1] - py[-2], pz[-1] - pz[-2]]) / max(pm[-1] - pm[-2], 1e-6)
            pm = np.append(pm, md.max()); ext = md.max() - p[0][-1]
            px = np.append(px, px[-1] + v[0] * ext); py = np.append(py, py[-1] + v[1] * ext); pz = np.append(pz, pz[-1] + v[2] * ext)
        return np.stack([h["x"] + np.interp(md, pm, px), h["y"] + np.interp(md, pm, py), h["z"] + np.interp(md, pm, pz)], 1)
    d = _dir(h["az"], h["dip"])
    return np.stack([h["x"] + md * d[0], h["y"] + md * d[1], h["z"] + md * d[2]], 1)


VIEWER_JS = os.path.join(_HERE, "viewer.js")


def write_viewer(model, out_html):
    """Write a model page. The renderer lives in a shared viewer.js next to the
    pages (and is copied there when missing or stale), so each model page carries
    only its own data."""
    tmpl = open(_VIEWER_TMPL).read()
    try:
        dest = os.path.join(os.path.dirname(out_html) or ".", "viewer.js")
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        import shutil as _sh
        if (not os.path.exists(dest)) or os.path.getmtime(VIEWER_JS) > os.path.getmtime(dest):
            _sh.copyfile(VIEWER_JS, dest)
        # the Studio app renders private models with this same shell + viewer.js
        shell = os.path.join(os.path.dirname(dest), "_shell.html")
        if (not os.path.exists(shell)) or os.path.getmtime(_VIEWER_TMPL) > os.path.getmtime(shell):
            _sh.copyfile(_VIEWER_TMPL, shell)
    except Exception:
        pass
    title = model["project"] + (" — " + model["company"] if model.get("company") else "")
    # stamp the renderer's own mtime into its URL: a browser holding an old viewer.js
    # must not be able to shadow a new one
    try:
        stamp = str(int(os.path.getmtime(VIEWER_JS)))
    except Exception:
        stamp = datetime.datetime.utcnow().strftime("%Y%m%d%H%M")
    html = (tmpl.replace("__TITLE__", _esc(title))
                .replace("__BUILD__", stamp)
                .replace("__PROJECT__", _esc(model["project"]))
                .replace("__MODEL_JSON__", json.dumps(model, separators=(",", ":")).replace("</", "<\\/")))
    os.makedirs(os.path.dirname(out_html) or ".", exist_ok=True)
    open(out_html, "w").write(html)
    return out_html


def _esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ thumbnails
def thumb_svg(m, w=360, h=190):
    """A small plan view of the drill pattern, holes coloured by their best grade.

    The gallery is a library of deposits; a name and two numbers do not tell them
    apart, but the drill pattern does — a 900-hole grid looks nothing like four
    scout holes on a ridge."""
    holes = m.get("holes") or []
    if not holes:
        return None
    el = m["elements"][m["primary"]]
    bins = el.get("bins") or []
    cols = el.get("colors") or []
    best = {}
    for sgm in el.get("segments") or []:
        i, g = sgm[0], sgm[3]
        if g > best.get(i, 0):
            best[i] = g
    # frame on the body of the drilling, not on one stray hole 20 km away
    xs = np.array([hh[1] for hh in holes], float); ys = np.array([hh[2] for hh in holes], float)
    if len(xs) > 12:
        x0, x1 = np.percentile(xs, [2, 98]); y0, y1 = np.percentile(ys, [2, 98])
    else:
        x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    span = max(float(x1 - x0), float(y1 - y0), 50.0) * 1.08
    cx = float(x0 + x1) / 2; cy = float(y0 + y1) / 2
    pad = 10
    sc = min((w - 2 * pad), (h - 2 * pad)) / span
    def P(x, y):                       # north up, east right
        return (w / 2 + (x - cx) * sc, h / 2 - (y - cy) * sc)
    def colour(i):
        g = best.get(i)
        if not g or not bins:
            return None
        k = 0
        for j, b in enumerate(bins):
            if g >= b:
                k = j
        return cols[min(k, len(cols) - 1)] if cols else "#D71920"
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
             f'role="img" aria-label="drill plan">',
             f'<rect width="{w}" height="{h}" fill="#f7f9fb"/>']
    # faint graticule
    for gx in range(1, 6):
        parts.append(f'<line x1="{gx * w / 6:.0f}" y1="0" x2="{gx * w / 6:.0f}" y2="{h}" stroke="#e8edf2"/>')
    for gy in range(1, 3):
        parts.append(f'<line x1="0" y1="{gy * h / 3:.0f}" x2="{w}" y2="{gy * h / 3:.0f}" stroke="#e8edf2"/>')
    # a thumbnail does not need 900 holes drawn: keep every assayed hole and thin the
    # rest, so the file stays a few KB
    idx = list(range(len(holes)))
    plain = [i for i in idx if i not in best]
    if len(plain) > 320:
        step = len(plain) / 320.0
        keep = {plain[int(k * step)] for k in range(320)}
        idx = [i for i in idx if i in best or i in keep]
    # one path per colour keeps the file small (a few KB) however many holes there are
    lanes = defaultdict(list)
    dots = defaultdict(list)
    for i in idx:
        hh = holes[i]
        az = math.radians(float(hh[4] or 0.0)); dip = math.radians(float(hh[5] or -90.0))
        run = max(0.0, float(hh[6] or 0.0)) * math.cos(dip)
        ax, ay = P(hh[1], hh[2])
        bx, by = P(hh[1] + run * math.sin(az), hh[2] + run * math.cos(az))
        c = colour(i)
        if max(abs(ax), abs(bx)) > 4 * w or max(abs(ay), abs(by)) > 4 * h:
            continue                      # an outlier hole outside the framed body
        lanes[c or "plain"].append(f"M{ax:.1f} {ay:.1f}L{bx:.1f} {by:.1f}")
        if c:
            dots[c].append(f"M{ax - 2.2:.1f} {ay:.1f}a2.2 2.2 0 1 0 4.4 0a2.2 2.2 0 1 0-4.4 0")
    if lanes.get("plain"):
        parts.append(f'<path d="{"".join(lanes.pop("plain"))}" stroke="#b9c3cd" stroke-width="1.5" '
                     f'fill="none" stroke-linecap="round"/>')
    for c, d in lanes.items():
        parts.append(f'<path d="{"".join(d)}" stroke="{c}" stroke-width="2.6" fill="none" '
                     f'stroke-linecap="round" opacity=".95"/>')
    for c, d in dots.items():
        parts.append(f'<path d="{"".join(d)}" fill="{c}"/>')
    parts.append("</svg>")
    return "".join(parts)


def write_thumb(m, path):
    svg = thumb_svg(m)
    if not svg:
        return None
    with open(path, "w") as f:
        f.write(svg)
    return path


def card_of(m):
    """The gallery row for one model: what it is, how much real data stands behind
    it, and what it adds up to at the opening cut-off."""
    pe = m["elements"][m["primary"]]
    cu = pe.get("contained_unit") or contained_unit(m["primary"], pe["unit"])
    best_res = next((r for r in m["resources"] if r.get("contained_unit") == cu and r.get("contained")
                     and (not r.get("element") or r["element"] == m["primary"].replace("Eq", ""))), None)
    gt = pe.get("gt") or []
    cut = pe.get("default_cutoff") or (pe["bins"][1] if len(pe.get("bins") or []) > 1
                                       else (pe.get("bins") or [0])[0])
    row = next((r for r in gt if r[0] >= cut), (gt[0] if gt else [0, 0, 0, 0]))
    c = m["counts"]
    # how much a model is worth looking at: assayed holes and intervals, with credit
    # for a published resource to check against
    score = (c.get("assayed_holes") or 0) * 3 + (c.get("intervals") or 0) + \
            (160 if best_res else 0) + (40 if (c.get("reports") or 0) else 0)
    return {"slug": m["slug"], "project": m["project"], "company": m.get("company"),
            "region": m.get("region"), "element": m["primary"],
            "elements": list(m["elements"].keys()), "unit": pe["unit"],
            "counts": c, "updated": m.get("updated"), "kinds": m.get("kinds"),
            "max": pe["stats"]["max"], "terrain": bool(m.get("terrain")),
            "cut": row[0], "tonnes": row[1], "grade": row[2], "contained": row[3],
            "contained_unit": cu, "score": score,
            "block": (pe.get("blocks") or {}).get("size"),
            "block_source": ((pe.get("blocks") or {}).get("params") or {}).get("block_source"),
            "resource": ({"contained": best_res.get("contained"), "unit": best_res.get("contained_unit"),
                          "date": best_res.get("date")} if best_res else None)}


# --------------------------------------------------------------- build all
def _validation():
    """MMP's measured track record, for the pages to quote.

    A deposit with no filed resource is the case MMP exists for, and the only
    honest basis for trusting one of those models is how the same method scores
    where a filed statement does exist. ``scripts/validate.py`` writes that file."""
    try:
        path = os.path.join(_ROOT, "data", "keep", "mmp_validation.json")
        d = json.load(open(path))
        h = d.get("headline") or {}
        if not h.get("n"):
            return None
        return {"n": h["n"], "median_ratio": h.get("median_ratio"),
                "within_1_5x": h.get("within_1_5x"), "within_2x": h.get("within_2x"),
                "covered_n": h.get("covered_n"),
                "covered_median": h.get("covered_median"),
                "covered_within_1_5x": h.get("covered_within_1_5x"),
                "bands": h.get("bands"),
                "tiers": (d.get("tiers") or {}).get("n") and {
                    "n": d["tiers"]["n"],
                    "filed_mi_share": d["tiers"].get("filed_mi_share_median"),
                    "mmp_top2_share": d["tiers"].get("mmp_top2_share_median")},
                "generated": d.get("generated")}
    except Exception:
        return None


def _index_entry(m, site_base):
    """One project's row in models_index.json (Closeology deep-links through it)."""
    slug = m["slug"]
    e = {"slug": slug, "url": site_base + "models/" + slug + ".html", "project": m["project"],
         "company": m.get("company"), "region": m.get("region"), "element": m["primary"],
         "updated": m.get("updated"), "source": "+".join(m.get("kinds") or []),
         "holes": m["counts"]["holes"], "samples": m["counts"]["intervals"],
         "releases": [s["url"] for s in m["sources"]
                      if s["kind"] == "news release" and s.get("url")]}
    if (m.get("frame") or {}).get("lat0") is not None:
        e["center"] = [m["frame"]["lat0"], m["frame"]["lon0"]]
    return e


def cap_address_space(share=0.72, verbose=True):
    """Make a runaway allocation a catchable error instead of a killed process.

    SIX WEEKS OF NO GALLERY CAME DOWN TO THIS. `sudbury-area-wm` is 230 collars
    scattered over 63 x 53 km of the Sudbury basin -- a regional compilation,
    not a deposit -- carrying a 6 x 5 x 5 m block size out of a report, and
    mining.py builds a lattice over that footprint. The allocations cascade past
    5 GB and the KERNEL kills the process: SIGKILL, uncatchable, no traceback,
    no exit code worth reading. Every guard in build_all is powerless against
    it, because there is no exception to catch and no process left to catch it
    -- the workflow step fails, the commit step never runs, and the night's
    pages are thrown away. A run that FAILS at 33 to 44 minutes instead of being
    cancelled at the 45-minute limit is exactly this, landing wherever that one
    project happens to sit in the order.

    An address-space ceiling turns it into a MemoryError, which numpy raises,
    the per-project try/except catches, and the build survives. Measured on that
    project with a 3 GB ceiling: "Unable to allocate 488. MiB for an array with
    shape (31979772, 2)", the mining step declined itself, AND THE PROJECT
    BUILT -- the whole model, page and all, from a build that otherwise takes
    the entire run down with it.

    The share is deliberately loose. This is not a memory budget and must never
    behave like one: it is a backstop against the pathological case, so it has
    to sit well above anything a legitimate project needs (the heaviest measured
    build peaks at about 1 GB) while staying below the kernel's own trigger.
    MMP_MEM_CAP=0 switches it off; MMP_MEM_CAP=<MB> sets it outright.
    """
    try:
        import resource
    except ImportError:
        return None                      # not a POSIX host; nothing to do
    env = os.environ.get("MMP_MEM_CAP")
    if env not in (None, ""):
        try:
            mb = float(env)
        except ValueError:
            return None
        if mb <= 0:
            return None                  # explicitly off
        want = int(mb * 1e6)
    else:
        want = int(mem_budget_mb() * 1e6 * float(share))
    if want < 512e6:
        return None                      # too small to be anything but a trap
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            want = min(want, hard)
        if soft != resource.RLIM_INFINITY and soft <= want:
            return None                  # something already holds a tighter limit
        resource.setrlimit(resource.RLIMIT_AS, (want, hard))
    except (ValueError, OSError):
        return None
    if verbose:
        print("[model3d] address space capped at %.1f GB, so a runaway project "
              "is skipped rather than killing the run" % (want / 1e9), flush=True)
    return want


# No single project may spend the night. The budget is checked BETWEEN projects,
# so it cannot protect a run from one project that takes longer than the whole
# remaining allowance: sudbury-area-wm (305 holes) runs past nine minutes, and a
# project that starts at minute 34 and runs twelve is a job killed at its
# 45-minute limit with the commit step never reached -- which is what a run that
# FAILS at 33 to 44 minutes rather than being cancelled at 45 looks like.
#
# 300 s is twenty times the measured mean (about 14 s over a sample of 40), so it
# drops nothing ordinary. A project that exceeds it is named in the log and tried
# again the next night; it needs looking at, not waiting for.
PROJECT_CAP_S = 300.0


def with_time_cap(fn, seconds, *a, **kw):
    """Run fn, raising TimeoutError if it outstays its welcome.

    SIGALRM, so it interrupts work already in progress rather than checking a
    clock between steps -- the distinction that matters here, since the thing
    being bounded is one long call. Unavailable off the main thread and on
    platforms without it, where this degrades to running fn uncapped: bounding
    the night is a nice-to-have in a local run and the point of it is CI, which
    is Linux on the main thread.
    """
    try:
        import signal
    except ImportError:
        return fn(*a, **kw)
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        return fn(*a, **kw)
    secs = max(1, int(seconds))

    def _fire(_sig, _frm):
        raise TimeoutError("gave up after %d s" % secs)

    old = signal.signal(signal.SIGALRM, _fire)
    signal.alarm(secs)
    try:
        return fn(*a, **kw)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _restrict_distance(sdef):
    """How far a high-grade composite may carry its own measured value.

    Twice the style's halo: the halo is how far this kind of mineralisation is
    carried between holes at all, and a bonanza shoot informing its own vein
    needs that reach in both directions from the sample. 20 m where the style
    says nothing -- short enough that the grade stays in its own structure."""
    d = float((sdef or {}).get("halo_m") or 0.0) * 2.0
    return d if d > 0 else 20.0


def _page_model(path):
    """The model a built page carries, for a resumed build to reuse."""
    try:
        s = open(path, encoding="utf-8").read()
        i = s.index('<script id="model"')
        a = s.index(">", i) + 1
        b = s.index("</script>", a)
        return json.loads(s[a:b].replace("<\\/", "</"))
    except Exception:
        return None



def _sources_key(seq):
    """A project's sources as a sorted list of ids, for comparing two states."""
    out = []
    for x in (seq or []):
        if isinstance(x, dict):
            out.append(str(x.get("id") or x.get("url") or x.get("title") or ""))
        else:
            out.append(str(x))
    return sorted(k for k in out if k)


def _same_sources(m, ds):
    """Does this built page rest on exactly the sources the project has now?

    The version stamp says the page was built by this code; this says it was
    built from this data. Both have to hold before a page may be reused, or a
    new drill release would be skipped for looking recent enough."""
    a, b = _sources_key(m.get("sources")), _sources_key(ds.get("sources"))
    return bool(a) and a == b


# WHAT GETS BUILT FIRST DECIDES WHETHER NEW DRILLING EVER REACHES A MODEL.
#
# There are 761 projects and a night is 35 minutes, so a run that cannot reach
# the end is the ordinary case rather than the exception. In the order
# assemble() happens to return, "cannot reach the end" means every project past
# the cut-off waits — however long its new drilling has been sitting there — and
# a MODEL_VERSION bump makes all 761 pages stale at once, so that queue is the
# whole corpus. A release filed against a project late in the order could wait
# weeks behind pages being rebuilt for no reason but a version number.
#
# So the queue is ordered by WHY each project is stale, not by where it sorts:
#
#   NEW_DATA        its sources changed — new drilling or a new report
#   NEVER_BUILT     no page at all; nobody has ever seen this project
#   VERSION_BEHIND  its page predates this code — catch-up
#   CURRENT         reused, and costs only a page read
#
# New drilling therefore reaches its model on the next run whatever the size of
# the catch-up backlog, and the backlog itself goes oldest page first, so no
# project can be starved by the ones ahead of it.
NEW_DATA, NEVER_BUILT, VERSION_BEHIND, CURRENT = "new_data", "never_built", "behind", "current"
_RANK = {NEW_DATA: 0, NEVER_BUILT: 1, VERSION_BEHIND: 2, CURRENT: 3}


def staleness(ds, out_dir):
    """Why this project needs rebuilding, and when its page was last written."""
    pg = os.path.join(out_dir, ds["slug"] + ".html")
    try:
        age = os.path.getmtime(pg)
    except OSError:
        return NEVER_BUILT, 0.0
    m = _page_model(pg)
    if not m:
        return NEVER_BUILT, age          # a page that cannot be read is not a page
    if not _same_sources(m, ds):
        return NEW_DATA, age
    if m.get("model_version") != MODEL_VERSION:
        return VERSION_BEHIND, age
    return CURRENT, age


def build_order(datasets, out_dir, verbose=True):
    """The projects in the order a run that may not finish should build them.

    Oldest page first within each class, so the catch-up queue round-robins
    rather than rebuilding the same projects every night."""
    graded = [(_RANK[w], age, i, ds)
              for i, ds in enumerate(datasets)
              for w, age in [staleness(ds, out_dir)]]
    graded.sort(key=lambda t: (t[0], t[1], t[2]))
    if verbose:
        n = {}
        for rank, _, _, _ in graded:
            n[rank] = n.get(rank, 0) + 1
        print("[model3d] queue: %d with new sources, %d never built, %d behind v%d, "
              "%d current" % (n.get(0, 0), n.get(1, 0), n.get(2, 0),
                              MODEL_VERSION, n.get(3, 0)), flush=True)
    return [ds for _, _, _, ds in graded]


def build_all(site_dir="site", only=None, verbose=True, resume_after=None):
    """One model page per PROJECT (all sources merged), the gallery, and
    models_index.json (Closeology's drill radar deep-links release URLs to it).

    `resume_after` is a unix time: a project whose page was written after it is
    taken as already built from the current inputs and reused, so a build that
    stopped three hours in is picked up rather than started over. The gallery and
    the index are assembled from every page present either way."""
    out_dir = os.path.join(site_dir, "models")
    os.makedirs(out_dir, exist_ok=True)
    cap_address_space(verbose=verbose)
    site_base = os.environ.get("MMP_SITE_URL", "https://jaydeepdive.github.io/minemodelingpro/")
    if not site_base.endswith("/"):
        site_base += "/"
    datasets = P.assemble(verbose=verbose)
    if only:
        datasets = [d for d in datasets if any(o in d["slug"] for o in only)]
    # new drilling before version catch-up — see build_order
    datasets = build_order(datasets, out_dir, verbose=verbose)
    cards, index = [], []
    built = set()
    # A BUILD THAT CANNOT FINISH PUBLISHES NOTHING, AND THAT IS HOW THE GALLERY
    # WENT SIX WEEKS WITHOUT AN UPDATE.
    #
    # Every scheduled run from late October was cancelled on the job timeout, so
    # the commit step never ran and the next night started from scratch — and
    # because MODEL_VERSION had moved, every one of 616 pages was stale again.
    # A version bump therefore guaranteed the gallery could never catch up.
    #
    # Two things fix that without anyone touching CI. A page already built BY
    # THIS CODE from exactly the sources the project still has is reused, so an
    # ordinary night rebuilds only what actually changed; and a time budget
    # stops the run cleanly while there is still time to commit, so each night
    # banks its progress and the next resumes.
    # Default ON, and below the CI job's own limit, because the failure this
    # exists to prevent is silent: the runner kills the job, the commit step
    # never runs, and the night's work is thrown away. Set MMP_BUILD_BUDGET_S=0
    # for an unbounded local run.
    # 1,500 s, NOT 2,100. The budget has to leave room for everything else in
    # the job, and it did not. The nightly workflow runs closeology_sync, then
    # a shard rebuild, then export, and only then this -- all inside one
    # `timeout-minutes: 45`. A 2,100 s budget measured from the START OF THIS
    # FUNCTION therefore overruns the job whenever the three steps ahead of it
    # take more than ten minutes, and the runner kills the job before the
    # commit step, which throws the night away exactly as the timeout used to.
    # No gallery commit appeared on either of the two nights after the budget
    # shipped, which is the symptom of precisely that.
    #
    # 25 minutes leaves 20 for the rest of the job and costs very little, now
    # that the queue is ordered: the projects carrying new drilling are built
    # in the first few minutes and the tail of the budget is only ever
    # version catch-up, which resumes the following night.
    _b = os.environ.get("MMP_BUILD_BUDGET_S")
    budget = float(_b) if _b not in (None, "") else 1500.0
    t_start = time.time()
    partial = False

    def _fold(m_, slug_):
        """Put one page into the gallery and the index. Never raise.

        A NIGHT'S WORK USED TO HANG ON EVERY PAGE PARSING CLEANLY. card_of and
        _index_entry were called unguarded in three places -- the reuse path, the
        carry-forward path after the budget, and the fresh build -- so one
        malformed page anywhere in 761 projects raised, build_all died, and the
        workflow's commit step never ran. The pages were already written to
        disk; the run threw them away on the way out. That is the same failure
        as the original timeout wearing different clothes, and it is consistent
        with runs that FAILED at 33 to 44 minutes rather than being cancelled at
        the 45-minute limit.

        A project that cannot be folded is left out of this gallery build and
        said out loud. Its page stays on disk and the next run tries again.
        """
        try:
            cards.append(card_of(m_))
            index.append(_index_entry(m_, site_base))
            return True
        except Exception as ex:
            if verbose:
                print("[model3d] %s: kept its page, left out of the gallery: %s"
                      % (slug_, str(ex)[:90]), flush=True)
            return False

    def _reuse(ds_):
        """That project's existing page, if it is current for this code and inputs."""
        pg_ = os.path.join(out_dir, ds_["slug"] + ".html")
        if not os.path.exists(pg_):
            return None
        m_ = _page_model(pg_)
        if not m_ or m_.get("model_version") != MODEL_VERSION:
            return None
        return m_ if _same_sources(m_, ds_) else None

    for di, ds in enumerate(datasets):
        if budget and (time.time() - t_start) > budget:
            # out of time: keep every page already on disk that is still current,
            # so the gallery and the index do not lose the projects not reached
            partial = True
            for rest in datasets[di:]:
                m_ = _reuse(rest)
                if m_:
                    built.add(rest["slug"] + ".html"); built.add(rest["slug"] + ".svg")
                    _fold(m_, rest["slug"])
                else:
                    pg_ = os.path.join(out_dir, rest["slug"] + ".html")
                    if os.path.exists(pg_):
                        built.add(rest["slug"] + ".html")
                        built.add(rest["slug"] + ".svg")
                        mm = _page_model(pg_)
                        if mm:
                            _fold(mm, rest["slug"])
            if verbose:
                print("[model3d] budget of %.0fs reached after %d of %d projects — "
                      "committing progress, the next run resumes"
                      % (budget, di, len(datasets)), flush=True)
            break
        if not resume_after:
            m = _reuse(ds)
            if m:
                built.add(ds["slug"] + ".html"); built.add(ds["slug"] + ".svg")
                _fold(m, ds["slug"])
                continue
        if resume_after:
            pg = os.path.join(out_dir, ds["slug"] + ".html")
            try:
                fresh = os.path.getmtime(pg) >= float(resume_after)
            except OSError:
                fresh = False
            if fresh:
                m = _page_model(pg)
                # a resumed run may not skip a page the modelling code has moved
                # past: "built recently" and "built by this code" are not the
                # same thing, and the whole point of the stamp is to tell them apart
                if m and m.get("model_version") != MODEL_VERSION:
                    m = None
                if m:
                    built.add(ds["slug"] + ".html")
                    built.add(ds["slug"] + ".svg")
                    _fold(m, ds["slug"])
                    continue
        # capped at the project limit, and never at more than the budget has
        # left, so the run cannot overrun the job inside a single project
        _cap = PROJECT_CAP_S
        _env_cap = os.environ.get("MMP_PROJECT_CAP_S")
        if _env_cap not in (None, ""):
            _cap = float(_env_cap)
        if budget and _cap:
            _cap = min(_cap, max(30.0, budget - (time.time() - t_start)))
        try:
            if _cap:
                m = with_time_cap(build_project, _cap, ds, verbose=verbose)
            else:
                m = build_project(ds, verbose=verbose)
        except Exception as ex:
            if verbose:
                print(f"[model3d] skip {ds['slug']}: {str(ex)[:100]}")
            continue
        slug = m["slug"]
        write_viewer(m, os.path.join(out_dir, slug + ".html"))
        built.add(slug + ".html")
        write_thumb(m, os.path.join(out_dir, slug + ".svg"))
        built.add(slug + ".svg")
        _fold(m, slug)
        if verbose:
            print(f"[model3d] {slug}: {m['counts']['holes']}h {m['counts']['intervals']}iv "
                  f"{m['counts']['blocks']}blk {m['primary']} kinds={m.get('kinds')} terrain={'y' if m.get('terrain') else 'n'}")
    # remove stale model pages (old per-source pages) — keep the three.js runtime.
    # NEVER on a partial run: the projects the budget did not reach have no entry
    # in `built`, and sweeping them would delete the gallery a page at a time.
    if not only and not partial:
        for f in os.listdir(out_dir):
            if f.endswith((".html", ".svg")) and f not in built and not f.startswith("_"):
                try:
                    os.remove(os.path.join(out_dir, f))  # stale model pages (keep _shell.html)
                except OSError:
                    pass                                 # a page we cannot sweep is not a reason to lose the run
    # EVERY STEP FROM HERE ON IS GUARDED, because every page is already written
    # and the only thing left to lose is the night. If the gallery or the index
    # cannot be rebuilt, say so and return: the workflow's commit step then runs
    # and the pages reach the site, with the previous gallery still in place.
    try:
        _write_gallery(cards, os.path.join(site_dir, "models.html"))
    except Exception as ex:
        if verbose:
            print("[model3d] gallery page not rebuilt, pages kept: %s"
                  % str(ex)[:120], flush=True)
    # the landing page shows one real model; keep it in step with the build
    hero = _hero_slug(os.environ.get("MMP_HERO_SLUG", "murray-brook"), out_dir, index)
    if not only and hero and os.path.exists(os.path.join(out_dir, hero + ".html")):
        try:
            sys.path.insert(0, os.path.join(_ROOT, "scripts"))
            import hero_model
            hero_model.build(hero, site_dir)
        except Exception as ex:
            if verbose:
                print(f"[model3d] hero: {str(ex)[:120]}")
    by_release = {}
    try:
        for e in index:
            for u in e.get("releases") or []:
                by_release[u] = e["url"]
        if not only:
            # Closeology's drill radar deep-links through this file, so it is
            # written whole or not at all rather than truncated by a fault
            # halfway through a 761-project dump.
            _blob = json.dumps({"generated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ"),
                                "site": site_base, "count": len(index), "models": index,
                                "by_release": by_release}, separators=(",", ":"))
            with open(os.path.join(site_dir, "models_index.json"), "w") as _fh:
                _fh.write(_blob)
    except Exception as ex:
        if verbose:
            print("[model3d] models_index.json not rewritten, pages kept: %s"
                  % str(ex)[:120], flush=True)
    if verbose:
        print(f"[model3d] built {len(cards)} project model(s); {len(by_release)} release links")
    return cards


def _hero_slug(want, out_dir, index):
    """The model the landing page shows.

    A hard-coded slug goes stale the moment the corpus is refreshed: enlarging the
    report catalogue renamed `murray-brook` to `murray-brook-mqm`, the file the
    landing page wanted stopped existing, and the hero quietly stayed as it was
    from a build weeks earlier. So the name is a preference, not a requirement —
    the same project under a new suffix is taken first, and failing that the
    best-drilled model there is."""
    if want and os.path.exists(os.path.join(out_dir, want + ".html")):
        return want
    if want:
        pre = [e["slug"] for e in index if e["slug"].startswith(want + "-")]
        if pre:
            return sorted(pre, key=lambda s: -next(
                (e["samples"] or 0) for e in index if e["slug"] == s))[0]
    if index:
        return max(index, key=lambda e: (e.get("samples") or 0))["slug"]
    return None


def _write_gallery(cards, out_html):
    try:
        import site_theme as T
        head, foot, css, fonts = (T.header("models.html"), T.footer(), T.THEME_CSS, T.FONTS)
    except Exception:
        head = foot = fonts = ""
        css = ""
    data = json.dumps(sorted(cards, key=lambda c: (c["project"] or "").lower()), separators=(",", ":"))
    tmpl = open(os.path.join(_HERE, "gallery.html")).read()
    html = (tmpl.replace("__FONTS__", fonts).replace("__THEME_CSS__", css).replace("__HEADER__", head)
                .replace("__FOOTER__", foot).replace("__CARDS_JSON__", data.replace("</", "<\\/"))
                .replace("__N__", str(len(cards))))
    open(out_html, "w").write(html)


if __name__ == "__main__":
    import sys
    only = sys.argv[1:] or None
    build_all("site", only=only)
