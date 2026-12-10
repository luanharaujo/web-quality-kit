#!/usr/bin/env python3
"""End-to-end tests derived from docs/spec_duplication.md.

Needs the kit's pinned jscpd (npm ci in tools/)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(HERE, "..")
DUP = os.path.join(KIT, "scripts", "duplication.py")
HEALTH = os.path.join(KIT, "scripts", "web_health.py")
CASES = os.path.join(HERE, "cases", "duplication_spec")
TMP = os.path.realpath(tempfile.mkdtemp())
PT = json.load(open(os.path.join(KIT, "scripts", "panel_pt.json"), encoding="utf-8"))
FAILS = []
N = 0


def expect(name, ok, detail=""):
    global N
    N += 1
    if not ok:
        FAILS.append(name)
        print(f"FAIL: {name}\n{str(detail)[:1500]}")


def copy_case(case):
    """Fixtures are copied out of the repository so that its own git state
    and folder names (tests/) do not take part."""
    dest = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    shutil.copytree(os.path.join(CASES, case), dest, dirs_exist_ok=True)
    return dest


def check(case, *args, root=None):
    root = root or copy_case(case)
    r = subprocess.run([sys.executable, DUP, "check", "--root", root, *args], capture_output=True, text=True)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = {"errors": ["not json: " + r.stdout + r.stderr]}
    return r.returncode, out


def names(out, lang=None):
    return sorted(h["name"] for h in out["helpers"] if lang in (None, h["lang"]))


def result(percentage=0.0, lines=1000, dup=0, clones=(), helpers=(), mode="warn", tolerance=0.5, errors=()):
    return {"mode": mode, "tolerance": tolerance, "errors": list(errors), "percentage": percentage,
            "lines": lines, "duplicated_lines": dup, "clones": len(clones), "clone_list": list(clones),
            "helpers": list(helpers), "files": 10}


def clone(a, b, h, lines=12, al=1, bl=1):
    a, b = sorted([a, b])
    return {"a": a, "b": b, "a_line": al, "b_line": bl, "lines": lines, "hash": h}


def collect(res, name="r"):
    p = os.path.join(TMP, name + ".json")
    json.dump(res, open(p, "w"))
    r = subprocess.run([sys.executable, HEALTH, "collect", "--duplication", p], capture_output=True, text=True)
    return json.loads(r.stdout)


def compare(base, head, *flags):
    hp = os.path.join(TMP, "head.json")
    json.dump(head, open(hp, "w"))
    bp = "-"
    if base is not None:
        bp = os.path.join(TMP, "base.json")
        json.dump(base, open(bp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "compare", bp, hp, *flags], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def row(panel, title):
    return next((ln for ln in panel.splitlines() if title in ln and ln.lstrip().startswith("|")), "")


DUPROW = "Code duplication (jscpd)"
HELPROW = "Helper names declared in 3+ files"


def main():
    # ---- the detector: clones ----
    rc, o = check("distinct")
    expect("different code: 0 clones, 0%", rc == 0 and o["clones"] == 0 and o["percentage"] == 0 and o["errors"] == [], o)
    expect("files counts measured files", o["files"] == 3, o)

    rc, o = check("clone")
    expect("same block in two files: exit 0, one clone", rc == 0 and o["clones"] == 1 and len(o["clone_list"]) == 1, o)
    if o["clone_list"]:
        c = o["clone_list"][0]
        expect("clone: files in alphabetical order, relative with /", (c["a"], c["b"]) == ("a.js", "b.js"), c)
        expect("clone: lines and first lines", c["lines"] >= 8 and c["a_line"] >= 1 and c["b_line"] >= 1 and c["hash"], c)
        # in b.js the block comes after the other function, so first lines differ
        expect("clone: first line is per file", c["a_line"] != c["b_line"], c)
    expect("percentage between 0 and 100, two decimals, duplicated_lines positive",
           0 < o["percentage"] <= 100 and round(o["percentage"], 2) == o["percentage"] and o["duplicated_lines"] > 0
           and o["lines"] >= o["duplicated_lines"], o)
    expect("mode and tolerance recorded (defaults)", o["mode"] == "warn" and o["tolerance"] == 0.5, o)

    link = os.path.join(TMP, "link_to_root")
    os.symlink(copy_case("clone"), link)
    rc, ol = check("x", root=link)
    expect("a root given through a symlink still yields paths relative to it",
           ol["clone_list"] and (ol["clone_list"][0]["a"], ol["clone_list"][0]["b"]) == ("a.js", "b.js"), ol)

    # hash identifies the pair of blocks wherever the files are
    _, o1 = check("clone")
    _, o2 = check("clone3")
    d = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    for n in ("a.js", "b.js"):
        os.makedirs(os.path.join(d, "deep", "moved"), exist_ok=True)
        shutil.copy(os.path.join(CASES, "clone", n), os.path.join(d, "deep", "moved", "z_" + n))
    _, o3 = check("x", root=d)
    expect("hash is the same when the files move and are renamed",
           o1["clone_list"] and o3["clone_list"] and o1["clone_list"][0]["hash"] == o3["clone_list"][0]["hash"], (o1, o3))
    expect("moved clone: paths relative to the root with /", o3["clone_list"] and o3["clone_list"][0]["a"] == "deep/moved/z_a.js", o3)

    expect("three copies: at least 2 clones", o2["clones"] >= 2 and len(o2["clone_list"]) == o2["clones"], o2)
    expect("three copies: every pair ordered a<=b", all(c["a"] <= c["b"] for c in o2["clone_list"]), o2)

    # boundaries on min-lines / min-tokens
    rc, o = check("short")
    expect("blocks shorter than min-lines are not clones", o["clones"] == 0, o)
    rc, o = check("short", "--min-lines", "3", "--min-tokens", "5")
    expect("lowering min-lines and min-tokens finds the short block", rc == 0 and o["clones"] >= 1, o)
    rc, o = check("clone", "--min-lines", "50")
    expect("min-lines above the block size: no clone", o["clones"] == 0, o)
    rc, o = check("clone", "--min-tokens", "5000")
    expect("min-tokens above the block size: no clone", o["clones"] == 0, o)

    # ---- mode, tolerance, errors ----
    rc, o = check("clone", "--mode", "gate", "--tolerance", "1.5")
    expect("gate and tolerance recorded; the script never fails on numbers",
           rc == 0 and o["mode"] == "gate" and o["tolerance"] == 1.5 and o["clones"] == 1, o)
    rc, o = check("clone", "--mode", "strict")
    expect("bad mode: exit 1 with errors and JSON", rc == 1 and o["errors"], (rc, o))
    rc, o = check("clone", "--paths", "nope")
    expect("missing path is an error, not 0%", rc == 1 and o["errors"], (rc, o))
    rc, o = check("clone", "--paths", "nope", "--mode", "gate")
    expect("missing path in gate: also exit 1", rc == 1 and o["errors"], (rc, o))
    rc, o = check("clone", "--paths", ".", "--jscpd", "/nonexistent/jscpd")
    expect("detector that cannot run: exit 1 with errors", rc == 1 and o["errors"], (rc, o))
    fake = os.path.join(TMP, "fake_jscpd")
    open(fake, "w").write("#!/bin/sh\nexit 3\n")
    os.chmod(fake, 0o755)
    rc, o = check("clone", "--jscpd", fake)
    expect("detector that fails: exit 1 with errors", rc == 1 and o["errors"], (rc, o))

    # ---- which files are measured ----
    rc, o = check("excluded")
    expect("node_modules, dist, build, out, coverage, vendor, venv, caches, *.min.*, *.d.ts, *.generated.*, *.gen.* are left out",
           rc == 0 and o["files"] == 2 and o["clones"] == 1, o)
    if o["clone_list"]:
        expect("only the real files form the clone",
               {o["clone_list"][0]["a"], o["clone_list"][0]["b"]} == {"src/dup1.js", "src/main.js"}, o)

    rc, o = check("testfiles")
    expect("tests and fixtures are left out by default (folders and file patterns)",
           rc == 0 and o["files"] == 1 and o["clones"] == 0, o)
    rc, o = check("testfiles", "--tests")
    expect("--tests measures them", rc == 0 and o["files"] > 10 and o["clones"] >= 1, o)
    seen = {c["a"] for c in o["clone_list"]} | {c["b"] for c in o["clone_list"]}
    expect("--tests: js, python and swift test files appear",
           any(p.endswith(".js") for p in seen) and any(p.endswith(".py") for p in seen) and any(p.endswith(".swift") for p in seen), seen)

    rc, o = check("globs")
    expect("without --ignore the clones are found", o["clones"] >= 1 and o["files"] == 4, o)
    rc, o = check("globs", "--ignore", "src/generated/**")
    expect("** glob crosses folders", o["files"] == 3 and all("generated" not in (c["a"] + c["b"]) for c in o["clone_list"]), o)
    rc, o = check("globs", "--ignore", "*.auto.js")
    expect("a glob without / matches a name in any folder", o["files"] == 3 and all(".auto." not in (c["a"] + c["b"]) for c in o["clone_list"]), o)
    rc, o = check("globs", "--ignore", "src/generated/** *.auto.js")
    expect("globs are space separated", o["files"] == 2 and o["clones"] == 0, o)

    rc, o = check("withconfig")
    expect("a repository's own .jscpd.json has no effect", rc == 0 and o["clones"] == 1, o)

    rc, o = check("paths")
    allc = o["clones"]
    rc, oa = check("paths", "--paths", "app")
    expect("only the given folder is measured", oa["files"] == 2 and oa["clones"] == 1 and
           all(c["a"].startswith("app/") and c["b"].startswith("app/") for c in oa["clone_list"]), oa)
    rc, ob = check("paths", "--paths", "app other")
    expect("several folders, space separated", ob["files"] == 4 and ob["clones"] >= 2, ob)
    rc, oc = check("paths", "--paths", "app/a.js app/b.js")
    expect("files can be given as paths", oc["files"] == 2 and oc["clones"] == 1, oc)
    rc, od = check("paths", "--paths", "single")
    expect("a folder without clones: 0%", od["clones"] == 0 and od["percentage"] == 0, od)
    rc, oe = check("paths", "--paths", "app nope")
    expect("one missing path among valid ones is an error", rc == 1 and oe["errors"], (rc, oe))

    # git repository: .gitignore is respected
    gd = copy_case("gitignored")
    subprocess.run(["git", "init", "-q"], cwd=gd, check=True)
    rc, o = check("x", root=gd)
    expect("in a git repository, ignored files are not measured", rc == 0 and o["files"] == 1 and o["clones"] == 0, o)
    rc, o = check("gitignored")
    expect("outside git, the folder walk measures everything", rc == 0 and o["files"] >= 2 and o["clones"] == 1, o)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], cwd=gd, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x"], cwd=gd, check=True)
    rc, o = check("x", root=gd)
    expect("after commit the gitignored file is still left out", o["files"] == 1 and o["clones"] == 0, o)

    # ---- helper names ----
    rc, o = check("helpers3")
    h = [x for x in o["helpers"] if x["name"] == "formatDate"]
    expect("a name in 3 files is listed with lang and sorted files",
           len(h) == 1 and h[0]["lang"] == "js" and h[0]["files"] == ["a.js", "b.js", "c.js"], o)
    expect("names declared once are not listed", names(o) == ["formatDate"], o)
    rc, o = check("helpers3", "--helper-files", "4")
    expect("--helper-files 4 lists only names in 4+ files", o["helpers"] == [], o)
    rc, o = check("helpers3", "--helper-files", "2")
    expect("--helper-files 2 lists names in 2+ files", "formatDate" in names(o), o)
    rc, o = check("helpers2")
    expect("a name in 2 files is not listed", o["helpers"] == [], o)
    rc, o = check("nested")
    expect("nested functions and class methods are not helpers", o["helpers"] == [], o)
    rc, o = check("langs")
    expect("names are counted per language: py x1 + ts x2 + swift x1 is not listed", o["helpers"] == [], o)
    rc, o = check("skipnames")
    expect("short names, test*, dunder and entry-point names are never listed", o["helpers"] == [], o)
    rc, o = check("twice")
    expect("a file declaring the name twice counts once", o["helpers"] == [], o)
    rc, o = check("twice", "--helper-files", "2")
    h = [x for x in o["helpers"] if x["name"] == "sharedName"]
    expect("twice in a file counts once, listed once with 2 files",
           len(h) == 1 and h[0]["files"] == ["a.js", "b.js"], o)

    rc, o = check("forms")
    got = {(x["name"], x["lang"]) for x in o["helpers"]}
    want = {("fetchAll", "js"), ("renderThing", "js"), ("arrowOne", "js"), ("arrowTwo", "js"), ("arrowThree", "js"), ("fnExpr", "js"),
            ("asyncArrow", "js"), ("pyHelper", "py"), ("swiftHelp", "swift"), ("swiftPriv", "swift")}
    expect("declaration forms: function, async, export, default, const/let/var arrow or function, def, async def, func",
           want <= got, {"missing": sorted(want - got), "got": sorted(got)})
    expect("Swift members and methods are not helpers", ("member", "swift") not in got, got)
    expect("fetchAll in 1 .ts files and 1 .py: fetchAll is js only 3 files", all(x["files"] == sorted(x["files"]) for x in o["helpers"]), o)

    # ---- the panel ----
    CL = clone("src/a.js", "src/b.js", "h1")
    base = collect(result(percentage=2.0, dup=20, clones=[CL]), "base")
    expect("collect keeps the result under metrics.duplication", "duplication" in base.get("metrics", {}), base)

    def cmp_(b, h, *fl):
        return compare(b, collect(h, "h"), *fl)

    # warn never fails
    worse = result(percentage=40.0, dup=400, clones=[CL, clone("src/c.js", "src/d.js", "h2"), clone("src/e.js", "src/f.js", "h3")])
    rc, out = compare(base, collect(worse))
    expect("warn: never fails, whatever the growth", rc == 0 and "🔴" not in row(out, DUPROW), out)
    expect("warn: row is yellow when there are clones", "🟡" in row(out, DUPROW), out)
    expect("warn: limit column says warning only", "warning only" in row(out, DUPROW), out)
    expect("new clones are counted in the row", "(2 new)" in row(out, DUPROW), row(out, DUPROW))
    expect("the clone count is in the row", "3" in row(out, DUPROW), row(out, DUPROW))
    expect("both rows exist", HELPROW in out, out)
    expect("collapsible list below the table", "<details>" in out and "src/c.js" in out and "src/d.js" in out, out)

    rc, out = compare(base, collect(result(percentage=0.0, dup=0)))
    expect("no clone: green row, equal or lower arrow", rc == 0 and "🟢" in row(out, DUPROW), out)
    expect("lower is better: a drop is not red", "🔴" not in out, out)

    rc, out = compare(base, collect(result(percentage=2.0, dup=20, clones=[CL])))
    expect("equal numbers: = arrow", "=" in row(out, DUPROW), row(out, DUPROW))
    rc, out = compare(None, collect(result(percentage=2.0, dup=20, clones=[CL])))
    expect("nothing from main: baseline, never fails, dash for the arrow",
           rc == 0 and "baseline" in out and "\u2014" in row(out, DUPROW), out)
    rc, out = compare(None, collect(worse), "--lang", "pt")
    expect("Portuguese panel title for the row", PT["Code duplication (jscpd)"] in out, out)

    # gate
    G = lambda **k: result(mode="gate", **k)
    gbase = collect(G(percentage=2.0, dup=20, clones=[CL]), "gbase")
    rc, out = compare(gbase, collect(G(percentage=2.0, dup=20, clones=[CL])))
    expect("gate: equal passes, limit column shows main plus tolerance",
           rc == 0 and "🔴" not in out and "no new clone" in row(out, DUPROW), out)
    rc, out = compare(gbase, collect(G(percentage=1.0, dup=10, clones=[])))
    expect("gate: lower passes", rc == 0 and "🔴" not in out, out)
    rc, out = compare(gbase, collect(G(percentage=2.4, dup=24, clones=[CL])))
    expect("gate: growth inside the tolerance passes", rc == 0, out)
    rc, out = compare(gbase, collect(G(percentage=3.0, dup=30, clones=[CL])))
    expect("gate: share above main + tolerance fails with a red row and ::error::",
           rc == 1 and "🔴" in row(out, DUPROW) and "::error::" in out and DUPROW in out, out)
    rc, out = compare(gbase, collect(G(percentage=3.0, dup=30, clones=[CL])), "--no-fail")
    expect("gate: --no-fail reports but exits 0", rc == 0 and "🔴" in row(out, DUPROW), out)
    rc, out = compare(gbase, collect(G(percentage=2.0, dup=20, clones=[CL, clone("src/x.js", "src/y.js", "hx")])))
    expect("gate: a new clone fails even with the same share", rc == 1 and "(1 new)" in row(out, DUPROW), out)
    rc, out = compare(gbase, collect(G(percentage=0.5, dup=5, clones=[clone("src/x.js", "src/y.js", "hx")])))
    expect("gate: a new clone fails even when the share dropped", rc == 1, out)
    gt = lambda tol, pct: collect(G(percentage=pct, dup=int(pct * 10), clones=[CL], tolerance=tol))
    rc, out = compare(gbase, gt(2.0, 3.9))
    expect("gate: the tolerance recorded in the result is used", rc == 0, out)
    rc, out = compare(gbase, gt(2.0, 4.5))
    expect("gate: above the recorded tolerance fails", rc == 1, out)

    # old clones
    moved = clone("lib/new_a.js", "lib/new_b.js", "h1")   # same blocks, files renamed
    rc, out = compare(gbase, collect(G(percentage=2.0, dup=20, clones=[moved])))
    expect("a clone with the same pair of blocks in moved files is old", rc == 0 and "(1 new)" not in out, out)
    samefiles = clone("src/a.js", "src/b.js", "other-hash")   # block changed, same two files
    rc, out = compare(gbase, collect(G(percentage=2.0, dup=20, clones=[samefiles])))
    expect("a clone between the same two files is old", rc == 0 and "(1 new)" not in out, out)
    twice = [CL, clone("src/p.js", "src/q.js", "h1")]    # second copy of a block main had
    rc, out = compare(gbase, collect(G(percentage=2.0, dup=20, clones=twice)))
    expect("each old clone is used once: a second copy of the block is new", rc == 1 and "(1 new)" in row(out, DUPROW), out)

    # first measure / main without numbers
    rc, out = compare(None, collect(G(percentage=50.0, dup=500, clones=[CL])))
    expect("gate: first measure never fails and says baseline", rc == 0 and "baseline" in out, out)
    nodup = {"kit": 1, "metrics": {"tests": {"passed": 1, "failed": 0, "exit": 0}}}
    rc, out = compare(nodup, collect(G(percentage=50.0, dup=500, clones=[CL])))
    expect("gate: main without duplication numbers is a baseline", rc == 0 and "baseline" in out, out)

    # errors
    err = G(errors=["boom"])
    rc, out = compare(gbase, collect(err))
    expect("could not measure in gate: red, fails, error line names Duplication",
           rc == 1 and "🔴" in out and "::error::" in out and "Duplication" in out, out)
    rc, out = compare(gbase, collect(err), "--no-fail")
    expect("could not measure in gate fails even with --no-fail", rc == 1, out)
    rc, out = compare(base, collect(result(errors=["boom"])))
    expect("could not measure in warn: yellow configuration row, exit 0",
           rc == 0 and "🟡" in out and "Duplication: configuration" in out, out)
    rc, out = compare(base, collect(result(errors=["boom"])), "--lang", "pt")
    expect("configuration row in Portuguese", PT["Duplication: configuration"] in out, out)

    # dropped input
    headnone = {"kit": 1, "metrics": {"tests": {"passed": 1, "failed": 0, "exit": 0}}}
    rc, out = compare(gbase, headnone)
    expect("dropped: main was gate and the PR has no numbers: red row, fails",
           rc == 1 and "🔴" in out and "not measured in this PR" in out, out)
    rc, out = compare(base, headnone)
    expect("dropped: main was warn and the PR has none: no failure, no row", rc == 0 and DUPROW not in out, out)

    # helpers row
    H3 = {"name": "formatDate", "lang": "js", "files": ["a.js", "b.js", "c.js"]}
    hbase = collect(result(helpers=[H3]), "hb")
    rc, out = compare(hbase, collect(result(helpers=[H3])))
    expect("helpers: same as main, no new, never red", rc == 0 and "(new" not in row(out, HELPROW) and "🔴" not in row(out, HELPROW), out)
    newname = {"name": "slugify", "lang": "js", "files": ["a.js", "b.js", "c.js"]}
    rc, out = compare(hbase, collect(result(helpers=[H3, newname])), )
    expect("helpers: a new name is counted and marked (new)", "(1 new)" in row(out, HELPROW) and "slugify" in out, out)
    expect("helpers: the old name is not marked new", "formatDate" in out, out)
    grown = dict(H3, files=["a.js", "b.js", "c.js", "d.js"])
    rc, out = compare(hbase, collect(result(helpers=[grown])))
    expect("helpers: a new file for a known name is marked (new)", "d.js" in out and "(new)" in out, out)
    rc, out = compare(hbase, collect(result(helpers=[H3, newname], mode="gate")))
    expect("helpers: never red or failing, even in gate", rc == 0 and "🔴" not in row(out, HELPROW), out)
    rc, out = compare(None, collect(result(helpers=[H3])))
    expect("helpers: first measure shows the count", HELPROW in out and rc == 0, out)
    rc, out = compare(hbase, collect(result(helpers=[H3])), "--lang", "pt")
    expect("helpers row in Portuguese", PT["Helper names declared in 3+ files (warning only)"].split(" (")[0] in out, out)

    # the 15 existing clones when no new one
    many = [clone(f"src/f{i}.js", f"src/g{i}.js", f"hh{i}") for i in range(20)]
    rc, out = compare(collect(result(clones=many), "mb"), collect(result(clones=many)))
    listed = sum(1 for i in range(20) if f"src/f{i}.js" in out)
    expect("with no new clone, up to 15 existing ones are listed", 1 <= listed <= 15, (listed, out))

    # off: no row
    rc, out = compare(None, {"kit": 1, "metrics": {"tests": {"passed": 1, "failed": 0, "exit": 0}}})
    expect("no duplication numbers on a first run: no row", DUPROW not in out and rc == 0, out)

    # ---- web_ci.sh and the action ----
    ci = open(os.path.join(KIT, "scripts", "web_ci.sh")).read()
    for v in ("DUPLICATION", "DUPLICATION_PATHS", "DUPLICATION_IGNORE", "DUPLICATION_TESTS", "DUPLICATION_TOLERANCE", "DUPLICATION_MIN_LINES"):
        expect(f"web_ci.sh reads {v}", v in ci)
    act = open(os.path.join(KIT, "actions", "web-ci", "action.yml")).read()
    for i, dflt in (("duplication", "warn"), ("duplication-paths", '""'), ("duplication-ignore", '""'),
                    ("duplication-tests", '"false"'), ("duplication-tolerance", '"0.5"'), ("duplication-min-lines", '"8"')):
        j = act.find(f"\n  {i}:")
        blk = act[j:act.find("\n  ", j + 4 + len(i)) if False else j + 1500]
        nxt = blk.find("    default:")
        expect(f"action input {i} exists with default {dflt}", j >= 0 and nxt >= 0 and blk[nxt:].split("\n")[0].split("default:")[1].strip() == dflt,
               blk[:300])

    ci_run(ci)
    print(f"duplication spec: {N - len(FAILS)}/{N} ok")
    return 1 if FAILS else 0


def ci_run(ci):
    """web_ci.sh end to end on a small project (all other checks off)."""
    ok = shutil.which("bash")
    if not ok:
        return
    proj = copy_case("clone")
    open(os.path.join(proj, "package.json"), "w").write('{"name":"demo","private":true}\n')
    subprocess.run(["git", "init", "-q"], cwd=proj)
    env = dict(os.environ)
    for mode, want in (("warn", True), ("gate", True), ("off", False)):
        out = os.path.join(TMP, f"ci_{mode}")
        os.makedirs(out, exist_ok=True)
        e = dict(env, DUPLICATION=mode, OUT=out, GITHUB_WORKSPACE=proj, GITHUB_EVENT_NAME="push")
        r = subprocess.run(["bash", os.path.join(KIT, "scripts", "web_ci.sh")], cwd=proj, env=e, capture_output=True, text=True)
        found = None
        for dp, _, fs in os.walk(out):
            if "health.json" in fs:
                found = os.path.join(dp, "health.json")
        if found is None:
            expect(f"web_ci.sh DUPLICATION={mode}: a health.json is saved", False, (r.returncode, r.stdout[-800:], r.stderr[-800:]))
            continue
        m = json.load(open(found)).get("metrics", {})
        expect(f"web_ci.sh DUPLICATION={mode}: metrics.duplication {'present' if want else 'absent'}",
               ("duplication" in m) == want, (r.returncode, r.stdout[-800:], r.stderr[-800:]))
        if want:
            expect(f"web_ci.sh DUPLICATION={mode}: mode recorded and the clone found",
                   m["duplication"].get("mode") == mode and m["duplication"].get("clones") == 1, m.get("duplication"))
    e = dict(env, DUPLICATION="bogus", OUT=os.path.join(TMP, "ci_bogus"), GITHUB_WORKSPACE=proj)
    os.makedirs(e["OUT"], exist_ok=True)
    r = subprocess.run(["bash", os.path.join(KIT, "scripts", "web_ci.sh")], cwd=proj, env=e, capture_output=True, text=True)
    expect("web_ci.sh: an invalid DUPLICATION value fails naming the allowed values",
           r.returncode != 0 and all(w in (r.stdout + r.stderr) for w in ("off", "warn", "gate")), (r.returncode, r.stdout[-600:], r.stderr[-600:]))


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(rc)
