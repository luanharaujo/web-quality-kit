#!/usr/bin/env python3
"""Proof of the code smells check (tools/smells.mjs + web_health.py --smells):
each bad case is caught on its own line and rule, the good cases are not
flagged, a marked swallow is accepted, and the never-worse rule holds: in gate
mode a new case fails and an old one only warns, in warn mode nothing fails."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
CASES = os.path.join(HERE, "cases", "smells")
TOOL = os.path.join(ROOT, "tools", "smells.mjs")
HEALTH = os.path.join(ROOT, "scripts", "web_health.py")
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok " if ok else "FAIL ") + name)
    if not ok:
        fails += 1
        print("   ", detail)


def run(*paths, root=ROOT):
    p = subprocess.run(["node", TOOL, root, *paths], capture_output=True, text=True)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr


def cases(name):
    rc, out, err = run(os.path.join(CASES, name))
    check(f"{name}: tool ran", rc == 0 and out is not None, err)
    return out or []


# --- swallowed error ---------------------------------------------------------
bad = cases("swallowed_bad.ts")
check("swallowed: every bad line caught, each with its rule",
      [(c["line"], c["rule"]) for c in bad] == [(5, "swallowed-error"), (10, "swallowed-error"), (13, "swallowed-error"),
                                                  (17, "swallowed-error"), (20, "swallowed-error"), (23, "swallowed-error"),
                                                  (28, "swallowed-error"), (33, "swallowed-error")], bad)
check("swallowed: the detail tells what was thrown away",
      "write (run)" in bad[0]["detail"] and "database read" in bad[2]["detail"] and "write (fetch)" in bad[5]["detail"], bad)
check("swallowed: case carries the file relative to the root and the line text",
      bad[0]["file"].endswith("swallowed_bad.ts") and not os.path.isabs(bad[0]["file"]) and bad[0]["text"] == "} catch {}", bad[0])
check("swallowed: handled, marked and read-only code is not flagged", cases("swallowed_good.ts") == [])

# A marker without a reason does not count; one with a reason does, on any of its places.
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "m.ts")
    open(f, "w").write(
        "export async function a(env: any) {\n"
        "  // tolerant-read:\n"
        "  await env.DB.prepare('x').run().catch(() => null)\n"
        "}\n"
        "export async function b(env: any) {\n"
        "  await env.DB.prepare('x').run().catch(() => null) // tolerant-read: best effort\n"
        "}\n"
        "export async function c(env: any) {\n"
        "  try {\n    await env.KV.put('k', 'v')\n  } catch {\n    // tolerant-read: the value is rebuilt on the next read\n  }\n"
        "}\n")
    rc, out, err = run(f, root=d)
    check("marker: without a reason it does not count, with one it does", rc == 0 and [c["line"] for c in out] == [3], (out, err))

# Fixtures with no .ts: a .js file and a folder skip tests and declaration files.
with tempfile.TemporaryDirectory() as d:
    open(os.path.join(d, "a.js"), "w").write("try { await db.prepare('x').run() } catch {}\n")
    open(os.path.join(d, "a.test.js"), "w").write("try { await db.prepare('x').run() } catch {}\n")
    rc, out, err = run(".", root=d)
    check("folder: a .js file is read, a test file is skipped", rc == 0 and [c["file"] for c in out] == ["a.js"], (out, err))
rc, out, err = run("no-such-folder")
check("a missing path is an error, not a clean run", rc == 2, (rc, err))

# --- mixed clock -------------------------------------------------------------
bad = cases("clock_bad.ts")
check("clock: direct, through variables and in a comparison are caught",
      [(c["line"], c["rule"]) for c in bad] == [(3, "mixed-clock"), (8, "mixed-clock"), (11, "mixed-clock")], bad)
check("clock: each clock alone, timeOrigin and Date parsing are not flagged", cases("clock_good.ts") == [])

# --- marker scope and clock scope (review fixes) -----------------------------------
mk = cases("marker_scope.ts")
check("marker: a comment line before a multi-line try covers it; before a property covers only that property; "
      "a trailing comment does not cover the next line; a comment after code on the line before does not count",
      [c["line"] for c in mk] == [12, 16, 20], mk)
ck = cases("clock_scope.ts")
check("clock: a parameter shadows an outer clock; a duration (same clock twice) carries no clock; a real mix still fails",
      [c["line"] for c in ck] == [19], ck)

# --- never worse than main (web_health.py) ----------------------------------------
def collect(cases_json, mode):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "s.json")
    json.dump(cases_json, open(p, "w"))
    out = subprocess.run([sys.executable, HEALTH, "collect", "--root", d, "--smells", p, "--smells-mode", mode],
                         capture_output=True, text=True)
    return json.loads(out.stdout)


def compare(base, head, *flags):
    d = tempfile.mkdtemp()
    hp = os.path.join(d, "h.json")
    json.dump(head, open(hp, "w"))
    bp = "-"
    if base is not None:
        bp = os.path.join(d, "b.json")
        json.dump(base, open(bp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "compare", bp, hp, *flags], capture_output=True, text=True)
    return r.returncode, r.stdout


old = {"file": "src/a.ts", "rule": "swallowed-error", "line": 5, "text": "} catch {}", "detail": "d"}
moved = dict(old, line=40)  # same code, other line: still the old case
new = {"file": "src/b.ts", "rule": "swallowed-error", "line": 9, "text": "await x.run().catch(() => null)", "detail": "d"}
clk = {"file": "src/c.ts", "rule": "mixed-clock", "line": 3, "text": "return performance.now() - start", "detail": "d"}

base = collect([old], "gate")
check("collect: cases split by rule", collect([old, clk], "gate")["metrics"]["mixed_clock"] == [clk]
      and collect([old, clk], "gate")["metrics"]["swallowed_error"] == [old])
rc, out = compare(base, collect([moved], "gate"))
check("gate: an old case that moved only warns", rc == 0 and "🔴" not in out and "🟡" in out, out)
rc, out = compare(base, collect([old, new], "gate"))
check("gate: a new swallowed error fails", rc == 1 and "🔴" in out and "Error thrown away around a write" in out, out)
rc, out = compare(base, collect([old, clk], "gate"))
check("gate: a new mixed clock fails", rc == 1 and "🔴" in out and "mixed" in out, out)
rc, out = compare(base, collect([old, new], "gate"), "--no-fail")
check("gate: --no-fail does not fail on new cases", rc == 0, out)
rc, out = compare(None, collect([old, new, clk], "gate"))
check("gate: the first run never fails", rc == 0 and "🔴" not in out, out)
rc, out = compare(base, collect([old, new, clk], "warn"))
check("warn: new cases never fail", rc == 0 and "🔴" not in out and "🟡" in out, out)
rc, out = compare(collect([old, new], "gate"), collect([old], "gate"))
check("gate: fixing a case is fine", rc == 0 and "🔴" not in out, out)
rc, out = compare(collect([], "gate"), collect([], "gate"))
check("gate: no case is a green row", rc == 0 and "🟢" in out and "Error thrown away around a write" in out, out)
rc, out = compare({"kit": 1, "metrics": {}}, collect([old, new], "gate"))
check("gate: main without the metric (check just turned on) does not fail", rc == 0, out)
rc, out = compare(base, collect([old, new], "gate"), "--lang", "pt")
PT = json.load(open(os.path.join(ROOT, "scripts", "panel_pt.json"), encoding="utf-8"))
check("panel in Portuguese", PT["Error thrown away around a write"] in out, out)

print("smells: " + ("ok" if not fails else f"{fails} failed"))
sys.exit(1 if fails else 0)
