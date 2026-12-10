#!/usr/bin/env python3
"""Proof of the duplication check, end to end with the kit's pinned jscpd:
web_ci.sh measures a small project, web_health.py compare reads the numbers.

Bad cases: a copied block is found and counted; a helper declared in 3 files
is listed; in gate mode a pull request that adds a clone, or raises the share
beyond the tolerance, fails. Good cases: the same code twice with no copy, a
clone main already had (even moved), growth inside the tolerance, warn mode
(never fails), tests and dependencies left out."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, ".."))
HEALTH = os.path.join(KIT, "scripts", "web_health.py")
DUP = os.path.join(KIT, "scripts", "duplication.py")
JSCPD = os.path.join(KIT, "tools", "node_modules", ".bin", "jscpd")
FAILS = []


def expect(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        print("     " + str(detail)[:2500])
        FAILS.append(name)


def block(n):
    """A block of 12 lines that is not like any other block n."""
    return (f"export function calc{n}(items) {{\n"
            f"  const result = [];\n"
            f"  for (let i = 0; i < items.length; i++) {{\n"
            f"    const value = items[i] * {n + 3} + {n * 7};\n"
            f"    if (value > {n * 11}) {{ result.push(value - {n}); }}\n"
            f"    else {{ result.push(value + {n * 13}); }}\n"
            f"  }}\n"
            f"  console.log('step{n}', result.length, items.length);\n"
            f"  return result.filter((x) => x !== {n * 17}).map((x) => x / {n + 2});\n"
            f"}}\n")


def project(files):
    d = tempfile.mkdtemp()
    for name, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(d, name)) or d, exist_ok=True)
        open(os.path.join(d, name), "w").write(text)
    return d


def measure(d, **env):
    """The kit's own path: web_ci.sh (duplication step), then the JSON it saved."""
    out = tempfile.mkdtemp()
    e = dict(os.environ, KIT=KIT, OUT=out, AUTH_DYNAMIC="false")
    for k in ("DUPLICATION", "DUPLICATION_PATHS", "DUPLICATION_IGNORE", "DUPLICATION_TESTS",
              "DUPLICATION_TOLERANCE", "DUPLICATION_MIN_LINES", "LINT_PATHS"):
        e.pop(k, None)
    e.update({k: v for k, v in env.items()})
    r = subprocess.run(["bash", os.path.join(KIT, "scripts", "web_ci.sh")], cwd=d, capture_output=True, text=True, env=e)
    if r.returncode:
        return None, r.stdout + r.stderr
    return json.load(open(os.path.join(out, "health.json"))), r.stdout + r.stderr


def dup(h):
    return h["metrics"]["duplication"]


def compare(base, head, *flags):
    d = tempfile.mkdtemp()
    hp, bp = os.path.join(d, "h.json"), "-"
    json.dump(head, open(hp, "w"))
    if base is not None:
        bp = os.path.join(d, "b.json")
        json.dump(base, open(bp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "compare", bp, hp, *flags], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


if not os.path.exists(JSCPD):
    print("FAIL jscpd is not installed in tools/ (npm ci there first)")
    sys.exit(1)

# --- measuring --------------------------------------------------------------
unique = project({"src/a.js": block(1), "src/b.js": block(2), "src/c.js": block(3)})
h, log = measure(unique)
expect("different code: no clone, 0%", h is not None and dup(h)["clones"] == 0 and dup(h)["percentage"] == 0, (h, log))
expect("the kit's default is warn", dup(h)["mode"] == "warn", dup(h))

copied = project({"src/a.js": block(1), "src/b.js": block(1).replace("calc1", "other"), "src/c.js": block(3)})
h, log = measure(copied)
d = dup(h) if h else {}
expect("a copied block is found: clone between the two files",
       d.get("clones") == 1 and (d["clone_list"][0]["a"], d["clone_list"][0]["b"]) == ("src/a.js", "src/b.js"), (d, log))
expect("the share of duplicated lines is measured", 0 < d.get("percentage", 0) < 100 and d["lines"] > 0, d)

h, _ = measure(copied, DUPLICATION="off")
expect("off: nothing measured", "duplication" not in h["metrics"], h["metrics"].keys())
h, log = measure(copied, DUPLICATION="maybe")
expect("an unknown mode is an error, not a silent pass", h is None and "off, warn or gate" in log, log)

with_tests = project({"src/a.js": block(1), "tests/a.test.js": block(1), "src/__tests__/x.js": block(1),
                      "test_b.py": "pass\n", "node_modules/pkg/index.js": block(1), "dist/a.js": block(1),
                      "src/gen/out.js": block(1), "src/types.d.ts": block(1)})
h, log = measure(with_tests, DUPLICATION_IGNORE="src/gen/**")
expect("tests, fixtures, dependencies, build output and ignored globs are left out",
       h is not None and dup(h)["clones"] == 0 and dup(h)["files"] == 1, (h and dup(h), log))
h, log = measure(with_tests, DUPLICATION_TESTS="true", DUPLICATION_IGNORE="src/gen/**")
expect("tests included on request (dependencies and build output still out)",
       h is not None and dup(h)["files"] == 4 and dup(h)["clones"] >= 2
       and not any("node_modules" in c["a"] + c["b"] or "dist" in c["a"] + c["b"] for c in dup(h)["clone_list"]),
       (h and dup(h), log))

only = project({"app/a.js": block(1), "app/b.js": block(1), "lib/c.js": block(1), "lib/d.js": block(1)})
h, _ = measure(only, DUPLICATION_PATHS="app")
expect("duplication-paths limits what is measured", dup(h)["files"] == 2 and dup(h)["clones"] == 1, dup(h))
h, _ = measure(only, LINT_PATHS="lib")
expect("without duplication-paths, lint-paths is used", dup(h)["files"] == 2, dup(h))
h, _ = measure(project({"a.js": block(1), "b.js": block(1)}), DUPLICATION_MIN_LINES="30")
expect("duplication-min-lines raises the smallest clone", dup(h)["clones"] == 0, dup(h))

own_cfg = project({"a.js": block(1), "b.js": block(1), ".jscpd.json": json.dumps({"minLines": 99, "ignore": ["**/*.js"]})})
h, _ = measure(own_cfg)
expect("the repository's own .jscpd.json does not change the rules", dup(h)["clones"] == 1, dup(h))

h, log = measure(copied, DUPLICATION_PATHS="nowhere")
expect("a path that does not exist is an error in the panel (warn: yellow, run goes on)",
       h is not None and dup(h)["errors"] and compare(None, h)[0] == 0, (h and dup(h), log))
h, _ = measure(copied, DUPLICATION_PATHS="nowhere", DUPLICATION="gate")
rc, panel, err = compare(None, h)
expect("the same error in gate mode is red", rc == 1 and "Duplication: configuration" in panel, panel)
rc, panel, err = compare(None, h, "--no-fail")
expect("and fails even with --no-fail, named as duplication", rc == 1 and "::error::Duplication:" in err, err)

# --- helper names -----------------------------------------------------------
hp = project({
    "src/a.ts": "export const resp = (b: unknown) => new Response(JSON.stringify(b));\nfunction toCents(r: Request) { return r.json(); }\n",
    "src/b.ts": "export const resp = (b: unknown): Response => new Response(JSON.stringify(b));\nexport async function toCents(r) { return r.json(); }\n",
    "src/c.ts": "const resp = async (b) => new Response(b);\nexport default function toCents(r) { return r.json(); }\n",
    "src/d.ts": "export function second() {}\nfunction only() {}\nconst nested = () => {\n  const resp = () => 1;\n  function toCents() {}\n};\n",
    "src/e.ts": "export function second() {}\nexport async function main() {}\nconst value = (1 + 2) * 3;\n",
    "src/f.ts": "export function main() {}\nconst pending = 1;\n",
    "src/g.ts": "export function main() {}\n",
    "tools/a.py": "def resp(x):\n    return x\n\ndef __init__(): pass\n",
    "tools/b.py": "def resp(x):\n    return x\n",
    "tools/c.py": "async def resp(x):\n    return x\n\nclass K:\n    def toCents(self): pass\n",
    "Sources/A.swift": "func slug(_ s: String) -> String { s }\nprivate func today() {}\n",
    "Sources/B.swift": "public func slug(_ s: String) -> String { s }\n",
    "Sources/C.swift": "func slug(_ s: String) -> String { s }\nstruct S { func today() {} }\n",
})
r = subprocess.run([sys.executable, DUP, "check", "--root", hp, "--jscpd", JSCPD], capture_output=True, text=True)
helpers = {(x["lang"], x["name"]): x["files"] for x in json.loads(r.stdout)["helpers"]}
expect("a function and a const arrow declared in 3 files is listed, with its files",
       helpers.get(("js", "resp")) == ["src/a.ts", "src/b.ts", "src/c.ts"], helpers)
expect("function declarations (export, async, default) count too", ("js", "toCents") in helpers, helpers)
expect("a name in 2 files, in 1 file, or only nested/indented is not listed",
       ("js", "second") not in helpers and ("js", "only") not in helpers, helpers)
expect("main (every module has one) is not listed", ("js", "main") not in helpers, helpers)
expect("Python and Swift are read by extension, and a name is counted per language",
       helpers.get(("py", "resp")) == ["tools/a.py", "tools/b.py", "tools/c.py"]
       and ("swift", "slug") in helpers and ("py", "toCents") not in helpers, helpers)
expect("a method and a private func at 2 places do not make a helper", ("swift", "today") not in helpers, helpers)

r = subprocess.run([sys.executable, DUP, "check", "--root", hp, "--jscpd", JSCPD, "--helper-files", "4"],
                   capture_output=True, text=True)
expect("--helper-files changes the threshold",
       [(x["lang"], x["name"]) for x in json.loads(r.stdout)["helpers"]] == [("js", "resp")]
       or {(x["lang"], x["name"]) for x in json.loads(r.stdout)["helpers"]} == set(), r.stdout)

# --- the verdict ------------------------------------------------------------
main_files = {"src/a.js": block(1), "src/b.js": block(1).replace("calc1", "copy1"), "src/c.js": block(3),
              "src/d.js": block(4), "src/e.js": block(5), "src/f.js": block(6)}
main_h, _ = measure(project(main_files), DUPLICATION="gate")
rc, panel, err = compare(None, main_h)
expect("gate, first measure (no numbers from main): never fails", rc == 0 and "baseline" in panel.lower(), panel)
rc, panel, err = compare(main_h, main_h)
expect("gate, same code as main: passes, the old clone only a yellow row", rc == 0 and "| 🟡 |" in panel and "Code duplication" in panel, panel)

more = dict(main_files, **{"src/g.js": block(7), "src/h.js": block(7).replace("calc7", "copy7")})
more_h, _ = measure(project(more), DUPLICATION="gate")
rc, panel, err = compare(main_h, more_h)
expect("gate, a new clone fails and the panel names the files",
       rc == 1 and "🔴" in panel and "src/g.js" in panel and "Code duplication (jscpd)" in err, (panel, err))
rc, panel, err = compare(main_h, more_h, "--no-fail")
expect("gate, --no-fail only reports", rc == 0, (panel, err))
warn_h, _ = measure(project(more))
rc, panel, err = compare(main_h, warn_h)
expect("warn, the same new clone: never red, never fails", rc == 0 and "🔴" not in panel.split("Helper")[0] and "warning only" in panel,
       panel)

third = dict(main_files, **{"src/i.js": block(1).replace("calc1", "third")})
third_h, _ = measure(project(third), DUPLICATION="gate")
rc, panel, err = compare(main_h, third_h)
expect("gate, a third copy of a block main already had is a new clone", rc == 1, (panel, err))

moved = {("lib/" + k[4:] if k == "src/b.js" else k): v for k, v in main_files.items()}
moved_h, _ = measure(project(moved), DUPLICATION="gate")
rc, panel, err = compare(main_h, moved_h)
expect("gate, an old clone in a moved file is not new", rc == 0, (panel, err))

# The share grows with no new clone: more lines in the old clone's files.
fewer = {"src/a.js": block(1), "src/b.js": block(1).replace("calc1", "copy1"), "src/c.js": block(3)}
base_small, _ = measure(project(fewer), DUPLICATION="gate")
shrunk = {"src/a.js": block(1), "src/b.js": block(1).replace("calc1", "copy1")}
shrunk_h, _ = measure(project(shrunk), DUPLICATION="gate")
rc, panel, err = compare(base_small, shrunk_h)
expect("gate, the share went up because other code left: fails beyond the tolerance",
       rc == 1 and "grew beyond the tolerance" in panel, (panel, err, dup(base_small)["percentage"], dup(shrunk_h)["percentage"]))
loose, _ = measure(project(shrunk), DUPLICATION="gate", DUPLICATION_TOLERANCE="60")
rc, panel, err = compare(base_small, loose)
expect("gate, growth inside the tolerance passes", rc == 0, (panel, err))
better, _ = measure(project({"src/a.js": block(1), "src/b.js": block(2), "src/c.js": block(3)}), DUPLICATION="gate")
rc, panel, err = compare(base_small, better)
expect("gate, less duplication than main passes (arrow up)", rc == 0 and "↑" in panel, panel)

rc, panel, err = compare(main_h, {"kit": 1, "metrics": {k: v for k, v in more_h["metrics"].items() if k != "duplication"}})
expect("gate on main, input removed in the PR: fails (not measured in this PR)", rc == 1 and "not measured in this PR" in panel, panel)
nothing = {"kit": 1, "metrics": {k: v for k, v in main_h["metrics"].items() if k != "duplication"}}
rc, panel, err = compare(nothing, more_h)
expect("main without duplication numbers: the PR that turns it on is the baseline", rc == 0, (panel, err))
warn_main, _ = measure(project(main_files))
rc, panel, err = compare(warn_main, {"kit": 1, "metrics": {k: v for k, v in main_h["metrics"].items() if k != "duplication"}})
expect("a warn on main that the PR drops is not a failure", rc == 0, (panel, err))

# A new clone listed before the old one, between the same two files, is still new.
base_two = {"clone_list": [{"a": "x.js", "b": "y.js", "a_line": 5, "b_line": 5, "lines": 9, "hash": "old"}]}
head_two = [{"a": "x.js", "b": "y.js", "a_line": 1, "b_line": 1, "lines": 9, "hash": "fresh"},
            {"a": "x.js", "b": "y.js", "a_line": 5, "b_line": 5, "lines": 9, "hash": "old"}]
for order in (head_two, head_two[::-1]):
    head = json.loads(json.dumps(main_h))
    head["metrics"]["duplication"]["clone_list"] = order
    head["metrics"]["duplication"]["clones"] = 2
    bs = json.loads(json.dumps(main_h))
    bs["metrics"]["duplication"]["clone_list"] = base_two["clone_list"]
    bs["metrics"]["duplication"]["clones"] = 1
    rc, panel, err = compare(bs, head)
    expect("gate, a new clone between the same two files fails whatever its place in the list",
           rc == 1 and "(1 new)" in panel, (order[0]["hash"], panel))

# A constant that only calls something is not a helper.
consts = project({f"src/{n}.js": "const names = (list || []).map((x) => x.name);\nconst total = (1 + 2) * [1].reduce((s, x) => s + x, 0);\n"
                  "export const typed: (x: number) => number = (x) => x;\nexport const real = (x) => x;\n" for n in "abc"})
r = subprocess.run([sys.executable, DUP, "check", "--root", consts, "--jscpd", JSCPD], capture_output=True, text=True)
found = {x["name"] for x in json.loads(r.stdout)["helpers"]}
expect("a constant that calls something is not a helper; real arrows (typed too) are", found == {"typed", "real"}, found)

# --- helper names in the verdict -------------------------------------------
three = {f"src/{n}.ts": "export const resp = (b) => new Response(b);\n" + block(i + 10)
         for i, n in enumerate("abc")}
two = {k: v for k, v in three.items() if k != "src/c.ts"}
h2, _ = measure(project(two), DUPLICATION="gate")
h3, _ = measure(project(three), DUPLICATION="gate")
rc, panel, err = compare(h2, h3)
expect("a helper name that reached 3 files: listed in the panel, the new file marked, never red",
       rc == 0 and "`resp` (3)" in panel and "`src/c.ts` (new)" in panel and "Helper names declared in 3+ files (warning only)" in panel
       and "1 new" in panel, panel)
rc, panel, err = compare(h3, h3)
expect("the same helper as main: listed, nothing marked new", rc == 0 and "`resp` (3)" in panel and "(new)" not in panel, panel)
h4, _ = measure(project(dict(three, **{"src/d.ts": "export const resp = (b) => b;\n" + block(30)})))
rc, panel, err = compare(h3, h4)
expect("a fourth file declaring it is marked new, in warn mode too", rc == 0 and "`src/d.ts` (new)" in panel, panel)

h_pt, _ = measure(project(three))
r = subprocess.run([sys.executable, HEALTH, "compare", "-", "/dev/stdin", "--lang", "pt"], input=json.dumps(h_pt),
                   capture_output=True, text=True)
PT = json.load(open(os.path.join(KIT, "scripts", "panel_pt.json")))
expect("the panel speaks the other language on request",
       PT["Helper names declared in 3+ files (warning only)"] in r.stdout
       and PT["Code duplication (jscpd)"] in r.stdout, r.stdout)

print()
if FAILS:
    print(f"{len(FAILS)} FAILED")
    sys.exit(1)
print("duplication: ok")
