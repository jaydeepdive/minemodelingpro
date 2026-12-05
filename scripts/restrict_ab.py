"""Does switching outlier restriction on when the cap bites help? Measured.

cap_metal_guard refuses a cap that would remove more than a tenth of the metal.
Langis caps at 8,818 g/t and removes exactly 10% -- inside the budget, and still
a tenth of the silver taken off the samples that carry the vein. The change
under test switches outlier restriction on whenever the cap removes at least
RESTRICT_WHEN_CAP_TAKES of a metal, so the high grade informs its own vein at
the value measured and the cap applies only beyond that reach.

Only projects where the cap actually takes something can move, so arm "off" is
built first and arm "on" only where it removed enough. Scored at the cut-off
that reproduces the filed grade, and reported split by whether the filing and
its own published drilling describe the same rock -- a geometry or grade change
scored over the incomparable projects measures nothing (CLAUDE.md).

    PYTHONPATH=src python3 scripts/restrict_ab.py            # the whole population
    MMP_AB_OUT=/path.json PYTHONPATH=src python3 scripts/restrict_ab.py
"""
import json, os, statistics, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

OUT = os.environ.get("MMP_AB_OUT", "/tmp/restrict_ab.json")
MIN_HOLES = int(os.environ.get("MMP_AB_MIN_HOLES", "60"))


def score_one(m):
    from validate import published, at_their_grade, filed_element
    p = published(m)
    if not p:
        return None
    filed = float(p.get("mi_tonnes") or p.get("tonnes") or 0)
    cats = p.get("categories") or {}
    fg = None
    for k in ("M+I", "Total", "Measured", "Indicated", "Inferred"):
        v = (cats.get(k) or {}).get("grade")
        if v:
            fg = float(v); break
    el = filed_element(m, p) or m.get("primary")
    if not (filed and fg and el):
        return None
    got = at_their_grade(m, fg, el)
    if not got or not got.get("tonnes"):
        return None
    return {"el": el, "filed_t": filed, "filed_g": fg,
            "mmp_t": float(got["tonnes"]), "cut": got["cut"],
            "ratio": float(got["tonnes"]) / filed}


def blocks_of(m):
    el = m.get("primary")
    return ((m.get("elements") or {}).get(el) or {}).get("blocks") or {}


def build(ds, restrict):
    from minemodelingpro import model3d
    os.environ["MMP_RESTRICT"] = "on" if restrict else "off"
    return model3d.build_project(ds, verbose=False)


def main():
    from minemodelingpro import projects as P
    from minemodelingpro import model3d as M3
    done = {}
    if os.path.exists(OUT):
        done = {r["slug"]: r for r in json.load(open(OUT))}
        print("resuming with %d project(s) already measured" % len(done), flush=True)
    ds = P.assemble(verbose=False)
    todo = [d for d in ds if len(d.get("holes") or ()) >= MIN_HOLES]
    print("%d project(s) with >= %d holes" % (len(todo), MIN_HOLES), flush=True)
    rows = list(done.values())
    for i, d in enumerate(todo):
        slug = d["slug"]
        if slug in done:
            continue
        r = {"slug": slug, "holes": len(d.get("holes") or ())}
        # THE RESTRICTED ARM IS BUILT FIRST, on purpose. Most projects cannot
        # move at all -- their cap takes little, or their own report states the
        # cap and a qualified person's decision is left alone -- and the model
        # itself says which: no restriction distance in its params means no
        # high-grade composite was ever treated differently, so the two arms are
        # the same build. Screening on that is exact, and halves the work.
        try:
            m = build(d, True)
        except Exception as e:
            r["error"] = "%s: %s" % (type(e).__name__, str(e)[:80])
            rows.append(r); json.dump(rows, open(OUT, "w"), indent=1, default=str); continue
        pr = (blocks_of(m).get("params") or {})
        r["took_pct"] = pr.get("top_cut_removed_pct")
        r["assayed_holes"] = (m.get("counts") or {}).get("holes")
        r["restrict_m"] = pr.get("outlier_restrict_m")
        r["hot"] = pr.get("outliers_restricted")
        s_on = score_one(m)
        if r["restrict_m"] and r["hot"]:
            r["on"] = s_on
            try:
                r["off"] = score_one(build(d, False))
            except Exception as e:
                r["off_error"] = "%s: %s" % (type(e).__name__, str(e)[:80])
        rows.append(r)
        json.dump(rows, open(OUT, "w"), indent=1, default=str)
        a = (r.get("off") or {}).get("ratio"); b = (r.get("on") or {}).get("ratio")
        if a is not None and b is not None:
            print("%-32s cap takes %5.1f%%  %6.3f -> %6.3f  restrict %sm  %s hot  [%d/%d]"
                  % (slug[:32], float(r.get("took_pct") or 0), a, b,
                     r.get("restrict_m"), r.get("hot"), i + 1, len(todo)), flush=True)
    report(rows)


def report(rows):
    from validate import comparability
    pairs = [r for r in rows if (r.get("off") or {}).get("ratio") is not None
             and (r.get("on") or {}).get("ratio") is not None]
    print("\n%d project(s) where the cap takes enough to change the model" % len(pairs))
    if not pairs:
        return
    for r in pairs:
        r["comparability"] = comparability(
            {"filed_tonnes": r["off"]["filed_t"], "assayed_holes": r.get("assayed_holes")})[0]

    def table(sel, label):
        g = [r for r in pairs if sel(r)]
        if not g:
            return
        import math
        def L(r, k): return abs(math.log10(r[k]["ratio"])) if r[k]["ratio"] > 0 else 9.0
        print("\n%s  (n=%d)" % (label, len(g)))
        print("  %-14s %8s %8s %6s %6s %6s" % ("", "median", "|log|", "1.5x", "2x", ">10x"))
        for k in ("off", "on"):
            rs = [r[k]["ratio"] for r in g]
            print("  %-14s %8.3f %8.3f %6d %6d %6d"
                  % (k, statistics.median(rs), statistics.median([L(r, k) for r in g]),
                     sum(1 for x in rs if 1 / 1.5 <= x <= 1.5),
                     sum(1 for x in rs if 0.5 <= x <= 2.0),
                     sum(1 for x in rs if x > 10 or x < 0.1)))
        closer = sum(1 for r in g if abs(1 - r["on"]["ratio"]) < abs(1 - r["off"]["ratio"]))
        further = sum(1 for r in g if abs(1 - r["on"]["ratio"]) > abs(1 - r["off"]["ratio"]))
        print("  closer to the filing on %d, further on %d, unmoved on %d"
              % (closer, further, len(g) - closer - further))

    table(lambda r: True, "ALL PAIRS")
    table(lambda r: r["comparability"] == "comparable",
          "COMPARABLE ONLY -- filing and its drilling describe the same rock")
    print("\nbiggest movers")
    for r in sorted(pairs, key=lambda r: -abs(r["on"]["ratio"] - r["off"]["ratio"]))[:12]:
        print("  %-34s %6.3f -> %6.3f  cap took %5.1f%%  %s"
              % (r["slug"][:34], r["off"]["ratio"], r["on"]["ratio"],
                 float(r.get("took_pct") or 0), r["comparability"]))
    print("\nwrote", OUT)


if __name__ == "__main__":
    if "--report" in sys.argv:
        report(json.load(open(OUT)))
    else:
        main()
