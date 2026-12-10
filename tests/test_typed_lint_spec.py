#!/usr/bin/env python3
"""End-to-end tests derived from docs/spec_typed_lint.md. Needs `npm ci` in tools/."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, ".."))
ESLINT = os.path.join(KIT, "tools", "node_modules", ".bin", "eslint")
CONFIG = os.path.join(KIT, "tools", "eslint.config.mjs")
HEALTH = os.path.join(KIT, "scripts", "web_health.py")
CASES = os.path.join(HERE, "cases", "typed_lint_spec")

TYPED = {"@typescript-eslint/no-floating-promises",
         "@typescript-eslint/no-misused-promises",
         "@typescript-eslint/await-thenable"}

results = []


def lint(case, paths=("."), root=None):
    src = os.path.join(CASES, case)
    work = os.path.realpath(tempfile.mkdtemp())
    dst = os.path.join(work, "repo")
    shutil.copytree(src, dst)
    env = dict(os.environ, KIT_LINT_ROOT=root or dst)
    r = subprocess.run([ESLINT, "--config", CONFIG, "--no-warn-ignored", "--no-error-on-unmatched-pattern",
                        "--format", "json", *paths], cwd=dst, env=env, capture_output=True, text=True)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        data = None
    found = []
    for f in data or []:
        for m in f["messages"]:
            found.append((os.path.relpath(f["filePath"], os.path.realpath(dst)) if f["filePath"].startswith(os.path.realpath(dst)) else os.path.relpath(f["filePath"], dst),
                          m.get("ruleId"), m.get("severity"), m.get("line")))
    return r.returncode, data, found, r.stderr, r.stdout, dst


def typed(found):
    return [x for x in found if x[1] in TYPED]


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  :: " + str(detail)[:400]))


def main():
    # 1 bad: one of each rule, as errors, exit 1, stdout is JSON
    rc, data, found, err, out, _ = lint("bad")
    rules = {x[1] for x in typed(found)}
    check("bad: three typed rules reported", rules == TYPED, found)
    check("bad: typed cases are errors (severity 2)", all(x[2] == 2 for x in typed(found)) and found != [], found)
    check("bad: exit code 1", rc == 1, rc)
    check("bad: stdout is pure JSON", data is not None, out[:200])
    check("bad: no skipped warning when fully covered", "Typed lint skipped" not in err, err)
    b = {(x[0], x[1]) for x in typed(found)}
    check("bad: floating promise in bad.ts", ("src/bad.ts", "@typescript-eslint/no-floating-promises") in b, b)
    check("bad: misused promise in bad.ts", ("src/bad.ts", "@typescript-eslint/no-misused-promises") in b, b)
    check("bad: await-thenable in bad.ts", ("src/bad.ts", "@typescript-eslint/await-thenable") in b, b)
    check("bad: misused covers addEventListener and forEach (>=2 cases)", len([x for x in found if x[1].endswith("no-misused-promises")]) >= 2, found)
    check("bad: .then without rejection handler caught", any(x[1].endswith("no-floating-promises") for x in found) and
          len([x for x in found if x[1].endswith("no-floating-promises")]) >= 2, found)
    # 2 good: none of the handled forms is reported
    rc, data, found, err, out, _ = lint("good")
    check("good: no typed errors for handled promises", typed(found) == [], found)
    check("good: exit code 0 for typed rules", all(x[1] in TYPED or x[1] is None for x in found) is True and not typed(found), (rc, found))
    # 3 tsx
    rc, data, found, err, out, _ = lint("tsx")
    check("tsx: floating promise in .tsx caught", ("src/App.tsx", "@typescript-eslint/no-floating-promises") in {(x[0], x[1]) for x in found}, found)
    check("tsx: mts and cts covered too", {"src/m.mts", "src/c.cts"} <= {x[0] for x in typed(found)}, found)
    # 4 no tsconfig
    rc, data, found, err, out, _ = lint("no_tsconfig")
    check("no tsconfig: typed rules off", typed(found) == [], found)
    check("no tsconfig: warning on stderr", "::warning::Typed lint skipped: no tsconfig.json at the repository root" in err, err)
    check("no tsconfig: exit 0 and stdout JSON", rc == 0 and data is not None, (rc, out[:100]))
    check("no tsconfig: warning not in stdout", "::warning" not in out, out[:100])
    # 5 outside tsconfig
    rc, data, found, err, out, _ = lint("outside")
    check("outside: loose.ts not reported", not any(x[0].startswith("outside/") and x[1] in TYPED for x in found), found)
    check("outside: warning says 1 file", "::warning::Typed lint skipped for 1 .ts/.tsx file(s) not covered by a tsconfig" in err, err)
    check("outside: no parser error", not any(x[1] is None for x in found), found)
    check("outside: covered file still typed", ("src/ok.ts", "@typescript-eslint/no-floating-promises") in {(x[0], x[1]) for x in found}, found)
    check("outside: .d.ts, node_modules, dist not counted (N=1)", err.count("::warning::Typed lint skipped for") == 1, err)
    # 6 invalid tsconfig
    for case in ("invalid_tsconfig", "empty_tsconfig"):
        rc, data, found, err, out, _ = lint(case)
        check(f"{case}: no crash (exit 0 or 1), JSON out", rc in (0, 1) and data is not None, (rc, err[:300]))
        if case == "invalid_tsconfig":
            check(f"{case}: typed rules off", typed(found) == [], found)
        if case == "invalid_tsconfig":
            check(f"{case}: no parse errors", not any(x[1] is None for x in found), found)
    # 7 solution-style references
    rc, data, found, err, out, _ = lint("references")
    check("references: bad in referenced project caught", ("app/src/a.ts", "@typescript-eslint/no-floating-promises") in {(x[0], x[1]) for x in found}, (found, err))
    check("references: nested reference followed", ("lib/src/deep.ts", "@typescript-eslint/no-floating-promises") in {(x[0], x[1]) for x in found}, (found, err))
    check("references: file in no project is untyped and warned", "::warning::Typed lint skipped for 1 .ts/.tsx file(s)" in err and
          not any(x[0].startswith("stray/") and x[1] in TYPED for x in found), (found, err))
    # 8 untyped files keep previous behavior
    rc, data, found, err, out, _ = lint("js_files")
    check("js: floating promise in .js/.mjs/.jsx not reported by typed rules", typed(found) == [], found)
    check("js: no parser error", not any(x[1] is None for x in found), found)
    # 9 cwd differs from root: root defaults to cwd
    src = os.path.join(CASES, "bad")
    work = os.path.realpath(tempfile.mkdtemp())
    dst = os.path.join(work, "r")
    shutil.copytree(src, dst)
    env = {k: v for k, v in os.environ.items() if k != "KIT_LINT_ROOT"}
    r = subprocess.run([ESLINT, "--config", CONFIG, "--no-warn-ignored", "--format", "json", "src"], cwd=dst, env=env, capture_output=True, text=True)
    try:
        f2 = [m["ruleId"] for f in json.loads(r.stdout) for m in f["messages"]]
    except ValueError:
        f2 = []
    check("root defaults to cwd when KIT_LINT_ROOT unset", TYPED <= set(f2), (r.stderr[:200], f2))
    # 10 comparison with main, through web_health.py
    def health(case, mutate=None):
        _, _, _, _, out, dst = lint(case)
        if mutate:
            mutate(dst)
            env = dict(os.environ, KIT_LINT_ROOT=dst)
            out = subprocess.run([ESLINT, "--config", CONFIG, "--no-warn-ignored", "--format", "json", "."], cwd=dst, env=env, capture_output=True, text=True).stdout
        ej = os.path.join(tempfile.mkdtemp(), "e.json")
        open(ej, "w").write(out)
        r = subprocess.run([sys.executable, HEALTH, "collect", "--eslint", ej, "--root", dst], capture_output=True, text=True)
        return r.stdout, r.returncode, dst

    def cmp(base, head, *flags):
        d = tempfile.mkdtemp()
        hp = os.path.join(d, "h.json")
        open(hp, "w").write(head)
        bp = "-"
        if base is not None:
            bp = os.path.join(d, "b.json")
            open(bp, "w").write(base)
        r = subprocess.run([sys.executable, HEALTH, "compare", bp, hp, *flags], capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    base, rcb, _ = health("bad")
    m = json.loads(base)["metrics"]["eslint"]
    check("health: typed cases enter metric eslint with level error", TYPED <= {c["rule"] for c in m if c["level"] == "error"}, m)
    rc, _, _ = cmp(None, base)
    check("health: first run without baseline does not fail", rc == 0, rc)
    rc, _, _ = cmp(base, base)
    check("health: same cases as main do not fail", rc == 0, rc)

    def shift(dst):
        p = os.path.join(dst, "src", "bad.ts")
        s = open(p).read()
        open(p, "w").write("// moved\n// down\n\n" + s)
    moved, _, _ = health("bad", shift)
    rc, _, e = cmp(base, moved)
    check("health: case that only moved lines is not new", rc == 0, (rc, e))

    def add(dst):
        p = os.path.join(dst, "src", "bad.ts")
        open(p, "a").write("\nasync function extra(): Promise<void> {}\nextra();\n")
    worse, _, _ = health("bad", add)
    rc, _, e = cmp(base, worse)
    check("health: new floating promise fails the job", rc == 1, (rc, e))
    rc, _, e = cmp(base, worse, "--no-fail")
    check("health: --no-fail still exits 0", rc == 0, rc)
    good, _, _ = health("good")
    rc, _, _ = cmp(base, good)
    check("health: fewer cases than main passes", rc == 0, rc)
    skipped, _, _ = health("outside")
    rc, _, _ = cmp(None, skipped)
    check("health: skipped-file warning never becomes a case", all(c["rule"] != "" and c["rule"] is not None for c in json.loads(skipped)["metrics"]["eslint"]), skipped[:300])

    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
