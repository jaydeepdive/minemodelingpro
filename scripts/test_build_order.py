"""What gets built first, when a run cannot build everything.

There are more projects than a nightly run can rebuild, so the order is the
feature: new drilling must reach its model on the next run however long the
version-catch-up backlog is. These checks pin that, and pin the failure it
exists to prevent (a project whose sources changed sorting behind hundreds of
pages being rebuilt for no reason but a version number)."""
import json, os, sys, tempfile, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from minemodelingpro import model3d as M

ok = fail = 0


def check(name, got, want):
    global ok, fail
    if got == want:
        ok += 1
    else:
        fail += 1
        print("FAIL %s\n  got  %r\n  want %r" % (name, got, want))


def page(out_dir, slug, sources, version, mtime=None):
    """A built page, as build_all would have left it."""
    m = {"slug": slug, "sources": [{"id": s} for s in sources],
         "model_version": version}
    p = os.path.join(out_dir, slug + ".html")
    with open(p, "w", encoding="utf-8") as f:
        f.write('<html><script id="model" type="application/json">')
        f.write(json.dumps(m).replace("</", "<\\/"))
        f.write("</script></html>")
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def ds(slug, sources):
    return {"slug": slug, "sources": [{"id": s} for s in sources]}


d = tempfile.mkdtemp()
V = M.MODEL_VERSION

# ---- classification -------------------------------------------------------
page(d, "current", ["a", "b"], V)
check("a page from this code on these sources is current",
      M.staleness(ds("current", ["a", "b"]), d)[0], M.CURRENT)

check("source order does not matter",
      M.staleness(ds("current", ["b", "a"]), d)[0], M.CURRENT)

page(d, "newsrc", ["a"], V)
check("a project that gained a source has new data",
      M.staleness(ds("newsrc", ["a", "c"]), d)[0], M.NEW_DATA)

page(d, "lostsrc", ["a", "c"], V)
check("a project that lost a source has new data",
      M.staleness(ds("lostsrc", ["a"]), d)[0], M.NEW_DATA)

page(d, "behind", ["a"], V - 1)
check("a page from older code is behind",
      M.staleness(ds("behind", ["a"]), d)[0], M.VERSION_BEHIND)

check("a project with no page was never built",
      M.staleness(ds("nopage", ["a"]), d)[0], M.NEVER_BUILT)

with open(os.path.join(d, "broken.html"), "w") as f:
    f.write("<html>no model here</html>")
check("a page with no model in it is not a page",
      M.staleness(ds("broken", ["a"]), d)[0], M.NEVER_BUILT)

# a page carrying no version at all is behind, not current: that is every page
# built before the stamp existed, and they are the backlog this orders
page(d, "nover", ["a"], None)
check("a page with no version stamp is behind",
      M.staleness(ds("nover", ["a"]), d)[0], M.VERSION_BEHIND)

# new sources outrank a missing version: a project can be both, and which one
# it is reported as decides whether it waits behind the backlog
page(d, "both", ["a"], V - 1)
check("new sources outrank a stale version",
      M.staleness(ds("both", ["a", "z"]), d)[0], M.NEW_DATA)

# ---- the order itself -----------------------------------------------------
d2 = tempfile.mkdtemp()
now = time.time()
page(d2, "p-current", ["a"], V, now)
page(d2, "p-behind-new", ["a"], V - 1, now)                 # rebuilt last night
page(d2, "p-behind-old", ["a"], V - 1, now - 40 * 86400)    # waiting six weeks
page(d2, "p-newdata", ["a"], V, now)
# p-never has no page at all

given = [ds("p-current", ["a"]), ds("p-behind-new", ["a"]),
         ds("p-behind-old", ["a"]), ds("p-newdata", ["a", "b"]),
         ds("p-never", ["a"])]
got = [x["slug"] for x in M.build_order(list(given), d2, verbose=False)]

check("new drilling is built first", got[0], "p-newdata")
check("then a project never built", got[1], "p-never")
check("then the catch-up backlog, oldest page first",
      got[2:4], ["p-behind-old", "p-behind-new"])
check("current pages come last, costing only a read", got[4], "p-current")
check("every project is in the queue exactly once",
      sorted(got), sorted(x["slug"] for x in given))

# THE FAILURE THIS EXISTS TO PREVENT: in the order assemble() returns, a
# project whose sources changed sits behind whatever happens to precede it.
behind_first = [ds("aaa-behind", ["a"]), ds("zzz-newdata", ["a", "b"])]
page(d2, "aaa-behind", ["a"], V - 1, now)
page(d2, "zzz-newdata", ["a"], V, now)
q = [x["slug"] for x in M.build_order(list(behind_first), d2, verbose=False)]
check("new data sorts ahead of catch-up whatever its name", q[0], "zzz-newdata")

# a queue of nothing but current pages is still every project
allcur = [ds("p-current", ["a"])]
check("a run with nothing to do still carries its projects",
      [x["slug"] for x in M.build_order(list(allcur), d2, verbose=False)],
      ["p-current"])
check("an empty corpus is not an error",
      M.build_order([], d2, verbose=False), [])

print("%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
