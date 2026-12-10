#!/usr/bin/env python3
"""Code duplication: how much of the code is copied, and which helper names
are declared in many files.

Two measures on the same set of files (code only; dependencies, build output,
tests and fixtures are left out unless asked for):

1. jscpd (pinned in the kit's tools) finds blocks of code repeated between
   files or inside one: the share of duplicated lines and the list of clones.
2. A helper name is a function (or a const arrow function) declared at the top
   level of a module. A name declared in 3 or more files is a helper that was
   copied instead of shared.

The script only measures. "Do not get worse against main" is
web_health.py compare's job. Languages are chosen by file extension (JavaScript
and TypeScript, Python, Swift, Vue, Svelte, Astro), so the same script serves
the other kits.

Usage:
  duplication.py check --root DIR [--paths "src lib"] [--ignore "gen/**"]
      [--tests] [--mode warn|gate] [--tolerance 0.5] [--min-lines 8]
      [--min-tokens 70] [--helper-files 3] [--jscpd BIN]
Writes the JSON result on stdout. Exit 0 whenever it measured (the verdict is
not here); exit 1 when it could not run (the JSON still carries "errors")."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

MODES = ("warn", "gate")
MAX_BYTES = 800_000
MAX_LINE = 2_000          # a longer line is generated or minified code
MAX_CLONES = 3000         # kept in the result (an old list that long is no use to read)

CODE_EXTS = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".py", ".swift",
             ".vue", ".svelte", ".astro"}
HELPER_EXTS = {".js": "js", ".mjs": "js", ".cjs": "js", ".jsx": "js", ".ts": "js", ".mts": "js",
               ".cts": "js", ".tsx": "js", ".py": "py", ".swift": "swift"}

SKIP_DIRS = {"node_modules", ".git", ".hg", "dist", "build", "out", ".build", "vendor", "coverage", ".wrangler",
             ".next", ".nuxt", ".svelte-kit", ".astro", ".turbo", ".cache", ".venv", "venv", "__pycache__",
             "DerivedData", "Pods", "playwright-report", "test-results", ".web-health"}
# Generated files, plus the tests and fixtures that are left out by default.
GENERATED = ["**/*.min.*", "**/*.d.ts", "**/*.generated.*", "**/*.gen.*", "**/package-lock.json"]
TESTS = ["**/test/**", "**/tests/**", "**/__tests__/**", "**/e2e/**", "**/spec/**", "**/fixtures/**",
         "**/__fixtures__/**", "**/__mocks__/**", "**/*.test.*", "**/*.spec.*", "**/test_*.py",
         "**/*_test.py", "**/conftest.py", "**/*Tests.swift", "**/*Test.swift", "**/*Tests/**"]

# Names that every module of a kind legitimately declares.
COMMON_NAMES = {"main", "handler", "default", "fetch", "scheduled", "queue", "setup", "teardown", "init",
                "get", "post", "put", "patch", "delete", "head", "options"}

JS_FUNCTION = re.compile(r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*[(<]")
JS_ARROW = re.compile(
    r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^;]*?)?=\s*(?:async\s*)?"
    r"(?:function\b|[A-Za-z_$][\w$]*\s*=>|\((?:[^()]|\([^()]*\))*\)\s*(?::\s*[^;=]+?)?\s*=>)", re.S)
PY_DEF = re.compile(r"^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")
SWIFT_FUNC = re.compile(r"^(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|internal|private|fileprivate|open)\s+)?"
                        r"func\s+([A-Za-z_]\w*)")


def glob_to_re(pattern):
    """A gitignore-like glob on a path relative to the root. A pattern with
    no slash matches a name in any folder; ** crosses folders."""
    pattern = pattern.strip()
    if pattern.startswith("./"):
        pattern = pattern[2:]
    if "/" not in pattern:
        pattern = "**/" + pattern
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def ignore_matcher(patterns):
    regexes = [glob_to_re(p) for p in patterns if p.strip()]
    return lambda rel: any(r.match(rel) or r.match(rel + "/") for r in regexes)


def list_files(root, paths):
    """Code files under the paths (relative to root), as relative posix names.
    Uses git when the root is a repository, so .gitignore is respected."""
    wanted = [os.path.normpath(p) for p in paths] or ["."]
    found = set()
    try:
        # Only a repository's own root: a folder inside some other repository is walked.
        top = subprocess.run(["git", "-C", root, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=30)
        if top.returncode != 0 or os.path.realpath(top.stdout.strip()) != root:
            raise OSError("not a repository root")
        r = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, text=True, timeout=120)
        names = [n for n in r.stdout.split("\0") if n] if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        names = None
    if names is None:
        names = []
        for base in wanted:
            top = os.path.join(root, base)
            if os.path.isfile(top):
                names.append(os.path.relpath(top, root))
                continue
            for d, dirs, files in os.walk(top):
                dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
                names += [os.path.relpath(os.path.join(d, f), root) for f in files]
    for n in names:
        n = n.replace(os.sep, "/")
        if os.path.splitext(n)[1] not in CODE_EXTS:
            continue
        if any(part in SKIP_DIRS for part in n.split("/")[:-1]):
            continue
        if any(w == "." or n == w.replace(os.sep, "/") or n.startswith(w.replace(os.sep, "/") + "/") for w in wanted):
            if os.path.isfile(os.path.join(root, n)):
                found.add(n)
    return sorted(found)


def declared_names(path, kind):
    """Names declared at the top level (no indentation) of one module."""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return set()
        text = open(path, errors="replace").read()
    except OSError:
        return set()
    lines = text.split("\n")
    if any(len(line) > MAX_LINE for line in lines):
        return set()
    names = set()
    for i, line in enumerate(lines):
        if not line or line[0] in " \t":
            continue
        if kind == "js":
            m = JS_FUNCTION.match(line)
            if not m and line.startswith(("export ", "const ", "let ", "var ")):
                m = JS_ARROW.match("\n".join(lines[i:i + 6])[:500])
        elif kind == "py":
            m = PY_DEF.match(line)
        else:
            m = SWIFT_FUNC.match(line)
        if m:
            names.add(m.group(1))
    return names


def helper_names(root, files, min_files):
    by_name = defaultdict(list)
    for rel in files:
        kind = HELPER_EXTS.get(os.path.splitext(rel)[1])
        if not kind:
            continue
        for name in declared_names(os.path.join(root, rel), kind):
            if len(name) < 3 or name in COMMON_NAMES or name.startswith("test") or (
                    name.startswith("__") and name.endswith("__")):
                continue
            by_name[(kind, name)].append(rel)
    # Per language: the same name in a Python and a TypeScript file is no copy.
    return [{"name": n, "lang": k, "files": sorted(fs)} for (k, n), fs in sorted(by_name.items(), key=lambda x: (x[0][1], x[0][0]))
            if len(fs) >= min_files]


def span_hash(root, rel, start, end):
    """Hash of the lines of one side of a clone, however they are indented."""
    try:
        lines = open(os.path.join(root, rel), errors="replace").read().split("\n")[start - 1:end]
    except OSError:
        lines = []
    norm = "\n".join(line.strip() for line in lines if line.strip())
    return hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()[:16]


def clone_hash(root, a, b):
    """The same pair of blocks gives the same hash wherever the files are and
    whichever one jscpd reports first."""
    return min(span_hash(root, *a), span_hash(root, *b))


def run_jscpd(jscpd, root, files, min_lines, min_tokens):
    """Returns (total statistics, clones). Raises RuntimeError when it did not run."""
    if not files:
        return {"lines": 0, "duplicatedLines": 0, "clones": 0, "percentage": 0.0}, []
    limit = int(os.sysconf("SC_ARG_MAX") * 0.5) if hasattr(os, "sysconf") else 100_000
    if sum(len(f) + 1 for f in files) > limit:
        raise RuntimeError(f"{len(files)} files are too many to give jscpd at once: narrow duplication-paths")
    work = tempfile.mkdtemp(prefix="dup-")
    # An own empty config: the repository's .jscpd.json must not change the rules.
    cfg = os.path.join(work, "jscpd.json")
    open(cfg, "w").write("{}")
    cmd = [jscpd, "--config", cfg, "--min-lines", str(min_lines), "--min-tokens", str(min_tokens),
           "--reporters", "json", "--output", work, "--absolute", "--silent", "--no-tips", "--no-colors",
           "--max-size", "800kb", "--no-gitignore", *files]
    try:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=1500)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"jscpd did not run: {e}")
    report = os.path.join(work, "jscpd-report.json")
    if r.returncode != 0 or not os.path.exists(report):
        raise RuntimeError("jscpd failed: " + (r.stderr or r.stdout).strip()[-400:])
    data = json.load(open(report))
    total = (data.get("statistics") or {}).get("total")
    if not isinstance(total, dict) or "percentage" not in total:
        raise RuntimeError("jscpd report without statistics")
    clones = []
    for d in data.get("duplicates") or []:
        a = os.path.relpath(d["firstFile"]["name"], root).replace(os.sep, "/")
        b = os.path.relpath(d["secondFile"]["name"], root).replace(os.sep, "/")
        sides = sorted([(a, d["firstFile"]["start"], d["firstFile"]["end"]),
                        (b, d["secondFile"]["start"], d["secondFile"]["end"])])
        clones.append({"a": sides[0][0], "b": sides[1][0], "a_line": sides[0][1], "b_line": sides[1][1],
                       "lines": d.get("lines", 0), "hash": clone_hash(root, sides[0], sides[1])})
    clones.sort(key=lambda c: (c["a"], c["b"], c["a_line"], c["b_line"]))
    return total, clones


def check(a):
    root = os.path.realpath(a.root)
    out = {"mode": a.mode, "tolerance": a.tolerance, "errors": [], "percentage": 0.0, "lines": 0,
           "duplicated_lines": 0, "clones": 0, "clone_list": [], "helpers": [], "files": 0}
    if a.mode not in MODES:
        out["errors"].append(f"duplication must be warn or gate, not '{a.mode}'")
        print(json.dumps(out))
        return 1
    paths = a.paths.split() or ["."]
    for p in paths:
        if not os.path.exists(os.path.join(root, p)):
            out["errors"].append(f"duplication path '{p}' does not exist")
    if out["errors"]:
        print(json.dumps(out))
        return 1
    ignore = ignore_matcher(GENERATED + ([] if a.tests else TESTS) + a.ignore.split())
    files = [f for f in list_files(root, paths) if not ignore(f)]
    out["files"] = len(files)
    out["helpers"] = helper_names(root, files, a.helper_files)
    rc = 0
    try:
        total, clones = run_jscpd(a.jscpd, root, files, a.min_lines, a.min_tokens)
        out["percentage"] = round(float(total["percentage"]), 2)
        out["lines"] = int(total.get("lines", 0))
        out["duplicated_lines"] = int(total.get("duplicatedLines", 0))
        out["clones"] = len(clones)
        out["clone_list"] = clones[:MAX_CLONES]
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        out["errors"].append(str(e))
        rc = 1
    print(json.dumps(out, ensure_ascii=False))
    return rc


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--root", default=".")
    c.add_argument("--paths", default=".", help="folders or files, space separated, relative to the root")
    c.add_argument("--ignore", default="", help="extra globs to leave out, space separated")
    c.add_argument("--tests", action="store_true", help="also measure tests and fixtures")
    c.add_argument("--mode", default="warn")
    c.add_argument("--tolerance", type=float, default=0.5, help="percentage points main may grow in gate mode")
    c.add_argument("--min-lines", type=int, default=8)
    c.add_argument("--min-tokens", type=int, default=70)
    c.add_argument("--helper-files", type=int, default=3, help="a name in this many files is listed")
    c.add_argument("--jscpd", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools",
                                                   "node_modules", ".bin", "jscpd"))
    a = p.parse_args()
    return check(a)


if __name__ == "__main__":
    sys.exit(main())
