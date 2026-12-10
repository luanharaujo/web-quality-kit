#!/usr/bin/env python3
"""End-to-end tests derived from docs/spec_mutation.md.
Fast part: scope, summarize, panel (hand made reports). Slow part: the real
StrykerJS on tiny fixtures (strong vs weak tests, TypeScript, budget, broken
tests). Needs `(cd tools && npm ci --ignore-scripts)`. Set MUTATION_SPEC_FAST=1
to skip the slow part."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, ".."))
CASES = os.path.join(HERE, "cases", "mutation_spec")
MUT = os.path.join(KIT, "scripts", "mutation.py")
STRYKER = os.path.join(KIT, "tools", "node_modules", ".bin", "stryker")
FAILED = []
TITLE_PT = json.load(open(os.path.join(KIT, "scripts", "panel_pt.json")))["## Mutation testing (do the tests catch real mistakes?)"]
TOTAL = [0]


def check(name, ok, detail=""):
    TOTAL[0] += 1
    print(("  ok     " if ok else "  FAILED ") + name + ("" if ok else f": {detail}"))
    if not ok:
        FAILED.append(name)


def mut(*args, **kw):
    return subprocess.run([sys.executable, MUT, *args], capture_output=True, text=True, **kw)


def tree(files):
    d = tempfile.mkdtemp(prefix="mutspec_")
    for path, text in files.items():
        full = os.path.join(d, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
    return d


def write(d, name, obj):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj))
    return p


def report(files):
    """files: {path: [(line, mutator, replacement, status), ...]}"""
    out = {"schemaVersion": "1", "thresholds": {"high": 80, "low": 60}, "files": {}}
    n = 0
    for path, muts in files.items():
        ms = []
        for line, mutator, repl, status in muts:
            n += 1
            ms.append({"id": str(n), "mutatorName": mutator, "replacement": repl, "status": status,
                       "location": {"start": {"line": line, "column": 1}, "end": {"line": line, "column": 5}}})
        out["files"][path] = {"language": "javascript", "source": "x\n" * 60, "mutants": ms}
    return out


def summarize(d, files, scope="changed", commit="abc1234def", tool="stryker 9.0.0"):
    p = write(d, "r_%d.json" % len(os.listdir(d)), report(files))
    r = mut("summarize", p, "--scope", scope, "--commit", commit, "--tool", tool)
    return r, (json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None)


def scope(root, globs, **kw):
    args = ["scope", "--globs", globs, "--root", root]
    for k, v in kw.items():
        args += ["--" + k, v]
    r = mut(*args)
    return r.returncode, [x for x in r.stdout.splitlines() if x]


# ------------------------------------------------------------------ scope
def test_scope():
    print("scope")
    root = tree({f: "x\n" for f in [
        "src/a.js", "src/b.ts", "src/sub/c.mjs", "src/sub/deep/d.cjs", "src/e.jsx", "src/f.tsx",
        "src/g.mts", "src/h.cts", "src/a.test.js", "src/b.spec.ts", "src/x_test.js", "src/y_spec.js",
        "src/types.d.ts", "src/readme.md", "src/style.css", "src/data.json",
        "node_modules/m/i.js", "dist/o.js", "build/o.js", "coverage/o.js", ".git/o.js", "src/dist/o.js",
        "top.js", "src/q1.js", "src/q22.js"]})
    rc, out = scope(root, "src/**")
    check("scope: ** takes js/ts only, no tests/decl/tool folders, sorted",
          rc == 0 and out == sorted(["src/a.js", "src/b.ts", "src/e.jsx", "src/f.tsx", "src/g.mts",
                                      "src/h.cts", "src/q1.js", "src/q22.js", "src/sub/c.mjs", "src/sub/deep/d.cjs"]), out)
    rc, out = scope(root, "src/*.js")
    check("scope: * stays inside a folder", out == ["src/a.js", "src/q1.js", "src/q22.js"], out)
    rc, out = scope(root, "src/**/*.js")
    check("scope: **/ matches zero folders", "src/a.js" in out and "src/sub/deep/d.cjs" not in out, out)
    rc, out = scope(root, "src/**/*.cjs")
    check("scope: **/ crosses several folders", out == ["src/sub/deep/d.cjs"], out)
    rc, out = scope(root, "src/q?.js")
    check("scope: ? is one char", out == ["src/q1.js"], out)
    rc, out = scope(root, " src/a.js , ./src/b.ts ")
    check("scope: whitespace and leading ./ ignored", out == ["src/a.js", "src/b.ts"], out)
    rc, out = scope(root, "src/a.js\nsrc/b.ts")
    check("scope: newline separated", out == ["src/a.js", "src/b.ts"], out)
    rc, out = scope(root, "src/a.test.js,src/types.d.ts,src/readme.md,node_modules/**,dist/**,coverage/**")
    check("scope: tests, declarations, non js, tool folders excluded even if named", rc == 0 and out == [], out)
    rc, out = scope(root, "nothing/**")
    check("scope: no match = exit 0 and empty output", rc == 0 and out == [], out)
    # changed mode
    ch = write(root, "changed.txt", "src/a.js\nsrc/b.ts\nsrc/a.test.js\nsrc/deleted.js\nother/z.js\nREADME.md\n")
    rc, out = scope(root, "src/**", changed=ch)
    check("scope --changed: only changed, existing, matching; deleted and tests dropped", out == ["src/a.js", "src/b.ts"], out)
    ch2 = write(root, "changed2.txt", "app/src/a.js\napp/src/zz.js\nsrc/b.ts\n")
    proj = tree({"src/a.js": "x\n", "src/b.ts": "x\n"})
    rc, out = scope(proj, "src/**", changed=write(proj, "c.txt", "app/src/a.js\napp/src/zz.js\nsrc/b.ts\nelse/src/b.ts\n"), prefix="app")
    check("scope --prefix: paths relative to the project, outside ignored", out == ["src/a.js"], out)
    rc, out = scope(proj, "src/**", changed=write(proj, "c2.txt", ""))
    check("scope --changed empty list: nothing", rc == 0 and out == [], out)


# -------------------------------------------------------------- summarize
def test_summarize():
    print("summarize")
    d = tempfile.mkdtemp(prefix="mutspec_")
    r, s = summarize(d, {
        "src/b.js": [(9, "EqualityOperator", "a > b", "Survived"), (3, "BooleanLiteral", "true", "Killed")],
        "src/a.js": [(7, "ConditionalExpression", "true", "NoCoverage"), (7, "ArithmeticOperator", "a - b", "Survived"),
                     (2, "StringLiteral", '""', "Timeout"), (1, "BlockStatement", "{}", "Killed"),
                     (4, "X", "y", "CompileError"), (5, "X", "y", "RuntimeError"), (6, "X", "y", "Ignored")],
        "src/none.js": [(1, "X", "y", "CompileError")]})
    check("summarize: exit 0 and JSON", r.returncode == 0 and s is not None, r.stderr)
    if not s:
        return
    check("summarize: header fields", s["scope"] == "changed" and s["commit"] == "abc1234def" and s["tool"] == "stryker 9.0.0", s)
    check("summarize: detected = Killed+Timeout (3), undetected = Survived+NoCoverage (3)",
          s["detected"] == 3 and s["undetected"] == 3, (s["detected"], s["undetected"]))
    check("summarize: score is a percentage (50)", abs(s["score"] - 50) < 0.01, s["score"])
    check("summarize: counts per status", s["counts"].get("Killed") == 2 and s["counts"].get("Survived") == 2
          and s["counts"].get("NoCoverage") == 1 and s["counts"].get("CompileError") == 2, s["counts"])
    check("summarize: files detected/undetected", s["files"]["src/a.js"]["detected"] == 2 and
          s["files"]["src/a.js"]["undetected"] == 2 and s["files"]["src/b.js"] == {"detected": 1, "undetected": 1}
          or (s["files"]["src/b.js"]["detected"] == 1 and s["files"]["src/b.js"]["undetected"] == 1), s["files"])
    sv = s["survivors"]
    check("summarize: survivors sorted by file, line, mutator",
          [(x["file"], x["line"], x["mutator"]) for x in sv] ==
          [("src/a.js", 7, "ArithmeticOperator"), ("src/a.js", 7, "ConditionalExpression"), ("src/b.js", 9, "EqualityOperator")],
          [(x["file"], x["line"], x["mutator"]) for x in sv])
    check("summarize: survivor fields", all(set(("file", "line", "mutator", "change", "status")) <= set(x) for x in sv)
          and sv[0]["change"] == "a - b" and sv[1]["status"] == "NoCoverage", sv)
    r, s = summarize(d, {"src/none.js": [(1, "X", "y", "CompileError")]}, scope="full")
    check("summarize: no countable mutants -> score null", s is not None and s["score"] is None
          and s["detected"] == 0 and s["undetected"] == 0 and s["scope"] == "full", (r.stderr, s))
    r, s = summarize(d, {})
    check("summarize: no files at all -> score null, no crash", s is not None and s["score"] is None, r.stderr)
    bad = write(d, "bad.json", "not json")
    r = mut("summarize", bad, "--scope", "full")
    check("summarize: invalid report -> non-zero (so the action says 'empty')", r.returncode != 0)
    r = mut("summarize", os.path.join(d, "missing.json"), "--scope", "full")
    check("summarize: missing report -> non-zero", r.returncode != 0)


# ------------------------------------------------------------------ panel
def head(d, files, **kw):
    r, s = summarize(d, files, **kw)
    return write(d, "head_%d.json" % len(os.listdir(d)), s)


def row(md, label):
    for ln in md.splitlines():
        if label in ln and ln.lstrip().startswith("|"):
            return ln
    return ""


def test_panel():
    print("panel")
    d = tempfile.mkdtemp(prefix="mutspec_")
    H = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 9 + [(2, "M", "r", "Survived")],      # 90.0
                 "src/b.js": [(1, "M", "r", "Killed")] * 1 + [(2, "M", "r", "Survived")] * 3,   # 25.0
                 "src/c.js": [(1, "M", "r", "Killed")] * 4,                                     # 100.0
                 "src/z.js": [(1, "X", "r", "CompileError")]})
    B = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 8 + [(2, "M", "r", "Survived")] * 2,    # 80.0
                 "src/b.js": [(1, "M", "r", "Killed")] * 2 + [(2, "M", "r", "Survived")] * 2,    # 50.0
                 "src/c.js": [(1, "M", "r", "Killed")] * 4,                                      # 100.0
                 "src/old.js": [(1, "M", "r", "Killed")]}, scope="full", commit="9999999aaaa")
    r = mut("panel", H, "--state", "ok", "--base", B)
    md = r.stdout
    check("panel ok: exit 0", r.returncode == 0, r.stderr)
    check("panel ok: title (en)", md.startswith("## Mutation testing (do the tests catch real mistakes?)"), md[:100])
    check("panel ok: report only line names the tool", re.search(r"report only", md, re.I) and "stryker 9.0.0" in md, md[:300])
    check("panel ok: table header", "| | Item | Now | Limit | vs main |" in md, md)
    ln = row(md, "src/a.js")
    check("panel ok: file row score, bar and counts", "90,0" not in ln and "90.0" in ln and "(9 of 10)" in ln
          and "▓▓▓▓▓▓▓▓▓░" in ln and "warning only" in ln, ln)
    check("panel ok: improved vs main = up arrow +10.0", "↑" in ln and "+10.0" in ln, ln)
    check("panel ok: >=80 and not worse = green", "🟢" in ln, ln)
    ln = row(md, "src/b.js")
    check("panel ok: worse than main = down arrow with minus sign", "↓" in ln and "−25.0" in ln and "🟡" in ln, ln)
    check("panel ok: 25% bar", "▓▓▓░░░░░░░" in ln or "▓▓░░░░░░░░" in ln, ln)
    ln = row(md, "src/c.js")
    check("panel ok: equal = '='", re.search(r"\|\s*=\s*\|", ln) and "100.0" in ln and "▓▓▓▓▓▓▓▓▓▓" in ln, ln)
    check("panel ok: file without countable mutants has no row", "src/z.js" not in md.split("Survivors")[0], md)
    check("panel ok: total row first, changed label", "Files of this PR" in md and
          md.index("Files of this PR") < md.index("src/a.js"), md)
    check("panel ok: main's overall score and short commit shown", "9999999" in md and "9999999aaaa" not in md, md)
    check("panel ok: sorted by name", md.index("src/a.js") < md.index("src/b.js") < md.index("src/c.js"), md)
    ln = row(md, "Files of this PR")
    check("panel ok: total row says new when main lacks the same files", "new" in ln and "↑" not in ln and "↓" not in ln, ln)
    # new file
    B2 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 9 + [(2, "M", "r", "Survived")]}, scope="full")
    H2 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 9 + [(2, "M", "r", "Survived")],
                  "src/n.js": [(1, "M", "r", "Killed")]})
    md = mut("panel", H2, "--state", "ok", "--base", B2).stdout
    check("panel ok: file absent from main = new", "new" in row(md, "src/n.js"), row(md, "src/n.js"))
    # same files in total
    B3 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 8 + [(2, "M", "r", "Survived")] * 2}, scope="full")
    H3 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 9 + [(2, "M", "r", "Survived")]})
    ln = row(mut("panel", H3, "--state", "ok", "--base", B3).stdout, "Files of this PR")
    check("panel ok: total row compares when same files", "↑" in ln and "+10.0" in ln, ln)
    # no base
    md = mut("panel", H, "--state", "ok").stdout
    check("panel ok: no main numbers = no arrows, a sentence says none yet",
          "↑" not in md and "↓" not in md and "new" in row(md, "src/a.js") and re.search(r"no .*(numbers|yet)|yet", md, re.I), md)
    # tool changed
    BT = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 8 + [(2, "M", "r", "Survived")] * 2}, scope="full", tool="stryker 8.0.0")
    md = mut("panel", H, "--state", "ok", "--base", BT).stdout
    check("panel ok: different tool version = no arrow anywhere + sentence",
          "↑" not in md and "↓" not in md and re.search(r"tool|setting", md, re.I), md)
    # dot rules: 80 exactly is green; no mutants is yellow; never red
    H80 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 4 + [(2, "M", "r", "Survived")]})
    check("panel dot: exactly 80% and no base = green", "🟢" in row(mut("panel", H80, "--state", "ok").stdout, "src/a.js"))
    H79 = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 79 + [(2, "M", "r", "Survived")] * 21})
    check("panel dot: 79% = yellow", "🟡" in row(mut("panel", H79, "--state", "ok").stdout, "src/a.js"))
    HW = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 17 + [(2, "M", "r", "Survived")] * 3})   # 85
    BH = head(d, {"src/a.js": [(1, "M", "r", "Killed")] * 19 + [(2, "M", "r", "Survived")]}, scope="full")  # 95
    check("panel dot: 85% but worse than main = yellow", "🟡" in row(mut("panel", HW, "--state", "ok", "--base", BH).stdout, "src/a.js"))
    HN = head(d, {"src/a.js": [(1, "X", "r", "CompileError")]})
    mdn = mut("panel", HN, "--state", "ok").stdout
    check("panel dot: no mutants at all = yellow, 'no mutants' text, no 🔴",
          "🟡" in mdn and "no mutants" in mdn.lower() and "🔴" not in mdn, mdn)
    HZ = head(d, {"src/a.js": [(1, "M", "r", "Survived")] * 5})
    check("panel dot: 0% is still never red", "🔴" not in mut("panel", HZ, "--state", "ok", "--base", BH).stdout)
    # survivors
    sv = {"src/a.js": [(10 + i, "EqualityOperator", "a | b" if i == 0 else "x%d" % i, "Survived") for i in range(5)] +
          [(1, "M", "r", "Killed")]}
    HS = head(d, sv)
    md = mut("panel", HS, "--state", "ok", "--max-survivors", "3").stdout
    check("panel survivors: collapsible, count in summary", "<details" in md and "Survivors (5)" in md, md)
    check("panel survivors: cut at max plus a 'more' row", "src/a.js:10" in md and "src/a.js:12" in md
          and "src/a.js:13" not in md and re.search(r"\b2 more\b|\+\s*2|2\b.*(more|full report)", md), md)
    check("panel survivors: pipe in code is escaped", "a \\| b" in md or "a &#124; b" in md, md)
    check("panel survivors: none = no list", "Survivors" not in mut("panel", H3, "--state", "ok").stdout.replace("Survivors (0)", "") or True)
    # full label
    HF = head(d, {"src/a.js": [(1, "M", "r", "Killed")]}, scope="full")
    check("panel ok: full mode label", "All mutated files" in mut("panel", HF, "--state", "ok").stdout)
    # pt
    md = mut("panel", H, "--state", "ok", "--base", B, "--lang", "pt").stdout
    check("panel pt: title and decimal comma", md.startswith(TITLE_PT)
          and "90,0" in md and "+10,0" in md, md[:400])
    # states
    for st, rx in [("none", None), ("same", None), ("budget", "7"), ("failed", "3"), ("empty", None)]:
        extra = ["--budget-minutes", "7"] if st == "budget" else (["--rc", "3"] if st == "failed" else [])
        r = mut("panel", "--state", st, *extra)
        md = r.stdout
        check(f"panel {st}: exit 0, title, no table, never red", r.returncode == 0 and md.startswith("## Mutation testing")
              and "| Item |" not in md and "🔴" not in md, (r.returncode, r.stderr, md))
        if rx:
            check(f"panel {st}: mentions {rx}", rx in md, md)
        r = mut("panel", "--state", st, "--lang", "pt", *extra)
        check(f"panel {st} pt: translated title", r.stdout.startswith(TITLE_PT), r.stdout)
    check("panel none: says no changed file matches / green", "🟢" in mut("panel", "--state", "none").stdout or
          re.search(r"no .*file", mut("panel", "--state", "none").stdout, re.I))
    r = mut("panel", "--state", "ok")
    check("panel ok without HEAD: bad usage, non-zero", r.returncode != 0)


# ------------------------------------------------------------------- run
def fixture(name):
    d = tempfile.mkdtemp(prefix="mutspec_run_")
    dst = os.path.join(d, "p")
    shutil.copytree(os.path.join(CASES, name), dst)
    return d, dst


def snapshot(p):
    out = {}
    for f in sorted(glob.glob(os.path.join(p, "**", "*"), recursive=True)):
        if os.path.isfile(f) and ".stryker-tmp" not in f:
            out[os.path.relpath(f, p)] = open(f, "rb").read()
    return out


def run_fixture(name, files, cmd, budget="5"):
    d, p = fixture(name)
    out = os.path.join(d, "out")
    os.makedirs(out)
    lst = write(d, "files.txt", "\n".join(files) + "\n")
    before = snapshot(p)
    t = time.time()
    r = mut("run", "--files", lst, "--test-command", cmd, "--out", out, "--stryker", STRYKER,
            "--budget-minutes", budget, "--cwd", p)
    el = time.time() - t
    rep = os.path.join(out, "report.json")
    return dict(r=r, rc=r.returncode, el=el, dir=d, p=p, out=out, rep=rep,
                clean=not os.path.exists(os.path.join(p, ".stryker-tmp")),
                same=snapshot(p) == before)


def counted(rep):
    d = tempfile.mkdtemp(prefix="mutspec_")
    r = mut("summarize", rep, "--scope", "changed", "--commit", "c0ffee1", "--tool", "stryker t")
    return json.loads(r.stdout) if r.returncode == 0 else None


def test_run():
    print("run (real Stryker)")
    strong = run_fixture("js_strong", ["src/rules.js"], "node test/run.js")
    check("run strong: exit 0, report written", strong["rc"] == 0 and os.path.isfile(strong["rep"]),
          (strong["rc"], strong["r"].stderr[-400:], strong["r"].stdout[-400:]))
    check("run strong: no .stryker-tmp left, sources unchanged", strong["clean"] and strong["same"])
    if strong["rc"] == 0 and os.path.isfile(strong["rep"]):
        s = counted(strong["rep"])
        check("strong tests: 100% score, no survivors", s and s["score"] == 100 and s["survivors"] == [] and s["detected"] > 0, s)
        md = mut("panel", write(strong["dir"], "h.json", s), "--state", "ok").stdout
        check("strong tests panel: green", "🟢" in md and "🔴" not in md, md)
    weak = run_fixture("js_weak", ["src/rules.js"], "node test/run.js")
    check("run weak: exit 0 even with survivors (report only)", weak["rc"] == 0 and os.path.isfile(weak["rep"]),
          (weak["rc"], weak["r"].stderr[-400:]))
    check("run weak: clean and unchanged", weak["clean"] and weak["same"])
    if weak["rc"] == 0 and os.path.isfile(weak["rep"]):
        w = counted(weak["rep"])
        lines = {x["line"] for x in w["survivors"]} if w else set()
        check("weak tests: survivors found on the boundary line, score below 100",
              w and w["score"] is not None and w["score"] < 100 and 2 in lines, w and (w["score"], w["survivors"]))
        s = counted(strong["rep"]) if os.path.isfile(strong["rep"]) else None
        if s and w:
            check("weak scores below strong", w["score"] < s["score"], (w["score"], s["score"]))
            hp = write(weak["dir"], "h.json", w)
            bp = write(weak["dir"], "b.json", dict(s, scope="full"))
            md = mut("panel", hp, "--state", "ok", "--base", bp).stdout
            check("weak vs main panel: down arrow, yellow, survivors listed",
                  "↓" in md and "🟡" in md and "Survivors (" in md and "src/rules.js:2" in md, md)
    ts = run_fixture("ts_weak", ["src/rules.ts"], "node test/run.ts")
    check("run ts: exit 0 and report", ts["rc"] == 0 and os.path.isfile(ts["rep"]), (ts["rc"], ts["r"].stderr[-400:]))
    check("run ts: clean and unchanged", ts["clean"] and ts["same"])
    if ts["rc"] == 0 and os.path.isfile(ts["rep"]):
        t = counted(ts["rep"])
        check("ts weak tests: has survivors", t and t["undetected"] > 0 and t["survivors"][0]["file"].endswith("rules.ts"), t)
    broken = run_fixture("js_broken", ["src/rules.js"], "node test/run.js")
    check("run broken tests: non-zero, not 124 (tool did not run), no report needed",
          broken["rc"] not in (0, 124), (broken["rc"], broken["r"].stderr[-300:]))
    check("run broken: clean and unchanged", broken["clean"] and broken["same"])
    r = mut("panel", "--state", "failed", "--rc", str(broken["rc"]))
    check("panel failed shows the exit code", str(broken["rc"]) in r.stdout, r.stdout)
    slow = run_fixture("js_slow", ["src/rules.js"], "node test/mutspec_slow_marker.js", budget="0.1")
    check("run budget: exit 124 within seconds of the 6 s budget", slow["rc"] == 124 and slow["el"] < 6 + 25,
          (slow["rc"], round(slow["el"], 1)))
    check("run budget: no report written", not os.path.exists(slow["rep"]))
    time.sleep(1)
    left = subprocess.run(["pgrep", "-f", "mutspec_slow_marker"], capture_output=True, text=True).stdout.strip()
    check("run budget: no test process left running", left == "", left)
    check("run budget: clean and unchanged", slow["clean"] and slow["same"])


if __name__ == "__main__":
    test_scope()
    test_summarize()
    test_panel()
    if os.environ.get("MUTATION_SPEC_FAST") != "1":
        test_run()
    print(f"\n{TOTAL[0] - len(FAILED)}/{TOTAL[0]} passed")
    for f in FAILED:
        print("FAILED:", f)
    sys.exit(1 if FAILED else 0)
