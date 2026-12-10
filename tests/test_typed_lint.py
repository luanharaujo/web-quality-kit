#!/usr/bin/env python3
"""Proof of the type-aware promise lint: a promise left without await/void/catch
in a handler is caught, the same code written properly is not, a repository
without a tsconfig (or a file outside it) only gets a warning, and the
comparison with main fails only a NEW case."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, ".."))
HEALTH = os.path.join(KIT, "scripts", "web_health.py")
ESLINT = os.path.join(KIT, "tools", "node_modules", ".bin", "eslint")
CONFIG = os.path.join(KIT, "tools", "eslint.config.mjs")
FIXTURE = os.path.join(HERE, "cases", "typed")
TYPED = {"@typescript-eslint/no-floating-promises", "@typescript-eslint/no-misused-promises",
         "@typescript-eslint/await-thenable"}
FAILS = []
# The last kit commit before the type-aware rules (needs the full history).
OLD_KIT = "35a197a"


def expect(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        print("     " + str(detail)[:2000])
        FAILS.append(name)


def copy(files=None, drop=()):
    # Real path: ESLint compares real paths (macOS temp dirs are symlinks).
    d = os.path.realpath(tempfile.mkdtemp())
    shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
    for name in drop:
        p = os.path.join(d, name)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    for name, text in (files or {}).items():
        os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
        open(os.path.join(d, name), "w").write(text)
    return d


def lint(d, paths=(".",)):
    """The kit's own path: ESLint with the kit config, JSON out, then web_health collect."""
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "eslint.json")
    files_out = os.path.join(tmp, "typed_files.json")
    t = time.time()
    r = subprocess.run([ESLINT, "--config", CONFIG, "--no-warn-ignored", "--no-error-on-unmatched-pattern",
                        "--format", "json", *paths], cwd=d, capture_output=True, text=True,
                       env=dict(os.environ, KIT_LINT_ROOT=d, KIT_TYPED_FILES_OUT=files_out))
    open(out, "w").write(r.stdout)
    c = subprocess.run([sys.executable, HEALTH, "collect", "--root", d, "--eslint", out, "--typed-files", files_out],
                       capture_output=True, text=True)
    return r.returncode, r.stderr, json.loads(c.stdout), time.time() - t


def typed(metrics):
    return sorted((c["file"], c["rule"]) for c in metrics["metrics"]["eslint"] if c["rule"] in TYPED)


def compare(base, head):
    d = tempfile.mkdtemp()
    hp, bp = os.path.join(d, "h.json"), "-"
    json.dump(head, open(hp, "w"))
    if base is not None:
        bp = os.path.join(d, "b.json")
        json.dump(base, open(bp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "compare", bp, hp], capture_output=True, text=True)
    return r.returncode, r.stdout


if not os.path.exists(ESLINT):
    print("FAIL ESLint is not installed in tools/ (npm ci there first)")
    sys.exit(1)

d = copy()
rc, err, m, secs = lint(d)
found = typed(m)
expect("a promise without await in a handler is caught", ("src/bad.ts", "@typescript-eslint/no-floating-promises") in found, found)
expect("an async function passed where a void callback is expected is caught",
       ("src/bad.ts", "@typescript-eslint/no-misused-promises") in found, found)
expect("await of a non-promise is caught", ("src/bad.ts", "@typescript-eslint/await-thenable") in found, found)
expect("await / void / catch / return / Promise.all are not caught", not any(f == "src/good.ts" for f, _ in found), found)
expect("the typed cases are errors", all(c["level"] == "error" for c in m["metrics"]["eslint"] if c["rule"] in TYPED), m)
expect("a file outside every tsconfig is not typed-linted, and a warning says so",
       not any(f == "outside/loose.ts" for f, _ in found) and "not covered by a tsconfig" in err, (found, err))
expect("the lint exits 1 (findings), not 2 (crash)", rc == 1, (rc, err))
print(f"     lint with types on the fixture: {secs:.1f} s")

bare = copy(drop=("tsconfig.json",))
rc, err, mb, _ = lint(bare)
expect("no tsconfig: typed rules skipped with a clear warning, no crash",
       rc in (0, 1) and not typed(mb) and "no tsconfig.json" in err, (rc, err, typed(mb)))

broken = copy({"tsconfig.json": "{ not json"})
rc, err, mbr, _ = lint(broken)
expect("an unreadable tsconfig does not crash the lint", rc in (0, 1), (rc, err))

solution = copy({"tsconfig.json": json.dumps({"files": [], "references": [{"path": "./tsconfig.app.json"}]}),
                 "tsconfig.app.json": json.dumps({"compilerOptions": {"strict": True, "composite": True,
                                                                      "noEmit": False, "lib": ["ES2022", "DOM"]},
                                                  "include": ["src"]})})
rc, err, ms, _ = lint(solution)
expect("a solution-style tsconfig (references) is followed",
       ("src/bad.ts", "@typescript-eslint/no-floating-promises") in typed(ms), (rc, err, typed(ms)))

# Comparison with main: main (base) already has the old cases; only a NEW one fails.
rc, panel = compare(None, m)
expect("baseline, first run: does not fail", rc == 0, panel)
rc, panel = compare(m, m)
expect("old typed cases (same as main): pass", rc == 0, panel)
moved = copy({"src/bad.ts": "// a comment\n\n" + open(os.path.join(FIXTURE, "src", "bad.ts")).read()})
_, _, mm, _ = lint(moved)
rc, panel = compare(m, mm)
expect("an old case on another line is not new", rc == 0, panel)
worse = copy({"src/bad.ts": open(os.path.join(FIXTURE, "src", "bad.ts")).read()
              + "\nexport function again(): void {\n  save(); // brand new\n  Promise.resolve(1); // another\n}\n"})
_, _, mw, _ = lint(worse)
rc, panel = compare(m, mw)
expect("a new floating promise fails", rc == 1, panel)

# Bracketed paths are not globs: dynamic routes keep the typed rules.
route = open(os.path.join(FIXTURE, "src", "bad.ts")).read()
dyn = copy({"src/[id].ts": route, "app/[slug]/page.ts": route, "app/(group)/{a}/x!.ts": route,
            "tsconfig.json": json.dumps({"compilerOptions": {"strict": True, "lib": ["ES2022", "DOM"]},
                                         "include": ["src", "app"]})})
_, err, md, _ = lint(dyn)
got = {f for f, r in typed(md) if r == "@typescript-eslint/no-floating-promises"}
for f in ("src/[id].ts", "app/[slug]/page.ts", "app/(group)/{a}/x!.ts"):
    expect(f"path {f} is typed-linted", f in got, (got, err))

# A reference to a file that does not exist is an invalid tsconfig, with a warning.
missing = copy({"tsconfig.json": json.dumps({"files": [], "references": [{"path": "./nope"}]})})
rc, err, mm2, _ = lint(missing)
expect("a reference to a missing project warns as invalid", rc in (0, 1) and "invalid tsconfig" in err, (rc, err))

# .mts/.cts outside the tsconfig are counted in the skipped warning.
mts = copy({"outside/a.mts": "export {};\n", "outside/b.cts": "export {};\n"})
_, err, _, _ = lint(mts)
expect(".mts and .cts outside the tsconfig are counted", "skipped for 3 .ts/.tsx file(s)" in err, err)

# First run after the kit gets the rules: main's numbers were taken without them
# (and without .mts/.cts), so the cases they find are baseline, not new.
def old_kit_collect(d):
    """Numbers as the previous kit version took them (its config and its web_health)."""
    old = tempfile.mkdtemp()
    os.symlink(os.path.join(KIT, "tools", "node_modules"), os.path.join(old, "node_modules"))
    for src, dst in (("tools/eslint.config.mjs", "eslint.config.mjs"), ("scripts/web_health.py", "web_health.py")):
        text = subprocess.run(["git", "-C", KIT, "show", OLD_KIT + ":" + src], capture_output=True, text=True, check=True).stdout
        open(os.path.join(old, dst), "w").write(text)
    out = os.path.join(old, "eslint.json")
    r = subprocess.run([ESLINT, "--config", os.path.join(old, "eslint.config.mjs"), "--no-warn-ignored", "--format", "json", "."],
                       cwd=d, capture_output=True, text=True, env=dict(os.environ, KIT_LINT_ROOT=d))
    open(out, "w").write(r.stdout)
    c = subprocess.run([sys.executable, os.path.join(old, "web_health.py"), "collect", "--root", d, "--eslint", out],
                       capture_output=True, text=True)
    return json.loads(c.stdout)


if subprocess.run(["git", "-C", KIT, "rev-parse", "--verify", "-q", OLD_KIT + "^{commit}"], capture_output=True).returncode == 0:
    app = copy({"src/m.mts": route})
    old_base = old_kit_collect(app)
    expect("the old kit does not report promise cases", not typed(old_base), typed(old_base))
    _, _, now, _ = lint(app)
    expect("the new kit finds them", len(typed(now)) >= 3, typed(now))
    rc, panel = compare(old_base, now)
    expect("main measured without the rules: old promise cases and .mts cases only warn", rc == 0, panel)
    app2 = copy({"src/m.mts": route, "src/other.ts": "export const f = (a: number) => { const unused = 1; };\n"})
    _, _, now2, _ = lint(app2)
    rc, panel = compare(old_base, now2)
    expect("main measured without the rules: a new case of an old rule still fails", rc == 1, panel)
    # The same numbers taken by the new kit are a full baseline again.
    rc, panel = compare(now, lint(copy({"src/m.mts": route}))[2])
    expect("numbers from the new kit: nothing is unmeasured", rc == 0, panel)
    worse2 = copy({"src/m.mts": route + "\nexport function more(): void {\n  Promise.resolve(1);\n}\n"})
    rc, panel = compare(now, lint(worse2)[2])
    expect("numbers from the new kit: a new promise case fails", rc == 1, panel)
else:
    expect("history has the previous kit commit (checkout with fetch-depth: 0)", False, OLD_KIT)

# A repository that adopts (or widens) its tsconfig: its old promise cases were
# never measured on main, so they only warn; a new case still fails.
src = open(os.path.join(FIXTURE, "src", "bad.ts")).read()
tsc_all = json.dumps({"compilerOptions": {"strict": True, "lib": ["ES2022", "DOM"]}, "include": ["src", "lib"]})
tsc_src = json.dumps({"compilerOptions": {"strict": True, "lib": ["ES2022", "DOM"]}, "include": ["src"]})
before = lint(copy({"src/a.ts": src, "lib/b.ts": src}, drop=("tsconfig.json", "src/bad.ts", "src/good.ts", "outside")))[2]
expect("scope: no tsconfig on main means no typed files saved", before.get("lint_scope", {}).get("typed_files") == [],
       before.get("lint_scope"))
adopt = lint(copy({"src/a.ts": src, "lib/b.ts": src, "tsconfig.json": tsc_all},
                  drop=("src/bad.ts", "src/good.ts", "outside")))[2]
expect("scope: the new tsconfig types the files", len(typed(adopt)) >= 6, typed(adopt))
rc, panel = compare(before, adopt)
expect("a PR that only adds the tsconfig: old promise cases only warn", rc == 0, panel)
grew = lint(copy({"src/a.ts": src + "\nexport function again(): void {\n  Promise.resolve(1);\n}\n", "lib/b.ts": src,
                  "tsconfig.json": tsc_all}, drop=("src/bad.ts", "src/good.ts", "outside")))[2]
rc, panel = compare(adopt, grew)
expect("with the tsconfig on main, a new promise case in a typed file fails", rc == 1, panel)
narrow = lint(copy({"src/a.ts": src, "lib/b.ts": src, "tsconfig.json": tsc_src},
                   drop=("src/bad.ts", "src/good.ts", "outside")))[2]
rc, panel = compare(narrow, adopt)
expect("a PR that widens the tsconfig include: cases of the newly typed files only warn", rc == 0, panel)
newfile = lint(copy({"src/a.ts": src, "lib/b.ts": src, "lib/c.ts": src, "tsconfig.json": tsc_all},
                    drop=("src/bad.ts", "src/good.ts", "outside")))[2]
rc, panel = compare(adopt, newfile)
expect("a brand new typed file with a promise case fails", rc == 1, panel)

sys.exit(1 if FAILS else 0)
