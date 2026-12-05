"""Does the model's answer depend on the size of the grid it was computed on?

It must not. Tonnes, grade and contained metal are properties of the rock; the
block lattice is an arithmetic convenience. If halving the block edge changes
the contained metal, then the published figure is partly a property of a
parameter nobody chose on geological grounds -- and on a narrow vein that is
the dominant error, because a 10 x 10 x 6 m block cannot represent a 3 m vein:
whole blocks are either in the body or out of it, so a vein a third of a block
wide is modelled three times too thick.

This is the acceptance test for partial (percent) block tonnage, the standard
answer to narrow bodies: report each block's ORE FRACTION rather than counting
it whole. The test is run BEFORE that work so the size of the fault is measured
rather than assumed, and so the fix can be held to making these columns agree.

    PYTHONPATH=src python3 scripts/blocksize_invariance.py langis-brixton-metals ...
    PYTHONPATH=src python3 scripts/blocksize_invariance.py --veins 8
"""
import json, os, statistics, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

OUT = os.environ.get("MMP_BSI_OUT", "/tmp/blocksize_invariance.json")
SIZES = [float(x) for x in (os.environ.get("MMP_BSI_SIZES") or "12,8,5,3").split(",")]


def whole_model(m):
    """The project's own total tonnes, grade and contained metal for its primary."""
    el = m.get("primary")
    eo = (m.get("elements") or {}).get(el) or {}
    bl = eo.get("blocks") or {}
    # gt is a list of [cut-off, tonnes, grade, contained metal]; row 0 is the
    # whole model, which is the figure that must not depend on the lattice
    gt = eo.get("gt") or []
    if not gt or not isinstance(gt[0], (list, tuple)) or len(gt[0]) < 4:
        return None
    cut, t, g, c = gt[0][0], gt[0][1], gt[0][2], gt[0][3]
    return {"el": el, "unit": eo.get("unit"),
            "blocks": bl.get("n_total"), "tpb": bl.get("tonnes_per_block"),
            "tonnes": t, "grade": g, "contained": c, "cut": cut}


def main():
    from minemodelingpro import projects as P, model3d as M
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    ds = P.assemble(verbose=False)
    by = {d["slug"]: d for d in ds}
    if "--veins" in sys.argv:
        n = int(args[-1]) if args and args[-1].isdigit() else 8
        args = [d["slug"] for d in ds
                if len(d.get("holes") or ()) >= 60][:n]
    if not args:
        print(__doc__); return
    rows = []
    for slug in args:
        d = by.get(slug)
        if not d:
            print("%s: no dataset" % slug); continue
        r = {"slug": slug, "by_size": {}}
        for b in SIZES:
            t0 = time.time()
            try:
                m = M.build_project(d, settings={"block": [b, b, b]}, verbose=False)
            except Exception as e:
                r["by_size"][str(b)] = {"error": "%s: %s" % (type(e).__name__, str(e)[:70])}
                continue
            w = whole_model(m)
            if w:
                w["secs"] = round(time.time() - t0, 1)
            r["by_size"][str(b)] = w
        rows.append(r)
        json.dump(rows, open(OUT, "w"), indent=1, default=str)
        show(r)
    report(rows)


def show(r):
    print("\n%s" % r["slug"])
    print("  %6s %10s %12s %10s %14s %10s" %
          ("block", "blocks", "tonnes", "grade", "contained", "secs"))
    base = None
    for b in SIZES:
        v = r["by_size"].get(str(b))
        if not v or v.get("error"):
            print("  %6.1f  %s" % (b, (v or {}).get("error", "no model"))); continue
        if base is None:
            base = v
        print("  %6.1f %10s %12s %10s %14s %10s" %
              (b, v.get("blocks"), _n(v.get("tonnes")), _g(v.get("grade")),
               _n(v.get("contained")), v.get("secs")))
    if base:
        fin = [r["by_size"].get(str(b)) for b in SIZES]
        fin = [v for v in fin if v and not v.get("error") and v.get("contained")]
        if len(fin) >= 2:
            cs = [float(v["contained"]) for v in fin]
            ts = [float(v["tonnes"]) for v in fin]
            print("  contained metal spans %.2fx  (%s -> %s), tonnage %.2fx"
                  % (max(cs) / min(cs) if min(cs) else 0, _n(cs[0]), _n(cs[-1]),
                     max(ts) / min(ts) if min(ts) else 0))


def _n(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    for u, d in (("G", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(v) >= d:
            return "%.2f%s" % (v / d, u)
    return "%.0f" % v


def _g(v):
    try:
        return "%.1f" % float(v)
    except (TypeError, ValueError):
        return "-"


def report(rows):
    sp = []
    for r in rows:
        fin = [r["by_size"].get(str(b)) for b in SIZES]
        fin = [v for v in fin if v and not v.get("error") and v.get("contained")]
        if len(fin) >= 2:
            cs = [float(v["contained"]) for v in fin]
            if min(cs):
                sp.append(max(cs) / min(cs))
    if sp:
        print("\n%d project(s): contained metal spans a median %.2fx across block "
              "sizes %s m" % (len(sp), statistics.median(sp),
                              "/".join("%g" % s for s in SIZES)))
        print("worst %.2fx, best %.2fx  (1.00x is the only defensible answer)"
              % (max(sp), min(sp)))
    print("wrote", OUT)


if __name__ == "__main__":
    if "--report" in sys.argv:
        report(json.load(open(OUT)))
    else:
        main()
