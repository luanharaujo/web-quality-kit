#!/usr/bin/env python3
"""Proof of incremental mutation testing: only changed files that match the
globs are mutated; a weak test leaves survivors (with line and mutator) and a
strong one kills them; the panel compares with main, never turns red, and the
run ends cleanly when it is slow or cannot start. Uses the real, pinned Stryker
(npm ci in tools/ first)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(HERE, "..")
MUT = os.path.join(KIT, "scripts", "mutation.py")
STRYKER = os.path.join(KIT, "tools", "node_modules", ".bin", "stryker")
FIXTURE = os.path.join(HERE, "mutation", "fixture")
FAILED = []
PT = json.load(open(os.path.join(KIT, "scripts", "panel_pt.json")))


def check(name, ok, detail=""):
    print(("  ok     " if ok else "  FAILED ") + name + ("" if ok else f": {detail}"))
    if not ok:
        FAILED.append(name)


def mut(*args, **kw):
    return subprocess.run([sys.executable, MUT, *args], capture_output=True, text=True, **kw)


def workdir():
    d = tempfile.mkdtemp()
    dest = os.path.join(d, "app")
    shutil.copytree(FIXTURE, dest)
    return dest


def lines(r):
    return [l for l in r.stdout.splitlines() if l]


# --- scope -------------------------------------------------------------------
print("scope")
app = workdir()
os.makedirs(os.path.join(app, "src", "rules"))
for name in ("a.ts", "b.ts", "c.test.ts", "types.d.ts", "deep/x.ts"):
    path = os.path.join(app, "src", "rules", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write("export const x = 1;\n")
os.makedirs(os.path.join(app, "node_modules", "dep"))
open(os.path.join(app, "node_modules", "dep", "index.js"), "w").write("x\n")

r = mut("scope", "--globs", "src/rules/*.ts", "--root", app)
check("star stays in the folder, skips tests and declarations",
      lines(r) == ["src/rules/a.ts", "src/rules/b.ts"], r.stdout + r.stderr)
r = mut("scope", "--globs", "src/rules/**/*.ts", "--root", app)
check("double star crosses folders", lines(r) == ["src/rules/a.ts", "src/rules/b.ts", "src/rules/deep/x.ts"], r.stdout)
r = mut("scope", "--globs", "src/strong.js, src/weak.js", "--root", app)
check("several globs, comma separated", lines(r) == ["src/strong.js", "src/weak.js"], r.stdout)
r = mut("scope", "--globs", "node_modules/**/*.js", "--root", app)
check("node_modules is never mutated", lines(r) == [], r.stdout)

listing = os.path.join(app, "..", "changed.txt")
open(listing, "w").write("services/api/src/weak.js\nservices/api/src/gone.js\nREADME.md\nother/src/strong.js\n")
r = mut("scope", "--globs", "src/*.js", "--root", app, "--changed", listing, "--prefix", "services/api")
check("only changed files that exist, inside the project folder",
      r.returncode == 0 and lines(r) == ["src/weak.js"], r.stdout + r.stderr)
open(listing, "w").write("docs/readme.md\n")
r = mut("scope", "--globs", "src/*.js", "--root", app, "--changed", listing, "--prefix", "services/api")
check("no changed file matches: nothing, exit 0", r.returncode == 0 and lines(r) == [], r.stdout + r.stderr)
open(listing, "w").write("src/strong.js\nsrc/weak.js\n")
r = mut("scope", "--globs", "src/strong.js", "--root", app, "--changed", listing)
check("a changed file outside the globs is left alone", lines(r) == ["src/strong.js"], r.stdout)

# Hidden folders and "./" prefixes are not stripped as a bag of characters.
os.makedirs(os.path.join(app, ".hidden"))
open(os.path.join(app, ".hidden", "h.js"), "w").write("export const h = 1;\n")
open(os.path.join(app, "src", "[id].js"), "w").write("export const id = 1;\n")
r = mut("scope", "--globs", ".hidden/*.js", "--root", app)
check("a glob starting with a dot folder matches", lines(r) == [".hidden/h.js"], r.stdout + r.stderr)
r = mut("scope", "--globs", "./.hidden/*.js,././src/strong.js", "--root", app)
check("only the ./ prefix is dropped", lines(r) == [".hidden/h.js", "src/strong.js"], r.stdout + r.stderr)
r = mut("scope", "--globs", "src/[id].js", "--root", app)
check("a file name with brackets matches literally", lines(r) == ["src/[id].js"], r.stdout + r.stderr)

# --- the real run ------------------------------------------------------------
print("run")
if not os.path.exists(STRYKER):
    check("stryker installed from tools/ (npm ci)", False, STRYKER)
    sys.exit(1)
lock = json.load(open(os.path.join(KIT, "tools", "package-lock.json")))
pinned = json.load(open(os.path.join(KIT, "tools", "package.json")))["dependencies"].get("@stryker-mutator/core", "")
check("stryker is pinned to an exact version in tools/",
      pinned[:1].isdigit() and lock["packages"]["node_modules/@stryker-mutator/core"]["version"] == pinned, pinned)

tool = "stryker " + pinned
CMD = "node --test test/*.test.js"


def run_mutation(app, files, out, cmd=CMD, budget="5"):
    flist = os.path.join(out, "files.txt")
    os.makedirs(out, exist_ok=True)
    open(flist, "w").write("\n".join(files) + "\n")
    t0 = time.time()
    r = mut("run", "--files", flist, "--test-command", cmd, "--out", out, "--stryker", STRYKER,
            "--budget-minutes", budget, "--cwd", app)
    return r, time.time() - t0


def summarize(out, scope="changed", commit="abc1234def"):
    r = mut("summarize", os.path.join(out, "report.json"), "--scope", scope, "--commit", commit, "--tool", tool)
    return json.loads(r.stdout) if r.returncode == 0 else None


app = workdir()
out_weak = os.path.join(app, "..", "out_weak")
r, secs = run_mutation(app, ["src/strong.js", "src/weak.js"], out_weak)
check("run finishes with exit 0 and a report", r.returncode == 0 and os.path.exists(os.path.join(out_weak, "report.json")),
      r.stdout[-300:] + r.stderr[-300:])
check("the sandbox copy does not stay in the project", not os.path.exists(os.path.join(app, ".stryker-tmp")))
check("sources are untouched by the run", open(os.path.join(app, "src", "weak.js")).read()
      == open(os.path.join(FIXTURE, "src", "weak.js")).read())
weak = summarize(out_weak)
check("strong test: every mutant of strong.js is caught",
      weak and weak["files"]["src/strong.js"]["undetected"] == 0 and weak["files"]["src/strong.js"]["detected"] > 0, weak)
check("weak test: survivors in weak.js, with line and mutator",
      weak and weak["files"]["src/weak.js"]["undetected"] > 0
      and all(s["file"] == "src/weak.js" and s["line"] > 0 and s["mutator"] for s in weak["survivors"])
      and any(s["mutator"] == "EqualityOperator" and s["line"] == 8 for s in weak["survivors"]), weak and weak["survivors"])
check("file not in the list is not mutated", weak and "src/skipped.js" not in weak["files"])

head_json = os.path.join(out_weak, "mutation.json")
json.dump(weak, open(head_json, "w"))
r = mut("panel", head_json)
check("panel without main: score per file, survivors with line and mutator, no arrow",
      r.returncode == 0 and "`src/weak.js`" in r.stdout and "`src/strong.js`" in r.stdout
      and "`src/weak.js:8` | EqualityOperator" in r.stdout and "new" in r.stdout
      and "No numbers from main" in r.stdout and "▓" in r.stdout, r.stdout)
check("panel is never red", "🔴" not in r.stdout and "🟡" in r.stdout and "🟢" in r.stdout, r.stdout)

# A stronger test for weak.js: the same code, more survivors killed, arrow up.
app2 = workdir()
open(os.path.join(app2, "test", "weak.test.js"), "w").write("""import test from "node:test";
import assert from "node:assert/strict";
import { shipping, isAdult } from "../src/weak.js";
test("shipping", () => {
  assert.equal(shipping(20), 10);
  assert.equal(shipping(21), 30);
  assert.equal(shipping(1), 10);
});
test("isAdult", () => {
  assert.equal(isAdult(18), true);
  assert.equal(isAdult(17), false);
  assert.equal(isAdult(40), true);
});
""")
out_strong = os.path.join(app2, "..", "out_strong")
r, _ = run_mutation(app2, ["src/strong.js", "src/weak.js"], out_strong)
strong = summarize(out_strong)
check("strengthened test kills the survivors", r.returncode == 0 and strong and strong["files"]["src/weak.js"]["undetected"] == 0
      and not strong["survivors"], strong and strong["survivors"])
strong_json = os.path.join(out_strong, "mutation.json")
json.dump(strong, open(strong_json, "w"))

r = mut("panel", strong_json, "--base", head_json)
check("better than main: arrow up and main's score shown", "↑ +" in r.stdout and "Main (full run, commit `abc1234`)" in r.stdout
      and "Survivors" not in r.stdout, r.stdout)
r = mut("panel", head_json, "--base", strong_json)
check("worse than main: arrow down, yellow, still not red", "↓ −" in r.stdout and "🔴" not in r.stdout, r.stdout)
r = mut("panel", head_json, "--base", head_json)
check("same as main: equal sign", "| = |" in r.stdout, r.stdout)
other = dict(strong, tool="stryker 0.0.1")
json.dump(other, open(os.path.join(out_strong, "other.json"), "w"))
r = mut("panel", head_json, "--base", os.path.join(out_strong, "other.json"))
check("main measured with another tool: no arrow, says why", "↑" not in r.stdout and "↓" not in r.stdout
      and "no arrow until the next full run" in r.stdout, r.stdout)
r = mut("panel", head_json, "--max-survivors", "2")
rows = [l for l in r.stdout.splitlines() if l.startswith("| `src/weak.js:")]
check("survivor list is cut at the limit and says how many are left", len(rows) == 2 and "more in the full report" in r.stdout, r.stdout)
r = mut("panel", head_json, "--lang", "pt")
check("Portuguese panel", PT["## Mutation testing (do the tests catch real mistakes?)"] in r.stdout and PT["Survivors ({n}): changes to the code that no test noticed"].split("(")[0] in r.stdout and "%" in r.stdout and "Mutation testing" not in r.stdout, r.stdout)

# --- states: nothing to do, slow, broken ---------------------------------------
app5 = workdir()
os.makedirs(os.path.join(app5, ".hidden"))
open(os.path.join(app5, ".hidden", "h.js"), "w").write("export function big(n) { return n > 10; }\n")
open(os.path.join(app5, "src", "[id].js"), "w").write("export function small(n) { return n < 5; }\n")
open(os.path.join(app5, "test", "odd.test.js"), "w").write("""import test from "node:test";
import assert from "node:assert/strict";
import { big } from "../.hidden/h.js";
import { small } from "../src/[id].js";
test("odd names", () => {
  assert.equal(big(11), true);
  assert.equal(big(10), false);
  assert.equal(small(4), true);
  assert.equal(small(5), false);
});
""")
r, _ = run_mutation(app5, [".hidden/h.js", "src/[id].js"], os.path.join(app5, "..", "o5"))
odd = summarize(os.path.join(app5, "..", "o5"))
check("files with brackets or in a dot folder are really mutated",
      r.returncode == 0 and odd and all(odd["files"].get(n, {}).get("detected", 0) > 0 for n in (".hidden/h.js", "src/[id].js")),
      odd and odd["files"])

print("states")
r = mut("panel", "--state", "none")
check("no file matched: one short line, green", r.returncode == 0 and "nothing to mutate" in r.stdout and len(lines(r)) == 2, r.stdout)
r = mut("panel", "--state", "budget", "--budget-minutes", "7")
check("over budget: says so, yellow, exit 0", r.returncode == 0 and "budget of 7 min" in r.stdout and "🟡" in r.stdout and "🔴" not in r.stdout, r.stdout)
r = mut("panel", "--state", "failed", "--rc", "1")
check("tool failed: says so, exit 0", r.returncode == 0 and "exit 1" in r.stdout and "🔴" not in r.stdout, r.stdout)
r = mut("panel", "--state", "same")
check("main unchanged: numbers kept", "numbers kept" in r.stdout, r.stdout)
r = mut("panel", "--state", "empty")
check("empty report: says so", "empty or invalid" in r.stdout, r.stdout)

app3 = workdir()
r, secs = run_mutation(app3, ["src/strong.js"], os.path.join(app3, "..", "o3"), cmd="sleep 1234", budget="0.1")
check("slow tests: stopped at the budget with exit 124, quickly", r.returncode == 124 and secs < 60, f"rc={r.returncode} secs={secs:.0f}")
check("slow tests: no sandbox copy and no report left", not os.path.exists(os.path.join(app3, ".stryker-tmp"))
      and not os.path.exists(os.path.join(app3, "..", "o3", "report.json")))
for _ in range(10):  # the stopped group needs a moment to be reaped
    ps = subprocess.run(["pgrep", "-f", "sleep 1234"], capture_output=True, text=True)
    if not ps.stdout.strip():
        break
    time.sleep(0.5)
check("slow tests: no test process left running", ps.stdout.strip() == "", ps.stdout)

app4 = workdir()
r, _ = run_mutation(app4, ["src/strong.js"], os.path.join(app4, "..", "o4"), cmd="exit 3")
check("tests already failing: the tool refuses, exit is not 0 or 124, no report",
      r.returncode not in (0, 124) and not os.path.exists(os.path.join(app4, "..", "o4", "report.json")), f"rc={r.returncode}")

print()
if FAILED:
    print(f"{len(FAILED)} failed: {FAILED}")
    sys.exit(1)
print("all mutation checks passed")
