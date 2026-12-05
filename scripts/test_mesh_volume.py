"""Does the wireframe know its own volume?

The block model's tonnage is a block count times a constant, and the block count
is a rasterisation of the body at the lattice's resolution -- which is why the
answer moves by up to 3.34x with the block size (scripts/blocksize_invariance.py).
The correction needs the body's TRUE volume, and the wireframe already carries
the geometry to give it exactly: a closed triangulated surface.

These checks hold mesh_volume to shapes whose volume is known in closed form,
because a volume integral over a mesh is exactly the kind of calculation that
returns a confident wrong number. They also pin the refusal that matters: an
open surface must not be given a volume at all."""
import math, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import numpy as np
from minemodelingpro import domain as DOM

ok = fail = 0


def near(name, got, want, tol=1e-6):
    global ok, fail
    rel = abs(got - want) / max(abs(want), 1e-12)
    if rel <= tol:
        ok += 1
    else:
        fail += 1
        print("FAIL %s: got %.6g want %.6g (%.3g%% out)" % (name, got, want, 100 * rel))


def says(name, got, want):
    global ok, fail
    if got == want:
        ok += 1
    else:
        fail += 1
        print("FAIL %s: got %r want %r" % (name, got, want))


def cube(s=1.0, at=(0.0, 0.0, 0.0)):
    """A unit cube as 8 vertices and 12 outward triangles."""
    o = np.asarray(at, float)
    V = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                  [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float) * s + o
    F = np.array([[0, 2, 1], [0, 3, 2],      # bottom
                  [4, 5, 6], [4, 6, 7],      # top
                  [0, 1, 5], [0, 5, 4],
                  [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6],
                  [3, 0, 4], [3, 4, 7]], np.int64)
    return V, F


def sphere(r=1.0, n=48):
    """A UV sphere, for a curved closed surface with a known limit."""
    th = np.linspace(0, math.pi, n)
    ph = np.linspace(0, 2 * math.pi, 2 * n, endpoint=False)
    T, P = np.meshgrid(th, ph, indexing="ij")
    V = np.stack([r * np.sin(T) * np.cos(P), r * np.sin(T) * np.sin(P),
                  r * np.cos(T)], -1).reshape(-1, 3)
    F = []
    w = len(ph)
    for i in range(len(th) - 1):
        for j in range(w):
            a = i * w + j
            b = i * w + (j + 1) % w
            c = (i + 1) * w + j
            d = (i + 1) * w + (j + 1) % w
            F.append([a, c, d]); F.append([a, d, b])
    return V, np.asarray(F, np.int64)


# ---- shapes with a known volume --------------------------------------------
V, F = cube(1.0)
v, closed = DOM.mesh_volume(V, F)
near("a unit cube encloses 1 m3", v, 1.0)
says("and is closed", closed, True)

V, F = cube(3.0)
near("a 3 m cube encloses 27 m3", DOM.mesh_volume(V, F)[0], 27.0)

# A DEPOSIT IS NOT AT THE ORIGIN. Projected coordinates put a vein 500 km from
# it, and differencing numbers that large to recover a 3 m slab is where a
# volume integral loses its precision -- so the far-from-origin case is pinned.
V, F = cube(3.0, at=(498_000.0, 5_421_000.0, 310.0))
near("a cube half a million metres from the origin still encloses 27 m3",
     DOM.mesh_volume(V, F)[0], 27.0, tol=1e-6)

# A THIN SLAB IS THE CASE THAT MATTERS: a 3 m vein over 400 x 300 m of ground.
V, F = cube(1.0)
V = V * np.array([400.0, 300.0, 3.0]) + np.array([498_000.0, 5_421_000.0, 310.0])
near("a 400 x 300 x 3 m slab encloses 360,000 m3",
     DOM.mesh_volume(V, F)[0], 400 * 300 * 3.0)

V, F = sphere(2.0, 64)
near("a sphere of radius 2 encloses 4/3 pi r^3 to a thousandth",
     DOM.mesh_volume(V, F)[0], 4.0 / 3.0 * math.pi * 8.0, tol=2e-3)

# winding must not decide the answer: a volume is positive either way
V, F = cube(2.0)
near("reversing the winding does not negate the volume",
     DOM.mesh_volume(V, F[:, ::-1].copy())[0], 8.0)

# ---- the refusals ----------------------------------------------------------
# An open sheet's "volume" depends on the reference point, so it must be
# reported as not closed and never trusted as a volume.
V, F = cube(1.0)
says("a cube with its top removed is not closed",
     DOM.mesh_volume(V, F[2:].copy())[1], False)

flat_v = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float)
flat_f = np.array([[0, 1, 2], [0, 2, 3]], np.int64)
says("a flat two-triangle patch is not closed",
     DOM.mesh_volume(flat_v, flat_f)[1], False)
near("and a flat patch encloses nothing", DOM.mesh_volume(flat_v, flat_f)[0],
     0.0, tol=1e9)

says("an empty mesh is not closed", DOM.mesh_volume(np.zeros((0, 3)), np.zeros((0, 3), np.int64))[1], False)
near("an empty mesh encloses nothing",
     DOM.mesh_volume(np.zeros((0, 3)), np.zeros((0, 3), np.int64))[0], 0.0, tol=1e9)

# a sheet_mesh built by the domain itself must come out closed, because that is
# the mesh the volume will actually be taken over
cent = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [10, 10, 0],
                 [5, 5, 0], [20, 5, 0]], float)
faces = np.array([[0, 1, 4], [0, 4, 2], [1, 3, 4], [2, 4, 3], [1, 5, 3]], np.int64)
sm = DOM.sheet_mesh(cent, faces, np.array([[0, 0, 1.0]] * 6), np.full(6, 2.0))
says("the domain's own sheet_mesh is closed", DOM.mesh_volume(*sm)[1], True)
# a 2 m slab over the triangulated area: area x thickness, independently computed
a, b, c = cent[faces[:, 0]], cent[faces[:, 1]], cent[faces[:, 2]]
area = float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2.0)
near("and encloses its own area x thickness", DOM.mesh_volume(*sm)[0],
     area * 2.0, tol=1e-9)

# ---- THE BUG THIS FOUND, pinned -------------------------------------------
# sheet_mesh stitched its rim with the opposite winding to its caps. That is a
# CLOSED surface -- every edge used twice -- and it returns a third of the right
# volume, because inward-facing walls subtract what the caps added. Rebuild the
# old rim here and assert both halves: the volume is wrong AND the orientation
# check catches it.
def old_sheet_mesh(cent, faces, normal, thick):
    faces = np.asarray(faces, int)
    n = len(cent)
    half = (np.asarray(thick, float) * 0.5)[:, None]
    nrm = np.asarray(normal, float)
    V = np.vstack([cent + half * nrm, cent - half * nrm])
    T = [faces, faces[:, ::-1] + n]
    be = DOM._boundary_edges(faces)
    a, b = be[:, 0], be[:, 1]
    T.append(np.stack([a, b, b + n], 1))          # the fault: inward
    T.append(np.stack([a, b + n, a + n], 1))
    return V, np.vstack(T).astype(np.int64)


bad = old_sheet_mesh(cent, faces, np.array([[0, 0, 1.0]] * 6), np.full(6, 2.0))
says("the old inward rim is still a closed surface",
     not len(DOM._boundary_edges(bad[1])), True)
says("but it is not consistently wound, and is caught",
     DOM.mesh_volume(*bad)[1], False)
bad_v = DOM.mesh_volume(*bad)[0]
says("and its volume was wrong by more than a factor of two",
     bad_v < area * 2.0 / 2.0, True)

# one triangle flipped anywhere is enough to invalidate a volume
V, F = cube(1.0)
F2 = F.copy(); F2[3] = F2[3][::-1]
says("a single inside-out face is caught", DOM.mesh_volume(V, F2)[1], False)

# and a surface where an edge is shared by three faces is not a solid
V, F = cube(1.0)
F3 = np.vstack([F, F[0:1]])
says("an edge on three faces is not watertight", DOM.mesh_volume(V, F3)[1], False)

# ---- the winding the vein builder actually delivers ------------------------
# Its slabs are closed and a few hundred faces are inside out, which subtract
# from the ones around them: Langis came back as 32,979 m3 for a body an order
# of magnitude larger. orient_volume re-orients first, so the winding a mesh
# happens to arrive in stops being able to change the answer.
rng = np.random.default_rng(11)
V, F = cube(1.0)
G = F.copy()
flip = rng.random(len(G)) < 0.5
G[flip] = G[flip][:, ::-1]
says("a scrambled cube is correctly reported as not consistently wound",
     DOM.mesh_volume(V, G)[1], False)
near("and re-orienting recovers its volume exactly",
     DOM.orient_volume(V, G)[0], 1.0)
says("the flips are reported, because a flipped face also renders inside out",
     DOM.orient_volume(V, G)[1]["faces_flipped"] > 0, True)

# SEPARATE SHELLS ARE THE NORMAL CASE: a deposit is many veins. Each is filled
# and measured on its own, so a shell that comes out globally inside out cannot
# subtract itself from its neighbours.
V2 = np.vstack([V, V + np.array([10.0, 0, 0])])
F2 = np.vstack([G, G + len(V)])
near("two separate cubes enclose 2 m3, not 0", DOM.orient_volume(V2, F2)[0], 2.0)
says("and are counted as two shells", DOM.orient_volume(V2, F2)[1]["shells"], 2)

# three cubes, one of them deliberately inverted as a whole
V3 = np.vstack([V2, V + np.array([20.0, 0, 0])])
F3 = np.vstack([F2, F[:, ::-1] + 2 * len(V)])
near("an inverted shell still adds its volume", DOM.orient_volume(V3, F3)[0], 3.0)

near("a scrambled 3 m cube far from the origin is still 27 m3",
     DOM.orient_volume(*(lambda vf: (vf[0], vf[1]))(
         (cube(3.0, at=(498_000.0, 5_421_000.0, 310.0))[0],
          (lambda f: np.where((rng.random((len(f), 1)) < 0.5), f[:, ::-1], f))(
              cube(3.0)[1]))))[0], 27.0)

# ---- sheet volume, for a surface that is genuinely open --------------------
sv = DOM.sheet_volume(flat_v * np.array([400.0, 300.0, 1.0]), flat_f,
                      np.full(4, 3.0))
near("a 400 x 300 m sheet 3 m thick holds 360,000 m3", sv, 400 * 300 * 3.0)
# a tapering sheet is the integral, not the mean x area: thickness 0 at two
# corners and 4 at the others over the same patch is half of a 4 m slab
sv2 = DOM.sheet_volume(flat_v * np.array([400.0, 300.0, 1.0]), flat_f,
                       np.array([0.0, 4.0, 4.0, 0.0]))
near("a sheet tapering 0 to 4 m holds half of a 4 m slab", sv2,
     400 * 300 * 4.0 / 2.0, tol=1e-9)
says("a thickness of the wrong length is refused rather than guessed",
     DOM.sheet_volume(flat_v, flat_f, np.full(7, 3.0)), None)
says("no thickness at all is refused", DOM.sheet_volume(flat_v, flat_f, None), None)

print("%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
