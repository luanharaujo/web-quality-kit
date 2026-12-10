#!/usr/bin/env python3
"""Incremental mutation testing with StrykerJS: which files to mutate, the run,
the score and the panel. Report only: nothing here fails a pull request.

  mutation.py scope --globs "<g1>,<g2>" [--changed list.txt] [--root <dir>] [--prefix <workdir>]
  mutation.py run --files list.txt --test-command "<cmd>" --out <dir> --stryker <bin>
                  [--budget-minutes N] [--cwd <dir>]
  mutation.py summarize <stryker.json> --scope changed|full --commit <sha> --tool "<name version>"
  mutation.py panel --state ok|none|same|budget|failed|empty [<head.json>] [--base <main.json>]
                  [--max-survivors N] [--rc N] [--budget-minutes N] [--lang en|pt]

scope: prints, one per line and relative to --root, the files that match the
globs ("*" stays inside a folder, "**" crosses folders). With --changed only
the files named in that list (repository-relative; --prefix is the folder of
the project inside the repository) that still exist; without it, every file
under --root. Test files, type declarations and tool folders are never mutated.

run: Stryker with its command test runner, so any test command works. Exit
code 0 = report written to <out>/report.json, 124 = time budget ran out (the
whole process group is stopped), anything else = Stryker could not run (for
example the unmutated tests already fail).

The score follows the Stryker formula: detected = Killed + Timeout,
undetected = Survived + NoCoverage; CompileError and RuntimeError count on
neither side. The panel is never red: 🟢 = at or above 80% and not worse than
main, 🟡 otherwise.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DETECTED = {"Killed", "Timeout"}
UNDETECTED = {"Survived", "NoCoverage"}
HIGH = 80.0
SKIP_DIRS = {"node_modules", ".git", ".stryker-tmp", "dist", "build", "coverage", ".wrangler"}
TEST_NAME = re.compile(r"(\.|_)(test|spec)\.[cm]?[jt]sx?$|\.d\.[cm]?ts$")
SOURCE_EXT = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
STRYKER_TIMEOUT_MS = 30000  # no test limit under 30 s in CI (the kit's rule)

PT = {}
LANG = "en"


def T(text, **kw):
    if LANG == "pt":
        text = PT.get(text, text)
    return text.format(**kw) if kw else text


# --- scope -------------------------------------------------------------------

def glob_regex(pattern):
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile("^" + out + "$")


def split_globs(text):
    globs = []
    for g in re.split(r"[,\n]", text):
        g = g.strip()
        while g.startswith("./"):
            g = g[2:]
        if g:
            globs.append(g)
    return globs


def escape_glob(path):
    """A file name as a literal glob for Stryker (names like [id].ts): each
    special character becomes a one-character class, which every glob library
    reads the same way. "!" and "\\" cannot be written that way and become "?"."""
    out = []
    for c in path:
        if c in "*?[{}()+@":
            out.append("[" + c + "]")
        elif c == "]":
            out.append("[]]")
        elif c in "!\\":
            out.append("?")
        else:
            out.append(c)
    return "".join(out)


def project_files(root):
    found = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            found.append(os.path.relpath(os.path.join(dirpath, name), root))
    return found


def mutable(path):
    return path.endswith(SOURCE_EXT) and not TEST_NAME.search(os.path.basename(path))


def scope(args):
    globs = [glob_regex(g) for g in split_globs(args.globs)]
    candidates = [p for p in project_files(args.root) if mutable(p)]
    if args.changed:
        prefix = os.path.normpath(args.prefix) if args.prefix else "."
        prefix = "" if prefix == "." else prefix + "/"
        changed = set()
        for line in open(args.changed):
            path = os.path.normpath(line.strip()) if line.strip() else ""
            if path and path.startswith(prefix):
                changed.add(path[len(prefix):])
        candidates = [p for p in candidates if p in changed]
    for p in candidates:
        if any(g.match(p) for g in globs):
            print(p)
    return 0


# --- run ---------------------------------------------------------------------

def run(args):
    files = [l.strip() for l in open(args.files) if l.strip()]
    os.makedirs(args.out, exist_ok=True)
    report = os.path.abspath(os.path.join(args.out, "report.json"))
    if os.path.exists(report):
        os.remove(report)
    config = {
        "testRunner": "command",
        "commandRunner": {"command": args.test_command},
        "coverageAnalysis": "off",
        "mutate": [escape_glob(f) for f in files],
        "reporters": ["json"],
        "jsonReporter": {"fileName": report},
        "timeoutMS": STRYKER_TIMEOUT_MS,
        "tempDirName": ".stryker-tmp",
        "cleanTempDir": True,
        "disableTypeChecks": "**",
    }
    cfg = os.path.abspath(os.path.join(args.out, "stryker.config.json"))
    with open(cfg, "w") as f:
        json.dump(config, f, indent=1)
    cwd = args.cwd or "."
    proc = subprocess.Popen([args.stryker, "run", cfg], cwd=cwd, start_new_session=True)
    try:
        rc = proc.wait(timeout=float(args.budget_minutes) * 60)
    except subprocess.TimeoutExpired:
        print(f"::warning::mutation time budget of {args.budget_minutes} min ran out; stopping the run",
              file=sys.stderr)
        for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                proc.wait(timeout=wait)
                break
            except subprocess.TimeoutExpired:
                continue
        rc = 124
    # Stryker's sandbox copy must not stay in the working tree.
    subprocess.run(["rm", "-rf", os.path.join(cwd, ".stryker-tmp")])
    return rc


# --- summarize ---------------------------------------------------------------

def score(detected, undetected):
    total = detected + undetected
    return 100.0 * detected / total if total else None


def summarize(args):
    report = json.load(open(args.report))
    files, survivors, counts = {}, [], {}
    for raw_path, entry in report.get("files", {}).items():
        path = raw_path.lstrip("/")
        det = und = 0
        for m in entry.get("mutants", []):
            status = m.get("status", "")
            counts[status] = counts.get(status, 0) + 1
            if status in DETECTED:
                det += 1
            elif status in UNDETECTED:
                und += 1
                start = m.get("location", {}).get("start", {})
                survivors.append({"file": path, "line": start.get("line", 0),
                                  "mutator": m.get("mutatorName", ""),
                                  "change": m.get("replacement") or m.get("description", ""),
                                  "status": status})
        files[path] = {"detected": det, "undetected": und}
    detected = sum(f["detected"] for f in files.values())
    undetected = sum(f["undetected"] for f in files.values())
    survivors.sort(key=lambda s: (s["file"], s["line"], s["mutator"]))
    out = {"scope": args.scope, "commit": args.commit, "tool": args.tool,
           "score": score(detected, undetected), "detected": detected, "undetected": undetected,
           "counts": counts, "files": files, "survivors": survivors}
    json.dump(out, sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


# --- panel -------------------------------------------------------------------

def bar(fraction, width=10):
    full = max(0, min(width, round(fraction * width)))
    return "`" + "▓" * full + "░" * (width - full) + "`"


def num(x):
    text = f"{x:.1f}"
    return text.replace(".", ",") if LANG == "pt" else text


def pct(det, und):
    s = score(det, und)
    if s is None:
        return T("no mutants")
    return f"{bar(s / 100)} {num(s)}% ({T('{d} of {t}', d=det, t=det + und)})"


def arrow(diff):
    if diff is None:
        return T("new")
    if round(diff, 1) == 0:
        return "="
    return f"{'↑ +' if diff > 0 else '↓ −'}{num(abs(diff))}"


def dot(value, diff):
    worse = diff is not None and round(diff, 1) < 0
    return "🟢" if value is not None and value >= HIGH and not worse else "🟡"


def panel(args):
    title = T("## Mutation testing (do the tests catch real mistakes?)")
    state = args.state
    messages = {
        "none": T("No changed file matches `mutation-paths`: nothing to mutate. 🟢"),
        "same": T("Main has not changed since the last full run: numbers kept. 🟢"),
        "budget": T("🟡 It did not finish within the budget of {m} min: no score this time (does not block the PR).",
                    m=args.budget_minutes),
        "failed": T("🟡 The tool did not run (exit {rc}; see the step \"Mutation testing\"). It does not block the PR.",
                    rc=args.rc),
        "empty": T("🟡 The tool finished but its report is empty or invalid. It does not block the PR."),
    }
    if state != "ok":
        print(f"{title}\n\n{messages[state]}")
        return 0

    head = json.load(open(args.head))
    base = json.load(open(args.base)) if args.base else None
    comparable = base is not None and base.get("tool") == head.get("tool")
    names = sorted(n for n, f in head["files"].items() if f["detected"] + f["undetected"])
    changed = head["scope"] == "changed"

    out = [title, "", T("Report only: it never blocks the pull request. Tool: {tool}. "
                        "Full report in the `{artifact}` artifact.", tool=head.get("tool", ""),
                        artifact="mutation-pr" if changed else "mutation"), "",
           T("| | Item | Now | Limit | vs main |"), "|---|---|---|---|---|"]

    def base_sum(base_names):
        det = sum(base["files"][n]["detected"] for n in base_names)
        und = sum(base["files"][n]["undetected"] for n in base_names)
        return score(det, und)

    def row(label, det, und, base_names):
        value = score(det, und)
        diff = None
        if comparable and base_names:
            bvalue = base_sum(base_names)
            if value is not None and bvalue is not None:
                diff = value - bvalue
        out.append(f"| {dot(value, diff)} | {label} | {pct(det, und)} | {T('warning only')} | {arrow(diff)} |")

    in_base = [n for n in names if comparable and n in base["files"]]
    base_names = {n for n, f in base["files"].items() if f["detected"] + f["undetected"]} if comparable else set()
    # The total is compared only with main's total over the very same files.
    row(T("Files of this PR") if changed else T("All mutated files"),
        head["detected"], head["undetected"], in_base if set(names) == base_names else [])
    if len(names) > 1 or changed:
        for n in names:
            f = head["files"][n]
            row(f"`{n}`", f["detected"], f["undetected"], [n] if n in in_base else [])
    out.append("")

    if base is None:
        out.append(T("No numbers from main to compare with yet (they come from the full run on main)."))
    elif not comparable:
        out.append(T("The tool or its settings changed (main: {base}; now: {head}): "
                     "no arrow until the next full run on main.", base=base.get("tool"), head=head.get("tool")))
    elif base.get("score") is not None:
        out.append(T("Main (full run, commit `{commit}`): {score}%.",
                     commit=(base.get("commit") or "")[:7], score=num(base["score"])))
    out.append("")

    surv = head.get("survivors", [])
    if surv:
        out += [f"<details><summary>{T('Survivors ({n}): changes to the code that no test noticed', n=len(surv))}"
                "</summary>", "", T("| Where | Mutator | Change |"), "|---|---|---|"]
        for s in surv[:args.max_survivors]:
            tag = " " + T("(no test runs here)") if s["status"] == "NoCoverage" else ""
            change = s["change"].replace("|", "\\|").replace("\n", " ")
            out.append(f"| `{s['file']}:{s['line']}` | {s['mutator']} | `{change}`{tag} |")
        if len(surv) > args.max_survivors:
            out.append(f"| … | {T('{n} more in the full report (artifact)', n=len(surv) - args.max_survivors)} | |")
        out += ["", "</details>", ""]
    print("\n".join(out))
    return 0


def main():
    global PT, LANG
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scope")
    s.add_argument("--globs", required=True)
    s.add_argument("--changed")
    s.add_argument("--root", default=".")
    s.add_argument("--prefix", default="")
    s = sub.add_parser("run")
    s.add_argument("--files", required=True)
    s.add_argument("--test-command", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--stryker", required=True)
    s.add_argument("--budget-minutes", default="10")
    s.add_argument("--cwd", default=".")
    s = sub.add_parser("summarize")
    s.add_argument("report")
    s.add_argument("--scope", choices=["full", "changed"], required=True)
    s.add_argument("--commit", default="")
    s.add_argument("--tool", default="")
    s = sub.add_parser("panel")
    s.add_argument("head", nargs="?")
    s.add_argument("--state", choices=["ok", "none", "same", "budget", "failed", "empty"], default="ok")
    s.add_argument("--base")
    s.add_argument("--max-survivors", type=int, default=20)
    s.add_argument("--rc", default="?")
    s.add_argument("--budget-minutes", default="10")
    s.add_argument("--lang", choices=["en", "pt"], default="en")
    args = p.parse_args()
    if args.cmd == "panel":
        LANG = args.lang
        if LANG == "pt":
            PT = json.load(open(os.path.join(HERE, "panel_pt.json")))
        if args.state == "ok" and not args.head:
            p.error("panel needs the head numbers when state is ok")
    return {"scope": scope, "run": run, "summarize": summarize, "panel": panel}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
