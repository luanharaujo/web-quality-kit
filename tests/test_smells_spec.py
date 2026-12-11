#!/usr/bin/env python3
"""End-to-end tests derived from docs/spec_smells.md."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(HERE, "..")
CLI = os.path.join(KIT, "tools", "smells.mjs")
HEALTH = os.path.join(KIT, "scripts", "web_health.py")
WEBCI = os.path.join(KIT, "scripts", "web_ci.sh")
CASES = os.path.join(HERE, "cases", "smells_spec")

N = 0


def check(cond, msg):
    global N
    N += 1
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)


def cli(*paths, root=CASES):
    r = subprocess.run(["node", CLI, root, *paths], capture_output=True, text=True)
    return r


def cases(*paths):
    r = cli(*paths)
    check(r.returncode == 0, f"exit 0 for {paths}: {r.stderr}")
    return json.loads(r.stdout)


def keys(cs, f, rule):
    return [c["line"] for c in cs if c["file"] == f and c["rule"] == rule]


def health(*args):
    return subprocess.run([sys.executable, HEALTH, *args], capture_output=True, text=True)


def collect(cs, mode):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "c.json")
    json.dump(cs, open(p, "w"))
    out = os.path.join(d, "h.json")
    r = health("collect", "--root", d, "--smells", p, "--smells-mode", mode)
    check(r.returncode == 0, "collect: " + r.stderr)
    open(out, "w").write(r.stdout)
    return out, json.loads(r.stdout)


def case(f, text, rule="swallowed-error", line=1):
    return {"file": f, "line": line, "rule": rule, "text": text, "detail": "x"}


def main():
    # Rule 1, bad
    cs = cases("bad")
    check(keys(cs, "bad/swallow.ts", "swallowed-error") == [4, 9, 16, 23, 28, 31, 34, 39, 42, 45],
          "swallowed-error lines: %s" % keys(cs, "bad/swallow.ts", "swallowed-error"))
    # Rule 2, bad (one case per mixing expression)
    check(keys(cs, "bad/clock.ts", "mixed-clock") == [3, 7, 10, 15, 19],
          "mixed-clock lines: %s" % keys(cs, "bad/clock.ts", "mixed-clock"))
    check(cs == sorted(cs, key=lambda c: (c["file"], c["line"])), "sorted by file then line")
    for c in cs:
        check(set(c) == {"file", "line", "rule", "text", "detail"}, "case shape")
        check(c["rule"] in ("swallowed-error", "mixed-clock"), "rule name")
        check(len(c["text"]) <= 160 and c["text"] == c["text"].strip() and c["detail"], "text/detail")
    check(any("catch" in c["text"] for c in cs), "text is the source line")

    # good: nothing
    check(cases("good") == [], "good code has no case")

    # markers: bare marker does not count, far marker does not count
    cs = cases("edge/marker.ts")
    check(keys(cs, "edge/marker.ts", "swallowed-error") == [4, 10, 18], "bare/far marker: %s" % cs)

    # equal cases are both reported
    check(keys(cases("edge/same.ts"), "edge/same.ts", "swallowed-error") == [2, 3], "duplicates")

    # skipped folders and files; a file passed by name is read
    cs = cases("skip")
    check({c["file"] for c in cs} == {"skip/real.mjs"}, "skips: %s" % cs)
    cs = cases("skip/a.test.ts")
    check(len(cs) == 1 and cs[0]["file"] == "skip/a.test.ts", "named test file is read")
    abs_ = cases(os.path.join(CASES, "bad", "clock.ts"))
    check(len(abs_) == 5 and abs_[0]["file"] == "bad/clock.ts", "absolute path, relative name")

    # missing path
    r = cli("nope")
    check(r.returncode == 2 and r.stdout == "" and r.stderr.strip(), "missing path exit 2")
    r = cli("bad", "nope")
    check(r.returncode == 2 and r.stdout == "", "one missing path among good ones")

    # empty result
    r = cli("good")
    check(r.stdout.strip() == "[]", "empty array")

    # Panel: collect stores both lists
    a, b = case("a.ts", "} catch {}"), case("b.ts", "const d = Date.now() - performance.now()", "mixed-clock")
    _, m = collect([a, b], "gate")
    check(len(m["metrics"]["swallowed_error"]) == 1 and len(m["metrics"]["mixed_clock"]) == 1, "collect split")
    h_clean, _ = collect([], "gate")
    h_old, _ = collect([a], "gate")
    h_new, _ = collect([a, a], "gate")
    h_other, _ = collect([a, case("c.ts", "} catch {}")], "gate")
    h_moved, _ = collect([case("a.ts", "} catch {}", line=99)], "gate")
    h_clock, _ = collect([b], "gate")
    w_new, _ = collect([a, a], "warn")
    w_base, _ = collect([a], "warn")

    r = health("compare", h_old, h_old)
    check(r.returncode == 0 and "Error thrown away around a write" in r.stdout
          and "performance.now() mixed with Date.now()" in r.stdout, "rows shown: " + r.stdout)
    check("none new" in r.stdout and "🔴" not in r.stdout, "gate limit text")
    check("a.ts" in r.stdout and "swallowed-error" in r.stdout, "details list cases")
    r = health("compare", h_old, h_moved)
    check(r.returncode == 0, "moved case is the same case")
    r = health("compare", h_old, h_new)
    check(r.returncode == 1 and "🔴" in r.stdout and "(1 new)" in r.stdout, "second identical line is new: " + r.stdout)
    r = health("compare", h_old, h_new, "--no-fail")
    check(r.returncode == 0 and "🔴" in r.stdout, "--no-fail exit 0")
    r = health("compare", h_old, h_other)
    check(r.returncode == 1, "new case in another file fails")
    r = health("compare", h_clean, h_clock)
    check(r.returncode == 1, "new mixed-clock fails")
    r = health("compare", h_old, h_clean)
    check(r.returncode == 0 and "🔴" not in r.stdout, "removed case is fine")
    r = health("compare", "-", h_new)
    check(r.returncode == 0 and "🔴" not in r.stdout, "first run never fails")
    nosm = tempfile.mkdtemp() + "/n.json"
    json.dump({"kit": 1, "metrics": {}}, open(nosm, "w"))
    r = health("compare", nosm, h_new)
    check(r.returncode == 0 and "🔴" not in r.stdout, "main without smells never fails")
    r = health("compare", w_base, w_new)
    check(r.returncode == 0 and "🔴" not in r.stdout and "warning only" in r.stdout, "warn mode: " + r.stdout)
    r = health("compare", h_old, h_new, "--lang", "pt")
    pt = json.load(open(os.path.join(KIT, "scripts", "panel_pt.json"), encoding="utf-8"))
    check(pt["Error thrown away around a write"] in r.stdout and pt["performance.now() mixed with Date.now()"] in r.stdout,
          "portuguese rows")

    # web_ci.sh input validation
    def ci(**env):
        d = tempfile.mkdtemp()
        e = {k: v for k, v in os.environ.items() if k not in ("SMELLS", "SMELLS_PATHS", "LINT_PATHS")}
        e.update(env, OUT=os.path.join(d, "o"))
        return subprocess.run(["bash", WEBCI], cwd=d, env=e, capture_output=True, text=True, timeout=300)
    r = ci(SMELLS="bogus", LINT_PATHS="src")
    check(r.returncode != 0 and "smells" in (r.stdout + r.stderr), "invalid SMELLS fails")
    r = ci(SMELLS="warn", LINT_PATHS="", SMELLS_PATHS="")
    check(r.returncode != 0 and "smells" in (r.stdout + r.stderr).lower(), "no paths with smells on fails")

    print("ok", N, "checks")


main()
