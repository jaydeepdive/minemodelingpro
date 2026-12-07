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

# ---- A NIGHT'S WORK MUST NOT HANG ON EVERY PAGE PARSING CLEANLY ------------
# card_of and _index_entry were called unguarded in three places, so one
# malformed page among 761 projects raised, build_all died, and the workflow's
# commit step never ran -- throwing away pages already written to disk. These
# checks drive build_all with those steps failing and assert it still returns.
import types

_real = {k: getattr(M, k) for k in
         ("card_of", "_index_entry", "write_viewer", "write_thumb",
          "_write_gallery", "build_project", "_hero_slug")}
_assemble = M.P.assemble


def fake_build_all(tmp, card_raises=False, gallery_raises=False,
                   index_raises=False, n=3):
    """build_all over a stub corpus, with chosen steps failing."""
    slugs = ["p%d" % i for i in range(n)]
    M.P.assemble = lambda verbose=True: [{"slug": sl, "sources": [{"id": "s"}]}
                                         for sl in slugs]
    M.build_project = lambda d, verbose=True, **kw: {
        "slug": d["slug"], "model_version": M.MODEL_VERSION,
        "sources": [{"id": "s"}], "counts": {"holes": 1, "intervals": 1, "blocks": 1},
        "primary": "Au", "kinds": ["report"]}
    M.write_viewer = lambda m, path: open(path, "w").write("<html></html>")
    M.write_thumb = lambda m, path: open(path, "w").write("<svg/>")
    M._hero_slug = lambda want, out_dir, index: None

    def _card(m):
        if card_raises:
            raise ValueError("this page has no card in it")
        return {"slug": m["slug"]}

    def _idx(m, base):
        if index_raises:
            raise KeyError("releases")
        return {"slug": m["slug"], "url": base + m["slug"], "releases": []}

    def _gal(cards, path):
        if gallery_raises:
            raise RuntimeError("the gallery template blew up")
        open(path, "w").write("<html>gallery</html>")

    M.card_of, M._index_entry, M._write_gallery = _card, _idx, _gal
    try:
        return M.build_all(tmp, verbose=False)
    finally:
        for k, v in _real.items():
            setattr(M, k, v)
        M.P.assemble = _assemble


d3 = tempfile.mkdtemp()
got = fake_build_all(d3)
check("the stub corpus builds three pages", len(got), 3)
check("and its pages are on disk",
      sorted(f for f in os.listdir(os.path.join(d3, "models")) if f.endswith(".html")),
      ["p0.html", "p1.html", "p2.html"])

d4 = tempfile.mkdtemp()
try:
    got = fake_build_all(d4, card_raises=True)
    check("a page with no card does not fail the run", True, True)
    check("the run still returns, with that page left out of the gallery",
          len(got), 0)
except Exception as e:
    check("a page with no card does not fail the run", "raised %r" % e, True)
check("AND ITS PAGE IS STILL ON DISK for the commit step to pick up",
      os.path.exists(os.path.join(d4, "models", "p0.html")), True)

d5 = tempfile.mkdtemp()
try:
    fake_build_all(d5, index_raises=True)
    check("a page that cannot be indexed does not fail the run", True, True)
except Exception as e:
    check("a page that cannot be indexed does not fail the run", "raised %r" % e, True)
check("and its page is kept",
      os.path.exists(os.path.join(d5, "models", "p1.html")), True)

d6 = tempfile.mkdtemp()
try:
    fake_build_all(d6, gallery_raises=True)
    check("a gallery page that cannot be written does not fail the run", True, True)
except Exception as e:
    check("a gallery page that cannot be written does not fail the run",
          "raised %r" % e, True)
check("the model pages are kept even when the gallery is not rebuilt",
      sorted(f for f in os.listdir(os.path.join(d6, "models")) if f.endswith(".html")),
      ["p0.html", "p1.html", "p2.html"])
# the index is written whole or not at all, never truncated
check("a successful run writes models_index.json",
      os.path.exists(os.path.join(d3, "models_index.json")), True)

# ---- NO SINGLE PROJECT MAY SPEND THE NIGHT ---------------------------------
# The budget is checked between projects, so it cannot protect a run from one
# project that outlasts the whole remaining allowance. sudbury-area-wm (305
# holes) runs past nine minutes; starting it at minute 34 of a 45-minute job
# means the commit step is never reached.
import time as _t

t0 = _t.time()
try:
    M.with_time_cap(lambda: _t.sleep(5), 1)
    check("a call that outstays its cap is interrupted", "returned", "TimeoutError")
except TimeoutError:
    check("a call that outstays its cap is interrupted", True, True)
check("and is interrupted promptly, not after it finishes", _t.time() - t0 < 3.5, True)
check("a call inside its cap is untouched",
      M.with_time_cap(lambda: "done", 30), "done")
check("the cap returns the function's own value",
      M.with_time_cap(lambda x, y=2: x * y, 30, 21), 42)
# the alarm must be cleared, or a later unrelated call inherits it
M.with_time_cap(lambda: _t.sleep(0.1), 2)
_t.sleep(0.3)
check("the alarm does not leak into later work",
      M.with_time_cap(lambda: "still here", 30), "still here")


def slow_build_all(tmp, secs, cap):
    """build_all where every project takes `secs`, with the cap set to `cap`."""
    M.P.assemble = lambda verbose=True: [{"slug": "s%d" % i, "sources": [{"id": "x"}]}
                                         for i in range(3)]

    def _slow(d, verbose=True, **kw):
        _t.sleep(secs)
        return {"slug": d["slug"], "model_version": M.MODEL_VERSION,
                "sources": [{"id": "x"}], "counts": {"holes": 1, "intervals": 1, "blocks": 1},
                "primary": "Au", "kinds": ["report"]}

    M.build_project = _slow
    M.write_viewer = lambda m, path: open(path, "w").write("<html></html>")
    M.write_thumb = lambda m, path: open(path, "w").write("<svg/>")
    M._hero_slug = lambda want, out_dir, index: None
    M.card_of = lambda m: {"slug": m["slug"]}
    M._index_entry = lambda m, base: {"slug": m["slug"], "url": base, "releases": []}
    M._write_gallery = lambda cards, path: open(path, "w").write("<html/>")
    os.environ["MMP_PROJECT_CAP_S"] = str(cap)
    try:
        return M.build_all(tmp, verbose=False)
    finally:
        os.environ.pop("MMP_PROJECT_CAP_S", None)
        for k, v in _real.items():
            setattr(M, k, v)
        M.P.assemble = _assemble


d7 = tempfile.mkdtemp()
t0 = _t.time()
got = slow_build_all(d7, secs=4, cap=1)
check("a project that outlasts its cap is skipped, not fatal", len(got), 0)
check("and the run does not sit through all three of them", _t.time() - t0 < 10, True)
check("the run still finishes and writes its gallery",
      os.path.exists(os.path.join(d7, "models.html")), True)

d8 = tempfile.mkdtemp()
check("a project inside its cap is built normally",
      len(slow_build_all(d8, secs=0.1, cap=30)), 3)

print("%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
